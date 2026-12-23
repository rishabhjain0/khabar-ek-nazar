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


def send_text(text, silent=False, reply_to=None):
    if enabled():
        return _api("sendMessage", data={"chat_id": TELEGRAM_CHAT_ID, "text": text,
                                         **({"reply_to_message_id": reply_to, "allow_sending_without_reply": "true"} if reply_to else {}),
                                         "disable_notification": "true" if silent else "false"})


def delete_message(message_id):
    try:
        _api("deleteMessage", data={"chat_id": TELEGRAM_CHAT_ID, "message_id": message_id})
    except Exception:
        pass   # already gone / older than 48h


def send_media(path, caption, video=False, silent=True):
    with open(path, "rb") as f:
        return _api("sendVideo" if video else "sendPhoto",
                    data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000],
                          "disable_notification": "true" if silent else "false"},
                    files={"video" if video else "photo": f})


def refresh_dashboard(repost=False):
    """The pinned 📊 message (drawn by the Worker) — update it after things change."""
    if worker_enabled():
        try:
            _worker("POST", "/api/dashboard", json={"repost": repost})
        except Exception as e:
            print(f"    dashboard not refreshed: {e}")


def send_preview(entry, note="", buttons=None, silent=False, reply_to=None):
    """note = a line on top (e.g. the auto-fill countdown); buttons = rows of (text, action) instead of the usual 4."""
    keyboard = {"inline_keyboard": [[{"text": tx, "callback_data": f"{act}:{entry['id']}"} for tx, act in row]
                                    for row in buttons]} if buttons else {"inline_keyboard": [[
        {"text": "✅ Approve", "callback_data": f"a:{entry['id']}"},
        {"text": "❌ हटाओ", "callback_data": f"r:{entry['id']}"},
    ], [
        {"text": "⏫ पहले", "callback_data": f"u:{entry['id']}"},
        {"text": "🚀 अभी", "callback_data": f"p:{entry['id']}"},
    ]]}
    caption = entry["caption"]
    if entry.get("format") == "reel" and entry.get("voice_text"):   # owner 2026-12-21: short preview
        caption = f"{entry['headline']}\n\n🗣 " + " ".join(str(entry["voice_text"]).replace("|", " ").split())
    if entry.get("flags"):  # tips: verification verdict; news: politics note — visible only to you
        caption = ("📨 आपकी भेजी ख़बर\n" if str(entry["id"]).startswith("t") else "") + "\n".join(entry["flags"]) + "\n" + "─" * 12 + "\n\n" + caption
    if entry.get("warnings"):
        caption = "⚠️ जाँचें: " + "; ".join(entry["warnings"]) + "\n\n" + caption
    if entry.get("rank"):   # Gemini's 1-10: how much this story stops people (the best go to YouTube)
        caption = f"🔥 {entry['rank']}/10" + (f" — {entry['rank_why']}" if entry.get("rank_why") else "") + "\n" + caption
    if entry.get("format") == "reel":
        caption = "🎬 REEL\n" + caption
    if note:
        caption = note + "\n" + "─" * 12 + "\n" + caption
    if len(caption) > 1000:  # Telegram photo caption limit is 1024
        caption = caption[:1000] + "…"
    if entry.get("format") == "reel":
        with open(entry["video"], "rb") as f:
            msg = _api("sendVideo", data={"chat_id": TELEGRAM_CHAT_ID, **({"reply_to_message_id": reply_to, "allow_sending_without_reply": "true"} if reply_to else {}), "caption": caption, "supports_streaming": "true",
                                          "width": 1080, "height": 1920, "reply_markup": json.dumps(keyboard),
                                          "disable_notification": "true" if silent else "false"},
                       files={"video": f})
        entry["tg_file"] = msg["video"]["file_id"]
        store_yt_copy(entry)
    else:
        with open(entry["image"], "rb") as f:
            msg = _api("sendPhoto", data={"chat_id": TELEGRAM_CHAT_ID, **({"reply_to_message_id": reply_to, "allow_sending_without_reply": "true"} if reply_to else {}), "caption": caption,
                                          "reply_markup": json.dumps(keyboard),
                                          "disable_notification": "true" if silent else "false"},
                       files={"photo": f})
        entry["tg_file"] = msg["photo"][-1]["file_id"]   # largest size; the post job downloads it from here
    register_preview(entry, msg["message_id"])
    return msg["message_id"]


