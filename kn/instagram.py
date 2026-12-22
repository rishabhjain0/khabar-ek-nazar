"""Instagram (Business account linked to the Facebook Page): the same photo posts and reels.

Photos: Instagram fetches the image from a public URL — we use the copy Facebook just published (its CDN url).
Reels: uploaded directly (resumable upload), then published. Both: create container -> wait FINISHED -> publish.
Needs IG_USER_ID and a Page token with instagram_basic + instagram_content_publish.
"""

import os
import time

import requests

from .config import FB_PAGE_TOKEN, FB_GRAPH_VERSION, IG_USER_ID

V = FB_GRAPH_VERSION or "v23.0"
G = f"https://graph.facebook.com/{V}/"


def enabled() -> bool:
    return bool(IG_USER_ID and FB_PAGE_TOKEN)


def _ok(r):
    j = r.json()
    if r.status_code != 200 or "error" in j:
        raise RuntimeError(f"Instagram {r.status_code}: {str(j.get('error', j))[:300]}")
    return j


def _wait(container_id, timeout=240):
    end = time.time() + timeout
    while time.time() < end:
        st = _ok(requests.get(G + container_id, params={"fields": "status_code,status", "access_token": FB_PAGE_TOKEN},
                              timeout=30))
        if st.get("status_code") == "FINISHED":
            return
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram processing failed: {st.get('status', '')[:200]}")
        time.sleep(5)
    raise RuntimeError("Instagram processing took too long")


def _publish(container_id) -> str:
    _wait(container_id)
    return _ok(requests.post(G + f"{IG_USER_ID}/media_publish",
                             data={"creation_id": container_id, "access_token": FB_PAGE_TOKEN}, timeout=60))["id"]


def post_photo(image_url, caption) -> str:
    c = _ok(requests.post(G + f"{IG_USER_ID}/media", timeout=60,
                          data={"image_url": image_url, "caption": caption[:2200], "access_token": FB_PAGE_TOKEN}))
    return _publish(c["id"])


def _audio_48k(video_path) -> str:
    """Same video, audio re-encoded as 48 kHz AAC (Instagram refused some 44.1 kHz reels with ProcessingFailedError;
    this copy uploaded fine — tested 2026-12-21)."""
    import subprocess
    from .reel import _ffmpeg
    out = str(video_path).rsplit(".", 1)[0] + "_ig48k.mp4"
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", str(video_path), "-c:v", "copy", "-c:a", "aac", "-ar", "48000",
                    "-b:a", "128k", "-movflags", "+faststart", out], check=True)
    return out


def post_reel(video_path, caption) -> str:
    """Upload + publish. Instagram's upload server randomly refuses ~1 upload in 4 ('ProcessingFailedError'; the same
    file goes through on another try — tested 2026-12-22), so: 5 tries over ~3 minutes, alternating the original
    and a copy with the audio re-encoded at 48 kHz. A refused upload is never published: retrying cannot double-post.
    If all fail, run.py _retry_instagram tries again in later runs."""
    import time
    last = ""
    fixed = None
    pauses = [0, 0, 30, 60, 90]
    for attempt in range(5):
        if attempt % 2:
            fixed = fixed or _audio_48k(video_path)
        path = fixed if attempt % 2 else video_path
        time.sleep(pauses[attempt])
        c = _ok(requests.post(G + f"{IG_USER_ID}/media", timeout=60,
                              data={"media_type": "REELS", "upload_type": "resumable", "share_to_feed": "true",
                                    "caption": caption[:2200], "access_token": FB_PAGE_TOKEN}))
        with open(path, "rb") as f:
            r = requests.post(c["uri"], data=f, timeout=300,
                              headers={"Authorization": f"OAuth {FB_PAGE_TOKEN}", "offset": "0",
                                       "file_size": str(os.path.getsize(path))})
        if r.status_code == 200 and r.json().get("success"):
            return _publish(c["id"])
        last = r.text[:200]
        print(f"  Instagram upload refused (try {attempt + 1}/5): {last[:120]}")
    raise RuntimeError(f"Instagram reel upload failed: {last}")


def comment(media_id, text) -> str:
    """Our account comments on its own post (needs instagram_manage_comments)."""
    return _ok(requests.post(G + f"{media_id}/comments", data={"message": text[:2200], "access_token": FB_PAGE_TOKEN},
                             timeout=60))["id"]
