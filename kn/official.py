"""Real footage of the actual news event from official accounts (Instagram first, YouTube optional).

Owner 2026-12-13: experiment with real footage on Facebook, Instagram and YouTube (strategy-freeze override).

  candidates(item, post)   clips from the last 48 h whose caption/title matches the story (loose word match; Gemini
                           decides, together with the stock clips, in commons.pick_media)
  download(c, dest)        a ~30 s piece of the chosen clip (video only, no sound), or (None, None)
  frames_ok(clip, c, h)    Gemini looks at 3 frames of the downloaded piece: same event, real field footage, no other
                           agency's logo, nothing graphic. If not OK the reel falls back to stock footage.

Where clips come from:
  Instagram  official API 'Business Discovery' with the bot's own Instagram token: lists other business/creator
             accounts' posts with a direct video link. Works from GitHub (tested 2026-12-13).
  YouTube    public channel feeds + yt-dlp. GitHub's servers are blocked by YouTube ('sign in to confirm you're not
             a bot', tested 2026-12-13), so it is OFF unless FOOTAGE_YOUTUBE=1 (e.g. on a home computer).

Kinds:
  pb     Prasar Bharati (DD News, DD India, AIR): the owner has Prasar Bharati's permission.
  gov    Government of India accounts (PIB, MyGov, Railways, ministries): reused with credit, medium risk.
  party  Parties and leaders: ONLY when the story is about that side (the side the headline names first).
Never add ANI/PTI/Reuters, private TV channels, BCCI/ICC/IPL, film/music labels or DD Sports here.

Off unless FOOTAGE_ENABLED=1. Nothing is saved to git: the index is rebuilt in each run (a few seconds).
Reels with official footage upload to YouTube as PRIVATE (run.py) so the owner can check YouTube's copyright
'Checks' in Studio before making them public.
"""

import base64
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import config  # noqa: F401  (loads .env)
from .config import GEMINI_API_KEY, GEMINI_MODEL

FOOTAGE_ENABLED = os.environ.get("FOOTAGE_ENABLED", "") == "1"
FOOTAGE_YOUTUBE = os.environ.get("FOOTAGE_YOUTUBE", "") == "1"   # off: YouTube blocks yt-dlp on GitHub's servers
PB_PERMISSION_UNTIL = os.environ.get("PB_PERMISSION_UNTIL", "")   # optional end date of the permission, YYYY-MM-DD

MAX_AGE_H = 48        # only clips uploaded in the last 48 hours
CLIP_START = 2        # skip the channel intro / logo sting
CLIP_SECONDS = 30     # enough for most voice-overs without looping
MIN_SECONDS = 4       # a shorter piece is useless
MIN_HEIGHT = 360
VISUAL_MAX = 3          # caption-less official reels offered per story (judged by thumbnail only)
VISUAL_MAX_AGE_H = 6
UA = {"User-Agent": "Mozilla/5.0 (khabar-ek-nazar news bot)"}

LICENCE = {
    "pb": "Prasar Bharati — owner's written permission",
    "gov": "Government of India official channel — reused with credit",
    "party": "Official party/leader channel — reused with credit",
}

# Channel IDs (never change, unlike @handles), checked 2026-12-13. 'about' = the story must mention one of these.
CHANNELS = [
    {"name": "DD News", "id": "UCKwucPzHZ7zCUIf7If-Wo1g", "kind": "pb"},
    {"name": "DD India", "id": "UCGDQNvybfDDeGTf4GtigXaw", "kind": "pb"},
    {"name": "DD Kisan", "id": "UCnDfmcUyhgJp6xC1LmBLfUg", "kind": "pb"},
    {"name": "News On AIR", "id": "UCYOv0QZr2B70Rkx_ZqIA84w", "kind": "pb"},
    {"name": "PIB India", "id": "UCGn6a5SI8SNlj7WylmPD6GQ", "kind": "gov"},
    {"name": "PMO India", "id": "UCDS9hpqUEXsXUIcf0qDcBIA", "kind": "gov"},
    {"name": "Sansad TV", "id": "UCISgnSNwqQ2i8lhCun3KtQg", "kind": "gov"},
    {"name": "MEA India", "id": "UC-wttYGdvP8Roy8mh8VbzKw", "kind": "gov"},
    {"name": "MyGov India", "id": "UCTJpJk8bqQQEqeX58z8eimA", "kind": "gov"},
    {"name": "Health Ministry", "id": "UCsyPEi8BS07G8ZPXmpzIZrg", "kind": "gov"},
    {"name": "ISRO", "id": "UCw5hEVOTfz_AfzsNFWyNlNg", "kind": "gov"},
    {"name": "NDRF", "id": "UCnITGBejfoA1Gzgv_Cshgig", "kind": "gov"},
    {"name": "NHAI", "id": "UClyuu3--aKGTA6C9QhbKKFw", "kind": "gov"},
    {"name": "Narendra Modi", "id": "UC1NF71EwP41VdjAU1iXdLkw", "kind": "party", "side": "bjp",
     "about": ["modi", "मोदी", "प्रधानमंत्री"]},
    {"name": "Amit Shah", "id": "UCnC4JCEAMQetXkR_DVy2onA", "kind": "party", "side": "bjp", "about": ["amit shah", "अमित शाह"]},
    {"name": "Yogi Adityanath", "id": "UCLbKTE8DJz-Yay2WqtQg65Q", "kind": "party", "side": "bjp", "about": ["yogi", "योगी"]},
    {"name": "Rahul Gandhi", "id": "UC1DtEMePmr4O6F2do6BVl7A", "kind": "party", "side": "inc", "about": ["rahul", "राहुल"]},
]

