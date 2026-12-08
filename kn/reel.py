"""9-second vertical news reel (1080x1920) from the same headline / points / photo as the photo post.

Timeline:  0-1s photo fades in (slow zoom all through) · 1-3s headline pops in word by word ·
           3-6.5s the 3 points slide in one by one · 6.8s "पूरी ख़बर कैप्शन में" · hold till 9s.
Frames: headless Chrome (Playwright) draws the page at each time t; ffmpeg joins them with music.
Facebook's Reels buttons/caption cover the right edge and the bottom ~25%, so text stays inside that safe area.
"""

import html
import json
import random
import subprocess
import tempfile
from pathlib import Path

from .config import ROOT, CATEGORIES
from .render import _font_css, _chrome, _emoji_spans

W, H, FPS, SECONDS = 1080, 1920, 25, 9.0
MUSIC = ROOT / "assets" / "music"


def _ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _page(v: dict) -> str:
    css = _font_css().replace("width: 1080px; height: 1350px;", f"width: {W}px; height: {H}px;")
    css += """
body { background: #0b0b0b; color: #fff; position: relative; }
.ph { position: absolute; left: 0; top: 0; width: 1080px; height: 1000px; overflow: hidden; }
.ph .img { position: absolute; inset: 0; background-size: cover; background-position: center; transform-origin: 50% 40%; }
.ph .blur { position: absolute; inset: -60px; background-size: cover; background-position: center; filter: blur(30px) brightness(.5); }
.ph .whole { background-size: contain; background-repeat: no-repeat; }
.shade { position: absolute; left: 0; right: 0; top: 640px; height: 380px; background: linear-gradient(rgba(11,11,11,0), #0b0b0b); }
.bigicon { position: absolute; top: 260px; width: 100%; text-align: center; font-size: 360px; }
.logo { position: absolute; top: 120px; left: 50px; display: flex; border-radius: 12px; overflow: hidden; box-shadow: 0 6px 24px rgba(0,0,0,.4); }
.logo .a { background: #e11d2a; padding: 10px 22px 4px; font-size: 46px; font-weight: 800; }
.logo .b { background: #fff; color: #e11d2a; padding: 10px 20px 4px; font-size: 46px; font-weight: 800; }
.tag { position: absolute; top: 128px; right: 50px; background: rgba(0,0,0,.6); border: 2px solid rgba(255,255,255,.75);
       padding: 6px 24px 0; border-radius: 40px; font-size: 34px; font-weight: 600; }
.panel { position: absolute; top: 900px; left: 60px; right: 120px; }
.loc { font-size: 36px; font-weight: 600; color: #ffd400; margin-bottom: 14px; }
.bar { width: 130px; height: 10px; background: #e11d2a; border-radius: 6px; margin-bottom: 20px; }
.head { font-size: VAR_HSIZEpx; font-weight: 800; line-height: 1.25; }
.w { display: inline-block; white-space: pre; }
.w.hl { color: #111; background: #ffd400; border-radius: 8px; padding: 0 10px; margin-right: 14px; }
.pts { margin-top: 30px; list-style: none; }
.pts li { font-size: 44px; line-height: 1.3; color: #ececec; padding-left: 44px; position: relative; margin-bottom: 14px; }
.pts li::before { content: ""; position: absolute; left: 4px; top: 18px; width: 18px; height: 18px; background: #ffd400; border-radius: 4px; }
.cta { margin-top: 22px; display: inline-block; background: #e11d2a; font-size: 38px; font-weight: 800; padding: 10px 30px 4px; border-radius: 50px; }
.src { position: absolute; left: 60px; bottom: 330px; font-size: 28px; color: #9a9a9a; }
.prog { position: absolute; left: 0; top: 0; height: 10px; background: #e11d2a; }
""".replace("VAR_HSIZE", str(v["hsize"]))
    if v["photo"]:
        fit = "whole" if v["tall"] else ""
        visual = (f'<div class="ph" id="ph">{"<div class=blur style=" + chr(34) + "background-image:url(" + v["photo"] + ")" + chr(34) + "></div>" if v["tall"] else ""}'
                  f'<div class="img {fit}" id="img" style="background-image:url({v["photo"]})"></div></div>')
    else:
        visual = (f'<div class="ph" id="ph" style="background: radial-gradient(circle at 50% 40%, {v["accent"]} 0, #0b0b0b 75%)">'
                  f'<div class="bigicon emoji" id="img">{v["emoji"]}</div></div>')
    words = "".join(f'<span class="w{" hl" if hl else ""}">{w}</span>' for w, hl in v["words"])
    pts = "".join(f"<li>{p}</li>" for p in v["points"])
    body = f"""{visual}<div class="shade"></div><div class="prog" id="prog"></div>
<div class="logo" id="logo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>
<div class="tag" id="tag"><span class="emoji">{v['emoji']}</span> {v['label']}</div>
<div class="panel"><div class="bar" id="bar"></div>{f'<div class="loc" id="loc"><span class="emoji">📍</span> {v["location"]}</div>' if v["location"] else ''}
<div class="head" id="head">{words}</div><ul class="pts" id="pts">{pts}</ul>
<div class="cta" id="cta"><span class="emoji">👆</span> पूरी ख़बर कैप्शन में पढ़ें</div></div>
<div class="src" id="src">स्रोत: {v['source']} · {v['date']}</div>"""
    js = """
const clamp = (x) => Math.max(0, Math.min(1, x));
const ease = (x) => 1 - Math.pow(1 - clamp(x), 3);
function show(el, p, dx, dy) { if (!el) return; el.style.opacity = ease(p);
  el.style.transform = `translate(${(1 - ease(p)) * dx}px, ${(1 - ease(p)) * dy}px)`; }
window.setT = (t) => {
  const img = document.getElementById('img');
  document.getElementById('ph').style.opacity = ease(t / 0.8);
  img.style.transform = `scale(${1.0 + 0.12 * (t / %(S)s)})`;
  show(document.getElementById('logo'), (t - 0.3) / 0.5, -60, 0);
  show(document.getElementById('tag'), (t - 0.5) / 0.5, 60, 0);
  show(document.getElementById('bar'), (t - 0.8) / 0.4, -80, 0);
  show(document.getElementById('loc'), (t - 0.9) / 0.4, 0, 20);
  const ws = document.querySelectorAll('.w'); const per = Math.min(0.22, 1.9 / ws.length);
  ws.forEach((w, i) => { const p = (t - 1.0 - i * per) / 0.25; w.style.opacity = ease(p);
    w.style.transform = `translateY(${(1 - ease(p)) * 30}px) scale(${0.85 + 0.15 * ease(p)})`; });
  document.querySelectorAll('.pts li').forEach((li, i) => show(li, (t - 3.3 - i * 1.0) / 0.45, -90, 0));
  const c = document.getElementById('cta'); const pc = (t - 6.8) / 0.35;
  c.style.opacity = ease(pc); c.style.transform = `scale(${0.6 + 0.4 * ease(pc) + (pc > 1 ? 0.04 * Math.sin((t - 7.15) * 6) : 0)})`;
  show(document.getElementById('src'), (t - 7.2) / 0.5, 0, 10);
  document.getElementById('prog').style.width = `${100 * t / %(S)s}%%`;
};
window.setT(0);
""" % {"S": SECONDS}
    return (f"<!doctype html><html lang='hi'><head><meta charset='utf-8'><style>{css}</style></head>"
            f"<body>{body}<script>{js}</script></body></html>")


