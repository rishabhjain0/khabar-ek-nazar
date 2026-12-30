"""Daily "क्या आप जानते हैं?" facts (owner 2026-12-22).

Every morning the bot finds ~12 true, surprising, easy facts with Google Search (India + world, no country
comparisons), fact-checks them in a SEPARATE search call, drops anything already offered, and sends 8 to
Telegram with ✅ buttons. Your ✅ puts a fact in the fact line (data/facts.json). Twice a day, at random times
(run.py _fact_turn), the oldest fact in the line becomes a reel and is posted directly. Nothing is rendered for
facts you did not pick.

facts.json: [{id ("z…"), hook_hi, answer_hi, extra_hi, topic, category, source_name, source_url, claim_en,
              status offered|approved|posted|failed, offered, approved, posted}]
"""

import hashlib
import json
import random
import re
from datetime import datetime, timedelta

from . import store
from .config import GEMINI_API_KEY

MENU_SIZE = 8                 # owner: around 8 facts a day
POSTS_PER_DAY = 2             # owner: 2 fact reels a day — 31 Dec: at fixed times, Facebook's 18:30 and 19:30
MENU_FROM_HOUR = 8            # the menu comes with the first news run after 08:00
POST_TIMES = ["18:30", "19:30"]   # owner 2026-12-31 (was: random half-hours 09:30-21:30)
MIN_GAP_H = 1

FIND_PROMPT = """You curate "क्या आप जानते हैं?" facts for a Hindi Instagram/Facebook news page in India.
Use Google Search. Find {n} facts that are TRUE, SURPRISING (most people in India do not know them), and EASY to
understand in one line. Mix: India (records, railways, space/ISRO, nature, history, words, inventions, everyday
life) and the world (science, space, the human body, animals, nature, geography, history).
Rules: NO comparisons between countries. No politics, religion, caste, war or disasters. Nothing everybody already
knows (population, capitals, "Everest is the highest"). No myths, rumours or "viral" claims. Be precise: say
"helped confirm" rather than "first discovered" unless the source says first; name the exact thing ("one turn on
its own axis", not "one turn").
Each fact must come from a reliable source page (NASA, ISRO, WHO, UN, Britannica, National Geographic, Guinness,
Indian Railways, PIB, Smithsonian, a university or a major newspaper) — give its URL.
Do NOT repeat any of these already-used facts: {avoid}
Return ONLY JSON: {{"facts": [{{"hook_hi": "क्या आप जानते हैं …? (8-14 शब्द, सवाल)",
"answer_hi": "जवाब, 1 छोटा वाक्य, संख्या/नाम के साथ", "extra_hi": "1 छोटी बात जो इसे और दिलचस्प बनाए",
"topic": "India|World", "category": "space|body|nature|animals|history|railways|records|science|geography|words",
"source_name": "...", "source_url": "https://...", "claim_en": "the exact claim in English"}}]}}"""

VERIFY_PROMPT = """Fact-check each claim below with Google Search. For each: is it TRUE exactly as written (numbers
too)? Is it a myth or an oversimplification? Return ONLY JSON: {{"checks": [{{"i": index, "verdict": "true|false|unsure",
"note": "short reason", "better_source_url": "a reliable URL that confirms it, or empty"}}]}}
Claims: {claims}"""

