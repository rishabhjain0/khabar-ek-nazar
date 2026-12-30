"""Our own Gemini cost log — counts tokens and Google searches from every call this page makes.

The Gemini key is shared with other apps, so Google's billing page can't tell what THIS page costs. Every
Gemini response carries usageMetadata (exact token counts); we add them up here, per day and per kind of work,
save them in data/gemini_usage.json and send the day's totals to the Worker so /cost in Telegram can show them.

Prices live in config.py (GEMINI_PRICE_*); update them there if Google changes pricing or you switch model.
"""

from . import store
from .config import (GEMINI_PRICE_IN, GEMINI_PRICE_OUT, SEARCH_PRICE, USD_INR)

KINDS = ("research", "write", "photo_check", "tip_read", "quiz", "reply", "voice", "facts", "check")
_day: dict = {}          # this run's totals, merged into the file by save()
_item = {"usd": 0.0}     # cost of the story being worked on right now
CACHED_SHARE = 0.10      # cached input tokens cost about a tenth (Google's implicit caching, Gemini 3 family)


def _blank():
    return {"calls": 0, "in": 0, "out": 0, "searches": 0, "usd": 0.0}


def add(kind: str, resp: dict, searches: int = 0, price=None):
    """Record one Gemini response (the parsed JSON). Never raises."""
    try:
        u = resp.get("usageMetadata") or {}
        tin = u.get("promptTokenCount", 0) + u.get("toolUsePromptTokenCount", 0)   # search results are input too
        tout = u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)    # thinking is billed as output
        p_in, p_out = price or (GEMINI_PRICE_IN, GEMINI_PRICE_OUT)
        # owner 2026-12-31: Gemini's automatic cache — repeated prompt beginnings are billed at ~10% (our estimate)
        cached = min(tin, u.get("cachedContentTokenCount", 0))
        thoughts = u.get("thoughtsTokenCount", 0)
        usd = (tin - cached) * p_in + cached * p_in * CACHED_SHARE + tout * p_out
        k = _day.setdefault(kind, _blank())
        k["calls"] += 1
        k["in"] += tin
        k["out"] += tout
        k["cached"] = k.get("cached", 0) + cached
        k["thoughts"] = k.get("thoughts", 0) + thoughts
        k["searches"] += searches
        k["usd"] += usd
        _item["usd"] += usd
    except Exception as e:
        print(f"    usage not recorded: {e}")


def start_item():
    _item["usd"] = 0.0


def item_cost() -> float:
    return round(_item["usd"], 6)


def count(name: str, n: int = 1, usd: float = 0.0):
    """Counters next to the costs: previews made, stories skipped (and what they cost)."""
    c = _day.setdefault("_" + name, {"n": 0, "usd": 0.0})
    c["n"] += n
    c["usd"] += usd


def save():
    """Merge this run into data/gemini_usage.json and send today's totals to the Worker."""
    if not _day:
        return
    day = store.now_ist().strftime("%Y-%m-%d")
    log = store.load("gemini_usage", {})
    today = log.setdefault(day, {})
    for k, v in _day.items():
        t = today.setdefault(k, {key: 0 for key in v})
        for key, val in v.items():
            t[key] = round(t.get(key, 0) + val, 6)
    store.save("gemini_usage", dict(sorted(log.items())[-400:]))
    _day.clear()
    posted = {}
    for v in store.load("posts_log", {}).values():   # real Facebook posts per day, for "cost per post"
        if v.get("status") == "posted" and v.get("posted"):
            d = v["posted"][:10]
            posted[d] = posted.get(d, 0) + 1
    try:
        from . import telegram
        telegram.send_usage(day, today, dict(sorted(posted.items())[-70:]))
    except Exception as e:
        print(f"    usage not sent to Worker: {e}")


def summary_usd(day_data: dict) -> float:
    return sum(v.get("usd", 0) for k, v in day_data.items() if not k.startswith("_"))


__all__ = ["add", "start_item", "item_cost", "count", "save", "KINDS", "SEARCH_PRICE", "USD_INR"]
