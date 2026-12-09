"""9-second vertical news reels (1080x1920) from the same headline / points / photo as the photo post.

Styles (rotate between them so the page doesn't look repetitive):
  classic    photo zoom · headline pops word by word · points slide in · CTA
  ticker     TV bulletin: red strip, headline types letter by letter in a white box, points scroll in a ticker
  cards      full-screen swipe slides: headline → point 1 → 2 → 3 → CTA
  bignum     opens on the story's key number (₹, रन, % …) huge on screen, then the classic layout
  cinematic  full-screen photo slowly panning, headline over it, then a panel with the points slides up
  marker     headline appears, a yellow marker sweeps over the key words, points get ✔ ticks
  compare    पहले vs अब: two big boxes, the new number counts up (only for stories with a before/after)
Every frame is drawn by setT(t) in headless Chrome (Playwright); ffmpeg joins frames + music.
Facebook's Reels buttons/caption cover the right edge and the bottom ~25%, so text stays above y≈1450.
"""

import html
import json
import random
import re
import subprocess
import tempfile
from pathlib import Path

from .config import ROOT, CATEGORIES
from .render import _font_css, _chrome, _emoji_spans

W, H, FPS, SECONDS = 1080, 1920, 25, 12.0
HOOK = 1.5   # seconds of the cover (hook) screen before the story
MUSIC = ROOT / "assets" / "music"
# Dec 2026 redesign: the video tells the actual story — 3 full sentences (Gemini's reel_lines) shown big, one by one.
# 'bignum' = story with the key number on the cover; 'compare' added when the story has a before/after.
STYLES = ["story", "story", "bignum", "cards"]
# (classic, ticker, cinematic and marker still work via style=..., just not in the rotation)

COMMON_CSS = """
body { background: #0b0b0b; color: #fff; position: relative; }
.logo { position: absolute; top: 120px; left: 50px; display: flex; border-radius: 12px; overflow: hidden; box-shadow: 0 6px 24px rgba(0,0,0,.4); z-index: 5; }
.logo .a { background: #e11d2a; padding: 10px 22px 4px; font-size: 46px; font-weight: 800; }
.logo .b { background: #fff; color: #e11d2a; padding: 10px 20px 4px; font-size: 46px; font-weight: 800; }
.tag { position: absolute; top: 128px; right: 50px; background: rgba(0,0,0,.6); border: 2px solid rgba(255,255,255,.75);
       padding: 6px 24px 0; border-radius: 40px; font-size: 34px; font-weight: 600; z-index: 5; }
.prog { position: absolute; left: 0; top: 0; height: 10px; background: #e11d2a; z-index: 9; }
.cta { display: inline-block; background: #e11d2a; color: #fff; font-size: 40px; font-weight: 800; padding: 10px 30px 4px; border-radius: 50px; }
.src { font-size: 28px; color: #9a9a9a; }
.hl { color: #111; background: #ffd400; border-radius: 8px; padding: 0 10px; box-decoration-break: clone; -webkit-box-decoration-break: clone; }
.photo { position: absolute; background-size: cover; background-position: center; }
.photo.whole { background-size: contain; background-repeat: no-repeat; }
#hook { position: absolute; inset: 0; z-index: 20; overflow: hidden; background: #0b0b0b; }
#hook .hbg { position: absolute; left: -30px; right: -30px; top: -30px; height: 1180px; background-size: cover;
             background-position: center 22%; filter: saturate(1.15); }
#hook .hbg.whole { background-size: contain; background-repeat: no-repeat; background-color: #0b0b0b; }
#hook .hfade { position: absolute; left: 0; right: 0; top: 640px; height: 520px; background: linear-gradient(rgba(11,11,11,0), #0b0b0b 92%); }
#hook .hlogo { position: absolute; top: 120px; left: 50px; z-index: 3; }
#hook .hin { position: absolute; left: 64px; right: 110px; top: 860px; bottom: 470px; display: flex; flex-direction: column;
             justify-content: flex-end; align-items: flex-start; }
#hook .kick { font-size: 40px; font-weight: 800; background: #e11d2a; padding: 8px 26px 2px; border-radius: 10px; margin-bottom: 26px; }
#hook .knum { font-size: 190px; font-weight: 800; color: #ffd400; line-height: 1; margin-bottom: 10px; text-shadow: 0 10px 40px rgba(0,0,0,.6); }
#hook .htx { font-size: 100px; font-weight: 800; line-height: 1.16; color: #fff; text-shadow: 0 6px 30px rgba(0,0,0,.8); transform-origin: 0 50%; }
#hook .hsub { margin-top: 26px; font-size: 44px; font-weight: 600; line-height: 1.3; color: #d6d6d6; border-left: 8px solid #ffd400; padding-left: 22px; }
.repr { position: absolute; top: 205px; right: 50px; font-size: 26px; color: #fff; background: rgba(0,0,0,.55);
        padding: 4px 16px 0; border-radius: 8px; z-index: 5; }
body.cover > *:not(#hook):not(#prog) { visibility: hidden; }   /* nothing of the story peeks through the cover */
.blur { position: absolute; inset: -60px; background-size: cover; background-position: center; filter: blur(30px) brightness(.5); }
"""

