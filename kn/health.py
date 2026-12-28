"""Health log + instant alerts (owner 2026-12-28).

Every posting result (store.log_post), every Gemini/API error (problem()) and every skipped slot is written to
data/events.json (14 days). Only SERIOUS things reach Telegram at once, at most once per 6 hours each:
  • a key stopped working (Facebook/Instagram token, Gemini key/credit, YouTube login) or a platform limit
  • the same platform failed 3 times in a row
  • nothing was posted for 3 hours in posting time (13:30-23:30)
The rest is in the daily/weekly reports (kn/report.py).
"""

import re
from datetime import datetime, timedelta

from . import store

CRITICAL = [
    (r"Error validating access token|session has been invalidated|has expired|OAuthException.{0,40}190", "fb_token",
     "Facebook/Instagram की चाबी (token) बंद हो गई — पोस्ट नहीं जा रहीं। नई चाबी बनानी होगी (Claude से कहें)।"),
    (r"prepayment credits are depleted|exceeded your current quota|billing", "gemini_credit",
     "Gemini का क्रेडिट/कोटा ख़त्म — नई reels नहीं बन रहीं। AI Studio में टॉप-अप करें।"),
    (r"API key not valid|API_KEY_INVALID|PERMISSION_DENIED", "gemini_key", "Gemini की API key काम नहीं कर रही।"),
    (r"invalid_grant|Token has been expired or revoked", "yt_token", "YouTube की login चाबी बंद हो गई — दोबारा login चाहिए।"),
    (r"exceeded the number of videos", "yt_limit", "YouTube ने आज की upload सीमा लगा दी — बाक़ी Shorts कल जाएँगे।"),
]
ALERT_EVERY_H = 6
FAIL_STREAK = 3


def _now():
    return store.now_ist()


def record(kind, platform="", ok=True, detail="", sid=""):
    """One event: kind = post / error / skip / quality / alert …"""
    try:
        ev = store.load("events", {})
        day = _now().strftime("%Y-%m-%d")
        ev.setdefault(day, []).append({"t": _now().strftime("%H:%M"), "kind": kind, "platform": platform, "ok": bool(ok),
                                       "detail": str(detail)[:200], "id": sid})
        cutoff = (_now() - timedelta(days=14)).strftime("%Y-%m-%d")
        store.save("events", {d: v[-400:] for d, v in ev.items() if d >= cutoff})
    except Exception as e:
        print(f"    health log not written: {e}")


def alert(key, text):
    """Telegram at once — at most once per ALERT_EVERY_H hours for the same problem."""
    st = store.load("health_state", {})
    last = st.get("alerted", {}).get(key, "")
    if last and _now() - datetime.fromisoformat(last) < timedelta(hours=ALERT_EVERY_H):
        return
    st.setdefault("alerted", {})[key] = _now().isoformat()
    store.save("health_state", st)
    record("alert", "", False, text)
    try:
        from . import telegram
        telegram.send_text("🚨 " + text)
    except Exception as e:
        print(f"    alert not sent: {e}")


def problem(text, platform="", sid=""):
    """An error message from anywhere: logged; a known serious one (keys, credit, limits) alerts at once."""
    text = str(text)
    record("error", platform, False, text, sid)
    for pat, key, msg in CRITICAL:
        if re.search(pat, text, re.I):
            alert(key, msg + (f"\n({platform})" if platform else ""))
            return key
    return None


def outcome(platform, ok, sid="", detail=""):
    """A post attempt on one platform. 3 failures in a row on the same platform -> alert."""
    record("post", platform, ok, detail, sid)
    st = store.load("health_state", {})
    fails = st.setdefault("fails", {})
    fails[platform] = 0 if ok else fails.get(platform, 0) + 1
    store.save("health_state", st)
    if not ok:
        problem(detail, platform, sid)
        if fails[platform] >= FAIL_STREAK:
            alert(f"streak_{platform}", f"{platform} पर लगातार {fails[platform]} पोस्ट फ़ेल हुईं। आख़िरी गड़बड़ी: {str(detail)[:150]}")


def from_log(item_id, fields):
    """Called by store.log_post: turns a posting result into health events."""
    if "fb_post_id" in fields:
        outcome("Facebook", True, item_id)
    if fields.get("ig_id"):
        outcome("Instagram", True, item_id)
    if fields.get("yt_id"):
        outcome("YouTube", True, item_id)
    if fields.get("ig_error"):
        outcome("Instagram", False, item_id, fields["ig_error"])
    if fields.get("yt_error"):
        outcome("YouTube", False, item_id, fields["yt_error"])
    if fields.get("status") == "failed":
        outcome("Facebook" if not fields.get("ig_only") else "Instagram", False, item_id, fields.get("error", ""))


def quiet_check(now=None):
    """Nothing posted for 3 hours in posting time (13:30-23:30) -> alert once a day."""
    now = now or _now()
    if not (13 * 60 + 30 <= now.hour * 60 + now.minute <= 23 * 60 + 30):
        return
    log = store.load("posts_log", {})
    last = max((v.get("posted") or "" for v in log.values() if v.get("status") == "posted"), default="")
    if last and now - datetime.fromisoformat(last) > timedelta(hours=3):
        alert(f"quiet_{now.strftime('%Y-%m-%d')}", f"3 घंटे से कोई पोस्ट नहीं गई (आख़िरी {last[11:16]} बजे)। "
                                                  "लाइन खाली है या कुछ अटका है — डैशबोर्ड देखें।")


def day_counts(day):
    """For the reports: posts ok/failed per platform and the errors of one day."""
    ev = store.load("events", {}).get(day, [])
    out = {}
    for e in ev:
        if e["kind"] == "post":
            p = out.setdefault(e["platform"], {"ok": 0, "fail": 0})
            p["ok" if e["ok"] else "fail"] += 1
    errors = [e for e in ev if e["kind"] in ("error", "alert")]
    return out, errors
