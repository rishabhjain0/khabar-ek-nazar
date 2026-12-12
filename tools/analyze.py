"""Performance report for all 3 platforms (Facebook, Instagram, YouTube): pulls live numbers for every posted item in
data/posts_log.json, joins them with the queue (headline, category, format...), saves data/analysis.json and prints
summaries. Read-only: nothing is posted or changed on any platform.
usage: python tools/analyze.py"""
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kn import youtube  # noqa: E402
from kn.config import CATEGORIES, FB_PAGE_ID, FB_PAGE_TOKEN  # noqa: E402

G = "https://graph.facebook.com/v21.0/"
IG_USER_ID = __import__("os").environ.get("IG_USER_ID", "")


def get(path, **params):
    params["access_token"] = FB_PAGE_TOKEN
    try:
        return requests.get(G + path, params=params, timeout=30).json()
    except Exception as e:
        return {"error": {"message": str(e)}}


def metric(path, name, **extra):
    j = get(path, metric=name, **extra)
    try:
        return j["data"][0]["values"][0]["value"] if "values" in j["data"][0] else j["data"][0]["value"]
    except Exception:
        return None


def fb_numbers(pid, fmt):
    out = {}
    if fmt == "reel":
        out["views"] = metric(f"{pid}/video_insights", "fb_reels_total_plays")
        out["reach"] = metric(f"{pid}/video_insights", "post_impressions_unique")
        out["avg_watch_ms"] = metric(f"{pid}/video_insights", "post_video_avg_time_watched")
        j = get(pid, fields="likes.summary(true).limit(0),comments.summary(true).limit(0)")
        out["likes"] = (j.get("likes") or {}).get("summary", {}).get("total_count")
        out["comments"] = (j.get("comments") or {}).get("summary", {}).get("total_count")
    else:
        out["reach"] = metric(f"{pid}/insights", "post_total_media_view_unique", period="lifetime")
        out["views"] = metric(f"{pid}/insights", "post_total_media_view", period="lifetime")
        j = get(pid, fields="reactions.summary(true).limit(0),comments.summary(true).limit(0),shares")
        out["likes"] = (j.get("reactions") or {}).get("summary", {}).get("total_count")
        out["comments"] = (j.get("comments") or {}).get("summary", {}).get("total_count")
        out["shares"] = (j.get("shares") or {}).get("count", 0)
    return out


def ig_numbers(mid):
    j = get(mid, fields="media_type,media_product_type,like_count,comments_count,timestamp")
    out = {"likes": j.get("like_count"), "comments": j.get("comments_count"), "type": j.get("media_product_type")}
    names = ["reach", "views", "shares", "saved", "total_interactions"]
    if j.get("media_product_type") == "REELS":
        names.append("ig_reels_avg_watch_time")
    for n in names:
        out[n] = metric(f"{mid}/insights", n)
    return out


def yt_numbers(ids):
    out = {}
    tok = youtube._token()
    for i in range(0, len(ids), 50):
        r = requests.get("https://www.googleapis.com/youtube/v3/videos", timeout=30,
                         params={"part": "statistics", "id": ",".join(ids[i:i + 50])},
                         headers={"Authorization": f"Bearer {tok}"}).json()
        for it in r.get("items", []):
            s = it["statistics"]
            out[it["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                             "comments": int(s.get("commentCount", 0))}
    ch = requests.get("https://www.googleapis.com/youtube/v3/channels", timeout=30,
                      params={"part": "statistics", "mine": "true"},
                      headers={"Authorization": f"Bearer {tok}"}).json()
    subs = (ch.get("items") or [{}])[0].get("statistics", {}).get("subscriberCount")
    return out, subs


def main():
    log = json.loads((ROOT / "data/posts_log.json").read_text(encoding="utf-8"))
    q = {e["id"]: e for e in json.loads((ROOT / "data/queue.json").read_text(encoding="utf-8"))}
    rows = []
    yt_ids = [v["yt_id"] for v in log.values() if v.get("yt_id")]
    yt, subs = yt_numbers(yt_ids) if yt_ids else ({}, None)
    for pid, v in log.items():
        if v.get("status") != "posted" or not (v.get("fb_post_id") or v.get("ig_id")):
            continue
        e = q.get(pid, {})
        fmt = v.get("format") or ("reel" if pid.startswith("q") is False and e.get("reel") else "photo")
        r = {"id": pid, "headline": e.get("headline", "")[:70], "category": e.get("category", "?"),
             "posted": v["posted"], "format": v.get("format", "photo"), "breaking": bool(e.get("breaking")),
             "auto": bool(e.get("auto")), "tip": bool(e.get("tip")), "style": e.get("reel_style", ""),
             "fb": fb_numbers(v["fb_post_id"], v.get("format", "photo")) if v.get("fb_post_id") else {},
             "ig": ig_numbers(v["ig_id"]) if v.get("ig_id") else None,
             "yt": yt.get(v.get("yt_id")) if v.get("yt_id") else None}
        rows.append(r)
        print(".", end="", flush=True)
    page = get(FB_PAGE_ID, fields="followers_count,fan_count")
    igu = get(IG_USER_ID, fields="followers_count,media_count") if IG_USER_ID else {}
    res = {"made": datetime.now().isoformat(), "fb_followers": page.get("followers_count"),
           "ig_followers": igu.get("followers_count"), "yt_subscribers": subs, "posts": rows}
    (ROOT / "data/analysis.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nsaved data/analysis.json: {len(rows)} posts")


if __name__ == "__main__":
    main()
