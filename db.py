"""SQLite 저장 계층."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT NOT NULL,           -- 'lkml' | 'lwn'
    ext_id       TEXT NOT NULL UNIQUE,    -- message-id 또는 기사 URL(중복 방지 키)
    title        TEXT,
    author       TEXT,
    published    TEXT,                    -- 원본 게시 시각(문자열)
    url          TEXT,
    subsystem    TEXT,                    -- 제목에서 파싱한 서브시스템(lkml)
    excerpt      TEXT,                    -- 본문 발췌(요약/미리보기)
    body         TEXT,                    -- 원본 전체 본문(lkml raw, 분석용)
    collected_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_source ON items(source);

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
"""


def now_iso():
    return datetime.now(timezone.utc).isoformat()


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
        conn.executescript(SCHEMA)
        # 기존 DB 마이그레이션: body 컬럼이 없으면 추가
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(items)")}
        if "body" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN body TEXT")


def upsert_item(conn, item):
    """신규 삽입이면 True(증분 수집). 이미 있으면 무시하고 False."""
    cur = conn.execute(
        """INSERT OR IGNORE INTO items
             (source, ext_id, title, author, published, url, subsystem, excerpt, body, collected_at)
           VALUES (:source, :ext_id, :title, :author, :published, :url, :subsystem, :excerpt, :body, :collected_at)""",
        {"body": None, **item, "collected_at": now_iso()},
    )
    return cur.rowcount > 0


def unclassified_items(conn, limit=None):
    q = """SELECT i.* FROM items i
           LEFT JOIN classifications c ON c.item_id = i.id
           WHERE c.item_id IS NULL
           ORDER BY i.published DESC"""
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