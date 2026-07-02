"""SQLite 저장 계층."""
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import config

# 테이블과 인덱스를 분리: 기존 DB는 ALTER로 컬럼을 보강한 "뒤"에야 인덱스를 만들 수 있다.
SCHEMA_TABLES = """
CREATE TABLE IF NOT EXISTS items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT NOT NULL,           -- 'lkml' | 'lwn'
    ext_id       TEXT NOT NULL UNIQUE,    -- message-id 또는 기사 URL(중복 방지 키)
    title        TEXT,
    author       TEXT,
    published    TEXT,                    -- 원본 게시 시각(원문 문자열)
    published_at TEXT,                    -- UTC ISO8601로 정규화(정렬/범위 쿼리용)
    thread_id    TEXT,                    -- 스레드 그룹키(제목 정규화 기반)
    url          TEXT,
    subsystem    TEXT,                    -- 제목에서 파싱한 서브시스템(lkml)
    excerpt      TEXT,                    -- 본문 발췌(요약/미리보기)
    body         TEXT,                    -- 원본 전체 본문(lkml raw, 분석용)
    collected_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS classifications (
    item_id       INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    subsystem     TEXT,
    topic         TEXT,
    category       TEXT,      -- patch|bugfix|feature|refactor|rfc|discussion|security|performance|doc|other
    importance    INTEGER,    -- 1~5
    tags          TEXT,       -- JSON 배열
    summary       TEXT,
    model         TEXT,
    classified_at TEXT
);

-- 수집 이력(커버리지 판단의 근거)
CREATE TABLE IF NOT EXISTS collection_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT,
    finished_at  TEXT,
    source       TEXT,        -- 'lkml' | 'lwn' | 'all'
    days_back    INTEGER,
    query        TEXT,
    window_start TEXT,        -- 수집된 published_at 최소
    window_end   TEXT,        -- 수집된 published_at 최대
    new_items    INTEGER,
    status       TEXT         -- running | ok | partial | failed
);
"""

SCHEMA_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_items_source       ON items(source);
CREATE INDEX IF NOT EXISTS idx_items_published_at ON items(published_at);
CREATE INDEX IF NOT EXISTS idx_items_author       ON items(author);
CREATE INDEX IF NOT EXISTS idx_items_thread       ON items(thread_id);
"""

# 스레드 그룹핑용 제목 정규화
_THREAD_REPLY_RE = re.compile(r"^((re|fwd|aw|fw)\s*:\s*)+", re.I)
_THREAD_TAG_RE = re.compile(r"\[[^\]]*\]")


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def normalize_published(raw):
    """원문 게시 시각 문자열 → UTC ISO8601. 실패 시 None.

    lkml(atom): '2026-07-01T03:06:05Z' / lwn(rss): 'Tue, 30 Jun 2026 17:53:49 +0000'
    """
    if not raw:
        return None
    s = str(raw).strip()
    dt = None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(s)
        except (TypeError, ValueError):
            return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def thread_key(title):
    """제목에서 Re:/Fwd:·[PATCH ...] 태그 제거 후 정규화한 스레드 그룹키."""
    if not title:
        return None
    s = _THREAD_REPLY_RE.sub("", title).strip()
    s = _THREAD_TAG_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s or None


@contextmanager
def get_conn():
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA_TABLES)
        # 기존 DB 마이그레이션: 누락 컬럼 추가 (인덱스 생성보다 먼저여야 함)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(items)")}
        for name in ("body", "published_at", "thread_id"):
            if name not in cols:
                conn.execute(f"ALTER TABLE items ADD COLUMN {name} TEXT")
        conn.executescript(SCHEMA_INDEXES)


def upsert_item(conn, item):
    """신규 삽입이면 True(증분 수집). 이미 있으면 무시하고 False."""
    row = {"body": None, **item}
    # 삽입 시 정규화 필드 계산
    row.setdefault("published_at", normalize_published(row.get("published")))
    row.setdefault("thread_id", thread_key(row.get("title")))
    row["collected_at"] = now_iso()
    cur = conn.execute(
        """INSERT OR IGNORE INTO items
             (source, ext_id, title, author, published, published_at, thread_id,
              url, subsystem, excerpt, body, collected_at)
           VALUES (:source, :ext_id, :title, :author, :published, :published_at, :thread_id,
                   :url, :subsystem, :excerpt, :body, :collected_at)""",
        row,
    )
    return cur.rowcount > 0


def unclassified_items(conn, limit=None):
    q = """SELECT i.* FROM items i
           LEFT JOIN classifications c ON c.item_id = i.id
           WHERE c.item_id IS NULL
           ORDER BY i.published_at DESC"""
    if limit:
        q += f" LIMIT {int(limit)}"
    return conn.execute(q).fetchall()


def save_classification(conn, item_id, data, model):
    conn.execute(
        """INSERT OR REPLACE INTO classifications
             (item_id, subsystem, topic, category, importance, tags, summary, model, classified_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            item_id,
            data.get("subsystem"),
            data.get("topic"),
            data.get("category"),
            data.get("importance"),
            json.dumps(data.get("tags", []), ensure_ascii=False),
            data.get("summary"),
            model,
            now_iso(),
        ),
    )


# ── 수집 이력(collection_runs) ────────────────────────────────
def start_run(conn, source, days_back, query):
    cur = conn.execute(
        """INSERT INTO collection_runs (started_at, source, days_back, query, status)
           VALUES (?,?,?,?, 'running')""",
        (now_iso(), source, days_back, query),
    )
    return cur.lastrowid


def finish_run(conn, run_id, new_items, window_start, window_end, status="ok"):
    conn.execute(
        """UPDATE collection_runs
              SET finished_at=?, new_items=?, window_start=?, window_end=?, status=?
            WHERE id=?""",
        (now_iso(), new_items, window_start, window_end, status, run_id),
    )