def register_preview(entry, message_id):
    """Owner 2026-12-23: tell the Worker which story this preview is, and what it is made of — Ken (the helper you
    call by name in the group) answers about it and changes it when you reply to the preview."""
    if not worker_enabled():
        return
    ctx = {"id": entry["id"], "headline": entry.get("headline", ""), "category": entry.get("category", ""),
           "status": entry.get("status", ""), "voice": " ".join(str(entry.get("voice_text") or "").replace("|", " ").split()),
           "style": {"clean_full": "A (full-screen)", "clean_glass": "C (glass panel)"}.get(entry.get("reel_style", ""), entry.get("reel_style", "")),
           "pictures": [f"{m.get('role', 'main')}: {m.get('type', '')} from {m.get('source', '')}" for m in entry.get("media", [])][:8],
           "rank": entry.get("rank"), "rank_why": entry.get("rank_why", ""), "warnings": entry.get("warnings", [])[:4],
           "flags": entry.get("flags", [])[:3], "end_cta": entry.get("end_cta", ""), "source": entry.get("source_link", "")}
    try:
        _worker("POST", "/api/kenctx", json={"msg": message_id, "ctx": ctx})
    except Exception as e:
        print(f"    Ken context not sent: {str(e)[:80]}")


def store_yt_copy(entry):
    """YouTube's "A" copy of a reel (owner 2026-12-20): stored in Telegram for the later YouTube job (output/ is not in
    git), the message deleted at once so the chat stays clean. On failure YouTube gets the main reel."""
    if not entry.get("video_yt") or entry.get("tg_file_yt"):
        return
    try:
        with open(entry["video_yt"], "rb") as f:
            m = _api("sendVideo", data={"chat_id": TELEGRAM_CHAT_ID, "disable_notification": "true",
                                        "caption": "YouTube copy"}, files={"video": f})
        entry["tg_file_yt"] = m["video"]["file_id"]
        _api("deleteMessage", data={"chat_id": TELEGRAM_CHAT_ID, "message_id": m["message_id"]})
    except Exception as e:
        print(f"  YouTube copy not stored in Telegram: {e}")


def download(file_id, dest):
    """Files live in Telegram, not in git: the post job fetches the image/reel it is about to post."""
    info = _api("getFile", data={"file_id": file_id})
    r = requests.get(f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{info['file_path']}", timeout=120)
    r.raise_for_status()
    from pathlib import Path
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    Path(dest).write_bytes(r.content)
    return dest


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
                                            "category": entry.get("category", ""), "created": created,
                                            "score": entry.get("score") or (25 if entry.get("tip") else 10)})


def send_usage(day, totals, posted_by_day):
    """Our own Gemini cost totals for one day + Facebook posts per day -> Worker (for /cost). Idempotent."""
    if worker_enabled():
        _worker("POST", "/api/usage", json={"day": day, "totals": totals, "posted_by_day": posted_by_day})


def notify_posted(item_id, headline="", status="posted", fb=True):
    """status: posted | failed | expired; fb=False: posted on Instagram only (not counted in Facebook's daily 8)"""
    if worker_enabled():
        _worker("POST", "/api/posted", json={"id": item_id, "headline": headline, "status": status, "fb": fb})


def note(text):
    """An info line for the pinned dashboard (owner 2026-12-21: no separate messages for things that need no action).
    Without the Worker it falls back to a silent message."""
    try:
        if worker_enabled():
            _worker("POST", "/api/note", json={"text": text})
            return
    except Exception as e:
        print(f"  dashboard note failed: {e}")
    if enabled():
        send_text(text, silent=True)