# Instagram usernames, checked 2026-12-13 with Business Discovery from GitHub. Accounts whose reels come without a
# file link today (PIB, Sansad TV, Navy, NHAI, AIR) are kept: that can change post by post.
# DD regional accounts (DD Bihar, DD Jharkhand, DD National, DD Kisan…) exist but give no file links (checked 2026-12-13).
# Big TV/news brand pages: no file links or their logo on every clip; not usable (checked 2026-12-13).
# Party accounts (BJP, Congress, AAP) are left out on purpose: mostly attack edits and memes, not event footage.
# Leaders' own accounts mostly show their own events and are used only for stories about that side.
IG_ACCOUNTS = [
    {"name": "DD News", "ig": "ddnews_official", "kind": "pb"},
    {"name": "DD India", "ig": "ddindialive", "kind": "pb"},
    {"name": "All India Radio News", "ig": "airnewsalerts", "kind": "pb"},
    {"name": "PIB India", "ig": "pibindia", "kind": "gov"},
    {"name": "MyGov India", "ig": "mygovindia", "kind": "gov"},
    {"name": "Sansad TV", "ig": "sansad.tv", "kind": "gov"},
    {"name": "Indian Navy", "ig": "indiannavy", "kind": "gov"},
    {"name": "Ministry of Railways", "ig": "railminindia", "kind": "gov"},
    {"name": "NHAI", "ig": "nhai_official", "kind": "gov"},
    {"name": "MEA India", "ig": "meaindia", "kind": "gov"},
    {"name": "Defence Ministry", "ig": "defenceminindia", "kind": "gov"},
    {"name": "Narendra Modi", "ig": "narendramodi", "kind": "party", "side": "bjp",
     "about": ["modi", "मोदी", "प्रधानमंत्री"]},
    {"name": "Amit Shah", "ig": "amitshahofficial", "kind": "party", "side": "bjp", "about": ["amit shah", "अमित शाह"]},
    {"name": "Rahul Gandhi", "ig": "rahulgandhi", "kind": "party", "side": "inc", "about": ["rahul", "राहुल"]},
    {"name": "Arvind Kejriwal", "ig": "arvindkejriwal", "kind": "party", "side": "aap",
     "about": ["kejriwal", "केजरीवाल", "aam aadmi", "आम आदमी पार्टी"]},
]

# shows, debates, long live streams, bulletins, old footage: not footage of one event
_SKIP = re.compile(
    r"\blive\b|लाइव|debate|बहस|चर्चा|podcast|interview|इंटरव्यू|in-depth|committee report|programme|\bprogram\b|"
    r"bulletin|बुलेटिन|headlines|सुर्खियां|सुर्खियाँ|top \d+|समाचार|samachar|news night|rashtra ?manch|nation ?2 ?nation|"
    r"special report|explained|analysis|विश्लेषण|mausam|मौसम|quiz|throwback|archive|file footage|anniversary|"
    r"वर्षगांठ|जयंती|पुण्यतिथि|briefing|ब्रीफिंग|trailer|teaser|promo|full episode|episode|एपिसोड", re.I)
