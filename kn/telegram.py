"""Telegram approval bot: send previews with ✅/❌ buttons, then read your taps (polling, no server)."""

import json
from datetime import datetime

import requests

from . import store
from .config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, WORKER_URL, WORKER_API_SECRET


def enabled() -> bool:
    return bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)


def _api(method, **kw):
    r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}", timeout=60, **kw)
    r.raise_for_status()
    return r.json()["result"]


def send_text(text):
    if enabled():
        _api("sendMessage", data={"chat_id": TELEGRAM_CHAT_ID, "text": text})


def send_preview(entry):
    keyboard = {"inline_keyboard": [[
        {"text": "✅ Approve", "callback_data": f"a:{entry['id']}"},
        {"text": "❌ Reject", "callback_data": f"r:{entry['id']}"},
    ]]}
    caption = entry["caption"]
    if entry.get("flags"):  # news tips: verification verdict, visible only to you
        caption = "📨 आपकी भेजी ख़बर\n" + "\n".join(entry["flags"]) + "\n" + "─" * 12 + "\n\n" + caption
    if entry.get("warnings"):
        caption = "⚠️ जाँचें: " + "; ".join(entry["warnings"]) + "\n\n" + caption
    if len(caption) > 1000:  # Telegram photo caption limit is 1024
        caption = caption[:1000] + "…"
    with open(entry["image"], "rb") as f:
        msg = _api("sendPhoto", data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption,
                                      "reply_markup": json.dumps(keyboard)},
                   files={"photo": f})
    return msg["message_id"]


def _worker(method, path, **kw):
    r = requests.request(method, f"{WORKER_URL}{path}", timeout=30,
                         headers={"Authorization": f"Bearer {WORKER_API_SECRET}"}, **kw)
    r.raise_for_status()
    return r.json()


def worker_enabled() -> bool:
    return bool(WORKER_URL and WORKER_API_SECRET)


def notify_queued(entry):
    """Tell the Worker about a new preview so the bot can answer /pending, /next and questions."""
    if worker_enabled():
        created = int(datetime.fromisoformat(entry["created"]).timestamp() * 1000)
        _worker("POST", "/api/queued", json={"id": entry["id"], "headline": entry["headline"],
                                            "category": entry.get("category", ""), "created": created})


def notify_posted(item_id, headline=""):
    if worker_enabled():
        _worker("POST", "/api/posted", json={"id": item_id, "headline": headline})


def sync_approvals() -> int:
    """Apply your ✅/❌ taps to the queue. Returns number of changes."""
    if worker_enabled():
        decisions = _worker("GET", "/api/decisions")
        q = store.queue()
        changed = 0
        for e in q:
            d = decisions.get(e["id"])
            if d and e["status"] in ("pending", "approved", "rejected") and e["status"] != d:
                e["status"] = d
                changed += 1
        store.save_queue(q)
        return changed
    if not enabled():
        return 0
    state = store.load("state", {})
    updates = _api("getUpdates", data={"offset": state.get("tg_offset", 0), "timeout": 0,
                                       "allowed_updates": '["callback_query"]'})
    q = store.queue()
    by_id = {e["id"]: e for e in q}
    changed = 0
    for u in updates:
        state["tg_offset"] = u["update_id"] + 1
        cb = u.get("callback_query")
        if not cb or str(cb["from"]["id"]) != str(TELEGRAM_CHAT_ID):
            continue  # ignore anyone except you
        action, _, item_id = cb.get("data", "").partition(":")
        entry = by_id.get(item_id)
        note = "Not found"
        if entry and entry["status"] in ("pending", "approved", "rejected"):
            entry["status"] = "approved" if action == "a" else "rejected"
            note = "✅ Approved — will post at next slot" if action == "a" else "❌ Rejected"
            changed += 1
        elif entry:
            note = f"Already {entry['status']}"
        try:
            _api("answerCallbackQuery", data={"callback_query_id": cb["id"], "text": note})
            if entry:
                _api("editMessageReplyMarkup", data={
                    "chat_id": cb["message"]["chat"]["id"], "message_id": cb["message"]["message_id"],
                    "reply_markup": json.dumps({"inline_keyboard": [[{"text": note, "callback_data": "x"}]]})})
        except requests.HTTPError:
            pass  # old callbacks can't be answered; status is still saved
    store.save_queue(q)
    store.save("state", state)
    return changed
