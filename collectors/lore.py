"""lore.kernel.org (LKML) 수집기 — public-inbox Atom 검색 피드 사용.

HTML을 긁지 않고 공식 검색 Atom(?q=...&x=A)을 페이지네이션하며 수집한다.
"""
import email
import html
import re
import time
from email import policy

import feedparser
import requests

import config

_TAG_RE = re.compile(r"\[[^\]]*\]")           # [PATCH v4 5/5] 같은 태그
_REPLY_RE = re.compile(r"^((re|fwd|aw|fw)\s*:\s*)+", re.I)
_REVERT_RE = re.compile(r'^revert\s+"(.*?)"?$', re.I)
_MSGID_RE = re.compile(r"lore\.kernel\.org/[^/]+/([^/]+)/?$")

# 표기 변형 정규화 (canonical 서브시스템명)
_SUBSYS_ALIASES = {
    "risc-v": "riscv",
    "risc_v": "riscv",
    "dt-binding": "dt-bindings",
    "gpu/drm": "drm",
    "drm/gpu": "drm",
}


def _extract_subsystem(subject):
    """제목 관례 'subsys: subsub: msg' 에서 서브시스템 추출 + 정규화."""
    if not subject:
        return None
    s = _REPLY_RE.sub("", subject).strip()   # Re:/Fwd: (중첩 포함) 제거
    s = _TAG_RE.sub("", s).strip()           # [PATCH ...] 태그 제거
    m = _REVERT_RE.match(s)                   # Revert "foo: bar" → foo: bar
    if m:
        s = m.group(1).strip()
    if ":" not in s:
        return None
    first = s.split(":", 1)[0].strip().strip('"').strip().lower()
    # 서브시스템은 보통 공백 없는 단일 토큰(mm, net, mm/page_alloc 등)
    if not first or len(first) > 25 or " " in first:
        return None
    return _SUBSYS_ALIASES.get(first, first)


def _ext_id(link):
    m = _MSGID_RE.search(link or "")
    return m.group(1) if m else (link or "")


def fetch_body(url, headers):
    """<msgid>/raw 에서 원본 이메일을 받아 text/plain 본문을 추출."""
    raw_url = (url if url.endswith("/") else url + "/") + "raw"
    resp = requests.get(raw_url, headers=headers, timeout=config.REQUEST_TIMEOUT)
    resp.raise_for_status()
    try:
        msg = email.message_from_bytes(resp.content, policy=policy.default)
        part = msg.get_body(preferencelist=("plain",))
        text = part.get_content() if part else ""
        if not text and not msg.is_multipart():
            text = msg.get_content()
    except Exception:
        text = resp.text
    text = (text or "").replace("\r\n", "\n").strip()
    return text[:config.BODY_MAX_CHARS]


def collect(days_back=None, max_items=None, query_extra=None, fetch_bodies=None):
    days_back = days_back if days_back is not None else config.DAYS_BACK
    max_items = max_items if max_items is not None else config.MAX_ITEMS_PER_SOURCE
    query_extra = config.LORE_QUERY_EXTRA if query_extra is None else query_extra
    fetch_bodies = config.FETCH_BODIES if fetch_bodies is None else fetch_bodies

    query = f"rt:{days_back}.days.ago.."
    if query_extra:
        query += f" AND {query_extra}"

    headers = {"User-Agent": config.USER_AGENT}
    items, seen, offset = [], set(), 0

    while len(items) < max_items:
        params = {"q": query, "x": "A", "o": offset}
        resp = requests.get(
            config.LORE_INBOX, params=params, headers=headers,
            timeout=config.REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
        entries = feed.entries
        if not entries:
            break

        for e in entries:
            link = e.get("link")
            ext = _ext_id(link)
            if not ext or ext in seen:
                continue
            seen.add(ext)

            subject = e.get("title", "") or ""
            author = ""
            if e.get("authors"):
                a = e.authors[0]
                author = a.get("name") or a.get("email") or ""

            summary = e.get("summary", "") or ""
            excerpt = html.unescape(
                re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", summary)).strip()
            )[:600]

            items.append({
                "source": "lkml",
                "ext_id": ext,
                "title": subject,
                "author": author,
                "published": e.get("updated") or e.get("published"),
                "url": link,
                "subsystem": _extract_subsystem(subject),
                "excerpt": excerpt,
                "body": None,
            })
            if len(items) >= max_items:
                break

        print(f"    · 메타 {len(items)}건 수집됨 ...", flush=True)

        # 마지막 페이지면 종료
        if len(entries) < config.LORE_PAGE_SIZE:
            break
        offset += config.LORE_PAGE_SIZE
        time.sleep(config.RATE_LIMIT_SECONDS)

    # 원본 전체 본문 수집(선택) — 요청이 많아지므로 rate limit 준수
    if fetch_bodies and items:
        est = int(len(items) * config.RATE_LIMIT_SECONDS)
        print(f"    · 본문 수집 시작: {len(items)}건 (약 {est}초 예상, "
              f"FETCH_BODIES=0 으로 끌 수 있음)", flush=True)
        for idx, it in enumerate(items):
            try:
                it["body"] = fetch_body(it["url"], headers)
            except Exception:
                it["body"] = None
            if (idx + 1) % 20 == 0 or idx == len(items) - 1:
                print(f"    · 본문 {idx + 1}/{len(items)} ...", flush=True)
            if idx < len(items) - 1:
                time.sleep(config.RATE_LIMIT_SECONDS)

    return items