# sports broadcast rights belong to BCCI/ICC/leagues, even when DD shows them: never
_SPORTS = re.compile(r"cricket|क्रिकेट|\bodi\b|\bt20\b|\bipl\b|\bwpl\b|\bbcci\b|\bicc\b|test match|world cup|वर्ल्ड कप|"
                     r"\b(ind|india|भारत) ?(vs?|बनाम) ?[a-z]{2,}|wicket|विकेट|\bisl\b|pro kabaddi|highlights|हाइलाइट्स", re.I)
_STOP = set("""के की का में से पर और है हैं को ने लिए एक यह वह भी तक साथ नहीं हुआ हुई होगा कर करें किया बाद पहले अब
जानिए क्या कैसे क्यों कौन बड़ा बड़ी नई नया भारत देश सरकार ख़बर खबर न्यूज़ आज लाइव वीडियो
the of and to in for on a an is with by at from as new india indian news live video today latest update government
govt minister ministry shri hon ble भारतीय साल योजना योजनाओं सरकारी करेंगे मिलेगा मिलेंगे मिली लाभ बोले कहा बताया
लोग जनता देखें पूरी बार दिन देशों दोनों बीच कहानी फिर राष्ट्रीय होने होंगे होगा शामिल आशंका साबित can how will what why who world people says said watch know""".split())
# a few common Hindi names/places -> the English word the other side of a bilingual title may use
_ALIAS = {"मोदी": "modi", "प्रधानमंत्री": "pm", "राहुल": "rahul", "गांधी": "gandhi", "योगी": "yogi", "शाह": "shah",
          "कनाडा": "canada", "अमेरिका": "us", "चीन": "china", "पाकिस्तान": "pakistan", "रूस": "russia",
          "दिल्ली": "delhi", "मुंबई": "mumbai", "इसरो": "isro", "संसद": "parliament", "रेलवे": "railway",
          "सेना": "army", "नौसेना": "navy", "वायुसेना": "air force", "किसान": "farmer", "चुनाव": "election",
          "बजट": "budget", "राष्ट्रपति": "president", "मुर्मू": "murmu", "जयशंकर": "jaishankar"}

_index = None   # built once per run


def enabled() -> bool:
    return FOOTAGE_ENABLED and bool(GEMINI_API_KEY)   # Gemini must check every official clip


def _pb_allowed() -> bool:
    if not PB_PERMISSION_UNTIL:
        return True
    return datetime.now(timezone.utc).date().isoformat() <= PB_PERMISSION_UNTIL


# people/party words: a match on these alone is the same person, not the same event
_NAMES = set("""modi narendra rahul gandhi yogi adityanath amit shah bjp congress kejriwal bhagwant mann aam aadmi
murmu jaishankar भाजपा बीजेपी कांग्रेस केजरीवाल अमित आदित्यनाथ नरेंद्र""".split())


def _words(s: str) -> set[str]:
    """Meaningful words; common Hindi names/places become their English form, so 'राहुल' and 'Rahul' count once."""
    out = set()
    for w in re.findall(r"[\wऀ-ॿ]+", (s or "").lower()):
        if len(w) < 3 or w in _STOP or w.isdigit():
            continue
        out.update(_ALIAS[w].split() if w in _ALIAS else [w])
    return {w for w in out if len(w) >= 3 or w == "us"}


def _fetch(ch: dict) -> list[dict]:
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "m": "http://search.yahoo.com/mrss/"}
    r = requests.get(f"https://www.youtube.com/feeds/videos.xml?channel_id={ch['id']}", timeout=15, headers=UA)
    r.raise_for_status()
    now = datetime.now(timezone.utc)
    out = []
    for e in ET.fromstring(r.content).findall("a:entry", ns):
        vid = e.findtext("yt:videoId", "", ns)
        try:
            pub = datetime.fromisoformat(e.findtext("a:published", "", ns))
        except ValueError:
            continue
        age_h = (now - pub).total_seconds() / 3600
        if not vid or age_h > MAX_AGE_H or age_h < 0:
            continue
        g = e.find("m:group", ns)
        thumb = g.find("m:thumbnail", ns) if g is not None else None
        link = e.find("a:link", ns)
        out.append({"key": f"yt:{vid}", "vid": vid, "platform": "youtube", "title": e.findtext("a:title", "", ns).strip(),
                    "desc": (g.findtext("m:description", "", ns) if g is not None else "")[:400],
                    "thumb": thumb.get("url") if thumb is not None else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    "url": link.get("href") if link is not None else f"https://www.youtube.com/watch?v={vid}",
                    "age_h": round(age_h, 1), "channel": ch})
    return out


