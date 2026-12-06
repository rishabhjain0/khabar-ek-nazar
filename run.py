"""Khabar Ek Nazar — automated Hindi news posts for Facebook.

Commands:
  python run.py preview              Render the news-card template with a sample story
  python run.py generate --dry-run   Fetch news + make images into output/, don't send/post anything
  python run.py generate             Same, then add to queue and send previews to Telegram for approval
  python run.py post                 Read Telegram approvals, post the oldest approved item to Facebook
  python run.py tips                 Turn news you sent to the bot (text/screenshot) into verified previews
  python run.py status               Show the queue
  python run.py check                Check that Gemini / Telegram / Facebook keys work (free calls)
"""

import argparse
import sys
from datetime import timedelta

from kn import store, news, rewrite, render, telegram, facebook, photos, tips
from kn.config import OUTPUT, KEEP_OUTPUT_DAYS, GEMINI_API_KEY, GEMINI_MODEL

sys.stdout.reconfigure(encoding="utf-8")

HINDI_MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त",
                "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]


def date_hi(d):
    return f"{d.day} {HINDI_MONTHS[d.month - 1]} {d.year}"


def cmd_preview(_):
    sample_item = {"id": "sample", "category": "business", "source": "उदाहरण स्रोत", "title": "", "summary": ""}
    sample_post = {"headline": "1 जनवरी से UPI पेमेंट के नियम बदले, जानिए आप पर क्या असर होगा",
                   "highlight": "UPI पेमेंट के नियम बदले",
                   "subline": "छोटे लेन-देन पर कोई अतिरिक्त शुल्क नहीं, बड़े भुगतान में नई सीमा लागू"}
    today = date_hi(store.now_ist())
    sample_photo = OUTPUT / "preview" / "sample_photo.jpg"
    bg = sample_photo if sample_photo.exists() else None
    for name, photo in (("with_photo", bg), ("no_photo", None)):
        if name == "with_photo" and not photo:
            continue
        out = OUTPUT / "preview" / f"news_card_{name}.png"
        render.render(sample_item, sample_post, 0, out, today, photo=photo)
        print("rendered", out)


def cmd_generate(a):
    now = store.now_ist()
    print(f"Fetching news ... (Gemini: {'ON, ' + GEMINI_MODEL if GEMINI_API_KEY else 'OFF — using raw headlines'})")
    items = news.fetch_all(verbose=a.verbose)
    batch = news.pick_batch(items, a.count)
    print(f"{len(items)} usable stories after filters; picked {len(batch)}")

    q = store.queue()
    state = store.load("state", {})
    tpl = state.get("next_template", 0)
    folder = OUTPUT / ("dry-run" if a.dry_run else now.strftime("%Y-%m-%d_%H%M"))
    made = []
    for item in batch:
        try:
            post = rewrite.rewrite(item)
        except Exception as e:  # one bad story shouldn't stop the batch
            print(f"  rewrite failed, skipping: {item['title'][:60]} ({e})")
            continue
        if post.get("sensitive"):
            print(f"  skipped ({post.get('_reason', 'sensitive topic')}): {item['title'][:60]}")
            continue
        entry = _build(item, post, tpl, folder, now, remember=not a.dry_run)
        tpl += 1
        made.append(entry)
        warn = f"  ⚠ {'; '.join(entry['warnings'])}" if entry["warnings"] else ""
        print(f"  [{entry['category']}] ({entry['gemini_calls']} calls, photo: {entry['photo']})  {post['headline']}{warn}")

    if a.dry_run:
        print(f"\nDry run: {len(made)} images in {folder} (queue and Telegram untouched)")
        for e in made:
            print("-" * 60 + "\n" + e["caption"])
        return

    news.mark_seen([i["id"] for i in batch])
    state["next_template"] = tpl
    store.save("state", state)
    q.extend(made)
    store.save_queue(q)
    if telegram.enabled():
        telegram.send_text(f"📰 {len(made)} नई ख़बरें तैयार — approve करें ✅")
        for e in made:
            telegram.send_preview(e)
            telegram.notify_queued(e)
        print(f"Sent {len(made)} previews to Telegram")
    else:
        print("Telegram not configured — items saved as pending in data/queue.json")
    _cleanup()


def _build(item, post, tpl, folder, now, remember=True):
    """Photo + image + queue entry for one written post."""
    img = folder / f"{item['id']}.png"
    bg, bg_src = photos.for_story(post.get("photo_topic", ""), item["category"], item["id"], remember=remember)
    render.render(item, post, tpl, img, date_hi(now), photo=bg)
    return {"id": item["id"], "status": "pending", "created": now.isoformat(),
            "image": str(img.relative_to(OUTPUT.parent)).replace("\\", "/"),
            "caption": rewrite.build_caption(item, post), "source_link": item["link"],
            "category": item["category"], "headline": post["headline"],
            "gemini_calls": post.get("_calls", 0), "photo": bg_src,
            "warnings": post.get("_problems", []), **({"tip": item["tip"]} if item.get("tip") else {})}


