"""DRY RUN for the planned sarkari-naukri YouTube Shorts channel. Posts NOTHING.

Steps (all logged into output/sarkari_dryrun/report.md):
  1. probe official sources (reachable from this machine? what format?)
  2. collect recent notification PDFs (BPSC media API, UP Police, RPSC, CSBC … HTML lists, SSC/UPSSSC JSON)
  3. extract text with Python (PyMuPDF; Tesseract OCR when the text is garbled / scanned), trim to the useful parts
  4. Gemini fills a strict form WITH proof quotes; Python checks every quote really is in the PDF text
  5. Gemini writes 6 kinds of Shorts; Gemini TTS voice (Kore); frames drawn in Chrome; ffmpeg joins
     alert · eligibility+documents · how-to-apply · last-date reminder · admit-card walkthrough (real screenshots) · prep quiz
Run:  python sarkari_dryrun/dryrun.py            (needs GEMINI_API_KEY)
      python sarkari_dryrun/dryrun.py --offline  (no Gemini: sources + PDF text + a test render with sample text)
"""

import base64
import html
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import wave
from pathlib import Path
from urllib.parse import urljoin

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output" / "sarkari_dryrun"
FONTS = ROOT / "fonts"
MUSIC = ROOT / "assets" / "music"
KEY = os.environ.get("GEMINI_API_KEY", "")
MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest")
TTS_MODEL = "gemini-3.8-flash-tts"
PRICE = (0.30 / 1e6, 2.50 / 1e6)         # flash-lite in/out per token (USD) — same as the news bot's cost log
TTS_PRICE = (1.00 / 1e6, 18.00 / 1e6)
USD_INR = 88
OFFLINE = "--offline" in sys.argv
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36"}
W, H, FPS = 1080, 1920, 20

COST = {}            # tag -> rupees
LOG = []             # report lines
T0 = time.time()


def log(s=""):
    print(s, flush=True)
    LOG.append(s)


def add_cost(tag, usage, price=PRICE):
    if not usage:
        return
    inp = usage.get("promptTokenCount", 0)
    out = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
    COST[tag] = COST.get(tag, 0) + (inp * price[0] + out * price[1]) * USD_INR


# ---------------------------------------------------------------- Gemini
def gemini(prompt, tag, images=(), want_json=True, temp=0.2):  # noqa: C901
    parts = [{"inline_data": {"mime_type": "image/png", "data": base64.b64encode(b).decode()}} for b in images]
    parts.append({"text": prompt})
    cfg = {"temperature": temp}
    if want_json:
        cfg["responseMimeType"] = "application/json"
    for attempt in range(3):
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
                          headers={"x-goog-api-key": KEY}, timeout=180,
                          json={"contents": [{"parts": parts}], "generationConfig": cfg})
        if r.status_code == 200:
            break
        time.sleep(5 * (attempt + 1))
    else:
        raise RuntimeError(f"Gemini {r.status_code}: {r.text[:200]}")
    j = r.json()
    add_cost(tag, j.get("usageMetadata"))
    txt = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
    if not want_json:
        return txt
    res = json.loads(txt)
    if isinstance(res, list) and len(res) == 1 and isinstance(res[0], dict):
        res = res[0]
    return res


def tts(text, out: Path, tag):
    words = len(text.split())
    longest, shortest = words / 2.0 + 3, words / 4.5
    for attempt in range(3):
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{TTS_MODEL}:generateContent",
                          headers={"x-goog-api-key": KEY}, timeout=240, json={
            "contents": [{"parts": [{"text": (
                "### DIRECTOR'S NOTES\nStyle: friendly, clear female Hindi presenter explaining a government job "
                "update to students. Confident and warm; numbers and dates spoken very clearly.\n"
                "Pace: brisk but easy to follow.\n\n#### TRANSCRIPT\n" + text)}]}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}}}})
        if r.status_code != 200:
            log(f"    TTS {r.status_code}: {r.text[:150]}")
            time.sleep(5)
            continue
        j = r.json()
        add_cost(tag + " (voice)", j.get("usageMetadata"), TTS_PRICE)
        part = j["candidates"][0]["content"]["parts"][0]["inlineData"]
        data, mt = base64.b64decode(part["data"]), part.get("mimeType", "")
        raw = out.with_name(out.stem + "_raw.wav")
        if "wav" in mt:
            raw.write_bytes(data)
        else:
            rate = int(mt.split("rate=")[-1].split(";")[0]) if "rate=" in mt else 24000
            with wave.open(str(raw), "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate), w.writeframes(data)
        with wave.open(str(raw)) as w:
            secs = w.getnframes() / w.getframerate()
        if shortest <= secs <= longest:
            subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(raw), "-af",
                            "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                            "silenceremove=start_periods=1:start_threshold=-45dB,areverse",
                            "-ar", "44100", "-ac", "2", str(out)], check=True)
            raw.unlink(missing_ok=True)
            with wave.open(str(out)) as w:
                return w.getnframes() / w.getframerate()
        log(f"    voice length off ({secs:.1f}s for {words} words) — again")
    raise RuntimeError("voice failed 3 times")


def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


# ---------------------------------------------------------------- 1+2. sources
BAD_CERT = set()   # government sites with old TLS (legacy renegotiation) or incomplete certificates — common


def _legacy_session():
    import ssl
    import urllib3
    from requests.adapters import HTTPAdapter
    urllib3.disable_warnings()

    class Legacy(HTTPAdapter):
        def init_poolmanager(self, *a, **k):
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            ctx.options |= 0x4          # OP_LEGACY_SERVER_CONNECT
            ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
            k["ssl_context"] = ctx
            return super().init_poolmanager(*a, **k)
    s = requests.Session()
    s.mount("https://", Legacy())
    return s