WRITE_PROMPT = """तुम "ख़बर एक नज़र" के लिए एक "क्या आप जानते हैं?" वाली 20-25 सेकंड की reel लिख रहे हो।
फ़ैक्ट (सच, जाँचा हुआ — इसके बाहर कोई संख्या/दावा मत जोड़ो):
{fact}
JSON भरो:
- reel_format: "question"; reel_format_2: "plain"; hook_type: "question"
- reel_hook: ज़्यादा से ज़्यादा 6 शब्द, सवाल ("?"), जवाब मत बताओ (जैसे "दो राज्यों में बंटा स्टेशन?")
- headline: 25-55 अक्षर, जिज्ञासा जगाए; highlight: headline में से 1-3 शब्द, अक्षरशः
- points: ठीक 3 छोटे बिंदु (4-8 शब्द); description: 2 छोटे हिंदी वाक्य (। से) फिर 1 छोटा English वाक्य (. से)
- photo_topic: नीचे की सूची से एक key; photo_search: 1-4 ENGLISH शब्द (जगह/चीज़ का नाम, Wikimedia Commons के लिए)
- broll: 2-4 ENGLISH शब्द, stock video के लिए (जैसे "railway station train", "planet space stars")
- cta: {{"type": "follow" या "share", "say": "3-7 शब्द की आख़िरी बोली जाने वाली लाइन, इसी फ़ैक्ट के हिसाब से, जैसे
  'ऐसे और अनोखे फ़ैक्ट के लिए फ़ॉलो करें।'"}} (voice में call-to-action मत लिखो)
- visual_queries: 2-3 ठोस ENGLISH खोज-शब्द जो फ़ैक्ट की असली चीज़/जगह दिखाएँ (जैसे ["Venus planet", "Venus surface"],
  ["Hikkim post office", "Spiti valley"]) — धुंधले शब्द नहीं
- hashtags: ठीक 4 (# के साथ); first_comment: "📌" से शुरू, 1 छोटी बात + दर्शकों से 1 आसान सवाल
- value: {{"what": "", "who": "", "when_where": "", "number": "", "why": ""}} — फ़ैक्ट से (जो लागू न हो वो "")
- fact_tags: 2-3 स्क्रीन टैग, emoji + 1-4 शब्द, आख़िरी टैग स्रोत: "📚 {source}"
- voice: 30-38 शब्द, सबटाइटल के टुकड़ों के बीच " | ": ① "क्या आप जानते हैं …?" (hook वाला सवाल) ② तुरंत जवाब
  ③ 1-2 ठोस बातें (संख्या/नाम/जगह, फ़ैक्ट से) ④ एक लाइन क्यों ये ख़ास है। अंक शब्दों में, अंग्रेज़ी नाम देवनागरी में।
  "नमस्कार", "दोस्तों", follow/like की अपील नहीं (आख़िरी लाइन हम जोड़ते हैं)।
- voice_tone: "warm, curious and lively"; rank: 7; rank_why: 6-10 शब्द
केवल JSON:
{{"headline": "", "highlight": "", "points": [], "description": "", "photo_topic": "", "photo_search": "", "broll": "", "visual_queries": [], "cta": {{"type": "", "say": ""}},
"hashtags": [], "first_comment": "", "reel_format": "question", "reel_format_2": "plain", "hook_type": "question",
"hook_number": "", "reel_hook": "", "value": {{}}, "fact_tags": [], "voice": "", "voice_tone": "", "rank": 7, "rank_why": ""}}
photo_topic सूची:
{topics}"""


def _load():
    return store.load("facts", [])


def _save(facts):
    store.save("facts", facts)


def _state():
    return store.load("facts_state", {})


def _save_state(s):
    store.save("facts_state", s)


def _words(s):
    return {w for w in re.findall(r"[a-z0-9]+", str(s).lower()) if len(w) > 3}


def _same(a, b):
    """Two English claims about the same fact (word overlap)."""
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.6


def _grounded_json(prompt):
    """A Google-grounded call: searching many facts can take minutes, so a long timeout and one retry."""
    import time
    from .rewrite import _call, VALUE_MODEL
    for k in range(2):
        try:
            text = _call(prompt, grounding=True, json_mode=False, kind="facts", model=VALUE_MODEL, timeout=240)
            m = re.search(r"\{.*\}", text, re.S)
            return json.loads(m.group(0)) if m else {}
        except Exception as e:
            if k:
                raise
            print(f"  fact search slow/failed ({str(e)[:80]}) — trying once more")
            time.sleep(5)


def find(n_find=12, keep=MENU_SIZE):
    """New verified facts (not offered before): Google finds, a separate Google call checks; only 'true' stays."""
    if not GEMINI_API_KEY:
        return []
    old = _load()
    avoid = "; ".join(f["claim_en"] for f in old[-120:])[:6000] or "none"
    cand = _grounded_json(FIND_PROMPT.format(n=n_find, avoid=avoid)).get("facts", [])
    cand = [c for c in cand if c.get("claim_en") and c.get("hook_hi") and c.get("answer_hi")]
    cand = [c for c in cand if not any(_same(c["claim_en"], o["claim_en"]) for o in old)]
    if not cand:
        return []
    claims = json.dumps([{"i": i, "claim": c["claim_en"], "source": c.get("source_url", "")} for i, c in enumerate(cand)],
                        ensure_ascii=False)
    checks = {c.get("i"): c for c in _grounded_json(VERIFY_PROMPT.format(claims=claims)).get("checks", [])}
    out = []
    for i, c in enumerate(cand):
        ch = checks.get(i, {})
        if ch.get("verdict") != "true":
            print(f"  fact dropped ({ch.get('verdict', 'unchecked')}): {c['claim_en'][:80]}")
            continue
        if ch.get("better_source_url"):
            c["source_url2"] = ch["better_source_url"]
        c["id"] = "z" + hashlib.sha1(c["claim_en"].encode("utf-8")).hexdigest()[:11]   # "z…": never a news id
        out.append(c)
    random.shuffle(out)
    # a fair mix of India and world facts
    india = [c for c in out if c.get("topic") == "India"]
    world = [c for c in out if c.get("topic") != "India"]
    mixed = []
    while (india or world) and len(mixed) < keep:
        for lst in (india, world):
            if lst and len(mixed) < keep:
                mixed.append(lst.pop(0))
    return mixed


def offer(now, new):
    """Save the day's menu facts as 'offered'."""
    facts = _load()
    for c in new:
        c.update(status="offered", offered=now.isoformat())
        facts.append(c)
    _save(facts)


