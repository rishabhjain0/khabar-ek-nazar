"""Test real-footage reels without sending or posting anything.

  python tools/footage_probe.py            list today's stories that have an official clip (free)
  python tools/footage_probe.py --build 2  also make full reels (Gemini rewrite + clip checks + voice) for the
                                           2 best-matching stories into output/dry-run  (~₹5 per reel)

Nothing is saved to data/, nothing goes to Telegram/Facebook/Instagram/YouTube.
"""
import argparse
import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("FOOTAGE_ENABLED", "1")

from kn import news, official, rewrite, store, usage  # noqa: E402
from kn.config import OUTPUT, USD_INR  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", type=int, default=0)
    ap.add_argument("--stories", type=int, default=200)
    ap.add_argument("--list", action="store_true", help="show every indexed official clip")
    a = ap.parse_args()
    if a.list:
        for v in sorted(official.index(), key=lambda v: v["channel"]["name"]):
            print(f"  {v['channel']['name'][:16]:16} {v['age_h']:5.1f}h thumb={'y' if v.get('thumb') else 'n'} "
                  f"usable={'y' if official.usable(v['title']) else 'n'} | {v['title'][:100]}")
    items = news.fetch_all()[:a.stories]
    found = []
    for it in items:
        c = official.candidates(it, {"headline": it["title"]})
        if c:
            found.append((it, c))
            print(f"\n{it['title'][:100]}  [{it['category']}]")
            for x in c:
                print(f"   -> {x['source']} ({x['kind']}): {x['title'][:90]}")
    print(f"\n{len(found)} of {len(items)} stories have an official clip (title match only)")
    if not a.build:
        return
    import run
    folder = OUTPUT / "dry-run"
    total = 0.0
    picks = [it for it, _ in found[:1]] + news.pick_batch(items, a.build * 3)   # 1 caption match + the bot's own picks
    for it in picks[:a.build * 2]:
        if a.build <= 0:
            break
        usage.start_item()
        print(f"\n=== building: {it['title'][:90]}")
        try:
            post = rewrite.rewrite(it)
        except Exception as e:
            print(f"  rewrite failed: {e}")
            continue
        if post.get("sensitive"):
            print(f"  skipped as sensitive: {post.get('_reason', '')}")
            continue
        a.build -= 1
        th = folder / "thumbs" / it["id"]   # what Gemini is shown, to look at by eye
        th.mkdir(parents=True, exist_ok=True)
        for k, c in enumerate(official.candidates(it, post)):
            try:
                import requests
                (th / f"{k}_{c['source'].replace(' ', '_')}.jpg").write_bytes(requests.get(c["thumb"], timeout=20).content)
            except Exception:
                pass
        (th / "headline.txt").write_text(post["headline"], encoding="utf-8")
        e = run._build(it, post, 0, folder, store.now_ist(), remember=False, reel=True)
        cost = usage.item_cost()
        total += cost
        print(f"  format={e.get('format')} style={e.get('reel_style')} footage={e.get('footage_source', 'none')}"
              f" photo/video={e['photo']}  cost ₹{cost * USD_INR:.2f}")
        print(f"  flags: {post.get('_flags', [])}")
        print("  caption:\n" + "\n".join("    " + line for line in e["caption"].splitlines()))
    print(f"\nTotal Gemini cost: ₹{total * USD_INR:.2f}")


if __name__ == "__main__":
    main()
