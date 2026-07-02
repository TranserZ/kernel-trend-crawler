"""1회성 마이그레이션 — 기존 DB에 published_at/thread_id 백필 + collection_runs 소급 기록.

사용법(프로젝트 루트에서):
  python -m agent.migrate

여러 번 실행해도 안전(멱등). 변경 전 DB를 *.pre-migrate.bak 으로 백업한다.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 직접 실행 지원

# Windows 콘솔(cp1252)에서 한글 출력 깨짐 방지
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import config
from db import get_conn, init_db, normalize_published, thread_key

BACKFILL_QUERY_MARK = "(backfill)"  # 소급 기록된 run 식별자


def backup_db():
    """마이그레이션 전 1회 백업. 이미 백업이 있으면 건너뜀."""
    src = config.DB_PATH
    if not src.exists():
        return None
    dst = src.with_suffix(".pre-migrate.bak")
    if dst.exists():
        return None
    shutil.copy2(src, dst)
    return dst


def backfill_items(conn):
    """published_at/thread_id 가 빈 행을 채운다. (처리 행 수, 파싱 실패 목록) 반환."""
    rows = conn.execute(
        "SELECT id, title, published FROM items "
        "WHERE published_at IS NULL OR thread_id IS NULL"
    ).fetchall()
    failed = []
    for r in rows:
        pub = normalize_published(r["published"])
        conn.execute(
            "UPDATE items SET published_at = COALESCE(published_at, ?), "
            "thread_id = COALESCE(thread_id, ?) WHERE id = ?",
            (pub, thread_key(r["title"]), r["id"]),
        )
        if r["published"] and not pub:
            failed.append((r["id"], r["published"]))
    return len(rows), failed


def record_backfill_runs(conn):
    """기존 데이터의 커버리지를 collection_runs 에 소급 기록(소스별 1건, 멱등)."""
    if conn.execute(
        "SELECT 1 FROM collection_runs WHERE query = ? LIMIT 1", (BACKFILL_QUERY_MARK,)
    ).fetchone():
        return 0
    made = 0
    for r in conn.execute(
        """SELECT source, COUNT(*) c,
                  MIN(published_at) lo, MAX(published_at) hi,
                  MIN(collected_at) t0, MAX(collected_at) t1
             FROM items WHERE published_at IS NOT NULL
            GROUP BY source"""
    ):
        conn.execute(
            """INSERT INTO collection_runs
                 (started_at, finished_at, source, days_back, query,
                  window_start, window_end, new_items, status)
               VALUES (?,?,?,NULL,?,?,?,?, 'ok')""",
            (r["t0"], r["t1"], r["source"], BACKFILL_QUERY_MARK, r["lo"], r["hi"], r["c"]),
        )
        made += 1
    return made


def print_summary(conn):
    total = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    parsed = conn.execute(
        "SELECT COUNT(*) FROM items WHERE published_at IS NOT NULL"
    ).fetchone()[0]
    threads = conn.execute(
        "SELECT COUNT(DISTINCT thread_id) FROM items WHERE thread_id IS NOT NULL"
    ).fetchone()[0]
    rate = 100.0 * parsed / total if total else 0.0
    print(f"items {total}건 | published_at 파싱 {parsed}건 ({rate:.1f}%) | 스레드 {threads}개")
    for r in conn.execute(
        "SELECT source, COUNT(*) c, MIN(published_at) lo, MAX(published_at) hi "
        "FROM items GROUP BY source"
    ):
        print(f"  [{r['source']}] {r['c']}건  {r['lo']} ~ {r['hi']}")
    runs = conn.execute("SELECT COUNT(*) FROM collection_runs").fetchone()[0]
    print(f"collection_runs {runs}건")


def main():
    bak = backup_db()
    if bak:
        print(f"백업 생성: {bak.name}")
    init_db()  # 누락 컬럼·테이블·인덱스 보강
    with get_conn() as conn:
        n, failed = backfill_items(conn)
        runs = record_backfill_runs(conn)
        print(f"백필 대상 {n}건 처리, 파싱 실패 {len(failed)}건, run 소급 기록 {runs}건")
        for item_id, raw in failed[:10]:
            print(f"  ! id={item_id} published={raw!r}")
        print_summary(conn)


if __name__ == "__main__":
    main()
