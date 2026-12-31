"""Khabar Ek Nazar — automated Hindi news posts for Facebook.

Commands:
  python run.py preview              Render the news-card template with a sample story
  python run.py generate --dry-run   Fetch news + make images into output/, don't send/post anything
  python run.py generate             Same, then add to queue and send previews to Telegram for approval
  python run.py post                 Read Telegram approvals, post the oldest approved item to Facebook
  python run.py digest               Hourly: best stories to Telegram with 🎬 Reel buttons (no Gemini)
  python run.py tips                 Turn news you sent to the bot (text/screenshot) into verified previews
  python run.py status               Show the queue
  python run.py check                Check that Gemini / Telegram / Facebook keys work (free calls)
"""

import argparse
import json
import re
import urllib.parse
import sys
from datetime import datetime, timedelta

from pathlib import Path

from kn import store, news, rewrite, render, telegram, facebook, photos, tips, commons, usage, instagram, visuals, youtube, media, comments, stories, voice, official
from kn.config import (LIST_SKIP, OUTPUT, KEEP_OUTPUT_DAYS, GEMINI_API_KEY, GEMINI_MODEL, EXPIRE_APPROVED_HOURS, USD_INR,
                       DAILY_POST_LIMIT, ALL_SLOTS_IST, CATEGORIES, TELEGRAM_CHAT_ID,
                       POST_SLOTS_IST, IG_TOPICS, IG_TIMES, IG_DAILY_LIMIT, FB_SKIP, FB_TOPIC_BONUS, YT_MIX_EVERY, YT_SLOTS_IST, YT_DAILY_LIMIT, YT_MIN_GAP_HOURS, YT_TOPIC_TIERS, YT_MIN_SECONDS,
                       STORY_SLOTS_IST, STORY_DAILY_LIMIT, STORY_MIN_GAP_HOURS, BREAKING_MIN_SCORE,
                       BREAKING_MAX_AGE_H, BREAKING_DAILY_LIMIT, BREAKING_PER_RUN, CARRY_MIN_SCORE, CARRY_HOURS,
                       CARRY_MAX, PHOTO_POSTS, MONTAGE_ON, YT_COPY_MIN_RANK, YT_COPY_A)

sys.stdout.reconfigure(encoding="utf-8")

HINDI_MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त",
                "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]


def date_hi(d):
    return f"{d.day} {HINDI_MONTHS[d.month - 1]} {d.year}"


