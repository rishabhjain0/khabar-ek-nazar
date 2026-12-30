"""Bollywood footage library (owner 2026-12-29).

Every hourly run reads the latest posts of the Bollywood Instagram accounts in kn/bolly_accounts.json (official
Business Discovery API, read-only): tier A (the biggest stars) every hour, tier B every 3 hours — at most BUDGET
reads per run, so the bot stays well inside Instagram's limits. Posts of the last 72 hours are kept in
data/footage_index.json with their caption, time, likes and comments, plus each account's usual likes.

Used by:
  • kn/celebnews.py — news made from celebrity posts (a post doing far better than usual)
  • kn/visuals.py   — logo-free footage for Bollywood stories (the celebrity's / studio's own posts first)
Media file links expire, so the file of a post is fetched fresh (fresh_media) only when a reel uses it.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

import requests

from . import store
from .config import FB_PAGE_TOKEN, IG_USER_ID

ACCOUNTS_FILE = Path(__file__).with_name("bolly_accounts.json")
BUDGET = 60            # account reads per hourly run (Instagram's limit is shared with the reels' own reads, 29 Dec test)
KEEP_HOURS = 72
TIER_EVERY_MIN = {"A": 55, "B": 175}
FIELDS = ("id,caption,timestamp,like_count,comments_count,media_type,media_product_type,permalink,thumbnail_url,media_url,"
          "children{media_type,media_url,thumbnail_url}")


def accounts():
    """kn/bolly_accounts.json + the accounts the bot found itself (data/bolly_extra.json, 30 Dec)."""
    try:
        acc = json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        acc = {}
    for h, a in (store.load("bolly_extra", {}) or {}).items():
        acc.setdefault(h, a)
    return acc


def _g():
    from .instagram import G
    return G


def _read(handle, limit=12):
    """(posts, error code or None) — one Business Discovery read."""
    f = f"business_discovery.username({handle}){{followers_count,media.limit({limit}){{{FIELDS}}}}}"
    try:
        r = requests.get(_g() + IG_USER_ID, params={"fields": f, "access_token": FB_PAGE_TOKEN}, timeout=30).json()
    except Exception:
        return [], None
    err = r.get("error") or {}
    if err:
        return [], err.get("code")
    bd = r.get("business_discovery") or {}
    return (bd.get("media") or {}).get("data", []), None


def sweep(now=None, budget=BUDGET):
    """Read the accounts that are due (tier A hourly, B every 3 h), keep their posts of the last 72 h."""
    now = now or store.now_ist()
    acc = accounts()
    if not acc or not (FB_PAGE_TOKEN and IG_USER_ID):
        return 0
    idx = store.load("footage_index", {"posts": {}, "swept": {}, "likes": {}})
    swept = idx.setdefault("swept", {})

    def stale_min(h):
        last = swept.get(h)
        return 1e9 if not last else (now - datetime.fromisoformat(last)).total_seconds() / 60

    bad = idx.setdefault("bad", {})
    due = [h for h, a in acc.items() if bad.get(h, 0) < 2 and stale_min(h) >= TIER_EVERY_MIN.get(a.get("tier", "B"), 175)]
    due.sort(key=lambda h: (acc[h].get("tier", "B") != "A", -stale_min(h)))
    due = due[:budget]
    limited = False

    def one(h):
        return h, _read(h)

    with ThreadPoolExecutor(6) as ex:
        results = list(ex.map(one, due))
    posts, likes = idx.setdefault("posts", {}), idx.setdefault("likes", {})
    read = 0
    for h, (ms, err) in results:
        if err in (4, 17, 32, 613):
            limited = True
            continue
        swept[h] = now.isoformat()
        if err:   # not found / not a business or creator account: dropped after 2 tries
            bad[h] = bad.get(h, 0) + 1
            continue
        bad.pop(h, None)
        read += 1
        hist = likes.setdefault(h, {})
        for m in ms:
            try:
                t = datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00"))
            except (KeyError, ValueError):
                continue
            hist[m["id"]] = m.get("like_count", 0)
            if (now - t).total_seconds() / 3600 > KEEP_HOURS:
                continue
            posts[m["id"]] = {"id": m["id"], "handle": h, "t": t.isoformat(), "caption": str(m.get("caption") or "")[:600],
                              "likes": m.get("like_count", 0), "comments": m.get("comments_count", 0),
                              "type": m.get("media_type"), "reel": m.get("media_product_type") == "REELS",
                              "permalink": m.get("permalink", ""), "thumb": m.get("thumbnail_url") or m.get("media_url") or "",
                              "media": _items(m),   # file links saved now: no second read needed when a reel uses it
                              "file": bool(m.get("media_url") or m.get("thumbnail_url"))
                                      or any(c.get("media_url") for c in (m.get("children") or {}).get("data", []))}
        if len(hist) > 30:   # the usual likes: from the latest 30 posts
            likes[h] = dict(sorted(hist.items())[-30:])
    cutoff = now - timedelta(hours=KEEP_HOURS)
    idx["posts"] = {k: p for k, p in posts.items() if datetime.fromisoformat(p["t"]) >= cutoff}
    store.save("footage_index", idx)
    print(f"footage library: {read} accounts read, {len(idx['posts'])} posts kept" + (" (Instagram limit — rest next hour)" if limited else ""))
    if limited:
        from . import health
        health.record("error", "Instagram", False, "footage library: Instagram read limit reached")
    return read


def usual_likes(handle):
    hist = (store.load("footage_index", {}).get("likes") or {}).get(handle) or {}
    vals = [v for v in hist.values() if isinstance(v, int)]
    return median(vals) if len(vals) >= 5 else None


def search(names, words=(), hours=48, now=None):
    """Posts of the last `hours` whose caption names one of `names` (and, if given, has one of `words`) — or that
    come from that person's own account. Newest first."""
    now = now or store.now_ist()
    acc = accounts()
    names = [n.lower() for n in names if n and len(n) > 2]
    # owner 2026-12-30: "Imran Khan" must not match every "...khan" account or a caption naming "Imran" and "Salman Khan"
    parts = [re.findall(r"[a-zऀ-ॿ]{2,}", n) for n in names]
    joined = ["".join(p) for p in parts if p]
    words = [w.lower() for w in words if w]
    out = []
    for p in store.load("footage_index", {}).get("posts", {}).values():
        if (now - datetime.fromisoformat(p["t"])).total_seconds() / 3600 > hours or not p.get("file"):
            continue
        cap = p["caption"].lower()
        hd = p["handle"].replace("_", "").replace(".", "")
        own = any(len(ps) >= 2 and all(t in hd for t in ps) or (len(ps) == 1 and ps[0] in hd and len(ps[0]) >= 5) for ps in parts)
        named = any(n in cap for n in names) or any(j in cap.replace(" ", "") for j in joined if len(j) >= 7)
        if (own or named) and (not words or any(w in cap for w in words) or own):
            out.append({**p, "group": acc.get(p["handle"], {}).get("group", "")})
    out.sort(key=lambda p: p["t"], reverse=True)
    return out


def _items(m):
    items = (m.get("children") or {}).get("data", []) if m.get("media_type") == "CAROUSEL_ALBUM" else [m]
    out = [{"kind": "video" if x.get("media_type") == "VIDEO" else "photo", "url": x["media_url"],
            "thumb": x.get("thumbnail_url") or x["media_url"]} for x in items if x.get("media_url")][:6]
    if not out and m.get("thumbnail_url"):   # a reel with licensed music has no file: its cover picture
        out = [{"kind": "photo", "url": m["thumbnail_url"], "thumb": m["thumbnail_url"]}]
    return out


def fresh_media(handle, post_id):
    """The current file links of one post: [{"kind": "video"|"photo", "url", "thumb"}] (carousel: every item)."""
    ms, _ = _read(handle, limit=25)
    for m in ms:
        if m.get("id") != post_id:
            continue
        return _items(m)
    return []
