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
