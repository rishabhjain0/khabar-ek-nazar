"""YouTube Shorts: every reel that goes to Facebook also goes to the channel.

Login once with tools/youtube_login.py (saves YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN).
Uploads are public (YouTube API team, Dec 2026: no audit needed for public uploads; videos.insert now has its
own 100 uploads/day bucket at 1 unit each). Set YT_PRIVACY=private to upload privately instead.
"""

import json
import os
import re

import requests

from . import config  # noqa: F401  (loads .env into the environment)

YT_CLIENT_ID = os.environ.get("YT_CLIENT_ID", "")
YT_CLIENT_SECRET = os.environ.get("YT_CLIENT_SECRET", "")
YT_REFRESH_TOKEN = os.environ.get("YT_REFRESH_TOKEN", "")
YT_PRIVACY = os.environ.get("YT_PRIVACY", "public")


def enabled() -> bool:
    return bool(YT_CLIENT_ID and YT_CLIENT_SECRET and YT_REFRESH_TOKEN)


def _token() -> str:
    r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "client_id": YT_CLIENT_ID, "client_secret": YT_CLIENT_SECRET,
        "refresh_token": YT_REFRESH_TOKEN, "grant_type": "refresh_token"})
    if r.status_code != 200:
        raise RuntimeError(f"YouTube login failed ({r.status_code}): {r.text[:200]} — run tools/youtube_login.py again")
    return r.json()["access_token"]


def _title(headline: str) -> str:
    t = re.sub(r"[<>]", "", headline).strip()
    return (t[:88] + " #Shorts") if len(t) > 88 else f"{t} #Shorts"


def post_short(video_path, headline, caption, synthetic=False, privacy=None) -> str:
    """Upload one Short; returns the video id. privacy overrides YT_PRIVACY (real-footage reels go up private)."""
    tags = [h.lstrip("#") for h in re.findall(r"#\w+", caption)][:15]
    meta = {"snippet": {"title": _title(headline), "description": caption[:4900], "tags": tags,
                        "categoryId": "25", "defaultLanguage": "hi", "defaultAudioLanguage": "hi"},
            "status": {"privacyStatus": privacy or YT_PRIVACY, "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": bool(synthetic)}}   # AI voice-over is declared
    tok = _token()
    size = os.path.getsize(video_path)
    r = requests.post("https://www.googleapis.com/upload/youtube/v3/videos",
                      params={"uploadType": "resumable", "part": "snippet,status"}, timeout=60,
                      headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8",
                               "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
                      data=json.dumps(meta, ensure_ascii=False).encode("utf-8"))
    if r.status_code != 200 or "Location" not in r.headers:
        raise RuntimeError(f"YouTube upload start failed ({r.status_code}): {r.text[:300]}")
    with open(video_path, "rb") as f:
        up = requests.put(r.headers["Location"], data=f, timeout=600,
                          headers={"Authorization": f"Bearer {tok}", "Content-Type": "video/mp4"})
    if up.status_code not in (200, 201):
        raise RuntimeError(f"YouTube upload failed ({up.status_code}): {up.text[:300]}")
    return up.json()["id"]


def views(video_id):
    try:
        r = requests.get("https://www.googleapis.com/youtube/v3/videos", timeout=30,
                         params={"part": "statistics", "id": video_id},
                         headers={"Authorization": f"Bearer {_token()}"}).json()
        return int(r["items"][0]["statistics"].get("viewCount", 0))
    except Exception:
        return None
