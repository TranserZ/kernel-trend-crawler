"""오케스트레이터 — 수집 → 저장 → 분류 → 트렌드 리포트.

사용법:
  python main.py collect              # 두 소스 수집(증분)
  python main.py classify             # 미분류 항목 분류(Claude Agent)
  python main.py report               # 트렌드 리포트 출력
  python main.py all                  # collect + classify + report
"""
import argparse
import json
import re
import sys
from collections import Counter

# Windows 콘솔(cp1252)에서 한글 출력 깨짐 방지
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

import config
from collectors import lore, lwn
from db import get_conn, init_db


def cmd_collect(args):
    init_db()
    total_new = 0
    for name, mod in (("lkml", lore), ("lwn", lwn)):
        print(f"[{name}] 수집 중 ...")
        try:
            items = mod.collect()
        except Exception as e:
            print(f"  ! {name} 수집 실패: {e}")
            continue
        new = 0
        with get_conn() as conn:
            for it in items:
                if _upsert(conn, it):
                    new += 1
        print(f"  {name}: 수신 {len(items)}건, 신규 {new}건")
        total_new += new
    print(f"완료 — 신규 {total_new}건 저장 (DB: {config.DB_PATH})")


def _upsert(conn, item):
    from db import upsert_item
    return upsert_item(conn, item)


def cmd_classify(args):
    from classify import classify_all
    init_db()
    n = classify_all(limit=args.limit)
    print(f"분류 완료 — {n}건")


_QUOTE_RE = re.compile(r"^\s*>")
_WROTE_RE = re.compile(r"^\s*On .+ wrote:\s*$")
_SIG_RE = re.compile(r"^-- $")


def _clean_body(text, limit=900):
    """리포트 표시용: 인용(>)·서명·과도한 공백 제거 후 앞부분 발췌."""
    if not text:
        return ""
    lines = []
    for ln in text.splitlines():
        if _QUOTE_RE.match(ln) or _WROTE_RE.match(ln):
            continue
        if _SIG_RE.match(ln):  # 서명 구분선 이후는 생략
            break
        lines.append(ln.rstrip())
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(out) > limit:
        out = out[:limit].rstrip() + " …"
    return out


def cmd_report(args):
    from datetime import datetime

    with get_conn() as conn:
        rows = conn.execute(
            """SELECT i.source, i.title, i.url, i.author, i.published, i.excerpt, i.body,
                      c.subsystem, c.category, c.importance, c.topic, c.tags, c.summary
               FROM items i JOIN classifications c ON c.item_id = i.id"""
        ).fetchall()

    if not rows:
        print("리포트할 분류 데이터가 없습니다. 먼저 collect + classify 를 실행하세요.")
        return

    subsys = Counter(r["subsystem"] or "general" for r in rows)
    cats = Counter(r["category"] or "other" for r in rows)
    tags = Counter()
    for r in rows:
        try:
            for t in json.loads(r["tags"] or "[]"):
                if t:
                    tags[t.lower()] += 1
        except Exception:
            pass
    top = sorted(rows, key=lambda r: (r["importance"] or 0), reverse=True)[:args.top]

    # ── 가벼운 텍스트 리포트 생성 ────────────────────────────
    L = []
    L.append("=" * 60)
    L.append(f" Linux 커널 개발 트렌드 리포트")
    L.append(f" 생성: {datetime.now().strftime('%Y-%m-%d %H:%M')}   분석 항목: {len(rows)}건")
    L.append("=" * 60)

    L.append("\n[활발한 서브시스템 TOP 15]")
    for name, n in subsys.most_common(15):
        L.append(f"  {n:4d}  {name}")

    L.append("\n[카테고리 분포]")
    for name, n in cats.most_common():
        L.append(f"  {n:4d}  {name}")

    L.append("\n[키워드 TOP 20]")
    if tags:
        for name, n in tags.most_common(20):
            L.append(f"  {n:4d}  {name}")
    else:
        L.append("  (키워드 없음)")

    L.append(f"\n[주목할 항목 — importance 상위 {len(top)}건]")
    for i, r in enumerate(top, 1):
        L.append("")
        L.append(f"  {i}. [imp {r['importance']}] ({r['subsystem']} / {r['category']}) {r['title']}")
        meta = " | ".join(x for x in (r["author"], r["published"]) if x)
        if meta:
            L.append(f"     작성: {meta}")
        if r["topic"]:
            L.append(f"     주제: {r['topic']}")
        if r["summary"]:
            L.append(f"     요약: {r['summary']}")
        body = _clean_body(r["body"]) or (r["excerpt"] or "")
        if body:
            L.append("     본문:")
            for bl in body.splitlines():
                L.append(f"       {bl}")
        L.append(f"     링크: {r['url']}")
    text = "\n".join(L) + "\n"

    # 저장 위치
    if args.out:
        out_path = config.BASE_DIR / args.out
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        out_path = config.BASE_DIR / "reports" / f"trend_report_{stamp}.txt"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")

    print(text)
    print(f"리포트 저장: {out_path}")


def cmd_all(args):
    cmd_collect(args)
    cmd_classify(args)
    cmd_report(args)


def main():
    p = argparse.ArgumentParser(description="Linux 커널 개발 트렌드 크롤러+분류 Agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("collect")
    c = sub.add_parser("classify")
    c.add_argument("--limit", type=int, default=None)
    r = sub.add_parser("report")
    r.add_argument("--top", type=int, default=40, help="주목할 항목 개수(기본 40)")
    r.add_argument("--out", type=str, default=None, help="저장 경로(기본 reports/trend_report_<시각>.txt)")
    a = sub.add_parser("all")
    a.add_argument("--limit", type=int, default=None)
    a.add_argument("--top", type=int, default=40)
    a.add_argument("--out", type=str, default=None)

    args = p.parse_args()
    {"collect": cmd_collect, "classify": cmd_classify,
     "report": cmd_report, "all": cmd_all}[args.cmd](args)


if __name__ == "__main__":
    main()