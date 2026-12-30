"""News made from celebrity Instagram posts (owner 2026-12-29: "full force — the news from the posts must come out
very nicely, crisp and entertaining").

Every hourly run, after the footage library sweep (kn/footage.py):
 1. candidates — posts of the last 6 hours doing clearly better than that account usually does (likes / comments),
    never ads or brand promotions, never a post already used
 2. ONE Gemini call (sees each post's picture, caption and numbers) picks the posts that are real news for a Hindi
    Bollywood page, with the angle, what the post shows, and safety flags
 3. each pick becomes a normal story item (category entertainment, source "Instagram @handle", the post as its
    source) — it joins the hourly list and Instagram's own Bollywood reels; the reel is made from the post's own media

Safety (in the prompt and in code): adults only as the subject; no health/death/pregnancy/relationship guessing
from a vague post; no mocking or body-shaming; ads are not news.
"""

import base64
import hashlib
import io
import json
import math
import re
from datetime import datetime

import requests

from . import store, footage

MAX_AGE_H, MIN_AGE_MIN = 6, 20
AD = re.compile(r"#ad\b|#paid|paid partnership|#collab|#sponsored|use (my )?code|link in bio|shop now|#gifted|in association with|"
                r"brand ambassador|#partner", re.I)
PER_RUN = 2

PICK_PROMPT = """You are the news editor of a Hindi Bollywood news page on Instagram (short reels with a Hindi voice-over).
Below are {n} recent Instagram posts by Bollywood/TV/music celebrities or studios, each doing better than usual for that
account (numbers given). Pick ONLY the posts that are real, interesting news for Indian Bollywood fans — at most {k}.

Good news: a new film / song / show / trailer announced or first look; wedding, engagement, baby or anniversary
announced BY THEM; new home, car, big purchase; a big transformation or look everyone is talking about; a reply to a
controversy or troll; a rare moment between stars (reunion, two big names together); a milestone (box office, award,
followers); an emotional tribute; a funny or surprising moment that will make people talk.
NOT news: ads, brand promotions, product launches for brands, routine selfies/photoshoots, random throwbacks,
"good morning" posts, event promotions, anything mainly about a child (minor), health rumours, guessing about
relationships or pregnancy from a vague caption.

For each pick write:
- star: the main person of the post, full name in English (e.g. "Abhishek Bachchan")
- headline_hi: a crisp, entertaining Hindi headline (max 60 characters) with the star's name, true to the post
- angle: in one English sentence, why fans will stop scrolling
- shows: in English, exactly what the post shows (people, place, moment) — only what is visible / said
- quote: the most interesting line of the caption (original language), or ""
- context: what a fan needs to know to understand it (film name, who the other person is), from general knowledge
  only if you are sure, else ""
- risk: "" or a short note if anything is sensitive (then still pick only if safe to report plainly)

Posts:
{posts}

Return ONLY JSON: {{"picks": [{{"index": n, "star": "", "headline_hi": "", "angle": "", "shows": "", "quote": "", "context": "", "risk": ""}}]}}"""


def candidates(now=None):
    now = now or store.now_ist()
    acc = footage.accounts()
    used = set(store.load("celeb_used", []))
    seen = store.load("celeb_seen", {})   # owner 2026-12-31 (cost): looked at, not picked -> only again if it grew a lot
    out = []
    for p in store.load("footage_index", {}).get("posts", {}).values():
        age_h = (now - datetime.fromisoformat(p["t"])).total_seconds() / 3600
        if not (MIN_AGE_MIN / 60 <= age_h <= MAX_AGE_H) or p["id"] in used or AD.search(p.get("caption", "")):
            continue
        a = acc.get(p["handle"], {})
        if a.get("group") == "media":   # owner 2026-12-30: paparazzi / media pages are backup footage only, never 📸 news
            continue
        if a.get("followers") and a["followers"] < 1_000_000 and a.get("group") != "studios":   # well-known names only
            continue
        usual = footage.usual_likes(p["handle"]) or max(1, a.get("followers", 0) * 0.01)
        # a young post has had less time: compare with what the usual post has by now (~ half after 2 h)
        expected = usual * min(1.0, 0.35 + age_h / 3)
        lift = (p.get("likes", 0) + 8 * p.get("comments", 0)) / max(expected, 1)
        if lift < 1.2 or (p["id"] in seen and lift < seen[p["id"]] * 1.5):
            continue
        score = lift * math.log10(max(a.get("followers", 10_000), 10_000))
        out.append({**p, "lift": round(lift, 2), "score": round(score, 2), "group": a.get("group", ""),
                    "followers": a.get("followers", 0), "usual": int(usual)})
    out.sort(key=lambda c: -c["score"])
    return out[:10]


def _small(url):
    from PIL import Image
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    im = Image.open(io.BytesIO(r.content)).convert("RGB")
    im.thumbnail((512, 512))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return buf.getvalue()