def _fetch_ig(acc: dict) -> list[dict]:
    from .config import FB_PAGE_TOKEN, IG_USER_ID
    from .instagram import G
    fields = (f"business_discovery.username({acc['ig']}){{media.limit(15){{media_type,timestamp,media_url,"
              f"thumbnail_url,permalink,caption}}}}")
    r = requests.get(G + IG_USER_ID, params={"fields": fields, "access_token": FB_PAGE_TOKEN}, timeout=30)
    r.raise_for_status()
    now = datetime.now(timezone.utc)
    out = []
    for m in ((r.json().get("business_discovery") or {}).get("media") or {}).get("data", []):
        if m.get("media_type") != "VIDEO" or not m.get("media_url"):
            continue   # photos, carousels, and reels with licensed music (no file link)
        try:
            age_h = (now - datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00"))).total_seconds() / 3600
        except (KeyError, ValueError):
            continue
        if age_h > MAX_AGE_H or age_h < 0:
            continue
        cap = (m.get("caption") or "").strip()
        first = re.sub(r"\s+", " ", cap.split("\n")[0])[:160]
        out.append({"key": f"ig:{m['id']}", "platform": "instagram", "title": first, "desc": cap[:400],
                    "thumb": m.get("thumbnail_url", ""), "url": m.get("permalink", ""), "media_url": m["media_url"],
                    "age_h": round(age_h, 1), "channel": acc})
    return out


def _ig_ready() -> bool:
    from .config import FB_PAGE_TOKEN, IG_USER_ID
    return bool(FB_PAGE_TOKEN and IG_USER_ID)


def index() -> list[dict]:
    """All recent videos of all channels (fetched in parallel; a channel that fails is skipped)."""
    global _index
    if _index is None:
        jobs = []
        if _ig_ready():
            jobs += [(_fetch_ig, a) for a in IG_ACCOUNTS if a["kind"] != "pb" or _pb_allowed()]
        if FOOTAGE_YOUTUBE:
            jobs += [(_fetch, c) for c in CHANNELS if c["kind"] != "pb" or _pb_allowed()]
        vids, failed = [], []
        with ThreadPoolExecutor(max_workers=8) as ex:
            for (_, ch), res in zip(jobs, ex.map(_safe_fetch, jobs)):
                if res is None:
                    failed.append(ch["name"])
                else:
                    vids += res
        _index = vids
        print(f"  official footage: {len(vids)} videos from the last {MAX_AGE_H} h"
              + (f" (feeds failed: {', '.join(failed)})" if failed else ""))
    return _index


def _safe_fetch(job):
    fn, ch = job
    try:
        return fn(ch)
    except Exception:
        return None


def usable(title: str) -> bool:
    """Not a show/debate/bulletin/live stream, and no year before this one (anniversaries, old footage)."""
    if _SKIP.search(title or "") or _SPORTS.search(title or ""):
        return False
    this_year = datetime.now(timezone.utc).year
    return not any(int(y) < this_year for y in re.findall(r"\b(19\d\d|20\d\d)\b", title or ""))


def candidates(item: dict, post: dict, limit: int = 3) -> list[dict]:
    """Up to `limit` official clips that share at least 2 real words with the story, best first."""
    story_text = " ".join(str(x) for x in (post.get("headline"), item.get("title"), post.get("photo_search"),
                                           post.get("photo_person"), post.get("location"), post.get("broll")) if x)
    if _SPORTS.search(story_text):
        return []   # cricket/league stories: no official footage (broadcast rights)
    want = _words(story_text)
    side = _story_side(post.get("headline") or item.get("title") or "")
    from .media import _used
    used = _used()
    vids = index()
    df = {}   # in how many videos a word appears: 'bjp' in every BJP title says nothing about the event
    for v in vids:
        for w in _words(v["title"] + " " + v["desc"][:200]):
            df[w] = df.get(w, 0) + 1
    scored = []
    for v in vids:
        ch = v["channel"]
        if ch["kind"] == "party" and ch.get("side") != side:
            continue   # party/leader channels only for stories about that side (the one the headline names first)
        if v["key"] in used or not v.get("thumb") or not usable(v["title"]):
            continue
        common = want & _words(v["title"] + " " + v["desc"][:200])
        weight = sum(1.0 if df.get(w, 0) <= 3 else 0.5 if df.get(w, 0) <= 8 else 0.0 for w in common)
        if weight < 2 or not (common - _NAMES):
            continue   # too weak, or only names in common (same person, not the same event)
        kind_bonus = {"pb": 0.5, "gov": 0.3, "party": 0.0}[ch["kind"]]
        scored.append((weight + kind_bonus - v["age_h"] / 100, v, common))
    scored.sort(key=lambda s: -s[0])
    out, seen_titles = [], set()
    for _, v, common in scored:
        key = re.sub(r"\W+", "", v["title"].lower())[:40]
        if key in seen_titles:   # the same clip re-uploaded by PIB/PMO/DD: one is enough
            continue
        seen_titles.add(key)
        ch = v["channel"]
        out.append({
            "source": ch["name"], "id": v["key"], "platform": v["platform"], "media_url": v.get("media_url", ""),
            "thumb": v["thumb"], "url": v["url"],
            "title": v["title"], "kind": ch["kind"], "license": LICENCE[ch["kind"]],
            "credit": f"वीडियो: {ch['name']}", "representative": False, "official": True,
            "about": f"OFFICIAL real footage from {ch['name']} ({v['platform']}, {v['age_h']} h ago) — "
                     f"{'caption' if v['platform'] == 'instagram' else 'video title'}: {v['title'][:160]}",
            "match": sorted(common)[:8],
        })
        if len(out) >= limit:
            break
    # DD News posts many reels with NO caption: no words to match, but the thumbnail usually shows the news text.
    # Offer the newest few (Prasar Bharati / government only) and let Gemini judge them by the picture.
    blind = [v for v in vids if v["channel"]["kind"] in ("pb", "gov") and v["age_h"] <= VISUAL_MAX_AGE_H
             and v.get("thumb") and v["key"] not in used and len(_words(v["title"] + " " + v["desc"])) < 3]
    for v in sorted(blind, key=lambda v: v["age_h"])[:VISUAL_MAX]:
        ch = v["channel"]
        out.append({
            "source": ch["name"], "id": v["key"], "platform": v["platform"], "media_url": v.get("media_url", ""),
            "thumb": v["thumb"], "url": v["url"], "title": f"({ch['name']} reel, no caption)", "kind": ch["kind"],
            "license": LICENCE[ch["kind"]], "credit": f"वीडियो: {ch['name']}", "representative": False,
            "official": True, "match": [],
            "about": f"OFFICIAL real footage from {ch['name']} ({v['age_h']} h ago), NO caption — judge ONLY by the "
                     f"thumbnail (it often shows the news text); pick it only if it is clearly the same event",
        })
    return out


def _story_side(headline: str) -> str:
    """The party side the headline names FIRST ('राहुल गांधी ने BJP पर निशाना' -> inc), or ''."""
    low, best = headline.lower(), (10 ** 9, "")
    for ch in CHANNELS:
        for k in ch.get("about", []):
            i = low.find(k)
            if i >= 0 and i < best[0]:
                best = (i, ch.get("side", ""))
    return best[1]


def _ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _probe(path: Path) -> tuple[float, int]:
    """(seconds, height) of a video file."""
    r = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="ignore")
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    s = re.search(r"Video:.*?, (\d{2,5})x(\d{2,5})", r.stderr)
    secs = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)) if d else 0.0
    return secs, int(s.group(2)) if s else 0


