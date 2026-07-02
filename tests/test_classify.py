import db
from classify import classify_all


def test_classify_falls_back_to_heuristic_when_llm_key_is_missing(tmp_db, monkeypatch):
    with db.get_conn() as conn:
        assert db.upsert_item(conn, {
            "source": "lkml",
            "ext_id": "fallback-1",
            "title": "mm: fix a leak in page allocator",
            "author": "Tester",
            "published": "2026-07-01T00:00:00Z",
            "url": "https://example.org/fallback-1",
            "subsystem": "mm",
            "excerpt": "Fix a memory leak.",
            "body": None,
        })

    import classify
    monkeypatch.setattr(classify.llm, "available", lambda: False)
    monkeypatch.setattr(classify.llm, "missing_key_name", lambda: "GEMINI_API_KEY")

    assert classify_all() == 1

    with db.get_conn() as conn:
        row = conn.execute(
            """SELECT c.model, c.subsystem, c.category, c.importance
                 FROM classifications c
                 JOIN items i ON i.id = c.item_id
                WHERE i.ext_id = ?""",
            ("fallback-1",),
        ).fetchone()

    assert row["model"] == "heuristic"
    assert row["subsystem"] == "mm"
    assert row["category"] == "bugfix"
    assert row["importance"] == 2