def pick(cands):
    """One Gemini vision call: which of these posts are real news, and how to tell them."""
    from .config import GEMINI_API_KEY
    from .rewrite import API, SMART_MODEL
    from . import usage
    if not cands or not GEMINI_API_KEY:
        return []
    parts, lines, keep = [], [], []
    for c in cands:
        try:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(_small(c["thumb"])).decode()}})
        except Exception:
            continue
        keep.append(c)
        lines.append(f"POST {len(keep) - 1}: @{c['handle']} ({c['group']}, {c['followers']:,} followers) — {c['type']}"
                     f"{' reel' if c.get('reel') else ''}, {c['likes']:,} likes (usual ~{c['usual']:,}), {c['comments']:,} comments, "
                     f"posted {c['t'][11:16]}\n   caption: {c['caption'][:400]}")
    if not keep:
        return []
    parts.append({"text": PICK_PROMPT.format(n=len(keep), k=PER_RUN, posts="\n".join(lines))})
    r = requests.post(API.format(SMART_MODEL), headers={"x-goog-api-key": GEMINI_API_KEY}, timeout=120,
                      json={"contents": [{"parts": parts}], "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}})
    if r.status_code != 200:
        from . import health
        health.problem(f"Gemini {r.status_code}: {r.text[:200]}", "Gemini (celebrity posts)")
        return []
    from .config import SMART_PRICE
    usage.add("celeb_pick", r.json(), price=SMART_PRICE)
    text = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"].get("parts", []))
    try:
        picks = json.loads(re.sub(r"^```(json)?|```$", "", text.strip()).strip()).get("picks", [])
    except ValueError:
        return []
    out = []
    for p in picks[:PER_RUN]:
        try:
            c = keep[int(p["index"])]
        except (KeyError, ValueError, IndexError, TypeError):
            continue
        if not str(p.get("headline_hi") or "").strip():
            continue
        out.append((c, p))
    return out


def to_item(c, p, now):
    """A pick -> a normal story item (the post is its source)."""
    iid = "c" + hashlib.md5(c["id"].encode()).hexdigest()[:11]
    summary = " ".join(x for x in (p.get("shows", ""), ("Caption: " + p["quote"]) if p.get("quote") else "",
                                   p.get("context", "")) if x)
    return {"id": iid, "category": "entertainment", "title": str(p["headline_hi"]).strip(), "summary": summary[:900],
            "source": f"Instagram @{c['handle']}", "link": c["permalink"], "published": c["t"], "age_h": 0.5,
            "trending": True, "score": 30 + min(20, c["lift"] * 2), "offered": now.isoformat(),
            "celeb_post": {"handle": c["handle"], "media_id": c["id"], "permalink": c["permalink"], "caption": c["caption"],
                           "shows": p.get("shows", ""), "quote": p.get("quote", ""), "context": p.get("context", ""),
                           "angle": p.get("angle", ""), "likes": c["likes"], "usual": c["usual"],
                           "star": str(p.get("star") or ""), "media": c.get("media") or []}}


def run(now=None, dry_run=False):
    """Sweep is done before this. Returns the new story items (also stored in the offered list)."""
    now = now or store.now_ist()
    cands = candidates(now)
    if not cands:
        print("celebrity posts: nothing doing better than usual right now")
        return []
    picks = pick(cands)
    if not dry_run:   # every post Gemini looked at is remembered, picked or not (it was re-sent every hour)
        seen = store.load("celeb_seen", {})
        seen.update({c["id"]: c["lift"] for c in cands})
        store.save("celeb_seen", dict(list(seen.items())[-800:]))
    items = []
    from . import news
    recent = [news.tokens(x) for x, _ in news._recent_titles()]   # what we covered in the last 48 h
    recent += [news.tokens(o.get("title", "")) for o in store.load("offered", {}).values()
               if o.get("celeb_post") and str(o.get("offered", "")) >= (now - __import__("datetime").timedelta(hours=48)).isoformat()]
    stars = {str((o.get("celeb_post") or {}).get("star", "")).lower() for o in store.load("offered", {}).values()
             if o.get("celeb_post") and str(o.get("offered", "")) >= (now - __import__("datetime").timedelta(hours=24)).isoformat()}
    for c, p in picks:   # owner 2026-12-30: the same moment from two accounts was posted twice (2nd got 6 views)
        it = to_item(c, p, now)
        tok = news.tokens(it["title"])
        star = str(p.get("star") or "").lower()
        if any(news.same_story(tok, r) for r in recent) or (star and star in stars):
            print(f"celebrity posts: skipped, already covered: {it['title'][:50]}")
            continue
        recent.append(tok)
        stars.add(star)
        items.append(it)
    print(f"celebrity posts: {len(cands)} candidates, {len(items)} news: " + " | ".join(i["title"][:40] for i in items))
    if dry_run or not items:
        return items
    used = store.load("celeb_used", [])
    store.save("celeb_used", (used + [c["id"] for c in cands])[-600:])   # every candidate looked at, picked or not
    off = store.load("offered", {})
    for it in items:
        off[it["id"]] = it
    store.save("offered", off)
    return items