def download(c: dict, dest: Path, timeout: int = 150):
    """A CLIP_SECONDS piece of the clip, video only -> (path, info) or (None, None). Never raises."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    base = dest.with_suffix("")
    for old in base.parent.glob(base.name + ".*"):
        old.unlink(missing_ok=True)
    path = _download_ig(c, base, timeout) if c.get("platform") == "instagram" else _download_yt(c, base, timeout)
    if not path:
        return None, None
    secs, height = _probe(path)
    if secs < MIN_SECONDS or height < MIN_HEIGHT:
        print(f"  official clip unusable ({c['source']}: {secs:.0f}s, {height}p)")
        path.unlink(missing_ok=True)
        return None, None
    return path, {"type": "video", "source": c["source"], "url": c["url"], "title": c.get("title", ""),
                  "credit": c["credit"], "license": c["license"], "kind": c["kind"], "official": True,
                  "platform": c.get("platform", ""), "representative": False, "seconds": round(secs, 1),
                  "height": height}


def _download_ig(c: dict, base: Path, timeout: int):
    """The reel file from Instagram's own link, then cut to CLIP_SECONDS without sound."""
    raw = base.with_name(base.name + "_full.mp4")
    try:
        r = requests.get(c["media_url"], timeout=timeout, headers=UA)
        r.raise_for_status()
        if len(r.content) > 150 * 1024 * 1024:
            print(f"  official clip too big ({c['source']})")
            return None
        raw.write_bytes(r.content)
        full, _ = _probe(raw)
        start = CLIP_START if full > CLIP_START + 8 else 0
        out = base.with_suffix(".mp4")
        subprocess.run([_ffmpeg(), "-y", "-v", "error", "-ss", str(start), "-i", str(raw), "-t", str(CLIP_SECONDS),
                        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(out)],
                       check=True, timeout=timeout)
        return out
    except Exception as e:
        print(f"  official clip download failed ({c['source']}): {str(e)[:160]}")
        return None
    finally:
        raw.unlink(missing_ok=True)


