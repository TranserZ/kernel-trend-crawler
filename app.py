"""Streamlit GUI — ① 트렌드 대시보드 ② 기간·요일 조회 ③ 개발자 검색 ④ 수집 관리.

실행: streamlit run app.py
"""
import datetime as dt

import altair as alt
import pandas as pd
import streamlit as st

import config
from agent import llm, store, synth
from agent.collect import run_collect

# ── 차트 팔레트 (dataviz 검증 팔레트 · light) ─────────────────
ACCENT = "#2a78d6"      # categorical slot 1 (blue) — 단일 시리즈 차트 공통
INK = "#52514e"
INK_MUTED = "#898781"
GRID = "#e1e0d9"

WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]

st.set_page_config(page_title="Kernel Trend Agent", page_icon="🐧", layout="wide")


# ── 공통 컴포넌트 ────────────────────────────────────────────
def hbar(pairs, cat_title, value_title="건수"):
    """단일 시리즈 수평 순위 바 — 단일 색상, 툴팁, 절제된 그리드."""
    if not pairs:
        st.caption("표시할 데이터가 없습니다.")
        return
    df = pd.DataFrame(pairs, columns=["name", "n"])
    ch = (
        alt.Chart(df)
        .mark_bar(color=ACCENT, cornerRadiusEnd=4)
        .encode(
            x=alt.X("n:Q", title=None,
                    axis=alt.Axis(grid=True, gridColor=GRID, labelColor=INK_MUTED,
                                  tickColor=GRID, domain=False, format="d")),
            y=alt.Y("name:N", sort="-x", title=None,
                    axis=alt.Axis(labelColor=INK, labelLimit=170,
                                  domain=False, ticks=False)),
            tooltip=[alt.Tooltip("name:N", title=cat_title),
                     alt.Tooltip("n:Q", title=value_title)],
        )
        .properties(height=max(150, 25 * len(df)))
    )
    st.altair_chart(ch, width="stretch", theme=None)


