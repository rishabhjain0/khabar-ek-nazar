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


def _pexels_search(query: str, orientation: str | None, min_seconds: int) -> list[dict]:
    if not (PEXELS_API_KEY and query.strip()):
        return []
    params = {"query": query, "size": "medium", "per_page": 15}
    if orientation:
        params["orientation"] = orientation
    try:
        r = requests.get("https://api.pexels.com/videos/search", timeout=30,
                         headers={"Authorization": PEXELS_API_KEY}, params=params)
        r.raise_for_status()
        vids = [v for v in r.json().get("videos", []) if v.get("duration", 0) >= min_seconds]
    except Exception as e:
        print(f"  pexels search failed: {e}")
        return []
    used = _used()
    vids.sort(key=lambda v: v["id"] in used)
    out = []
    for v in vids:
        files = [f for f in v.get("video_files", []) if f.get("height") and f.get("width")
                 and f.get("file_type") == "video/mp4"
                 and ((f["height"] > f["width"] and 1280 <= f["height"] <= 2160)
                      or (not orientation and 720 <= f["height"] <= 2160))]
        if not files:
            continue
        f = min(files, key=lambda f: abs(f["height"] - 1920 if f["height"] > f["width"] else f["height"] - 1080))
        slug = (v.get("url") or "").rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
        out.append({
            "source": "Pexels", "id": v["id"], "download_url": f["link"], "thumb": v.get("image", ""),
            "url": v.get("url", ""), "credit": (v.get("user") or {}).get("name", ""),
            "license": "Pexels License (free use)", "about": slug[:200], "representative": True,
        })
    return out


def pexels_candidates(query: str, limit: int = 3, min_seconds: int = 8) -> list[dict]:
    """Portrait Pexels clips first, falling back to landscape HD if needed (reel.py crops any aspect)."""
    out = _pexels_search(query, "portrait", min_seconds)
    if len(out) < limit:
        seen = {c["id"] for c in out}
        out += [c for c in _pexels_search(query, None, min_seconds) if c["id"] not in seen]
    return out[:limit]


PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "")


def pixabay_candidates(query: str, limit: int = 3, min_seconds: int = 8) -> list[dict]:
    """Pixabay stock video candidates (real camera footage only, no AI-generated clips)."""
    if not (PIXABAY_API_KEY and query.strip()):
        return []
    try:
        r = requests.get("https://pixabay.com/api/videos/", timeout=30, params={
            "key": PIXABAY_API_KEY, "q": query[:100], "safesearch": "true", "per_page": 30, "order": "popular",
            "video_type": "film"})
        r.raise_for_status()
        hits = [h for h in r.json().get("hits", []) if h.get("duration", 0) >= min_seconds
                and h.get("type") == "film" and not h.get("isAiGenerated") and not h.get("isLowQuality")
                and "ai generated" not in (h.get("tags") or "").lower()]
    except Exception as e:
        print(f"  pixabay search failed: {e}")
        return []
    used = _used()
    hits.sort(key=lambda h: f"px{h['id']}" in used)
    out = []
    for h in hits:
        vids = h.get("videos") or {}
        f = next((vids[k] for k in ("medium", "large")
                  if (vids.get(k) or {}).get("url") and vids[k].get("height", 0) >= 720), None)
        if not f:
            continue
        out.append({
            "source": "Pixabay", "id": f"px{h['id']}", "download_url": f["url"],
            "thumb": f.get("thumbnail") or "", "url": h.get("pageURL", ""),
            "credit": h.get("user", ""), "license": "Pixabay Content License (free use)",
            "about": (h.get("tags") or "")[:200], "representative": True,
        })
        if len(out) >= limit:
            break
    return out