LEGACY = _legacy_session()


def get(url, **kw):
    kw.setdefault("timeout", 25)
    kw.setdefault("headers", UA)
    try:
        return requests.get(url, **kw)
    except requests.exceptions.SSLError:
        BAD_CERT.add(re.sub(r"^https?://([^/]+).*", r"\1", url))
        return LEGACY.get(url, verify=False, **kw)


def pdf_links_from_html(base, text, limit=25):
    out = []
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+\.pdf)["\'][^>]*>(.*?)</a>', text, re.I | re.S):
        title = re.sub(r"<[^>]+>|\s+", " ", m.group(2)).strip()
        out.append({"title": html.unescape(title)[:160] or m.group(1).rsplit("/", 1)[-1], "url": urljoin(base, m.group(1))})
    seen, res = set(), []
    for o in out:
        if o["url"] not in seen:
            seen.add(o["url"])
            res.append(o)
    return res[:limit]


def find_pdf_strings(obj, acc):
    if isinstance(obj, dict):
        for v in obj.values():
            find_pdf_strings(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            find_pdf_strings(v, acc)
    elif isinstance(obj, str) and ".pdf" in obj.lower():
        acc.append(obj)


SOURCES = [
    # name, kind, url
    ("SSC (JSON API)", "ssc", "https://ssc.gov.in/api/general-website/portal/records?page=1&limit=15&contentType=notice-boards"
                              "&key=createdAt&order=DESC&isAttachment=true&language=english"
                              "&attributes=id,headline,contentType,startDate,endDate,createdAt"),
    ("UPSSSC (JSON)", "upsssc", "https://upsssc.gov.in/Default.aspx/GetNotice"),
    ("BPSC (WordPress API)", "bpsc", "https://bpsc.bihar.gov.in/wp-json/wp/v2/media?mime_type=application/pdf&per_page=15&orderby=date"),
    ("UP Police UPPRPB", "html", "https://uppbpb.gov.in/Home/Notice"),
    ("RPSC Rajasthan", "html", "https://rpsc.rajasthan.gov.in/news"),
    ("RSSB Rajasthan", "html", "https://rssb.rajasthan.gov.in/advertisements"),
    ("CSBC Bihar Police", "html", "https://csbc.bihar.gov.in/Notices.htm"),
    ("MPESB", "html", "https://esb.mp.gov.in/"),
    ("RRB Chandigarh", "html", "https://rrb.indianrailways.gov.in/chandigarh"),
    ("IBPS", "html", "https://www.ibps.in/"),
    ("PIB Hindi RSS", "pib", "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=2&Regid=3"),
]


def probe_sources():
    log("## 1. Sources (reachable from this machine?)\n")
    log("| Source | Result | Time | Items found |")
    log("|---|---|---|---|")
    cands, pib = [], []
    for name, kind, url in SOURCES:
        t = time.time()
        items, res = [], ""
        try:
            if kind == "upsssc":
                try:
                    r = requests.post(url, json={}, headers={**UA, "Content-Type": "application/json; charset=utf-8"}, timeout=25)
                except requests.exceptions.SSLError:
                    BAD_CERT.add("upsssc.gov.in")
                    r = LEGACY.post(url, json={}, headers={**UA, "Content-Type": "application/json; charset=utf-8"},
                                    timeout=25, verify=False)
            else:
                r = get(url)
            res = f"HTTP {r.status_code}, {len(r.content) // 1024} KB"
            if r.status_code == 200:
                if kind == "bpsc":
                    for m in r.json():
                        items.append({"title": html.unescape(m.get("title", {}).get("rendered", ""))[:160],
                                      "url": m.get("source_url", ""), "date": m.get("date", ""), "src": name})
                elif kind == "ssc":
                    j = r.json()
                    (OUT / "raw_ssc.json").write_text(json.dumps(j, ensure_ascii=False, indent=1)[:60000])
                    recs = j.get("data") if isinstance(j, dict) else j
                    if isinstance(recs, dict):
                        recs = recs.get("records") or recs.get("data") or []
                    for rec in recs or []:
                        pdfs = [a.get("path", "") for a in rec.get("attachments") or [] if ".pdf" in str(a.get("path", "")).lower()]
                        if pdfs:
                            p = pdfs[0].replace("\\", "/")
                            u = p if p.startswith("http") else "https://ssc.gov.in/api/attachment/" + p.lstrip("/")
                            items.append({"title": str(rec.get("headline", ""))[:160], "url": u,
                                          "date": rec.get("createdAt", ""), "src": name})
                elif kind == "upsssc":
                    j = r.json()
                    (OUT / "raw_upsssc.json").write_text(json.dumps(j, ensure_ascii=False, indent=1)[:60000])
                    d = j.get("d", j)
                    if isinstance(d, str):
                        try:
                            d = json.loads(d)
                        except Exception:
                            pass
                    if isinstance(d, dict):
                        d = d.get("data", [])
                    n = len(d) if isinstance(d, list) else 0
                    res += f", {n} notices (PDF links {'present' if '.pdf' in r.text.lower() else 'missing'})"
                elif kind == "pib":
                    import feedparser
                    f = feedparser.parse(r.content)
                    (OUT / "raw_pib.txt").write_bytes(r.content[:3000])
                    for alt in ["https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3",
                                "https://news.google.com/rss/search?q=site:pib.gov.in&hl=hi&gl=IN&ceid=IN:hi"]:
                        if f.entries:
                            break
                        f = feedparser.parse(get(alt).content)
                        res += f" → fallback {alt.split('/')[2]}: {len(f.entries)} items"
                    pib = [{"title": e.get("title", ""), "link": e.get("link", ""),
                            "text": re.sub(r"<[^>]+>", " ", e.get("summary", ""))} for e in f.entries[:25]]
                    items = pib
                else:
                    for it in pdf_links_from_html(url, r.text):
                        it["src"] = name
                        items.append(it)
        except Exception as e:
            res = f"FAILED: {type(e).__name__}: {str(e)[:70]}"
        host = re.sub(r"^https?://([^/]+).*", r"\1", url)
        log(f"| {name} | {res}{' (bad certificate)' if host in BAD_CERT else ''} | {time.time() - t:.1f}s | {len(items)} |")
        if kind not in ("pib",):
            cands += items
    log("")
    return cands, pib


# ---------------------------------------------------------------- 3. PDF text
KEYWORDS = ["last date", "अंतिम तिथि", "अन्तिम तिथि", "अंतिम दिनांक", "vacanc", "रिक्ति", "पदों", "age limit", "आयु",
            "fee", "शुल्क", "eligib", "योग्यता", "how to apply", "आवेदन", "important date", "महत्वपूर्ण", "document",
            "दस्तावेज", "online", "ऑनलाइन", "qualification", "शैक्षिक"]
EN_COMMON = {"the", "of", "and", "to", "in", "for", "is", "be", "on", "by", "with", "candidates", "will", "post", "date"}


def text_quality(t):
    letters = [c for c in t if c.isalpha()]
    if len(t.strip()) < 300 or not letters:
        return "empty"
    dev = sum("ऀ" <= c <= "ॿ" for c in letters) / len(letters)
    if dev > 0.25:
        return "hindi-unicode"
    words = re.findall(r"[a-zA-Z]+", t.lower())
    en = sum(w in EN_COMMON for w in words) / max(1, len(words))
    return "english" if en > 0.04 else "garbled (old Hindi font?)"


def ocr_pages(doc, n=40):
    if not shutil.which("tesseract"):
        return "", "tesseract not installed"
    texts = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, page in enumerate(doc):
            if i >= n:
                break
            png = Path(tmp) / f"p{i}.png"
            page.get_pixmap(dpi=200).save(str(png))
            r = subprocess.run(["tesseract", str(png), "-", "-l", "hin+eng"], capture_output=True, text=True)
            texts.append(f"\n[page {i + 1}]\n" + r.stdout)
    return "".join(texts), "ok"


def pdf_text(url, name):
    import pymupdf as fitz
    r = get(url, timeout=60)
    if r.status_code != 200 or b"%PDF" not in r.content[:1024]:
        raise RuntimeError(f"download failed: HTTP {r.status_code}, {r.headers.get('content-type', '')}")
    path = OUT / "pdfs" / f"{name}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(r.content)
    doc = fitz.open(str(path))
    pages = [p.get_text() for p in doc]
    full = "".join(f"\n[page {i + 1}]\n{t}" for i, t in enumerate(pages))
    q = text_quality(full)
    if len(full) / max(1, len(pages)) < 250:
        q = "scanned (pictures of pages)"
    info = {"pages": len(pages), "kb": len(r.content) // 1024, "quality": q, "method": "PyMuPDF text",
            "path": str(path), "scanned": q != "english" and q != "hindi-unicode"}
    if info["scanned"]:
        t = time.time()
        ocr, st = ocr_pages(doc)
        info["method"] = (f"OCR (Tesseract, {min(40, len(pages))} pages, {time.time() - t:.0f}s) to find the right pages, "
                          f"then Gemini reads those page IMAGES: {st}")
        if ocr.strip():
            full = ocr
            info["quality_after"] = text_quality(ocr)
            pages = re.split(r"\n\[page \d+\]\n", ocr)[1:]
    return full, pages, info


def trim(pages, max_chars=24000):
    keep = []
    for i, t in enumerate(pages):
        low = t.lower()
        if i < 3 or any(k in low for k in KEYWORDS):
            keep.append(f"\n[page {i + 1}]\n{t}")
    s = "".join(keep)
    return s[:max_chars]


# ---------------------------------------------------------------- 4. extraction with proof
EXTRACT = """You read an Indian government recruitment notification (text below, may be Hindi/English, may contain OCR errors).
Fill this JSON. Use ONLY what the text says. If something is not in the text, use "" (never guess).
For every filled field in "proofs", copy the EXACT short line/phrase from the text (8-25 words, character for character)
that contains that value.
{"is_fresh_recruitment": true/false (a NEW job advertisement, not a result/answer key/admit card/corrigendum),
 "organisation": "", "post_name": "", "advt_no": "", "total_vacancies": "number or ''",
 "qualification": "short", "age_limit": "short", "fee": "short (general / reserved)",
 "start_date": "DD-MM-YYYY or ''", "last_date": "DD-MM-YYYY or ''", "exam_date": "",
 "official_website": "domain", "how_to_apply_steps": ["short steps from the text, max 6"],
 "documents": ["max 6"], "selection_process": "short",
 "proofs": {"total_vacancies": "", "last_date": "", "age_limit": "", "fee": "", "start_date": "", "qualification": ""}}

TEXT:
"""
REQUIRED = ["post_name", "last_date", "total_vacancies"]


DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def norm(s):
    s = str(s).lower().translate(DEV_DIGITS).replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip()


def digits(s):
    return [str(int(x)) for x in re.findall(r"\d+", str(s).translate(DEV_DIGITS))]


def fuzzy_find(q, text, need=0.85):
    """Best matching window of the text for quote q (OCR text has small errors). Returns (ratio, window)."""
    from difflib import SequenceMatcher
    if not q:
        return 0, ""
    if q in text:
        return 1.0, q
    n, best = len(q), (0, "")
    step = max(1, n // 6)
    for i in range(0, max(1, len(text) - n + 1), step):
        w = text[i:i + n]
        r = SequenceMatcher(None, q, w, autojunk=False).quick_ratio()
        if r > best[0] and r >= need - 0.1:
            r = SequenceMatcher(None, q, w, autojunk=False).ratio()
            if r > best[0]:
                best = (r, w)
    return best


def verify(data, text):
    """Every proof quote must be in the PDF text, and the field's numbers must be in its quote."""
    nt = norm(text)
    nt_nospace = nt.replace(" ", "")
    res = {}
    all_digits = set(digits(text))
    for field, quote in (data.get("proofs") or {}).items():
        val = data.get(field, "")
        if not val:
            continue
        q = norm(quote)
        ratio, window = fuzzy_find(q, nt) if not (q and q.replace(" ", "") in nt_nospace) else (1.0, q)
        found = ratio >= 0.85
        nums = digits(val)
        # the value's numbers must be in the PDF's own words (not only in Gemini's copy of them)
        # critical fields: the numbers must be in the quoted line itself; others (age 18-25 is often two lines):
        # anywhere in the PDF text
        pool = digits(window) if field in ("total_vacancies", "last_date") else all_digits
        nums_ok = all(n in pool for n in nums) if nums else True
        tag = "✅" if ratio == 1.0 else f"✅ (~{ratio:.0%} match, OCR)"
        res[field] = tag if found and nums_ok else ("❌ quote not in PDF" if not found else "❌ number not in PDF text")
    return res


CRITICAL = ["total_vacancies", "last_date"]


def page_images(path, idx, dpi=110):
    import pymupdf as fitz
    doc = fitz.open(path)
    return [doc[i].get_pixmap(dpi=dpi).tobytes("png") for i in idx if i < len(doc)]


def extract_scanned(full, pages, info, tag):
    idx = [i for i, t in enumerate(pages) if i < 2 or any(k in t.lower() for k in KEYWORDS)][:8]
    imgs = page_images(info["path"], idx)
    prompt = EXTRACT.replace("TEXT:", "The notification pages are the IMAGES above (pages " +
                             ", ".join(str(i + 1) for i in idx) + "). Proof quotes: copy from the images.")
    data = gemini(prompt, tag, images=imgs)
    checks = verify(data, full)
    bad = [f for f in CRITICAL if data.get(f) and not checks.get(f, "").startswith("✅")]
    if bad:   # OCR could not confirm a critical number: a 2nd independent read of the images decides
        d2 = gemini(prompt, tag, images=imgs, temp=0.0)
        for f in bad:
            same = digits(d2.get(f)) == digits(data.get(f)) and digits(data.get(f))
            checks[f] = "✅ (2 image reads agree)" if same else f"❌ reads disagree ({data.get(f)} vs {d2.get(f)})"
    return data, checks, f"page images {[i + 1 for i in idx]}", sum(len(pages[i]) for i in idx), len(full)


def extract(full, pages, tag, info=None):
    if info and info.get("scanned"):
        return extract_scanned(full, pages, info, tag)
    trimmed = trim(pages)
    data = gemini(EXTRACT + trimmed, tag)
    used = "trimmed"
    checks = verify(data, full)
    missing = [f for f in REQUIRED if not data.get(f)]
    if (missing or any(v.startswith("❌") for v in checks.values())) and len(trimmed) < len(full) * 0.95:
        data2 = gemini(EXTRACT + full[:60000], tag)
        checks2 = verify(data2, full)
        if sum(v == "✅" for v in checks2.values()) > sum(v == "✅" for v in checks.values()):
            data, checks, used = data2, checks2, "full text (retry)"
    return data, checks, used, len(trimmed), len(full)


# ---------------------------------------------------------------- 5. scripts
SCRIPTS = """You write YouTube Shorts scripts in simple Hindi (Devanagari) for a faceless government-job update channel.
Use ONLY the facts in DATA. If a fact is not in DATA, do not mention it (do NOT say which states' candidates can apply
unless DATA says so; do not guess age, fee or dates). Never promise jobs, never say "guaranteed",
never ask for money, never invent dates or numbers. Numbers as digits. Mention the official website once.
Voice scripts are read by an AI voice: no emoji, no hashtags, no English instructions. Last sentence of every voice:
"ऐसी ही सरकारी नौकरी अपडेट के लिए चैनल सब्सक्राइब करें।"
Titles (Hinglish ok, max 90 chars) follow: exam/post + year + what + number + who can apply, e.g.
"UP Police Bharti 2026 | 2954 पद | 12वीं पास | Form कब तक?".
Each video has 3-6 slides; a slide = {"head": "max 6 words", "lines": ["max 4 short lines, max 7 words each"]}.
The first slide is the hook: big number or the key fact.

Return JSON {"alert": V, "eligibility": V, "how_to_apply": V, "reminder": V} where V = {"title": "", "voice": "", "slides": []}
- alert: new notification out (voice 45-65 words)
- eligibility: who can apply — qualification, age, fee + documents to keep ready (voice 90-115 words)
- how_to_apply: step by step how to fill the form, from the steps in DATA (voice 100-130 words)
- reminder: last date reminder, "आखिरी मौका" style (voice 40-55 words)

DATA:
"""

QUIZ = """From these Government of India press releases (PIB, Hindi), pick ONE fact that suits a competitive-exam
current-affairs question (SSC/Railway/Police level): a scheme, a first, a number, a place, an appointment.
Write one MCQ in Hindi. The answer MUST be stated in the release text; copy the exact supporting phrase as proof
(character for character, 6-25 words).
Return JSON {"question": "max 18 words", "options": ["A","B","C","D"] (short), "answer_index": 0-3,
"explain": "one short sentence", "proof": "", "release_title": "",
"title": "YouTube title, e.g. 'Current Affairs 2026 | SSC, Railway के लिए ज़रूरी प्रश्न'",
"voice": "Hindi voice script 35-50 words: reads the question and the 4 options, then says 'तीन, दो, एक' then the answer and the one-line reason, then: 'रोज़ ऐसे प्रश्नों के लिए चैनल सब्सक्राइब करें।'"}

RELEASES:
"""

NAV = """You control a browser on an Indian government recruitment website. GOAL: reach the page where a candidate
{goal}. Below are the clickable elements visible now (index: text). Pick the ONE element to click next.
If the current page already IS that page (it shows a login/registration number/roll number form or the list of
admit cards/results), answer done=true.
Never pick an element listed under ALREADY TRIED. If a menu opened, pick the matching item inside it.
Return JSON {{"done": false, "index": 0, "why": "short", "hindi_step": "short instruction for viewers in Devanagari Hindi (English button names may stay in English), e.g. 'होमपेज पर Admit Card पर क्लिक करें'"}}

ALREADY TRIED (page did not change): {tried}

PAGE TITLE: {title}
ELEMENTS:
{elements}"""


# ---------------------------------------------------------------- admit card walkthrough (real screenshots)
def walkthrough(site, goal, tag, steps=6):
    from playwright.sync_api import sync_playwright
    import hashlib
    shots, tried = [], []
    chrome = shutil.which("google-chrome") or os.environ.get("CHROME_PATH") or shutil.which("chromium")
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        ctx = b.new_context(viewport={"width": 1280, "height": 1000}, user_agent=UA["User-Agent"], locale="hi-IN")
        pg = ctx.new_page()
        pg.goto(site, timeout=45000, wait_until="domcontentloaded")
        pg.wait_for_timeout(5000)
        for step in range(steps):
            els = pg.evaluate("""() => {
              const out = []; const seen = new Set();
              for (const e of document.querySelectorAll('a, button, [role=button], [onclick]')) {
                const r = e.getBoundingClientRect(); const t = (e.innerText || e.title || '').trim().replace(/\\s+/g,' ');
                if (!t || t.length > 80 || r.width < 8 || r.height < 8 || r.bottom < 0 || r.top > window.innerHeight
                    || r.right < 0 || r.left > window.innerWidth) continue;
                const k = t + Math.round(r.top); if (seen.has(k)) continue; seen.add(k);
                out.push({t, x: r.left, y: r.top, w: r.width, h: r.height});
                if (out.length >= 120) break; }
              return out; }""")
            png = OUT / "shots" / f"{tag}_{step}.png"
            png.parent.mkdir(parents=True, exist_ok=True)
            pg.screenshot(path=str(png))
            listing = "\n".join(f"{i}: {e['t']}" for i, e in enumerate(els))
            ans = gemini(NAV.format(goal=goal, title=pg.title(), elements=listing, tried=", ".join(tried) or "none"), tag)
            if ans.get("done") or not els:
                shots.append({"png": png, "box": None, "step": ans.get("hindi_step") or "यहाँ अपना विवरण भरें", "done": True})
                break
            i = int(ans.get("index", 0))
            if not 0 <= i < len(els):
                break
            e = els[i]
            if e["t"] in tried:
                break
            before = (pg.url, hashlib.md5(png.read_bytes()).hexdigest())
            pages_before = len(ctx.pages)
            try:
                pg.mouse.click(e["x"] + e["w"] / 2, e["y"] + e["h"] / 2)
                pg.wait_for_timeout(5000)
            except Exception as ex:
                log(f"    click failed: {ex}")
                break
            if len(ctx.pages) > pages_before:   # opened in a new tab
                pg = ctx.pages[-1]
                pg.wait_for_timeout(4000)
            after = (pg.url, hashlib.md5(pg.screenshot()).hexdigest())
            if after == before:
                tried.append(e["t"])
                log(f"    step {step + 1}: «{e['t']}» changed nothing — trying something else")
                continue
            shots.append({"png": png, "box": e, "step": ans.get("hindi_step", ""), "clicked": e["t"]})
            log(f"    step {step + 1}: click «{e['t']}» — {ans.get('why', '')}")
        b.close()
    return shots


# ---------------------------------------------------------------- rendering
THEMES = [
    {"bg": "#0f172a", "card": "#1e293b", "acc": "#f59e0b", "acc2": "#22c55e", "fg": "#ffffff"},   # navy + amber
    {"bg": "#fff7ed", "card": "#ffffff", "acc": "#dc2626", "acc2": "#2563eb", "fg": "#111827"},   # paper + red
    {"bg": "#052e2b", "card": "#0b4a44", "acc": "#facc15", "acc2": "#38bdf8", "fg": "#ffffff"},   # teal + yellow
]


def font_css():
    base = FONTS.resolve().as_uri()
    return (f"@font-face{{font-family:Mukta;font-weight:400;src:url('{base}/Mukta-Regular.ttf')}}"
            f"@font-face{{font-family:Mukta;font-weight:600;src:url('{base}/Mukta-SemiBold.ttf')}}"
            f"@font-face{{font-family:Mukta;font-weight:800;src:url('{base}/Mukta-ExtraBold.ttf')}}")


def slides_html(slides, theme, source, kind):
    th = theme
    css = f"""{font_css()}
*{{margin:0;padding:0;box-sizing:border-box}} html,body{{width:{W}px;height:{H}px;overflow:hidden}}
body{{font-family:Mukta,sans-serif;background:{th['bg']};color:{th['fg']};position:relative}}
.brand{{position:absolute;top:110px;left:60px;font-size:40px;font-weight:800;background:{th['acc']};color:#111;
 padding:8px 26px 2px;border-radius:12px;z-index:5}}
.ai{{position:absolute;top:118px;right:60px;font-size:30px;font-weight:600;border:2px solid {th['fg']};opacity:.8;
 padding:4px 18px 0;border-radius:30px;z-index:5}}
.src{{position:absolute;bottom:430px;left:60px;right:60px;font-size:32px;opacity:.75;z-index:5}}
.prog{{position:absolute;top:0;left:0;height:12px;background:{th['acc']};z-index:9}}
.slide{{position:absolute;left:60px;right:60px;top:300px;bottom:500px;display:flex;flex-direction:column;
 justify-content:center;opacity:0}}
.head{{font-size:96px;font-weight:800;line-height:1.12;margin-bottom:40px;color:{th['fg']}}}
.head.big{{font-size:150px;color:{th['acc']}}}
.line{{font-size:60px;font-weight:600;line-height:1.3;background:{th['card']};border-left:14px solid {th['acc']};
 padding:20px 30px 12px;border-radius:18px;margin:12px 0;opacity:0}}
.opt{{font-size:62px;font-weight:700;background:{th['card']};padding:22px 34px 14px;border-radius:22px;margin:14px 0;
 border:5px solid transparent}}
.opt.right{{border-color:{th['acc2']};background:{th['acc2']};color:#fff}}
.count{{font-size:260px;font-weight:800;color:{th['acc']};text-align:center}}
.shot{{position:absolute;left:40px;right:40px;top:300px;height:820px;background-size:contain;background-repeat:no-repeat;
 background-position:center top;border-radius:20px;opacity:0;overflow:visible}}
.ring{{position:absolute;border:10px solid #ff1f1f;border-radius:20px;box-shadow:0 0 0 6px rgba(255,255,255,.6)}}
.cap{{position:absolute;left:60px;right:60px;top:1150px;font-size:62px;font-weight:800;line-height:1.2;opacity:0;
 background:{th['acc']};color:#111;padding:20px 30px 10px;border-radius:20px}}
"""
    body = [f"<div class='prog' id='prog'></div><div class='brand'>जॉब अलर्ट (नमूना)</div>"
            f"<div class='ai'>AI आवाज़</div><div class='src'>स्रोत: {html.escape(source)}</div>"]
    for i, s in enumerate(slides):
        if s.get("shot"):
            sh = s["shot"]
            uri = Path(sh["png"]).resolve().as_uri()
            ring = ""
            if sh.get("box"):
                # screenshot 1280x1000 is drawn at width 1000 (scale .78125) inside the 1000px-wide box
                sc = 1000 / 1280
                b = sh["box"]
                ring = (f"<div class='ring' style='left:{b['x'] * sc - 12:.0f}px;top:{b['y'] * sc - 12:.0f}px;"
                        f"width:{b['w'] * sc + 24:.0f}px;height:{b['h'] * sc + 24:.0f}px'></div>")
            body.append(f"<div class='shot' id='s{i}' style=\"background-image:url('{uri}')\">{ring}</div>"
                        f"<div class='cap' id='c{i}'>{html.escape(s.get('head', ''))}</div>")
            continue
        head = html.escape(s.get("head", ""))
        big = " big" if i == 0 and len(s.get("head", "")) <= 14 else ""
        inner = f"<div class='head{big}'>{head}</div>"
        if s.get("options"):
            inner += "".join(f"<div class='opt' id='o{i}_{k}'>{'ABCD'[k]}. {html.escape(o)}</div>"
                             for k, o in enumerate(s["options"]))
        elif s.get("count"):
            inner = f"<div class='count' id='n{i}'>3</div>"
        else:
            inner += "".join(f"<div class='line' id='l{i}_{k}'>{html.escape(t)}</div>" for k, t in enumerate(s.get("lines", [])[:4]))
        body.append(f"<div class='slide' id='s{i}'>{inner}</div>")
    return css, "".join(body)


def render(slides, voice_wav, voice_secs, out_mp4, theme, source, kind, answer_index=None):
    from playwright.sync_api import sync_playwright
    total = max(10.0, voice_secs + 1.0)
    # slide timing: weighted by text length (quiz: question+options get most, count 3s, answer 4s)
    weights = []
    for s in slides:
        if s.get("count"):
            weights.append(None)
        else:
            weights.append(max(2.0, len(s.get("head", "")) / 8 + sum(len(t) for t in s.get("lines", [])) / 12
                               + (8 if s.get("options") else 0) + (4 if s.get("shot") else 0)))
    fixed = sum(3.0 for w in weights if w is None)
    scale = (total - fixed) / sum(w for w in weights if w)
    starts, t = [], 0.0
    for w in weights:
        starts.append(t)
        t += 3.0 if w is None else w * scale
    starts.append(total)
    css, body = slides_html(slides, theme, source, kind)
    js = f"""
const S = {json.dumps(starts)}; const N = {len(slides)}; const TOTAL = {total}; const ANS = {json.dumps(answer_index)};
const ease = x => 1 - Math.pow(1 - Math.max(0, Math.min(1, x)), 3);
window.setT = function(t) {{
  document.getElementById('prog').style.width = (100 * t / TOTAL) + '%';
  for (let i = 0; i < N; i++) {{
    const a = S[i], b = S[i + 1], el = document.getElementById('s' + i); if (!el) continue;
    const on = t >= a && t < b; const p = ease((t - a) / 0.35);
    el.style.opacity = on ? p : 0; el.style.transform = `translateY(${{(1 - p) * 60}}px)`;
    const cap = document.getElementById('c' + i);
    if (cap) {{ const q = ease((t - a - 0.6) / 0.4); cap.style.opacity = on ? q : 0; }}
    for (let k = 0; k < 4; k++) {{
      const l = document.getElementById('l' + i + '_' + k); if (!l) continue;
      const q = ease((t - a - 0.4 - k * Math.min(1.2, (b - a - 1) / 4)) / 0.35);
      l.style.opacity = on ? q : 0; l.style.transform = `translateX(${{(1 - q) * -80}}px)`; }}
    const n = document.getElementById('n' + i); if (n) n.textContent = Math.max(1, 3 - Math.floor(t - a));
    if (ANS !== null && i === N - 1) for (let k = 0; k < 4; k++) {{
      const o = document.getElementById('o' + i + '_' + k); if (o) o.className = 'opt' + (k === ANS ? ' right' : ''); }}
  }}
}};"""
    page = f"<!doctype html><html lang='hi'><head><meta charset='utf-8'><style>{css}</style></head><body>{body}<script>{js}\nwindow.setT(0)</script></body></html>"
    chrome = shutil.which("google-chrome") or os.environ.get("CHROME_PATH") or shutil.which("chromium")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "p.html").write_text(page, encoding="utf-8")
        with sync_playwright() as pw:
            b = pw.chromium.launch(executable_path=chrome, args=["--no-sandbox", "--hide-scrollbars"])
            pg = b.new_page(viewport={"width": W, "height": H})
            pg.goto((tmp / "p.html").as_uri())
            pg.evaluate("document.fonts.ready")
            for i in range(int(total * FPS)):
                pg.evaluate(f"window.setT({i / FPS})")
                pg.screenshot(path=str(tmp / f"f{i:04d}.jpg"), type="jpeg", quality=85)
            b.close()
        tracks = sorted(MUSIC.glob("*.mp3"))
        cmd = [ffmpeg(), "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(tmp / "f%04d.jpg")]
        if voice_wav:
            cmd += ["-i", str(voice_wav)]
        if tracks:
            cmd += ["-stream_loop", "-1", "-i", str(random.choice(tracks))]
        fc = []
        if voice_wav and tracks:
            fc = ["-filter_complex", "[2:a]volume=0.10[m];[1:a][m]amix=inputs=2:normalize=0:duration=longest[a]",
                  "-map", "0:v", "-map", "[a]"]
        elif voice_wav:
            fc = ["-map", "0:v", "-map", "1:a"]
        cmd += fc + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "22", "-c:a", "aac", "-b:a", "128k",
                     "-t", f"{total:.2f}", "-movflags", "+faststart", str(out_mp4)]
        subprocess.run(cmd, check=True)
    return total


# ---------------------------------------------------------------- main
def make_video(kind, v, theme, source, extra_slides=None, answer_index=None):
    t = time.time()
    out = OUT / "videos" / f"{len(list((OUT / 'videos').glob('*.mp4'))) + 1}_{kind}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    voice = v.get("voice", "")
    wav = OUT / "videos" / f"{kind}.wav"
    secs = tts(voice, wav, kind) if not OFFLINE else 0
    slides = extra_slides or v.get("slides", [])
    total = render(slides, wav if not OFFLINE else None, secs or 20, out, theme, source, kind, answer_index)
    wav.unlink(missing_ok=True)
    log(f"### {out.name}\n- Title: **{v.get('title', '')}**\n- Length: {total:.0f}s · made in {time.time() - t:.0f}s · "
        f"Gemini cost: ₹{COST.get(kind, 0) + COST.get(kind + ' (voice)', 0):.2f} "
        f"(voice ₹{COST.get(kind + ' (voice)', 0):.2f})\n- Voice script: {voice}\n")
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    log(f"# Sarkari naukri Shorts — dry run ({time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())})\n")
    log("Nothing was posted anywhere. Costs are Gemini only.\n")
    cands, pib = probe_sources()
    (OUT / "candidates.json").write_text(json.dumps(cands, ensure_ascii=False, indent=1))

    # ---- pick notifications
    log("## 2. Notification PDFs read\n")
    if OFFLINE:
        picks = [c for c in cands if c.get("url", "").lower().endswith(".pdf")][:3]
    else:
        listing = "\n".join(f"{i}: [{c['src']}] {c['title']} {c.get('date', '')}" for i, c in enumerate(cands))
        ans = gemini("Below are recent notices from Indian government recruitment websites. Pick up to 4 that are most "
                     "likely a NEW recruitment advertisement/notification (vacancies, apply online) — NOT results, "
                     "answer keys, admit cards, interview lists or corrigenda. Prefer BIG popular recruitments (police, "
                     "constable, SSC, railway, teacher, clerk — many posts) and different websites.\n"
                     'Return JSON {"picks": [index, ...]}\n\n' + listing, "picking")
        picks = [cands[i] for i in ans.get("picks", []) if isinstance(i, int) and 0 <= i < len(cands)]
    results = []
    for n, c in enumerate(picks):
        log(f"### PDF {n + 1}: {c['title']} ({c['src']})\n- {c['url']}")
        try:
            full, pages, info = pdf_text(c["url"], f"pdf{n + 1}")
            log(f"- {info['pages']} pages, {info['kb']} KB · text: **{info['quality']}** · method: {info['method']}"
                + (f" → after OCR: {info.get('quality_after')}" if info.get("quality_after") else ""))
            (OUT / "pdfs" / f"pdf{n + 1}.txt").write_text(full)
            if OFFLINE:
                log(f"- trimmed: {len(trim(pages)):,} of {len(full):,} characters\n")
                continue
            data, checks, used, tlen, flen = extract(full, pages, f"reading pdf{n + 1}", info)
            log(f"- trimmed to {tlen:,} of {flen:,} characters ({100 - 100 * tlen // max(1, flen)}% cut) · used: {used}")
            log(f"- fresh recruitment: {data.get('is_fresh_recruitment')} · post: {data.get('post_name')} · "
                f"vacancies: {data.get('total_vacancies')} · last date: {data.get('last_date')}")
            log("- proof checks: " + (", ".join(f"{k} {v}" for k, v in checks.items()) or "none"))
            log(f"- cost: ₹{COST.get(f'reading pdf{n + 1}', 0):.2f}\n")
            (OUT / f"extract_pdf{n + 1}.json").write_text(json.dumps({"source": c, "data": data, "checks": checks},
                                                                    ensure_ascii=False, indent=1))
            results.append((c, data, checks))
        except Exception as e:
            log(f"- FAILED: {e}\n")

    if OFFLINE:
        sample = {"title": "TEST", "voice": "", "slides": [
            {"head": "2954 पद", "lines": ["UP Police भर्ती 2026", "12वीं पास कर सकते हैं आवेदन"]},
            {"head": "आयु सीमा", "lines": ["18 से 22 वर्ष", "आरक्षित वर्ग को छूट"]}]}
        make_video("offline_test", sample, THEMES[0], "uppbpb.gov.in")
        return

    def score(r):
        c, d, ch = r
        proven = all(d.get(f) and ch.get(f, "").startswith("✅") for f in CRITICAL)
        try:
            vac = int((digits(d.get("total_vacancies")) or ["0"])[0])
        except ValueError:
            vac = 0
        return (bool(d.get("is_fresh_recruitment")), proven, vac)
    results.sort(key=score, reverse=True)
    if not results:
        log("No notification could be read — videos 1-4 skipped.")
    else:
        c, data, checks = results[0]
        bad = [k for k, v in checks.items() if not v.startswith("✅")]
        if any(f in bad for f in CRITICAL):
            log("**No notification had proven vacancies AND last date — the real bot would SKIP. "
                "Dry run continues with the best one so you can see the videos.**")
        log(f"## 3. Videos\nNotification used: **{data.get('post_name')}** ({c['src']}). "
            f"Unproven fields left out of the scripts: {', '.join(bad) or 'none'}\n")
        safe = {k: v for k, v in data.items() if k not in bad and k != "proofs"}
        src = data.get("official_website") or re.sub(r"^https?://([^/]+).*", r"\1", c["url"])
        sc = gemini(SCRIPTS + json.dumps(safe, ensure_ascii=False), "scripts", temp=0.5)
        (OUT / "scripts.json").write_text(json.dumps(sc, ensure_ascii=False, indent=1))
        for i, kind in enumerate(["alert", "eligibility", "how_to_apply", "reminder"]):
            try:
                make_video(kind, sc[kind], THEMES[i % 3], src)
            except Exception as e:
                log(f"### {kind}: FAILED — {e}\n{traceback.format_exc()[-400:]}")

    # ---- admit card walkthrough on a real site
    for site, goal in [("https://ssc.gov.in/", "downloads the ADMIT CARD for an exam"),
                       ("https://upsssc.gov.in/", "downloads the ADMIT CARD (प्रवेश पत्र)"),
                       ("https://bpsc.bihar.gov.in/", "downloads the ADMIT CARD")]:
        log(f"### Admit-card walkthrough on {site}")
        try:
            shots = walkthrough(site, goal, "admit_card")
            if len(shots) < 2:
                log("- not enough steps found — trying the next site\n")
                continue
            steps = [s["step"] for s in shots]
            v = gemini("Write a Hindi YouTube Shorts voice script (60-90 words) that walks students through these steps "
                       f"to download an admit card on {site} (official website). Steps seen on the real site:\n"
                       + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps)) +
                       "\nWrite in Devanagari Hindi (button names like Admit Card may stay in English letters). "
                       "Start with a hook like 'Admit card कैसे डाउनलोड करें? बस इतने स्टेप'. Say the website name. "
                       "Do not repeat a step. No emoji. End with 'ऐसी ही जानकारी के लिए चैनल सब्सक्राइब करें।' "
                       'Return JSON {"title": "max 90 chars", "voice": ""}', "admit_card")
            slides = [{"head": "Admit Card कैसे डाउनलोड करें?", "lines": [re.sub(r"^https?://|/$", "", site)]}]
            slides += [{"shot": s, "head": f"Step {i + 1}: {s['step']}"} for i, s in enumerate(shots)]
            make_video("admit_card", v, THEMES[1], re.sub(r"^https?://|/$", "", site), extra_slides=slides)
            break
        except Exception as e:
            log(f"- FAILED: {type(e).__name__}: {str(e)[:150]}\n")

    # ---- prep quiz from PIB
    log("### Prep question (PIB current affairs)")
    try:
        if not pib:
            raise RuntimeError("PIB feed empty/unreachable")
        txt = "\n\n".join(f"TITLE: {p['title']}\nTEXT: {p['text'][:600]}" for p in pib[:15])
        q = gemini(QUIZ + txt, "prep_quiz", temp=0.4)
        ok = norm(q.get("proof", "")) in norm(txt) and q.get("proof")
        log(f"- answer proof found in PIB text: {'✅' if ok else '❌ (would be SKIPPED in the real bot)'}")
        slides = [{"head": q["question"], "options": q["options"]}, {"count": True},
                  {"head": "सही उत्तर", "options": q["options"]}]
        slides[2]["lines"] = []
        make_video("prep_quiz", q, THEMES[2], "pib.gov.in", extra_slides=slides,
                   answer_index=int(q.get("answer_index", 0)))
        log(f"- answer: {q['options'][int(q.get('answer_index', 0))]} · reason: {q.get('explain')}\n")
    except Exception as e:
        log(f"- FAILED: {e}\n")

    log("## Cost summary (Gemini, ₹)\n")
    for k, v in sorted(COST.items()):
        log(f"- {k}: ₹{v:.2f}")
    log(f"- **total: ₹{sum(COST.values()):.2f}** · run time {time.time() - T0:.0f}s")


if __name__ == "__main__":
    try:
        main()
    finally:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "report.md").write_text("\n".join(LOG))
