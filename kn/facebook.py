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
    global last_photo_id
    last_photo_id = data.get("id")   # the photo itself (Instagram copies it from Facebook's CDN)
    return data.get("post_id") or data.get("id")


last_photo_id = None


def post_photo_unpublished(image_path) -> str:
    """Upload a photo that is NOT shown on the Page (used to give Instagram a public image url). Returns its id."""
    with open(image_path, "rb") as f:
        r = requests.post(f"{_base()}{FB_PAGE_ID}/photos", files={"source": f}, timeout=120,
                          data={"published": "false", "access_token": FB_PAGE_TOKEN})
    if r.status_code != 200:
        raise RuntimeError(f"Facebook photo upload failed ({r.status_code}): {r.text[:300]}")
    return r.json()["id"]


def photo_url(photo_id) -> str:
    """Public CDN url of the largest size of a photo we posted (Instagram downloads it from here)."""
    r = requests.get(f"{_base()}{photo_id}", params={"fields": "images", "access_token": FB_PAGE_TOKEN}, timeout=30)
    return max(r.json()["images"], key=lambda i: i["width"])["source"]


def comment(post_id, text) -> str:
    """The page comments on its own post (needs pages_manage_engagement)."""
    r = requests.post(f"{_base()}{post_id}/comments", data={"message": text, "access_token": FB_PAGE_TOKEN}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Facebook comment failed ({r.status_code}): {r.text[:300]}")
    return r.json().get("id", "")


def _retry(step, what, tries=4):
    """Run step() up to `tries` times (3 retries, owner 2026-12-21) with growing pauses; re-raise the last error."""
    import time
    for k in range(tries):
        try:
            return step()
        except Exception as e:
            if k == tries - 1:
                raise
            print(f"  {what} failed (try {k + 1}/{tries}): {str(e)[:120]} — trying again")
            time.sleep(10 * (k + 1))


def post_reel(video_path, caption, state="PUBLISHED") -> str:
    """Publish a Reel on the Page (3 steps: start -> upload bytes -> finish). Returns the video id.
    state="DRAFT" uploads without publishing (used to test permissions)."""
    import os
    base = f"{_base()}{FB_PAGE_ID}/video_reels"
    size = os.path.getsize(video_path)

    def start_and_upload():   # nothing is published yet: safe to repeat with a fresh upload
        r = requests.post(base, data={"upload_phase": "start", "access_token": FB_PAGE_TOKEN}, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"Reel start failed ({r.status_code}): {r.text[:300]}")
        vid = r.json()["video_id"]
        with open(video_path, "rb") as f:
            r = requests.post(f"https://rupload.facebook.com/video-upload/{FB_GRAPH_VERSION or 'v23.0'}/{vid}",
                              headers={"Authorization": f"OAuth {FB_PAGE_TOKEN}", "offset": "0", "file_size": str(size)},
                              data=f, timeout=300)
        if r.status_code != 200 or not r.json().get("success"):
            raise RuntimeError(f"Reel upload failed ({r.status_code}): {r.text[:300]}")
        return vid

    video_id = _retry(start_and_upload, "Facebook reel upload")
    for k in range(4):   # publish: repeated only when Facebook clearly answered "not done" (a timeout may have published)
        r = requests.post(base, data={"upload_phase": "finish", "video_id": video_id, "video_state": state,
                                      "description": caption, "access_token": FB_PAGE_TOKEN}, timeout=120)
        if r.status_code == 200 and r.json().get("success"):
            return video_id
        if k == 3:
            raise RuntimeError(f"Reel publish failed ({r.status_code}): {r.text[:300]}")
        print(f"  Facebook reel publish refused (try {k + 1}/4): {r.text[:120]} — trying again")
        import time
        time.sleep(15 * (k + 1))


def reach(obj_id, fmt="photo"):
    """People reached (photo post) or plays (reel); None if Facebook doesn't say."""
    try:
        if fmt == "reel":
            r = requests.get(f"{_base()}{obj_id}/video_insights", timeout=30,
                             params={"metric": "fb_reels_total_plays", "access_token": FB_PAGE_TOKEN}).json()
        else:
            r = requests.get(f"{_base()}{obj_id}/insights", timeout=30,
                             params={"metric": "post_total_media_view_unique", "period": "lifetime",
                                     "access_token": FB_PAGE_TOKEN}).json()
        return int(r["data"][0]["values"][0]["value"])
    except Exception:
        return None


def reel_status(video_id) -> dict:
    r = requests.get(f"{_base()}{video_id}", params={"fields": "status", "access_token": FB_PAGE_TOKEN}, timeout=30)
    return r.json().get("status", {})


def delete_object(obj_id):
    return requests.delete(f"{_base()}{obj_id}", params={"access_token": FB_PAGE_TOKEN}, timeout=30).json()
