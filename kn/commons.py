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

MEDIA_CHECK_PROMPT = """Evaluate these candidate media for a Hindi news post/reel.
News headline: {headline}
{sections}
Rules:
- For PHOTOS (if any): pick the photo that best and truthfully shows the subject (actual person, place, team, object or event type). For a person, the file description must name THAT person — never pick a different person. REJECT any photo with a visible TV channel logo/bug (Aaj Tak, ABP, Zee, NDTV, News18, Republic, TV9, BBC, etc.), publisher watermark/text banner, or news-agency watermark (ANI, PTI, Getty, Reuters, AP, AFP). Also reject logos, maps, charts, screenshots, drawings, collages, blurry/tiny subjects, anything misleading, violent, or embarrassing. If a clean Wikimedia Commons photo and an article og:image both fit, prefer Wikimedia Commons.
- For VIDEOS (if any): pick the video clip whose preview thumbnail best matches the news scene/subject (e.g. parliament/politician for politics, stadium/cricket for sports, rain/flood for weather, market/money for business, hospital/tech/police/etc. as relevant). Reject anything clearly unrelated, misleading, animated/cartoon, or off-topic.
- Photos/videos from Instagram are the real posts of the person/organisation named (e.g. "Instagram @iamsrk"): for a
  story about that person they are the best choice — but ONLY if the preview clearly shows THAT person (an account
  also posts other people, brand events and posters: never pick those). Reject any Instagram post whose preview has
  big on-screen text, a title card, a poster/logo design or a promo graphic (our reel puts its own text on top).
- Prefer sharp, large photos (the size is in the description) — portrait/vertical ones fill a phone screen best; avoid
  small or blurry ones when a sharper one shows the same thing. good_photos: every DIFFERENT fitting photo (not the same
  picture twice).
- NEVER pick a diagram, infographic, chart, map, illustration with labels, or ANY picture with visible words/letters
  on it — even from Wikimedia Commons; and never a picture of a different place/planet/thing than the story names.
  For space stories prefer real NASA photos. best_photo must be the single most striking real picture.
{official_rule}If none fit in a category, return -1 for that category.
good_photos / good_videos: ALL indexes that clearly fit this story (the reel cuts between several shots), best first;
never include anything that shows a different person, a TV logo, a watermark, text graphics or something off-topic.
rejected_photos: indexes of photos that must NOT be shown (TV logo, watermark, text banner, a different person, graphic/violent, off-topic).
Return ONLY JSON: {{"best_photo": index or -1, "best_video": index or -1, "good_photos": [..], "good_videos": [..], "rejected_photos": [..], {backup_field}"why": "few words"}}"""
OFFICIAL_RULE = """- VIDEOS marked OFFICIAL are real footage from official channels. Pick an OFFICIAL video as best_video ONLY if its title AND thumbnail show THE SAME event as the headline (same occasion and place, not just the same person or topic). Never pick one that is a studio/anchor/debate/graphic thumbnail. If an OFFICIAL video fits, prefer it over stock.
- backup_video: the best NON-official video (stock) for this news, or -1. It is used if the official clip fails later checks.
"""
LAST_BACKUP_VIDEO = -1   # pick_media's backup (non-official) video index from the last call
LAST_PICK_WHY = ""       # Gemini's few-word reason from the last pick_media call (logged when official clips were offered)


def _clean(t: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub("", t or ""))).strip()


def _meta(info, key):
    return _clean((info.get("extmetadata", {}).get(key) or {}).get("value", ""))


def _recent_titles() -> set[str]:
    u = store.load("commons_usage", {})
    cutoff = store.now_ist().toordinal() - REUSE_DAYS
    return {k for k, v in u.items() if v >= cutoff}


def _remember_title(title: str):
    u = store.load("commons_usage", {})
    u[title] = store.now_ist().toordinal()
    store.save("commons_usage", dict(list(u.items())[-500:]))