def _download_yt(c: dict, base: Path, timeout: int):
    cmd = [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist", "--no-part",
           "-f", "bv*[height<=1080][ext=mp4]/bv*[height<=1080]/b[height<=1080]",
           "--match-filter", "!is_live & !was_live & duration <= 3600",
           "--download-sections", f"*{CLIP_START}-{CLIP_START + CLIP_SECONDS}",
           "--ffmpeg-location", _ffmpeg(), "--socket-timeout", "20", "--retries", "2",
           "-o", str(base) + ".%(ext)s", c["url"]]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="ignore")
    except subprocess.TimeoutExpired:
        print(f"  official clip download timed out ({c['source']})")
        return None
    files = [f for f in base.parent.glob(base.name + ".*") if f.suffix in (".mp4", ".webm", ".mkv")]
    if not files:
        print(f"  official clip download failed ({c['source']}): {(r.stderr or r.stdout).strip()[-200:]}")
        return None
    return files[0]


FRAME_CHECK = """These are 3 frames from a clip by the official account "{source}" (title/caption: "{title}").
It would be the moving background footage of a Hindi news reel. News headline: {headline}
Say ok=true ONLY if ALL of these hold:
1. Real camera footage of THIS news event (same occasion and place) or of the exact people/place it is about.
   NOT a different event, NOT just the same person at another occasion, NOT old file footage.
2. Mostly real-world footage. NOT a news studio / anchor desk, panel debate, split screen, talk show, text slide,
   infographic, animation, title card, black screen or channel promo.
3. No logo or watermark of ANOTHER news agency or TV channel (ANI, PTI, IANS, Reuters, AP, AFP, Getty, Aaj Tak, ABP,
   Zee, NDTV, News18, Republic, TV9, India Today, Times Now…). The channel's own small logo is fine.
4. Nothing graphic or distressing: no injured or dead people, blood, bodies, children in distress, violence.
5. The mood fits the news (no celebration footage for a tragedy).
6. Not an edited political attack, meme, mocking caption, campaign slogan or party advertisement.
Return ONLY JSON: {{"ok": true or false, "why": "few words"}}"""


def frames_ok(clip: Path, c: dict, headline: str) -> tuple[bool, str]:
    """Gemini checks 3 frames of the downloaded piece. Any error -> not OK (the reel uses stock instead)."""
    from . import usage
    secs, _ = _probe(clip)
    parts = []
    for at in (min(1.0, secs / 4), secs / 2, max(0.0, secs - 1.5)):
        r = subprocess.run([_ffmpeg(), "-v", "error", "-ss", f"{at:.2f}", "-i", str(clip), "-frames:v", "1",
                            "-vf", "scale=512:-2", "-f", "image2", "-c:v", "mjpeg", "-"], capture_output=True)
        if r.returncode == 0 and r.stdout:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(r.stdout).decode()}})
    if len(parts) < 2:
        return False, "could not read frames"
    parts.append({"text": FRAME_CHECK.format(source=c["source"], title=c.get("title", ""), headline=headline)})
    try:
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                          headers={"x-goog-api-key": GEMINI_API_KEY}, timeout=90,
                          json={"contents": [{"parts": parts}],
                                "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}})
        r.raise_for_status()
        usage.add("photo_check", r.json())
        text = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"].get("parts", []))
        res = json.loads(text.strip().strip("`").removeprefix("json"))
        return bool(res.get("ok") is True), str(res.get("why", ""))[:120]
    except Exception as e:
        return False, f"check failed: {str(e)[:100]}"
