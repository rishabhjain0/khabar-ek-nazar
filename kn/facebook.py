"""Post a photo with caption to the Facebook Page via the Graph API."""

import requests

from .config import FB_PAGE_ID, FB_PAGE_TOKEN, FB_GRAPH_VERSION


def enabled() -> bool:
    return bool(FB_PAGE_ID and FB_PAGE_TOKEN)


def _base():
    return f"https://graph.facebook.com/{FB_GRAPH_VERSION + '/' if FB_GRAPH_VERSION else ''}"


def check_token() -> str:
    """Returns the page name if the token works (free call)."""
    r = requests.get(f"{_base()}{FB_PAGE_ID}", params={"fields": "name", "access_token": FB_PAGE_TOKEN}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Facebook token check failed: {r.text}")
    return r.json()["name"]


def post_photo(image_path, caption) -> str:
    with open(image_path, "rb") as f:
        r = requests.post(f"{_base()}{FB_PAGE_ID}/photos",
                          data={"message": caption, "access_token": FB_PAGE_TOKEN, "published": "true"},
                          files={"source": f}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"Facebook post failed ({r.status_code}): {r.text}")
    data = r.json()
    return data.get("post_id") or data.get("id")


def comment(post_id, text) -> str:
    """The page comments on its own post (needs pages_manage_engagement)."""
    r = requests.post(f"{_base()}{post_id}/comments", data={"message": text, "access_token": FB_PAGE_TOKEN}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Facebook comment failed ({r.status_code}): {r.text[:300]}")
    return r.json().get("id", "")
