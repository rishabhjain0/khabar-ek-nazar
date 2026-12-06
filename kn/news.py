"""Fetch Hindi news from RSS, drop sensitive topics and duplicates, pick a varied batch."""

import hashlib
import html
import re

import feedparser

from . import store
from .config import FEEDS, BLOCKED_KEYWORDS, POSTS_PER_BATCH, MAX_PER_CATEGORY, TRUSTED_SOURCES

_TAG = re.compile(r"<[^>]+>")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", text or ""))).strip()


def _split_source(title: str, entry) -> tuple[str, str]:
    """Google News titles look like 'Headline - Publisher'."""
    src = (entry.get("source") or {}).get("title", "")
    if src and title.endswith(f" - {src}"):
        title = title[: -len(src) - 3]
    return title.strip(), src or "BBC हिंदी"


def is_blocked(text: str) -> str | None:
    low = text.lower()
    for kw in BLOCKED_KEYWORDS:
        if kw.lower() in low:
            return kw
    return None


def fetch_all(verbose=False):
    items, seen_ids = [], set()
    for cat, url in FEEDS:
        feed = feedparser.parse(url)
        for e in feed.entries:
            title, source = _split_source(_clean(e.get("title", "")), e)
            summary = _clean(e.get("summary", ""))
            if summary.startswith(title[:30]):  # Google News summary repeats the title
                summary = ""
            link = e.get("link", "")
            uid = hashlib.sha1(title.encode("utf-8")).hexdigest()[:12]
            if not title or uid in seen_ids:
                continue
            seen_ids.add(uid)
            if not any(t in source.lower() for t in TRUSTED_SOURCES):
                if verbose:
                    print(f"  skip [untrusted: {source}] {title[:60]}")
                continue
            hit = is_blocked(f"{title} {summary}")
            if hit:
                if verbose:
                    print(f"  skip [{hit}] {title[:70]}")
                continue
            items.append({"id": uid, "category": cat, "title": title, "summary": summary,
                          "source": source, "link": link, "published": e.get("published", "")})
    return items


def pick_batch(items, count=POSTS_PER_BATCH):
    already = set(store.load("seen", []))
    fresh = [i for i in items if i["id"] not in already]
    batch, per_cat = [], {}
    # round-robin across categories so the day isn't all cricket
    cats = list(dict.fromkeys(i["category"] for i in fresh))
    while len(batch) < count and cats:
        for cat in list(cats):
            pool = [i for i in fresh if i["category"] == cat and i not in batch]
            if not pool or per_cat.get(cat, 0) >= MAX_PER_CATEGORY:
                cats.remove(cat)
                continue
            batch.append(pool[0])
            per_cat[cat] = per_cat.get(cat, 0) + 1
            if len(batch) >= count:
                break
    return batch


def mark_seen(ids):
    seen = store.load("seen", [])
    seen = (seen + [i for i in ids if i not in seen])[-2000:]
    store.save("seen", seen)
