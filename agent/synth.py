"""브리핑 계층 — store 쿼리 결과를 LLM(Gemini/Claude, agent/llm.py)으로 서술형 한국어 브리핑화.

원칙: LLM에는 store가 뽑은 '증거 데이터'만 주고, 증거에 없는 사실은 쓰지 않게 한다.
API 키가 없거나 호출이 실패하면 LLM 없이 구조적 다이제스트(폴백)를 반환해
GUI/CLI가 끝까지 동작한다. 반환 형식: {"text", "llm": bool, "model", "note"}.

CLI:
  python -m agent.synth trends [--start 2026-06-29] [--end 2026-07-01]
  python -m agent.synth dev "Sean Christopherson"
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 직접 실행 지원

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from agent import llm, store

TREND_SYSTEM = """당신은 Linux 커널 개발 동향 분석가입니다.
입력으로 SQL 집계에서 나온 '증거 데이터'가 주어집니다. 오직 이 증거만 근거로,
커널을 잘 모르는 개발자도 이해할 수 있는 한국어 브리핑을 작성하세요.
증거에 없는 사실을 추측하거나 지어내지 마세요. 항목을 언급할 때는 제목을 그대로 인용하세요.

형식(마크다운):
## 한 줄 요지
## 핵심 트렌드 (3~5개)
- 각 트렌드: **무엇이** 일어나고 있는지, **왜 중요한지**, 근거가 된 항목·수치
## 주목할 패치·토론
- 증거의 주목 항목/활발한 스레드 중 의미 있는 것을 골라 짧게 해설
## 시사점
- 이 동향을 지켜보는 개발자에게 주는 한 문단 조언

