"""프로젝트 설정 — 환경변수로 override 가능."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# .env 자동 로드 (환경변수가 이미 설정돼 있으면 그 값을 우선)
try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")
except ImportError:
    pass

DB_PATH = BASE_DIR / "data" / "kernel_trends.db"

# ── 수집 범위 ────────────────────────────────────────────────
DAYS_BACK = int(os.environ.get("DAYS_BACK", "14"))           # 최근 N일
MAX_ITEMS_PER_SOURCE = int(os.environ.get("MAX_ITEMS", "400"))  # 소스별 상한(비용/용량 관리)

# ── 예의 있는 크롤링 ─────────────────────────────────────────
USER_AGENT = "kernel-trend-crawler/0.1 (research; contact: mingjo20@g.skku.edu)"
REQUEST_TIMEOUT = 40
RATE_LIMIT_SECONDS = 2.0   # 요청 간 최소 간격

# ── lore.kernel.org (LKML, public-inbox Atom 검색) ───────────
LORE_INBOX = "https://lore.kernel.org/lkml/"
# 트렌드 분석엔 패치가 유용. 전체를 원하면 LORE_QUERY_EXTRA="" 로.
LORE_QUERY_EXTRA = os.environ.get("LORE_QUERY", "s:PATCH")
LORE_PAGE_SIZE = 200        # public-inbox 페이지 크기(고정)

# LKML 메시지 원본 본문(<msgid>/raw) 수집 여부. 분석 품질↑, 요청 수↑
FETCH_BODIES = os.environ.get("FETCH_BODIES", "1").lower() not in ("0", "false", "no", "")
BODY_MAX_CHARS = int(os.environ.get("BODY_MAX_CHARS", "8000"))  # 저장 시 본문 최대 길이

# ── lwn.net (RSS) ────────────────────────────────────────────
LWN_RSS = "https://lwn.net/headlines/newrss"

# ── Claude 분류 Agent ────────────────────────────────────────
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
CLASSIFY_MODEL = os.environ.get("CLASSIFY_MODEL", "claude-sonnet-4-6")
CLASSIFY_BATCH_SIZE = int(os.environ.get("CLASSIFY_BATCH", "15"))