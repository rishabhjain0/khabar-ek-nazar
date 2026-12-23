"""Real visuals for a story (owner 2026-12-22): the people and places in the news, not generic stock.

  candidates(item, post)  -> (photo candidates, video candidates) in the same shape commons.pick_media() takes:
     1. Instagram — the story's person/organisation accounts (Gemini's post["instagram"]) via the official
        Business Discovery API: their latest photos and video files (an account's own posts show that person).
     2. Instagram — the category account list (kn/ig_accounts.json: police, Bollywood, cricket, politicians, …):
        posts of the last 48 h whose caption shares words with the story.
     3. Openverse (Flickr / Wikimedia / … under free licences) for Gemini's concrete post["visual_queries"].
  download(cand, dest) -> (path, info) for any candidate from here.

Never TV channels or news agencies (they are not in the account list; the media check also rejects channel logos).
The existing Gemini media check (commons.pick_media) judges all candidates in ONE call — no extra call.
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import requests

from .config import FB_PAGE_TOKEN, IG_USER_ID

ACCOUNTS = json.loads((Path(__file__).with_name("ig_accounts.json")).read_text(encoding="utf-8"))
CAT_LISTS = {"entertainment": ["bollywood"], "sports": ["cricket", "other_sports"], "politics": ["politicians", "government"],
             "india": ["police_crime", "government", "politicians"], "business": ["business_tech"], "tech": ["business_tech"],
             "defence": ["government"], "yojana": ["government"], "jobs": ["government"], "science": ["government"]}
UA = {"User-Agent": "khabar-ek-nazar/1.0 (Hindi news page)"}
BAD_HANDLE = re.compile(r"(news|tv|times|today|bharat|ndtv|aajtak|abp|zee|republic|india_today|bcci|icc|ipl$)", re.I)


def _g():
    from .instagram import G
    return G


def _ig_media(username, limit=12):
    if not (FB_PAGE_TOKEN and IG_USER_ID):
        return []
    f = (f"business_discovery.username({username}){{username,media.limit({limit}){{media_type,media_url,thumbnail_url,"
         f"permalink,timestamp,caption,children{{media_type,media_url,thumbnail_url}}}}}}")
    try:
        r = requests.get(_g() + IG_USER_ID, params={"fields": f, "access_token": FB_PAGE_TOKEN}, timeout=30).json()
    except Exception:
        return []
    out = []
    for m in ((r.get("business_discovery") or {}).get("media") or {}).get("data", []):
        items = [m] if m.get("media_type") != "CAROUSEL_ALBUM" else [{**c, "caption": m.get("caption"), "timestamp": m.get("timestamp"),
                                                                    "permalink": m.get("permalink")} for c in (m.get("children") or {}).get("data", [])[:3]]
        for x in items:
            if not x.get("media_url"):
                continue   # e.g. reels with licensed music: no file
            try:
                age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(str(x["timestamp"]).replace("+0000", "+00:00"))).total_seconds() / 3600
            except Exception:
                age_h = 9999
            cap = re.sub(r"\s+", " ", str(x.get("caption") or ""))[:140]
            out.append({"vis": "instagram", "kind": "video" if x.get("media_type") == "VIDEO" else "photo", "url": x["media_url"],
                        "thumb": x.get("thumbnail_url") or x["media_url"], "source": f"Instagram @{username}",
                        "about": f"Instagram @{username}: {cap}",
                        "credit": f"📷 @{username}", "page": x.get("permalink", ""), "age_h": age_h,
                        "license": "Instagram post (owner-approved use)"})
    return out


def _words(s):
    return {w.lower() for w in re.findall(r"[A-Za-z]{4,}|[ऀ-ॿ]{3,}", str(s))}


def _openverse(q, n=3):
    try:
        r = requests.get("https://api.openverse.org/v1/images/", headers=UA, timeout=30,
                         params={"q": q, "page_size": 8, "license_type": "commercial"})
        res = r.json().get("results", []) if r.ok else []
    except Exception:
        return []
    out = []
    for x in res:
        if (x.get("width") or 0) < 700 or not x.get("url"):
            continue
        who = (x.get("creator") or x.get("source") or "").strip()
        out.append({"vis": "openverse", "kind": "photo", "url": x["url"], "thumb": x.get("thumbnail") or x["url"],
                    "source": f"Openverse/{x.get('source')}", "about": f"{x.get('title') or q} ({x.get('source')})",
                    "credit": f"📷 {who[:30]} / {x.get('source')} ({str(x.get('license', '')).upper()})".strip(),
                    "page": x.get("foreign_landing_url", ""), "license": f"{x.get('license')} {x.get('license_version', '')}"})
        if len(out) >= n:
            break
    return out


def _nasa(q, n=3):
    """NASA Image Library (public domain) — space and science pictures."""
    try:
        r = requests.get("https://images-api.nasa.gov/search", headers=UA, timeout=30, params={"q": q, "media_type": "image"})
        items = (r.json().get("collection") or {}).get("items", []) if r.ok else []
    except Exception:
        return []
    out = []
    for x in items[:12]:
        d = (x.get("data") or [{}])[0]
        link = next((l["href"] for l in x.get("links") or [] if l.get("render") == "image"), "")
        if not link:
            continue
        big = link.replace("~thumb", "~large").replace("~small", "~large")
        out.append({"vis": "nasa", "kind": "photo", "url": big, "thumb": link, "source": "NASA",
                    "about": f"NASA: {d.get('title', q)}", "credit": "📷 NASA", "page": f"https://images.nasa.gov/details/{d.get('nasa_id', '')}",
                    "license": "NASA public domain"})
        if len(out) >= n:
            break
    return out


SPACE = re.compile(r"planet|moon|mars|venus|jupiter|saturn|sun\b|star|galaxy|space|nasa|isro|rocket|asteroid|comet|orbit|earth from", re.I)


def candidates(item, post):
    """(photos, videos) for the media check. Person accounts first, then the category list, then Openverse."""
    photos, videos = [], []
    found = list((post.get("_facts") or {}).get("instagram") or [])   # from the research Google search (23 Dec)
    people = list(dict.fromkeys(str(u).strip().lstrip("@") for u in found + list(post.get("instagram") or []) if str(u).strip()))[:3]
    people = [u for u in people if re.fullmatch(r"[A-Za-z0-9._]{2,30}", u) and not BAD_HANDLE.search(u)]
    for u in people:                                   # the story's own people: their latest posts show them
        for c in _ig_media(u)[:6]:
            (videos if c["kind"] == "video" else photos).append(c)
    story = _words(post.get("headline", "")) | _words(" ".join(post.get("visual_queries") or [])) | _words(item.get("title", ""))
    seen = set(people)
    budget = 10   # Instagram allows only so many look-ups an hour: at most 10 category accounts per story
    for lst in ([] if item.get("fact") else CAT_LISTS.get(item.get("category", ""), [])):   # facts: no news accounts
        for u in ACCOUNTS.get(lst, [])[:12]:
            if u in seen:
                continue
            if budget <= 0:
                break
            budget -= 1
            seen.add(u)
            for c in _ig_media(u, limit=8):
                if c["age_h"] <= 48 and len(_words(c["about"]) & story) >= 2:
                    (videos if c["kind"] == "video" else photos).append(c)
    for q in [str(x) for x in (post.get("visual_queries") or [])][:3]:
        if SPACE.search(q):
            photos += _nasa(q)
        photos += _openverse(q)
    return photos[:10], videos[:8]


def download(cand, dest: Path):
    """Save a candidate from here; returns (path, info) or (None, None)."""
    try:
        r = requests.get(cand["url"], headers=UA, timeout=90)
        r.raise_for_status()
        if len(r.content) < 5000:
            return None, None
        dest = Path(dest)
        if cand["kind"] == "photo":
            dest = dest.with_suffix(".jpg")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(r.content)
        return dest, {"type": cand["kind"], "source": cand["source"], "url": cand.get("page", ""), "credit": cand["credit"],
                      "license": cand.get("license", ""), "representative": False}
    except Exception as e:
        print(f"    visual download failed ({cand.get('source')}): {str(e)[:80]}")
        return None, None
