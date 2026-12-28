"""Reply to people's comments on our Facebook and Instagram posts, in ONE Gemini call per run (cheap).

Every post run (python run.py replies):
  1. collect new top-level comments on posts from the last REPLY_WINDOW_DAYS days (both platforms)
  2. send all of them to Gemini together -> one short reply each, tied to what the person said,
     ending with a natural, varied invite to follow the page (or skip: abuse, spam, fights, politics bait)
  3. post the replies a few seconds apart, remember every comment we handled (data/replied.json)
  4. a quiet Telegram note lists what was replied
Needs pages_read_user_content + pages_manage_engagement (Facebook) and instagram_manage_comments (Instagram).
"""

import json
import time
from datetime import datetime, timedelta

import requests

from . import store, usage
from .config import (FB_PAGE_ID, FB_PAGE_TOKEN, FB_GRAPH_VERSION, IG_USER_ID, REPLY_WINDOW_DAYS,
                     MAX_REPLIES_PER_RUN, REPLY_GAP_SECONDS)

G = f"https://graph.facebook.com/{FB_GRAPH_VERSION or 'v23.0'}/"

PROMPT = """तुम "ख़बर एक नज़र" (Hindi news page) की तरफ़ से लोगों के कमेंट का जवाब लिख रहे हो।
नीचे JSON में कमेंट हैं: हर एक के साथ वह ख़बर (headline) जिस पर कमेंट आया, और platform (facebook / instagram)।

हर कमेंट के लिए:
- skip=true करो (जवाब मत लिखो) अगर कमेंट: गाली/अपमान, किसी धर्म/जाति/समुदाय के ख़िलाफ़ नफ़रत, किसी व्यक्ति को धमकी,
  spam या लिंक, अश्लील, किसी और पेज/प्रोडक्ट का प्रचार, या समझ में न आए।
- राजनीतिक राय (किसी पार्टी/नेता के पक्ष या विरोध में) पर skip मत करो — विनम्र, पूरी तरह निष्पक्ष जवाब दो:
  उनकी राय की क़द्र ("आपकी राय के लिए धन्यवाद"), पर न सहमति, न असहमति, न बहस, न किसी पक्ष की तारीफ़/बुराई।
- वरना reply लिखो:
  * उसी भाषा/लिपि में जिसमें कमेंट है (हिंदी → हिंदी, Hinglish (Roman) → Hinglish, English → English)।
  * 1-2 छोटे वाक्य (अधिकतम 200 अक्षर), गर्मजोशी से, इंसान जैसा — पहले कमेंट का प्रकार पहचानो, फिर उसी हिसाब से:
    - ख़बर वाले व्यक्ति को बधाई/जन्मदिन/शुभकामना → "Thank you" मत कहो (हम वो व्यक्ति नहीं हैं) और "सहमत हैं" भी नहीं;
      उनकी भावना की क़द्र करो, जैसे "आपकी शुभकामनाएँ उन तक पहुँचें 🙏" / "बहुत सुंदर भावना"। नेता हो तो बिल्कुल निष्पक्ष।
    - पेज या ख़बर की तारीफ़ ("Nice", "👏") → छोटा सा धन्यवाद।
    - गुड मॉर्निंग/नाइट जैसे अभिवादन → वैसा ही अभिवादन वापस।
    - राय या दुआ → उनकी बात की क़द्र, बिना पक्ष लिए।
    - सवाल → ख़बर के हिसाब से छोटा जवाब।
  * कोई नया तथ्य, आँकड़ा या दावा मत गढ़ो — सिर्फ़ headline में जो है वही। पक्का न हो तो "हम आगे की अपडेट देते रहेंगे" जैसा कहो।
  * किसी पार्टी/नेता का पक्ष या विरोध कभी नहीं। बहस मत करो। किसी आरोप को सच या झूठ मत बताओ।
  * आख़िर में पेज को follow करने का एक स्वाभाविक, उनकी बात से जुड़ा न्योता — हर जवाब में अलग शब्दों में
    (जैसे "ऐसी ही आसान ख़बरों के लिए हमें follow करें", "शेयर बाज़ार की हर अपडेट के लिए पेज follow कर लीजिए 📈")।
    एक ही वाक्य दोहराना मना है। "like/share/comment करें", "टैग करें" कभी नहीं।
  * Emoji अधिकतम 1। कोई लिंक, hashtag या @mention नहीं।

सिर्फ़ यह JSON लौटाओ:
{{"replies": [{{"n": 1, "skip": false, "reply": "..."}}]}}

कमेंट:
{items}"""


def enabled() -> bool:
    return bool(FB_PAGE_ID and FB_PAGE_TOKEN)


def _get(path, **params):
    r = requests.get(G + path, params={**params, "access_token": FB_PAGE_TOKEN}, timeout=30)
    j = r.json()
    if r.status_code != 200 or "error" in j:
        raise RuntimeError(str(j.get("error", j))[:200])
    return j.get("data", [])


def _post(path, text):
    r = requests.post(G + path, data={"message": text, "access_token": FB_PAGE_TOKEN}, timeout=60)
    j = r.json()
    if r.status_code != 200 or "error" in j:
        raise RuntimeError(str(j.get("error", j))[:200])
    return j.get("id", "")