COMMON_JS = """
const clamp = (x) => Math.max(0, Math.min(1, x));
const ease = (x) => 1 - Math.pow(1 - clamp(x), 3);
const $ = (id) => document.getElementById(id);
function show(el, p, dx, dy, s) { if (!el) return; const e = ease(p); el.style.opacity = e;
  el.style.transform = `translate(${(1 - e) * (dx || 0)}px, ${(1 - e) * (dy || 0)}px) scale(${s ? s + (1 - s) * e : 1})`; }
const seg = new Intl.Segmenter('hi', { granularity: 'grapheme' });
const graphemes = (s) => Array.from(seg.segment(s), (x) => x.segment);
const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;');
// headline typed to k graphemes, highlight kept (text re-shaped every frame, so Hindi joins correctly)
function typed(D, k) { const b = graphemes(D.before), h = graphemes(D.hl), a = graphemes(D.after);
  const kb = Math.min(k, b.length), kh = Math.min(Math.max(k - b.length, 0), h.length), ka = Math.max(k - b.length - h.length, 0);
  return esc(b.slice(0, kb).join('')) + (kh ? `<span class="hl">${esc(h.slice(0, kh).join(''))}</span>` : '') + esc(a.slice(0, ka).join('')); }
function prog(t) { $('prog').style.width = `${100 * t / %(S)s}%%`; }
""" % {"S": SECONDS}


def _ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _photo(v, cls, extra=""):
    if v.get("video"):   # moving footage is laid under the frames by ffmpeg: keep the photo box see-through
        return (f'<div class="photo {cls}" id="phwrap" style="{extra};overflow:hidden;background:none">'
                f'<div class="photo" id="img" style="inset:0;background:none"></div></div>')
    if not v["photo"]:
        return (f'<div class="photo {cls}" id="img" style="{extra};background: radial-gradient(circle at 50% 40%, '
                f'{v["accent"]} 0, #0b0b0b 75%);display:flex;align-items:center;justify-content:center;font-size:340px">'
                f'<span class="emoji">{v["emoji"]}</span></div>')
    blur = f'<div class="blur" style="background-image:url({v["photo"]})"></div>' if v["tall"] else ""
    return (f'<div class="photo {cls}" id="phwrap" style="{extra};overflow:hidden;background:none">{blur}'
            f'<div class="photo {"whole" if v["tall"] else ""}" id="img" style="inset:0;background-image:url({v["photo"]})"></div></div>')


def _brand(v):
    rep = '<div class="repr">प्रतीकात्मक वीडियो</div>' if v.get("representative") else ""
    return (f'<div class="prog" id="prog"></div><div class="logo" id="logo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>'
            f'<div class="tag" id="tag"><span class="emoji">{v["emoji"]}</span> {v["label"]}</div>{rep}')


def _head_html(v):
    if v["hl"]:
        return f'{html.escape(v["before"])}<span class="hl">{html.escape(v["hl"])}</span>{html.escape(v["after"])}'
    return html.escape(v["headline"])


def _words_html(v):
    parts = [(w, False) for w in v["before"].split()] + ([(v["hl"], True)] if v["hl"] else []) + \
            [(w, False) for w in v["after"].split()]
    return "".join(f'<span class="w{" hl" if hl else ""}">{html.escape(w)}</span> ' for w, hl in parts)


def _pts(v, cls="pts"):
    return f'<ul class="{cls}">' + "".join(f'<li id="p{i}">{p}</li>' for i, p in enumerate(v["points"])) + "</ul>"


# ------------------------------------------------------------------ styles: each returns (css, body, js)
def classic(v):
    css = f"""
#phwrap, #img.photo {{ left: 0; top: 0; width: 1080px; height: 1000px; }}
.shade {{ position: absolute; left: 0; right: 0; top: 640px; height: 380px; background: linear-gradient(rgba(11,11,11,0), #0b0b0b); }}
.panel {{ position: absolute; top: 900px; left: 60px; right: 120px; }}
.loc {{ font-size: 36px; font-weight: 600; color: #ffd400; margin-bottom: 14px; }}
.bar {{ width: 130px; height: 10px; background: #e11d2a; border-radius: 6px; margin-bottom: 20px; }}
.head {{ font-size: {v['hsize']}px; font-weight: 800; line-height: 1.25; }}
.w {{ display: inline-block; }} .w.hl {{ margin-right: 6px; }}
.pts {{ margin-top: 30px; list-style: none; }}
.pts li {{ font-size: 44px; line-height: 1.3; color: #ececec; padding-left: 44px; position: relative; margin-bottom: 14px; }}
.pts li::before {{ content: ""; position: absolute; left: 4px; top: 18px; width: 18px; height: 18px; background: #ffd400; border-radius: 4px; }}
#cta {{ margin-top: 22px; }} #src {{ margin-top: 26px; }}"""
    body = f"""{_photo(v, "")}<div class="shade"></div>{_brand(v)}
<div class="panel"><div class="bar" id="bar"></div>{f'<div class="loc" id="loc"><span class="emoji">📍</span> {v["location"]}</div>' if v["location"] else ''}
<div class="head">{_words_html(v)}</div>{_pts(v)}<div class="cta" id="cta"><span class="emoji">👇</span> पूरी ख़बर कैप्शन में पढ़ें</div>
<div class="src" id="src">स्रोत: {v['source']} · {v['date']}</div></div>"""
    js = """
window.setT = (t, o) => { o = o || 0; const u = t - o;
  ($('phwrap') || $('img')).style.opacity = ease(u / 0.8); $('img').style.transform = `scale(${1 + 0.12 * t / 9})`;
  show($('logo'), (u - 0.3) / 0.5, -60, 0); show($('tag'), (u - 0.5) / 0.5, 60, 0);
  show($('bar'), (u - 0.8) / 0.4, -80, 0); show($('loc'), (u - 0.9) / 0.4, 0, 20);
  const ws = document.querySelectorAll('.w'); const per = Math.min(0.22, 1.9 / ws.length);
  ws.forEach((w, i) => { const p = (u - 1.0 - i * per) / 0.25; w.style.opacity = ease(p);
    w.style.transform = `translateY(${(1 - ease(p)) * 30}px) scale(${0.85 + 0.15 * ease(p)})`; });
  document.querySelectorAll('.pts li').forEach((li, i) => show(li, (u - 3.3 - i * 1.0) / 0.45, -90, 0));
  const pc = (u - 6.8) / 0.35; $('cta').style.opacity = ease(pc);
  $('cta').style.transform = `scale(${0.6 + 0.4 * ease(pc) + (pc > 1 ? 0.04 * Math.sin((u - 7.15) * 6) : 0)})`;
  show($('src'), (u - 7.2) / 0.5, 0, 10); prog(t); };"""
    return css, body, js


