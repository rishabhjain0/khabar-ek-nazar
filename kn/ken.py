"""Ken — the helper you call by name in the Telegram group (owner 2026-12-23).

The Worker (worker/src/index.js) talks with you: it understands what you want, asks when something is unclear,
suggests, and — once you press ✅ under its plan — leaves a request {kind: "ken", story, plan, reply_to} in the same
queue as news tips. run.py (_ken_job) then rebuilds that story with this file's help and replies in the thread.

plan = {"summary": what will change (shown to you), "text": what to change in the words ("" = keep the words),
        "recheck": re-run the Google fact check, "new_pictures": use other pictures than last time,
        "instagram": [usernames to take pictures from], "photo_file": a Telegram photo you sent,
        "template": "A" / "C" / ""}
Nothing is ever posted by Ken: the new version is a normal preview that waits for ✅.
"""

import json

from .config import SMART_MODEL

EDITABLE = ("headline", "highlight", "reel_hook", "voice", "voice_tone", "description", "points", "fact_tags",
            "visual_queries", "instagram", "first_comment", "location", "value", "photo_person", "photo_search", "broll")

EDIT_PROMPT = """तुम "ख़बर एक नज़र" (हिंदी न्यूज़ पेज) की एक reel की स्क्रिप्ट बदल रहे हो। मालिक ने यह बदलाव माँगा है:

बदलाव: {change}

नियम:
- सिर्फ़ वही बदलो जो माँगा गया है; बाक़ी सब बिल्कुल वैसा ही रहे (वही JSON keys)।
- तथ्य सिर्फ़ नीचे दिए FACTS से — कोई नया नंबर, नाम या दावा मत गढ़ो। अगर बदलाव FACTS से उल्टा हो तो वह हिस्सा मत बदलो।
- voice = एंकर की बोली जाने वाली स्क्रिप्ट, आसान हिंदी, वाक्यांश "|" से अलग, कुल ~20 सेकंड (ज़्यादा से ज़्यादा ~55 शब्द),
  पहला वाक्यांश hook; अंत में call-to-action मत लिखो (वह अपने-आप जुड़ता है)।
- headline 20-62 अक्षर; reel_hook छोटा और तेज़।

FACTS: {facts}

अभी की JSON: {post}

केवल पूरी JSON लौटाओ (वही keys)।"""


def edit_post(post: dict, change: str) -> dict:
    """One Gemini call that changes only what was asked; then the usual checks (one fix call if they fail)."""
    from .rewrite import _json_call, check, FIX_PROMPT
    facts = {k: v for k, v in (post.get("_facts") or {}).items() if not k.startswith("_")}
    cur = {k: post[k] for k in EDITABLE if k in post}
    new = _json_call(EDIT_PROMPT.format(change=change, facts=json.dumps(facts, ensure_ascii=False),
                                        post=json.dumps(cur, ensure_ascii=False)), model=SMART_MODEL, kind="write")
    out = {**post, **{k: v for k, v in new.items() if k in EDITABLE}}
    problems = check(out)
    if problems:
        fixed = _json_call(FIX_PROMPT.format(problems="\n".join(f"- {p}" for p in problems),
                                             previous=json.dumps({k: out[k] for k in EDITABLE if k in out}, ensure_ascii=False),
                                             facts=json.dumps(facts, ensure_ascii=False)), model=SMART_MODEL, kind="write")
        out = {**out, **{k: v for k, v in fixed.items() if k in EDITABLE}}
        problems = check(out)
    out["_problems"] = problems
    return out


def changed_lines(old: dict, new: dict) -> list[str]:
    """A short 'what changed' list for the reply in Telegram."""
    out = []
    for k, label in (("headline", "हेडलाइन"), ("reel_hook", "हुक"), ("voice", "स्क्रिप्ट")):
        a, b = str(old.get(k) or "").strip(), str(new.get(k) or "").strip()
        if a != b and b:
            out.append(f"• {label}: {' '.join(b.replace('|', ' ').split())[:160]}")
    return out