주의: 커버리지 경고가 있으면 브리핑 서두에 데이터 한계를 한 줄로 밝히세요."""

DEV_SYSTEM = """당신은 Linux 커널 커뮤니티 분석가입니다.
입력은 특정 개발자의 활동을 SQL로 집계한 '증거 데이터'입니다. 오직 이 증거만 근거로,
이 개발자가 **무슨 update를 진행했고 어떤 아이디어를 제시했는지** 한국어 2~4문단으로 서술하세요.
- 주로 어느 서브시스템에서 활동하는지, 활동의 성격(버그수정/기능/RFC 등)
- RFC/discussion이 있으면 어떤 아이디어인지 구체적으로
- 다른 개발자와 주고받은 대화(스레드)가 있으면 그 맥락
증거에 없는 사실(경력, 소속 등)은 절대 추측하지 마세요."""


def available():
    return llm.available()


# ── 증거 데이터 직렬화 (LLM 입력이자 폴백 출력의 뼈대) ────────
def trend_evidence(t):
    w, cov = t["window"], t["coverage"]
    L = [f"기간: {w['start'] or '(전체)'} ~ {w['end'] or '(현재)'}",
         f"분석 항목: {t['total']}건, 평균 중요도: {t['importance_avg']}",
         f"커버리지: {cov['message']}",
         "",
         "[서브시스템별 건수] " + ", ".join(f"{k}({n})" for k, n in t["subsystems"]),
         "[카테고리 분포] " + ", ".join(f"{k}({n})" for k, n in t["categories"]),
         "[키워드 상위] " + ", ".join(f"{k}({n})" for k, n in t["keywords"]),
         "",
         "[주목 항목 — importance 상위]"]
    for it in t["top_items"][:25]:
        L.append(f"- (imp {it['importance']}) [{it['subsystem']}/{it['category']}] {it['title']}")
        if it["topic"]:
            L.append(f"    주제: {it['topic']}")
        if it["summary"]:
            L.append(f"    요약: {(it['summary'] or '')[:250]}")
    L.append("")
    L.append("[활발한 스레드 — 오간 대화]")
    for th in t["hot_threads"]:
        who = ", ".join(th["participants"][:5])
        L.append(f"- {th['title']} (메일 {th['n_msgs']}건, 참여 {th['n_authors']}명: {who})")
    return "\n".join(L)


def dev_evidence(d):
    st = d["stats"]
    L = [f"검색어: {d['query']}",
         f"매칭된 저자 표기: " + (", ".join(f"{a['author']}({a['n']}건)" for a in d["authors"]) or "(없음)"),
         f"총 활동: {d['total']}건, 기간: {(st['first_at'] or '?')[:10]} ~ {(st['last_at'] or '?')[:10]}",
         "[활동 서브시스템] " + ", ".join(f"{k}({n})" for k, n in st["subsystems"]),
         "[활동 성격] " + ", ".join(f"{k}({n})" for k, n in st["categories"]),
         "",
         "[진행한 update 목록(최신순 일부)]"]
    for it in d["items"][:30]:
        L.append(f"- {(it['published_at'] or '')[:10]} [{it['subsystem']}/{it['category']}] {it['title']}")
        if it["summary"]:
            L.append(f"    요약: {(it['summary'] or '')[:200]}")
    if d["ideas"]:
        L.append("")
        L.append("[제시한 아이디어 — RFC/토론]")
        for it in d["ideas"][:10]:
            L.append(f"- {it['title']}")
            if it["summary"]:
                L.append(f"    {(it['summary'] or '')[:250]}")
    if d["conversations"]:
        L.append("")
        L.append("[다른 개발자와의 대화 스레드]")
        for c in d["conversations"][:8]:
            L.append(f"- {c['title']} (메일 {c['n_msgs']}건, 상대: {', '.join(c['others'][:5])})")
    return "\n".join(L)


def _synth(system, evidence, fallback_title):
    """LLM 브리핑 시도 → 실패/키 없음이면 증거 다이제스트로 폴백."""
    if available():
        model = llm.synth_model()
        try:
            return {"text": llm.generate_text(system, evidence, model), "llm": True,
                    "model": model, "note": None}
        except Exception as e:  # 네트워크/한도 등 — GUI가 죽지 않게 폴백
            note = f"{llm.PROVIDER} 호출 실패({type(e).__name__}) — 구조 요약으로 대체합니다."
    else:
        note = f"{llm.missing_key_name()} 미설정 — LLM 브리핑 대신 구조 요약을 표시합니다."
    return {"text": f"### {fallback_title}\n```\n{evidence}\n```", "llm": False,
            "model": None, "note": note}


# ── 공개 API ─────────────────────────────────────────────────
def trend_briefing(start=None, end=None, top_n=20):
    """① 최신 기술 트렌드 브리핑 (가장 정교해야 하는 핵심 기능)."""
    t = store.get_trends(start, end, top_n=top_n)
    if t["total"] == 0:
        return {"text": "분석할 분류 데이터가 없습니다. 먼저 수집(collect)과 분류(classify)를 실행하세요.",
                "llm": False, "model": None, "note": t["coverage"]["message"]}
    return _synth(TREND_SYSTEM, trend_evidence(t), "트렌드 구조 요약(증거 데이터)")


def developer_comment(name, start=None, end=None):
    """③ 개발자 활동 서술."""
    d = store.search_developer(name, start, end)
    if d["total"] == 0:
        return {"text": f"'{name}' 으로 매칭되는 활동이 없습니다.", "llm": False,
                "model": None, "note": None}
    return _synth(DEV_SYSTEM, dev_evidence(d), f"{name} 활동 구조 요약(증거 데이터)")


def main():
    p = argparse.ArgumentParser(description="LLM 브리핑 CLI (Gemini/Claude — LLM_PROVIDER로 전환)")
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trends")
    t.add_argument("--start", default=None)
    t.add_argument("--end", default=None)
    t.add_argument("--top", type=int, default=20)
    d = sub.add_parser("dev")
    d.add_argument("name")
    d.add_argument("--start", default=None)
    d.add_argument("--end", default=None)

    args = p.parse_args()
    if args.cmd == "trends":
        r = trend_briefing(args.start, args.end, args.top)
    else:
        r = developer_comment(args.name, args.start, args.end)
    if r["note"]:
        print(f"[!] {r['note']}\n")
    print(r["text"])


if __name__ == "__main__":
    main()