def apply_decisions(ids):
    """Your ✅ taps (from the Worker): offered -> approved (the fact line). Returns how many were new."""
    facts, n = _load(), 0
    for f in facts:
        if f["id"] in ids and f.get("status") == "offered":
            f.update(status="approved", approved=store.now_ist().isoformat())
            n += 1
    if n:
        _save(facts)
    return n


def line():
    """The fact line: approved and not yet posted, oldest pick first."""
    return sorted((f for f in _load() if f.get("status") == "approved"), key=lambda f: f.get("approved", ""))


def mark(fid, **fields):
    facts = _load()
    for f in facts:
        if f["id"] == fid:
            f.update(fields)
    _save(facts)


def times_for(day):
    """POSTS_PER_DAY random times (news-run times) for `day`, at least MIN_GAP_H apart; kept in facts_state."""
    s = _state()
    if s.get("times_day") == day and s.get("times"):
        return s["times"]
    rnd = random.Random(day + "facts")
    for _ in range(200):
        pick = sorted(rnd.sample(POST_TIMES, POSTS_PER_DAY))
        mins = [int(t[:2]) * 60 + int(t[3:]) for t in pick]
        if all(b - a >= MIN_GAP_H * 60 for a, b in zip(mins, mins[1:])):
            break
    s.update(times_day=day, times=pick, done=[])
    _save_state(s)
    return pick


def due(now):
    """True if a fact post time has passed today and fewer posts than times have been made."""
    day = now.strftime("%Y-%m-%d")
    times = times_for(day)
    s = _state()
    done = s.get("done", []) if s.get("times_day") == day else []
    passed = [t for t in times if now.strftime("%H:%M") >= t]
    return len(done) < len(passed)


def mark_done(now, fid):
    s = _state()
    s.setdefault("done", []).append(fid)
    _save_state(s)


MENU_ON = False   # owner 2026-12-31: no daily fact research — 98 verified facts are lined up (≈ 49 days)


def menu_due(now):
    if not MENU_ON and len(line()) >= 6:   # the menu comes back by itself only when the line is almost empty
        return False
    return now.hour >= MENU_FROM_HOUR and _state().get("menu_day") != now.strftime("%Y-%m-%d")


def menu_sent(now):
    s = _state()
    s["menu_day"] = now.strftime("%Y-%m-%d")
    _save_state(s)


def menu_text(new, waiting):
    from urllib.parse import urlparse
    lines = [f"📊 आज के फ़ैक्ट — जो पसंद हों उन पर ✅ दबाएँ (फ़ैक्ट लाइन में अभी {waiting})",
             "हर फ़ैक्ट Google से मिला और फिर अलग से जाँचा गया ✅", ""]
    for i, f in enumerate(new, 1):
        host = urlparse(f.get("source_url2") or f.get("source_url") or "").netloc.replace("www.", "")
        lines += [f"{i}. {'🇮🇳' if f.get('topic') == 'India' else '🌍'} {f['hook_hi']}", f"   👉 {f['answer_hi']}",
                  f"   📚 {f.get('source_name', '')} ({host})", ""]
    lines.append(f"चुने हुए फ़ैक्ट रोज़ {POSTS_PER_DAY} बार, अलग-अलग समय पर, अपने-आप reel बनकर पोस्ट होंगे।")
    return "\n".join(lines)[:4000]


def to_post(f):
    """Turn a fact into the normal post fields (headline, caption bits, hook, voice…) — then the usual checks."""
    from .rewrite import _json_call, check, value_check, FIX_PROMPT, VALUE_MODEL
    from .topics import prompt_list
    fact = {k: f.get(k) for k in ("hook_hi", "answer_hi", "extra_hi", "claim_en", "source_name", "source_url")}
    post = _json_call(WRITE_PROMPT.format(fact=json.dumps(fact, ensure_ascii=False), source=f.get("source_name", ""),
                                          topics=prompt_list()), model=VALUE_MODEL, kind="write")
    problems = check(post)
    if not [p for p in problems if "voice" in p]:
        problems += value_check(post, fact)
    if problems:
        fixed = _json_call(FIX_PROMPT.format(problems="\n".join(f"- {p}" for p in problems),
                                             previous=json.dumps(post, ensure_ascii=False),
                                             facts=json.dumps(fact, ensure_ascii=False))
                           + "\n\nphoto_topic सूची:\n" + prompt_list(), model=VALUE_MODEL)
        for k, v in post.items():
            fixed.setdefault(k, v)
        post = fixed
        problems = check(post)
    post.update(sensitive=False, _facts={}, _problems=problems, _calls=3, rank=7)
    return post


def item_for(f):
    cat = "india" if f.get("topic") == "India" else "science"
    return {"id": f["id"], "category": cat, "title": f["hook_hi"], "link": f.get("source_url2") or f.get("source_url", ""),
            "source": f.get("source_name", ""), "score": 20, "fact": True}