def search(query: str, limit=12) -> list[dict]:
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": limit,
        "gsrsearch": f"{query} filetype:bitmap", "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1280,
    }
    r = requests.get(API, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    recent = _recent_titles()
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


def search_videos(query: str, limit=8) -> list[dict]:
    """Search Wikimedia Commons for free-licence video clips with preview thumbnails."""
    if not (query or "").strip():
        return []
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": limit,
        "gsrsearch": f"{query} filetype:video", "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata|mediatype", "iiurlwidth": 640,
    }
    r = requests.get(API, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    recent = _recent_titles()
    out = []
    for p in pages:
        info = (p.get("imageinfo") or [{}])[0]
        lic = _meta(info, "LicenseShortName")
        restrictions = _meta(info, "Restrictions").lower()
        thumb = info.get("thumburl") or ""
        if (info.get("mediatype") != "VIDEO" or not thumb or not info.get("url")
                or info.get("size", 0) > 60 * 1024 * 1024 or not lic.lower().startswith(FREE)
                or "trademark" in restrictions or p["title"] in recent):
            continue
        artist = _meta(info, "Artist") or _meta(info, "Credit") or "Unknown"
        out.append({
            "source": "Wikimedia Commons",
            "title": p["title"], "url": info["url"], "thumb": thumb, "page": info.get("descriptionurl", ""),
            "license": lic, "artist": artist[:60],
            "about": (p["title"][5:].rsplit(".", 1)[0] + " — " + _meta(info, "ImageDescription"))[:300],
            "representative": False,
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


def _shrink(data: bytes, side=640) -> bytes:
    """A small JPEG copy for the Gemini check (big article photos cost many more tokens)."""
    from PIL import Image
    import io
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        im.thumbnail((side, side))
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
        return buf.getvalue()
    except Exception:
        return data


def _small(url: str) -> bytes:
    if "wikimedia.org" in url:
        return _get(_thumb(url, 500))   # small copy for the Gemini check (cheap)
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.content


LAST_REJECTED_PHOTOS, LAST_SEEN_PHOTOS = set(), set()
LAST_PEOPLE_IN = {}   # ("p"|"v", candidate index) -> names of the story's people visible in it   # what the check refused / actually looked at
LAST_GOOD_PHOTOS, LAST_GOOD_VIDEOS = [], []   # every candidate the media check found fitting (for several shots)


def pick_media(headline: str, photo_query: str = "", photo_cands: list[dict] = (),
               video_query: str = "", video_cands: list[dict] = (), people: list[str] = (), focus: str = "") -> tuple[int, int]:
    """One merged Gemini Vision call to pick the best photo and/or video from candidates. Returns (photo_idx, video_idx)."""
    global LAST_BACKUP_VIDEO, LAST_GOOD_PHOTOS, LAST_GOOD_VIDEOS
    LAST_BACKUP_VIDEO = -1
    LAST_GOOD_PHOTOS, LAST_GOOD_VIDEOS = [], []
    LAST_REJECTED_PHOTOS.clear(); LAST_SEEN_PHOTOS.clear(); LAST_PEOPLE_IN.clear()
    if not GEMINI_API_KEY or (not photo_cands and not video_cands):
        return -1, -1
    parts, sections = [], []
    p_map, v_map = [], []
    if photo_cands:
        lines = []
        for idx, c in enumerate(photo_cands):
            try:
                img_bytes = _shrink(c["bytes"]) if c.get("bytes") else _small(c["thumb"])   # small copy: same cost for more photos
                mime = c.get("mime") or "image/jpeg"
                if mime not in ("image/jpeg", "image/png", "image/webp"):
                    mime = "image/jpeg"
            except Exception:
                continue
            p_idx = len(p_map)
            p_map.append(idx)
            parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(img_bytes).decode()}})
            lines.append(f"PHOTO {p_idx}: {c.get('about', '')}")
        if lines:
            sections.append(f"Photo search used: {photo_query}\n" + "\n".join(lines))
    if video_cands:
        lines = []
        for idx, c in enumerate(video_cands):
            if not c.get("thumb"):
                continue
            try:
                img_bytes = _small(c["thumb"])
            except Exception:
                continue
            v_idx = len(v_map)
            v_map.append(idx)
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img_bytes).decode()}})
            tag = "OFFICIAL " if c.get("official") else ""
            lines.append(f"VIDEO {v_idx}: {tag}({c.get('source', 'Stock')}) {c.get('about', '')}")
        if lines:
            sections.append(f"Video search used: {video_query}\n" + "\n".join(lines))
    if not sections:
        return -1, -1
    has_official = any(video_cands[i].get("official") for i in v_map)
    people = [str(p) for p in people if str(p).strip()][:3]
    people_rule = ("" if len(people) < 1 else   # owner 2026-12-30: also 1 person — the first shot must show them
        f"\nPEOPLE in this story: {', '.join(people)}. For EVERY photo and video you list in good_photos / good_videos, "
        "say which of these people are clearly visible (recognisable face) in people_in, e.g. "
        '{"P0": ["' + people[0] + '"], "V2": ["' + '", "'.join(people[:2]) + '"]}. '   # 31 Dec: 1 person crashed here
        + ("A photo showing them TOGETHER is the best best_photo — but that is a preference, not a requirement: if no "
           "photo shows them together, still list every clear photo of EACH person on their own in good_photos. "
           if len(people) > 1 else "")
        + "Never reject a photo only because another person is missing. Never name a person who is not clearly visible.\n")
    if focus:   # owner 2026-12-28: what the viewer must SEE (the new home, the derailed train…), not just who is in the news
        parts.append({"text": f"WHAT THE PICTURES MUST SHOW: {focus}. Pick (and rank first in good_photos/good_videos) the "
                              "photos/videos that show exactly this. A plain portrait of the person is only a backup when "
                              "nothing shows it — but then DO pick it: a clear photo of the story's person is always better "
                              "than no picture. Never pick unrelated posts (other events, ads, other people)."})
    parts.append({"text": MEDIA_CHECK_PROMPT.format(
        headline=headline, sections="\n\n".join(sections), official_rule=OFFICIAL_RULE if has_official else "",
        backup_field='"backup_video": index or -1, ' if has_official else "")
        + (people_rule + 'Also return "people_in": {...} in the same JSON.' if people_rule else "")})
    body = {"contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
    for attempt in range(2):   # 2026-12-23: a garbled reply ("Invalid \\uXXXX escape") once skipped the whole check
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                          headers={"x-goog-api-key": GEMINI_API_KEY}, json=body, timeout=90)
        r.raise_for_status()
        usage.add("photo_check", r.json())
        text = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"].get("parts", []))
        text = re.sub(r"\\u(?![0-9a-fA-F]{4})", r"\\\\u", text.strip().strip("`").removeprefix("json"))
        try:
            res = json.loads(text)
            break
        except ValueError:
            if attempt:
                raise
            print("    media check reply was garbled — asking again")
    bp, bv = res.get("best_photo", -1), res.get("best_video", -1)
    best_p = p_map[bp] if isinstance(bp, int) and 0 <= bp < len(p_map) else -1
    best_v = v_map[bv] if isinstance(bv, int) and 0 <= bv < len(v_map) else -1
    global LAST_PICK_WHY
    LAST_PICK_WHY = str(res.get("why", ""))[:160]
    LAST_GOOD_PHOTOS = [p_map[i] for i in (res.get("good_photos") or []) if isinstance(i, int) and 0 <= i < len(p_map)]
    LAST_GOOD_VIDEOS = [v_map[i] for i in (res.get("good_videos") or []) if isinstance(i, int) and 0 <= i < len(v_map)]
    LAST_PEOPLE_IN.clear()
    for k, who in (res.get("people_in") or {}).items():   # "P3" / "V1" -> names (multi-person stories)
        try:
            kind, i = str(k)[0].upper(), int(str(k)[1:])
            idx = (p_map if kind == "P" else v_map)[i]
            LAST_PEOPLE_IN[(kind.lower(), idx)] = {str(w) for w in (who or []) if str(w) in people}
        except (ValueError, IndexError):
            continue
    LAST_REJECTED_PHOTOS.update({p_map[i] for i in (res.get("rejected_photos") or []) if isinstance(i, int) and 0 <= i < len(p_map)})
    LAST_SEEN_PHOTOS.clear(); LAST_SEEN_PHOTOS.update(p_map)
    bk = res.get("backup_video", -1)
    LAST_BACKUP_VIDEO = v_map[bk] if isinstance(bk, int) and 0 <= bk < len(v_map) else -1
    if LAST_BACKUP_VIDEO >= 0 and video_cands[LAST_BACKUP_VIDEO].get("official"):
        LAST_BACKUP_VIDEO = -1   # the backup must be stock
    return best_p, best_v


