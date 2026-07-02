# kernel-trend-crawler

Linux 커널 **최신 개발 트렌드 분석**을 위한 데이터 수집 + 분류 파이프라인 + **에이전트 GUI**.

- **수집 대상**
  - `lore.kernel.org/lkml/` — LKML 메일링 리스트 (public-inbox **Atom 검색 피드** 사용, HTML 크롤링 X)
  - `lwn.net` — 공개 **RSS 헤드라인** (유료 기사 본문은 수집하지 않음)
- **저장**: SQLite (`data/kernel_trends.db`) + 수집 이력(`collection_runs`)
- **분류 Agent**: LLM이 각 항목을 서브시스템 / 카테고리 / 중요도 / 요약으로 분류
  — **Gemini(기본, 무료 티어)** 또는 Claude(`LLM_PROVIDER`로 전환)
- **에이전트 GUI**(Streamlit): ① 트렌드 브리핑 ② 기간·요일별 update/대화 조회 ③ 개발자 활동 검색 ④ 수집 관리

## 설치

```bash
pip install -r requirements.txt
```

## 실행 (Quick Start)

```bash
# 1) 수집 → 2) 분류 → 3) 리포트 를 한 번에
python main.py all

# 또는 단계별로
python main.py collect     # 최근 N일 데이터 수집(증분 — 중복 자동 무시)
python main.py classify    # 미분류 항목 분류
python main.py report      # 트렌드 리포트 생성

# 에이전트 GUI (수집·분류·조회·브리핑 전부 GUI에서 가능)
python -m streamlit run app.py
```

> 이 저장소를 이전 버전부터 쓰고 있었다면(구 스키마 DB), 최초 1회
> `python -m agent.migrate` 를 실행해 날짜 정규화(`published_at`)·스레드 키·수집 이력
> 테이블을 백필하세요. 여러 번 실행해도 안전하며, 실행 전 DB를 자동 백업합니다.

LLM(분류·브리핑)을 켜려면 아래 **LLM 설정법**을 먼저 진행하세요 — Gemini 무료 키면 충분합니다.
API 키가 없으면 분류는 **휴리스틱 폴백**으로 동작합니다(파이프라인 검증용, `importance`가 일괄 2).

> ⚠️ **첫 실행 주의**: 기본값(`MAX_ITEMS=400`, `FETCH_BODIES=1`)이면 LKML 본문을
> 400건 순차 수집(요청 간 2초)하여 **약 13분** 걸립니다. 멈춘 게 아니라 수집 중이며,
> 진행 상황은 `· 본문 20/400 ...` 처럼 표시됩니다.
> 빠르게 테스트하려면 아래처럼 실행하세요.
>
> PowerShell:
> ```powershell
> $env:FETCH_BODIES=0 ; python main.py all      # 본문 없이 빠르게
> $env:MAX_ITEMS=60   ; python main.py all       # 본문 포함, 소량만
> ```
> (또는 `.env`에 `MAX_ITEMS=60` / `FETCH_BODIES=0` 지정)

## 에이전트 GUI (Streamlit)

`streamlit run app.py` 로 실행. 네 개의 탭을 제공합니다.

| 탭 | 기능 |
|----|------|
| 📈 **트렌드** | 기간 선택 → 서브시스템/카테고리/키워드 집계 차트 + 주목 항목 + 활발한 스레드. **"브리핑 생성"** 버튼을 누르면 활성 LLM(기본 `gemini-2.5-flash`)이 집계 증거만 근거로 한국어 브리핑을 작성 |
| 🗓️ **기간·요일** | 날짜 범위 + 요일 필터 → 그 시간에 오간 update/대화를 **스레드 단위**(참여자·타임라인)로 표시 |
| 👤 **개발자** | 이름/이메일 부분 일치 검색 → 진행한 update, 제시한 아이디어(RFC/토론), 다른 개발자와의 대화. LLM 활동 요약 버튼 제공 |
| 📥 **수집** | 기간/필터/본문 여부를 지정해 GUI에서 바로 수집(+자동 분류), 수집 이력 테이블 |

**커버리지 경고** — 모든 조회 탭 상단에 해당 기간이 실제로 수집되었는지를 배너로 알립니다
(`collection_runs` 의 수집 구간과 대조). 수집이 부족한 기간을 조회하면 "데이터가 부족합니다"
경고와 함께 수집 탭으로 안내합니다.

**설계 원칙** — 숫자·목록은 전부 SQL(`agent/store.py`)이 계산하고, LLM(`agent/synth.py`)은
그 증거를 읽기 쉬운 서술로 바꾸기만 합니다(환각 방지). API 키가 없으면 브리핑은 구조 요약으로
폴백되어 GUI는 끝까지 동작합니다.

CLI로도 브리핑을 볼 수 있습니다:

```bash
python -m agent.synth trends --start 2026-06-29 --end 2026-07-01
python -m agent.synth dev "Sean Christopherson"
```

## 리포트 저장 위치

`report`(및 `all`)를 실행하면 결과가 **텍스트 파일로 저장**되고, 콘솔에도 함께 출력됩니다.

- **기본 경로**: `reports/trend_report_<YYYYMMDD_HHMM>.txt` (실행 시각별로 새 파일 생성)
- **경로 지정**: `python main.py report --out reports/latest.txt`
- **주목 항목 개수**: `python main.py report --top 60` (기본 40)

수집 원본 데이터(DB)는 `data/kernel_trends.db` (SQLite)에 저장됩니다.

리포트 구성: 활발한 서브시스템 TOP 15 · 카테고리 분포 · 키워드 TOP 20 · 주목 항목(importance 상위).
주목 항목에는 작성자·게시 시각·주제·요약과 함께 **원본 본문 발췌**(인용/서명 제거)가 포함되어 링크 없이도 분석할 수 있습니다.

