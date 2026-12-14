"""Dry run of the new reel formats on today's real news: Gemini writes N stories, we show which format it chose and
what the code check made of it; then the first --build stories become full B-format reels (sent to Telegram with
--send). Nothing is saved to data/ and nothing is posted.
usage: python tools/format_probe.py [--stories 8] [--build 3] [--send]"""
import argparse
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kn import news, reel, rewrite, store, telegram, usage  # noqa: E402
from kn.config import OUTPUT, USD_INR  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stories", type=int, default=8)
    ap.add_argument("--build", type=int, default=0)
    ap.add_argument("--send", action="store_true")
    a = ap.parse_args()
    items = news.pick_batch(news.fetch_all(), a.stories)
    written, total = [], 0.0
    for it in items[:a.stories]:
        usage.start_item()
        try:
            post = rewrite.rewrite(it)
        except Exception as e:
            print(f"  rewrite failed: {e}")
            continue
        total += usage.item_cost()
        if post.get("sensitive"):
            continue
        fmt = reel.reel_format(post)
        print(f"\n[{it['category']}] {post['headline']}\n  Gemini: {post.get('reel_format')!r} / 2nd {post.get('reel_format_2')!r} -> used: {fmt}"
              f" | hook {post.get('hook_type')}: {post.get('reel_hook')} {post.get('hook_number') or ''}"
              f" | tone: {post.get('voice_tone')}")
        if post.get("three"):
            print(f"  3 बातें: {post.get('three_title')} — {post.get('three')}")
        print(f"  voice: {post.get('voice')}")
        written.append((it, post, fmt))
    print(f"\nGemini cost for {len(written)} stories: ₹{total * USD_INR:.2f}")
    if not a.build:
        return
    import run
    reel.opening_variant = lambda item: "B"          # this probe only shows the new formats
    _pf = reel.pick_format
    reel.pick_format = lambda post, remember=True: _pf(post, remember=False)   # dry run: keep data/ untouched
    folder = OUTPUT / "format-probe"
    seen, order = set(), []
    for x in written:                                # different formats first
        if x[2] not in seen:
            seen.add(x[2]); order.append(x)
    order += [x for x in written if x not in order]
    if a.send:
        telegram.send_text("🧪 नए फ़ॉर्मेट — आज की असली ख़बरों पर (Gemini ने ख़ुद फ़ॉर्मेट चुना, कुछ पोस्ट नहीं हुआ)")
    for it, post, fmt in order[:a.build]:
        usage.start_item()
        e = run._build(it, post, 0, folder, store.now_ist(), remember=False, reel=True)
        print(f"built {it['id']}: format={e.get('reel_format')} style={e.get('reel_style')} cta={e.get('end_cta')} "
              f"video={e.get('video')} cost ₹{usage.item_cost() * USD_INR:.2f}")
        if a.send and e.get("video"):
            telegram.send_media(ROOT / e["video"], f"🧪 फ़ॉर्मेट: {e.get('reel_format')} · {post['headline']}", video=True)


if __name__ == "__main__":
    main()
