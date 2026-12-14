"""New reel formats (owner 2026-12-14): Question first, Number reveal, 3 things to know, Talks to you (POV).
Same story (government jobs), split layout base, each with its own opening and voice script written the way Gemini
will write it for that format. Sent to Telegram; nothing is posted.
usage: python tools/format_samples.py [--no-send]"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))
from kn import photos, reel, telegram, voice  # noqa: E402
import opening_samples as o  # noqa: E402

OUT = ROOT / "output" / "format_samples"
BASE = dict(o.POST)
FORMATS = [
    ("1_question", "clean_split", "सवाल से शुरुआत: दर्शक से सीधा सवाल, फिर ख़बर उसका जवाब", "warm and positive",
     dict(reel_format="question", hook_type="question", hook_number="", reel_hook="सरकारी नौकरी ढूँढ रहे हैं?",
          voice="क्या आप सरकारी नौकरी ढूँढ रहे हैं? | तो आज आपका आख़िरी मौक़ा है! | EXIM बैंक और SIDBI समेत "
                "| छह संस्थानों में | छह हज़ार छह सौ बारह पद खाली हैं। | दसवीं पास से लेकर पोस्ट ग्रेजुएट तक | "
                "आज ही आवेदन करें।")),
    ("2_number", "clean_split", "नंबर रिवील: काली स्क्रीन पर बड़ा नंबर गिनता है, फिर उसका मतलब", "excited and energetic",
     dict(reel_format="number", hook_type="number", hook_number="6,612", reel_hook="सरकारी पद, आज आख़िरी दिन!",
          voice="छह हज़ार छह सौ बारह! | इतने सरकारी पदों पर | आज आवेदन की आख़िरी तारीख है। | EXIM बैंक और SIDBI समेत "
                "| छह संस्थानों में भर्ती, | दसवीं पास से पोस्ट ग्रेजुएट तक | सब आवेदन कर सकते हैं।")),
    ("3_three", "clean_three", "3 बातें: तीन ज़रूरी बातें एक-एक कर, हर बात पर नया सीन", "confident and lively",
     dict(reel_format="three", hook_type="question", hook_number="", reel_hook="3 बातें जो जाननी ज़रूरी हैं",
          three_title="सरकारी नौकरी: 3 ज़रूरी बातें",
          three=["6 संस्थानों में 6,612 पद", "10वीं पास से पोस्ट ग्रेजुएट तक", "आख़िरी तारीख: आज!"],
          voice="सरकारी नौकरी की तीन बातें, जो जाननी ज़रूरी हैं। | पहली, छह संस्थानों में छह हज़ार छह सौ बारह पद। "
                "| दूसरी, दसवीं पास से पोस्ट ग्रेजुएट तक आवेदन कर सकते हैं। | तीसरी, आख़िरी तारीख आज ही है।")),
    ("4_pov", "clean_split", "आपसे बात (POV): पहले बताती है ये ख़बर किसके लिए है, फिर तथ्य", "warm and positive",
     dict(reel_format="you", hook_type="you", hook_number="", reel_hook="10वीं पास हैं? ये आपके लिए है",
          voice="अगर आप दसवीं पास हैं, | तो ये ख़बर आपके लिए है! | छह संस्थानों में | छह हज़ार छह सौ बारह सरकारी पद "
                "खाली हैं, | पोस्ट ग्रेजुएट भी आवेदन कर सकते हैं। | और आख़िरी तारीख आज है।")),
]
CTA = ["follow", "share", "daily", "like"]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    photo, _ = photos.for_story("office_jobs", "jobs", o.ITEM["id"], remember=False)
    clip = o.OUT / "clip.mp4"
    if "--no-send" not in sys.argv:
        telegram.send_text("🆕 नए फ़ॉर्मेट — 4 सैंपल (कुछ पोस्ट नहीं हुआ)\nसब में नीचे वाला स्प्लिट लुक (क्लिप 3), "
                           "पर शुरुआत और कहानी कहने का तरीका अलग। आख़िर का ऑडियो कटना ठीक कर दिया।")
    for (name, style, cap, tone, extra), key in zip(FORMATS, CTA):
        post = dict(BASE, voice_tone=tone, **extra)
        item = dict(o.ITEM, id=o.sample_id(name, key))
        cta = reel.end_cta(item)
        vo = OUT / f"voice_{name}.wav"
        secs = voice.speak(post["voice"], tone, vo, name="Kore", outro=cta["say"])
        out = OUT / f"{name}.mp4"
        reel.render_reel(item, post, out, o.DATE, photo=photo, style=style, video=clip if name != "3_three" else None,
                         representative=True, voice=vo, voice_secs=secs, opening="B", cta_at=voice.LAST_OUTRO_AT)
        print("made", out, f"voice {secs:.1f}s reel {reel.audio_seconds(out):.1f}s")
        if "--no-send" not in sys.argv:
            telegram.send_media(out, f"🆕 {name[0]}/4 — {cap}", video=True)


if __name__ == "__main__":
    main()
