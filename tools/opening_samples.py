"""Opening A/B test samples: the same story rendered with opening A (as now) and opening B (big hook on every look,
video kept moving), sent to Telegram side by side for the owner's approval. Nothing is posted.
usage: python tools/opening_samples.py [--no-send]"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))
from kn import media, photos, reel, telegram, voice  # noqa: E402
from style_samples import ITEM, POST  # noqa: E402

OUT = ROOT / "output" / "opening_samples"
DATE = "14 दिसंबर 2026"
# (file name, look, opening, use stock video?, caption)
SAMPLES = [
    ("1_live_A", "live", "A", False, "A · आज जैसा: LIVE लुक, बिना बड़े हुक के"),
    ("2_live_B", "live", "B", False, "B · नया: वही LIVE लुक, पहले 2 सेकंड बड़ा हुक"),
    ("3_video_A", "glass", "A", True, "A · आज जैसा: स्टॉक वीडियो ग्लास लुक में रुकी हुई फ़ोटो बन जाता है"),
    ("4_video_B", "story", "B", True, "B · नया: बड़ा हुक + वीडियो चलता रहता है"),
]


WANT_CTA = ["follow", "daily", "share", "like"]   # one of each end card in the 4 samples


def sample_id(name, key):
    """A story id for this sample whose end card is `key` (the CTA rotates by id)."""
    for k in range(500):
        sid = f"sample_{name}_{k}"
        if reel.end_cta({"id": sid})["key"] == key:
            return sid
    return f"sample_{name}"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    photo, _ = photos.for_story("office_jobs", "jobs", ITEM["id"], remember=False)
    clip, info = media.stock_video("office workers job interview", OUT / "clip.mp4") if not (OUT / "clip.mp4").exists() \
        else (OUT / "clip.mp4", {"source": "cached"})
    for (name, style, opening, use_video, cap), key in zip(SAMPLES, WANT_CTA):
        item = dict(ITEM, id=sample_id(name, key))
        cta = reel.end_cta(item)
        vo = OUT / f"voice_{key}.wav"
        secs = voice.speak(POST["voice"], POST["voice_tone"], vo, name="Kore", outro=cta["say"])
        out = OUT / f"{name}.mp4"
        reel.render_reel(item, POST, out, DATE, photo=photo, style=style, video=clip if use_video else None,
                         representative=True, voice=vo, voice_secs=secs, opening=opening, cta_at=voice.LAST_OUTRO_AT)
        print("made", out, reel.LAST_STYLE, reel.LAST_OPENING, cta["key"], f"voice {secs:.1f}s cta at {voice.LAST_OUTRO_AT}s",
              f"reel {reel.audio_seconds(out):.1f}s")
        if "--no-send" not in sys.argv:
            telegram.send_media(out, f"🧪 {name[0]}/4 — {cap}\n🗣 एंड-कार्ड: {cta['say']}", video=True)


if __name__ == "__main__":
    main()
