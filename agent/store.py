"""구조적 쿼리 계층 — SQL로 사실을 뽑는다. LLM 없이 동작하며, 반환은 전부 plain dict/list.

설계 원칙: "SQL이 진실, LLM은 설명". GUI(Streamlit)와 synth(브리핑) 양쪽이 이 모듈을 쓴다.

시간 입력: 'YYYY-MM-DD' / ISO 문자열 / date / datetime 을 받아 UTC 반개구간 [start, end)로
정규화한다. 날짜만 주어진 end 는 그 날을 "포함"한다(다음날 0시 미만).
요일(weekday)은 파이썬 관례를 따른다: 0=월 … 6=일.
"""
import html
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from db import get_conn

HOT_THREAD_LIMIT = 10


# ── 시간 헬퍼 ────────────────────────────────────────────────
def _to_utc_iso(value, end=False):
    """입력을 UTC ISO8601로. end=True 이고 날짜만 주어지면 다음날 0시(반개구간 상한)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
        if end:
            dt += timedelta(days=1)
    else:
        s = str(value).strip()
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"시간 형식을 해석할 수 없습니다: {value!r}")
        if end and len(s) == 10:
            dt += timedelta(days=1)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _range_where(start, end, col="i.published_at"):
    """(WHERE 조각, 파라미터, 정규화된 구간) 반환. 구간 미지정 부분은 조건 생략."""
    s, e = _to_utc_iso(start), _to_utc_iso(end, end=True)
    conds, params = [f"{col} IS NOT NULL"], []
    if s:
        conds.append(f"{col} >= ?")
        params.append(s)
    if e:
        conds.append(f"{col} < ?")
        params.append(e)
    return " AND ".join(conds), params, {"start": s, "end": e}


def _weekday_cond(weekday, col="i.published_at"):
    """weekday(0=월..6=일) → sqlite strftime('%w')(0=일..6=토) 조건."""
    if weekday is None:
        return "", []
    sqlite_w = (int(weekday) + 1) % 7
    return f" AND strftime('%w', {col}) = ?", [str(sqlite_w)]


def _d(row):
    return {k: row[k] for k in row.keys()}


def _tags(raw):
    try:
        return [t for t in json.loads(raw or "[]") if t]
    except (ValueError, TypeError):
        return []


_ITEM_FIELDS = """i.id, i.source, i.title, i.url, i.author, i.published_at, i.thread_id,
                  COALESCE(c.subsystem, i.subsystem, 'general') AS subsystem,
                  c.category, c.importance, c.topic, c.tags, c.summary"""


def _item_dict(row):
    d = _d(row)
    d["tags"] = _tags(d.get("tags"))
    # 과거 수집분에 남은 HTML 엔티티(&gt; 등)를 읽기 시점에 정리
    for k in ("title", "topic", "summary"):
        if d.get(k):
            d[k] = html.unescape(d[k])
    return d


# ── ① 트렌드 집계 ────────────────────────────────────────────
def get_trends(start=None, end=None, top_n=20):
    """기간 내 분류 데이터를 집계. 서브시스템/카테고리/키워드/중요도 + 주목 항목 + 활발한 스레드."""
    where, params, window = _range_where(start, end)
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT {_ITEM_FIELDS}
                  FROM items i JOIN classifications c ON c.item_id = i.id
                 WHERE {where}""",
            params,
        ).fetchall()
        items = [_item_dict(r) for r in rows]

        subsys = Counter(it["subsystem"] or "general" for it in items)
        cats = Counter(it["category"] or "other" for it in items)
        kws = Counter(t.lower() for it in items for t in it["tags"])
        imps = [it["importance"] for it in items if it["importance"]]

        top_items = sorted(
            items, key=lambda it: (it["importance"] or 0, it["published_at"] or ""),
            reverse=True,
        )[:top_n]
        hot_threads = _hot_threads(conn, where, params, HOT_THREAD_LIMIT)

    return {
        "window": window,
        "total": len(items),
        "subsystems": subsys.most_common(15),
        "categories": cats.most_common(),
        "keywords": kws.most_common(20),
        "importance_avg": round(sum(imps) / len(imps), 2) if imps else None,
        "top_items": top_items,
        "hot_threads": hot_threads,
        "coverage": coverage(start, end),
    }