def download_candidate(cand: dict, dest: Path, remember: bool = True):
    """Download one chosen video candidate (Commons, Pexels, or Pixabay) -> (path, info) or (None, None)."""
    if cand.get("source") == "Wikimedia Commons":
        from . import commons
        try:
            return commons.download_video(cand, dest, remember=remember)
        except Exception as e:
            print(f"  commons video download failed: {e}")
            return None, None
    try:
        data = requests.get(cand["download_url"], timeout=120, headers=UA)
        data.raise_for_status()
        if len(data.content) > 60 * 1024 * 1024:
            return None, None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data.content)
    except Exception as e:
        print(f"  {cand.get('source', 'video')} download failed: {e}")
        return None, None
    if remember and cand.get("id") is not None:
        _remember(cand["id"])
    return dest, {
        "type": "video", "source": cand["source"], "url": cand.get("url", ""),
        "credit": cand.get("credit", ""), "license": cand.get("license", ""),
        "representative": cand.get("representative", True),
    }


def video_candidates(query: str, photo_query: str = "", limit: int = 5) -> list[dict]:
    """Collect video candidates with thumbnails from Wikimedia Commons, Pexels, and Pixabay."""
    from . import commons
    out = []
    if photo_query or query:
        try:
            out += commons.search_videos(photo_query or query, limit=2)
        except Exception as e:
            print(f"  commons video search failed: {e}")
    if query:
        out += pexels_candidates(query, limit=3)
        out += pixabay_candidates(query, limit=2)
    return [c for c in out if c.get("thumb")][:limit]


def stock_enabled() -> bool:
    return bool(PEXELS_API_KEY or PIXABAY_API_KEY)


def stock_video(query: str, dest: Path):
    """Fallback: download first matching Pexels or Pixabay clip without Gemini verification."""
    for c in pexels_candidates(query, limit=3) + pixabay_candidates(query, limit=3):
        path, info = download_candidate(c, dest)
        if path:
            return path, info
    return None, None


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


