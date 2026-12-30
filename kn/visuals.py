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

from . import store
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


def _check_handle(h, name):
    """(followers, display name) if @h is a readable account whose name looks like `name`, else None."""
    f = f"business_discovery.username({h}){{username,name,followers_count}}"
    try:
        r = requests.get(_g() + IG_USER_ID, params={"fields": f, "access_token": FB_PAGE_TOKEN}, timeout=20).json()
    except Exception:
        return None
    bd = r.get("business_discovery")
    if not bd:
        return None
    shown = (str(bd.get("name") or "") + " " + h).lower().replace(".", "").replace("_", "")
    parts = [p for p in re.findall(r"[a-z]{3,}", name.lower())]
    if not parts or not all(p in shown for p in parts[-1:]) or bd.get("followers_count", 0) < 50_000:
        return None   # a fan page / someone else
    return bd.get("followers_count", 0)


def find_handles(names):
    """owner 2026-12-30: the bot did not find @archanapuransingh because the research did not mention it. For each
    person: our Bollywood list, then the cache, then the usual username patterns (checked with Instagram, at most 4
    reads a name). Every find is remembered (data/ig_handles.json) and joins the footage library (data/bolly_extra.json)."""
    from . import footage
    cache = store.load("ig_handles", {})
    acc = footage.accounts()
    out = []
    for name in names[:3]:
        parts = re.findall(r"[a-z]{2,}", str(name).lower())
        if len(parts) < 2:
            continue
        key = " ".join(parts)
        hit = cache.get(key)
        if hit is not None and not hit.get("handle") and hit.get("at", "") < (store.now_ist() - __import__("datetime").timedelta(days=7)).isoformat()[:10]:
            hit = None   # not found a week ago: try again
        if hit is not None:
            if hit.get("handle"):
                out.append(hit["handle"])
            continue
        joined = "".join(parts)
        mine = [h for h in acc if all(p in h.replace(".", "").replace("_", "") for p in parts)]
        found = mine[0] if mine else None
        followers = (acc.get(found) or {}).get("followers", 0) if found else 0
        if found and not followers:
            followers = _check_handle(found, key) or 0
        if not found:
            f, l = parts[0], parts[-1]
            for h in dict.fromkeys([joined, f"{f}.{l}" if len(parts) == 2 else ".".join(parts), f"{f}_{l}",
                                    f"{joined}official", f"iam{f}", f"{joined}_", f"the{joined}", f"real{joined}"]):
                if not re.fullmatch(r"[a-z0-9._]{2,30}", h):
                    continue
                fl = _check_handle(h, key)
                if fl:
                    found, followers = h, fl
                    break
                if h == f"{joined}_":   # at most 4 tries a name (the Instagram limit)
                    break
        cache[key] = {"handle": found or "", "at": store.now_ist().isoformat()[:10], "followers": followers}
        if found:
            out.append(found)
            if found not in acc:
                extra = store.load("bolly_extra", {})
                extra[found] = {"group": "found", "tier": "B", "followers": 0, "name": key}
                store.save("bolly_extra", extra)
                print(f"  Instagram account found for {name}: @{found} (added to the Bollywood list)")
    store.save("ig_handles", cache)
    return out


FAMOUS = 1_000_000   # owner 2026-12-30: Instagram only for names most viewers know (every weak Bollywood reel was a lesser-known name)


def fame(names):
    """The most Instagram followers among these people (0 = no public account found). Cached; no Gemini."""
    cache = store.load("ig_handles", {})
    best = 0
    for name in names[:2]:
        key = " ".join(re.findall(r"[a-z]{2,}", str(name).lower()))
        hit = cache.get(key)
        if hit is None or (hit.get("handle") and "followers" not in hit):
            find_handles([name])
            hit = store.load("ig_handles", {}).get(key) or {}
        best = max(best, int(hit.get("followers") or 0))
    return best