def send_fact_menu(text, facts):
    """The daily fact menu: numbered facts + one ✅n button per fact (the Worker remembers your taps)."""
    if not enabled():
        return None
    btns = [{"text": f"✅{i}", "callback_data": f"fa:{f['id']}"} for i, f in enumerate(facts, 1)]
    rows = [btns[i:i + 4] for i in range(0, len(btns), 4)]
    return _api("sendMessage", data={"chat_id": TELEGRAM_CHAT_ID, "text": text, "disable_web_page_preview": "true",
                                     "reply_markup": json.dumps({"inline_keyboard": rows})})


def fact_decisions() -> set:
    """Facts you tapped ✅ on (ids)."""
    if worker_enabled():
        try:
            return set(_worker("GET", "/api/factdecs").get("ids", []))
        except Exception as e:
            print(f"  fact decisions not read: {e}")
    return set()


def fact_done(ids):
    if worker_enabled() and ids:
        try:
            _worker("POST", "/api/factdone", json={"ids": sorted(ids)})
        except Exception as e:
            print(f"  fact decisions not cleared: {e}")


def clear_preview(entry):
    """The preview has done its job (posted / stale): remove it from the chat. The bot keeps the record; the
    Telegram file id stays usable for the YouTube upload."""
    if enabled() and entry.get("tg_msg"):
        delete_message(entry["tg_msg"])


def mark_preview(entry, text, links=None, actions=None):
    """Replace the buttons under a preview with a final label (e.g. posted on Facebook), plus optional
    link buttons [(label, url)] — e.g. open the YouTube Short in Studio — and one row of bot buttons
    [(label, callback_data)] — e.g. post an expired item anyway."""
    if not (enabled() and entry.get("tg_msg")):
        return
    rows = [[{"text": text, "callback_data": "x"}]] + [[{"text": t, "url": u}] for t, u in (links or [])]
    if actions:
        rows.append([{"text": t, "callback_data": d} for t, d in actions])
    try:
        _api("editMessageReplyMarkup", data={
            "chat_id": TELEGRAM_CHAT_ID, "message_id": entry["tg_msg"],
            "reply_markup": json.dumps({"inline_keyboard": rows})})
    except requests.HTTPError:
        pass


def sync_approvals(q) -> set:
    """Apply your ✅/❌/🚀 taps to the queue (in memory). Returns ids you asked to post now."""
    if worker_enabled():
        data = _worker("GET", "/api/decisions", params={"full": "1"})
        for e in q:
            if data["posted"].get(e["id"]) == "posted":
                e["status"] = "posted"
                continue
            d = data["decisions"].get(e["id"])
            if d and e["status"] in ("pending", "approved", "rejected", "failed", "expired"):
                e["status"] = d["decision"]
                e["_pri"] = d.get("pri") or 0   # ⏫ "post first" tap time (latest first)
                e["_fb_force"] = bool(d.get("fb"))   # "📘 Facebook + Instagram" past the daily limit
        return {k for k, d in data["decisions"].items() if d.get("now") and d["decision"] == "approved"}
    if not enabled():
        return set()
    # no Worker: read taps with getUpdates (only when the post job runs)
    state = store.load("state", {})
    updates = _api("getUpdates", data={"offset": state.get("tg_offset", 0), "timeout": 0,
                                       "allowed_updates": '["callback_query"]'})
    by_id = {e["id"]: e for e in q}
    now_ids = set()
    for u in updates:
        state["tg_offset"] = u["update_id"] + 1
        cb = u.get("callback_query")
        if not cb or str(cb["from"]["id"]) != str(TELEGRAM_CHAT_ID):
            continue  # ignore anyone except you
        action, _, item_id = cb.get("data", "").partition(":")
        entry = by_id.get(item_id)
        if entry and entry["status"] in ("pending", "approved", "rejected"):
            entry["status"] = "rejected" if action == "r" else "approved"
            if action == "p":
                now_ids.add(item_id)
    store.save("state", state)
    return now_ids
