"""분류 Agent — Claude API로 각 항목을 서브시스템/카테고리/중요도로 분류.

API 키가 없으면 휴리스틱 폴백으로 파이프라인이 끝까지 동작한다.
"""
import json
import re

import config
from db import get_conn, save_classification, unclassified_items

SYSTEM_PROMPT = """당신은 Linux 커널 개발 동향을 분석하는 분류 전문가입니다.
입력으로 LKML 메일 또는 LWN 기사 목록이 주어집니다.
각 항목마다 submit_classifications 도구를 사용해 아래 필드를 채우세요.

- id: 입력에 주어진 정수 id를 그대로
- subsystem: 관련 커널 서브시스템 (예: mm, net, sched, fs, bpf, rcu, drm/gpu, arm64, x86, io_uring). 불명확하면 "general"
- topic: 한 줄 주제 (한국어)
- category: patch, bugfix, feature, refactor, rfc, discussion, security, performance, doc, other 중 하나
- importance: 1~5 정수 (5 = 커널 전반에 큰 영향)
- tags: 영어 키워드 배열 (최대 5개)
- summary: 2~3문장 한국어 요약

반드시 입력의 모든 항목을 분류하세요."""

TOOL = {
    "name": "submit_classifications",
    "description": "분류 결과를 제출한다.",
    "input_schema": {
        "type": "object",
        "properties": {
            "results": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "subsystem": {"type": "string"},
                        "topic": {"type": "string"},
                        "category": {
                            "type": "string",
                            "enum": ["patch", "bugfix", "feature", "refactor", "rfc",
                                     "discussion", "security", "performance", "doc", "other"],
                        },
                        "importance": {"type": "integer", "minimum": 1, "maximum": 5},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "summary": {"type": "string"},
                    },
                    "required": ["id", "subsystem", "category", "importance", "summary"],
                },
            }
        },
        "required": ["results"],
    },
}

_CATEGORY_HINTS = [
    ("security", ("cve", "vulnerab", "security", "exploit", "kaslr")),
    ("bugfix", ("fix", "bug", "regression", "revert", "warning", "oops", "leak")),
    ("performance", ("perf", "optimiz", "speedup", "latency", "throughput", "faster")),
    ("doc", ("doc", "documentation", "readme")),
    ("rfc", ("rfc",)),
    ("feature", ("add", "introduce", "support", "new ", "enable")),
]


# 키워드 추출 시 제외할 흔한 단어(패치 메타/불용어)
_STOP = {
    "the", "a", "an", "for", "to", "of", "in", "on", "and", "or", "with",
    "patch", "re", "fwd", "add", "fix", "fixes", "support", "use", "using",
    "remove", "update", "new", "from", "not", "set", "get", "make", "series",
    "next", "linus", "linux", "kernel", "git", "pull", "request", "part",
}
_WORD_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_\-/]{2,}")
_TAG_RE = re.compile(r"\[[^\]]*\]")
# 키워드 표기 변형 정규화(중복 집계 방지)
_KW_ALIASES = {"risc-v": "riscv", "risc_v": "riscv"}


def _norm_kw(w):
    return _KW_ALIASES.get(w, w)


def _keywords(item, limit=5):
    """제목에서 대표 키워드 추출(휴리스틱). 서브시스템을 우선 포함."""
    kws = []
    if item["subsystem"]:
        kws.append(_norm_kw(item["subsystem"].lower()))
    text = _TAG_RE.sub(" ", item["title"] or "")
    for w in _WORD_RE.findall(text.lower()):
        w = _norm_kw(w)
        if w in _STOP or w in kws:
            continue
        kws.append(w)
        if len(kws) >= limit:
            break
    return kws


def _fallback(item):
    """LLM 없이 제목 키워드로 대략 분류."""
    title = (item["title"] or "").lower()
    category = "patch" if item["source"] == "lkml" else "discussion"
    for cat, kws in _CATEGORY_HINTS:
        if any(k in title for k in kws):
            category = cat
            break
    return {
        "subsystem": item["subsystem"] or "general",
        "topic": item["title"],
        "category": category,
        "importance": 2,
        "tags": _keywords(item),
        "summary": item["excerpt"] or item["title"],
    }


def _content_for(it, limit):
    """분석 입력: 원본 본문이 있으면 우선, 없으면 발췌."""
    body = it["body"] if "body" in it.keys() else None
    return (body or it["excerpt"] or "")[:limit]


def _payload(items):
    return [{
        "id": it["id"],
        "source": it["source"],
        "title": it["title"],
        "subsystem_hint": it["subsystem"],
        "content": _content_for(it, 1800),
    } for it in items]


def classify_all(limit=None):
    with get_conn() as conn:
        pending = unclassified_items(conn, limit=limit)
    if not pending:
        print("분류할 신규 항목이 없습니다.")
        return 0

    if not config.ANTHROPIC_API_KEY:
        print(f"[휴리스틱] ANTHROPIC_API_KEY 미설정 → 폴백 분류 {len(pending)}건")
        with get_conn() as conn:
            for it in pending:
                save_classification(conn, it["id"], _fallback(it), "heuristic")
        return len(pending)

    from anthropic import Anthropic
    client = Anthropic(api_key=config.ANTHROPIC_API_KEY)
    model = config.CLASSIFY_MODEL
    batch = config.CLASSIFY_BATCH_SIZE
    by_id = {it["id"]: it for it in pending}
    done = 0

    for i in range(0, len(pending), batch):
        chunk = pending[i:i + batch]
        user = "다음 항목들을 분류하세요:\n" + json.dumps(_payload(chunk), ensure_ascii=False)
        resp = client.messages.create(
            model=model,
            max_tokens=4096,
            system=SYSTEM_PROMPT,
            tools=[TOOL],
            tool_choice={"type": "tool", "name": "submit_classifications"},
            messages=[{"role": "user", "content": user}],
        )
        results = []
        for block in resp.content:
            if block.type == "tool_use" and block.name == "submit_classifications":
                results = block.input.get("results", [])

        with get_conn() as conn:
            for r in results:
                if r.get("id") in by_id:
                    save_classification(conn, r["id"], r, model)
                    done += 1
            # 응답 누락분은 폴백으로 보완
            returned_ids = {r.get("id") for r in results}
            for it in chunk:
                if it["id"] not in returned_ids:
                    save_classification(conn, it["id"], _fallback(it), "heuristic")
                    done += 1
        print(f"  분류 {min(i + batch, len(pending))}/{len(pending)} ...")

    return done