def in_star_list(names):
    """Is one of these people in our hand-picked Bollywood list (not an account the bot found by itself)?"""
    from . import footage
    try:
        curated = json.loads(footage.ACCOUNTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return False
    cache = store.load("ig_handles", {})
    for name in names[:2]:
        key = " ".join(re.findall(r"[a-z]{2,}", str(name).lower()))
        h = (cache.get(key) or {}).get("handle")
        if h and h in curated and curated[h].get("group") not in ("media",):
            return True
    return False


def _alive(url):
    try:
        return requests.head(url, timeout=10, allow_redirects=True).status_code < 400
    except Exception:
        return False


def candidates(item, post):
    """(photos, videos) for the media check. Person accounts first, then the category list, then Openverse."""
    photos, videos = [], []
    found = list((post.get("_facts") or {}).get("instagram") or [])   # from the research Google search (23 Dec)
    people = list(dict.fromkeys(str(u).strip().lstrip("@") for u in found + list(post.get("instagram") or []) if str(u).strip()))[:3]
    people = [u for u in people if re.fullmatch(r"[A-Za-z0-9._]{2,30}", u) and not BAD_HANDLE.search(u)]
    if item.get("category") == "entertainment" and len(people) < 2:   # the research forgot someone's account
        try:
            for h in find_handles([str(n) for n in ((post.get("_facts") or {}).get("people") or [])][:3]):
                if h.lower() not in {p.lower() for p in people}:
                    people.append(h)
            people = people[:3]
        except Exception as e:
            print(f"  account finder skipped: {str(e)[:80]}")
    focus = post.get("visual_focus") if isinstance(post.get("visual_focus"), dict) else {}
    fkeys = [str(k).lower() for k in (focus.get("keywords") or []) if str(k).strip()]
    about_focus = lambda c: sum(1 for k in fkeys if k in c.get("about", "").lower())   # caption mentions the focus
    names = [str(n) for n in ((post.get("_facts") or {}).get("people") or []) if str(n).strip()][:3]
    multi = len(names) >= 2   # owner 2026-12-23: every famous person of the story must be in the pictures
    per_person = []
    for u in people:                                   # the story's own people: their latest posts show them
        mine = _ig_media(u, limit=20 if fkeys else 12)
        if fkeys and focus.get("what") != "person":   # owner 2026-12-28: their posts ABOUT the story first (the new home…)
            mine.sort(key=lambda c: -about_focus(c))
            mine = [c for c in mine if about_focus(c)][:6] or mine[:3]
        else:
            mine = mine[:6]
        if multi:   # posts of one that mention another person of the story first (often a photo of them together)
            others = [n for n in names if u.lower().replace("_", "").replace(".", "") not in n.lower().replace(" ", "")]
            key = lambda c: -sum(1 for n in others for part in n.split() if len(part) >= 4 and part.lower() in c["about"].lower())
            mine.sort(key=key)
        per_person.append(mine)
    if multi:   # Openverse: both together first, then each person
        per_person.append(_openverse(" ".join(names[:2]), n=3))
        for n in names:
            per_person.append(_openverse(n, n=2))
    own, lib = [], []
    cp = item.get("celeb_post") or post.get("celeb_post")
    if cp:   # owner 2026-12-29: news made from a celebrity's post -> that post's own photos/video come first
        from . import footage
        got = [x for x in (cp.get("media") or []) if _alive(x["url"])] or footage.fresh_media(cp["handle"], cp["media_id"])
        if any(x["kind"] == "video" for x in got) and not any(x["kind"] == "photo" for x in got):
            vx = next(x for x in got if x["kind"] == "video")   # the reel's cover: usually the clearest shot of the star
            if vx.get("thumb") and vx["thumb"] != vx["url"]:
                got = [{"kind": "photo", "url": vx["thumb"], "thumb": vx["thumb"]}] + got
        for x in got:
            own.append({"vis": "instagram", "kind": x["kind"], "url": x["url"], "thumb": x["thumb"], "own_post": True,
                        "source": f"Instagram @{cp['handle']}", "about": f"THE POST THIS STORY IS ABOUT, @{cp['handle']}: "
                        + re.sub(r"\s+", " ", cp.get("caption", ""))[:140], "credit": f"📷 @{cp['handle']}",
                        "page": cp.get("permalink", ""), "age_h": 1, "license": "Instagram post (owner-approved use)"})
    if item.get("category") == "entertainment" and not item.get("fact"):
        try:   # the footage library: posts of the last 48 h about these people — celebrity / studio first, media pages last
            from . import footage
            who = [cp["star"]] if cp and cp.get("star") else names   # 📸: more footage of THAT star only
            hits = [h for h in footage.search(who, words=[] if cp else fkeys) if not cp or h["id"] != cp["media_id"]]
            hits = sorted(hits, key=lambda h: h.get("group") == "media")[:3]   # newest first, media pages last
            for h in hits:
                for x in ([x for x in (h.get("media") or []) if _alive(x["url"])] or footage.fresh_media(h["handle"], h["id"]))[:3]:
                    lib.append({"vis": "instagram", "kind": x["kind"], "url": x["url"], "thumb": x["thumb"],
                                "source": f"Instagram @{h['handle']}", "about": f"Instagram @{h['handle']}: "
                                + re.sub(r"\s+", " ", h.get("caption", ""))[:140], "credit": f"📷 @{h['handle']}",
                                "page": h.get("permalink", ""), "age_h": 1, "license": "Instagram post (owner-approved use)"})
            if lib:
                print(f"  footage library: {len(lib)} items from {len(hits)} posts")
        except Exception as e:
            print(f"  footage library skipped: {str(e)[:100]}")
    if cp:
        post["_own_post_found"] = bool(own)
    for c in own + lib:
        (videos if c["kind"] == "video" else photos).append(c)
    for k in range(max((len(x) for x in per_person), default=0)):   # take turns, so nobody is crowded out
        for lst in per_person:
            if k < len(lst):
                (videos if lst[k]["kind"] == "video" else photos).append(lst[k])
    story = _words(post.get("headline", "")) | _words(" ".join(post.get("visual_queries") or [])) | _words(item.get("title", ""))
    seen = set(people)
    budget = 10   # Instagram allows only so many look-ups an hour: at most 10 category accounts per story
    if lib or own:
        budget = 3   # the footage library already covered the Bollywood accounts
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
    return photos[:14 if multi else 10], videos[:8]


def people_picture(files, dest: Path, W=1080, H=1920, gap=8) -> Path:
    """Owner 2026-12-23: when no photo shows the story's people together, one clean picture of them side by side
    (2 people: left | right; 3 people: one on top, two below). Each photo is cropped around its upper middle, where
    faces usually are. A thin white line between them — made by us, not a publisher's collage."""
    from PIL import Image, ImageOps
    ims = [ImageOps.exif_transpose(Image.open(f)).convert("RGB") for f in list(files)[:3]]
    canvas = Image.new("RGB", (W, H), "white")

    def fill(im, w, h):
        scale = max(w / im.width, h / im.height)
        im = im.resize((max(w, int(im.width * scale + 0.5)), max(h, int(im.height * scale + 0.5))), Image.LANCZOS)
        x = (im.width - w) // 2
        y = max(0, min(im.height - h, int(im.height * 0.38) - h // 2))   # keep the upper part (faces)
        return im.crop((x, y, x + w, y + h))

    if len(ims) == 2:
        w = (W - gap) // 2
        canvas.paste(fill(ims[0], w, H), (0, 0))
        canvas.paste(fill(ims[1], W - w - gap, H), (w + gap, 0))
    else:
        top = (H - gap) // 2
        canvas.paste(fill(ims[0], W, top), (0, 0))
        w = (W - gap) // 2
        canvas.paste(fill(ims[1], w, H - top - gap), (0, top + gap))
        canvas.paste(fill(ims[2], W - w - gap, H - top - gap), (w + gap, top + gap))
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dest, "JPEG", quality=92)
    return dest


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
