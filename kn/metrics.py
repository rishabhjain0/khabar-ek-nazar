"""Performance tracker (owner 2026-12-28): the numbers of every posted reel on every platform, saved at about
1 day, 3 days and 7 days, next to everything we know about the reel (topic, hook, voice, length, pictures, hour…).

data/metrics.json = {story id: {"attrs": {...}, "Facebook": {"d1": {...}, "d3": ..., "d7": ..., "now": ...}, ...}}
Read-only on every platform. Run once a day (run.py insights).
"""

import os
from datetime import datetime, timedelta

import requests

from . import store

G = "https://graph.facebook.com/v21.0/"
SNAPS = (("d1", 1), ("d3", 3), ("d7", 7))
KEEP_DAYS = 45


def _get(path, token, **params):
    try:
        return requests.get(G + path, params={**params, "access_token": token}, timeout=20).json()
    except Exception as e:
        return {"error": {"message": str(e)}}


def _metric(path, name, token):
    j = _get(path, token, metric=name)
    try:
        d = j["data"][0]
        return d["values"][0]["value"] if "values" in d else d.get("value")
    except Exception:
        return None


def fb_numbers(post_id, token):
    vid = str(post_id).split("_")[-1]
    out = {"views": _metric(f"{vid}/video_insights", "fb_reels_total_plays", token),
           "reach": _metric(f"{vid}/video_insights", "post_impressions_unique", token),
           "avg_watch_s": (_metric(f"{vid}/video_insights", "post_video_avg_time_watched", token) or 0) / 1000,
           "follows": _metric(f"{vid}/video_insights", "post_video_followers", token)}
    j = _get(post_id, token, fields="reactions.summary(true).limit(0),comments.summary(true).limit(0),shares")
    out["likes"] = ((j.get("reactions") or {}).get("summary") or {}).get("total_count")
    out["comments"] = ((j.get("comments") or {}).get("summary") or {}).get("total_count")
    out["shares"] = (j.get("shares") or {}).get("count", 0)
    return out


def ig_numbers(media_id, token):
    out = {}
    j = _get(f"{media_id}/insights", token, metric="views,reach,saved,shares,total_interactions,ig_reels_avg_watch_time")
    for d in j.get("data", []) if isinstance(j, dict) else []:
        out[d["name"]] = d["values"][0]["value"]
    if "ig_reels_avg_watch_time" in out:
        out["avg_watch_s"] = (out.pop("ig_reels_avg_watch_time") or 0) / 1000
    skip = _get(f"{media_id}/insights", token, metric="reels_skip_rate")   # newer metric: may not exist for us
    try:
        out["skip_rate"] = skip["data"][0]["values"][0]["value"]
    except Exception:
        pass
    m = _get(media_id, token, fields="like_count,comments_count")
    out["likes"], out["comments"] = m.get("like_count"), m.get("comments_count")
    return out