def ticker(v):
    pts = "  ●  ".join(v["points_text"])
    css = f"""
#phwrap, #img.photo {{ left: 0; top: 0; width: 1080px; height: 960px; }}
.live {{ position: absolute; top: 880px; left: 0; display: flex; align-items: stretch; height: 92px; }}
.live .r {{ background: #e11d2a; font-size: 48px; font-weight: 800; padding: 16px 36px 0 60px; }}
.live .d {{ background: #111; color: #ffd400; font-size: 36px; font-weight: 600; padding: 24px 30px 0; }}
.box {{ position: absolute; top: 972px; left: 0; right: 0; background: #fff; color: #111; padding: 30px 110px 26px 60px; min-height: 260px; }}
.head {{ font-size: {v['hsize']}px; font-weight: 800; line-height: 1.25; }}
.cur {{ display: inline-block; width: 6px; height: {int(v['hsize'] * .9)}px; background: #e11d2a; margin-left: 4px; vertical-align: -8px; }}
.tick {{ position: absolute; top: 1290px; left: 0; right: 0; height: 84px; background: #ffd400; color: #111; overflow: hidden; }}
.tick .lbl {{ position: absolute; left: 0; top: 0; bottom: 0; background: #e11d2a; color: #fff; font-size: 34px; font-weight: 800; padding: 22px 26px 0; z-index: 2; }}
.tick .run {{ position: absolute; top: 18px; white-space: nowrap; font-size: 40px; font-weight: 600; }}
.foot {{ position: absolute; top: 1396px; left: 60px; right: 120px; display: flex; gap: 26px; align-items: center; }}"""
    body = f"""{_photo(v, "")}{_brand(v)}
<div class="live" id="live"><div class="r">बड़ी ख़बर</div><div class="d">{v['location'] or v['date']}</div></div>
<div class="box" id="box"><div class="head" id="head"></div></div>
<div class="tick" id="tick"><div class="lbl">मुख्य बातें</div><div class="run" id="run">{pts}  ●  {pts}  ●  {pts}</div></div>
<div class="foot"><div class="cta" id="cta"><span class="emoji">👇</span> पूरी ख़बर कैप्शन में</div><div class="src" id="src">स्रोत: {v['source']}</div></div>"""
    js = """
const N = graphemes(D.before + D.hl + D.after).length;
window.setT = (t) => {
  ($('phwrap') || $('img')).style.opacity = ease(t / 0.6); $('img').style.transform = `scale(${1.04 + 0.08 * t / 9})`;
  show($('logo'), (t - 0.2) / 0.4, -60, 0); show($('tag'), (t - 0.3) / 0.4, 60, 0);
  show($('live'), (t - 0.4) / 0.4, -600, 0); show($('box'), (t - 0.7) / 0.35, 0, 60);
  const k = Math.floor(clamp((t - 1.0) / 2.6) * N);
  $('head').innerHTML = typed(D, k) + ((k < N || Math.floor(t * 2.5) % 2) ? '<span class="cur"></span>' : '');
  show($('tick'), (t - 3.4) / 0.4, 0, 40); $('run').style.left = `${260 + 1100 - Math.max(0, t - 3.6) * 330}px`;
  show($('cta'), (t - 6.6) / 0.4, 0, 0, 0.6); show($('src'), (t - 6.9) / 0.4, 0, 0); prog(t); };"""
    return css, body, js