def _hot_threads(conn, where, params, limit):
    """복수 메일/복수 참여자 스레드 = '오간 대화'. 참여자 수 → 메일 수 순으로."""
    heads = conn.execute(
        f"""SELECT i.thread_id, COUNT(*) n_msgs, COUNT(DISTINCT i.author) n_authors,
                   MIN(i.published_at) first_at, MAX(i.published_at) last_at,
                   MAX(c.importance) max_importance
              FROM items i LEFT JOIN classifications c ON c.item_id = i.id
             WHERE i.thread_id IS NOT NULL AND {where}
             GROUP BY i.thread_id
            HAVING n_msgs >= 2
             ORDER BY n_authors DESC, n_msgs DESC, last_at DESC
             LIMIT ?""",
        [*params, limit],
    ).fetchall()
    out = []
    for h in heads:
        msgs = conn.execute(
            """SELECT title, author, published_at, url FROM items
               WHERE thread_id = ? ORDER BY published_at""",
            (h["thread_id"],),
        ).fetchall()
        d = _d(h)
        d["title"] = msgs[0]["title"] if msgs else h["thread_id"]
        d["participants"] = sorted({m["author"] for m in msgs if m["author"]})
        d["url"] = msgs[0]["url"] if msgs else None
        out.append(d)
    return out


