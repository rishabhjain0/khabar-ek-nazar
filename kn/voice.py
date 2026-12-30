"""Reel voice-over: Gemini TTS reads the story's spoken script (post['voice']) as a Hindi news anchor:
Kore (female) or Charon (male) — see pick().

Always the same voice (VOICE_NAME), the mood changes per story (post['voice_tone'], chosen by Gemini when it writes
the post). The style goes in a "DIRECTOR'S NOTES" block — written as a plain sentence, the TTS model reads the
instructions out loud. As a free safety net, audio much longer than the script needs is made again once.
Leading silence is cut, so the first word lands on the reel's first frame.
"""

import base64
import re
import subprocess
import wave
from pathlib import Path

import requests

from . import usage
from .config import (GEMINI_API_KEY, VOICE_NAME, VOICE_MODEL, VOICE_MODEL_BACKUP, VOICE_PRICE, VOICE_OUTRO, VOICE_MALE,
                     VOICE_MALE_CATEGORIES, VOICE_SET, VOICE_SET_FROM)


def _new_voices() -> bool:
    from .store import now_ist
    return bool(VOICE_SET) and now_ist().strftime("%Y-%m-%d") >= VOICE_SET_FROM

API = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"


def enabled() -> bool:
    from .config import VOICE_ON
    return bool(VOICE_ON and GEMINI_API_KEY)


def pick(category, serious_beat=False, story_id=""):
    """Which voice reads this story. From VOICE_SET_FROM: one of VOICE_SET, about a third each, fixed per story id
    (a rebuild keeps the same voice). Before that: Charon (male) for politics, defence, sports, business and any
    political or crime/accident story (serious_beat) when VOICE_MALE is set, else VOICE_NAME."""
    if _new_voices() and story_id:
        import hashlib
        return VOICE_SET[int(hashlib.md5(str(story_id).encode()).hexdigest(), 16) % len(VOICE_SET)]
    return VOICE_MALE if VOICE_MALE and (category in VOICE_MALE_CATEGORIES or serious_beat) else VOICE_NAME


def _prompt(text, tone, male=False):
    if _new_voices():   # owner 2026-12-23: between the loud anchor and casual chat (sample 11, Sulafat, picked)
        return ("### DIRECTOR'S NOTES\n"
                f"Style: a {'male' if male else 'female'} Hindi digital-news presenter (like a popular YouTube / Instagram news "
                "channel) — clear, confident and credible like news, but warm and human, not a loud TV anchor and not "
                "casual chit-chat. Steady medium energy; slightly lift the key names and numbers instead of hitting them "
                f"hard. The first line sounds intriguing, not shouted. Feeling for this story (keep it subtle): {tone or 'informative'}.\n"
                "Pace: natural news-reading pace. After the first sentence (the teaser) hold a short pause of about half a "
                "second, like an anchor just before the reveal, then say the reveal with a slight lift on the name or number. "
                "Small breath between the other sentences; clean Indian Hindi diction.\n\n"
                f"#### TRANSCRIPT\n{text}")
    return ("### DIRECTOR'S NOTES\n"
            f"Style: {'male' if male else 'female'} Hindi TV news anchor. Punchy, confident and authoritative; hits the key words and numbers "
            f"hard; the first sentence lands strong. Mood for this story: {tone or 'confident and lively'}.\n"
            "Pace: brisk news-bulletin pace, crisp diction, short pauses.\n\n"
            f"#### TRANSCRIPT\n{text}")


