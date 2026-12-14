"""Clean-format samples: the same story, voice and end card in the current look and in the 3 clean formats, sent to
Telegram for the owner to choose. Nothing is posted.
usage: python tools/clean_samples.py [--no-send]"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))
from kn import photos, reel, telegram, voice  # noqa: E402
import opening_samples as o  # noqa: E402

OUT = ROOT / "output" / "clean_samples"
# the voice with subtitle breaks marked the way Gemini now writes them (same spoken words)
POST = dict(o.POST, voice="छह हजार छह सौ बारह सरकारी पदों पर आवेदन! | अमर उजाला की रिपोर्ट के मुताबिक | EXIM बैंक और SIDBI "
                          "समेत छह संस्थानों में | भर्तियों की अंतिम तिथि आज है। | दसवीं पास से लेकर पोस्ट ग्रेजुएट युवा | "
                          "तुरंत आवेदन करें।")
# (file, look, stock video?, caption)
SAMPLES = [
    ("0_now", "story", True, "आज जैसा (तुलना के लिए) — अब किनारों पर ज़्यादा जगह"),
    ("1_subtitle", "clean_sub", True, "क्लीन 1 · सबटाइटल: पूरी स्क्रीन पर वीडियो, बीच में बड़े सबटाइटल जो एंकर बोल रही है"),
    ("2_chips", "clean_chip", False, "क्लीन 2 · हेडलाइन + चिप: ऊपर छोटी हेडलाइन, नीचे सफ़ेद डिब्बों में बोले जा रहे शब्द (यहाँ फ़ोटो के साथ)"),
    ("3_split", "clean_split", True, "क्लीन 3 · स्प्लिट: ऊपर वीडियो, नीचे साफ़ काले हिस्से में बहुत बड़े शब्द"),
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    photo, _ = photos.for_story("office_jobs", "jobs", o.ITEM["id"], remember=False)
    clip = o.OUT / "clip.mp4"
    item = dict(o.ITEM, id=o.sample_id("clean", "follow"))
    cta = reel.end_cta(item)
    vo = OUT / "voice.wav"
    if vo.exists():
        secs = reel.audio_seconds(vo)
        text = " ".join(POST["voice"].split()) + " " + cta["say"]
        at = round(secs * (1 - len(cta["say"]) / len(text)), 2)
    else:
        secs = voice.speak(POST["voice"], POST["voice_tone"], vo, name="Kore", outro=cta["say"])
        at = voice.LAST_OUTRO_AT
    for name, style, use_video, cap in SAMPLES:
        out = OUT / f"{name}.mp4"
        reel.render_reel(item, POST, out, o.DATE, photo=photo, style=style, video=clip if use_video else None,
                         representative=True, voice=vo, voice_secs=secs, opening="B", cta_at=at)
        print("made", out, style, f"{reel.audio_seconds(out):.1f}s")
        if "--no-send" not in sys.argv:
            telegram.send_media(out, f"🧼 {cap}", video=True)


if __name__ == "__main__":
    main()
