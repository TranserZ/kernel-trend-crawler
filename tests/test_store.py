"""agent/store.py 단위 테스트 — 임시 DB에 픽스처를 심고 쿼리 정확성을 검증.

달력 기준: 2026-06-29(월), 06-30(화), 07-01(수).
"""
import db
from agent import store


def _item(**kw):
    base = {
        "source": "lkml", "ext_id": None, "title": None, "author": None,
        "published": None, "url": "https://example.org/x", "subsystem": None,
        "excerpt": "", "body": None,
    }
    base.update(kw)
    return base


def _cls(**kw):
    base = {"subsystem": "general", "topic": "t", "category": "patch",
            "importance": 2, "tags": [], "summary": "s"}
    base.update(kw)
    return base


def seed(tmp_db):
    items = [
        _item(ext_id="m1", title="[PATCH] mm: fix page leak", author="Alice Kim",
              published="2026-06-29T10:00:00Z"),
        _item(ext_id="m2", title="Re: [PATCH] mm: fix page leak", author="Bob Lee",
              published="2026-06-29T12:00:00Z"),
        _item(ext_id="m3", title="[RFC] sched: deadline server rework", author="Alice Kim",
              published="2026-06-30T09:00:00Z"),
        _item(ext_id="m4", title="net: add foo offload", author="Carol Park",
              published="2026-07-01T09:00:00Z"),
        _item(source="lwn", ext_id="a1", title="Weekly kernel page", author="daroc",
              published="Tue, 30 Jun 2026 12:00:00 +0000"),
    ]
    cls = {
        "m1": _cls(subsystem="mm", category="bugfix", importance=4, tags=["mm", "leak"]),
        "m2": _cls(subsystem="mm", category="discussion", importance=3, tags=["mm"]),
        "m3": _cls(subsystem="sched", category="rfc", importance=5, tags=["sched"]),
        "m4": _cls(subsystem="net", category="feature", importance=2, tags=["net"]),
        "a1": _cls(subsystem="general", category="doc", importance=1),
    }
    with db.get_conn() as conn:
        for it in items:
            assert db.upsert_item(conn, it)
        ids = {r["ext_id"]: r["id"] for r in conn.execute("SELECT id, ext_id FROM items")}
        for ext, c in cls.items():
            db.save_classification(conn, ids[ext], c, "test")


# ── 시간 정규화 ──────────────────────────────────────────────
def test_to_utc_iso_bounds():
    assert store._to_utc_iso("2026-06-29") == "2026-06-29T00:00:00+00:00"
    # 날짜만 주어진 end 는 그 날을 포함(다음날 0시)
    assert store._to_utc_iso("2026-06-29", end=True) == "2026-06-30T00:00:00+00:00"
    assert store._to_utc_iso("2026-06-29T10:00:00Z") == "2026-06-29T10:00:00+00:00"
    assert store._to_utc_iso(None) is None


# ── ① 트렌드 ────────────────────────────────────────────────
def test_get_trends_aggregates(tmp_db):
    seed(tmp_db)
    t = store.get_trends()
    assert t["total"] == 5
    assert dict(t["subsystems"])["mm"] == 2
    assert t["top_items"][0]["importance"] == 5          # RFC sched가 최상위
    assert t["top_items"][0]["subsystem"] == "sched"
    hot = t["hot_threads"]
    assert len(hot) == 1                                  # mm 스레드만 2건 이상
    assert hot[0]["n_msgs"] == 2 and hot[0]["n_authors"] == 2
    assert hot[0]["participants"] == ["Alice Kim", "Bob Lee"]


def test_get_trends_window_filters(tmp_db):
    seed(tmp_db)
    t = store.get_trends(start="2026-06-30", end="2026-06-30")
    assert t["total"] == 2                                # m3 + a1 (화요일분)
    assert dict(t["categories"]) == {"rfc": 1, "doc": 1}


# ── ② 기간/요일 ─────────────────────────────────────────────
def test_period_range_inclusive_end(tmp_db):
    seed(tmp_db)
    p = store.get_period_activity("2026-06-29", "2026-06-29")
    assert p["total"] == 2
    assert p["daily"] == [("2026-06-29", 2)]
    assert p["threads"][0]["n_msgs"] == 2                 # Re: 가 같은 스레드로 묶임
    assert p["threads"][0]["n_authors"] == 2


def test_period_weekday_filter(tmp_db):
    seed(tmp_db)
    mon = store.get_period_activity(weekday=0)            # 월
    tue = store.get_period_activity(weekday=1)            # 화
    wed = store.get_period_activity(weekday=2)            # 수
    assert mon["total"] == 2
    assert tue["total"] == 2                              # m3 + lwn(a1)
    assert wed["total"] == 1


# ── ③ 개발자 검색 ───────────────────────────────────────────
def test_search_developer_case_insensitive(tmp_db):
    seed(tmp_db)
    r = store.search_developer("alice")
    assert r["total"] == 2
    assert [a["author"] for a in r["authors"]] == ["Alice Kim"]
    assert dict(r["stats"]["subsystems"]) == {"mm": 1, "sched": 1}
    assert len(r["ideas"]) == 1 and r["ideas"][0]["category"] == "rfc"
    # 대화: Bob이 답장한 mm 스레드가 잡혀야 함
    assert len(r["conversations"]) == 1
    assert r["conversations"][0]["others"] == ["Bob Lee"]


def test_search_developer_no_match(tmp_db):
    seed(tmp_db)
    r = store.search_developer("torvalds")
    assert r["total"] == 0 and r["authors"] == [] and r["conversations"] == []


# ── 커버리지 ────────────────────────────────────────────────
def _run(window_start, window_end):
    with db.get_conn() as conn:
        rid = db.start_run(conn, "lkml", 14, "s:PATCH")
        db.finish_run(conn, rid, 10, window_start, window_end)


def test_coverage_verdicts(tmp_db):
    seed(tmp_db)
    _run("2026-06-29T00:00:00+00:00", "2026-06-30T00:00:00+00:00")

    ok = store.coverage("2026-06-29", "2026-06-29")       # run이 완전히 덮음
    assert ok["verdict"] == "ok" and ok["ratio"] == 1.0 and ok["n_items"] == 2

    part = store.coverage("2026-06-29", "2026-06-30")     # 2일 중 1일만
    assert part["verdict"] == "partial" and abs(part["ratio"] - 0.5) < 0.01

    none = store.coverage("2026-07-10", "2026-07-11")
    assert none["verdict"] == "none" and none["n_items"] == 0


def test_coverage_all_data_mode(tmp_db):
    seed(tmp_db)
    c = store.coverage()
    assert c["verdict"] == "all-data" and c["n_items"] == 5


def test_coverage_merges_overlapping_runs(tmp_db):
    seed(tmp_db)
    _run("2026-06-29T00:00:00+00:00", "2026-06-29T18:00:00+00:00")
    _run("2026-06-29T12:00:00+00:00", "2026-06-30T00:00:00+00:00")
    c = store.coverage("2026-06-29", "2026-06-29")        # 겹치는 두 run 병합 → 100%
    assert c["verdict"] == "ok" and c["ratio"] == 1.0
