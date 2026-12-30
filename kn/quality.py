"""Quality check of every finished reel, before anyone sees it (owner 2026-12-28). No Gemini call.

check_reel(video, post) -> {"score": 0-100, "issues": [Hindi notes]}
  • picture: black frames, no real picture (a flat colour background), very dark frames — at 5 moments
  • sound: silent or mostly silent voice track
  • length: shorter than 10 s or longer than 26 s
  • script: problems the writer's checks could not fix (post["_problems"])
A score under PASS puts a warning on the preview, and the bot never posts that reel by itself (auto-posts skip it).
"""

import re
import subprocess
import tempfile
from pathlib import Path

PASS = 60


def _ffmpeg():
    from .reel import _ffmpeg as f
    return f()


def _frame_stats(video, t, tmp):
    from PIL import Image, ImageStat
    out = Path(tmp) / f"f{t:.2f}.jpg"
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                    "-vf", "scale=180:-2", str(out)], check=True)
    im = Image.open(out).convert("L")
    w, h = im.size
    pic = im.crop((0, int(h * 0.13), w, int(h * 0.42)))   # the picture area (also where a horizontal photo sits)
    st = ImageStat.Stat(pic)
    return st.mean[0], st.stddev[0]


def _audio(video):
    """(mean volume dB, share of the track that is silent)"""
    p = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(video), "-af", "volumedetect,silencedetect=noise=-38dB:d=0.6",
                        "-vn", "-f", "null", "-"], capture_output=True, text=True, errors="ignore")
    err = p.stderr
    mean = re.search(r"mean_volume:\s*(-?[\d.]+) dB", err)
    dur = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", err)
    total = (int(dur.group(1)) * 3600 + int(dur.group(2)) * 60 + float(dur.group(3))) if dur else 0
    silent = sum(float(x) for x in re.findall(r"silence_duration:\s*([\d.]+)", err))
    return (float(mean.group(1)) if mean else -91.0), (silent / total if total else 1.0), total


def check_reel(video, post=None):
    issues, score = [], 100
    try:
        mean_db, silent, total = _audio(video)
        if total and not 10 <= total <= 26:
            issues.append(f"लंबाई {total:.0f} सेकंड (10-26 होनी चाहिए)")
            score -= 15
        if mean_db < -45 or silent > 0.45:
            issues.append("आवाज़ नहीं/बहुत कम" if mean_db < -45 else f"{silent * 100:.0f}% हिस्सा ख़ामोश")
            score -= 30
        with tempfile.TemporaryDirectory() as tmp:
            moments = [0.4, total * 0.25, total * 0.5, total * 0.75, max(0.5, total - 0.8)] if total else [0.4]
            black = flat = dark = 0
            for t in moments:
                m, sd = _frame_stats(video, t, tmp)
                if m < 14:
                    black += 1
                elif sd < 14:
                    flat += 1
                elif m < 32:
                    dark += 1
        if black:
            issues.append(f"{black} जगह काली स्क्रीन")
            score -= min(50, 25 * black)
        if flat:
            issues.append(f"{flat} जगह असली तस्वीर नहीं (सादा बैकग्राउंड)")
            score -= min(50, 20 * flat)
        if dark >= 2:
            issues.append("तस्वीरें बहुत अँधेरी")
            score -= 10
    except Exception as e:
        issues.append(f"जाँच नहीं हो पाई ({str(e)[:60]})")
    left = [p for p in ((post or {}).get("_problems") or []) if not str(p).startswith("👤")]
    if left:
        issues.append("स्क्रिप्ट में बची दिक्कत")
        score -= 10
    return {"score": max(0, score), "issues": issues}


# ---------------------------------------------------------------------------------------------------------------
# Final gate (owner 2026-12-31): most reels go out without anyone checking them, so a reel the bot would post by
# itself must pass every rule below. A blocked reel still reaches Telegram (with the reasons) and posts only on ✅.
# No Gemini here.

TV_SITES = re.compile(r"aajtak|abplive|abpnews|zeenews|ndtv|news18|tv9|indiatv|republicworld|timesnownews|newsnation|news24|indiatoday", re.I)
IG_LIMITED = re.compile(r"कास्टिंग काउच|casting couch|यौन शोषण|बलात्कार|रेप |अश्लील|न्यूड|MMS", re.I)
SCRIPT_BLOCK = ("voice में ग़लत तथ्य",)   # replay 31 Dec: hook/length/opening notes did not predict weak reels -> warnings only
STOCK = ("pixabay", "pexels")