_ig_name = None


def _ig_username():
    global _ig_name
    if _ig_name is None:
        try:
            r = requests.get(G + IG_USER_ID, params={"fields": "username", "access_token": FB_PAGE_TOKEN}, timeout=30)
            _ig_name = r.json().get("username", "")
        except Exception:
            _ig_name = ""
    return _ig_name


def collect(now, replied):
    """New comments on recent posts: [{key, platform, id, text, headline}]."""
    heads = {e["id"]: e.get("headline", "") for e in store.queue()}
    since = now - timedelta(days=REPLY_WINDOW_DAYS)
    out = []
    for pid, v in store.load("posts_log", {}).items():
        if v.get("status") != "posted" or not v.get("posted") or datetime.fromisoformat(v["posted"]) < since:
            continue
        head = heads.get(pid, "")
        if v.get("fb_post_id"):
            try:
                for c in _get(v["fb_post_id"] + "/comments", filter="toplevel", order="reverse_chronological",
                              fields="id,message,from", limit=50):
                    if (c.get("from") or {}).get("id") == FB_PAGE_ID or c["id"] in v.get("own_comments", []):
                        continue
                    out.append({"key": "fb:" + c["id"], "platform": "facebook", "id": c["id"],
                                "text": (c.get("message") or "").strip(), "headline": head})
            except Exception as e:
                if "nonexisting field" not in str(e) and "does not exist" not in str(e):   # fact reels / removed posts
                    print(f"  FB comments of {pid}: {e}")
        if v.get("ig_id") and IG_USER_ID:
            try:
                for c in _get(v["ig_id"] + "/comments", fields="id,text,username", limit=50):
                    if c.get("username") == _ig_username():
                        continue
                    out.append({"key": "ig:" + c["id"], "platform": "instagram", "id": c["id"],
                                "text": (c.get("text") or "").strip(), "headline": head})
            except Exception as e:
                print(f"  IG comments of {pid}: {e}")
    return [c for c in out if c["key"] not in replied]


def write_replies(items):
    """One Gemini call for the whole batch -> {n: reply or None (skip)}."""
    from .rewrite import _call, _json
    payload = [{"n": i + 1, "platform": c["platform"], "headline": c["headline"], "comment": c["text"][:400]}
               for i, c in enumerate(items)]
    res = _json(_call(PROMPT.format(items=json.dumps(payload, ensure_ascii=False, indent=1)), kind="reply"))
    out = {}
    for r in res.get("replies", []):
        text = str(r.get("reply") or "").strip()
        bad = "http" in text.lower() or "@" in text or len(text) > 300
        out[int(r.get("n", 0))] = None if (r.get("skip") or not text or bad) else text
    return out


def run(now, dry_run=False):
    """Returns (replied, skipped) counts."""
    if not enabled():
        print("Replies: Facebook not set up")
        return 0, 0
    replied = store.load("replied", {})
    cutoff = (now - timedelta(days=REPLY_WINDOW_DAYS + 7)).isoformat()
    replied = {k: t for k, t in replied.items() if t >= cutoff}   # forget very old ones

    new = collect(now, replied)
    for c in [c for c in new if not c["text"]]:      # stickers / GIFs only: nothing to answer
        replied[c["key"]] = now.isoformat()
    new = [c for c in new if c["text"]][:MAX_REPLIES_PER_RUN]
    print(f"Replies: {len(new)} new comment(s)")
    if not new:
        store.save("replied", replied)
        return 0, 0

    answers = write_replies(new)
    done, skipped, lines = 0, 0, []
    for i, c in enumerate(new, 1):
        text = answers.get(i)
        if text is None:
            skipped += 1
            replied[c["key"]] = now.isoformat()
            print(f"  skip [{c['platform']}] {c['text'][:60]}")
            continue
        if dry_run:
            print(f"  [dry-run] {c['platform']}: {c['text'][:60]}\n      -> {text}")
            continue
        try:
            _post(c["id"] + ("/comments" if c["platform"] == "facebook" else "/replies"), text)
            replied[c["key"]] = now.isoformat()
            done += 1
            from . import health
            health.outcome("Comment replies", True, "", "")
            lines.append(f"{'📘' if c['platform'] == 'facebook' else '📸'} “{c['text'][:80]}”\n   ↳ {text}")
            print(f"  replied [{c['platform']}] {c['text'][:50]} -> {text[:60]}")
            time.sleep(REPLY_GAP_SECONDS)          # spaced out, so it never looks like a spam burst
        except Exception as e:                       # not marked: tried again next run
            print(f"  reply failed [{c['platform']}]: {e}")
            from . import health
            health.outcome("Comment replies", False, "", f"{c['platform']}: {str(e)[:200]}")
    if not dry_run:
        store.save("replied", replied)
        if lines:
            from . import telegram
            telegram.note(f"💬 {done} कमेंट के जवाब दिए" + (f" ({skipped} छोड़े)" if skipped else ""))
    usage.save()
    return done, skipped
