"""Render post images: HTML/CSS template -> PNG via headless Chrome (correct Hindi shaping)."""

import html
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .config import FONTS, CATEGORIES, PAGE_NAME

W, H = 1080, 1350  # 4:5 portrait, best size for Facebook/Instagram feed

CHROME_CANDIDATES = [
    os.environ.get("CHROME_PATH", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
]


def _chrome():
    for c in CHROME_CANDIDATES:
        if c and (Path(c).exists() or shutil.which(c)):
            return c
    raise RuntimeError("Chrome/Edge not found. Set CHROME_PATH.")


def _font_css():
    base = FONTS.resolve().as_uri()
    return f"""
@font-face {{ font-family: Mukta; font-weight: 400; src: url('{base}/Mukta-Regular.ttf'); }}
@font-face {{ font-family: Mukta; font-weight: 600; src: url('{base}/Mukta-SemiBold.ttf'); }}
@font-face {{ font-family: Mukta; font-weight: 800; src: url('{base}/Mukta-ExtraBold.ttf'); }}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: {W}px; height: {H}px; overflow: hidden; }}
body {{ font-family: Mukta, 'Nirmala UI', sans-serif; }}
.emoji {{ font-family: 'Noto Color Emoji', 'Segoe UI Emoji', sans-serif; }}
"""


def _headline_size(text: str, big=96, small=62) -> int:
    n = len(text)
    if n <= 30:
        return big
    if n >= 90:
        return small
    return int(big - (big - small) * (n - 30) / 60)


# ---------------------------------------------------------------- template
# One consistent "news card" (the format big Indian news pages use):
#   photo on top (symbolic stock photo) | bold headline below with yellow-highlighted key words.

PHOTO_H = 600


def _highlight(headline_esc: str, phrase: str) -> str:
    phrase = html.escape(phrase.strip())
    if phrase and phrase in headline_esc:
        return headline_esc.replace(phrase, f'<span class="hl">{phrase}</span>', 1)
    return headline_esc


def _is_tall(photo) -> bool:
    """True when cropping to the wide photo area would cut too much (portrait / square photos)."""
    if not photo:
        return False
    try:
        from PIL import Image
        with Image.open(photo) as im:
            w, h = im.size
        return w / h < 1.2        # the photo area is 1080x760 (1.42 wide)
    except Exception:
        return False


def _summary(post) -> str:
    """3 short summary points on the image (older posts without points fall back to the subline)."""
    pts = [str(p).strip().rstrip("।.") for p in (post.get("points") or []) if str(p).strip()][:3]
    if pts:
        return '<ul class="pts">' + "".join(f"<li>{html.escape(p)}</li>" for p in pts) + "</ul>"
    sub = post.get("subline", "")
    return f'<div class="sub">{html.escape(sub)}</div>' if sub else ""


def news_card(v):
    label = f"""<div class="shade"></div><div class="symbolic">{v['credit'] or 'प्रतीकात्मक चित्र'}</div>"""
    if v["photo"] and v["fit"]:   # tall/square photo: show it whole on a blurred, darkened copy (no cut-off heads)
        visual = f"""<div class="photo" style="overflow:hidden"><div class="blur" style="background-image:url('{v['photo']}')"></div></div>
<div class="photo whole" style="background-image:url('{v['photo']}')"></div>{label}"""
    elif v["photo"]:
        visual = f"""<div class="photo" style="background-image:url('{v['photo']}')"></div>{label}"""
    else:  # no photo: category colour + big icon
        visual = f"""<div class="photo" style="background:radial-gradient(circle at 70% 40%, {v['accent']} 0%, #101010 75%)"></div>
<div class="bigicon emoji">{v['emoji']}</div>"""
    css = f"""
body {{ background: #0b0b0b; color: #fff; }}
.photo {{ position: absolute; top: 0; left: 0; right: 0; height: {PHOTO_H}px; background-size: cover; background-position: center; }}
.blur {{ position: absolute; inset: -80px; background-size: cover; background-position: center; filter: blur(30px) brightness(.5); }}
.whole {{ background-size: contain; background-repeat: no-repeat; }}
.shade {{ position: absolute; top: {PHOTO_H - 260}px; left: 0; right: 0; height: 260px; background: linear-gradient(rgba(11,11,11,0), #0b0b0b); }}
.symbolic {{ position: absolute; top: {PHOTO_H - 56}px; right: 40px; max-width: 760px; font-size: 20px; color: rgba(255,255,255,.75);
            white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.bigicon {{ position: absolute; top: 170px; width: 100%; text-align: center; font-size: 300px; opacity: .9; }}
.logo {{ position: absolute; top: 40px; left: 40px; display: flex; align-items: stretch; border-radius: 10px; overflow: hidden;
        box-shadow: 0 6px 24px rgba(0,0,0,.35); }}
.logo .a {{ background: #e11d2a; padding: 10px 20px 6px; font-size: 40px; font-weight: 800; }}
.logo .b {{ background: #fff; color: #e11d2a; padding: 10px 18px 6px; font-size: 40px; font-weight: 800; }}
.tag {{ position: absolute; top: 46px; right: 40px; background: rgba(0,0,0,.55); border: 2px solid rgba(255,255,255,.7);
       padding: 6px 22px 2px; border-radius: 40px; font-size: 30px; font-weight: 600; }}
.panel {{ position: absolute; top: {PHOTO_H - 40}px; left: 0; right: 0; bottom: 96px; padding: 0 56px; display: flex; flex-direction: column; justify-content: center; }}
.toprow {{ display: flex; align-items: center; gap: 24px; margin-bottom: 18px; }}
.bar {{ width: 120px; height: 10px; background: #e11d2a; border-radius: 6px; flex: none; }}
.loc {{ font-size: 32px; font-weight: 600; color: #ffd400; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.head {{ font-size: {v['hsize']}px; font-weight: 800; line-height: 1.28; }}
.hl {{ color: #111; background: #ffd400; padding: 0 10px; border-radius: 6px; box-decoration-break: clone; -webkit-box-decoration-break: clone; }}
.sub {{ margin-top: 22px; font-size: 34px; line-height: 1.4; color: #c9c9c9; }}
.pts {{ margin-top: 24px; list-style: none; }}
.pts li {{ font-size: 35px; line-height: 1.32; color: #e6e6e6; padding-left: 40px; position: relative; margin-bottom: 10px; }}
.pts li::before {{ content: ""; position: absolute; left: 4px; top: 17px; width: 16px; height: 16px; background: #ffd400; border-radius: 4px; }}
.cta {{ margin-top: 20px; align-self: flex-start; background: #e11d2a; color: #fff; font-size: 31px; font-weight: 600;
       padding: 8px 26px 4px; border-radius: 40px; }}
.foot {{ position: absolute; left: 0; right: 0; bottom: 0; height: 96px; border-top: 1px solid #262626; display: flex;
        align-items: center; justify-content: space-between; padding: 0 56px; font-size: 27px; color: #9a9a9a; }}
.foot b {{ color: #fff; font-weight: 600; }}
"""
    body = f"""{visual}
<div class="logo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>
<div class="tag"><span class="emoji">{v['emoji']}</span> {v['label']}</div>
<div class="panel"><div class="toprow"><div class="bar"></div>{f'<div class="loc"><span class="emoji">📍</span> {v["location"]}</div>' if v['location'] else ''}</div><div class="head">{v['headline']}</div>
{v['summary']}
<div class="cta"><span class="emoji">👆</span> पूरी ख़बर ऊपर कैप्शन में पढ़ें</div></div>
<div class="foot"><div>स्रोत: <b>{v['source']}</b></div><div>{v['date']}</div><div>Follow करें <span class="emoji">🔔</span></div></div>"""
    return css, body


TEMPLATES = [news_card]


def render(item, post, template_index: int, out_path: Path, date_text: str, photo: Path | None = None) -> Path:
    label, emoji, accent = CATEGORIES.get(item["category"], ("ख़बर", "📰", "#e65100"))
    esc = html.escape
    v = {
        "brand": esc(PAGE_NAME), "date": esc(date_text), "label": esc(label), "emoji": emoji,
        "accent": accent, "headline": _highlight(esc(post["headline"]), post.get("highlight", "")),
        "subline": esc(post.get("subline", "")), "source": esc(item["source"]),
        "location": esc(post.get("location", "")),
        "credit": esc(f"📷 फ़ाइल फोटो · {post['_photo_credit']}") if post.get("_photo_credit") else "",
        "hsize": _headline_size(post["headline"], big=80, small=60),
        "summary": _summary(post),
        "photo": Path(photo).resolve().as_uri() if photo else "",
        "fit": _is_tall(photo),
    }
    css, body = TEMPLATES[template_index % len(TEMPLATES)](v)
    page = f"<!doctype html><html lang='hi'><head><meta charset='utf-8'><style>{_font_css()}{css}</style></head><body>{body}</body></html>"
    return _shoot(page, out_path)


def _shoot(page: str, out_path: Path) -> Path:
    """HTML -> PNG/JPEG via headless Chrome."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        html_file = Path(tmp) / "post.html"
        html_file.write_text(page, encoding="utf-8")
        subprocess.run([
            _chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
            "--force-device-scale-factor=1", f"--window-size={W},{H}",
            f"--user-data-dir={Path(tmp) / 'profile'}",
            f"--screenshot={(Path(tmp) / 'shot.png').resolve()}", html_file.resolve().as_uri(),
        ], check=True, capture_output=True, timeout=120)
        shot = Path(tmp) / "shot.png"
        if not shot.exists():
            raise RuntimeError(f"Screenshot failed for {out_path.name}")
        if out_path.suffix.lower() in (".jpg", ".jpeg"):
            # JPEG keeps the repo small (~5x smaller than PNG); Facebook re-compresses anyway
            from PIL import Image
            Image.open(shot).convert("RGB").save(out_path, "JPEG", quality=90, optimize=True, progressive=True)
        else:
            shutil.copyfile(shot, out_path)
    return out_path


# ---------------------------------------------------------------- 'आज का सवाल' card
def _emoji_spans(text: str) -> str:
    """Wrap emoji in the emoji font (Mukta has none)."""
    import re
    return re.sub(r"([🌀-🫿☀-➿]️?)", r'<span class="emoji">\g<1></span>', text)


def render_quiz(q: dict, out_path: Path, date_text: str) -> Path:
    """Bright yellow question card — looks different from the news cards on purpose."""
    esc = html.escape
    question = esc(q["question"])
    n = len(q["question"])
    qsize = 92 if n <= 40 else 80 if n <= 60 else 68
    opts = q.get("options") or []
    opts_html = ""
    if opts:
        opts_html = '<div class="opts">' + "".join(
            f'<div class="opt"><b>{"ABCD"[i]}</b>{esc(o)}</div>' for i, o in enumerate(opts)) + "</div>"
    css = f"""
body {{ background: #ffd400; color: #111; position: relative; }}
.bg {{ position: absolute; right: -60px; bottom: 120px; font-size: 520px; opacity: .13; transform: rotate(-12deg); }}
.logo {{ position: absolute; top: 44px; left: 48px; display: flex; border-radius: 10px; overflow: hidden;
        box-shadow: 0 6px 20px rgba(0,0,0,.18); }}
.logo .a {{ background: #e11d2a; color: #fff; padding: 10px 20px 6px; font-size: 40px; font-weight: 800; }}
.logo .b {{ background: #fff; color: #e11d2a; padding: 10px 18px 6px; font-size: 40px; font-weight: 800; }}
.date {{ position: absolute; top: 58px; right: 52px; font-size: 30px; font-weight: 600; color: #5a4a00; }}
.pill {{ position: absolute; top: 190px; left: 0; right: 0; text-align: center; }}
.pill span {{ display: inline-block; background: #111; color: #ffd400; font-size: 64px; font-weight: 800;
             padding: 14px 48px 6px; border-radius: 60px; transform: rotate(-2deg); }}
.main {{ position: absolute; top: 340px; bottom: 210px; left: 70px; right: 70px; display: flex; flex-direction: column;
        justify-content: center; }}
.q {{ font-size: {qsize}px; font-weight: 800; line-height: 1.3; text-align: center; }}
.opts {{ margin-top: 48px; display: grid; grid-template-columns: 1fr 1fr; gap: 22px; }}
.opt {{ background: #fff; border: 4px solid #111; border-radius: 22px; padding: 18px 22px 12px; font-size: 40px;
       font-weight: 600; box-shadow: 6px 6px 0 #111; }}
.opt b {{ display: inline-block; background: #e11d2a; color: #fff; border-radius: 12px; padding: 0 14px; margin-right: 14px; }}
.ask {{ position: absolute; bottom: 112px; left: 60px; right: 60px; text-align: center; font-size: 44px; font-weight: 800;
        line-height: 1.25; }}
.foot {{ position: absolute; left: 0; right: 0; bottom: 0; height: 88px; background: #111; color: #ffd400;
        display: flex; align-items: center; justify-content: center; font-size: 32px; font-weight: 600; }}
"""
    body = f"""<div class="bg emoji">{q.get('emoji', '❓')}</div>
<div class="logo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>
<div class="date">{esc(date_text)}</div>
<div class="pill"><span>आज का सवाल <span class="emoji" style="background:none;padding:0;font-size:60px">❓</span></span></div>
<div class="main"><div class="q">{question}</div>{opts_html}</div>
<div class="ask">{_emoji_spans(esc(q.get("challenge") or "आपका जवाब? 🤔"))}</div>
<div class="foot">सही जवाब कल • Follow करें <span class="emoji">&nbsp;🔔</span></div>"""
    page = f"<!doctype html><html lang='hi'><head><meta charset='utf-8'><style>{_font_css()}{css}</style></head><body>{body}</body></html>"
    return _shoot(page, out_path)
