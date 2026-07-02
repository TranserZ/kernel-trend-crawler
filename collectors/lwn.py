"""lwn.net 수집기 — 공개 RSS 피드(headlines) 사용.

LWN은 소규모 유료 매체이므로 유료 기사 본문은 긁지 않고
공개 RSS의 제목/요약/링크만 수집한다.
"""
import html
import re

import feedparser
import requests

import config


def _clean(raw):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw or "")).strip())


def collect(max_items=None):
    max_items = max_items if max_items is not None else config.MAX_ITEMS_PER_SOURCE
    headers = {"User-Agent": config.USER_AGENT}
    resp = requests.get(config.LWN_RSS, headers=headers, timeout=config.REQUEST_TIMEOUT)
    resp.raise_for_status()
    feed = feedparser.parse(resp.content)

    items = []
    for e in feed.entries[:max_items]:
        link = e.get("link")
        author = e.get("author", "")
        if not author and e.get("authors"):
            author = e.authors[0].get("name", "")
        items.append({
            "source": "lwn",
            "ext_id": link,
            "title": e.get("title", ""),
            "author": author,
            "published": e.get("published") or e.get("updated"),
            "url": link,
            "subsystem": None,
            "excerpt": _clean(e.get("summary", ""))[:600],
            "body": None,  # LWN 유료 본문은 수집하지 않음
        })
    return items