def cmd_preview(_):
    sample_item = {"id": "sample", "category": "business", "source": "उदाहरण स्रोत", "title": "", "summary": ""}
    sample_post = {"headline": "UPI के नियम बदले, आप पर क्या असर?",
                   "highlight": "UPI के नियम बदले", "location": "भारत",
                   "points": ["1 जनवरी से नए नियम लागू", "₹2,000 तक कोई शुल्क नहीं", "बड़े भुगतान पर नई सीमा"],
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
    candidates = news.pick_batch(items, a.count * 3)   # extras in case Gemini skips a sensitive one
    print(f"{len(items)} usable stories after filters; top candidates: {len(candidates)}")

    q = store.queue()
    state = store.load("state", {})
    tpl = state.get("next_template", 0)
    folder = OUTPUT / ("dry-run" if a.dry_run else now.strftime("%Y-%m-%d_%H%M"))
    made, tried, errors = [], [], []
    for item in candidates:
        if len(made) >= a.count:
            break
        tried.append(item["id"])
        usage.start_item()
        try:
            post = rewrite.rewrite(item)
        except Exception as e:  # one bad story shouldn't stop the batch
            print(f"  rewrite failed, skipping: {item['title'][:60]} ({e})")
            errors.append(str(e)[:200])
            continue
        if post.get("sensitive"):
            print(f"  skipped ({post.get('_reason', 'sensitive topic')}): {item['title'][:60]}")
            usage.count("skipped", usd=usage.item_cost())
            continue
        want_reel = state.get("next_format", "reel") == "reel"     # alternate: reel, photo, reel, photo …
        entry = _build(item, post, tpl, folder, now, remember=not a.dry_run, reel=want_reel)
        if entry.get("format") == "reel" or not want_reel:
            state["next_format"] = "photo" if entry.get("format") == "reel" else "reel"
        entry["cost_usd"] = usage.item_cost()
        usage.count("previews", usd=entry["cost_usd"])
        if post.get("_flags"):
            entry["flags"] = post["_flags"]
        tpl += 1
        made.append(entry)
        warn = f"  ⚠ {'; '.join(entry['warnings'])}" if entry["warnings"] else ""
        hot = "🔥" if item.get("trending") else ""
        print(f"  {hot}[{entry['category']} score {item.get('score')} {item.get('age_h')}h] "
              f"({entry['gemini_calls']} calls, photo: {entry['photo']})  {post['headline']}  [rank {entry.get('rank')}/10: {entry.get('rank_why', '')}]{warn}")

    if errors and not made and not a.dry_run:
        # e.g. Gemini key/billing problem or a retired model: tell the owner instead of failing silently
        telegram.send_text("⚠️ इस बार कोई नई ख़बर नहीं बन पाई — Gemini में दिक्कत:\n" + errors[0])

    if a.dry_run:
        print(f"\nDry run: {len(made)} images in {folder} (queue and Telegram untouched)")
        for e in made:
            print("-" * 60 + "\n" + e["caption"])
        cost = sum(e["cost_usd"] for e in made)
        print(f"Gemini cost of these previews: ${cost:.4f} (₹{cost * USD_INR:.2f}) — not saved (dry run)")
        return

    usage.save()
    news.mark_seen(tried)
    news.remember_titles([i["title"] for i in candidates if i["id"] in {e["id"] for e in made}])
    state["next_template"] = tpl
    store.save("state", state)
    if telegram.enabled():
        for e in made:
            e["tg_msg"] = telegram.send_preview(e)
            telegram.notify_queued(e)
        print(f"Sent {len(made)} previews to Telegram")
    else:
        print("Telegram not configured — items saved as pending in data/queue.json")
    q.extend(made)
    store.save_queue(q)
    _cleanup()


KEEP_FACTS = ("what_happened", "key_facts", "why_it_matters", "what_next", "location", "main_source", "crime", "breaking", "people",
              "sensitive", "politics", "instagram", "_links", "verdict")


def _save_story(item, post, now):
    """data/posts.json: the item + the written post of every story of the last 4 days (for Ken's rebuilds)."""
    try:
        posts = store.load("posts", {})
        keep_post = {k: v for k, v in post.items() if not k.startswith("_") or k in ("_photo_credit", "_video_credit")}
        keep_post["_facts"] = {k: v for k, v in (post.get("_facts") or {}).items() if k in KEEP_FACTS}
        posts[item["id"]] = {"at": now.isoformat(), "post": keep_post,
                             "item": {k: item.get(k) for k in ("id", "category", "title", "summary", "link", "source", "score",
                                                               "fact", "tip") if item.get(k) is not None}}
        cutoff = (now - timedelta(days=4)).isoformat()
        store.save("posts", {k: v for k, v in posts.items() if v.get("at", "") >= cutoff})
    except Exception as e:
        print(f"    story not saved for Ken: {str(e)[:100]}")


def _build(item, post, tpl, folder, now, remember=True, reel=False):
    """Photo + image (+ a 10-second reel when asked and there is a photo) + queue entry for one written post."""
    from kn import reel as _reels
    item = dict(item)
    if str(post.get("category") or "") in CATEGORIES and post["category"] != item.get("category"):
        print(f"  category: {item.get('category')} -> {post['category']} (Gemini, from the story itself)")
        item["category"] = post["category"]   # owner 2026-12-28: the feed's category is often wrong (stampede = "sports")
    cta = _reels.story_cta(post)   # owner 2026-12-23: Gemini's ending line for this story (else the fixed ones)
    if cta:
        item["_cta"] = cta
    reel = reel or not PHOTO_POSTS   # owner 2026-12-20: no image posts, every post is a reel
    img = folder / f"{item['id']}.jpg"
    used = []   # where every picture/clip came from + its licence (kept with the post)
    photo_query = (post.get("photo_search") or "").strip()
    video_query = (post.get("broll") or photo_query).strip()
    # 0) a real photo of the event from today's government release (PIB, only when PIB_ENABLED=1)
    bg, info = media.pib_photo(post["headline"], photo_query, folder / f"{item['id']}_pib.jpg")
    found, bg_src = None, ""
    if post.get("_user_photo") and Path(post["_user_photo"]).exists():   # Ken: a photo you sent in the group
        bg, bg_src = Path(post["_user_photo"]), "Telegram"
        found = {"source": "Telegram", "user": True}
        info = {"type": "photo", "source": "आपकी भेजी फ़ोटो (Telegram)", "license": "owner-provided"}
    if bg:
        used.append(info)
        if bg_src != "Telegram":
            post["_photo_credit"] = "फोटो: PIB"
        bg_src = "PIB"
    # 1) gather photo + video candidates, then verify both in ONE merged Gemini Vision call
    photo_cands = []
    if not bg and GEMINI_API_KEY:
        if photo_query:
            try:
                photo_cands = commons.photo_candidates(photo_query, person=post.get("photo_person", ""), limit=3)
            except Exception as e:
                print(f"    commons photo search skipped ({photo_query}): {str(e)[:120]}")
        # owner 2026-12-22: the photo of EVERY article about the story (the news link + the pages the writer read)
        links = [item.get("link", "")] + list((post.get("_facts") or {}).get("_links") or [])
        if item.get("celeb_post"):   # owner 2026-12-30: a 📸 reel shows only the star's own posts (articles had look-alikes)
            links = []
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(5) as ex:
            ogs = [{**c, "main_article": i == 0} for i, lst in enumerate(ex.map(
                lambda l: media.article_images(l, item.get("source", "") if l == item.get("link") else ""), links[:8])) for c in lst]
        seen_og, hashes = set(), []
        TV_SITES = re.compile(r"aajtak|abplive|abpnews|zeenews|zeebiz|ndtv|news18|tv9|indiatv|republicworld|timesnownews|"
                              r"newsnationtv|news24online|indiatoday", re.I)
        for og_cand in ogs:
            if TV_SITES.search(str(og_cand.get("page") or "")):
                continue   # owner 2026-12-30: TV channels' article pictures are branded thumbnails (logo + headline text)
            try:   # owner 2026-12-28: the same photo on several websites counts once
                hsh = media.image_hash(og_cand["bytes"])
                if any(bin(hsh ^ h2).count("1") <= 6 for h2 in hashes):
                    continue
                hashes.append(hsh)
            except Exception:
                pass
            if og_cand and og_cand["thumb"] not in seen_og and len(seen_og) < 12:
                seen_og.add(og_cand["thumb"])
                if og_cand.get("source") in ("", "Publisher"):
                    og_cand["source"] = re.sub(r"^www\.", "", urllib.parse.urlparse(og_cand.get("page", "")).netloc) or "Publisher"
                photo_cands += media.split_collage(og_cand)   # two photos joined side by side -> two photos
        if seen_og:
            print(f"  article photos offered: {len(seen_og)}")
    video_cands = media.video_candidates(video_query, photo_query=photo_query) if (reel and video_query) else []
    if reel and official.enabled():   # real footage of the event from official channels, offered to Gemini first
        try:
            video_cands = official.candidates(item, post) + video_cands
        except Exception as e:
            print(f"    official footage search skipped: {str(e)[:120]}")
    if reel and GEMINI_API_KEY:   # owner 2026-12-22: the story's people on Instagram, the category accounts, Openverse
        try:
            vp, vv = visuals.candidates(item, post)
            photo_cands = vp + photo_cands
            video_cands = video_cands[:0] + [c for c in video_cands if c.get("official")] + vv + \
                          [c for c in video_cands if not c.get("official")]
            if vp or vv:
                print(f"  real visuals offered: {len(vp)} photos, {len(vv)} videos (Instagram / Openverse)")
        except Exception as e:
            print(f"    real-visual search skipped: {str(e)[:120]}")
    if reel and post.get("category", item.get("category")) == "entertainment" and not item.get("fact"):
        try:   # owner 2026-12-30: Instagram only for well-known names (no Gemini: follower counts, cached)
            names = [str(n) for n in ((post.get("_facts") or {}).get("people") or [])][:2]
            try:
                known = int(post.get("known") or 0)
            except (TypeError, ValueError):
                known = 0
            if names:
                post["_fame"] = visuals.fame(names)
                post["_known"] = known
                # owner 2026-12-31: well known to Hindi viewers (the writer's 1-10, no extra call) — Naseeruddin Shah has
                # no Instagram; a Malayalam star with 7.5M followers is not known to our viewers
                star = post["_fame"] >= visuals.FAMOUS and visuals.in_star_list(names)   # a 1M+ star of OUR list
                famous = known >= 7 or (known >= 5 and star) or (not known and star)
                post["_famous"] = famous
                if not famous:
                    post["_problems"] = list(post.get("_problems") or []) + [
                        f"⭐ कम जाना-पहचाना नाम ({', '.join(names)}: जान-पहचान {known}/10, Instagram पर {post['_fame']:,} followers) — अपने-आप Instagram पर नहीं जाएगी"]
        except Exception as e:
            print(f"  fame check skipped: {str(e)[:80]}")
    if item.get("celeb_post") and reel and not post.get("_own_post_found"):   # owner 2026-12-29: never a 📸 reel without the post
        post["_problems"] = list(post.get("_problems") or []) + ["📸 सितारे की अपनी पोस्ट नहीं मिल पाई — reel ग़लत तस्वीरों से बन सकती है"]
        post["_no_own_post"] = True
        print("  📸 the star's own post could not be fetched")
    if post.get("_exclude"):   # Ken: "use other pictures" — never the ones the last version used
        ex = set(post["_exclude"])
        photo_cands = [c for c in photo_cands if (c.get("thumb") or c.get("url") or "") not in ex]
        video_cands = [c for c in video_cands if (c.get("thumb") or c.get("url") or "") not in ex]
    best_p, best_v = -1, -1
    picks = store.load("media_picks", {})
    key = lambda c: (c.get("page") if c.get("vis") == "instagram" else "") or c.get("thumb") or c.get("url") or ""   # Instagram links change: use the post link
    old = picks.get(item["id"])
    focus_now = str((post.get("visual_focus") or {}).get("show") or "") if isinstance(post.get("visual_focus"), dict) else ""
    if old and old.get("focus", "") != focus_now:   # owner 2026-12-28: a new visual focus = choose the pictures again
        old = None
    if old and reel:   # the same story built again (retry / YouTube copy): the same pictures, no new check
        pk = {key(c): i for i, c in enumerate(photo_cands)}
        vk = {key(c): i for i, c in enumerate(video_cands)}
        commons.LAST_GOOD_PHOTOS = [pk[k] for k in old.get("photos", []) if k in pk]
        commons.LAST_GOOD_VIDEOS = [vk[k] for k in old.get("videos", []) if k in vk]
        best_p = commons.LAST_GOOD_PHOTOS[0] if commons.LAST_GOOD_PHOTOS else -1
        best_v = commons.LAST_GOOD_VIDEOS[0] if commons.LAST_GOOD_VIDEOS else -1
        print(f"  pictures reused from the earlier build: {len(commons.LAST_GOOD_PHOTOS)} photos, {len(commons.LAST_GOOD_VIDEOS)} videos")
        if best_p < 0 and best_v < 0:   # 2026-12-28: none of the old pictures found any more -> choose again
            old = None
            print("  (none of them found again — checking the pictures afresh)")
    if not (old and reel and (best_p >= 0 or best_v >= 0)) and (photo_cands or video_cands) and GEMINI_API_KEY:
        try:
            best_p, best_v = commons.pick_media(post["headline"], photo_query=photo_query, photo_cands=photo_cands,
                                                video_query=video_query, video_cands=video_cands,
                                                people=(post.get("_facts") or {}).get("people") or [],
                                                focus=str((post.get("visual_focus") or {}).get("show") or "")
                                                if isinstance(post.get("visual_focus"), dict) else "")
            post["_calls"] = post.get("_calls", 0) + 1
            if best_p < 0 and best_v < 0 and not commons.LAST_GOOD_PHOTOS and not commons.LAST_GOOD_VIDEOS:
                # owner 2026-12-31 safety net: the check refused everything (Kangana-Karan: "not together") — the story
                # people's OWN Instagram posts show that person, so they are used rather than a black screen
                handles = {str(h).lower().lstrip("@") for h in list((post.get("_facts") or {}).get("instagram") or []) + list(post.get("instagram") or [])}
                names = [str(n).lower() for n in ((post.get("_facts") or {}).get("people") or []) if str(n).strip()]
                def _mine(c):
                    src = str(c.get("source", "")).lower().replace("instagram @", "")
                    return src in handles or any(all(t in src for t in n.split() if len(t) >= 4) for n in names)
                own_ig = [k for k, c in enumerate(photo_cands) if c.get("vis") == "instagram" and _mine(c)]
                if own_ig:
                    commons.LAST_GOOD_PHOTOS = own_ig[:4]
                    best_p = own_ig[0]
                    print(f"  pictures: the check refused all — using {len(own_ig[:4])} photos from the people's own Instagram")
            # real pictures always first: every article photo the check looked at and did not reject
            real = [i for i, c in enumerate(photo_cands) if c.get("is_og") and i in commons.LAST_SEEN_PHOTOS
                    and i not in commons.LAST_REJECTED_PHOTOS]
            commons.LAST_GOOD_PHOTOS = real + [i for i in commons.LAST_GOOD_PHOTOS if i not in real]
            # owner 2026-12-29: a story made from a celebrity's post opens with that post (unless the check rejected it)
            ownp = [i for i, c in enumerate(photo_cands) if c.get("own_post")]   # the star's own post: always usable
            if ownp:
                best_p = ownp[0]
            ownv = [i for i, c in enumerate(video_cands) if c.get("own_post")]
            if ownp:
                commons.LAST_GOOD_PHOTOS = ownp + [i for i in commons.LAST_GOOD_PHOTOS if i not in ownp]
            if ownv:   # the post IS the story: its video always opens the reel
                best_v = ownv[0]
                commons.LAST_GOOD_VIDEOS = ownv + [i for i in commons.LAST_GOOD_VIDEOS if i not in ownv]
            elif ownp:   # a photo post: only that star's own clips may join it
                mine = "Instagram @" + item["celeb_post"]["handle"]
                commons.LAST_GOOD_VIDEOS = [i for i in commons.LAST_GOOD_VIDEOS if video_cands[i].get("source") == mine]
                best_v = commons.LAST_GOOD_VIDEOS[0] if commons.LAST_GOOD_VIDEOS else -1
            if commons.LAST_GOOD_PHOTOS and (best_p < 0 or best_p not in commons.LAST_GOOD_PHOTOS[:1]):
                best_p = commons.LAST_GOOD_PHOTOS[0]
            people = [str(p) for p in ((post.get("_facts") or {}).get("people") or [])][:3]
            vf = post.get("visual_focus") if isinstance(post.get("visual_focus"), dict) else {}
            if reel and len(people) >= 2 and vf.get("what", "person") in ("person", "") and not item.get("celeb_post"):   # every famous person (people stories; not 📸 — the post leads)
                cover = commons.LAST_PEOPLE_IN
                main = set(people[:2])   # "together" = the two main people; anyone else gets a shot of their own
                together = [i for i in commons.LAST_GOOD_PHOTOS if cover.get(("p", i), set()) >= main]
                together.sort(key=lambda i: -len(cover.get(("p", i), set())))   # the photo with the most of them first
                singles = {}
                shown = set().union(*[cover.get(("p", i), set()) for i in together[:1]] or [set()])
                for p in people:   # each person's best own photo (one without the others first)
                    if together and p in shown:
                        continue   # already in the photo of them together
                    mine = [i for i in commons.LAST_GOOD_PHOTOS if p in cover.get(("p", i), set()) and i not in together]
                    if mine:
                        singles[p] = mine[0]
                order = together + [i for i in singles.values() if i not in together]
                commons.LAST_GOOD_PHOTOS = order + [i for i in commons.LAST_GOOD_PHOTOS if i not in order]
                if together:
                    best_p = together[0]
                    print(f"  people: a photo of {', '.join(people)} together found")
                elif commons.LAST_GOOD_PHOTOS:
                    best_p = commons.LAST_GOOD_PHOTOS[0]
                post["_people_plan"] = {"people": people, "together": bool(together),
                                        "singles": {p: i for p, i in singles.items()}}
                seen_in = set().union(*[cover.get(("p", i), set()) for i in commons.LAST_GOOD_PHOTOS] or [set()],
                                      *[cover.get(("v", i), set()) for i in commons.LAST_GOOD_VIDEOS] or [set()])
                missing = [p for p in people if p not in seen_in]
                if missing:
                    post["_problems"] = list(post.get("_problems") or []) + [f"👤 इनकी फ़ोटो नहीं मिली: {', '.join(missing)}"]
                    print(f"  people: no picture of {', '.join(missing)}")
            main = people[0] if people else ""
            if reel and main and not item.get("celeb_post") and not post.get("_people_plan"):
                # owner 2026-12-30: the first picture must show the person the hook names (Ananya reel showed only the Maharaja)
                pin = commons.LAST_PEOPLE_IN
                if pin:
                    with_main = [i for i in commons.LAST_GOOD_PHOTOS if main in pin.get(("p", i), set())]
                    vid_ok = best_v >= 0 and main in pin.get(("v", best_v), set())
                    if with_main and not vid_ok:
                        best_p = with_main[0]
                        commons.LAST_GOOD_PHOTOS = with_main + [i for i in commons.LAST_GOOD_PHOTOS if i not in with_main]
                        post["_lead_photo"] = True
                        print(f"  first shot: a photo of {main}")
            if reel and (commons.LAST_GOOD_PHOTOS or commons.LAST_GOOD_VIDEOS or best_v >= 0):
                vids = ([best_v] if best_v >= 0 else []) + [i for i in commons.LAST_GOOD_VIDEOS if i != best_v]
                picks[item["id"]] = {"photos": [key(photo_cands[i]) for i in commons.LAST_GOOD_PHOTOS],
                                     "videos": [key(video_cands[i]) for i in vids], "at": store.now_ist().isoformat(),
                                     "focus": focus_now}
                cutoff = (store.now_ist() - timedelta(days=3)).isoformat()
                store.save("media_picks", {k: v for k, v in picks.items() if v.get("at", "") >= cutoff}) if remember else None
        except Exception as e:
            print(f"    media check skipped: {str(e)[:120]}")
    n_off = sum(1 for c in video_cands if c.get("official"))
    if n_off:
        pick = video_cands[best_v]["source"] if best_v >= 0 else "none"
        print(f"  official clips offered: {n_off}, Gemini picked video: {pick} ({commons.LAST_PICK_WHY})")
    if not bg and best_p >= 0:
        try:
            found = photo_cands[best_p]
            if found.get("vis"):
                bg, vinfo = visuals.download(found, folder / f"{item['id']}_photo.jpg")
                if not bg:
                    raise RuntimeError("download failed")
                post["_photo_credit"] = found["credit"]
                bg_src = found["source"]
                used.append(vinfo)
            elif found.get("is_og"):
                ext = {"image/png": ".png", "image/webp": ".webp"}.get(found.get("mime", ""), ".jpg")
                bg = folder / f"{item['id']}_photo{ext}"
                bg.parent.mkdir(parents=True, exist_ok=True)
                bg.write_bytes(found["bytes"])
                src_name = found.get("source") or item.get("source") or "Publisher"
                post["_photo_credit"] = f"फोटो: {src_name}"
                bg_src = f"og_image: {src_name}"
                used.append({"type": "photo", "source": src_name, "url": found.get("page", ""),
                             "credit": post["_photo_credit"], "license": "editorial og:image (no watermark)"})
            else:
                bg = commons.download_photo(found, folder / f"{item['id']}_photo.jpg", remember=remember)
                post["_photo_credit"] = commons.credit(found)
                bg_src = f"commons: {found['title'][5:60]}"
                used.append({"type": "photo", "source": "Wikimedia Commons", "url": found.get("page", ""),
                             "credit": post["_photo_credit"], "license": found.get("license", "free licence (Commons)")})
        except Exception as e:
            print(f"    photo download skipped: {str(e)[:120]}")
            found, bg = None, None
    if not bg:
        bg, bg_src = photos.for_story(post.get("photo_topic", ""), item["category"], item["id"], remember=remember)
    render.render(item, post, tpl, img, date_hi(now), photo=bg)
    video, clip, clip_repr, clip_credit, footage = None, None, False, "", {}
    if reel and best_v >= 0:
        tries = [best_v]
        if video_cands[best_v].get("official") and commons.LAST_BACKUP_VIDEO >= 0:
            tries.append(commons.LAST_BACKUP_VIDEO)   # stock clip if the official one fails its checks
        for i in tries:
            cand = video_cands[i]
            if cand.get("official"):
                clip, vinfo = official.download(cand, folder / f"{item['id']}_clip.mp4")
                if clip:
                    ok, why = official.frames_ok(clip, cand, post["headline"])
                    post["_calls"] = post.get("_calls", 0) + 1
                    print(f"  official footage {'OK' if ok else 'rejected'} ({cand['source']}: {cand['title'][:60]}): {why}")
                    if not ok:
                        clip.unlink(missing_ok=True)
                        clip = None
                        continue
                    if remember:
                        media._remember(cand["id"])
                    clip_credit = cand["credit"]
                    footage = {"footage": "official", "footage_source": cand["source"], "footage_kind": cand["kind"],
                               "footage_title": cand["title"][:120], "footage_url": cand["url"]}
            elif cand.get("vis"):
                clip, vinfo = visuals.download(cand, folder / f"{item['id']}_clip.mp4")
                if clip:
                    clip_credit = ""   # an Instagram post of the person: a normal reel, credited in the caption
                    post["_video_credit"] = cand["credit"]
            else:
                clip, vinfo = media.download_candidate(cand, folder / f"{item['id']}_clip.mp4", remember=remember)
            if clip:
                used.append(vinfo)
                clip_repr = bool(vinfo.get("representative", True))
                bg_src = f"{vinfo['source']} video + {bg_src}"
                break
    elif reel and not GEMINI_API_KEY and video_query and media.stock_enabled():
        clip, vinfo = media.stock_video(video_query, folder / f"{item['id']}_clip.mp4")
        if clip:
            used.append(vinfo)
            clip_repr = bool(vinfo.get("representative", True))
            bg_src = f"{vinfo['source']} video + {bg_src}"
    # owner 2026-12-22: several real shots per reel — every photo/video the media check found fitting (Instagram,
    # Openverse, Commons, article photo), then stock clips only for stories that are not about a named person.
    extras = []
    if reel and not clip_credit and MONTAGE_ON:
        named_story = bool(str(post.get("photo_person") or "").strip()) or bool(post.get("instagram"))
        good = [("p", i) for i in commons.LAST_GOOD_PHOTOS if i != best_p] + \
               [("v", i) for i in commons.LAST_GOOD_VIDEOS if i != best_v and not video_cands[i].get("official")]
        if len(good) < 2 and item.get("category") == "entertainment":
            # owner 2026-12-30: a 1-picture reel is a still picture for 15 s — add the story people's own Instagram
            # photos the check looked at and did not refuse (they show that person)
            more = [i for i, c in enumerate(photo_cands) if c.get("vis") == "instagram" and i != best_p
                    and i in commons.LAST_SEEN_PHOTOS and i not in commons.LAST_REJECTED_PHOTOS and ("p", i) not in good]
            if more:
                good += [("p", i) for i in more[:3 - len(good)]]
                print(f"  few pictures: {len(more[:3])} more Instagram photos of the story's people added")
        plan = post.get("_people_plan") or {}
        got = {}   # ("p", index) -> downloaded file (to build the people picture)
        if bg and best_p >= 0:
            got[("p", best_p)] = bg
        for kind, i in good:
            if len(extras) >= (5 if plan else 4):   # owner 2026-12-28: up to 5 different pictures (was 3)
                break
            cand = photo_cands[i] if kind == "p" else video_cands[i]
            dest = folder / f"{item['id']}_x{len(extras)}.{'jpg' if kind == 'p' else 'mp4'}"
            try:
                if cand.get("vis"):
                    x, xinfo = visuals.download(cand, dest)
                elif kind == "p" and cand.get("is_og"):
                    dest.write_bytes(cand["bytes"]); x, xinfo = dest, {"type": "photo", "source": cand.get("source", "Publisher")}
                elif kind == "p":
                    x = commons.download_photo(cand, dest, remember=remember); xinfo = {"type": "photo", "source": "Wikimedia Commons"}
                else:
                    x, xinfo = media.download_candidate(cand, dest, remember=remember)
            except Exception as e:
                print(f"    extra shot skipped: {str(e)[:80]}")
                x = None
            if x:
                extras.append(x)
                got[(kind, i)] = x
                used.append({**(xinfo or {}), "role": "extra shot"})
        if plan and not plan.get("together"):   # no photo of them together: our own side-by-side picture opens the reel
            files = [got[("p", i)] for p, i in plan.get("singles", {}).items() if ("p", i) in got]
            if len(files) >= 2:
                try:
                    duo = visuals.people_picture(files, folder / f"{item['id']}_people.jpg")
                    extras.insert(0, duo)
                    post["_first_shot"] = str(duo)
                    print(f"  people: side-by-side picture of {len(files)} people made (then each one alone)")
                except Exception as e:
                    print(f"    people picture failed: {str(e)[:100]}")
        elif plan and plan.get("together") and bg:
            post["_first_shot"] = str(bg)
        if len(extras) < 2 and not named_story:   # topic stories (weather, prices…): stock motion as filler
            for cand in [c for c in video_cands if not c.get("official") and not c.get("vis")][:4]:
                if len(extras) >= 2:
                    break
                try:
                    x, xinfo = media.download_candidate(cand, folder / f"{item['id']}_s{len(extras)}.mp4", remember=remember)
                except Exception:
                    x = None
                if x and x != clip:
                    extras.append(x)
                    used.append({**(xinfo or {}), "role": "extra shot"})
        if clip and bg and (found or bg_src == "PIB") and bg not in extras:   # the real photo joins the clip
            extras.insert(0, bg)
        if post.get("_lead_photo") and bg and not item.get("celeb_post"):   # the photo of the named person opens the reel
            if bg not in extras:
                extras.insert(0, bg)
            post["_first_shot"] = str(bg)
        if item.get("celeb_post") and bg:   # 📸: the post's cover (the star's face) opens the reel, then its video
            if bg not in extras:
                extras.insert(0, bg)
            post["_first_shot"] = str(bg)
        stock_src = lambda m: "pixabay" in str((m or {}).get("source", "")).lower() or "pexels" in str((m or {}).get("source", "")).lower()
        post["_stock_files"] = [str(folder / f"{item['id']}_s{k}.mp4") for k in range(4)] + \
            ([str(clip)] if clip and stock_src(next((m for m in used if m.get("type") == "video" and m.get("role") != "extra shot"), {})) else []) + \
            [str(folder / f"{item['id']}_x{k}.mp4") for k, m in enumerate([m for m in used if m.get("role") == "extra shot"][:3]) if stock_src(m)]
        if extras:
            print(f"  shots: {1 + len(extras)} ({'clip' if clip else 'photo'} + {len(extras)} more)")
    vo, vo_secs, vo_name = None, 0.0, ""
    if reel and (bg or clip) and voice.enabled() and str(post.get("voice") or "").strip():
        try:   # the anchor's voice-over; the reel is made as long as it
            vo = folder / f"{item['id']}_voice.wav"
            facts = post.get("_facts") or {}   # political / crime stories filed under 'india' also get Charon
            vo_name = voice.pick(item["category"], bool(facts.get("crime") or facts.get("politics")), story_id=item["id"])
            from kn import reel as reels
            if len(str(post["voice"]).replace("|", " ").split()) > 46:   # still too long after Gemini's fix (the writer's limit is 46)
                post["voice"] = voice.fit_words(post["voice"], 45)
                print(f"  voice shortened to fit the reel: {post['voice']}")
            vo_secs = voice.speak(post["voice"], post.get("voice_tone", ""), vo, name=vo_name,
                                  outro=reels.end_cta(item)["say"])
            print(f"  voice {vo_name}: {vo_secs:.1f}s ({post.get('voice_tone', '')}): {post['voice']}")
        except Exception as e:   # the reel still goes out, just without the voice
            print(f"  voice failed, silent reel: {e}")
            vo = None
    main, video_yt = {}, None
    if reel and (bg or clip):
        try:
            from kn import reel as reels
            # a real photo of the story's person (not a topic stock photo): shown on the opening cover
            named = bool(str(post.get("photo_person") or "").strip())   # the story is about one person
            face = bool(bg and (found or bg_src == "PIB") and named)
            face = face or bool(post.get("_video_credit", "").startswith("📷 @"))   # their own Instagram video counts too
            if not bg and not clip and not extras:   # 2026-12-23: never a reel on an empty background
                raise RuntimeError("no picture found for this story (no photo, no clip)")
            video = reels.render_reel(item, post, folder / f"{item['id']}.mp4", date_hi(now), photo=bg,
                                      tall=render._is_tall(bg) if bg else False, video=clip,
                                      representative=clip_repr, voice=vo, voice_secs=vo_secs, credit=clip_credit,
                                      cta_at=voice.LAST_OUTRO_AT if vo else 0.0, hook_photo=face,
                                      hook_plain=named and not face, extras=extras, style=post.get("_style") or None)
            main = {"reel_style": reels.LAST_STYLE, "opening": reels.LAST_OPENING, "end_cta": reels.LAST_CTA,
                    "reel_format": reels.LAST_FORMAT, "hook_hide": reels.LAST_HIDE}
            # owner 2026-12-20: Facebook/Instagram get "B"; YouTube (only the best-ranked reels, no real footage) an
            # "A" copy, which did better there. Same voice, picture and clip.
            if (YT_COPY_A and reels.OPENING_AB and not clip_credit and youtube.enabled()
                    and int(post.get("rank") or 5) >= YT_COPY_MIN_RANK):
                try:
                    video_yt = reels.render_reel(item, post, folder / f"{item['id']}_yt.mp4", date_hi(now), photo=bg,
                                                 tall=render._is_tall(bg) if bg else False, video=clip,
                                                 representative=clip_repr, voice=vo, voice_secs=vo_secs,
                                                 cta_at=voice.LAST_OUTRO_AT if vo else 0.0, hook_photo=face,
                                                 hook_plain=named and not face, opening="A")
                    main["yt_style"] = reels.LAST_STYLE
                except Exception as e:   # YouTube then gets the Facebook/Instagram reel
                    print(f"  YouTube copy (A) failed: {e}")
                    video_yt = None
        except Exception as e:   # no reel this time: a photo post (only when photo posts are on)
            print(f"  reel failed{', photo post instead' if PHOTO_POSTS else ' (photo posts are off: it will not be posted)'}: {e}")
            from kn import health
            health.record("build", "", False, f"reel not made: {post.get('headline', '')[:60]} — {str(e)[:120]}", item["id"])
    if video and footage:   # credit in the caption + a note in the Telegram preview (only if the reel was made)
        post["_video_credit"] = footage["footage_source"]
        post.setdefault("_flags", []).append(f"🎥 असली फ़ुटेज: {footage['footage_source']} — {footage['footage_title'][:70]}")
    elif not video:
        footage = {}
    if video and main.get("hook_hide") == "on":   # the hidden-word hook test: tell the owner which word is hidden
        post.setdefault("_flags", []).append(f"🙈 छुपा शब्द (टेस्ट): {post.get('hook_hide')} — हुक में '?' के नीचे, फिर खुलेगा")
    if vo:
        vo.unlink(missing_ok=True)
    if clip:
        clip.unlink(missing_ok=True)
    for x in extras:
        if x != bg:
            Path(x).unlink(missing_ok=True)
    if bg and (found or bg_src == "PIB"):
        bg.unlink(missing_ok=True)   # the downloaded source photo is inside the card now; don't keep it in git
    qual = None
    if video:   # owner 2026-12-28: every reel is checked before anyone sees it (picture, sound, length, script)
        try:
            from kn import quality, health
            qual = quality.check_reel(video, post)
            if qual["score"] < quality.PASS:
                health.record("quality", "", False, f"{qual['score']}/100: {', '.join(qual['issues'])} — {post.get('headline', '')[:50]}", item["id"])
                print(f"  quality {qual['score']}/100: {qual['issues']}")
        except Exception as e:
            print(f"  quality check failed: {e}")
    gate, vt = [], None
    if video and reel:
        try:   # owner 2026-12-31: the final gate — a reel the bot would post by itself must pass all of these
            from kn import quality
            gate = quality.gate(item, post, used, dict(commons.LAST_PEOPLE_IN))
            if qual and qual["score"] < quality.PASS:
                gate = [f"क्वालिटी {qual['score']}/100"] + gate
            if gate:
                print(f"  🚧 final gate: {gate}")
        except Exception as e:
            print(f"  final gate failed: {e}")
        # (31 Dec) a Gemini 'viewer test' was tried and removed by the owner — kn/quality.viewer_test is unused
    if remember:   # owner 2026-12-23: Ken (the Telegram helper) rebuilds a story from what it was made of
        _save_story(item, post, now)
    return {"id": item["id"], "status": "pending", "created": now.isoformat(),
            "image": str(img.relative_to(OUTPUT.parent)).replace("\\", "/"),
            "caption": rewrite.build_caption(item, post), "source_link": item["link"],
            "category": item["category"], "headline": post["headline"], "score": item.get("score", 0),
            "rank": post.get("rank", 5), "rank_why": post.get("rank_why", ""),
            "gemini_calls": post.get("_calls", 0), "photo": bg_src, "media": used,
            **({"quality": qual} if qual else {}),
            **({"gate": gate} if gate else {}), **({"viewer_test": vt} if vt else {}),
            "warnings": [f"🚧 अपने-आप पोस्ट नहीं होगी: {g}" for g in gate if not g.startswith("स्क्रिप्ट")] + post.get("_problems", []) + ([f"🔍 क्वालिटी {qual['score']}/100: " + ", ".join(qual["issues"])]
                                                     if qual and qual["score"] < 60 else []) + ([] if video or PHOTO_POSTS else
                        ["🖼 reel नहीं बन पाई — फोटो पोस्ट बंद हैं, यह पोस्ट नहीं होगी"]), "first_comment": (post.get("first_comment") or "").strip(),
            **({"format": "reel", "video": str(video.relative_to(OUTPUT.parent)).replace("\\", "/"), **main,
                **({"hide_word": post.get("hook_hide", "")} if main.get("hook_hide") == "on" else {}),
                **({"video_yt": str(video_yt.relative_to(OUTPUT.parent)).replace("\\", "/")} if video_yt else {})}
               if video else {}),
            **({"voiced": True, "voice_name": vo_name, "voice_text": post["voice"]} if video and vo else {}),
            **({"reel_secs": round(reels.SECONDS, 1)} if video else {}),
            **({"hook_style": str(post.get("hook_style") or "")} if post.get("hook_style") else {}),   # for the weekly report
            **({"celeb_post": (item.get("celeb_post") or {}).get("handle", "")} if item.get("celeb_post") else {}),   # 📸 (29 Dec)
            **({"no_own_post": True} if post.get("_no_own_post") else {}),
            **({"fame": post["_fame"], "known": post.get("_known"), "famous": post.get("_famous")} if "_fame" in post else {}),
            **footage,
            **({"tip": item["tip"]} if item.get("tip") else {})}


def cmd_tips(a):
    """Your picks and news tips -> previews. Keeps checking ~40 s after finishing, so quick extra taps are built
    in this same GitHub run (the Worker doesn't start a second run within a minute)."""
    import time
    done, idle = set(), 0
    while idle < 2:
        reqs = [r for r in tips.fetch_requests() if r and r["id"] not in done]
        if not reqs:
            idle += 1
            time.sleep(20)
            continue
        idle = 0
        done.update(r["id"] for r in reqs)
        _do_requests(reqs)


def _ken_job(req, q, folder, now):
    """Rebuild one story the way Ken's plan says (owner 2026-12-23). Never posts: the new version waits for ✅."""
    from kn import ken
    sid, plan = req["story"], req.get("plan") or {}
    reply_to = req.get("reply_to")
    saved = store.load("posts", {}).get(sid)
    old = next((e for e in q if e["id"] == sid), None)
    if not old:
        telegram.send_text("🤖 Ken: यह ख़बर बॉट की सूची में नहीं मिली (शायद पुरानी हो गई) — इसे बदल नहीं सकता।", reply_to=reply_to)
        return
    if old.get("status") == "posted":
        telegram.send_text("🤖 Ken: यह ख़बर पोस्ट हो चुकी है — अब इसे बदला नहीं जा सकता।", reply_to=reply_to)
        return
    usage.start_item()
    if saved:
        item, post = dict(saved["item"]), dict(saved["post"])
    else:   # made before Ken existed: write it again from its headline and source, then change it
        from urllib.parse import urlparse
        item = {"id": sid, "category": old.get("category", "india"), "title": old.get("headline", ""), "summary": "",
                "link": old.get("source_link", ""), "source": urlparse(old.get("source_link", "")).netloc.replace("www.", "") or "News",
                "score": old.get("score", 10)}
        post = rewrite.rewrite(item, picked=True)
    before = dict(post)
    if plan.get("recheck"):   # a fresh Google check; the edit below must follow the new facts
        post["_facts"] = rewrite.research(item)
    change = str(plan.get("text") or "").strip()
    if plan.get("recheck"):
        change = (change + "\n" if change else "") + "सभी नंबर, नाम और तारीख़ें नए FACTS से मिलाओ; जो ग़लत हो उसे ठीक करो।"
    if change:
        post = ken.edit_post(post, change)
    picks = store.load("media_picks", {})
    redo_pictures = bool(plan.get("new_pictures") or plan.get("instagram") or plan.get("photo_file"))
    if redo_pictures:
        old_pick = picks.pop(sid, None) or {}
        store.save("media_picks", picks)
        if plan.get("new_pictures"):
            post["_exclude"] = list(old_pick.get("photos", [])) + list(old_pick.get("videos", []))
    if plan.get("instagram"):
        handles = [str(h).strip().lstrip("@") for h in plan["instagram"] if str(h).strip()][:3]
        post["instagram"] = handles
        post["_facts"] = {**(post.get("_facts") or {}), "instagram": handles}
    if plan.get("photo_file"):
        post["_user_photo"] = str(telegram.download(plan["photo_file"], folder / f"{sid}_user.jpg"))
    if plan.get("template") in ("A", "C"):
        post["_style"] = "clean_full" if plan["template"] == "A" else "clean_glass"
    new = _build(item, post, 0, folder, now, reel=True)
    if new.get("format") != "reel" or not new.get("video"):
        raise RuntimeError("नई reel नहीं बन पाई (कोई तस्वीर नहीं मिली)")
    new["cost_usd"] = usage.item_cost()
    new.update(status="pending", created=old.get("created", new["created"]), score=old.get("score", new.get("score")),
               flags=[f for f in old.get("flags", []) if "अपने-आप" not in f])
    lines = ken.changed_lines(before, post)
    note = "🔁 Ken: नया वर्ज़न — " + str(plan.get("summary") or "बदलाव किया")[:200] + ("\n" + "\n".join(lines) if lines else "") \
           + "\n(पुराना approve रद्द — यह ✅ दबाने पर जाएगी)"
    new["tg_msg"] = telegram.send_preview(new, note=note[:600], reply_to=reply_to)
    telegram.mark_preview(old, "🔁 इसका नया वर्ज़न नीचे है")
    q[:] = [new if e["id"] == sid else e for e in q]
    store.save_queue(q)
    print(f"  Ken rebuilt {sid}: {plan.get('summary', '')[:80]}")


def _do_requests(reqs):
    print(f"{len(reqs)} pick(s)/tip(s) waiting")
    now = store.now_ist()
    state = store.load("state", {})
    tpl = state.get("next_template", 0)
    folder = OUTPUT / now.strftime("%Y-%m-%d_%H%M")
    q = store.queue()
    for req in sorted(reqs, key=lambda r: r["at"]):
        reply = None
        if req.get("kind") == "ken":           # Ken: change a story the way you asked in the group
            try:
                _ken_job(req, q, folder, now)
            except Exception as e:
                import traceback
                traceback.print_exc()
                telegram.send_text(f"🤖 Ken: बदलाव नहीं हो पाया — {str(e)[:200]}\nदोबारा बताइए, मैं फिर कोशिश करूँगा।",
                                   reply_to=req.get("reply_to"))
            tips.done(req["id"])
            continue
        if req.get("kind") == "pick":          # a story you picked from the hourly news list
            try:
                if _make_pick(req, q, tpl, folder, now):
                    tpl += 1
            except Exception as e:
                import traceback
                traceback.print_exc()   # the full error in the GitHub log (Telegram gets the short version)
                title = (store.load("offered", {}).get(req.get("item"), {}) or {}).get("title", "")
                telegram.send_text(f"⚠️ चुनी हुई ख़बर बनाने में दिक्कत आई: {title[:100] or req.get('item', '')}\n"
                                   f"गड़बड़ी: {str(e)[:200]}\n"
                                   "सूची में उसी ख़बर पर 🎬 दोबारा दबाएँ — दोबारा कोशिश होगी।")
            tips.done(req["id"])
            continue
        try:
            usage.start_item()
            claim = tips.extract(req)
            item = tips.to_item(req, claim)
            post = rewrite.rewrite(item, tip=True)
            flags = post.get("_flags", [])
            if not claim.get("is_news"):
                flags.insert(0, f"🤔 यह ख़बर जैसा नहीं लगता: {claim.get('reason', '')}")
            want_reel = req.get("format") == "reel"
            entry = _build(item, post, tpl, folder, now, reel=want_reel)
            if want_reel and entry.get("format") != "reel":
                entry["warnings"] = entry.get("warnings", []) + ["reel नहीं बन पाई (फोटो नहीं मिली) — फोटो पोस्ट बनी है"]
            entry["flags"] = flags
            entry["cost_usd"] = usage.item_cost()
            usage.count("tips", usd=entry["cost_usd"])
            tpl += 1
            entry["tg_msg"] = telegram.send_preview(entry)
            q.append(entry)
            store.save_queue(q)
            telegram.notify_queued(entry)
            print(f"  tip {req['id']} -> {entry['headline']}  [{' | '.join(flags)}]")
        except Exception as e:
            import traceback
            traceback.print_exc()
            sent = str(req.get("text") or req.get("caption") or "").strip().replace("\n", " ")
            reply = (f"⚠️ आपकी भेजी ख़बर से पोस्ट बनाने में दिक्कत आई: {sent[:100] or '(फोटो/लिंक)'}\n"
                     f"गड़बड़ी: {str(e)[:200]}\nदोबारा भेज दें — दोबारा कोशिश होगी।")
        if reply:
            print(f"  tip {req['id']}: {reply}")
            telegram.send_text(reply)
        tips.done(req["id"])
    state["next_template"] = tpl
    store.save("state", state)
    usage.save()
    telegram.refresh_dashboard()


def _make_pick(req, q, tpl, folder, now) -> bool:
    """You tapped 🎬 Reel / 🖼️ Post on a story in the news list: Gemini writes it now, preview for your ✅."""
    item = store.load("offered", {}).get(req["item"])
    if not item:
        telegram.send_text("⚠️ यह ख़बर अब सूची में नहीं है (7 दिन से पुरानी) — नई सूची से चुनें।")
        return False
    if any(e["id"] == item["id"] for e in q):
        telegram.send_text(f"ℹ️ यह ख़बर पहले से बन चुकी है: {item['title'][:80]}")
        return False
    usage.start_item()
    post = rewrite.rewrite(item, picked=True)
    if post.get("sensitive"):
        usage.count("skipped", usd=usage.item_cost())
        telegram.send_text(f"❌ यह ख़बर नहीं बन पाई: {item['title'][:90]}\n"
                           f"कारण: {post.get('_reason', 'संवेदनशील विषय')}\nसूची से कोई दूसरी चुनें।")
        print(f"  pick {item['id']} skipped: {post.get('_reason')}")
        return False
    want_reel = req.get("format") == "reel"
    entry = _build(item, post, tpl, folder, now, reel=want_reel)
    if want_reel and entry.get("format") != "reel":
        entry["warnings"] = entry.get("warnings", []) + ["reel नहीं बन पाई (ख़बर की फोटो नहीं मिली) — फोटो पोस्ट बनी है"]
    if post.get("_flags"):
        entry["flags"] = post["_flags"]
    entry["cost_usd"] = usage.item_cost()
    usage.count("previews", usd=entry["cost_usd"])
    entry["tg_msg"] = telegram.send_preview(entry)
    q.append(entry)
    store.save_queue(q)
    telegram.notify_queued(entry)
    print(f"  pick {item['id']} ({entry.get('format', 'photo')}) -> {entry['headline']}")
    return True


def _capacity_line(now) -> str:
    """Short room note for the list header ('🟢 2 जगह' / '🟡 लाइन भरी'); the details are on the dashboard."""
    free = _free_room(now)
    if free is None:
        return ""
    return f"🟢 {free} जगह बची" if free > 0 else "🟡 लाइन भरी — कुछ ख़ास हो तभी चुनें (फिर ⏫/🚀)"


def _free_room(now):
    """Slots left today minus approved posts waiting; None if it can't be worked out."""
    try:
        q = store.queue()
        telegram.sync_approvals(q)      # your latest ✅/❌ from the bot
        today = now.strftime("%Y-%m-%d")
        posted = sum(1 for v in store.load("posts_log", {}).values()
                     if v.get("status") == "posted" and (v.get("posted") or "").startswith(today))
        cur = now.hour * 60 + now.minute
        later = [s for s in POST_SLOTS_IST if int(s[:2]) * 60 + int(s[3:]) > cur]
        slots = max(0, min(DAILY_POST_LIMIT - posted, len(later)))
        line = [e for e in q if e["status"] == "approved"
                and (e.get("tip") or e.get("_pri") or _age_hours(e, now) <= EXPIRE_APPROVED_HOURS)]
        return slots - len(line)
    except Exception as e:
        print(f"  room check skipped: {e}")
        return None


def cmd_digest(a):
    """Every hour: the best new stories go to Telegram as a list with 🎬 Reel / 🖼️ Post / ❌ buttons.
    No Gemini here — Gemini only works on the stories you pick. Also makes the day's 'आज का सवाल'."""
    now = store.now_ist()
    try:   # owner 2026-12-26: a YouTube slot that found nothing is made up here (see _youtube_turn)
        _youtube_turn(now, getattr(a, "dry_run", False))
    except Exception as e:
        print(f"YouTube catch-up failed: {e}")
    try:   # owner 2026-12-28: alert when nothing was posted for 3 hours in posting time
        from kn import health
        health.quiet_check(now)
    except Exception as e:
        print(f"health check failed: {e}")
    celeb = []
    try:   # owner 2026-12-29: the Bollywood footage library + news made from celebrity posts
        from kn import footage, celebnews
        footage.sweep(now)
        celeb = celebnews.run(now, a.dry_run)
    except Exception as e:
        print(f"celebrity posts skipped: {e}")
    items = news.fetch_all()
    breaking = _breaking(now, items, a.dry_run)       # 🚨 made and posted without waiting for a tap
    carried = [c for c in _carry_over(now) if c.get("category") not in LIST_SKIP]   # ⭐ untapped 🔥 stories stay a few hours
    listable = [i for i in items if i.get("category") not in LIST_SKIP]   # schemes/jobs/tech/science/defence: breaking only
    carried = [c for c in celeb if c["id"] not in {x["id"] for x in carried}] + carried   # 📸 celebrity-post news first
    batch = carried + news.pick_batch(listable, max(0, a.count - len(carried)))
    carried_ids = {c["id"] for c in carried}
    print(f"{len(items)} usable stories; breaking {len(breaking)}; offering {len(batch)} ({len(carried)} carried over)")
    free = _free_room(now)
    lines = [f"📰 नई ख़बरें · {now.strftime('%H:%M')}  ·  {_capacity_line(now)}".rstrip(" ·"), ""]
    reel_row = []
    for n, it in enumerate(batch, 1):
        _, emoji, _ = CATEGORIES.get(it["category"], ("", "📰", ""))
        hot = " 📸" if it.get("celeb_post") else " 🔥" if it.get("trending") else ""
        title = it["title"] if len(it["title"]) <= 95 else it["title"][:92].rsplit(" ", 1)[0] + "…"
        since = f" · ⏳ {it['offered'][11:16]} से सूची में" if it["id"] in carried_ids else ""
        lines += [f"{n}. {emoji} {title}{hot}", f"     {it['source']} · {it['age_h']:g} घं.{since}", ""]
        reel_row.append({"text": f"🎬{n}", "callback_data": f"k:r:{it['id']}"})
    lines.append("🎬 = reel बनाओ  (🔥 बड़ी ख़बरें 3 घंटे तक सूची में रहती हैं)")   # photo posts are off (owner 2026-12-21)
    if breaking:
        lines.insert(1, "🚨 ब्रेकिंग अपने-आप बनी, अगले स्लॉट पर जाएगी: " + " | ".join(e["headline"] for e in breaking))
    text = "\n".join(lines).strip()
    if a.dry_run:
        print(text)
        return
    state = store.load("state", {})
    if batch and telegram.enabled():
        if state.get("list_msg"):
            telegram.delete_message(state["list_msg"])     # only the latest list stays in the chat
        msg = telegram._api("sendMessage", data={
            "chat_id": TELEGRAM_CHAT_ID, "text": text[:4000], "disable_web_page_preview": "true",
            "disable_notification": "true" if (free is not None and free <= 0) else "false",
            "reply_markup": json.dumps({"inline_keyboard": [reel_row]})})
        state["list_msg"] = msg["message_id"]
        store.save("state", state)
    offered = store.load("offered", {})
    cut = (now - timedelta(days=7)).isoformat()
    offered = {k: v for k, v in offered.items() if v.get("offered", "") >= cut}
    for it in batch:
        if it["id"] not in carried_ids:              # carried ones keep their first time (they leave after CARRY_HOURS)
            offered[it["id"]] = {**it, "offered": now.isoformat()}
    store.save("offered", offered)
    news.mark_seen([i["id"] for i in batch])          # never offered twice
    news.remember_titles([i["title"] for i in batch])  # nor another publisher's copy of it

    q = store.queue()
    store.save_queue(q)
    try:
        _fact_turn(now, a.dry_run)       # daily facts: menu, your ✅, and the 2 fact reels a day
    except Exception as e:
        print(f"fact turn failed: {e}")
    usage.save()
    telegram.refresh_dashboard()
    _cleanup()


def _fact_turn(now, dry_run=False):
    """Daily facts (owner 2026-12-22): read your ✅ taps, send the morning menu, and at the day's 2 random times post
    the oldest fact from the fact line as a reel (directly — you already chose it). Extra posts: they are not part
    of the news slots and do not count toward Facebook's daily news limit."""
    from kn import facts
    from kn.config import FACTS_ON
    if not FACTS_ON:   # owner 2026-12-31: paused — no fact menu, no fact reels, no Gemini spent on them
        return
    picked = telegram.fact_decisions()
    if picked:
        n = facts.apply_decisions(picked)
        telegram.fact_done(picked)
        if n:
            print(f"Facts: {n} added to the fact line ({len(facts.line())} waiting)")
    if facts.menu_due(now) and not dry_run:
        try:   # a failed menu never blocks the fact post below (and is tried again next run)
            new = facts.find()
            if new:
                facts.offer(now, new)
                telegram.send_fact_menu(facts.menu_text(new, len(facts.line())), new)
                facts.menu_sent(now)
                print(f"Facts: menu of {len(new)} sent")
            else:
                print("Facts: no new verified facts this time — the menu is tried again next run")
        except Exception as e:
            print(f"Facts: menu failed ({str(e)[:120]}) — tried again next run")
    if not facts.due(now) or dry_run:
        return
    line = facts.line()
    if not line:
        st = store.load("facts_state", {})
        if st.get("empty_told") != now.strftime("%Y-%m-%d"):
            telegram.note("📊 फ़ैक्ट लाइन खाली — मेन्यू से ✅ चुनें")
            st["empty_told"] = now.strftime("%Y-%m-%d")
            store.save("facts_state", st)
        return
    f = line[0]
    print(f"Fact post: {f['hook_hi']}")
    usage.start_item()
    try:
        post = facts.to_post(f)
        folder = OUTPUT / now.strftime("%Y-%m-%d_%H%M")
        entry = _build(facts.item_for(f), post, 0, folder, now, remember=True, reel=True)
    except Exception as e:
        print(f"  fact reel failed: {e}")
        facts.mark_done(now, f["id"])   # this time is used up; the fact stays in the line for the next time
        return
    if entry.get("format") != "reel" or not entry.get("video"):
        print("  fact reel not made — the fact stays in the line")
        facts.mark_done(now, f["id"])
        return
    entry.update(status="approved", fact=True, cost_usd=usage.item_cost())
    try:   # the Telegram copy is the file later jobs download (output/ is not in git); the message goes at once
        msg = telegram.send_media(OUTPUT.parent / entry["video"], "📊 fact reel", video=True, silent=True)
        if msg and (msg.get("video") or {}).get("file_id"):
            entry["tg_file"] = msg["video"]["file_id"]
        if msg and msg.get("message_id"):
            telegram.delete_message(msg["message_id"])
    except Exception as e:
        print(f"  fact reel copy not stored in Telegram: {e}")
    q = store.queue()
    q.append(entry)
    store.save_queue(q)
    _publish(entry, now, False, fb=True)
    ok = store.load("posts_log", {}).get(entry["id"], {}).get("status") == "posted"
    facts.mark(f["id"], status="posted" if ok else "failed", posted=now.isoformat())
    facts.mark_done(now, f["id"])
    usage.save()
    telegram.note(f"📊 फ़ैक्ट {'पोस्ट हुआ' if ok else 'पोस्ट नहीं हो पाया ⚠️'}: {f['hook_hi'][:40]} (लाइन में {len(facts.line())})")


def _next_slot(now):
    cur = now.hour * 60 + now.minute
    for s in POST_SLOTS_IST:
        if int(s[:2]) * 60 + int(s[3:]) > cur + 5:
            return s
    return "कल " + POST_SLOTS_IST[0]


def _breaking(now, items, dry_run=False):
    """🚨 Breaking news doesn't wait for anyone to tap it in the list: a 🔥 Top-stories story, at most
    BREAKING_MAX_AGE_H old, trending score >= BREAKING_MIN_SCORE is written, made into a voiced reel, approved by the
    bot itself and posted at the next slot (first in line). ❌ on its preview stops it. If the fact check finds a
    problem, it waits for ✅ like any other preview. At most BREAKING_DAILY_LIMIT a day."""
    q = store.queue()
    today = now.strftime("%Y-%m-%d")
    done = sum(1 for e in q if e.get("breaking") and e.get("created", "").startswith(today))
    room = min(BREAKING_PER_RUN, BREAKING_DAILY_LIMIT - done)
    have = {e["id"] for e in q} | set(store.load("posts_log", {}))
    cands = [i for i in news.pick_batch(items, 12) if i.get("trending") and i["age_h"] <= BREAKING_MAX_AGE_H
             and i["score"] >= BREAKING_MIN_SCORE and i["id"] not in have]
    for i in cands:
        print(f"  🚨 breaking candidate (score {i['score']}, {i['age_h']}h): {i['title'][:70]}")
    if dry_run or room <= 0 or not cands:
        if cands and room <= 0:
            print(f"  breaking limit reached ({done}/{BREAKING_DAILY_LIMIT} today)")
        return []
    folder = OUTPUT / now.strftime("%Y-%m-%d_%H%M")
    state = store.load("state", {})
    tpl = state.get("next_template", 0)
    slot = _next_slot(now)
    made = []
    for item in cands:
        if len(made) >= room:
            break
        usage.start_item()
        checked = store.load("breaking_checked", {})
        if item["id"] in checked:
            continue
        # owner 2026-12-27: first only the Google check (~₹0.5). Trending-but-not-breaking stories (gossip, reactions)
        # are NOT made into reels any more (30 made on 23-26 Dec, 5 posted): they stay in the hourly list for 🎬.
        try:
            facts = rewrite.research(item)
        except Exception as e:
            print(f"  breaking: research failed ({e})")
            continue
        checked[item["id"]] = now.isoformat()
        store.save("breaking_checked", {k: v for k, v in checked.items() if v >= (now - timedelta(days=2)).isoformat()})
        if not facts.get("breaking"):
            usage.count("skipped", usd=usage.item_cost())
            print(f"  trending, not breaking — left in the news list for 🎬: {item['title'][:60]}")
            continue
        news.mark_seen([item["id"]])
        try:
            post = rewrite.rewrite(item, facts=facts)
        except Exception as e:
            print(f"  breaking: rewrite failed ({e})")
            continue
        if post.get("sensitive"):
            usage.count("skipped", usd=usage.item_cost())
            print(f"  breaking skipped ({post.get('_reason', 'sensitive')}): {item['title'][:60]}")
            continue
        entry = _build(item, post, tpl, folder, now, reel=True)
        tpl += 1
        entry["cost_usd"] = usage.item_cost()
        usage.count("previews", usd=entry["cost_usd"])
        flags = list(post.get("_flags") or [])
        if not (post.get("_facts") or {}).get("breaking"):   # trending, but not real breaking news (gossip, reactions…)
            flags.insert(0, "🔥 तेज़ी से ट्रेंड कर रही ख़बर (ब्रेकिंग नहीं) — ✅ दबाने पर जाएगी")
        elif entry["warnings"]:
            flags.insert(0, "🚨 BREAKING — पर जाँच में दिक्कत मिली, इसलिए यह ✅ दबाने पर ही जाएगी")
        else:
            entry.update(status="approved", breaking=True, auto=True)
            flags.insert(0, f"🚨 BREAKING — अपने-आप {slot} बजे पोस्ट होगी (रोकना हो तो ❌)")
        entry["flags"] = flags
        entry["tg_msg"] = telegram.send_preview(entry)
        telegram.notify_queued(entry)
        q.append(entry)
        store.save_queue(q)
        news.remember_titles([item["title"]])
        made.append(entry)
        print(f"  🚨 breaking made ({entry.get('format', 'photo')}, {entry['status']}): {entry['headline']}")
    state["next_template"] = tpl
    store.save("state", state)
    usage.save()
    return made


def _carry_over(now):
    """⭐ 🔥 stories from the last CARRY_HOURS that nobody tapped: offered again (a missed tap isn't a 'no')."""
    have = {e["id"] for e in store.queue()} | set(store.load("posts_log", {}))
    out = []
    for it in store.load("offered", {}).values():
        hrs = (now - datetime.fromisoformat(it["offered"])).total_seconds() / 3600
        if (it.get("trending") and it.get("score", 0) >= CARRY_MIN_SCORE and 0.5 <= hrs <= CARRY_HOURS
                and it["id"] not in have and it.get("age_h", 0) + hrs <= 8):
            out.append(it)
    out.sort(key=lambda it: it.get("score", 0), reverse=True)
    return out[:CARRY_MAX]


def best_rank(entry, now):
    """Trending score when fetched + 2 x Gemini's 1-10 'rank' (how much it stops people), minus 1 per hour it has
    waited (news gets stale). Own tips count as top."""
    score = entry.get("score") or (25 if entry.get("tip") else 10)
    return score + 2 * (entry.get("rank") or 5) - _age_hours(entry, now)


def _age_hours(entry, now):
    return (now - datetime.fromisoformat(entry["created"])).total_seconds() / 3600


def _slot_key(now, back_min=75, ahead_min=10):
    """The posting slot this run belongs to: the latest slot from back_min minutes ago up to ahead_min from now."""
    cur = now.hour * 60 + now.minute
    best = None
    for s in ALL_SLOTS_IST:
        m = int(s[:2]) * 60 + int(s[3:])
        if -ahead_min <= cur - m <= back_min:
            best = s
    return f"{now.strftime('%Y-%m-%d')} {best}" if best else None


def cmd_insights(a):
    """Owner 2026-12-28: once a day (09:00) — every reel's numbers (kn/metrics.py), the daily report, and on
    Mondays the weekly report (kn/report.py). Reels marked as ads (via Ken) are left out of the comparisons."""
    from kn import metrics, report
    now = store.now_ist()
    ads = set()
    try:
        if telegram.worker_enabled():
            ads = set(telegram._worker("GET", "/api/ads").get("ids", []))
    except Exception as e:
        print(f"ads list not read: {e}")
    metrics.collect(now, ads)
    report.daily(now, send=not a.dry_run)
    if a.weekly or now.weekday() == 0:
        report.weekly(now, send=not a.dry_run)
    usage.save()


def cmd_post(a):
    """A slot run (or 🚀 post-now with --now-only). Every slot runs once: data/slot_runs.json remembers it.
    --catch-up (from the hourly list job): GitHub sometimes CANCELS a queued slot run (only one run can wait per
    queue); then the next hourly job does that slot's work — posting, YouTube, Story — if it is less than 75 min old."""
    now = store.now_ist()
    try:
        _auto_due(now, a.dry_run)
    except Exception as e:
        print(f"auto-fill check failed: {e}")
    try:
        _clean_previews(now, a.dry_run)
    except Exception as e:
        print(f"preview clean-up failed: {e}")
    try:
        _retry_instagram(now, a.dry_run)
    except Exception as e:
        print(f"Instagram retry failed: {e}")
    ids = set((getattr(a, "ids", "") or "").split(",")) - {""}
    key = None if (a.now_only or ids) else _slot_key(now)
    runs = store.load("slot_runs", {})
    if getattr(a, "catch_up", False):
        if not key or key in runs:
            print(f"Catch-up: nothing missed ({key or 'no slot in the last 75 min'})")
            return
        print(f"Catch-up: slot {key} never ran (its GitHub run was cancelled) — doing it now")
    elif key and key in runs:
        print(f"Slot {key} already done at {runs[key][11:16]} — not posting again")
        return
    _post_slot(a)
    if key and not a.dry_run:
        runs = {k: v for k, v in store.load("slot_runs", {}).items() if k >= (now - timedelta(days=3)).strftime("%Y-%m-%d")}
        runs[key] = now.isoformat()
        store.save("slot_runs", runs)
    if not a.now_only and not ids:
        try:
            _youtube_turn(store.now_ist(), a.dry_run)
        except Exception as e:
            print(f"YouTube turn failed: {e}")
        try:
            _story_turn(store.now_ist(), a.dry_run)
        except Exception as e:
            print(f"Story turn failed: {e}")


def _youtube_turn(now, dry_run=False):
    """At a YouTube slot: upload the best-ranked reel of the last 12 hours that isn't on YouTube yet.
    At most YT_DAILY_LIMIT a day, YT_MIN_GAP_HOURS apart (a new channel is slowed down by too many uploads)."""
    if not youtube.enabled():
        return
    cur = now.hour * 60 + now.minute
    at_slot = any(-15 <= cur - (int(s[:2]) * 60 + int(s[3:])) <= 50 for s in YT_SLOTS_IST)
    log = store.load("posts_log", {})
    today = now.strftime("%Y-%m-%d")
    ups = [v.get("yt_at") or v.get("posted", "") for v in log.values() if v.get("yt_id")]
    done_today = sum(1 for u in ups if u.startswith(today))
    if not at_slot:
        # owner 2026-12-26: catch-up — a slot that found nothing (e.g. Facebook was down, so nothing was posted) is
        # made up at the next hourly run, until 22:30. Only when behind: Shorts owed = slots already passed today.
        owed = sum(1 for s in YT_SLOTS_IST if cur >= int(s[:2]) * 60 + int(s[3:]) - 15)
        if done_today >= owed or cur > 22 * 60 + 30:   # catch-up until 22:30 (the last slot is 21:30)
            return
        print(f"YouTube catch-up: {done_today} of {owed} Shorts due by now")
    if done_today >= YT_DAILY_LIMIT:
        print(f"YouTube: {YT_DAILY_LIMIT} Shorts already today")
        return
    last = max(ups, default="")
    if last and (now - datetime.fromisoformat(last)).total_seconds() < YT_MIN_GAP_HOURS * 3600 - 20 * 60:
        print("YouTube: last Short was less than", YT_MIN_GAP_HOURS, "hours ago")
        return
    cands = [e for e in store.queue() if e.get("status") == "posted" and e.get("format") == "reel"
             and not e.get("yt_id") and not e.get("yt_error") and e.get("posted")
             and not e.get("footage")   # owner 2026-12-13: YouTube gets no real-footage reels (stock only)
             and (now - datetime.fromisoformat(e["posted"])).total_seconds() < 12 * 3600]
    if not cands:
        print("YouTube: no new reel to upload")
        return
    def tier(e):   # the topic group: 0 = sports/politics/entertainment … 2 = business/tech/jobs/schemes
        return next((k for k, cats in enumerate(YT_TOPIC_TIERS) if e.get("category") in cats), 1)

    def long_enough(e):   # the reel's length (kept since 23 Dec), else guessed from the script (~2.8 words a second)
        secs = e.get("reel_secs") or (len(str(e.get("voice_text") or "").replace("|", " ").split()) / 2.8 + 1.5)
        return secs >= YT_MIN_SECONDS

    mix = YT_MIX_EVERY and done_today % YT_MIX_EVERY == YT_MIX_EVERY - 1   # every 5th: any topic (keeps learning)
    best = max(cands, key=lambda e: (0 if mix else -tier(e), long_enough(e), e.get("rank") or 5, e["posted"]))
    if mix:
        print("YouTube: mix turn — any topic")
    print(f"YouTube pick (rank {best.get('rank', '?')}/10 of {len(cands)}): {best['headline']}")
    if dry_run:
        return
    if _post_youtube(best):
        store.log_post(best["id"], yt_at=now.isoformat())
        logged = store.load("posts_log", {}).get(best["id"], {})
        yt = logged.get("yt_id", "")
        if logged.get("yt_private"):   # real footage: owner checks copyright in Studio, then makes it public
            telegram.send_text(f"🔒 YouTube Short PRIVATE गई (असली फ़ुटेज: {best.get('footage_source', '')}): {best['headline']}\n"
                               f"Studio में 'Checks' देखें — कोई copyright दिक्कत नहीं तो Public करें:\n"
                               f"https://studio.youtube.com/video/{yt}/edit")
        else:
            telegram.note(f"▶️ YouTube: {best['headline'][:45]}")


def _story_turn(now, dry_run=False):
    """At a Story slot: share the best-ranked post (photo or reel) of the last 12 hours as a Facebook + Instagram
    Story. At most STORY_DAILY_LIMIT a day, STORY_MIN_GAP_HOURS apart."""
    if not facebook.enabled():
        return
    cur = now.hour * 60 + now.minute
    if not any(-15 <= cur - (int(s[:2]) * 60 + int(s[3:])) <= 50 for s in STORY_SLOTS_IST):
        return
    log = store.load("posts_log", {})
    today = now.strftime("%Y-%m-%d")
    done = [v["story_at"] for v in log.values() if v.get("story_at")]
    if sum(1 for d in done if d.startswith(today)) >= STORY_DAILY_LIMIT:
        print(f"Stories: {STORY_DAILY_LIMIT} already today")
        return
    last = max(done, default="")
    if last and (now - datetime.fromisoformat(last)).total_seconds() < STORY_MIN_GAP_HOURS * 3600:
        print("Stories: last Story was less than", STORY_MIN_GAP_HOURS, "hours ago")
        return
    cands = [e for e in store.queue() if e.get("status") == "posted" and e.get("posted")
             and e.get("format") == "reel"   # owner 2026-12-15: Stories only for reels
             and not log.get(e["id"], {}).get("story_at")
             and (now - datetime.fromisoformat(e["posted"])).total_seconds() < 12 * 3600]
    if not cands:
        print("Stories: no new reel to share")
        return
    best = max(cands, key=lambda e: (e.get("rank") or 5, e["posted"]))
    print(f"Story pick (rank {best.get('rank', '?')}/10 of {len(cands)}): {best['headline']}")
    _share_story(best, now, dry_run)


def _story_candidates(now, hours=12):
    log = store.load("posts_log", {})
    return [e for e in store.queue() if e.get("status") == "posted" and e.get("posted")
            and e.get("format") == "reel"   # owner 2026-12-15: Stories only for reels
            and not log.get(e["id"], {}).get("story_at")
            and (now - datetime.fromisoformat(e["posted"])).total_seconds() < hours * 3600]


def cmd_stories(a):
    """Share the N best-ranked posts of the last 24 hours as Stories right now (outside the slots)."""
    import time
    now = store.now_ist()
    cands = sorted(_story_candidates(now, 24), key=lambda e: (e.get("rank") or 5, e["posted"]), reverse=True)
    for i, e in enumerate(cands[:a.count]):
        if i:
            time.sleep(30)
        print(f"Story {i + 1} (rank {e.get('rank', '?')}/10): {e['headline']}")
        _share_story(e, store.now_ist(), a.dry_run)


def _share_story(best, now, dry_run=False):
    reel = best.get("format") == "reel"
    if reel:
        path = _media(best, "video")
    else:
        src = _media(best, "image")
        path = stories.story_image(src, Path(src).with_name(Path(src).stem + "_story.jpg"))
    if dry_run:
        print(f"[dry-run] story file: {path}")
        return
    fb = ig = None
    photo_id = None
    # owner 2026-12-15: a Story on a platform only for a REEL that was posted on THAT platform
    logged = store.load("posts_log", {}).get(best["id"], {})
    fb_reel = reel and bool(logged.get("fb_post_id"))
    ig_reel = reel and bool(logged.get("ig_id"))
    if fb_reel:
        try:
            fb = stories.fb_video_story(path)
            print(f"  FB story: {fb}")
        except Exception as e:
            print(f"  FB story failed: {e}")
            fb = False
    else:
        print("  FB story: skipped (only for reels posted on Facebook)")
    if instagram.enabled() and ig_reel:
        try:
            ig = stories.ig_video_story(path)
            print(f"  IG story: {ig}")
        except Exception as e:
            print(f"  IG story failed: {e}")
            ig = False
    elif instagram.enabled():
        print("  IG story: skipped (only for reels posted on Instagram)")
    if fb is None and ig is None:
        return   # nothing was due on either platform
    if fb or ig:
        store.log_post(best["id"], story_at=now.isoformat(), story_fb=fb or "", story_ig=ig or "")
    telegram.note(f"📲 Story FB {'–' if fb is None else '✓' if fb else '✗'} IG {'–' if ig is None else '✓' if ig else '✗'}: "
                  f"{best['headline'][:38]}")


def _post_slot(a):
    """Post 🚀 'post now' items (and approved news tips) right away; on a scheduled slot also post the
    freshest approved news. Approved auto-news older than EXPIRE_APPROVED_HOURS is skipped as stale.
    Writes only data/posts_log.json (see store.queue)."""
    q = store.queue()
    now_ids = telegram.sync_approvals(q)
    now = store.now_ist()
    approved = [e for e in q if e["status"] == "approved"]
    for e in [e for e in approved if _photo_blocked(e)]:   # owner 2026-12-20: no image posts — the slot goes to a reel
        if not a.dry_run:
            _skip_photo(e)
        approved.remove(e)
    ids = set((getattr(a, "ids", "") or "").split(",")) - {""}
    if ids:   # manual re-post of specific approved items, right now (workflow mode=ids)
        picked = [e for e in q if e["id"] in ids and e["status"] != "posted"]   # explicit request: also failed/expired
        print(f"Posting {len(picked)} of {len(ids)} requested id(s) now")
        for e in picked:
            _publish(e, now, a.dry_run)
        return

    stale = [e for e in approved if e["id"] not in now_ids and not e.get("tip") and not e.get("_pri")
             and _age_hours(e, now) > EXPIRE_APPROVED_HOURS]
    for e in stale:
        if a.dry_run:
            continue
        store.log_post(e["id"], status="expired")
        telegram.notify_posted(e["id"], e["headline"], "expired")
        telegram.mark_preview(e, f"⌛ {EXPIRE_APPROVED_HOURS} घंटे पुरानी — अपने-आप नहीं जाएगी",
                              actions=[("🚀 फिर भी अभी पोस्ट करो", f"p:{e['id']}"), ("⏫ अगले slot में", f"u:{e['id']}")])
    if stale:
        print(f"{len(stale)} stale approved item(s) expired")   # their preview buttons now say ⌛

    lost = now_ids - {e["id"] for e in q}   # 🚀 on a preview that was never saved (e.g. a crashed run)
    st = store.load("state", {})
    told = set(st.get("lost_told", []))
    if lost - told and not a.dry_run:
        telegram.send_text("⚠️ जिस preview पर 🚀 दबाया, वह सेव नहीं हुई थी (उस run में गड़बड़ी हुई थी) — "
                           "पोस्ट नहीं हो सकती। कृपया वह ख़बर bot को दोबारा भेजें।")
        st["lost_told"] = sorted(told | lost)[-50:]
        store.save("state", st)
    for lid in lost if not a.dry_run else ():
        telegram.notify_posted(lid, "", "failed")   # clears its 🚀 so the bot stops showing it as "posting now"
        now_ids.discard(lid)
    urgent = sorted((e for e in approved if e["id"] in now_ids), key=lambda e: e["created"])
    todo = list(urgent)   # 🚀 post-now: past Facebook's 8 the bot asked a second time; then Instagram only
    brk = sorted((e for e in approved if e.get("breaking") and e not in stale and e["id"] not in now_ids),
                 key=lambda e: e["created"])
    today = now.strftime("%Y-%m-%d")
    done_today = _fb_done_today(now)
    key = _slot_key(now)
    fb_slot = bool(key) and key[-5:] in POST_SLOTS_IST
    global IG_TURN
    IG_TURN = not key or key[-5:] in IG_TIMES or bool(urgent)   # Instagram only at its 8 times (🚀 taps: any time)
    fb = done_today < DAILY_POST_LIMIT and (fb_slot or bool(urgent) or a.now_only)
    if not fb:
        print(f"Facebook: {done_today}/{DAILY_POST_LIMIT} today{'' if fb_slot else ', Instagram-only slot'} — Instagram only")
    if not fb_slot and key and not urgent and not a.now_only:
        if _ig_today(now) >= IG_DAILY_LIMIT:
            print(f"Instagram: {IG_DAILY_LIMIT} reels already today")
            return
        # owner 2026-12-28: an Instagram-only slot posts Bollywood/sports only — an approved one, else its own
        ig_ready = [e for e in approved if e not in stale and e.get("category") in IG_TOPICS]
        ig_ready.sort(key=lambda e: (bool(e.get("breaking")), e.get("_pri", 0), best_rank(e, now)), reverse=True)
        if ig_ready:
            _publish(ig_ready[0], now, a.dry_run, fb=False)
        else:
            _ig_autofill(now, a.dry_run)
        return
    brk = [e for e in brk if e.get("category") not in FB_SKIP]   # owner 2026-12-28: Bollywood waits for Instagram
    if not urgent and not a.now_only and brk:
        todo = brk[:1]   # 🚨 breaking news: first in line at the very next slot (counts toward the daily limit)
        print(f"🚨 breaking first: {brk[0]['headline']}")
    elif not urgent and not a.now_only:
        regular = [e for e in approved if e not in stale and e.get("category") not in FB_SKIP]
        # ⏫ "post first" items (latest tap first), then the BEST: trending score minus 1 point per hour waited
        # (+ owner 2026-12-28: a bonus for the topics that work on Facebook — India news, sports, politics)
        regular.sort(key=lambda e: (e.get("_pri", 0), best_rank(e, now) + FB_TOPIC_BONUS.get(e.get("category"), 0)),
                     reverse=True)
        todo = regular[:1]
    if not todo:
        if not a.now_only and fb:
            _autofill(now, a.dry_run)   # a Facebook slot is never left empty
        else:
            print("Nothing to post.")
    for i, entry in enumerate(todo):   # several 🚀 at once: Facebook only while it has room
        _publish(entry, now, a.dry_run, fb=(fb and done_today + i < DAILY_POST_LIMIT) or bool(entry.get("_fb_force")))
    # owner 2026-12-28: at Instagram's times that are also Facebook slots (12, 15, 16, 18), when the Facebook reel is not
    # Bollywood/sports, Instagram gets an approved Bollywood/sports reel or makes its own
    if fb_slot and key and key[-5:] in IG_TIMES and not a.now_only and not any(e.get("category") in IG_TOPICS for e in todo) \
            and _ig_room(now):
        ig_ready = [e for e in approved if e not in stale and e not in todo and e.get("category") in IG_TOPICS]
        ig_ready.sort(key=lambda e: (bool(e.get("breaking")), e.get("_pri", 0), best_rank(e, now)), reverse=True)
        if ig_ready:
            _publish(ig_ready[0], now, a.dry_run, fb=False)
        else:
            _ig_autofill(now, a.dry_run)


AUTO_SKIP = set(LIST_SKIP) | set(FB_SKIP)   # the Facebook auto-fill: no Bollywood either (Instagram makes its own)   # owner 2026-12-28: no auto-fill from schemes/jobs/tech/science/defence (politics allowed since 16 Dec)


AUTO_WAIT_MIN = 20   # auto-fill waits this long for your ✅/❌ (owner 2026-12-15)
EARLY_AUTO_SLOTS = ("06:30", "07:30")   # owner 2026-12-15: you are asleep — best reel, posted at once, silent note


IG_RETRY_HOURS, IG_RETRY_MAX = 6, 3


def _retry_instagram(now, dry_run=False):
    """A reel that went to Facebook but not Instagram (upload refused): try Instagram again in later runs — at most
    IG_RETRY_MAX more times within IG_RETRY_HOURS of posting (Instagram's refusals are random and pass later)."""
    if dry_run or not instagram.enabled():
        return
    log = store.load("posts_log", {})
    todo = [e for e in store.queue() if e.get("format") == "reel" and e.get("status") == "posted"
            and log.get(e["id"], {}).get("fb_post_id") and not log.get(e["id"], {}).get("ig_id")
            and log.get(e["id"], {}).get("ig_error") and log.get(e["id"], {}).get("ig_retries", 0) < IG_RETRY_MAX
            and (now - datetime.fromisoformat(log[e["id"]].get("posted") or e["created"])).total_seconds() < IG_RETRY_HOURS * 3600]
    for e in todo[:2]:
        n = log[e["id"]].get("ig_retries", 0) + 1
        store.log_post(e["id"], ig_retries=n)
        print(f"Instagram retry {n}/{IG_RETRY_MAX}: {e['headline']}")
        if _post_instagram(e):
            store.log_post(e["id"], ig_error="")
            telegram.note(f"📸 Instagram पर अब गई: {e['headline'][:40]}")


PREVIEW_KEEP_HOURS = 12   # owner 2026-12-21: an untouched preview leaves the chat after 12 h (still in /queue)


def _clean_previews(now, dry_run=False):
    """Delete preview messages nobody acted on for PREVIEW_KEEP_HOURS. Remembered in data/tg_cleared.json (only the
    post job writes it), so each is deleted once."""
    done = set(store.load("tg_cleared", []))
    old = [e for e in store.queue() if e.get("status") == "pending" and e.get("tg_msg") and e["id"] not in done
           and e.get("created") and (now - datetime.fromisoformat(e["created"])).total_seconds() > PREVIEW_KEEP_HOURS * 3600]
    if not old or dry_run:
        return
    for e in old:
        telegram.clear_preview(e)
        done.add(e["id"])
    store.save("tg_cleared", sorted(done)[-500:])
    print(f"Removed {len(old)} preview(s) older than {PREVIEW_KEEP_HOURS} h from the chat")


def _auto_due(now, dry_run=False):
    """Auto-fill items waiting for you: ✅ -> post now; ❌ -> dropped; no answer and past the deadline -> post."""
    q = store.queue()
    waiting = [e for e in q if e.get("auto_wait") and e.get("status") in ("pending", "approved", "rejected")]
    if not waiting:
        return
    telegram.sync_approvals(waiting)
    for e in waiting:
        late = now >= datetime.fromisoformat(e["auto_deadline"])
        if e["status"] == "rejected":
            print(f"  auto-fill ❌ by you: {e['headline']}")
            if not dry_run:
                store.log_post(e["id"], status="rejected")
        elif e["status"] != "approved" and late and (e.get("gate") or (e.get("quality") or {}).get("score", 100) < 60):
            print(f"  auto-fill: not posted by itself — {e.get('gate') or e['quality']} (needs your ✅): {e['headline']}")
            if not dry_run:
                _blocked(e, now)
            if not dry_run:
                store.log_post(e["id"], auto_wait=False)
            continue
        elif e["status"] == "approved" or late:
            print(f"  auto-fill {'✅ by you' if e['status'] == 'approved' else 'no answer, deadline passed'}: {e['headline']}")
            if not dry_run:
                e["status"] = "approved"
                _publish(e, now, False, fb=_fb_done_today(now) < DAILY_POST_LIMIT)
        else:
            continue
        if not dry_run:   # post jobs write only posts_log (overlaid on the queue by store.queue())
            store.log_post(e["id"], auto_wait=False)


def _autofill(now, dry_run=False):
    """Slot with nothing approved: the best story from the latest lists goes out (after the ✅/❌ wait; at once in
    the early slots). Skipped only: sensitive stories and ones Google could not confirm / that look old."""
    q = store.queue()
    log = store.load("posts_log", {})
    have = {e["id"] for e in q} | set(log)
    fresh = lambda it: (now - datetime.fromisoformat(it["offered"])).total_seconds() / 3600 + it.get("age_h", 0)
    cands = [it for it in store.load("offered", {}).values()
             if it["id"] not in have and it.get("category") not in AUTO_SKIP and fresh(it) <= 10]
    cands.sort(key=lambda it: it.get("score", 0) - fresh(it), reverse=True)
    if not cands:   # no list today yet: look for news now
        cands = [i for i in news.pick_batch(news.fetch_all(), 5) if i.get("category") not in AUTO_SKIP]
    today = now.strftime("%Y-%m-%d")
    fmts = [v.get("format", "photo") for v in log.values() if (v.get("posted") or "").startswith(today)
            and v.get("status") == "posted"]
    want_reel = fmts.count("reel") < fmts.count("photo")
    folder = OUTPUT / now.strftime("%Y-%m-%d_%H%M")
    early = now.strftime("%H:%M") in EARLY_AUTO_SLOTS
    if early:   # owner 2026-12-15: early-morning slots post a reel, the best of up to 3 safe stories, no waiting
        want_reel = True
    ready = _ready_reel(now, q, lambda e: e.get("category") not in FB_SKIP and e.get("category") not in AUTO_SKIP) if want_reel else None
    if ready:   # owner 2026-12-31: an already-made reel, no new Gemini
        print(f"  auto: a ready reel is used (no new story written): {ready['headline']}")
        if dry_run:
            return
        if early:
            ready.update(status="approved", auto=True)
            store.save_queue(q)
            _publish(ready, now, False)
            return
        due = now + timedelta(minutes=AUTO_WAIT_MIN)
        ready.update(auto_wait=True, auto_deadline=due.isoformat(), auto=True)
        store.save_queue(q)
        try:
            telegram.send_text(f"🤖 इस slot ({now.strftime('%H:%M')}) पर ऊपर बनी यह reel अपने-आप जाएगी: {ready['headline'][:60]}\n"
                               f"⏰ {due.strftime('%H:%M')} तक उस reel पर ❌ दबाएँ तो नहीं जाएगी।",
                               reply_to=ready.get("tg_msg"), silent=True)
        except Exception as e:
            print(f"  ready-reel note failed: {e}")
        return
    picked = []   # (item, post) — normal slots stop at the first safe story; early slots compare up to 3
    for item in cands[:3]:
        usage.start_item()
        try:
            post = rewrite.rewrite(item)
        except Exception as e:
            print(f"  auto: rewrite failed ({e})")
            continue
        # owner 2026-12-16: no safety net for politics / crime / small quality notes. Still never auto-posted:
        # stories the whole bot refuses (sensitive) and ones Google could not confirm or that look old (🔎 / 🕰️).
        unsure = any(("🔎" in f) or ("🕰️" in f) for f in (post.get("_flags") or []))
        if post.get("sensitive") or unsure:
            print(f"  auto: skipped ({'unverified/old' if unsure else 'sensitive'}): {item['title'][:60]}")
            usage.count("skipped", usd=usage.item_cost())
            continue
        post["_cost"] = usage.item_cost()
        picked.append((item, post))
        if not early:
            break
    if early and len(picked) > 1:
        picked.sort(key=lambda ip: int(str(ip[1].get("rank") or 5)) if str(ip[1].get("rank") or 5).isdigit() else 5, reverse=True)
        print("  auto (early): ranks " + ", ".join(f"{p.get('rank')}/10 {p['headline'][:30]}" for _, p in picked))
    chosen = []

    def _try(item, post):
        entry = _build(item, post, 0, folder, now, reel=want_reel, remember=not dry_run)
        if entry.get("gate"):
            print(f"  auto: blocked by the final gate {entry['gate']}: {entry['headline']}")
            if not dry_run:
                _blocked(entry, now)
            return False
        chosen.append((item, post, entry))
        return True

    for item, post in picked[:3]:   # owner 2026-12-31: a reel the final gate blocks is not posted — try the next story
        if _try(item, post):
            break
    if not chosen and not early:   # the next stories are written only now (no extra Gemini when the first passes)
        tried = {it["id"] for it, _ in picked}
        for item in [c for c in cands[:6] if c["id"] not in tried][:2]:
            usage.start_item()
            try:
                post = rewrite.rewrite(item)
            except Exception as e:
                print(f"  auto: rewrite failed ({e})")
                continue
            unsure = any(("🔎" in f) or ("🕰️" in f) for f in (post.get("_flags") or []))
            if post.get("sensitive") or unsure:
                continue
            post["_cost"] = usage.item_cost()
            if _try(item, post):
                break
    if not chosen and picked:
        print("  auto: every story was blocked — this slot stays empty (better than a weak reel)")
    for item, post, entry in chosen[:1]:
        entry.update(status="approved", auto=True, cost_usd=post["_cost"] + usage.item_cost())
        usage.count("previews", usd=entry["cost_usd"])
        print(f"  🤖 auto-post: {entry['headline']} ({entry.get('format', 'photo')})")
        if dry_run:
            return
        if early:   # you are asleep: post now, tell you quietly
            _publish(entry, now, False)
            ok = store.load("posts_log", {}).get(entry["id"], {}).get("status") == "posted"
            reel = entry.get("format") == "reel"
            try:   # the Telegram copy is ALSO the file the later YouTube job downloads (output/ is not in git)
                msg = telegram.send_media(OUTPUT.parent / entry["video" if reel else "image"],
                                          (f"🌅 सुबह की अपने-आप पोस्ट ({now.strftime('%H:%M')}, 🔥 {entry.get('rank', '?')}/10) — "
                                           + ("✅ पोस्ट हो गई" if ok else "⚠️ पोस्ट नहीं हो पाई") + f"\n\n{entry['headline']}"
                                           + "".join(f"\n{t}: {u}" for t, u in _yt_links(entry))), video=reel, silent=True)
                media = (msg or {}).get("video") if reel else ((msg or {}).get("photo") or [{}])[-1]
                if media and media.get("file_id"):
                    entry["tg_file"] = media["file_id"]
                if msg and msg.get("message_id"):   # the file id stays valid; the chat stays clean
                    telegram.delete_message(msg["message_id"])
                telegram.note(f"🌅 सुबह की अपने-आप पोस्ट{'' if ok else ' ⚠️ नहीं हो पाई'}: {entry['headline'][:38]}")
            except Exception as e:
                print(f"  auto note failed: {e}")
            telegram.store_yt_copy(entry)   # the YouTube "A" copy, for the later YouTube job
            q.append(entry)
            store.save_queue(q)
            news.mark_seen([item["id"]])
            news.remember_titles([item["title"]])
            usage.save()
            return
        # owner 2026-12-15: ask first. The preview has ✅/❌; no answer by the deadline = it posts by itself
        # (_auto_due() in the next job, at most ~30 min later — jobs run every half hour).
        due = now + timedelta(minutes=AUTO_WAIT_MIN)
        entry.update(status="pending", auto_wait=True, auto_deadline=due.isoformat())
        try:
            entry["tg_msg"] = telegram.send_preview(
                entry, note=f"🤖 इस slot ({now.strftime('%H:%M')}) के लिए कोई approved ख़बर नहीं थी — ये अपने-आप पोस्ट होगी।\n"
                            f"⏰ {due.strftime('%H:%M')} तक जवाब नहीं मिला तो अगले run (~30 मिनट में) में पोस्ट हो जाएगी।",
                buttons=[[("✅ हाँ, पोस्ट करो", "a"), ("❌ मत करो", "r")]])
        except Exception as e:
            print(f"  auto: preview failed ({e}) — posting it straight away")
            entry.update(status="approved", auto_wait=False)
            _publish(entry, now, False)
        q.append(entry)
        store.save_queue(q)
        news.mark_seen([item["id"]])
        news.remember_titles([item["title"]])
        usage.save()
        print(f"  🤖 auto-fill waiting for ✅/❌ until {due.strftime('%H:%M')}: {entry['headline']}")
        return
    print("  auto: no safe story found — slot left empty")


def cmd_summary(a):
    """22:00: one evening message instead of many small ones during the day."""
    now = store.now_ist()
    today = now.strftime("%Y-%m-%d")
    q = {e["id"]: e for e in store.queue()}
    log = store.load("posts_log", {})
    done = [(k, v) for k, v in log.items() if v.get("status") == "posted" and (v.get("posted") or "").startswith(today)]
    fmts = [v.get("format", "photo") for _, v in done]
    auto = sum(1 for k, _ in done if q.get(k, {}).get("auto"))
    expired = sum(1 for e in q.values() if e.get("status") == "expired" and e.get("created", "").startswith(today))
    best = None
    for k, v in done:
        n = facebook.reach(v.get("fb_post_id"), v.get("format", "photo"))
        if n is not None and (best is None or n > best[0]):
            best = (n, q.get(k, {}).get("headline", k))
    day = store.load("gemini_usage", {}).get(today, {})
    usd = usage.summary_usd(day)
    lines = [f"🌙 आज का हिसाब · {today}",
             f"📤 {len(done)} पोस्ट ({fmts.count('photo')} photo, {fmts.count('reel')} reel)"
             + (f" · 🤖 {auto} अपने-आप" if auto else "") + (f" · ⌛ {expired} पुरानी हुईं" if expired else "")]
    if best:
        lines.append(f"🏆 सबसे ज़्यादा लोगों तक: {best[1][:70]} ({best[0]:,} लोग)")
    yt_ids = [v["yt_id"] for _, v in done if v.get("yt_id")]
    if yt_ids and youtube.enabled():
        yv = [youtube.views(i) for i in yt_ids]
        lines.append(f"▶️ YouTube: {len(yt_ids)} Shorts · {sum(x or 0 for x in yv):,} views")
    try:   # owner 2026-12-31: what the final gate stopped today
        blk = [e for e in (store.load("events", {}).get(now.strftime("%Y-%m-%d")) or []) if e.get("kind") == "blocked"]
        if blk:
            lines.append(f"🚧 आज {len(blk)} reel अपने-आप पोस्ट होने से रोकी गईं (✅ दबाकर आप भेज सकते हैं):")
            lines += [f"   • {e['t']} {e['detail'][:110]}" for e in blk[-6:]]
    except Exception as e:
        print(f"  blocked list skipped: {e}")
    lines.append(f"💰 आज का ख़र्च: ₹{usd * USD_INR:.2f}")
    text = "\n".join(lines)
    print(text)
    if not a.dry_run:
        telegram.send_text(text)


def _fb_done_today(now):
    today = now.strftime("%Y-%m-%d")
    return sum(1 for k, v in store.load("posts_log", {}).items()
               if v.get("status") == "posted" and v.get("fb_post_id") and (v.get("posted") or "").startswith(today)
               and not k.startswith("z"))   # "z…" = daily fact reels (extra, owner 2026-12-22)


def _ready_reel(now, q, allow):
    """Owner 2026-12-31 (cost): a reel that is already made and waiting on Telegram (a 🔥 trending reel, a list reel
    you made but did not ✅) is used before a NEW story is written — 26% of the money went on reels nobody posted.
    Same safety as a new auto-post: the final gate, quality, no unverified/old/sensitive flags, no repeat story."""
    log = store.load("posts_log", {})
    done = [news.tokens(t) for t, _ in news._recent_titles()] + \
           [news.tokens(e.get("headline", "")) for e in q if (log.get(e["id"]) or {}).get("status") == "posted"]
    bad_flag = ("🔎", "🕰️", "जाँच में दिक्कत")
    out = []
    for e in q:
        try:
            age_h = (now - datetime.fromisoformat(e["created"])).total_seconds() / 3600
        except (KeyError, ValueError):
            continue
        if (e.get("status") != "pending" or e.get("format") != "reel" or not e.get("tg_file") or e.get("auto_wait")
                or e.get("gate") or e.get("tip") or age_h > 6 or (e.get("quality") or {}).get("score", 100) < 60
                or any(f in str(x) for x in (e.get("flags") or []) for f in bad_flag) or not allow(e)
                or any(news.same_story(news.tokens(e.get("headline", "")), d) for d in done)):
            continue
        out.append(e)
    out.sort(key=lambda e: (int(str(e.get("rank") or 5)) if str(e.get("rank") or 5).isdigit() else 5, e.get("created", "")), reverse=True)
    return out[0] if out else None


def _blocked(entry, now):
    """Owner 2026-12-31: every reel the final gate stopped is listed in the evening summary."""
    from kn import health
    health.record("blocked", "", False, f"{entry.get('headline', '')[:50]} — {'; '.join(entry.get('gate') or [])}"[:200], entry.get("id", ""))


def _tg_copy(entry):
    """Keep a Telegram copy of a reel nobody previewed (the YouTube job downloads the file from Telegram; output/ is
    not in git). Sent silently and deleted at once — the file id stays valid, the chat stays clean."""
    try:
        msg = telegram.send_media(OUTPUT.parent / entry["video"], entry["headline"], video=True, silent=True)
        if msg and (msg.get("video") or {}).get("file_id"):
            entry["tg_file"] = msg["video"]["file_id"]
        if msg and msg.get("message_id"):
            telegram.delete_message(msg["message_id"])
    except Exception as e:
        print(f"  Telegram copy not kept: {str(e)[:80]}")


def _ig_autofill(now, dry_run=False):
    """Owner 2026-12-28: an Instagram-only slot with no approved Bollywood/sports reel — the bot picks the best fresh
    Bollywood story (else sports) from the news, makes the reel and posts it on Instagram itself. No Telegram preview.
    Never: stories the bot refuses (sensitive) or ones Google could not confirm / that look old."""
    q = store.queue()
    have = {e["id"] for e in q} | set(store.load("posts_log", {}))
    age = lambda it: ((now - datetime.fromisoformat(it["offered"])).total_seconds() / 3600 if it.get("offered") else 0) + it.get("age_h", 0)
    done = [news.tokens(t) for t, _ in news._recent_titles()] + [news.tokens(e.get("headline", "")) for e in q if e.get("status") in ("approved", "posted")]
    fresh = lambda it: not any(news.same_story(news.tokens(it.get("title", "")), d) for d in done)   # owner 2026-12-30: no repeats
    pool = lambda items: [it for it in items if it["id"] not in have and it.get("category") in IG_TOPICS and age(it) <= 12 and fresh(it)]
    rank = lambda it: (bool(it.get("celeb_post")), it.get("category") == "entertainment", it.get("score", 0) - age(it))   # 📸 first
    cands = sorted(pool(store.load("offered", {}).values()), key=rank, reverse=True)
    if not cands:
        cands = sorted(pool(news.fetch_all()), key=rank, reverse=True)
    ready = _ready_reel(now, q, lambda e: e.get("category") in IG_TOPICS and e.get("famous") is not False
                        and not e.get("no_own_post"))
    if ready:   # owner 2026-12-31: an already-made Bollywood reel, no new Gemini
        print(f"  📸 Instagram auto: a ready reel is used (no new story written): {ready['headline']}")
        if dry_run:
            return
        ready.update(status="approved", auto=True, ig_auto=True)
        store.save_queue(q)
        _publish(ready, now, False, fb=False)
        return
    folder = OUTPUT / now.strftime("%Y-%m-%d_%H%M")
    for item in cands[:4]:   # one more try: the final gate may block one (31 Dec)
        usage.start_item()
        try:
            post = rewrite.rewrite(item)
        except Exception as e:
            print(f"  Instagram auto: rewrite failed ({e})")
            continue
        unsure = any(("🔎" in f) or ("🕰️" in f) for f in (post.get("_flags") or []))
        if post.get("sensitive") or unsure or (post.get("category") and post["category"] not in IG_TOPICS):
            print(f"  Instagram auto: skipped ({'unverified/old' if unsure else 'sensitive' if post.get('sensitive') else post.get('category')}): {item['title'][:60]}")
            usage.count("skipped", usd=usage.item_cost())
            news.mark_seen([item["id"]])
            continue
        cost = usage.item_cost()
        entry = _build(item, post, 0, folder, now, reel=True, remember=not dry_run)
        if entry.get("format") != "reel" or not entry.get("video") or entry.get("category") not in IG_TOPICS:
            print(f"  Instagram auto: no reel made for {item['title'][:50]}")
            continue
        if entry.get("gate"):
            print(f"  Instagram auto: blocked by the final gate {entry['gate']}")
            if not dry_run:
                _blocked(entry, now)
            continue
        if entry.get("no_own_post"):
            print("  Instagram auto: skipped — the star's own post could not be fetched")
            continue
        if entry.get("famous") is False:
            print(f"  Instagram auto: skipped — not well known to our viewers ({entry.get('known')}/10, {entry['fame']:,} followers)")
            news.mark_seen([item["id"]])
            continue
        if (entry.get("quality") or {}).get("score", 100) < 60:
            print(f"  Instagram auto: skipped — quality {entry['quality']['score']}/100 {entry['quality']['issues']}")
            news.mark_seen([item["id"]])
            continue
        entry.update(status="approved", auto=True, ig_auto=True, cost_usd=cost + usage.item_cost())
        usage.count("previews", usd=entry["cost_usd"])
        print(f"  📸 Instagram auto: {entry['headline']} ({entry.get('category')})")
        if dry_run:
            return
        _tg_copy(entry)
        q.append(entry)
        store.save_queue(q)
        news.mark_seen([item["id"]])
        news.remember_titles([item["title"]])
        _publish(entry, now, False, fb=False)
        telegram.note(f"📸 Instagram पर अपने-आप: {entry['headline'][:40]}")
        usage.save()
        return
    print("Instagram auto: no Bollywood/sports story to make right now")


def _publish_ig_only(entry, now):
    """Facebook's daily 8 are used up (or an Instagram-only slot): the post goes to Instagram only."""
    try:
        if entry.get("format") == "reel":
            ig_id = instagram.post_reel(_media(entry, "video"), entry["caption"])
        else:   # Instagram fetches the image from a public url: a hidden (unpublished) Facebook copy
            ig_id = instagram.post_photo(facebook.photo_url(facebook.post_photo_unpublished(_media(entry, "image"))),
                                         entry["caption"])
        store.log_post(entry["id"], status="posted", ig_id=ig_id, ig_only=True, posted=now.isoformat(),
                       format=entry.get("format", "photo"))
        telegram.notify_posted(entry["id"], entry["headline"], fb=False)
        if entry.get("first_comment"):
            try:
                cid = instagram.comment(ig_id, entry["first_comment"])
                store.log_post(entry["id"], ig_commented=True, own_comments=[cid])
            except Exception as e:
                print(f"  Instagram first comment failed: {e}")
        telegram.clear_preview(entry)   # posted: the dashboard lists it (owner 2026-12-21)
        print(f"Posted on Instagram only: {entry['headline']}  -> {ig_id}")
    except Exception as e:
        store.log_post(entry["id"], status="failed", error=str(e)[:500])
        telegram.notify_posted(entry["id"], entry["headline"], "failed")
        telegram.mark_preview(entry, "⚠️ Instagram पर नहीं गई — दोबारा ✅ दबाएँ")
        print(f"FAILED (Instagram only): {e}")


def _photo_blocked(entry):
    """Image posts are off (owner 2026-12-20): only reels go out."""
    return not PHOTO_POSTS and entry.get("format") != "reel"


def _skip_photo(entry):
    store.log_post(entry["id"], status="skipped", error="photo posts are off (owner 2026-12-20)")
    telegram.mark_preview(entry, "🖼 फोटो पोस्ट बंद हैं — यह पोस्ट नहीं जाएगी (सिर्फ़ reels)")
    print(f"Skipped (photo posts are off): {entry['headline']}")


def _publish(entry, now, dry_run, fb=True):
    if _photo_blocked(entry):
        if not dry_run:
            _skip_photo(entry)
        return
    if dry_run or not facebook.enabled():
        print(f"[dry-run] would post{'' if fb else ' (Instagram only)'}: {entry['headline']}  ({entry['image']})")
        return
    if not fb:
        if not _ig_room(now):
            print(f"Instagram: not its time / {IG_DAILY_LIMIT} already today — {entry['headline'][:40]} waits")
            return
        if entry.get("category") not in IG_TOPICS:   # owner 2026-12-28: it waits for a Facebook slot instead
            print(f"Instagram-only turn: {entry['headline'][:50]} is {entry.get('category')}, not an Instagram topic — waits for Facebook")
            return
        if instagram.enabled():
            _publish_ig_only(entry, now)
        return
    try:
        if entry.get("format") == "reel":
            post_id = facebook.post_reel(_media(entry, "video"), entry["caption"])
        else:
            post_id = facebook.post_photo(_media(entry, "image"), entry["caption"])
        store.log_post(entry["id"], status="posted", fb_post_id=post_id, posted=now.isoformat(),
                       format=entry.get("format", "photo"))
        ig = _post_instagram(entry)   # same post on Instagram; a failure there never undoes Facebook
        yt = None   # YouTube: only the best reels, picked at the YouTube slots (_youtube_turn)
        telegram.notify_posted(entry["id"], entry["headline"])
        if entry.get("first_comment"):
            own = []
            try:   # a failed comment never undoes the post
                own.append(facebook.comment(post_id, entry["first_comment"]))
                store.log_post(entry["id"], commented=True)
            except Exception as e:
                print(f"  first comment failed: {e}")
            ig_id = store.load("posts_log", {}).get(entry["id"], {}).get("ig_id")
            if ig and ig_id:
                try:
                    own.append(instagram.comment(ig_id, entry["first_comment"]))
                    store.log_post(entry["id"], ig_commented=True)
                except Exception as e:
                    print(f"  Instagram first comment failed: {e}")
            if own:   # so the reply job never answers our own comment
                store.log_post(entry["id"], own_comments=own)
        if ig is False or yt is False:   # something went wrong: keep the preview with the result on it
            telegram.mark_preview(entry, f"📤 {now.strftime('%H:%M')} · FB ✓" + ("" if ig is None else " IG ✓" if ig else " IG ✗")
                                        + ("" if yt is None else " YT ✓" if yt else " YT ✗"), links=_yt_links(entry))
        else:
            telegram.clear_preview(entry)   # posted fine: the dashboard lists it (owner 2026-12-21)
        print(f"Posted: {entry['headline']}  -> {post_id}")
    except Exception as e:
        store.log_post(entry["id"], status="failed", error=str(e)[:500])
        telegram.notify_posted(entry["id"], entry["headline"], "failed")
        telegram.mark_preview(entry, "⚠️ पोस्ट नहीं हो पाई — दोबारा ✅ दबाएँ")
        print(f"FAILED: {e}")
        telegram.send_text(f"⚠️ Facebook post failed: {entry['headline']}\n{str(e)[:300]}\n"
                           "ऊपर preview पर दोबारा ✅ दबाकर फिर कोशिश करें।")


def cmd_replies(a):
    done, skipped = comments.run(store.now_ist(), dry_run=a.dry_run)
    print(f"Replies: {done} sent, {skipped} skipped")


def cmd_status(_):
    q = store.queue()
    for s in ("pending", "approved", "posted", "rejected", "failed", "expired"):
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


IG_TURN = True   # set by _post_slot: is this slot one of Instagram's 8 times? (🚀 posts outside a slot: yes)


def _ig_today(now):
    today = now.strftime("%Y-%m-%d")
    return sum(1 for v in store.load("posts_log", {}).values() if v.get("ig_id") and str(v.get("posted") or "").startswith(today))


def _ig_room(now):
    """owner 2026-12-28: Instagram — at most IG_DAILY_LIMIT reels a day, only at its times."""
    return IG_TURN and _ig_today(now) < IG_DAILY_LIMIT


def _post_instagram(entry):
    """None = Instagram not set up (or not its topic); True = posted; False = failed (silent note, Facebook post stands)."""
    if not instagram.enabled():
        return None
    if not _ig_room(store.now_ist()):
        print("  Instagram: not its time / 8 already today — Facebook only")
        return None
    if entry.get("category") not in IG_TOPICS:   # owner 2026-12-28: Instagram gets only Bollywood and sports
        print(f"  Instagram: skipped ({entry.get('category')} is not an Instagram topic)")
        return None
    try:
        if entry.get("format") == "reel":
            ig_id = instagram.post_reel(_media(entry, "video"), entry["caption"])
        else:
            ig_id = instagram.post_photo(facebook.photo_url(facebook.last_photo_id), entry["caption"])
        store.log_post(entry["id"], ig_id=ig_id)
        print(f"  Instagram: {ig_id}")
        return True
    except Exception as e:
        store.log_post(entry["id"], ig_error=str(e)[:300])
        print(f"  Instagram failed: {e}")
        telegram.note(f"⚠️ Instagram पर नहीं गई, बाद में फिर कोशिश होगी: {entry['headline'][:36]}")   # retried later
        return False


def _yt_links(entry):
    """While Shorts upload as private (API audit pending): a button that opens the Short in YouTube Studio."""
    logged = store.load("posts_log", {}).get(entry["id"], {})
    yt_id = logged.get("yt_id")
    if not yt_id or not (youtube.YT_PRIVACY == "private" or logged.get("yt_private")):
        return []
    return [("▶️ YouTube पर Public करें", f"https://studio.youtube.com/video/{yt_id}/edit")]


def _post_youtube(entry):
    """None = YouTube not set up; True = uploaded; False = failed (silent note, Facebook/Instagram stand)."""
    if not youtube.enabled():
        return None
    try:
        # real event footage: private first, so the owner checks YouTube's copyright 'Checks' in Studio
        privacy = "private" if entry.get("footage") == "official" else youtube.YT_PRIVACY
        yt_id = youtube.post_short(_media_yt(entry), entry["headline"], entry["caption"],
                                   synthetic=entry.get("voiced", False), privacy=privacy)
        store.log_post(entry["id"], yt_id=yt_id, **({"yt_private": True} if privacy == "private" else {}))
        print(f"  YouTube: {yt_id} ({privacy})")
        return True
    except Exception as e:
        store.log_post(entry["id"], yt_error=str(e)[:300])
        print(f"  YouTube failed: {e}")
        telegram.send_text(f"⚠️ YouTube पर नहीं गई: {entry['headline']} — {str(e)[:200]}", silent=True)
        return False


def _media(entry, key):
    """The image/reel file: on this computer if it is still here, otherwise from Telegram (files are not in git)."""
    local = OUTPUT.parent / entry[key]
    if local.exists():
        return local
    if not entry.get("tg_file"):
        raise RuntimeError(f"{key} file missing and no Telegram copy: {entry[key]}")
    return Path(telegram.download(entry["tg_file"], local))


def _media_yt(entry):
    """YouTube's "A" copy of the reel (owner 2026-12-20); the Facebook/Instagram reel if there is none."""
    if entry.get("video_yt"):
        local = OUTPUT.parent / entry["video_yt"]
        if local.exists():
            return local
        if entry.get("tg_file_yt"):
            try:
                return Path(telegram.download(entry["tg_file_yt"], local))
            except Exception as e:
                print(f"  YouTube copy not found ({str(e)[:80]}) — using the Facebook/Instagram reel")
    return _media(entry, "video")


def _cleanup():
    """Delete image folders older than KEEP_OUTPUT_DAYS; keep the queue to the last 30 days."""
    now = store.now_ist()
    q = store.load("queue", [])
    keep = [e for e in q if e.get("status") in ("pending", "approved")
            or e.get("created", "") >= (now - timedelta(days=30)).isoformat()]
    if len(keep) < len(q):
        store.save_queue(keep)
    # posts_log is written only by the post job (no git conflicts); it is tiny, so it is not trimmed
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
    g.add_argument("--count", type=int, default=2)
    g.add_argument("--verbose", action="store_true", help="show skipped stories")
    p = sub.add_parser("post")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--now-only", action="store_true", help="only post 🚀 post-now items (Worker trigger)")
    p.add_argument("--catch-up", action="store_true", help="do a slot whose own run was cancelled (hourly job)")
    p.add_argument("--ids", default="", help="comma-separated APPROVED queue ids to post right now (manual re-post)")
    dg = sub.add_parser("digest")
    dg.add_argument("--dry-run", action="store_true")
    dg.add_argument("--count", type=int, default=5)
    sm = sub.add_parser("summary")
    sm.add_argument("--dry-run", action="store_true")
    sub.add_parser("tips")
    st = sub.add_parser("stories", help="share the best recent posts as Stories now")
    st.add_argument("--count", type=int, default=4)
    st.add_argument("--dry-run", action="store_true")
    rp = sub.add_parser("replies")
    rp.add_argument("--dry-run", action="store_true")
    ins = sub.add_parser("insights", help="save every reel's numbers, send the daily (and Monday's weekly) report")
    ins.add_argument("--weekly", action="store_true")
    ins.add_argument("--dry-run", action="store_true")
    sub.add_parser("status")
    sub.add_parser("check")
    a = ap.parse_args()
    {"preview": cmd_preview, "generate": cmd_generate, "post": cmd_post, "tips": cmd_tips,
     "status": cmd_status, "check": cmd_check,
     "digest": cmd_digest, "summary": cmd_summary, "replies": cmd_replies, "stories": cmd_stories, "insights": cmd_insights}[a.cmd](a)


if __name__ == "__main__":
    main()
