"""Real moving footage and official event photos for reels — only from sources whose licence allows reuse.

  stock_video(query)   Pexels or Pixabay stock video (Pexels License: free for commercial use, no credit needed). It is
                       *representative* footage of the scene (storm, traffic, market…), not of the event itself,
                       so the reel marks it "प्रतीकात्मक वीडियो".
  pib_photo(headline)  Same-day photos from a matching Press Information Bureau release (real government events).
                       Off until PIB_ENABLED=1: government sites ask for a one-time permission e-mail first.

Every result says where it came from and under which licence; run.py stores that with the post.
Never add TV channels, ANI/PTI/Reuters/Getty or sports broadcasters here.
"""

import os
import re
from pathlib import Path

import requests

from . import config  # noqa: F401  (loads .env)

PEXELS_API_KEY = os.environ.get("PEXELS_API_KEY", "")
PIB_ENABLED = os.environ.get("PIB_ENABLED", "") == "1"
UA = {"User-Agent": "Mozilla/5.0 (khabar-ek-nazar news bot)"}


def pexels_enabled() -> bool:
    return bool(PEXELS_API_KEY)


def pexels_video(query: str, dest: Path, seed: str = "", min_seconds: int = 8):
    """Download a vertical HD clip for the search words; returns (path, info) or (None, None)."""
    if not (PEXELS_API_KEY and query.strip()):
        return None, None
    try:
        r = requests.get("https://api.pexels.com/videos/search", timeout=30, headers={"Authorization": PEXELS_API_KEY},
                         params={"query": query, "orientation": "portrait", "size": "medium", "per_page": 15})
        r.raise_for_status()
        vids = [v for v in r.json().get("videos", []) if v.get("duration", 0) >= min_seconds]
    except Exception as e:
        print(f"  pexels search failed: {e}")
        return None, None
    used = _used()
    vids.sort(key=lambda v: v["id"] in used)   # keep Pexels' relevance order; unused clips first
    for v in vids[:5]:
        files = [f for f in v.get("video_files", []) if f.get("height") and f.get("width")
                 and f["height"] > f["width"] and 1280 <= f["height"] <= 2160 and f.get("file_type") == "video/mp4"]
        if not files:
            continue
        f = min(files, key=lambda f: abs(f["height"] - 1920))
        try:
            data = requests.get(f["link"], timeout=120, headers=UA)
            data.raise_for_status()
            if len(data.content) > 60 * 1024 * 1024:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data.content)
        except Exception as e:
            print(f"  pexels download failed: {e}")
            continue
        _remember(v["id"])
        return dest, {"type": "video", "source": "Pexels", "url": v.get("url", ""),
                      "credit": (v.get("user") or {}).get("name", ""), "license": "Pexels License (free use)",
                      "representative": True}
    return None, None


PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "")


def pixabay_video(query: str, dest: Path, min_seconds: int = 8):
    """Pixabay stock video (Pixabay Content License: free for commercial use, no credit needed).
    Most clips are landscape; the reel crops them into its photo boxes."""
    if not (PIXABAY_API_KEY and query.strip()):
        return None, None
    try:
        r = requests.get("https://pixabay.com/api/videos/", timeout=30, params={
            "key": PIXABAY_API_KEY, "q": query[:100], "safesearch": "true", "per_page": 30, "order": "popular",
            "video_type": "film"})
        r.raise_for_status()
        # real camera footage only: no AI-generated or animated clips (fake-looking in a news reel)
        hits = [h for h in r.json().get("hits", []) if h.get("duration", 0) >= min_seconds
                and h.get("type") == "film" and not h.get("isAiGenerated") and not h.get("isLowQuality")
                and "ai generated" not in (h.get("tags") or "").lower()]
    except Exception as e:
        print(f"  pixabay search failed: {e}")
        return None, None
    used = _used()
    hits.sort(key=lambda h: f"px{h['id']}" in used)   # keep Pixabay's relevance order; unused clips first
    for h in hits[:5]:
        vids = h.get("videos") or {}
        f = next((vids[k] for k in ("medium", "large") if (vids.get(k) or {}).get("url") and vids[k].get("height", 0) >= 720), None)
        if not f:
            continue
        try:
            data = requests.get(f["url"], timeout=120, headers=UA)
            data.raise_for_status()
            if len(data.content) > 60 * 1024 * 1024:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data.content)
        except Exception as e:
            print(f"  pixabay download failed: {e}")
            continue
        _remember(f"px{h['id']}")
        return dest, {"type": "video", "source": "Pixabay", "url": h.get("pageURL", ""), "credit": h.get("user", ""),
                      "license": "Pixabay Content License (free use)", "representative": True}
    return None, None


def stock_enabled() -> bool:
    return bool(PEXELS_API_KEY or PIXABAY_API_KEY)


def stock_video(query: str, dest: Path):
    """Pexels first (vertical clips), then Pixabay."""
    path, info = pexels_video(query, dest)
    if not path:
        path, info = pixabay_video(query, dest)
    return path, info


def _used():
    from . import store
    return set(store.load("pexels_used", []))


def _remember(vid):
    from . import store
    used = store.load("pexels_used", [])
    store.save("pexels_used", (used + [vid])[-300:])   # don't repeat the same clip within ~300 reels


# ------------------------------------------------------------------ PIB (official government photos)
_PIB_FEEDS = ["https://pib.gov.in/RssMain.aspx?ModId=6&Lang=2&Regid=3",   # Hindi releases
              "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3"]   # English releases
_STOP = set("के की का में से पर और है हैं को ने लिए एक यह वह भी तक साथ the of and to in for on a an is with by".split())


def _words(s):
    return {w for w in re.findall(r"[\wऀ-ॿ]+", s.lower()) if len(w) > 2 and w not in _STOP}


def pib_photo(headline: str, english_hint: str, dest: Path):
    """Photo from today's PIB release that matches the story (by shared words), or (None, None)."""
    if not PIB_ENABLED:
        return None, None
    want = _words(headline) | _words(english_hint)
    best, score = None, 0
    for feed in _PIB_FEEDS:
        try:
            xml = requests.get(feed, timeout=30, headers=UA).text
        except Exception:
            continue
        for title, link in re.findall(r"<item><title>(.*?)</title><link>(.*?)</link>", xml, re.S):
            s = len(want & _words(title))
            if s > score:
                best, score = (title, link), s
    if not best or score < 3:
        return None, None
    try:
        page = requests.get(best[1], timeout=30, headers=UA).text
        imgs = [u for u in re.findall(r"<img[^>]+src=['\"]([^'\"]+)['\"]", page)
                if "/userfiles/image/" in u]   # photos attached to the release (not logos/banners)
        if not imgs:
            return None, None
        data = requests.get(imgs[0], timeout=60, headers=UA)
        data.raise_for_status()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data.content)
    except Exception as e:
        print(f"  PIB photo failed: {e}")
        return None, None
    return dest, {"type": "photo", "source": "PIB", "url": best[1], "credit": "PIB",
                  "license": "Government of India (PIB) — reused with credit", "representative": False}