def _seconds(path):
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def _tts(text, tone, raw, name):
    r, err = None, ""
    for model in dict.fromkeys(m for m in (VOICE_MODEL, VOICE_MODEL_BACKUP) if m):   # main model, then the backup
        for _ in range(2):   # a dropped connection is tried once more
            try:
                r = requests.post(API.format(model), headers={"x-goog-api-key": GEMINI_API_KEY}, timeout=180, json={
                    "contents": [{"parts": [{"text": _prompt(text, tone, male=name == VOICE_MALE)}]}],
                    "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": name}}}}})
                break
            except requests.RequestException as e:
                err = str(e)[:120]
                print(f"    TTS {model}: network error ({err}) — trying again")
                r = None
        if r is not None and r.status_code == 200:
            break
        if r is not None:
            print(f"    TTS {model}: {r.status_code} {r.text[:120]}")
    if r is None:
        raise RuntimeError(f"TTS network error: {err}")
    if r.status_code != 200:
        from . import health
        health.problem(f"TTS {r.status_code}: {r.text[:300]}", "Gemini voice")
        raise RuntimeError(f"TTS {r.status_code}: {r.text[:300]}")
    j = r.json()
    usage.add("voice", j, price=VOICE_PRICE)
    part = j["candidates"][0]["content"]["parts"][0]["inlineData"]
    data, mt = base64.b64decode(part["data"]), part.get("mimeType", "")
    if "wav" in mt:
        raw.write_bytes(data)
    else:   # raw 16-bit PCM (audio/L16;rate=24000)
        rate = int(mt.split("rate=")[-1].split(";")[0]) if "rate=" in mt else 24000
        with wave.open(str(raw), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(data)


LEAK_WORDS = ("director", "style", "pace", "mood", "tone", "anchor", "punchy", "authoritative", "confident",
              "transcript", "keywords", "diction", "sentence", "lands strong", "story")


def heard_ok(wav: Path, script: str) -> tuple[bool, str]:
    """Gemini listens to the voice: is it exactly the script, and nothing else (no style notes read out)?
    ~₹0.05. If the check itself fails (network), the voice is accepted — the length check still applies."""
    import json
    from .config import GEMINI_MODEL
    try:
        b = base64.b64encode(wav.read_bytes()).decode()
        r = requests.post(API.format(GEMINI_MODEL), headers={"x-goog-api-key": GEMINI_API_KEY}, timeout=120, json={
            "contents": [{"parts": [{"inline_data": {"mime_type": "audio/wav", "data": b}}, {"text": (
                "Listen to this Hindi voice-over and compare it with the SCRIPT below.\n"
                "Write down every word spoken (\"heard\"), then decide ok=true ONLY if it speaks the whole script "
                "from start to end, nothing missing, and nothing else — especially NO English instructions about "
                "style, tone, mood, pace or anchor. Numbers said as digits/words and small pronunciation "
                "differences are fine.\n"
                'Reply JSON: {"heard": "...", "ok": true, "why": "short reason if not ok"}\n\n'
                f"SCRIPT: {script}")}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}})
        j = r.json()
        usage.add("voice", j)
        res = json.loads(j["candidates"][0]["content"]["parts"][0]["text"])
        heard = str(res.get("heard", "")).lower()
        import re   # whole words only ('space' is not 'pace')
        leaked = [w for w in LEAK_WORDS if re.search(r"\b" + re.escape(w) + r"\b", heard)]
        if leaked:
            return False, "instructions read out: " + ", ".join(leaked[:3])
        return bool(res.get("ok")), str(res.get("why", ""))[:120]
    except Exception as e:
        print(f"    voice check skipped ({str(e)[:80]})")
        return True, ""


def fit_words(text: str, limit: int = 24) -> str:
    """Keep the voice script within `limit` words by dropping whole pieces from the end (Gemini's '|' subtitle
    breaks, else sentences). The first piece (the hook) always stays."""
    flat = " ".join(str(text).replace("|", " ").split())   # whole SENTENCES only — never stop mid-sentence
    parts = [p.strip() for p in re.split(r"(?<=[।!?])\s+", flat) if p.strip()]
    out, n = [], 0
    for i, p in enumerate(parts):
        k = len(p.split())
        if i and n + k > limit:
            break
        out.append(p); n += k
    return " ".join(out)


MAX_VOICE = 24.0        # owner 2026-12-21: reels max 25 s, so the voice must end by then
VOICE_SPEED = 1.15      # owner 2026-12-31: 1.15x (was 1.10 from 28 Dec) — crisper, chosen from a 3-speed test
LAST_OUTRO_AT = 0.0     # second at which the last speak()'s outro (call to action) starts, roughly


def speak(text, tone, out: Path, name: str = "", outro: str = "") -> float:
    """Write the voice to `out` (.wav, leading silence cut). Returns its length in seconds.
    Every try is checked twice: its length, and Gemini listening to it (whole script, nothing else)."""
    from .reel import _ffmpeg
    global LAST_OUTRO_AT
    text = " ".join(str(text).replace("|", " ").split())   # '|' only marks subtitle breaks
    outro = outro or VOICE_OUTRO
    if outro and outro.rstrip("।?") not in text:   # the sign-off / call to action, added here so it never changes
        text = text.rstrip() + " " + outro
    words = len(text.split())
    # normal speech is ~3 words a second. Far longer = the style notes were read out; far shorter = it stopped early.
    # the anchor reads Hindi at ~1.5-3 words a second; only a far longer take means the notes were read out
    longest, shortest = words / 1.3 + 3, words / 4.5
    raw = out.with_name(out.stem + "_raw.wav")
    for attempt in range(3):
        _tts(text, tone, raw, name or VOICE_NAME)
        secs = _seconds(raw)
        if not shortest <= secs <= longest:
            print(f"    voice {'too long' if secs > longest else 'cut short'} ({secs:.1f}s for {words} words) — making it again")
            continue
        ok, why = heard_ok(raw, text)          # strict: it must SAY the script, and only the script
        if ok:
            break
        print(f"    voice does not match the script ({why}) — making it again")
    else:
        raw.unlink(missing_ok=True)
        raise RuntimeError(f"voice not right in 3 tries — reel goes without voice")
    trim = ("silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
            "silenceremove=start_periods=1:start_threshold=-45dB,areverse")
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", str(raw), "-af", trim,
                    "-ar", "44100", "-ac", "2", str(out)], check=True)
    raw.unlink(missing_ok=True)
    secs = _seconds(out)
    # owner 2026-12-28: every voice 1.1x (the calmer presenter style read at ~2.5 words/s, a little slow); a script
    # still too long for the reel gets a bit more (at most 1.25x in all). atempo keeps the pitch.
    speed = min(max(VOICE_SPEED, secs / MAX_VOICE), 1.25)
    if speed > 1.001:
        fast = out.with_name(out.stem + "_fast.wav")
        subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", str(out), "-af", f"atempo={speed:.3f}",
                        "-ar", "44100", "-ac", "2", str(fast)], check=True)
        fast.replace(out)
        print(f"    voice {secs:.1f}s -> {_seconds(out):.1f}s (x{speed:.2f})")
        secs = _seconds(out)
        if secs > MAX_VOICE + 0.3:
            out.unlink(missing_ok=True)
            raise RuntimeError(f"voice {secs:.1f}s is longer than a reel may be — reel goes without voice")
    # where the outro starts: by its share of the spoken characters (good to ~0.3 s)
    LAST_OUTRO_AT = round(secs * (1 - len(outro) / max(len(text), 1)), 2) if outro else 0.0
    return secs
