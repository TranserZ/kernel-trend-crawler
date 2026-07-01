# kernel-trend-crawler

Linux 커널 **최신 개발 트렌드 분석**을 위한 데이터 수집 + 분류 파이프라인.

- **수집 대상**
  - `lore.kernel.org/lkml/` — LKML 메일링 리스트 (public-inbox **Atom 검색 피드** 사용, HTML 크롤링 X)
  - `lwn.net` — 공개 **RSS 헤드라인** (유료 기사 본문은 수집하지 않음)
- **저장**: SQLite (`data/kernel_trends.db`)
- **분류 Agent**: Claude API가 각 항목을 서브시스템 / 카테고리 / 중요도 / 요약으로 분류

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
```

분류 Agent(Claude API)를 켜려면 아래 **분류 Agent 설정법**을 먼저 진행하세요.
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

## 분류 Agent 설정법 (Claude client)

분류는 `classify.py`가 Claude API 클라이언트로 각 항목(제목+본문)을 서브시스템 / 카테고리 / 중요도 / 키워드 / 한국어 요약으로 분류합니다.

1. **API 키 발급**: <https://console.anthropic.com/> → API Keys
2. **`.env` 작성** — 실행 시 `.env`가 **자동 로드**됩니다(python-dotenv).

   ```bash
   cp .env.example .env
   ```

   `.env` 내용 예시:
   ```dotenv
   ANTHROPIC_API_KEY=sk-ant-...
   CLASSIFY_MODEL=claude-sonnet-4-6   # 선택 (claude-opus-4-8 도 가능)
   ```

   > 이미 설정된 OS 환경변수가 있으면 그 값이 `.env`보다 **우선**합니다.
   > CI 등에서 파일 없이 쓰려면 셸에 직접 지정: PowerShell `$env:ANTHROPIC_API_KEY="..."`, bash `export ANTHROPIC_API_KEY=...`.
3. **실행**: `python main.py classify` (또는 `all`)
4. **동작 방식**: 미분류 항목만 `CLASSIFY_BATCH`(기본 15)건씩 묶어 호출하며, tool-use(structured output)로 JSON 결과를 받습니다. 응답 누락분은 휴리스틱으로 자동 보완됩니다.

| 모델 | 특징 |
|------|------|
| `claude-sonnet-4-6` (기본) | 속도·비용 균형, 대량 분류에 적합 |
| `claude-opus-4-8` | 더 정밀한 판단이 필요할 때 |

## 설정 (config.py / 환경변수)

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `ANTHROPIC_API_KEY` | (없음) | 분류 Agent용 Claude API 키. 없으면 휴리스틱 폴백 |
| `CLASSIFY_MODEL` | `claude-sonnet-4-6` | 분류 모델(`claude-opus-4-8`도 가능) |
| `CLASSIFY_BATCH` | 15 | API 호출당 항목 수 |
| `DAYS_BACK` | 14 | 최근 며칠 수집 |
| `MAX_ITEMS` | 400 | 소스별 최대 수집 건수 |
| `LORE_QUERY` | `s:PATCH` | lore 검색 필터(빈 값이면 전체). 예: `nf:net`, `s:mm` |
| `FETCH_BODIES` | `1` | LKML 원본 본문 수집 여부(`0`이면 제목/요약만) |
| `BODY_MAX_CHARS` | 8000 | 저장할 본문 최대 길이 |

> `.env` 파일은 `python main.py` 실행 시 자동 로드됩니다.

## 구조

```
config.py           설정
db.py               SQLite 스키마 + 저장/조회
collectors/lore.py  LKML 수집기 (Atom 검색 페이지네이션)
collectors/lwn.py   LWN 수집기 (RSS)
classify.py         Claude 분류 Agent (+ 휴리스틱 폴백)
main.py             collect / classify / report / all
```

## 예의(polite crawling)
- 커스텀 User-Agent, 요청 간 2초 간격, 소스별 상한.
- lore는 공식 Atom API, lwn은 공개 RSS만 사용 → robots.txt/약관 부담 최소화.