"""Render one sample reel per new look (subs, numfocus, alert) on a real story and send them to Telegram.
usage: python tools/style_samples.py [--no-send]"""
import sys
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kn import photos, reel, telegram, voice  # noqa: E402

OUT = ROOT / "output" / "style_samples"
ITEM = {"id": "sample_jobs", "category": "jobs", "source": "Amar Ujala"}
POST = {"headline": "6,600 से ज़्यादा पदों पर सरकारी नौकरी का मौक़ा, आज अंतिम तिथि!",
        "highlight": "सरकारी नौकरी", "location": "भारत", "hook_type": "number", "hook_number": "6,612 पद",
        "reel_hook": "6,612 सरकारी पद!",
        "points": ["EXIM बैंक, SIDBI समेत 6 संस्थान", "10वीं पास से पोस्ट ग्रेजुएट तक", "आज है आवेदन की आखिरी तारीख"],
        "reel_lines": ["EXIM बैंक, SIDBI, DSSSB समेत 6 संस्थानों में कुल 6,612 पद खाली हैं।",
                       "10वीं-12वीं पास से लेकर पोस्ट ग्रेजुएट तक आवेदन कर सकते हैं।",
                       "ऑनलाइन आवेदन की अंतिम तिथि आज है, देर न करें!"],
        "voice": "छह हजार छह सौ बारह सरकारी पदों पर आवेदन! अमर उजाला की रिपोर्ट के मुताबिक EXIM बैंक और SIDBI "
                 "समेत छह संस्थानों में भर्तियों की अंतिम तिथि आज है। दसवीं पास से लेकर पोस्ट ग्रेजुएट युवा तुरंत आवेदन करें।",
        "voice_tone": "urgent, helpful"}
NAMES = {"live": "1 · LIVE टीवी (नीली पट्टी + LIVE बैज, बातें एक-एक कर बदलती हैं)",
         "paper": "2 · अख़बार का पहला पन्ना (लाल ठप्पा 'आज की बड़ी ख़बर')",
         "split": "3 · स्प्लिट स्क्रीन (तिरछी पीली पट्टी + 1-2-3 गोले)",
         "glass": "4 · ग्लास कार्ड (मॉडर्न, धुंधला बैकग्राउंड + तैरती फोटो)"}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    photo, _ = photos.for_story("office_jobs", "jobs", ITEM["id"], remember=False)
    vo = OUT / "voice.wav"
    secs = voice.speak(POST["voice"], POST["voice_tone"], vo, name="Kore") if not vo.exists() else reel.audio_seconds(vo)
    print("photo", photo, "voice", round(secs, 1))
    only = [a for a in sys.argv[1:] if a in NAMES]
    for style in only or NAMES:
        out = OUT / f"sample_{style}.mp4"
        reel.render_reel(ITEM, POST, out, "12 दिसंबर 2026", photo=photo, style=style, voice=vo, voice_secs=secs)
        print("made", out)
        if "--no-send" not in sys.argv:
            telegram.send_media(out, f"🎨 नया लुक {NAMES[style]}", video=True)


if __name__ == "__main__":
    main()