# ── ② 기간/요일 활동 조회 ────────────────────────────────────
def get_period_activity(start=None, end=None, weekday=None):
    """구간(및 요일) 내 update/대화를 스레드 단위로 묶어 반환."""
    where, params, window = _range_where(start, end)
    wd_cond, wd_params = _weekday_cond(weekday)
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT {_ITEM_FIELDS}
                  FROM items i LEFT JOIN classifications c ON c.item_id = i.id
                 WHERE {where}{wd_cond}
                 ORDER BY i.published_at""",
            [*params, *wd_params],
        ).fetchall()
    items = [_item_dict(r) for r in rows]

    daily = Counter((it["published_at"] or "")[:10] for it in items)
    by_thread = {}
    for it in items:
        key = it["thread_id"] or f"__single_{it['id']}"
        by_thread.setdefault(key, []).append(it)

    threads = []
    for key, msgs in by_thread.items():
        authors = sorted({m["author"] for m in msgs if m["author"]})
        threads.append({
            "thread_id": key,
            "title": msgs[0]["title"],
            "n_msgs": len(msgs),
            "n_authors": len(authors),
            "participants": authors,
            "first_at": msgs[0]["published_at"],
            "last_at": msgs[-1]["published_at"],
            "max_importance": max((m["importance"] or 0) for m in msgs),
            "msgs": msgs,
        })
    threads.sort(key=lambda t: (t["n_authors"], t["n_msgs"], t["last_at"] or ""), reverse=True)

    return {
        "window": window,
        "weekday": weekday,
        "total": len(items),
        "daily": sorted(daily.items()),
        "threads": threads,
        "coverage": coverage(start, end),
    }


# ── ③ 개발자 검색 ────────────────────────────────────────────
def search_developer(name, start=None, end=None):
    """이름/이메일 부분일치로 개발자 활동을 조회. LIKE는 ASCII 대소문자 무시."""
    pattern = f"%{(name or '').strip()}%"
    where, params, window = _range_where(start, end)
    with get_conn() as conn:
        authors = [
            _d(r) for r in conn.execute(
                f"""SELECT i.author, COUNT(*) n FROM items i
                     WHERE i.author LIKE ? AND {where}
                     GROUP BY i.author ORDER BY n DESC""",
                [pattern, *params],
            )
        ]
        rows = conn.execute(
            f"""SELECT {_ITEM_FIELDS}
                  FROM items i LEFT JOIN classifications c ON c.item_id = i.id
                 WHERE i.author LIKE ? AND {where}
                 ORDER BY i.published_at DESC""",
            [pattern, *params],
        ).fetchall()
        items = [_item_dict(r) for r in rows]

        # 이 개발자가 참여한 "대화"(다른 사람도 참여한 스레드) — 상대 발언 포함
        thread_ids = sorted({it["thread_id"] for it in items if it["thread_id"]})
        conversations = []
        for tid in thread_ids:
            msgs = [
                _d(r) for r in conn.execute(
                    """SELECT title, author, published_at, url FROM items
                       WHERE thread_id = ? ORDER BY published_at""",
                    (tid,),
                )
            ]
            others = sorted({m["author"] for m in msgs if m["author"]}
                            - {a["author"] for a in authors})
            if others:
                conversations.append({
                    "thread_id": tid, "title": msgs[0]["title"],
                    "n_msgs": len(msgs), "others": others, "msgs": msgs,
                })
        conversations.sort(key=lambda t: t["n_msgs"], reverse=True)

    subsys = Counter(it["subsystem"] or "general" for it in items)
    cats = Counter(it["category"] or "other" for it in items)
    ideas = [it for it in items
             if (it["category"] in ("rfc", "discussion"))
             or "rfc" in (it["title"] or "").lower()]
    acts = [it["published_at"] for it in items if it["published_at"]]

    return {
        "query": name,
        "window": window,
        "authors": authors,           # 매칭된 표기들(동명이인/표기 흔들림 확인용)
        "total": len(items),
        "stats": {
            "subsystems": subsys.most_common(10),
            "categories": cats.most_common(),
            "first_at": min(acts) if acts else None,
            "last_at": max(acts) if acts else None,
        },
        "items": items,
        "ideas": ideas,
        "conversations": conversations,
    }


# ── 수집 이력/현황 ───────────────────────────────────────────
def list_runs(limit=20):
    """최근 수집 이력(GUI 수집 탭 표시용)."""
    with get_conn() as conn:
        return [
            _d(r) for r in conn.execute(
                "SELECT * FROM collection_runs ORDER BY id DESC LIMIT ?", (limit,)
            )
        ]


def db_stats():
    """사이드바용 DB 현황: 소스별 건수, 분류율, 보유 기간."""
    with get_conn() as conn:
        by_source = dict(conn.execute(
            "SELECT source, COUNT(*) FROM items GROUP BY source"))
        total = sum(by_source.values())
        classified = conn.execute("SELECT COUNT(*) FROM classifications").fetchone()[0]
        lo, hi = conn.execute(
            "SELECT MIN(published_at), MAX(published_at) FROM items").fetchone()
    return {"total": total, "by_source": by_source, "classified": classified,
            "unclassified": total - classified, "data_start": lo, "data_end": hi}


# ── 수집 커버리지 판단 ───────────────────────────────────────
def coverage(start=None, end=None):
    """기간 [start,end)을 수집(run)이 얼마나 덮는지 + 실데이터 양.

    verdict: 'ok'(90%+) | 'partial' | 'none' | 'all-data'(기간 미지정)
    """
    s, e = _to_utc_iso(start), _to_utc_iso(end, end=True)
    with get_conn() as conn:
        if not (s and e):
            row = conn.execute(
                """SELECT COUNT(*) n, MIN(published_at) lo, MAX(published_at) hi
                   FROM items WHERE published_at IS NOT NULL"""
            ).fetchone()
            return {
                "verdict": "all-data", "ratio": None,
                "n_items": row["n"], "data_start": row["lo"], "data_end": row["hi"],
                "message": (f"전체 데이터 기준입니다 (보유: {row['n']}건, "
                            f"{(row['lo'] or '?')[:10]} ~ {(row['hi'] or '?')[:10]})."),
            }

        runs = conn.execute(
            """SELECT window_start, window_end FROM collection_runs
               WHERE status IN ('ok', 'partial')
                 AND window_start IS NOT NULL AND window_end IS NOT NULL
                 AND window_end >= ? AND window_start < ?""",
            (s, e),
        ).fetchall()
        n_items = conn.execute(
            "SELECT COUNT(*) FROM items WHERE published_at >= ? AND published_at < ?",
            (s, e),
        ).fetchone()[0]

    # run 구간들을 [s,e)로 클리핑 후 병합해 덮인 비율 계산
    lo, hi = datetime.fromisoformat(s), datetime.fromisoformat(e)
    ivs = []
    for r in runs:
        a = max(datetime.fromisoformat(r["window_start"]), lo)
        b = min(datetime.fromisoformat(r["window_end"]), hi)
        if a < b:
            ivs.append((a, b))
    ivs.sort()
    covered = timedelta(0)
    cur_a = cur_b = None
    for a, b in ivs:
        if cur_b is None or a > cur_b:
            if cur_b is not None:
                covered += cur_b - cur_a
            cur_a, cur_b = a, b
        else:
            cur_b = max(cur_b, b)
    if cur_b is not None:
        covered += cur_b - cur_a
    ratio = covered / (hi - lo) if hi > lo else 0.0

    if ratio >= 0.9:
        verdict = "ok"
        message = f"수집 커버리지 양호({ratio:.0%}) — 해당 기간 데이터 {n_items}건."
    elif ratio > 0:
        verdict = "partial"
        message = (f"이 기간의 약 {ratio:.0%}만 수집되었습니다(데이터 {n_items}건). "
                   "결과가 불완전할 수 있으니 '수집' 탭에서 보강하세요.")
    else:
        verdict = "none"
        message = "이 기간에는 수집 기록이 없습니다. '수집' 탭에서 데이터를 모아주세요."
    return {"verdict": verdict, "ratio": round(ratio, 3), "n_items": n_items,
            "window": {"start": s, "end": e}, "message": message}
