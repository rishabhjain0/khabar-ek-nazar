"""Fetch Hindi news from RSS, drop sensitive topics and duplicates, rank by how trending each story is.

Trending score (all free, from the feeds themselves):
  - Google News "Top stories" contains it              +6
  - how many publishers Google grouped on the story     +1 each (max 5)
  - position in its Google News section (Google ranks)  up to +5
  - freshness: <=3h +5, <=6h +3, <=12h +1; older than MAX_NEWS_AGE_HOURS is dropped
"""

import calendar
import hashlib
import html
import re
import time
from datetime import timedelta

import feedparser

from . import store
from .config import (FEEDS, BLOCKED_KEYWORDS, POSTS_PER_BATCH, MAX_PER_CATEGORY, TRUSTED_SOURCES,
                     TOP_STORIES_FEED, MAX_NEWS_AGE_HOURS, REPEAT_WINDOW_HOURS, CATEGORY_BOOST,
                     HOT_WORDS, HOT_BOOST)

_TAG = re.compile(r"<[^>]+>")
_ANCHOR = re.compile(r"<a [^>]*>(.*?)</a>", re.S)
_SPLIT = re.compile(r"[\s\-–—,.:;!?'\"‘’“”()\[\]|/₹%]+")
_STOP = set("""का की के में से ने को पर और है हैं था थी थे एक यह वह ये वो इस उस इन उन लिए साथ बाद तक भी नहीं
जानें जानिए क्या कैसे क्यों कब अब हुआ हुई हुए गया गई गए किया की करेंगे करेगा रहे रही रहा होगा होगी हो
सकता सकती बड़ा बड़ी नया नई नए आज कल दिन साल लेकर बीच बार वाले वाली जा जाएगा मिला मिली the a of in to
for and on news""".split())


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", text or ""))).strip()


def tokens(title: str) -> set:
    return {w for w in _SPLIT.split(title.lower()) if len(w) > 1 and w not in _STOP}


def same_story(a: set, b: set) -> bool:
    """Two headlines about the same story share most of their key words."""
    small = min(len(a), len(b))
    return small >= 3 and len(a & b) / small >= 0.5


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


def _age_hours(entry) -> float:
    t = entry.get("published_parsed") or entry.get("updated_parsed")
    if not t:
        return 12.0   # unknown: treat as half a day old
    return max(0.0, (time.time() - calendar.timegm(t)) / 3600)


def _top_story_tokens() -> list[set]:
    """Every headline (incl. grouped coverage) in Google News Top stories."""
    out = []
    for e in feedparser.parse(TOP_STORIES_FEED).entries:
        heads = [_clean(a) for a in _ANCHOR.findall(e.get("summary", ""))] or [_clean(e.get("title", ""))]
        out.extend(tokens(h) for h in heads)
    return out


def _freshness(age: float) -> int:
    return 5 if age <= 3 else 3 if age <= 6 else 0 if age <= 12 else -5   # a day-old story drops well down


def fetch_all(verbose=False):
    top = _top_story_tokens()
    items, seen_ids = [], set()
    # all feeds are downloaded at the same time (same order of results as before) — saves GitHub Actions minutes
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=12) as pool:
        parsed = list(pool.map(lambda cu: feedparser.parse(cu[1], agent="Mozilla/5.0 (khabar-ek-nazar news reader)"), FEEDS))
    for fd, feed in zip(FEEDS, parsed):
        cat, url, fixed = fd[0], fd[1], (fd[2] if len(fd) > 2 else "")
        for rank, e in enumerate(feed.entries):
            title, source = _split_source(_clean(e.get("title", "")), e)
            if fixed:   # a publisher's own feed: its name, not the default
                source = fixed
            raw_summary = e.get("summary", "")
            summary = _clean(raw_summary)
            if summary.startswith(title[:30]):  # Google News summary repeats the title
                summary = ""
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
            age = _age_hours(e)
            if age > MAX_NEWS_AGE_HOURS:
                if verbose:
                    print(f"  skip [old: {age:.0f}h] {title[:60]}")
                continue
            tok = tokens(title)
            in_top = any(same_story(tok, t) for t in top)
            coverage = min(5, len(re.findall(r"<li", raw_summary)) or 1)
            score = ((6 if in_top else 0) + coverage + max(0, 5 - rank // 2) + _freshness(age)
                     + CATEGORY_BOOST.get(cat, 0) + (HOT_BOOST if any(w in title for w in HOT_WORDS) else 0))
            items.append({"id": uid, "category": cat, "title": title, "summary": summary,
                          "source": source, "link": e.get("link", ""), "published": e.get("published", ""),
                          "age_h": round(age, 1), "trending": in_top, "score": score})
    items.sort(key=lambda i: i["score"], reverse=True)
    return items


def _recent_titles() -> list:
    cutoff = (store.now_ist() - timedelta(hours=REPEAT_WINDOW_HOURS)).isoformat()
    return [r for r in store.load("recent_titles", []) if r[1] >= cutoff]


def pick_batch(items, count=POSTS_PER_BATCH):
    """Most trending first; one story per category; never a story we covered in the last 48h."""
    already = set(store.load("seen", []))
    recent = [tokens(t) for t, _ in _recent_titles()]
    batch, per_cat, picked = [], {}, []
    for i in items:   # already sorted by score
        if len(batch) >= count:
            break
        if i["id"] in already or per_cat.get(i["category"], 0) >= MAX_PER_CATEGORY:
            continue
        tok = tokens(i["title"])
        if any(same_story(tok, t) for t in recent + picked):
            continue
        batch.append(i)
        picked.append(tok)
        per_cat[i["category"]] = per_cat.get(i["category"], 0) + 1
    return batch


def mark_seen(ids):
    seen = store.load("seen", [])
    seen = (seen + [i for i in ids if i not in seen])[-2000:]
    store.save("seen", seen)


def remember_titles(titles):
    """Stories we made a post about, so another publisher's version isn't picked again."""
    now = store.now_ist().isoformat()
    store.save("recent_titles", (_recent_titles() + [[t, now] for t in titles])[-300:])
