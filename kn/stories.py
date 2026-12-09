"""Stories on the Facebook Page and Instagram: the best posts of the day shared again as 24-hour Stories.

Reels (already 9:16) go up as video Stories. Photo posts (4:5) are put on a 1080x1920 canvas over a blurred,
darkened copy of themselves, so nothing is cut off. The API cannot add link stickers, polls, music or mentions.
Needs pages_manage_posts (Facebook) and instagram_content_publish (Instagram) — both already on the Page token.
"""

import os
from pathlib import Path

import requests
from PIL import Image, ImageEnhance, ImageFilter

from .config import FB_PAGE_ID, FB_PAGE_TOKEN, FB_GRAPH_VERSION, IG_USER_ID

V = FB_GRAPH_VERSION or "v23.0"
G = f"https://graph.facebook.com/{V}/"


def _ok(r, what):
    try:
        j = r.json()
    except Exception:
        j = {"raw": r.text[:300]}
    if r.status_code != 200 or "error" in j:
        raise RuntimeError(f"{what} {r.status_code}: {str(j.get('error', j))[:300]}")
    return j


def story_image(src, out) -> Path:
    """4:5 post image -> 9:16 Story image (post in the middle, blurred copy behind it)."""
    W, H = 1080, 1920
    img = Image.open(src).convert("RGB")
    scale = max(W / img.width, H / img.height)
    bg = img.resize((int(img.width * scale) + 1, int(img.height * scale) + 1))
    left, top = (bg.width - W) // 2, (bg.height - H) // 2
    bg = bg.crop((left, top, left + W, top + H)).filter(ImageFilter.GaussianBlur(40))
    bg = ImageEnhance.Brightness(bg).enhance(0.45)
    fg = img.resize((W, int(img.height * W / img.width)))
    bg.paste(fg, (0, (H - fg.height) // 2))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    bg.save(out, "JPEG", quality=92)
    return out


# ---------- Facebook ----------

def fb_photo_story(path):
    """Returns (story post id, photo id). The photo is uploaded unpublished (not a feed post), then made a Story."""
    with open(path, "rb") as f:
        photo_id = _ok(requests.post(G + f"{FB_PAGE_ID}/photos", files={"source": f}, timeout=120,
                                     data={"published": "false", "access_token": FB_PAGE_TOKEN}), "FB story photo")["id"]
    j = _ok(requests.post(G + f"{FB_PAGE_ID}/photo_stories", timeout=60,
                          data={"photo_id": photo_id, "access_token": FB_PAGE_TOKEN}), "FB photo story")
    return j.get("post_id", ""), photo_id


def fb_video_story(path) -> str:
    base = G + f"{FB_PAGE_ID}/video_stories"
    start = _ok(requests.post(base, data={"upload_phase": "start", "access_token": FB_PAGE_TOKEN}, timeout=60),
                "FB story start")
    with open(path, "rb") as f:
        _ok(requests.post(start["upload_url"], data=f, timeout=300,
                          headers={"Authorization": f"OAuth {FB_PAGE_TOKEN}", "offset": "0",
                                   "file_size": str(os.path.getsize(path))}), "FB story upload")
    j = _ok(requests.post(base, data={"upload_phase": "finish", "video_id": start["video_id"],
                                      "access_token": FB_PAGE_TOKEN}, timeout=120), "FB story finish")
    return j.get("post_id", start["video_id"])


# ---------- Instagram ----------

def ig_photo_story(image_url) -> str:
    from .instagram import _publish
    c = _ok(requests.post(G + f"{IG_USER_ID}/media", timeout=60,
                          data={"media_type": "STORIES", "image_url": image_url, "access_token": FB_PAGE_TOKEN}),
            "IG photo story")
    return _publish(c["id"])


def ig_video_story(path) -> str:
    from .instagram import _publish
    c = _ok(requests.post(G + f"{IG_USER_ID}/media", timeout=60,
                          data={"media_type": "STORIES", "upload_type": "resumable", "access_token": FB_PAGE_TOKEN}),
            "IG video story")
    with open(path, "rb") as f:
        r = requests.post(c["uri"], data=f, timeout=300,
                          headers={"Authorization": f"OAuth {FB_PAGE_TOKEN}", "offset": "0",
                                   "file_size": str(os.path.getsize(path))})
    if r.status_code != 200 or not r.json().get("success"):
        raise RuntimeError(f"IG story upload failed: {r.text[:200]}")
    return _publish(c["id"])