def _words(headline: str, highlight: str):
    """Headline split into words; the highlighted phrase's words are marked (they pop in yellow)."""
    if highlight and highlight.strip() in headline:
        before, _, after = headline.partition(highlight.strip())
        return ([(html.escape(w) + " ", False) for w in before.split()] + [(html.escape(highlight.strip()) + " ", True)]
                + [(html.escape(w) + " ", False) for w in after.split()])
    return [(html.escape(w) + " ", False) for w in headline.split()]


def music_tracks():
    return sorted(p for p in MUSIC.glob("*.mp3"))


def render_reel(item: dict, post: dict, out_path: Path, date_text: str, photo: Path | None = None,
                track: Path | None = None, tall=False) -> Path:
    from playwright.sync_api import sync_playwright
    label, emoji, accent = CATEGORIES.get(item["category"], ("ख़बर", "📰", "#e65100"))
    n = len(post["headline"])
    v = {"photo": Path(photo).resolve().as_uri() if photo else "", "tall": tall, "accent": accent, "emoji": emoji,
         "label": html.escape(label), "location": html.escape(post.get("location", "")),
         "words": _words(post["headline"], post.get("highlight", "")),
         "points": [_emoji_spans(html.escape(p)) for p in (post.get("points") or [])[:3]],
         "source": html.escape(item.get("source", "")), "date": html.escape(date_text),
         "hsize": 86 if n <= 35 else 78 if n <= 50 else 70}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tracks = music_tracks()
    track = track or (random.Random(item["id"]).choice(tracks) if tracks else None)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        page_file = tmp / "reel.html"
        page_file.write_text(_page(v), encoding="utf-8")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=_chrome(), args=["--no-sandbox", "--hide-scrollbars"])
            pg = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
            pg.goto(page_file.as_uri())
            pg.evaluate("document.fonts.ready")
            for i in range(int(SECONDS * FPS)):
                pg.evaluate(f"window.setT({i / FPS})")
                pg.screenshot(path=str(tmp / f"f{i:04d}.jpg"), type="jpeg", quality=88)
            browser.close()
        cmd = [_ffmpeg(), "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(tmp / "f%04d.jpg")]
        if track:
            cmd += ["-i", str(track), "-filter_complex",
                    f"[1:a]atrim=0:{SECONDS},afade=t=in:d=0.3,afade=t=out:st={SECONDS - 1.2}:d=1.2,volume=0.8[a]",
                    "-map", "0:v", "-map", "[a]", "-c:a", "aac", "-b:a", "128k"]
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "21",
                "-movflags", "+faststart", "-t", str(SECONDS), str(out_path)]
        subprocess.run(cmd, check=True)
    return out_path