def story(v):
    """Photo on top, headline under it (key words get a yellow marker), then the 3 story sentences come in one by
    one in big letters; earlier ones stay (dimmed) so the whole story is on screen at the end."""
    hl = f'<span class="mk" id="mk">{html.escape(v["hl"])}</span>' if v["hl"] else ""
    lines = '<ul class="lines">' + "".join(f'<li id="l{i}">{x}</li>' for i, x in enumerate(v["lines"])) + "</ul>"
    css = f"""
#phwrap, #img.photo {{ left: 0; top: 0; width: 1080px; height: 720px; }} #img {{ background-position: center 22%; }}
.shade {{ position: absolute; left: 0; right: 0; top: 430px; height: 300px; background: linear-gradient(rgba(11,11,11,0), #0b0b0b); }}
.panel {{ position: absolute; top: 650px; left: 60px; right: 110px; bottom: 470px; }}
.loc {{ font-size: 34px; font-weight: 600; color: #ffd400; margin-bottom: 12px; }}
.head {{ font-size: {v['hsize'] - 8}px; font-weight: 800; line-height: 1.22; }}
.head .mk {{ background-image: linear-gradient(#ffd400, #ffd400); background-repeat: no-repeat; background-position: 0 85%;
            background-size: 0% 100%; padding: 0 6px; border-radius: 6px; box-decoration-break: clone; -webkit-box-decoration-break: clone; }}
.lines {{ margin-top: 30px; list-style: none; }}
.lines li {{ font-size: 58px; font-weight: 600; line-height: 1.3; padding-left: 34px; position: relative; margin-bottom: 24px;
            color: #fff; transition: none; }}
.lines li::before {{ content: ""; position: absolute; left: 0; top: 8px; bottom: 6px; width: 10px; background: #e11d2a; border-radius: 5px; }}
.lines li.old {{ color: #a9a9a9; }} .lines li.old::before {{ background: #4a4a4a; }}
#cta {{ position: absolute; top: 560px; left: 60px; z-index: 6; }}"""
    body = f"""{_photo(v, "")}<div class="shade"></div>{_brand(v)}
<div class="cta" id="cta"><span class="emoji">👇</span> पूरी ख़बर कैप्शन में</div>
<div class="panel" id="panel">{f'<div class="loc" id="loc"><span class="emoji">📍</span> {v["location"]}</div>' if v["location"] else ''}
<div class="head" id="head">{html.escape(v["before"])}{hl}{html.escape(v["after"])}</div>{lines}</div>"""
    js = """
(function fit() { const pn = $('panel'), lis = document.querySelectorAll('.lines li'); let fs = 58;
  while (pn.scrollHeight > pn.clientHeight + 2 && fs > 40) { fs -= 2; lis.forEach((li) => li.style.fontSize = fs + 'px'); } })();
const LS = [1.5, 4.2, 6.9];
window.setT = (t) => { const S = %(S)s - %(H)s;
  $('img').style.transform = `scale(${1.02 + 0.1 * t / S})`;   // photo already on screen under the fading cover
  show($('logo'), (t + 0.2) / 0.4, -60, 0); show($('tag'), (t + 0.2) / 0.4, 60, 0); show($('loc'), (t + 0.1) / 0.4, 0, 20);
  show($('head'), (t + 0.15) / 0.45, 0, 40);   // starts while the cover fades, so there is no empty moment
  const mk = $('mk'); if (mk) { mk.style.backgroundSize = `${100 * ease((t - 0.6) / 0.7)}% 100%`; mk.style.color = t > 1.0 ? '#111' : '#fff'; }
  document.querySelectorAll('.lines li').forEach((li, i) => { show(li, (t - LS[i]) / 0.45, 0, 50);
    li.className = (LS[i + 1] !== undefined && t > LS[i + 1] && i < 2) ? 'old' : ''; });
  show($('cta'), (t - 9.2) / 0.4, 0, 0, 0.6); prog(t + HK); };""".replace("%(S)s", str(SECONDS)).replace("%(H)s", str(HOOK)).replace("HK", str(HOOK))
    return css, body, js


def cards(v):
    slides = [f'<div class="kick"><span class="emoji">{v["emoji"]}</span> {v["label"]}'
              f'{" · " + v["location"] if v["location"] else ""}</div><div class="big">{_head_html(v)}</div>']
    for i, p in enumerate(v["lines"]):
        slides.append(f'<div class="num">{i + 1}/{len(v["lines"])}</div><div class="mid">{p}</div>')
    slides.append('<div class="mid">पूरी ख़बर<br>कैप्शन में पढ़ें <span class="emoji">👇</span></div>'
                  f'<div class="follow">Follow करें <span class="emoji">🔔</span> ख़बर एक नज़र</div>')
    css = f"""
#phwrap, #img.photo {{ inset: 0; }} #img {{ filter: brightness(.38) blur(2px); }}
.s {{ position: absolute; top: 300px; bottom: 470px; left: 70px; right: 130px; display: flex; flex-direction: column; justify-content: center; }}
.kick {{ font-size: 38px; font-weight: 600; color: #ffd400; margin-bottom: 24px; }}
.big {{ font-size: {v['hsize'] + 12}px; font-weight: 800; line-height: 1.25; }}
.num {{ font-size: 44px; font-weight: 800; color: #111; background: #ffd400; align-self: flex-start; padding: 6px 22px 0; border-radius: 12px; margin-bottom: 26px; }}
.mid {{ font-size: 68px; font-weight: 800; line-height: 1.28; }}
.follow {{ margin-top: 34px; font-size: 40px; color: #ddd; }}
.dots {{ position: absolute; top: 1430px; left: 70px; display: flex; gap: 14px; }}
.dots i {{ width: 22px; height: 22px; border-radius: 11px; background: rgba(255,255,255,.35); }}
.dots i.on {{ background: #ffd400; width: 54px; }}"""
    body = (_photo(v, "") + _brand(v) + "".join(f'<div class="s" id="s{i}">{s}</div>' for i, s in enumerate(slides))
            + '<div class="dots">' + "".join(f'<i id="d{i}"></i>' for i in range(len(slides))) + "</div>")
    js = """
const S = document.querySelectorAll('.s').length; const starts = [0.2, 1.9, 4.5, 7.1, 9.5].slice(0, S);
window.setT = (t) => { $('img').style.transform = `scale(${1.08 - 0.06 * t / 9})`; show($('logo'), (t - 0.1) / 0.4, -60, 0); show($('tag'), (t - 0.2) / 0.4, 60, 0);
  for (let i = 0; i < S; i++) { const el = $('s' + i), a = starts[i], b = starts[i + 1] || 99;
    const pin = ease((t - a) / 0.45), pout = ease((t - b + 0.05) / 0.45);
    el.style.opacity = Math.min(pin, 1 - pout); el.style.transform = `translateX(${(1 - pin) * 900 - pout * 900}px)`;
    $('d' + i).className = (t >= a && t < b) ? 'on' : ''; }
  prog(t); };"""
    return css, body, js