def cmd_tips(a):
    """News you sent to the bot (text/screenshot): verify -> post -> preview for approval."""
    reqs = tips.fetch_requests()
    print(f"{len(reqs)} news tip(s) waiting")
    if not reqs:
        return
    now = store.now_ist()
    state = store.load("state", {})
    tpl = state.get("next_template", 0)
    folder = OUTPUT / now.strftime("%Y-%m-%d_%H%M")
    q = store.queue()
    for req in sorted(reqs, key=lambda r: r["at"]):
        reply = None
        try:
            claim = tips.extract(req)
            if not claim.get("is_news"):
                reply = f"🤔 इसमें कोई ख़बर नहीं मिली। {claim.get('reason', '')}"
            else:
                item = tips.to_item(req, claim)
                post = rewrite.rewrite(item, strict=True)
                if post.get("unverified"):
                    reply = ("⚠️ इस ख़बर की पुष्टि भरोसेमंद स्रोतों से नहीं हो सकी, इसलिए पोस्ट नहीं बनाई।\n"
                             f"ख़बर: {item['title']}")
                elif post.get("sensitive"):
                    reply = "🚫 यह विषय (राजनीति/अपराध/धर्म/हादसा आदि) पेज की नीति के बाहर है, इसलिए पोस्ट नहीं बनाई।"
                else:
                    entry = _build(item, post, tpl, folder, now)
                    tpl += 1
                    q.append(entry)
                    store.save_queue(q)
                    telegram.send_preview(entry)
                    telegram.notify_queued(entry)
                    print(f"  tip {req['id']} -> {entry['headline']}")
        except Exception as e:
            reply = f"⚠️ पोस्ट बनाने में दिक्कत आई: {str(e)[:200]}"
        if reply:
            print(f"  tip {req['id']}: {reply}")
            telegram.send_text(reply)
        tips.done(req["id"])
    state["next_template"] = tpl
    store.save("state", state)


def cmd_post(a):
    changed = telegram.sync_approvals()
    if changed:
        print(f"{changed} approval change(s) read from Telegram")
    q = store.queue()
    ready = [e for e in q if e["status"] == "approved"]
    if not ready:
        print("Nothing approved to post.")
        return
    entry = ready[0]
    if a.dry_run or not facebook.enabled():
        print(f"[dry-run] would post: {entry['headline']}  ({entry['image']})")
        return
    try:
        post_id = facebook.post_photo(OUTPUT.parent / entry["image"], entry["caption"])
        entry.update(status="posted", fb_post_id=post_id, posted=store.now_ist().isoformat())
        telegram.notify_posted(entry["id"])
        print(f"Posted: {entry['headline']}  -> {post_id}")
        telegram.send_text(f"✅ Posted on Facebook: {entry['headline']}")
    except Exception as e:
        entry.update(status="failed", error=str(e)[:500])
        print(f"FAILED: {e}")
        telegram.send_text(f"⚠️ Facebook post failed: {entry['headline']}\n{str(e)[:300]}")
    store.save_queue(q)


def cmd_status(_):
    q = store.queue()
    for s in ("pending", "approved", "posted", "rejected", "failed"):
        rows = [e for e in q if e["status"] == s]
        print(f"{s.upper()} ({len(rows)})")
        for e in rows[-8:]:
            print(f"   {e['created'][:16]}  {e['headline']}")


def cmd_check(_):
    if GEMINI_API_KEY:
        p = rewrite.rewrite({"title": "ISRO ने नया उपग्रह सफलतापूर्वक लॉन्च किया", "summary": "",
                             "source": "test", "category": "science"})
        print("Gemini OK:", p["headline"])
    else:
        print("Gemini: no GEMINI_API_KEY set")
    if telegram.enabled():
        telegram.send_text("✅ Khabar Ek Nazar bot connected")
        print("Telegram OK: test message sent")
    else:
        print("Telegram: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
    print("Facebook OK, page:", facebook.check_token()) if facebook.enabled() else print("Facebook: FB_PAGE_ID / FB_PAGE_TOKEN not set")


def _cleanup():
    """Delete image folders older than KEEP_OUTPUT_DAYS (keeps the repo small)."""
    cutoff = (store.now_ist() - timedelta(days=KEEP_OUTPUT_DAYS)).strftime("%Y-%m-%d")
    for d in OUTPUT.glob("20*_*"):
        if d.is_dir() and d.name[:10] < cutoff:
            for f in d.iterdir():
                f.unlink()
            d.rmdir()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("preview")
    g = sub.add_parser("generate")
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--count", type=int, default=5)
    g.add_argument("--verbose", action="store_true", help="show skipped stories")
    p = sub.add_parser("post")
    p.add_argument("--dry-run", action="store_true")
    sub.add_parser("tips")
    sub.add_parser("status")
    sub.add_parser("check")
    a = ap.parse_args()
    {"preview": cmd_preview, "generate": cmd_generate, "post": cmd_post, "tips": cmd_tips,
     "status": cmd_status, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