def credit(c: dict) -> str:
    return f"{c['artist']} / Wikimedia Commons ({c['license']})"


def _names(person: str, text: str) -> bool:
    """Does the file title/description name this person? Allows spelling variants (Suryavanshi ~ Sooryavanshi)."""
    words = re.findall(r"[a-z]+", text.lower())
    parts = [w for w in re.findall(r"[a-z]+", person.lower()) if len(w) > 2]
    # every name part (first AND last name) must appear, so "Digangana Suryavanshi" never passes for Vaibhav
    return bool(parts) and all(any(difflib.SequenceMatcher(None, p, w).ratio() >= 0.8 for w in words) for p in parts)


def photo_candidates(query: str, person: str = "", limit: int = 4) -> list[dict]:
    query = (query or "").strip()
    if not query:
        return []
    cands = search(query)
    if person:
        cands = [c for c in cands if _names(person, c["about"])]
    return cands[:limit]


def download_photo(c: dict, dest: Path, remember: bool = True) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(_get(_thumb(c["thumb"], 960)))   # card photo area is 1080 wide; 960 is a standard size
    if remember:
        _remember_title(c["title"])
    return dest


def download_video(c: dict, dest: Path, remember: bool = True) -> tuple[Path, dict]:
    ext = Path(c["url"].split("?")[0]).suffix.lower() or ".webm"
    out = dest.with_suffix(ext)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(_get(c["url"]))
    if remember:
        _remember_title(c["title"])
    info = {
        "type": "video", "source": "Wikimedia Commons", "url": c.get("page", ""),
        "credit": credit(c), "license": c.get("license", "free licence (Commons)"), "representative": False,
    }
    return out, info


def photo_for(query: str, headline: str, dest: Path, remember=True, person: str = "") -> tuple[Path | None, dict | None]:
    """Returns (downloaded photo, candidate info) or (None, None). Never raises.
    person: if the photo should show a specific person, only files that name that person are allowed."""
    if not (query or "").strip() or not GEMINI_API_KEY:
        return None, None
    try:
        cands = photo_candidates(query, person=person)
        if not cands:
            return None, None
        best, _ = pick_media(headline, photo_query=query, photo_cands=cands)
        if best < 0:
            return None, None
        c = cands[best]
        return download_photo(c, dest, remember=remember), c
    except Exception as e:   # network / API / parsing: fall back to the library
        print(f"    commons photo skipped ({query}): {str(e)[:120]}")
        return None, None