def bignum(v):
    css, body, js = classic(v)
    css += """
.opener { position: absolute; inset: 0; background: radial-gradient(circle at 50% 42%, #3a0a0e 0, #0b0b0b 70%); z-index: 8;
          display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; padding: 0 90px 300px; }
.knum { font-size: 230px; font-weight: 800; color: #ffd400; line-height: 1; text-shadow: 0 12px 50px rgba(255,212,0,.25); }
.klab { margin-top: 40px; font-size: 64px; font-weight: 800; line-height: 1.3; }"""
    body += (f'<div class="opener" id="op"><div class="knum" id="kn">{html.escape(v["keynum"])}</div>'
             f'<div class="klab" id="kl">{html.escape(v["hook"]) if v["hook"] else v["keylabel"]}</div></div>')
    js += """
const base = window.setT;
window.setT = (t) => { base(t, 2.3); const op = $('op');
  op.style.opacity = 1 - ease((t - 2.2) / 0.4); const z = ease(t / 0.35);
  $('kn').style.transform = `scale(${1.35 - 0.35 * z + (t > 0.35 && t < 0.7 ? 0.03 * Math.sin((t - 0.35) * 40) : 0)})`;
  show($('kl'), (t - 0.25) / 0.35, 0, 30); };"""
    return css, body, js


def cinematic(v):
    css = f"""
#phwrap, #img.photo {{ inset: 0; }} #img {{ transform-origin: 30% 50%; }}
.grad {{ position: absolute; inset: 0; background: linear-gradient(rgba(0,0,0,.30) 0, rgba(0,0,0,.35) 22%, rgba(0,0,0,.88) 48%, rgba(0,0,0,.95) 100%); }}
.loc {{ position: absolute; top: 650px; left: 60px; font-size: 38px; font-weight: 600; color: #ffd400; }}
.head {{ position: absolute; top: 710px; left: 60px; right: 120px; font-size: {v['hsize'] + 6}px; font-weight: 800; line-height: 1.22;
        text-shadow: 0 4px 24px rgba(0,0,0,.7); }}
.panel {{ position: absolute; left: 0; right: 0; top: 1040px; height: 900px; background: rgba(16,16,16,.94); border-radius: 44px 44px 0 0;
         border-top: 6px solid #e11d2a; padding: 40px 120px 0 60px; }}
.pts {{ list-style: none; }}
.pts li {{ font-size: 44px; line-height: 1.3; padding-left: 50px; position: relative; margin-bottom: 16px; }}
.pts li::before {{ content: ""; position: absolute; left: 4px; top: 16px; width: 20px; height: 20px; border-radius: 10px; background: #e11d2a; }}"""
    body = f"""{_photo(v, "")}<div class="grad"></div>{_brand(v)}
{f'<div class="loc" id="loc"><span class="emoji">📍</span> {v["location"]}</div>' if v["location"] else ''}
<div class="head" id="head">{_head_html(v)}</div>
<div class="panel" id="panel">{_pts(v)}<div class="cta" id="cta"><span class="emoji">👇</span> पूरी ख़बर कैप्शन में पढ़ें</div></div>"""
    js = """
window.setT = (t) => { $('img').style.transform = `scale(${1.18 - 0.08 * t / 9}) translateX(${-40 + 80 * t / 9}px)`;
  ($('phwrap') || $('img')).style.opacity = ease(t / 1.0);
  show($('logo'), (t - 0.4) / 0.5, -60, 0); show($('tag'), (t - 0.5) / 0.5, 60, 0);
  show($('loc'), (t - 0.8) / 0.5, 0, 20); show($('head'), (t - 1.0) / 0.9, 0, 50);
  const pp = ease((t - 3.4) / 0.6); $('panel').style.transform = `translateY(${(1 - pp) * 900}px)`;
  $('head').style.top = `${710 - 0 * pp}px`;
  document.querySelectorAll('.pts li').forEach((li, i) => show(li, (t - 4.0 - i * 0.8) / 0.4, 0, 30));
  show($('cta'), (t - 6.7) / 0.4, 0, 0, 0.6); prog(t); };"""
    return css, body, js


