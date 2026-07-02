"""수집 오케스트레이션 — 기존 수집기(lore/lwn)를 감싸 collection_runs 이력을 남긴다.

CLI(main.py collect)와 GUI(수집 탭)가 같은 경로를 타므로 커버리지 판단이 항상 일관된다.
run 의 window 는 "이번에 크롤링으로 확인한 기간" = 가져온 항목(중복 포함)의
published_at 최소~최대. 중복이어도 그 기간을 훑었다는 사실은 커버리지에 유효하다.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 직접 실행 지원

import config
from collectors import lore, lwn
from db import (finish_run, get_conn, init_db, normalize_published,
                start_run, upsert_item)


def _collect_source(name, days_back, query, max_items, fetch_bodies):
    if name == "lkml":
        return lore.collect(days_back=days_back, max_items=max_items,
                            query_extra=query, fetch_bodies=fetch_bodies)
    if name == "lwn":
        return lwn.collect(max_items=max_items)
    raise ValueError(f"알 수 없는 소스: {name}")


def run_collect(days_back=None, query=None, max_items=None, fetch_bodies=None,
                sources=("lkml", "lwn"), progress=None):
    """수집 실행 + 이력 기록. 반환: {"total_new", "runs": [소스별 결과]}.

    progress: callable(str) — GUI/CLI 진행 메시지 표시용(선택).
    """
    say = progress or (lambda msg: print(msg, flush=True))
    days_back = days_back if days_back is not None else config.DAYS_BACK
    query = config.LORE_QUERY_EXTRA if query is None else query
    init_db()

    total_new, runs = 0, []
    for name in sources:
        say(f"[{name}] 수집 중 ...")
        with get_conn() as conn:
            rid = start_run(conn, name, days_back,
                            query if name == "lkml" else "(rss)")
        try:
            items = _collect_source(name, days_back, query, max_items, fetch_bodies)
        except Exception as e:
            with get_conn() as conn:
                finish_run(conn, rid, 0, None, None, status="failed")
            say(f"  ! {name} 수집 실패: {e}")
            runs.append({"source": name, "status": "failed", "error": str(e),
                         "fetched": 0, "new": 0})
            continue

        new = 0
        pubs = []
        with get_conn() as conn:
            for it in items:
                if upsert_item(conn, it):
                    new += 1
                pa = normalize_published(it.get("published"))
                if pa:
                    pubs.append(pa)
            finish_run(conn, rid, new,
                       min(pubs) if pubs else None,
                       max(pubs) if pubs else None, status="ok")
        say(f"  {name}: 수신 {len(items)}건, 신규 {new}건")
        total_new += new
        runs.append({"source": name, "status": "ok", "fetched": len(items),
                     "new": new,
                     "window_start": min(pubs) if pubs else None,
                     "window_end": max(pubs) if pubs else None})

    say(f"완료 — 신규 {total_new}건 저장 (DB: {config.DB_PATH})")
    return {"total_new": total_new, "runs": runs}


if __name__ == "__main__":
    run_collect()
