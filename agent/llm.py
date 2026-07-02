"""LLM provider 추상화 — classify.py(구조화 출력)·agent/synth.py(자유 텍스트) 공용.

config.LLM_PROVIDER 로 전환: 'gemini'(기본, 무료 티어) | 'anthropic'.
호출부(classify.py, agent/synth.py)는 이 모듈의 available()/generate_text()/
generate_structured() 만 알면 되고, 어느 provider가 활성인지는 신경 쓰지 않는다.
두 provider 모두 SDK는 실제로 쓰일 때만 import한다(미설치·미사용 시 에러 없음).
"""
import json

import config

# provider 정규화 — 'claude'는 anthropic의 별칭으로 허용, 그 외 오타는 gemini로 두되 경고.
_RAW_PROVIDER = config.LLM_PROVIDER
PROVIDER = "anthropic" if _RAW_PROVIDER in ("anthropic", "claude") else "gemini"
if _RAW_PROVIDER not in ("gemini", "anthropic", "claude"):
    print(f"[llm] 알 수 없는 LLM_PROVIDER={_RAW_PROVIDER!r} — 'gemini'로 동작합니다. "
          f"(가능한 값: gemini | anthropic)")


def available():
    """활성 provider의 API 키가 설정되어 있는지."""
    if PROVIDER == "anthropic":
        return bool(config.ANTHROPIC_API_KEY)
    return bool(config.GEMINI_API_KEY)


def missing_key_name():
    return "ANTHROPIC_API_KEY" if PROVIDER == "anthropic" else "GEMINI_API_KEY"


def classify_model():
    return config.CLASSIFY_MODEL if PROVIDER == "anthropic" else config.GEMINI_CLASSIFY_MODEL


def synth_model():
    return config.SYNTH_MODEL if PROVIDER == "anthropic" else config.GEMINI_SYNTH_MODEL


def generate_text(system, user, model, max_tokens=2500):
    """자유 텍스트 생성 → str. (agent/synth.py 브리핑용)"""
    fn = _anthropic_text if PROVIDER == "anthropic" else _gemini_text
    return fn(system, user, model, max_tokens)


def generate_structured(system, user, schema, model, max_tokens=8192):
    """schema(JSON Schema, 최상위 object)로 강제된 구조화 출력 → dict.

    반환값은 schema의 최상위 object 그대로(예: {"results": [...]}). (classify.py 분류용)
    기본 8192: 15건 배치의 한국어 요약이 실측 ~3천 토큰이라 4096은 잘림 위험이 있었다.
    """
    fn = _anthropic_structured if PROVIDER == "anthropic" else _gemini_structured
    return fn(system, user, schema, model, max_tokens)


# ── Gemini backend (google-genai) ─────────────────────────────
def _gemini_client():
    from google import genai
    return genai.Client(api_key=config.GEMINI_API_KEY)


def _gemini_thinking(model):
    """thinking 토큰이 max_output_tokens 예산을 잠식해 응답이 잘리는 걸 방지.

    이 작업은 근거 데이터가 주어진 서술/추출이라 추론 확장이 크게 필요치 않다.
    단, thinking_budget=0(완전 비활성)은 2.5-flash 계열만 지원한다 —
    2.5-pro(최소 128)나 gemini-3 계열에 0을 보내면 API가 요청을 거부하므로
    그 외 모델은 모델 기본값에 맡긴다(None).
    """
    from google.genai import types
    if model.startswith("gemini-2.5-flash"):
        return types.ThinkingConfig(thinking_budget=0)
    return None


def _gemini_finish_reason(resp):
    if resp.candidates:
        fr = resp.candidates[0].finish_reason
        return getattr(fr, "name", fr)
    return None


def _gemini_text(system, user, model, max_tokens):
    # client는 반드시 로컬 변수로 붙잡아둘 것: Client.__del__이 즉시 close()를 호출하므로
    # _gemini_client().models.generate_content(...) 처럼 체이닝하면 호출 도중 GC되어
    # "client has been closed" 에러가 난다.
    from google.genai import types
    client = _gemini_client()
    try:
        resp = client.models.generate_content(
            model=model,
            contents=user,
            config=types.GenerateContentConfig(
                system_instruction=system,
                max_output_tokens=max_tokens,
                thinking_config=_gemini_thinking(model),
            ),
        )
    finally:
        client.close()
    if not resp.text:
        raise RuntimeError(f"Gemini 응답이 비었습니다 (finish_reason={_gemini_finish_reason(resp)})")
    return resp.text.strip()


def _gemini_structured(system, user, schema, model, max_tokens):
    from google.genai import types
    client = _gemini_client()
    try:
        resp = client.models.generate_content(
            model=model,
            contents=user,
            config=types.GenerateContentConfig(
                system_instruction=system,
                max_output_tokens=max_tokens,
                thinking_config=_gemini_thinking(model),
                response_mime_type="application/json",
                response_schema=schema,
            ),
        )
    finally:
        client.close()
    finish = _gemini_finish_reason(resp)
    if not resp.text:
        raise RuntimeError(f"Gemini 응답이 비었습니다 (finish_reason={finish})")
    try:
        return json.loads(resp.text)
    except json.JSONDecodeError as e:
        # MAX_TOKENS 잘림 등 — 원인을 로그에서 바로 알 수 있게 finish_reason을 붙인다
        raise RuntimeError(
            f"Gemini JSON 파싱 실패 (finish_reason={finish}, 응답 {len(resp.text)}자)"
        ) from e


# ── Anthropic backend ────────────────────────────────────────
def _anthropic_client():
    from anthropic import Anthropic
    return Anthropic(api_key=config.ANTHROPIC_API_KEY)


def _anthropic_text(system, user, model, max_tokens):
    resp = _anthropic_client().messages.create(
        model=model, max_tokens=max_tokens, system=system,
        messages=[{"role": "user", "content": user}],
    )
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def _anthropic_structured(system, user, schema, model, max_tokens):
    tool = {"name": "submit", "description": "결과를 제출한다.", "input_schema": schema}
    resp = _anthropic_client().messages.create(
        model=model, max_tokens=max_tokens, system=system,
        tools=[tool], tool_choice={"type": "tool", "name": "submit"},
        messages=[{"role": "user", "content": user}],
    )
    for block in resp.content:
        if block.type == "tool_use" and block.name == "submit":
            return block.input
    return {}