def daily_bar(pairs):
    """일자별 활동량 — 단일 색상 세로 바."""
    if not pairs:
        st.caption("표시할 데이터가 없습니다.")
        return
    df = pd.DataFrame(pairs, columns=["date", "n"])
    ch = (
        alt.Chart(df)
        .mark_bar(color=ACCENT, cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
        .encode(
            x=alt.X("date:N", title=None,
                    axis=alt.Axis(labelColor=INK_MUTED, tickColor=GRID, domain=False)),
            y=alt.Y("n:Q", title=None,
                    axis=alt.Axis(grid=True, gridColor=GRID, labelColor=INK_MUTED,
                                  domain=False, format="d")),
            tooltip=[alt.Tooltip("date:N", title="날짜"),
                     alt.Tooltip("n:Q", title="건수")],
        )
        .properties(height=200)
    )
    st.altair_chart(ch, width="stretch", theme=None)


def coverage_banner(cov):
    v = cov["verdict"]
    if v == "ok":
        st.success(cov["message"], icon="✅")
    elif v == "partial":
        st.warning(cov["message"], icon="⚠️")
    elif v == "none":
        st.error(cov["message"], icon="🚫")
    else:  # all-data
        st.info(cov["message"], icon="📚")


def items_table(items, height=380):
    if not items:
        st.caption("항목이 없습니다.")
        return
    df = pd.DataFrame([{
        "게시(UTC)": (it["published_at"] or "")[:16].replace("T", " "),
        "중요도": it["importance"],
        "서브시스템": it["subsystem"],
        "분류": it["category"],
        "제목": it["title"],
        "작성자": it["author"],
        "링크": it["url"],
    } for it in items])
    st.dataframe(
        df, height=height, hide_index=True, width="stretch",
        column_config={
            "링크": st.column_config.LinkColumn("링크", display_text="열기"),
            "중요도": st.column_config.NumberColumn(format="%d"),
        },
    )


def briefing_block(cache_key, make_briefing, button_label):
    """LLM 브리핑 버튼 + 세션 캐시 + 폴백 안내."""
    cache = st.session_state.setdefault("briefings", {})
    if st.button(button_label, key=f"btn:{cache_key}", type="primary"):
        with st.spinner("브리핑 생성 중 ..."):
            cache[cache_key] = make_briefing()
    r = cache.get(cache_key)
    if r:
        if r["note"]:
            st.info(r["note"], icon="ℹ️")
        st.markdown(r["text"])
        if r["llm"]:
            st.caption(f"모델: {r['model']}")


def period_picker(prefix, stats):
    """기간 프리셋 + 직접 지정. (start, end) date 반환(전체면 None)."""
    preset = st.radio(
        "기간", ["전체", "최근 3일", "최근 7일", "직접 지정"],
        horizontal=True, key=f"{prefix}:preset",
    )
    today = dt.date.today()
    if preset == "전체":
        return None, None
    if preset == "최근 3일":
        return today - dt.timedelta(days=2), today
    if preset == "최근 7일":
        return today - dt.timedelta(days=6), today
    d0 = dt.date.fromisoformat((stats["data_start"] or str(today))[:10])
    d1 = dt.date.fromisoformat((stats["data_end"] or str(today))[:10])
    sel = st.date_input("범위 선택", (d0, d1), key=f"{prefix}:range")
    if isinstance(sel, tuple) and len(sel) == 2:
        return sel[0], sel[1]
    return (sel if isinstance(sel, dt.date) else d0), d1


# ── 사이드바: DB 현황 ────────────────────────────────────────
stats = store.db_stats()
with st.sidebar:
    st.title("🐧 Kernel Trend Agent")
    st.caption("LKML·LWN 수집 데이터 기반 커널 트렌드 에이전트")
    st.metric("보유 항목", f"{stats['total']}건")
    src = " · ".join(f"{k} {v}" for k, v in stats["by_source"].items())
    st.caption(f"소스: {src or '없음'}")
    if stats["data_start"]:
        st.caption(f"데이터 기간(UTC): {stats['data_start'][:10]} ~ {stats['data_end'][:10]}")
    if stats["unclassified"]:
        st.warning(f"미분류 {stats['unclassified']}건 — 수집 탭에서 분류를 실행하세요.")
    st.divider()
    if synth.available():
        st.caption(f"🤖 브리핑 provider: `{llm.PROVIDER}` · 모델: `{llm.synth_model()}`")
    else:
        st.caption(f"🔑 {llm.missing_key_name()} 미설정 — 브리핑은 구조 요약으로 폴백됩니다. "
                   f"`.env`에 키를 넣으면 {llm.PROVIDER} 브리핑이 켜집니다.")

tab_trend, tab_period, tab_dev, tab_collect = st.tabs(
    ["📈 트렌드", "🗓️ 기간·요일", "👤 개발자", "📥 수집"])


# ── ① 트렌드 대시보드 ────────────────────────────────────────
with tab_trend:
    start, end = period_picker("trend", stats)
    t = store.get_trends(start, end)
    coverage_banner(t["coverage"])

    c1, c2, c3 = st.columns(3)
    c1.metric("분석 항목", f"{t['total']}건")
    c2.metric("평균 중요도", t["importance_avg"] if t["importance_avg"] is not None else "—")
    c3.metric("활발한 스레드", f"{len(t['hot_threads'])}개")

    if t["total"]:
        st.subheader("🤖 트렌드 브리핑")
        briefing_block(
            f"trend:{start}:{end}",
            lambda: synth.trend_briefing(start, end),
            f"{llm.PROVIDER.title()} 브리핑 생성",
        )
        st.divider()

        col1, col2 = st.columns(2)
        with col1:
            st.subheader("활발한 서브시스템")
            hbar(t["subsystems"], "서브시스템")
        with col2:
            st.subheader("카테고리 분포")
            hbar(t["categories"], "카테고리")
        st.subheader("키워드 상위")
        hbar(t["keywords"], "키워드")

        st.subheader(f"주목 항목 — importance 상위 {len(t['top_items'])}건")
        items_table(t["top_items"])

        if t["hot_threads"]:
            st.subheader("활발한 스레드 (오간 대화)")
            for th in t["hot_threads"]:
                who = ", ".join(th["participants"][:5])
                with st.expander(
                        f"💬 {th['title']}  — 메일 {th['n_msgs']}건 · 참여 {th['n_authors']}명"):
                    st.caption(f"참여자: {who}")
                    st.caption(f"기간: {th['first_at'][:16]} ~ {th['last_at'][:16]} (UTC)")
                    if th["url"]:
                        st.markdown(f"[스레드 열기]({th['url']})")
    else:
        st.info("분류된 데이터가 없습니다. '수집' 탭에서 수집과 분류를 실행하세요.")


# ── ② 기간·요일 조회 ─────────────────────────────────────────
with tab_period:
    start, end = period_picker("period", stats)
    wd_label = st.selectbox("요일 필터", ["전체"] + [f"{w}요일" for w in WEEKDAYS])
    weekday = None if wd_label == "전체" else WEEKDAYS.index(wd_label[0])

    p = store.get_period_activity(start, end, weekday=weekday)
    coverage_banner(p["coverage"])

    c1, c2 = st.columns(2)
    c1.metric("해당 조건 항목", f"{p['total']}건")
    c2.metric("스레드(대화 묶음)", f"{len(p['threads'])}개")

    if p["total"]:
        st.subheader("일자별 활동량")
        daily_bar(p["daily"])

        st.subheader("무슨 update/대화가 오갔나 — 스레드별")
        multi = [th for th in p["threads"] if th["n_msgs"] >= 2]
        single = [th for th in p["threads"] if th["n_msgs"] == 1]
        for th in multi[:30]:
            with st.expander(
                    f"💬 {th['title']}  — 메일 {th['n_msgs']}건 · 참여 {th['n_authors']}명"):
                st.caption(f"참여자: {', '.join(th['participants'][:8])}")
                items_table(th["msgs"], height=min(300, 60 + 36 * th["n_msgs"]))
        if single:
            with st.expander(f"단건 항목 {len(single)}건 (답장 없는 개별 메일/기사)"):
                items_table([th["msgs"][0] for th in single])
    else:
        st.info("이 조건에 해당하는 데이터가 없습니다.")


# ── ③ 개발자 검색 ────────────────────────────────────────────
with tab_dev:
    name = st.text_input("개발자 이름/이메일 (부분 일치)", key="dev:name",
                         placeholder="예: Sean Christopherson, torvalds, koong ...")
    if name.strip():
        d = store.search_developer(name.strip())
        if d["total"] == 0:
            st.warning(f"'{name}' 으로 매칭되는 활동이 없습니다. "
                       "수집 범위를 넓히거나 다른 표기로 검색해보세요.")
        else:
            if len(d["authors"]) > 1:
                st.caption("매칭된 표기: " +
                           ", ".join(f"{a['author']}({a['n']}건)" for a in d["authors"]))
            c1, c2, c3 = st.columns(3)
            c1.metric("활동", f"{d['total']}건")
            c2.metric("아이디어(RFC/토론)", f"{len(d['ideas'])}건")
            c3.metric("참여한 대화", f"{len(d['conversations'])}개")
            st.caption(f"활동 기간(UTC): {(d['stats']['first_at'] or '?')[:10]}"
                       f" ~ {(d['stats']['last_at'] or '?')[:10]}")

            st.subheader("🤖 활동 요약")
            briefing_block(
                f"dev:{name.strip().lower()}",
                lambda: synth.developer_comment(name.strip()),
                f"{llm.PROVIDER.title()} 활동 요약 생성",
            )
            st.divider()

            col1, col2 = st.columns(2)
            with col1:
                st.subheader("활동 서브시스템")
                hbar(d["stats"]["subsystems"], "서브시스템")
            with col2:
                st.subheader("활동 성격")
                hbar(d["stats"]["categories"], "카테고리")

            st.subheader("진행한 update")
            items_table(d["items"])

            if d["ideas"]:
                st.subheader("제시한 아이디어 (RFC/토론)")
                items_table(d["ideas"], height=200)

            if d["conversations"]:
                st.subheader("다른 개발자와의 대화")
                for c in d["conversations"][:15]:
                    with st.expander(
                            f"💬 {c['title']}  — 메일 {c['n_msgs']}건 · 상대: "
                            f"{', '.join(c['others'][:4])}"):
                        df = pd.DataFrame([{
                            "시각(UTC)": (m["published_at"] or "")[:16].replace("T", " "),
                            "작성자": m["author"], "제목": m["title"], "링크": m["url"],
                        } for m in c["msgs"]])
                        st.dataframe(
                            df, hide_index=True, width="stretch",
                            column_config={"링크": st.column_config.LinkColumn(
                                "링크", display_text="열기")},
                        )
    else:
        st.info("개발자 이름을 입력하면 진행한 update, 제시한 아이디어, "
                "참여한 대화를 보여드립니다.")


# ── ④ 수집 관리 ──────────────────────────────────────────────
with tab_collect:
    st.subheader("새 데이터 수집")
    with st.form("collect_form"):
        c1, c2, c3 = st.columns(3)
        days_back = c1.number_input("최근 N일 (lkml)", 1, 60, config.DAYS_BACK)
        max_items = c2.number_input("소스별 최대 건수", 10, 2000,
                                    config.MAX_ITEMS_PER_SOURCE, step=10)
        query = c3.text_input("lore 검색 필터", config.LORE_QUERY_EXTRA,
                              help="예: s:PATCH(제목에 PATCH), nf:net, s:mm — 비우면 전체")
        fetch_bodies = st.checkbox(
            "본문(full body)까지 수집 — 분석 품질↑, 항목당 약 2초 소요", value=False)
        auto_classify = st.checkbox("수집 후 자동 분류 실행", value=True)
        est = int(max_items * config.RATE_LIMIT_SECONDS) if fetch_bodies else 10
        st.caption(f"예상 소요: 약 {est}초 이상 (요청 간 {config.RATE_LIMIT_SECONDS}초 예의 지연)")
        submitted = st.form_submit_button("📥 수집 시작", type="primary")

    if submitted:
        with st.status("수집 실행 중 ...", expanded=True) as status:
            res = run_collect(
                days_back=int(days_back), query=query, max_items=int(max_items),
                fetch_bodies=fetch_bodies, progress=st.write,
            )
            if auto_classify:
                st.write("분류 실행 중 ...")
                from classify import classify_all
                n = classify_all()
                st.write(f"분류 완료 — {n}건")
            ok = all(r["status"] == "ok" for r in res["runs"])
            status.update(
                label=f"수집 {'완료' if ok else '일부 실패'} — 신규 {res['total_new']}건",
                state="complete" if ok else "error",
            )
        st.rerun()  # 사이드바/커버리지 최신화

    if stats["unclassified"]:
        st.subheader("분류 대기")
        st.write(f"미분류 {stats['unclassified']}건이 있습니다. "
                 "분류해야 트렌드 집계에 반영됩니다.")
        if not llm.available():
            st.caption(f"{llm.missing_key_name()}가 없으면 휴리스틱 분류(중요도 일괄 2)로 동작합니다.")
        if st.button("🏷️ 지금 분류 실행"):
            with st.spinner("분류 중 ..."):
                from classify import classify_all
                n = classify_all()
            st.success(f"분류 완료 — {n}건")
            st.rerun()

    st.subheader("수집 이력")
    runs = store.list_runs(20)
    if runs:
        df = pd.DataFrame([{
            "실행": (r["started_at"] or "")[:16].replace("T", " "),
            "소스": r["source"],
            "상태": r["status"],
            "신규": r["new_items"],
            "수집 구간 시작": (r["window_start"] or "")[:16].replace("T", " "),
            "수집 구간 끝": (r["window_end"] or "")[:16].replace("T", " "),
            "쿼리": r["query"],
        } for r in runs])
        st.dataframe(df, hide_index=True, width="stretch")
    else:
        st.caption("아직 수집 이력이 없습니다.")
