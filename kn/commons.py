"""Real photos for a story from Wikimedia Commons (free licences only), checked by Gemini.

1. The writer call gives a short English search phrase (photo_search), e.g. "Virat Kohli", "Srinagar snow".
2. Commons search -> keep only free licences (public domain / CC0 / CC BY / CC BY-SA), real photos, big enough,
   not used in the last few days.
3. One small Gemini vision call looks at up to 4 candidates and picks the one that fits the news (or none).
4. The chosen photo is downloaded; its credit line goes on the image and in the caption.
If anything fails or nothing fits, the caller falls back to our own library (photos.for_story).
"""

import base64
import difflib
import html
import json
import re
import time
from pathlib import Path

import requests

from . import store, usage
from .config import GEMINI_API_KEY, GEMINI_MODEL, PAGE_URL

API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia bot policy: identify the bot and give a contact link, otherwise downloads get rate-limited (429)
HEADERS = {"User-Agent": f"KhabarEkNazarBot/1.0 ({PAGE_URL}; Hindi news page, photos credited) python-requests"}
FREE = ("cc0", "public domain", "pd", "cc by", "cc-by", "godl")          # CC BY and CC BY-SA (Commons hosts no NC/ND)
REUSE_DAYS = 5
_TAG = re.compile(r"<[^>]+>")

CHECK_PROMPT = """These {n} photos (numbered 0 to {last}, in order) are candidates for a Hindi Facebook news post.
News headline: {headline}
Photo search used: {query}
What each file says it shows (from Wikimedia):
{captions}

Pick the photo that best and truthfully shows the subject of the news (the actual person, place, team, object or
event type). For a person, the file title/description must name THAT person — never pick a photo of someone else
(e.g. a teammate) even if it looks similar. Reject: logos, maps, charts, documents, screenshots, drawings, collages, blurry or tiny subjects,
a different person, anything misleading, violent, or embarrassing for the person shown, and museum objects,
antiques, old paintings or historical photos unless the news is about that exact object or history.
A reader should look at it and think "yes, that is what this news is about"; if not, return -1.
Return ONLY JSON: {{"best": index or -1 if none fits, "why": "few words"}}"""


def _clean(t: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub("", t or ""))).strip()


def _meta(info, key):
    return _clean((info.get("extmetadata", {}).get(key) or {}).get("value", ""))


def search(query: str, limit=12) -> list[dict]:
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": limit,
        "gsrsearch": f"{query} filetype:bitmap", "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1280,
    }
    r = requests.get(API, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    usage = store.load("commons_usage", {})
    recent = {k for k, v in usage.items() if v >= (store.now_ist().toordinal() - REUSE_DAYS)}
    out = []
    for p in pages:
        info = (p.get("imageinfo") or [{}])[0]
        lic = _meta(info, "LicenseShortName")
        restrictions = _meta(info, "Restrictions").lower()
        if (info.get("mime") not in ("image/jpeg", "image/png") or info.get("width", 0) < 900
                or info.get("height", 0) < 500 or not lic.lower().startswith(FREE)
                or "trademark" in restrictions or p["title"] in recent):
            continue
        artist = _meta(info, "Artist") or _meta(info, "Credit") or "Unknown"
        out.append({
            "title": p["title"], "thumb": info.get("thumburl") or info["url"], "page": info.get("descriptionurl", ""),
            "license": lic, "artist": artist[:60],
            "about": (p["title"][5:].rsplit(".", 1)[0] + " — " + _meta(info, "ImageDescription"))[:300],
            "attribution": _meta(info, "AttributionRequired").lower() != "false",
        })
    return out


def _get(url: str) -> bytes:
    """Download politely: Wikimedia rate-limits bursts (429), so wait and retry."""
    for wait in (0, 3, 8, 15):
        time.sleep(wait)
        r = requests.get(url, headers=HEADERS, timeout=60)
        if r.status_code != 429:
            r.raise_for_status()
            return r.content
    r.raise_for_status()


def _thumb(url: str, width: int) -> str:
    """Commons thumbnail URL at a standard width (w.wiki/GHai). Originals are rate-limited hard, thumbs are not."""
    url = url.split("?")[0]
    if "/thumb/" in url:
        return re.sub(r"/\d+px-", f"/{width}px-", url)
    name = url.rsplit("/", 1)[1]
    return url.replace("/wikipedia/commons/", "/wikipedia/commons/thumb/", 1) + f"/{width}px-{name}"


def _small(url: str) -> bytes:
    return _get(_thumb(url, 500))   # small copy for the Gemini check (cheap)


def _pick(cands: list[dict], headline: str, query: str) -> int:
    parts = []
    for c in cands:
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(_small(c["thumb"])).decode()}})
    captions = "\n".join(f"{i}: {c['about']}" for i, c in enumerate(cands))
    parts.append({"text": CHECK_PROMPT.format(n=len(cands), last=len(cands) - 1, headline=headline, query=query,
                                              captions=captions)})
    body = {"contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
    r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                      headers={"x-goog-api-key": GEMINI_API_KEY}, json=body, timeout=90)
    r.raise_for_status()
    usage.add("photo_check", r.json())
    text = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"].get("parts", []))
    best = json.loads(text.strip().strip("`").removeprefix("json")).get("best", -1)
    return best if isinstance(best, int) and 0 <= best < len(cands) else -1


def credit(c: dict) -> str:
    return f"{c['artist']} / Wikimedia Commons ({c['license']})"


def _names(person: str, text: str) -> bool:
    """Does the file title/description name this person? Allows spelling variants (Suryavanshi ~ Sooryavanshi)."""
    words = re.findall(r"[a-z]+", text.lower())
    parts = [w for w in re.findall(r"[a-z]+", person.lower()) if len(w) > 2]
    # every name part (first AND last name) must appear, so "Digangana Suryavanshi" never passes for Vaibhav
    return bool(parts) and all(any(difflib.SequenceMatcher(None, p, w).ratio() >= 0.8 for w in words) for p in parts)


def photo_for(query: str, headline: str, dest: Path, remember=True, person: str = "") -> tuple[Path | None, dict | None]:
    """Returns (downloaded photo, candidate info) or (None, None). Never raises.
    person: if the photo should show a specific person, only files that name that person are allowed."""
    query = (query or "").strip()
    if not query or not GEMINI_API_KEY:
        return None, None
    try:
        cands = search(query)
        if person:
            cands = [c for c in cands if _names(person, c["about"])]
        cands = cands[:4]
        if not cands:
            return None, None
        best = _pick(cands, headline, query)
        if best < 0:
            return None, None
        c = cands[best]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(_get(_thumb(c["thumb"], 960)))   # card photo area is 1080 wide; 960 is a standard size
        if remember:
            usage = store.load("commons_usage", {})
            usage[c["title"]] = store.now_ist().toordinal()
            store.save("commons_usage", dict(list(usage.items())[-500:]))
        return dest, c
    except Exception as e:   # network / API / parsing: fall back to the library
        print(f"    commons photo skipped ({query}): {str(e)[:120]}")
        return None, None
