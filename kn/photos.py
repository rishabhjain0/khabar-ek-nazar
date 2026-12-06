"""Background photo for a story — from our own library only (no external photo service).

assets/library/<topic>/*.jpg  — CC0 / public-domain photos, licences in assets/library/credits.json
Gemini picks the topic; we pick the least-recently-used photo in that folder so repeats are rare.
Fallback order: chosen topic -> a topic matching the news category -> news_generic.
"""

from pathlib import Path

from . import store
from .config import ROOT
from .topics import TOPICS

LIBRARY = ROOT / "assets" / "library"


def _photos(topic: str) -> list[Path]:
    return sorted((LIBRARY / topic).glob("*.jpg")) if topic else []


def for_story(topic: str, category: str, story_id: str, remember=True) -> tuple[Path | None, str]:
    """Returns (photo path, topic used)."""
    candidates = [topic] + [k for k, v in TOPICS.items() if category in v[2] and k != "news_generic"] + ["news_generic"]
    for t in candidates:
        options = _photos(t)
        if not options:
            continue
        usage = store.load("photo_usage", {})          # photo -> last-used counter
        counter = usage.get("_n", 0) + 1
        pick = min(options, key=lambda p: usage.get(p.name, 0))   # least recently used
        if remember:
            usage[pick.name] = counter
            usage["_n"] = counter
            store.save("photo_usage", usage)
        return pick, t
    return None, ""