def marker(v):
    css = f"""
#phwrap, #img.photo {{ left: 0; top: 0; width: 1080px; height: 860px; }}
.shade {{ position: absolute; left: 0; right: 0; top: 560px; height: 320px; background: linear-gradient(rgba(11,11,11,0), #0b0b0b); }}
.panel {{ position: absolute; top: 820px; left: 60px; right: 120px; }}
.loc {{ font-size: 36px; font-weight: 600; color: #bbb; margin-bottom: 16px; }}
.head {{ font-size: {v['hsize']}px; font-weight: 800; line-height: 1.3; }}
.head .mk {{ background-image: linear-gradient(#ffd400, #ffd400); background-repeat: no-repeat; background-position: 0 85%;
            background-size: 0% 100%; padding: 0 6px; border-radius: 6px; box-decoration-break: clone; -webkit-box-decoration-break: clone; }}
.pts {{ margin-top: 34px; list-style: none; }}
.pts li {{ font-size: 44px; line-height: 1.3; padding-left: 66px; position: relative; margin-bottom: 18px; }}
.tk {{ position: absolute; left: 0; top: 2px; width: 46px; height: 46px; border-radius: 23px; background: #1db954; color: #fff;
      font-size: 30px; font-weight: 800; text-align: center; line-height: 50px; }}
#cta {{ margin-top: 20px; }}"""
    hl = f'<span class="mk" id="mk">{html.escape(v["hl"])}</span>' if v["hl"] else ""
    pts = '<ul class="pts">' + "".join(f'<li id="p{i}"><span class="tk" id="t{i}">✓</span>{p}</li>'
                                       for i, p in enumerate(v["points"])) + "</ul>"
    body = f"""{_photo(v, "")}<div class="shade"></div>{_brand(v)}
<div class="panel">{f'<div class="loc" id="loc"><span class="emoji">📍</span> {v["location"]}</div>' if v["location"] else ''}
<div class="head" id="head">{html.escape(v["before"])}{hl}{html.escape(v["after"])}</div>{pts}
<div class="cta" id="cta"><span class="emoji">👇</span> पूरी ख़बर कैप्शन में पढ़ें</div></div>"""
    js = """
window.setT = (t) => { ($('phwrap') || $('img')).style.opacity = ease(t / 0.8); $('img').style.transform = `scale(${1 + 0.1 * t / 9})`;
  show($('logo'), (t - 0.3) / 0.5, -60, 0); show($('tag'), (t - 0.4) / 0.5, 60, 0); show($('loc'), (t - 0.7) / 0.4, 0, 20);
  show($('head'), (t - 0.9) / 0.6, 0, 40);
  const mk = $('mk'); if (mk) { mk.style.backgroundSize = `${100 * ease((t - 1.8) / 0.9)}% 100%`;
    mk.style.color = (t > 2.3) ? '#111' : '#fff'; }
  document.querySelectorAll('.pts li').forEach((li, i) => { show(li, (t - 3.1 - i * 1.0) / 0.4, -60, 0);
    const tk = $('t' + i); const p = (t - 3.4 - i * 1.0) / 0.3; tk.style.transform = `scale(${p < 0 ? 0 : ease(p) + (p < 1.5 ? 0.25 * Math.sin(clamp(p) * Math.PI) : 0)})`; });
  show($('cta'), (t - 6.7) / 0.4, 0, 0, 0.6); prog(t); };"""
    return css, body, js


def compare(v):
    c = v["compare"]
    css = """
.ttl { position: absolute; top: 280px; left: 60px; right: 120px; font-size: 62px; font-weight: 800; line-height: 1.25; }
.card { position: absolute; left: 60px; right: 120px; border-radius: 30px; padding: 30px 40px 24px; }
.card .l { font-size: 40px; font-weight: 600; } .card .n { font-size: 130px; font-weight: 800; line-height: 1.1; }
.card .u { font-size: 38px; }
#before { top: 560px; background: #262626; color: #ccc; }
#after { top: 1010px; background: #ffd400; color: #111; }
.chg { position: absolute; top: 915px; left: 60px; right: 120px; text-align: center; font-size: 46px; font-weight: 800; }
.chg span { background: #e11d2a; color: #fff; border-radius: 40px; padding: 6px 30px 0; }
.foot { position: absolute; top: 1370px; left: 60px; display: flex; gap: 26px; align-items: center; }"""
    body = f"""{_brand(v)}<div class="ttl" id="ttl">{_head_html(v)}</div>
<div class="card" id="before"><div class="l">{html.escape(c['before_label'])}</div><div class="n">{html.escape(c['before'])}</div><div class="u">{html.escape(c.get('unit', ''))}</div></div>
<div class="chg" id="chg"><span>{html.escape(c['change'])}</span></div>
<div class="card" id="after"><div class="l">{html.escape(c['after_label'])}</div><div class="n" id="an">{html.escape(c['after'])}</div><div class="u">{html.escape(c.get('unit', ''))}</div></div>
<div class="foot"><div class="cta" id="cta"><span class="emoji">👇</span> पूरी ख़बर कैप्शन में</div><div class="src">स्रोत: {v['source']}</div></div>"""
    js = """
const num = (s) => parseFloat(String(s).replace(/[^0-9.]/g, '')) || 0;
const fmt = (x, s) => { const d = (String(s).split('.')[1] || '').replace(/[^0-9]/g, '').length;
  return String(s).replace(/[0-9][0-9,]*\\.?[0-9]*/, x.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d })); };
window.setT = (t) => { show($('logo'), (t - 0.2) / 0.4, -60, 0); show($('tag'), (t - 0.3) / 0.4, 60, 0);
  show($('ttl'), (t - 0.6) / 0.6, 0, 40); show($('before'), (t - 2.0) / 0.5, -300, 0); show($('chg'), (t - 3.2) / 0.4, 0, 0, 0.4);
  show($('after'), (t - 3.8) / 0.5, 300, 0);
  const b = num(C.before), a = num(C.after), p = ease((t - 4.0) / 1.6); $('an').textContent = fmt(b + (a - b) * p, C.after);
  show($('cta'), (t - 6.6) / 0.4, 0, 0, 0.6); prog(t); };"""
    return css, body, js


