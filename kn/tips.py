"""News tips you send to the Telegram bot (text or screenshot) -> a raw news item.

The Worker stores each message as a request; this module fetches them, downloads screenshots
from Telegram, and asks Gemini (one multimodal call) what the news actually is.
Verification against reliable reports happens afterwards in rewrite.rewrite(item, strict=True).
"""

import base64
import hashlib
import json

import requests

from . import telegram
from .config import TELEGRAM_BOT_TOKEN, GEMINI_API_KEY, GEMINI_MODEL, CATEGORIES
from .rewrite import API, _json, GeminiError

EXTRACT_PROMPT = """The page owner sent this as a news tip ({kind}). Work out what the news is.
Owner's text (may be empty): {text}

Return ONLY JSON:
{{
  "is_news": true/false (false if it is a joke, ad, personal message, meme, or has no checkable news claim),
  "title": "the news claim as a clear Hindi headline-style sentence (Devanagari), facts only",
  "summary": "2-4 sentences in Hindi: every concrete detail visible/stated (who, what, numbers, place, date)",
  "category": one of {cats},
  "reason": "if is_news is false, why (in Hindi)"
}}
Do not add facts that are not in the text/image."""


def fetch_requests() -> list[dict]:
    if not telegram.worker_enabled():
        return []
    return telegram._worker("GET", "/api/requests")


def done(req_id: str):
    telegram._worker("POST", "/api/request_done", json={"id": req_id})


def _download_photo(file_id: str) -> bytes:
    info = requests.get(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getFile",
                        params={"file_id": file_id}, timeout=30).json()["result"]
    r = requests.get(f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{info['file_path']}", timeout=60)
    r.raise_for_status()
    return r.content


def extract(req: dict) -> dict:
    """One Gemini call: text and/or screenshot -> news claim."""
    parts = []
    if req.get("file_id"):
        img = _download_photo(req["file_id"])
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img).decode()}})
    kind = "screenshot" + (" with a note" if req.get("text") else "") if req.get("file_id") else "text message"
    parts.append({"text": EXTRACT_PROMPT.format(kind=kind, text=req.get("text") or "(none)",
                                                cats=json.dumps(list(CATEGORIES)))})
    body = {"contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}}
    r = requests.post(API.format(GEMINI_MODEL), params={"key": GEMINI_API_KEY}, json=body, timeout=90)
    if r.status_code != 200:
        raise GeminiError(f"Gemini {r.status_code}: {r.text[:300]}")
    out = _json("".join(p.get("text", "") for p in r.json()["candidates"][0]["content"].get("parts", [])))
    if out.get("category") not in CATEGORIES:
        out["category"] = "india"
    return out


def to_item(req: dict, claim: dict) -> dict:
    uid = "t" + hashlib.sha1((req["id"] + claim.get("title", "")).encode("utf-8")).hexdigest()[:11]
    return {"id": uid, "category": claim["category"], "title": claim.get("title", ""),
            "summary": claim.get("summary", ""), "source": "", "link": "", "published": "", "tip": req["id"]}