## 본문(full body) 수집

LKML은 각 메시지의 원본 이메일(`<msgid>/raw`)을 받아 **본문 전체를 저장**합니다(패치 diff 포함). 분석·분류 품질이 크게 올라갑니다.

- `FETCH_BODIES=1` (기본) 이면 수집 시 본문까지 내려받습니다. 끄려면 `FETCH_BODIES=0`.
- 본문은 `BODY_MAX_CHARS`(기본 8000자)까지 저장됩니다.
- 본문 수집은 메시지당 1요청이 추가되어(요청 간 2초) 시간이 더 걸립니다. 빠른 테스트는 `MAX_ITEMS`를 작게 두세요.
- **LWN은 유료 매체이므로 본문을 수집하지 않고** 공개 RSS 요약만 사용합니다.

## LLM 설정법 (Gemini 기본 · Claude 옵션)

분류(`classify.py`)와 브리핑(`agent/synth.py`)은 공통 추상화 `agent/llm.py`를 거쳐
`LLM_PROVIDER` 환경변수로 선택된 provider를 호출합니다.

### Gemini (기본 — 무료 티어)

1. **API 키 발급**: <https://aistudio.google.com/apikey> (무료, 카드 등록 불필요)
2. **`.env` 작성** — 실행 시 `.env`가 **자동 로드**됩니다(python-dotenv).

   ```bash
   cp .env.example .env
   ```

   `.env` 내용 예시:
   ```dotenv
   LLM_PROVIDER=gemini
   GEMINI_API_KEY=...
   ```

   > 이미 설정된 OS 환경변수가 있으면 그 값이 `.env`보다 **우선**합니다.
3. **실행**: `python main.py classify` (또는 `all`, GUI의 분류/브리핑 버튼)

기본 모델은 `gemini-2.5-flash` — 무료 티어에서 구조화 출력(JSON schema)을 지원하며,
분류는 thinking을 끄고 호출해 출력 예산을 아낍니다. 무료 한도(분당 요청 수)를 넘으면
해당 배치만 휴리스틱으로 폴백되고 파이프라인은 계속 동작합니다.

### Claude (옵션 — 유료)

`.env`에서 provider만 바꾸면 됩니다:

```dotenv
LLM_PROVIDER=anthropic          # 'claude' 별칭도 허용
ANTHROPIC_API_KEY=...           # https://console.anthropic.com/
CLASSIFY_MODEL=claude-sonnet-4-6   # 선택
SYNTH_MODEL=claude-opus-4-8        # 선택
```

### 동작 방식 (공통)

미분류 항목만 `CLASSIFY_BATCH`(기본 15)건씩 묶어 호출하며, 구조화 출력(Gemini는
`response_schema`, Claude는 tool-use)으로 JSON 결과를 받습니다. 응답 누락분·호출 실패
배치는 휴리스틱으로 자동 보완됩니다.

## 설정 (config.py / 환경변수)

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `LLM_PROVIDER` | `gemini` | LLM 선택: `gemini` \| `anthropic`(별칭 `claude`) |
| `GEMINI_API_KEY` | (없음) | Gemini API 키. 없으면 휴리스틱/구조요약 폴백 |
| `GEMINI_CLASSIFY_MODEL` | `gemini-2.5-flash` | Gemini 분류 모델 |
| `GEMINI_SYNTH_MODEL` | `gemini-2.5-flash` | Gemini 브리핑 모델 |
| `ANTHROPIC_API_KEY` | (없음) | Claude API 키 (`LLM_PROVIDER=anthropic`일 때) |
| `CLASSIFY_MODEL` | `claude-sonnet-4-6` | Claude 분류 모델 |
| `SYNTH_MODEL` | `claude-opus-4-8` | Claude 브리핑 모델 |
| `CLASSIFY_BATCH` | 15 | API 호출당 항목 수 (provider 공통) |
| `DAYS_BACK` | 14 | 최근 며칠 수집 |
| `MAX_ITEMS` | 400 | 소스별 최대 수집 건수 |
| `LORE_QUERY` | `s:PATCH` | lore 검색 필터(빈 값이면 전체). 예: `nf:net`, `s:mm` |
| `FETCH_BODIES` | `1` | LKML 원본 본문 수집 여부(`0`이면 제목/요약만) |
| `BODY_MAX_CHARS` | 8000 | 저장할 본문 최대 길이 |

> `.env` 파일은 `python main.py` 실행 시 자동 로드됩니다.

## 구조

```
config.py           설정
db.py               SQLite 스키마(items/classifications/collection_runs) + 저장/정규화
collectors/lore.py  LKML 수집기 (Atom 검색 페이지네이션)
collectors/lwn.py   LWN 수집기 (RSS)
classify.py         LLM 분류 Agent (+ 휴리스틱 폴백)
main.py             collect / classify / report / all
agent/llm.py        LLM provider 추상화 (Gemini 기본 · Claude 옵션, LLM_PROVIDER로 전환)
agent/store.py      구조적 쿼리: 트렌드 집계·기간/요일·개발자·커버리지 (SQL이 진실)
agent/synth.py      LLM 브리핑: 트렌드/개발자 서술 (+ 키 없음 폴백, CLI 지원)
agent/collect.py    수집 래퍼 — 실행 시 collection_runs 이력 기록
agent/migrate.py    구 스키마 DB 1회성 백필 (published_at/thread_id/이력)
app.py              Streamlit GUI 4탭
tests/              store.py 단위 테스트 (pytest)
```

## 예의(polite crawling)
- 커스텀 User-Agent, 요청 간 2초 간격, 소스별 상한.
- lore는 공식 Atom API, lwn은 공개 RSS만 사용 → robots.txt/약관 부담 최소화.