def hook_text(post):
    """The stop-scrolling line: Gemini's reel_hook, else the highlighted words of the headline."""
    h = (post.get("reel_hook") or "").strip()
    if h:
        return h
    hl = (post.get("highlight") or "").strip()
    return hl if hl and len(hl) <= 34 else post["headline"]


def _with_hook(v, css, body, js, number=False):
    """Frame 0 (also the thumbnail) = the photo in full colour on top; below it the hook in big white letters
    (the key number huge in yellow for 'bignum') and the headline for context. A zoom-punch, then the story."""
    bg = ('<div class="hbg" style="background:none"></div>' if v.get("video") else
          f'<div class="hbg{" whole" if v["tall"] else ""}" style="background-image:url({v["photo"]})"></div>' if v["photo"] else
          f'<div class="hbg" style="background: radial-gradient(circle at 50% 40%, {v["accent"]} 0, #0b0b0b 75%)"></div>')
    num = f'<div class="knum">{html.escape(v["keynum"])}</div>' if number and v["keynum"] else ""
    sub = html.escape(v["headline"]) if v["hooktext"] != v["headline"] else ""
    body += (f'<div id="hook">{bg}<div class="hfade"></div><div class="logo hlogo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>'
             f'<div class="hin"><div class="kick" id="hk"><span class="emoji">{v["emoji"]}</span> {v["label"]}</div>{num}'
             f'<div class="htx" id="ht">{_emoji_spans(html.escape(v["hooktext"]))}</div>'
             + (f'<div class="hsub">{sub}</div>' if sub else "") + '</div></div>')
    js += """
(function fitHook() { const t = $('ht'), box = document.querySelector('#hook .hin'); let fs = 100;
  while (box.scrollHeight > box.clientHeight + 2 && fs > 64) { fs -= 4; t.style.fontSize = fs + 'px'; } })();"""
    js += """
const story = window.setT;
window.setT = (t) => { story(Math.max(0, t - %(H)s)); document.body.classList.toggle('cover', t < %(H)s - 0.25);
  const hk = $('hook'); hk.style.opacity = 1 - ease((t - (%(H)s - 0.25)) / 0.3); hk.style.display = t > %(H)s + 0.1 ? 'none' : 'block';
  hk.querySelector('.hbg').style.transform = `scale(${1.15 - 0.1 * clamp(t / %(H)s)})`;
  const p = ease(t / 0.3); const shake = (t > 0.3 && t < 0.6) ? 6 * Math.sin((t - 0.3) * 60) * (0.6 - t) / 0.3 : 0;
  $('ht').style.transform = `scale(${1.12 - 0.12 * p}) translateX(${shake}px)`;
  prog(t); };""" % {"H": HOOK}
    return css, body, js



VIDEO_CSS = """
html, body { background: transparent !important; }
#hook { background: transparent; }
#img { filter: none !important; transform: none !important; }
"""
# where the footage shows, per layout: (cover height, story height); the rest of the frame is #0b0b0b
VIDEO_BOX = {"story": 720, "bignum": 720, "cards": H, "classic": 1000, "ticker": 960, "cinematic": H, "marker": 860}
COVER_BOX = 1160


def _composite(frames_glob, video, style, out_args, track_args):
    """Footage scaled into the layout's photo box (cover box for the first HOOK seconds), page frames on top."""
    box = VIDEO_BOX.get(style, 720)
    dim = ",eq=brightness=-0.42:saturation=0.8" if style == "cards" else ""   # cards: text sits on the footage
    fc = (f"[0:v]fps={FPS},split[a][b];"
          f"[a]scale={W}:{COVER_BOX}:force_original_aspect_ratio=increase,crop={W}:{COVER_BOX},setsar=1[cv];"
          f"[b]scale={W}:{box}:force_original_aspect_ratio=increase,crop={W}:{box},setsar=1{dim}[sv];"
          f"color=c=0x0b0b0b:s={W}x{H}:r={FPS}:d={SECONDS}[base];"
          f"[base][sv]overlay=0:0[s1];[s1][cv]overlay=0:0:enable='lt(t,{HOOK + 0.05})'[s2];"
          f"[s2][1:v]overlay=0:0:format=auto[v]")
    return (["-stream_loop", "-1", "-i", str(video), "-framerate", str(FPS), "-i", frames_glob] + track_args[0]
            + ["-filter_complex", fc + track_args[1], "-map", "[v]"] + track_args[2] + out_args)

BUILDERS = {"story": story, "classic": classic, "ticker": ticker, "cards": cards, "bignum": bignum, "cinematic": cinematic,
            "marker": marker, "compare": compare}

_UNIT = r"(?:\s?(?:लाख|करोड़|हज़ार|हजार|रन|विकेट|साल|किलो|किमी|km|%|प्रतिशत|अंक|मीटर|घंटे|दिन|सीटें|पद))"
_NUM = re.compile(r"₹\s?[\d,]+(?:\.\d+)?" + _UNIT + r"?|[\d,]*\d(?:\.\d+)?" + _UNIT + r"|\d{3,}[\d,]*")


def key_number(post):
    """The most striking number in the story (for 'bignum'), with the line it came from."""
    for text in [post["headline"]] + list(post.get("points") or []):
        m = _NUM.search(text)
        if m and not re.fullmatch(r"20\d\d", m.group(0).strip()):   # a year is not a key number
            return m.group(0).strip(), text
    return "", ""