def yt_numbers(ids):
    """{video id: {...}} — Data API views/likes/comments + Analytics stayed % / watched % / subscribers."""
    from . import youtube
    out = {}
    if not ids:
        return out
    try:
        H = {"Authorization": f"Bearer {youtube._token()}"}
    except Exception as e:
        print(f"  YouTube numbers skipped: {e}")
        return out
    ids = list(ids)
    for k in range(0, len(ids), 50):
        r = requests.get("https://www.googleapis.com/youtube/v3/videos", headers=H, timeout=30,
                         params={"part": "statistics", "id": ",".join(ids[k:k + 50])}).json()
        for v in r.get("items", []):
            s = v.get("statistics", {})
            out[v["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                            "comments": int(s.get("commentCount", 0))}
    start = (store.now_ist() - timedelta(days=40)).strftime("%Y-%m-%d")
    r = requests.get("https://youtubeanalytics.googleapis.com/v2/reports", headers=H, timeout=60, params={
        "ids": "channel==MINE", "startDate": start, "endDate": store.now_ist().strftime("%Y-%m-%d"), "dimensions": "video",
        "metrics": "views,engagedViews,averageViewPercentage,subscribersGained", "maxResults": 200, "sort": "-views"}).json()
    if "error" in r:   # no Analytics permission in this login: views only (tools/youtube_login.py adds it)
        print(f"  YouTube Analytics: {r['error'].get('message', '')[:100]}")
    for row in r.get("rows", []):
        vid, views, engaged, pct, subs = row
        if vid in out:
            out[vid].update(stayed_pct=round(engaged / views * 100, 1) if views else None, watched_pct=round(pct, 1),
                            subs=subs)
    return out


def attrs(e, logged):
    posted = str(logged.get("posted") or e.get("posted") or "")
    media = e.get("media") or []
    return {"headline": e.get("headline", "")[:90], "category": e.get("category"), "posted": posted[:16],
            "hour": int(posted[11:13]) if len(posted) >= 13 else None, "hook_style": e.get("hook_style", ""),
            "hook": str(e.get("reel_hook") or "")[:60], "style": e.get("reel_style", ""), "voice": e.get("voice_name", ""),
            "secs": e.get("reel_secs"), "cta": e.get("end_cta", ""), "shots": 1 + sum(1 for m in media if m.get("role") == "extra shot"),
            "real_pics": any(m.get("source") and "pixabay" not in str(m.get("source")).lower() for m in media),
            "ig_auto": bool(e.get("ig_auto")), "breaking": bool(e.get("breaking")), "auto": bool(e.get("auto")),
            "fact": str(e.get("id", "")).startswith("z"), "quality": (e.get("quality") or {}).get("score"),
            "celeb": bool(e.get("celeb_post")), "vt": (e.get("viewer_test") or {}).get("total")}


def collect(now=None, ads=None):
    """One pass: every reel posted in the last 8 days gets its numbers (and its d1/d3/d7 snapshot when due)."""
    now = now or store.now_ist()
    token = os.environ.get("FB_PAGE_TOKEN", "")
    log = store.load("posts_log", {})
    q = {e["id"]: e for e in store.load("queue", [])}
    m = store.load("metrics", {})
    recent = []
    for sid, v in log.items():
        if v.get("status") != "posted" or not v.get("posted"):
            continue
        try:
            age = (now - datetime.fromisoformat(v["posted"])).total_seconds() / 86400
        except ValueError:
            continue
        if age <= 8:
            recent.append((sid, v, age))
    yt = yt_numbers({v["yt_id"] for _, v, _ in recent if v.get("yt_id")})

    def fetch_all(row):   # one reel, all platforms (8 reels at a time: ~1-2 minutes for a week of reels)
        sid, v, age = row
        got = {}
        for plat, key, fetch in (("Facebook", "fb_post_id", lambda x: fb_numbers(x, token)),
                                 ("Instagram", "ig_id", lambda x: ig_numbers(x, token)),
                                 ("YouTube", "yt_id", lambda x: yt.get(x))):
            pid = v.get(key)
            if not pid or (plat != "YouTube" and not token):
                continue
            try:
                nums = fetch(pid)
            except Exception as e:
                print(f"  {plat} numbers failed for {sid}: {str(e)[:80]}")
                continue
            if nums:
                got[plat] = nums
        return row, got

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(fetch_all, recent))
    for (sid, v, age), got in results:
        rec = m.setdefault(sid, {})
        rec["attrs"] = {**attrs(q.get(sid, {"id": sid}), v), "ad": sid in (ads or set()) or rec.get("attrs", {}).get("ad", False)}
        for plat, nums in got.items():
            p = rec.setdefault(plat, {})
            p["now"] = {**nums, "age_d": round(age, 2)}
            for label, days in SNAPS:
                if age >= days and label not in p:
                    p[label] = {**nums, "age_d": round(age, 2)}
    cutoff = (now - timedelta(days=KEEP_DAYS)).isoformat()
    store.save("metrics", {k: r for k, r in m.items() if (r.get("attrs") or {}).get("posted", "9") >= cutoff[:16]})
    print(f"metrics: {len(recent)} recent reels updated")
    return m