def gate(item, post, media, people_in):
    """Reasons (Hindi) this reel must not be posted without your ✅ — empty = passes."""
    why = []
    real = [m for m in media if m.get("source") and not any(s in str(m.get("source")).lower() for s in STOCK)]
    people = [str(p) for p in ((post.get("_facts") or {}).get("people") or []) if str(p).strip()]
    person_story = bool(people) or bool(str(post.get("photo_person") or "").strip())
    if person_story and not real:
        why.append("सिर्फ़ stock वीडियो — ख़बर वाले व्यक्ति की कोई असली तस्वीर नहीं")
    if item.get("celeb_post") and post.get("_no_own_post"):
        why.append("📸 सितारे की अपनी पोस्ट नहीं मिली")
    if people and people_in:
        main = people[0]
        seen = set().union(*people_in.values()) if people_in else set()
        toks = [t for t in re.findall(r"[a-z]{4,}", main.lower())]
        own = any(str(m.get("source", "")).lower().startswith("instagram @") and any(t in str(m["source"]).lower() for t in toks)
                  for m in real)   # their own account shows them even if the check did not recognise the face
        if main not in seen and not own:
            why.append(f"hook वाले व्यक्ति ({main}) की तस्वीर reel में नहीं")
    for p in post.get("_problems") or []:
        if any(str(p).startswith(s) or s in str(p) for s in SCRIPT_BLOCK):
            why.append("स्क्रिप्ट: " + str(p)[:90])
    if IG_LIMITED.search(f"{post.get('headline', '')} {post.get('voice', '')}"):
        why.append("ऐसे विषय Instagram दबा देता है (कास्टिंग काउच/यौन)")
    return list(dict.fromkeys(why))


# ---------------------------------------------------------------------------------------------------------------
# Viewer test — TRIAL (owner 2026-12-31): one cheap Gemini call looks at 4 frames + the script like a viewer.
# Only recorded (entry["viewer_test"]); it blocks nothing until the trial shows it predicts the skip rate.

VIEWER_PROMPT = """You are a typical Indian Instagram user scrolling Reels. These 4 frames are from one Hindi news reel
(at 0.3 s, 1.5 s, 5 s and 10 s). Hook text: "{hook}". Spoken script: "{voice}".
Rate honestly, 1-10 each:
- stop: would the FIRST frame make you stop scrolling?
- match: do the pictures clearly show who/what the hook talks about?
- read: is the text easy to read at a glance?
- care: do you know / care about this person or event?
- finish: would you watch to the end?
Return ONLY JSON: {{"stop": n, "match": n, "read": n, "care": n, "finish": n, "why": "one short English sentence"}}"""


def viewer_test(video, post):
    import base64, json as _json, requests
    from .config import GEMINI_API_KEY, GEMINI_MODEL
    from .rewrite import API
    from . import usage
    if not GEMINI_API_KEY:
        return None
    parts = []
    with tempfile.TemporaryDirectory() as tmp:
        for t in (0.3, 1.5, 5.0, 10.0):
            out = Path(tmp) / f"v{t}.jpg"
            subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                            "-vf", "scale=360:-2", "-q:v", "4", str(out)], check=False)
            if out.exists():
                parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(out.read_bytes()).decode()}})
    if not parts:
        return None
    hook = str(post.get("reel_hook") or post.get("headline") or "").replace('"', "'")[:120]
    voice = str(post.get("voice") or "").replace("|", " ").replace('"', "'")[:500]
    parts.append({"text": VIEWER_PROMPT.format(hook=hook, voice=voice)})
    r = requests.post(API.format(GEMINI_MODEL), headers={"x-goog-api-key": GEMINI_API_KEY}, timeout=60,
                      json={"contents": [{"parts": parts}], "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}})
    if r.status_code != 200:
        return None
    usage.add("viewer_test", r.json())
    try:
        res = _json.loads("".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"]))
        sc = {k: int(res.get(k) or 0) for k in ("stop", "match", "read", "care", "finish")}
        return {**sc, "total": round(sum(sc.values()) / 5, 1), "why": str(res.get("why", ""))[:160]}
    except Exception:
        return None