def styles_for(post):
    ok = list(STYLES)
    if not key_number(post)[0]:
        ok.remove("bignum")
    c = post.get("compare") or {}
    nums = [re.sub(r"[^\d.]", "", str(c.get(k, ""))) for k in ("before", "after")]
    if all(nums) and nums[0] != nums[1] and c.get("before_label") and c.get("after_label"):
        ok.append("compare")
    return ok


def _vars(item, post, photo, tall, date_text):
    label, emoji, accent = CATEGORIES.get(item["category"], ("ख़बर", "📰", "#e65100"))
    head, hl = post["headline"], (post.get("highlight") or "").strip()
    before, _, after = head.partition(hl) if hl and hl in head else (head, "", "")
    kn, kl = key_number(post)
    n = len(head)
    return {"hooktext": hook_text(post), "photo": Path(photo).resolve().as_uri() if photo else "", "tall": tall, "accent": accent, "emoji": emoji,
            "label": html.escape(label), "location": html.escape(post.get("location", "")),
            "headline": head, "before": before, "hl": hl if hl in head else "", "after": after,
            "points": [_emoji_spans(html.escape(p)) for p in (post.get("points") or [])[:3]],
            "points_text": [html.escape(p) for p in (post.get("points") or [])[:3]],
            "lines": [_emoji_spans(html.escape(str(x).strip())) for x in (post.get("reel_lines") or post.get("points") or [])
                      if str(x).strip()][:3],
            "source": html.escape(item.get("source", "")), "date": html.escape(date_text),
            "hsize": 86 if n <= 35 else 78 if n <= 50 else 70, "keynum": kn, "keylabel": html.escape(kl),
            "compare": post.get("compare") or {}, "hook": (post.get("reel_hook") or "").strip()}


def music_tracks():
    return sorted(MUSIC.glob("*.mp3"))


def render_reel(item: dict, post: dict, out_path: Path, date_text: str, photo: Path | None = None,
                track: Path | None = None, tall=False, style: str | None = None, video: Path | None = None,
                representative: bool = False) -> Path:
    """video = moving footage for the photo areas (frames are then drawn see-through and laid over it)."""
    from playwright.sync_api import sync_playwright
    style = style or random.Random(item["id"]).choice(styles_for(post))
    if video and style == "compare":
        style = "story"   # compare has no photo area
    v = _vars(item, post, photo, tall, date_text)
    v["video"], v["representative"] = bool(video), bool(video and representative)
    css, body, js = BUILDERS["story" if style == "bignum" else style](v)
    css, body, js = _with_hook(v, css, body, js, number=(style == "bignum"))
    data = {"before": v["before"], "hl": v["hl"], "after": v["after"]}
    page = (f"<!doctype html><html lang='hi'><head><meta charset='utf-8'><style>"
            f"{_font_css().replace('width: 1080px; height: 1350px;', f'width: {W}px; height: {H}px;')}{COMMON_CSS}{css}"
            f"{VIDEO_CSS if video else ''}"
            f"</style></head><body>{body}<script>const D = {json.dumps(data, ensure_ascii=False)};"
            f"const C = {json.dumps(v['compare'], ensure_ascii=False)};{COMMON_JS}{js}\nwindow.setT(0);</script></body></html>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tracks = music_tracks()
    track = track or (random.Random(item["id"] + "m").choice(tracks) if tracks else None)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        page_file = tmp / "reel.html"
        page_file.write_text(page, encoding="utf-8")
        with sync_playwright() as pw:
            import shutil
            browser = pw.chromium.launch(executable_path=shutil.which(_chrome()) or _chrome(), args=["--no-sandbox", "--hide-scrollbars"])
            pg = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(page_file.as_uri())
            pg.evaluate("document.fonts.ready")
            ext = "png" if video else "jpg"   # png keeps the see-through photo box for the footage
            for i in range(int(SECONDS * FPS)):
                pg.evaluate(f"window.setT({i / FPS})")
                if video:
                    pg.screenshot(path=str(tmp / f"f{i:04d}.png"), type="png", omit_background=True)
                else:
                    pg.screenshot(path=str(tmp / f"f{i:04d}.jpg"), type="jpeg", quality=88)
            browser.close()
            if errors:
                raise RuntimeError(f"reel page error ({style}): {errors[0]}")
        out_args = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "21",
                    "-movflags", "+faststart", "-t", str(SECONDS), str(out_path)]
        if video:
            ai = 2   # inputs: 0 footage, 1 frames, 2 music
            audio = ([["-i", str(track)], f";[{ai}:a]atrim=0:{SECONDS},afade=t=in:d=0.3,"
                      f"afade=t=out:st={SECONDS - 1.2}:d=1.2,volume=0.8[a]", ["-map", "[a]", "-c:a", "aac", "-b:a", "128k"]]
                     if track else [[], "", ["-an"]])
            cmd = [_ffmpeg(), "-y", "-loglevel", "error"] + _composite(str(tmp / "f%04d.png"), video, style, out_args, audio)
        else:
            cmd = [_ffmpeg(), "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(tmp / "f%04d.jpg")]
            if track:
                cmd += ["-i", str(track), "-filter_complex",
                        f"[1:a]atrim=0:{SECONDS},afade=t=in:d=0.3,afade=t=out:st={SECONDS - 1.2}:d=1.2,volume=0.8[a]",
                        "-map", "0:v", "-map", "[a]", "-c:a", "aac", "-b:a", "128k"]
            cmd += out_args
        subprocess.run(cmd, check=True)
    return out_path