def _decode_gnews(url: str) -> str:
    """Resolve a news.google.com RSS article link to the publisher's URL."""
    if "news.google.com" not in (url or ""):
        return url
    import json
    import urllib.parse
    try:
        r = requests.get(url, headers=UA, timeout=15, allow_redirects=True)
        if "news.google.com" not in r.url:
            return r.url
        ts_m = re.search(r'data-n-a-ts="([^"]+)"', r.text)
        sg_m = re.search(r'data-n-a-sg="([^"]+)"', r.text)
        id_m = re.search(r"/articles/([^?]+)", url)
        if not (ts_m and sg_m and id_m):
            return url
        inner = (f'["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
                 f'"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{id_m.group(1)}","{ts_m.group(1)}","{sg_m.group(1)}"]')
        # Note: timestamp is unquoted in Google News batchexecute payload
        inner = inner.replace(f'"{ts_m.group(1)}"', ts_m.group(1), 1)
        req = json.dumps([[["Fbv4je", inner, None, "generic"]]])
        res = requests.post(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            headers={**UA, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
            data="f.req=" + urllib.parse.quote(req), timeout=15,
        )
        m = re.search(r'\["garturlres","(https?://[^"]+)"', res.text.replace('\\"', '"'))
        if m:
            return m.group(1).encode("utf-8").decode("unicode_escape")
    except Exception:
        pass
    return url


BAD_IMG = re.compile(r"logo|icon|avatar|sprite|placeholder|blank|1x1|pixel|author|banner|advert|/ads?/|emoji|favicon|\.svg|\.gif", re.I)


def _img_size(data):
    from PIL import Image
    import io
    try:
        return Image.open(io.BytesIO(data)).size
    except Exception:
        return (0, 0)


def article_images(url: str, source: str = "", extra: int = 4) -> list[dict]:
    """Owner 2026-12-28: the cover photo (og:image) AND up to `extra` large photos from inside the article (photo
    galleries have many) — each a candidate for the Gemini check. Only big pictures (shorter side 600+ px)."""
    import urllib.parse
    from concurrent.futures import ThreadPoolExecutor
    real_url = _decode_gnews(url) if url else ""
    if not real_url or "news.google.com" in real_url:
        return []
    try:
        r = requests.get(real_url, headers=UA, timeout=15, allow_redirects=True)
        html_text = r.text[:600000]
    except Exception:
        return []
    found = []
    m = (re.search(r'<meta[^>]+(?:property|name)=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html_text, re.I)
         or re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:image["\']', html_text, re.I))
    if m:
        found.append(("og", urllib.parse.urljoin(r.url, m.group(1).strip())))
    for tag in re.findall(r"<img\b[^>]*>", html_text, re.I):
        srcset = re.search(r'(?:data-)?srcset=["\']([^"\']+)["\']', tag, re.I)
        best = None
        if srcset:   # the largest version listed
            opts = [(int(w), u) for u, w in re.findall(r"(\S+)\s+(\d+)w", srcset.group(1))]
            if opts:
                best = max(opts)[1]
        if not best:
            src = re.search(r'(?:data-src|data-original|data-lazy-src|src)=["\']([^"\']+)["\']', tag, re.I)
            best = src.group(1) if src else None
        if best and not best.startswith("data:"):
            found.append(("in", urllib.parse.urljoin(r.url, best.strip())))
    seen, todo = set(), []
    for kind, u in found:
        if u in seen or BAD_IMG.search(u) or any(h in u for h in ("google.com", "gstatic.com", "doubleclick")):
            continue
        seen.add(u)
        todo.append((kind, u))
    todo = todo[:1 + extra * 3]   # look at a few more than we keep: many inline images are small or ads

    def fetch(ku):
        kind, u = ku
        try:
            ir = requests.get(u, headers=UA, timeout=15)
            ctype = ir.headers.get("content-type", "").split(";")[0].strip().lower()
            if ir.status_code != 200 or ctype not in ("image/jpeg", "image/png", "image/webp") or len(ir.content) < 15000:
                return None
            w, h = _img_size(ir.content)
            if min(w, h) < (300 if kind == "og" else 600):
                return None
            return {"source": source or "Publisher", "title": "og:image" if kind == "og" else "article photo", "thumb": u,
                    "page": r.url, "bytes": ir.content, "mime": ctype, "is_og": True, "size": (w, h),
                    "about": (f"Article {'cover photo' if kind == 'og' else 'photo'} ({w}x{h}) from {source or r.url} — "
                              "reject if it has any TV logo, publisher banner, or agency watermark")}
        except Exception:
            return None
    with ThreadPoolExecutor(6) as ex:
        got = [c for c in ex.map(fetch, todo) if c]
    cover = [c for c in got if c["title"] == "og:image"][:1]
    inner = [c for c in got if c["title"] != "og:image"][:extra]
    return cover + inner


def image_hash(data) -> int:
    """A tiny picture fingerprint: the same photo from two websites gives (almost) the same number."""
    from PIL import Image
    import io
    im = Image.open(io.BytesIO(data)).convert("L").resize((9, 8))
    px = list(im.getdata())
    return sum(1 << i for i in range(64) if px[(i // 8) * 9 + i % 8] > px[(i // 8) * 9 + i % 8 + 1])


def og_image_candidate(url: str, source: str = "") -> dict | None:
    """Fetch the publisher's og:image as a candidate for Gemini watermark/relevance verification."""
    if not url:
        return None
    import urllib.parse
    real_url = _decode_gnews(url)
    if "news.google.com" in real_url:
        return None
    try:
        r = requests.get(real_url, headers=UA, timeout=15, allow_redirects=True)
        html_text = r.text[:120000]
        m = (re.search(r'<meta[^>]+(?:property|name)=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html_text, re.I)
             or re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:image["\']', html_text, re.I))
        if not m:
            return None
        og = urllib.parse.urljoin(r.url, m.group(1).strip())
        if any(h in og for h in ("google.com", "gstatic.com")):
            return None
        img_r = requests.get(og, headers=UA, timeout=15)
        ctype = img_r.headers.get("content-type", "").split(";")[0].strip().lower()
        if img_r.status_code != 200 or ctype not in ("image/jpeg", "image/png", "image/webp") or len(img_r.content) < 8000:
            return None
        return {
            "source": source or "Publisher", "title": "og:image", "thumb": og, "page": r.url,
            "bytes": img_r.content, "mime": ctype, "is_og": True,
            "about": f"Article og:image from {source or r.url} — reject if it has any TV logo, publisher banner, or agency watermark",
        }
    except Exception:
        return None




def _seam(px, lo=75, hi=225):
    for x in range(lo, hi):
        hits = sum(1 for y in range(300) if abs(px[x, y] - px[x - 1, y]) > 28)
        near = sum(1 for y in range(300) if abs(px[x - 3, y] - px[x - 4, y]) > 28)
        if hits > 180 and near < 105:
            return x / 300
    return None


def stacked_seam(data: bytes) -> bool:
    """A straight line across the whole width near the middle: in 133 real article photos (23 Dec 2026) these were
    text-banner thumbnails, never a real two-photo stack — such a picture is dropped, not cut."""
    import io
    from PIL import Image
    try:
        g = Image.open(io.BytesIO(data)).convert("L").resize((300, 300)).transpose(Image.Transpose.ROTATE_90)
    except Exception:
        return False
    return _seam(g.load()) is not None


def collage_seam(data: bytes):
    """Owner 2026-12-23: news sites often publish two photos joined side by side. Returns where the joining line
    is (0-1 across the picture), or None. A seam = a straight sharp line through the whole height near the middle,
    with calm picture right beside it (a busy area is not a seam). Side by side only: a horizon is a straight line too."""
    import io
    from PIL import Image
    try:
        g = Image.open(io.BytesIO(data)).convert("L").resize((300, 300))
    except Exception:
        return None
    return _seam(g.load())


def collage_seams(data: bytes) -> list[float]:
    """Every side-by-side joining line (0-1 across), for collages of 2, 3 or 4 photos (owner 2026-12-28)."""
    import io
    from PIL import Image
    try:
        g = Image.open(io.BytesIO(data)).convert("L").resize((300, 300))
    except Exception:
        return []
    px, found = g.load(), []
    for x in range(30, 270):
        hits = sum(1 for y in range(300) if abs(px[x, y] - px[x - 1, y]) > 28)
        near = sum(1 for y in range(300) if abs(px[x - 3, y] - px[x - 4, y]) > 28)
        if hits > 180 and near < 105 and all(abs(x - f) > 45 for f in found):
            found.append(x)
    return [f / 300 for f in found]


def split_collage(cand: dict) -> list[dict]:
    """[cand] for a normal photo; the two halves for a side-by-side collage; [] for a top-bottom one."""
    import io
    from PIL import Image
    seams = collage_seams(cand.get("bytes") or b"")
    if not seams:
        return [] if stacked_seam(cand.get("bytes") or b"") else [cand]   # banner thumbnail: dropped
    im = Image.open(io.BytesIO(cand["bytes"])).convert("RGB")
    cuts = [0] + [int(im.width * f) for f in sorted(seams)] + [im.width]
    out = []
    for k, box in enumerate((cuts[i] + (2 if i else 0), 0, cuts[i + 1] - (2 if i + 1 < len(cuts) - 1 else 0), im.height)
                            for i in range(len(cuts) - 1)):
        part = im.crop(box)
        if part.width < 250:
            continue
        buf = io.BytesIO(); part.save(buf, "JPEG", quality=92)
        out.append({**cand, "bytes": buf.getvalue(), "mime": "image/jpeg", "thumb": f"{cand.get('thumb', '')}#half{k}",
                    "about": cand.get("about", "") + f" (part {k + 1} of a {len(cuts) - 1}-photo collage)"})
    return out or [cand]
