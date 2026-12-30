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

import hashlib
import html
import os
import json
import random
import re
import subprocess
import tempfile
from pathlib import Path

from .config import ROOT, CATEGORIES
from .render import _font_css, _chrome, _emoji_spans

W, H, FPS, SECONDS = 1080, 1920, 25, 12.0
HOOK = 2.0   # seconds of the stop-scrolling hook before the story
FIRST_CUT = 1.3   # the first change of picture (owner 2026-12-30: no still picture for the first 3 s)
MUSIC = ROOT / "assets" / "music"
SFX = ROOT / "assets" / "sfx"   # Mixkit sound effects (free licence, see assets/sfx/LICENSE.txt)
# Dec 2026 redesign: the video tells the actual story — 3 full sentences (Gemini's reel_lines) shown big, one by one.
# The hook (first 2 s) is picked per story by Gemini's hook_type: number slam / 'you' / shock question / breaking.
# 'compare' is added when the story has a before/after.
# Rotation (owner 2026-12-12: all new looks approved, don't repeat too often): the least recently used look is
# picked and none of the last NO_REPEAT looks comes back. 'alert' is only for real breaking news.
STYLES = ["story", "cards", "live", "glass"]   # removed: "paper" 2026-12-14 (looks odd), "split" 2026-12-15 (long black screen)
NO_REPEAT = 4
LAST_STYLE = ""   # the look of the last rendered reel (run.py stores it on the queue entry)
# FORMAT A/B TEST (owner 2026-12-14, freeze override after the reminder): "A" = the looks as before; "B" = the
# new clean split formats (question / number / you / three / plain, chosen per story by Gemini and checked in
# reel_format()). Split by story id, so a re-render keeps its side. OPENING_AB=0 -> everything "A".
OPENING_AB = os.environ.get("OPENING_AB", "1") != "0"
LAST_OPENING = ""
# End card (owner 2026-12-14): the anchor SAYS one call to action as her last line, and the screen shows it with a
# matching visual at that moment. One per reel, rotating by story id (queue entries record end_cta).
END_CTAS = [   # owner 2026-12-22 (V4): one short line (~1 s), picked by the kind of story
    {"key": "follow", "icon": "👤", "text": "Follow", "say": "ऐसी ख़बरों के लिए फ़ॉलो करें।"},
    {"key": "comment", "icon": "💬", "text": "कमेंट करें", "say": "आप क्या सोचते हैं? कमेंट करें।"},
    {"key": "share", "icon": "📤", "text": "शेयर करें", "say": "ये ख़बर शेयर ज़रूर करें।"},
]
CTA_CRIME = ["हत्या", "मर्डर", "गिरफ्तार", "गिरफ़्तार", "हादसा", "हादसे", "भगदड़", "आग", "फायरिंग", "गोली", "ठगी", "धोखाधड़ी",
             "लूट", "अपहरण", "एक्सीडेंट", "टक्कर", "पुलिस", "घायल", "मौत"]
COMMENT_BADGE = "कमेंट में बताइए — आपकी क्या राय है?"   # blinks in mid-reel on every reel (owner 2026-12-14)
MAX_REEL = 25.0   # owner 2026-12-21: full news, max ~25 s (was 17.5, which made reels say only the headline)
LAST_CTA = ""


def story_cta(post):
    """Owner 2026-12-23: Gemini's ending line for THIS story (post["cta"]), checked; None -> the fixed lines."""
    c = post.get("cta") if isinstance(post.get("cta"), dict) else {}
    kind, say = str(c.get("type") or "").strip().lower(), " ".join(str(c.get("say") or "").split())
    base = {e["key"]: e for e in END_CTAS}.get(kind)
    if not base or not (8 <= len(say) <= 80) or len(say.split()) > 12:   # ~1.5-3 s spoken (was 9 words: most lines fell back)
        return None
    if say[-1] not in "।?!.":
        say += "।"
    return {**base, "say": say}


def end_cta(item):
    """The call to action (key / icon / pill text / say = the anchor's last line): crime and accidents ask for a
    comment, useful news (jobs, schemes, money) asks for a share, the rest ask for a follow."""
    if item.get("_cta"):
        return item["_cta"]
    title = str(item.get("title", ""))
    if any(w in title for w in CTA_CRIME):
        return END_CTAS[1]
    if item.get("category") in ("jobs", "yojana", "business"):
        return END_CTAS[2]
    return END_CTAS[0]


def opening_variant(item):
    """Owner 2026-12-20: the A/B test ended — every Facebook/Instagram reel is "B"; the YouTube copy is rendered
    separately as "A" (run.py, opening="A"), because A did better on YouTube. OPENING_AB=0 -> everything "A"."""
    return "B" if OPENING_AB else "A"


# HIDDEN-WORD HOOK TEST (owner 2026-12-20): one true word/number of the hook is covered by a yellow "?" with a
# filling bar, and revealed (flash + impact) when the anchor says it, ~2-3 s in. Only stories Gemini gave a
# hook_hide + hide_said for, never death/accident/crime/breaking. 50/50 by story id among those; queue entries
# record hook_hide = "on"/"off" ("" = not in the test). KN_HIDE_TEST=0 turns it off.
HIDE_TEST = os.environ.get("KN_HIDE_TEST", "0") == "1"   # owner 2026-12-21: OFF (did not like the "?"); KN_HIDE_TEST=1 brings it back
LAST_HIDE = ""


def hide_plan(item, post, voice_secs=0.0, outro=""):
    """(plan or None, test side). plan = {'word', 'rev' (reveal second), 'hook' (cover length)}."""
    w = str(post.get("hook_hide") or "").strip()
    hook = hook_text(post)
    facts = post.get("_facts") or {}
    if (not HIDE_TEST or not w or w not in hook or w == hook.strip() or len(w) > 18 or len(w.split()) > 2
            or facts.get("crime") or facts.get("breaking") or facts.get("sensitive") or item.get("breaking")):
        return None, ""
    if voice_secs:   # reveal while she says it: its place in the spoken text (good to ~0.3 s)
        said = " ".join(str(post.get("hide_said") or "").split())
        full = " ".join(str(post.get("voice") or "").replace("|", " ").split())
        full = (full + " " + outro).strip() if outro and outro.rstrip("।?") not in full else full
        from .rewrite import said_at
        at = said_at(full, said, w)
        if at < 0:
            return None, ""
        said = said if said and full.find(said) == at else (said.split() or [w])[0] if full.find((said.split() or [""])[0]) == at else w
        rev = (at + len(said) * 0.5) / max(len(full), 1) * voice_secs
        if rev < 1.2:   # she says it in the first second: nothing left to hide
            return None, ""
    else:
        rev = 2.4
    side = "on" if int(hashlib.md5((str(item["id"]) + "hide").encode()).hexdigest(), 16) % 2 else "off"
    if side == "off":
        return None, "off"
    rev = round(min(max(rev, 1.6), 3.2), 2)
    return {"word": w, "rev": rev, "hook": round(rev + 0.9, 2)}, "on"


HIDE_CSS = """
#hook .hide { position: relative; display: inline-block; white-space: nowrap; }
#hook .hide .hw { display: inline-block; }
#hook .hide .hq { position: absolute; left: -12px; right: -12px; top: -0.16em; bottom: -0.08em; background: #ffd400; color: #111;
  border-radius: 18px; display: flex; align-items: center; justify-content: center; box-shadow: 0 8px 30px rgba(0,0,0,.55); }
#hook .hide .hbar { position: absolute; left: -10px; bottom: -0.1em; height: 9px; border-radius: 6px; background: #e11d2a; width: 0; }"""

HIDE_JS = """
const _hideT = window.setT, REV = %(REV)s;
window.setT = (t0) => { _hideT(t0);
  const hh = $('hh'); if (!hh) return;
  const q = $('hq'), w = $('hw'), bar = $('hbar'), u = t0 - REV;
  bar.style.width = ((hh.offsetWidth + 20) * clamp(t0 / REV)) + 'px'; bar.style.opacity = u < 0 ? 1 : 0;
  q.style.clipPath = `inset(0 0 ${100 * ease(u / 0.2)}%% 0)`; q.style.opacity = u < 0.2 ? 1 : 0;
  w.style.color = u >= 0 ? '#ffd400' : ''; w.style.transform = u >= 0 ? `scale(${1.35 - 0.35 * ease(u / 0.25)})` : '';
  if (u >= 0 && u < 0.16) $('hf').style.opacity = 0.45 * (1 - u / 0.16); };"""


def _hook_html(v):
    """The hook line; with a hide plan, its hidden word wrapped in the '?' cover."""
    text, hide = v["hooktext"], v.get("hide")
    if not hide or hide["word"] not in text:
        return _emoji_spans(html.escape(text))
    before, _, after = text.partition(hide["word"])
    return (_emoji_spans(html.escape(before)) + '<span class="hide" id="hh"><span class="hw" id="hw">'
            + _emoji_spans(html.escape(hide["word"])) + '</span><span class="hq" id="hq">?</span>'
            + '<span class="hbar" id="hbar"></span></span>' + _emoji_spans(html.escape(after)))
# Follow + Subscribe prompt (seconds from the start): slides in, a finger taps both, slides away
CTA_IN, TAP1, TAP2, CTA_OUT = 4.0, 4.7, 5.25, 6.3
# (classic, ticker, cinematic and marker still work via style=..., just not in the rotation)

COMMON_CSS = """
body { background: #0b0b0b; color: #fff; position: relative; }
.logo { position: absolute; top: 120px; left: 90px; display: flex; border-radius: 12px; overflow: hidden; box-shadow: 0 6px 24px rgba(0,0,0,.4); z-index: 5; }
.logo .a { background: #e11d2a; padding: 10px 22px 4px; font-size: 46px; font-weight: 800; }
.logo .b { background: #fff; color: #e11d2a; padding: 10px 20px 4px; font-size: 46px; font-weight: 800; }
.tag { position: absolute; top: 128px; right: 90px; background: rgba(0,0,0,.6); border: 2px solid rgba(255,255,255,.75);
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
#hook .hfade { position: absolute; left: 0; right: 0; top: 640px; bottom: 0; background: linear-gradient(rgba(11,11,11,0), #0b0b0b 520px); }
#hook .hlogo { position: absolute; top: 120px; left: 90px; z-index: 3; }
#hook .hin { position: absolute; left: 96px; right: 140px; top: 860px; bottom: 470px; display: flex; flex-direction: column;
             justify-content: flex-end; align-items: flex-start; }
#hook .kick { font-size: 40px; font-weight: 800; background: #e11d2a; padding: 8px 26px 2px; border-radius: 10px; margin-bottom: 26px; }
#hook .knum { font-size: 190px; font-weight: 800; color: #ffd400; line-height: 1; margin-bottom: 10px; text-shadow: 0 10px 40px rgba(0,0,0,.6); }
#hook .htx { font-size: 100px; font-weight: 800; line-height: 1.16; color: #fff; text-shadow: 0 6px 30px rgba(0,0,0,.8); transform-origin: 0 50%; }
#hook .htx.q { color: #ffd400; }
#hook .flash { position: absolute; inset: 0; background: #fff; opacity: 0; z-index: 4; pointer-events: none; }
#hook .brk { position: absolute; left: 0; right: 0; top: 720px; height: 120px; z-index: 3; display: flex; align-items: center;
             justify-content: center; gap: 22px; font-size: 64px; font-weight: 800; letter-spacing: 2px; background: #e11d2a; color: #fff; }
#hook .brk .dot { width: 34px; height: 34px; border-radius: 17px; background: #fff; }
#fcta { position: absolute; left: 0; right: 0; z-index: 15; display: flex; justify-content: center; gap: 30px; opacity: 0; }
#fcta.top { top: 470px; } #fcta.low { top: 1250px; }
#fcta .fb { min-width: 400px; text-align: center; padding: 24px 36px 14px; border-radius: 70px; font-size: 50px; font-weight: 800;
            box-shadow: 0 12px 40px rgba(0,0,0,.55); }
#fcta .f1 { background: #fff; color: #111; } #fcta .f2 { background: #e11d2a; color: #fff; }
#fcta .fb.done { background: #3b3b3b; color: #e6e6e6; }
#fcta .finger { position: absolute; font-size: 130px; line-height: 1; left: 0; top: 0; opacity: 0; filter: drop-shadow(0 8px 20px rgba(0,0,0,.6)); }
.repr { position: absolute; top: 205px; right: 90px; font-size: 26px; color: #fff; background: rgba(0,0,0,.55);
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
function prog(t) { $('prog').style.width = `${100 * t / REEL_S}%`; }
"""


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
    rep = f'<div class="repr">{v.get("rep_text") or "प्रतीकात्मक वीडियो"}</div>' if v.get("representative") else ""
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
.panel {{ position: absolute; top: 900px; left: 96px; right: 140px; }}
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
.foot {{ position: absolute; top: 1396px; left: 96px; right: 140px; display: flex; gap: 26px; align-items: center; }}"""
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
.panel {{ position: absolute; top: 650px; left: 96px; right: 140px; bottom: 470px; }}
.loc {{ font-size: 34px; font-weight: 600; color: #ffd400; margin-bottom: 12px; }}
.head {{ font-size: {v['hsize'] - 8}px; font-weight: 800; line-height: 1.22; }}
.head .mk {{ background-image: linear-gradient(#ffd400, #ffd400); background-repeat: no-repeat; background-position: 0 85%;
            background-size: 0% 100%; padding: 0 6px; border-radius: 6px; box-decoration-break: clone; -webkit-box-decoration-break: clone; }}
.lines {{ margin-top: 30px; list-style: none; }}
.lines li {{ font-size: 58px; font-weight: 600; line-height: 1.3; padding-left: 34px; position: relative; margin-bottom: 24px;
            color: #fff; transition: none; }}
.lines li::before {{ content: ""; position: absolute; left: 0; top: 8px; bottom: 6px; width: 10px; background: #e11d2a; border-radius: 5px; }}
.lines li.old {{ color: #a9a9a9; }} .lines li.old::before {{ background: #4a4a4a; }}
#cta {{ position: absolute; top: 560px; left: 96px; z-index: 6; }}"""
    body = f"""{_photo(v, "")}<div class="shade"></div>{_brand(v)}
<div class="cta" id="cta"><span class="emoji">👇</span> पूरी ख़बर कैप्शन में</div>
<div class="panel" id="panel">{f'<div class="loc" id="loc"><span class="emoji">📍</span> {v["location"]}</div>' if v["location"] else ''}
<div class="head" id="head">{html.escape(v["before"])}{hl}{html.escape(v["after"])}</div>{lines}</div>"""
    js = """
(function fit() { const pn = $('panel'), lis = document.querySelectorAll('.lines li'); let fs = 58;
  while (pn.scrollHeight > pn.clientHeight + 2 && fs > 40) { fs -= 2; lis.forEach((li) => li.style.fontSize = fs + 'px'); } })();
const KS = (REEL_S - %(H)s) / 10, LS = [1.2 * KS, 3.8 * KS, 6.4 * KS];   // spread over a longer (voiced) reel
window.setT = (t) => { const S = %(S)s - %(H)s;
  $('img').style.transform = `scale(${1.02 + 0.1 * t / S})`;   // photo already on screen under the fading cover
  show($('logo'), (t + 0.2) / 0.4, -60, 0); show($('tag'), (t + 0.2) / 0.4, 60, 0); show($('loc'), (t + 0.1) / 0.4, 0, 20);
  show($('head'), (t + 0.15) / 0.45, 0, 40);   // starts while the cover fades, so there is no empty moment
  const mk = $('mk'); if (mk) { mk.style.backgroundSize = `${100 * ease((t - 0.6) / 0.7)}% 100%`; mk.style.color = t > 1.0 ? '#111' : '#fff'; }
  document.querySelectorAll('.lines li').forEach((li, i) => { show(li, (t - LS[i]) / 0.45, 0, 50);
    li.className = (LS[i + 1] !== undefined && t > LS[i + 1] && i < 2) ? 'old' : ''; });
  show($('cta'), (t - 8.6 * KS) / 0.4, 0, 0, 0.6); prog(t + HK); };""".replace("%(S)s", str(SECONDS)).replace("%(H)s", str(HOOK)).replace("HK", str(HOOK))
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
.s {{ position: absolute; top: 300px; bottom: 470px; left: 100px; right: 140px; display: flex; flex-direction: column; justify-content: center; }}
.kick {{ font-size: 38px; font-weight: 600; color: #ffd400; margin-bottom: 24px; }}
.big {{ font-size: {v['hsize'] + 12}px; font-weight: 800; line-height: 1.25; }}
.num {{ font-size: 44px; font-weight: 800; color: #111; background: #ffd400; align-self: flex-start; padding: 6px 22px 0; border-radius: 12px; margin-bottom: 26px; }}
.mid {{ font-size: 68px; font-weight: 800; line-height: 1.28; }}
.follow {{ margin-top: 34px; font-size: 40px; color: #ddd; }}
.dots {{ position: absolute; top: 1430px; left: 100px; display: flex; gap: 14px; }}
.dots i {{ width: 22px; height: 22px; border-radius: 11px; background: rgba(255,255,255,.35); }}
.dots i.on {{ background: #ffd400; width: 54px; }}"""
    body = (_photo(v, "") + _brand(v) + "".join(f'<div class="s" id="s{i}">{s}</div>' for i, s in enumerate(slides))
            + '<div class="dots">' + "".join(f'<i id="d{i}"></i>' for i in range(len(slides))) + "</div>")
    js = """
const S = document.querySelectorAll('.s').length; const starts = [0.0, 1.5, 3.9, 6.3, 8.6].slice(0, S).map((x) => x * REEL_S / 12);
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
.loc {{ position: absolute; top: 650px; left: 96px; font-size: 38px; font-weight: 600; color: #ffd400; }}
.head {{ position: absolute; top: 710px; left: 96px; right: 140px; font-size: {v['hsize'] + 6}px; font-weight: 800; line-height: 1.22;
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
.panel {{ position: absolute; top: 820px; left: 96px; right: 140px; }}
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
.ttl { position: absolute; top: 280px; left: 96px; right: 140px; font-size: 62px; font-weight: 800; line-height: 1.25; }
.card { position: absolute; left: 96px; right: 140px; border-radius: 30px; padding: 30px 40px 24px; }
.card .l { font-size: 40px; font-weight: 600; } .card .n { font-size: 130px; font-weight: 800; line-height: 1.1; }
.card .u { font-size: 38px; }
#before { top: 560px; background: #262626; color: #ccc; }
#after { top: 1010px; background: #ffd400; color: #111; }
.chg { position: absolute; top: 915px; left: 96px; right: 140px; text-align: center; font-size: 46px; font-weight: 800; }
.chg span { background: #e11d2a; color: #fff; border-radius: 40px; padding: 6px 30px 0; }
.foot { position: absolute; top: 1370px; left: 96px; display: flex; gap: 26px; align-items: center; }"""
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


HOOK_KINDS = ("number", "you", "question", "breaking")
NUM_LAND, BRK_LAND = 0.72, 0.18   # when the hook text slams in (number counts up first; breaking bar first)


def hook_kind(post):
    """Gemini's hook_type; a number hook needs a number. Older posts: number if the story has one, else question."""
    k = (post.get("hook_type") or "").strip().lower()
    num = hook_number(post)
    if k not in HOOK_KINDS:
        k = "number" if num else "question"
    if k == "number" and not num:
        k = "question"
    return k


def hook_number(post):
    """{'pre','val','dec','comma','post'} for the count-up, from Gemini's hook_number (else the story's key number)."""
    raw = (post.get("hook_number") or "").strip() or key_number(post)[0]
    m = re.search(r"\d[\d,]*(?:\.\d+)?", raw)
    if not m:
        return None
    digits = m.group(0)
    try:
        val = float(digits.replace(",", ""))
    except ValueError:
        return None
    return {"pre": raw[:m.start()], "post": raw[m.end():], "val": val, "comma": "," in digits,
            "dec": len(digits.split(".")[1]) if "." in digits else 0}


def sfx_events(kind):
    """(sound, start second, volume) — must match the animation times in _with_hook."""
    ev = []
    if kind == "number":
        ev += [("click", round(i * 0.1, 2), 0.55) for i in range(7)] + [("impact", NUM_LAND - 0.04, 1.0)]
    elif kind == "breaking":
        ev += [("alert", 0.0, 0.8), ("slam", BRK_LAND - 0.03, 1.0)]
    else:
        ev += [("slam", 0.0, 1.0)]
    ev += [("whoosh", CTA_IN - 0.05, 0.9), ("click", TAP1, 1.0), ("click", TAP2, 1.0), ("ding", TAP2 + 0.05, 0.7)]
    return ev


def _with_hook(v, css, body, js, kind="question", num=None, cta_pos="top", cta=True):
    """The first 2 s, made to stop the scroll: picture pushing in fast, a white flash, the hook slamming in with a
    shake + sound (number: counts up then slams; breaking: flashing red bar; you: talks to the viewer).
    Frame 0 shows the finished hook — it is also the reel's thumbnail. Then the story, and at ~4 s the
    Follow + Subscribe buttons slide in and a finger taps both."""
    # owner 2026-12-20 (hook override): a real photo of the person beats a generic stock clip on the opening cover
    face = v.get("hook_photo") and v["photo"]
    plain = v.get("hook_plain") and not face   # a named person but no real photo: no stranger's face on the cover
    # (the topic photo, blurred so no face can be recognised; no photo: the category colour)
    bg = ((f'<div class="hbg" style="background-image:url({v["photo"]}); filter: blur(34px) brightness(.55) saturate(1.2)"></div>'
           if v["photo"] else
           f'<div class="hbg" style="background: radial-gradient(circle at 50% 40%, {v["accent"]} 0, #0b0b0b 75%)"></div>') if plain else
          '<div class="hbg" style="background:#0b0b0b"></div>' if v.get("hook_black") and not v["photo"] and not v.get("video") else
          '<div class="hbg" style="background:none"></div>' if v.get("video") and not face else
          f'<div class="hbg{" whole" if v["tall"] else ""}" style="background-image:url({v["photo"]})"></div>' if v["photo"] else
          f'<div class="hbg" style="background: radial-gradient(circle at 50% 40%, {v["accent"]} 0, #0b0b0b 75%)"></div>')
    kick = ("" if kind == "breaking" else
            '<div class="kick" id="hk"><span class="emoji">👉</span> आपके काम की ख़बर</div>' if kind == "you" else
            f'<div class="kick" id="hk"><span class="emoji">{v["emoji"]}</span> {v["label"]}</div>')
    numdiv = '<div class="knum" id="kn"><span id="knv"></span></div>' if kind == "number" and num else ""
    brk = ('<div class="brk" id="hb"><div class="dot" id="hbd"></div>BREAKING · ब्रेकिंग</div>' if kind == "breaking" else "")
    body += (f'<div id="hook">{bg}<div class="hfade"></div>{brk}<div class="flash" id="hf"></div>'
             f'<div class="logo hlogo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>'
             f'<div class="hin" id="hin">{kick}{numdiv}'
             f'<div class="htx{" q" if kind == "question" else ""}" id="ht">{_hook_html(v)}</div></div></div>'
             f'<div id="fcta" class="{cta_pos}"{"" if cta else " style=\'display:none\'"}><div class="fb f1" id="fb1"><span class="emoji">👤</span> <b id="fb1t">Follow</b></div>'
             f'<div class="fb f2" id="fb2"><span class="emoji">🔔</span> <b id="fb2t">Subscribe</b></div>'
             f'<div class="finger" id="fing"><span class="emoji">👆</span></div></div>')
    js += """
const HKIND = '%(K)s', NUM = %(NUM)s, HD = %(H)s, LAND = %(LAND)s;
function fmtNum(x) { if (!NUM) return ''; const d = NUM.dec;
  const s = NUM.comma ? x.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }) : x.toFixed(d);
  return NUM.pre + s + NUM.post; }
function fitHook() { const box = $('hin'), t = $('ht'), kn = $('kn');
  if (kn) { $('knv').textContent = fmtNum(NUM.val); let f = 190; kn.style.fontSize = f + 'px';
    while (kn.scrollWidth > box.clientWidth + 2 && f > 90) { f -= 8; kn.style.fontSize = f + 'px'; } }
  let fs = kn ? 104 : 168; t.style.fontSize = fs + 'px';
  // content is packed to the bottom, so too much text sticks out at the top (emoji overhang at the bottom is ignored)
  const over = () => box.firstElementChild.getBoundingClientRect().top < box.getBoundingClientRect().top - 2
                     || t.scrollWidth > box.clientWidth + 2;
  while (over() && fs > 64) { fs -= 4; t.style.fontSize = fs + 'px'; } }
fitHook(); document.fonts.ready.then(fitHook);   // again once the real fonts are in
const shake = (x) => (x > 0 && x < 0.32) ? 12 * Math.sin(x * 75) * (1 - x / 0.32) : 0;
// finger positions: over the middle of each button
const FC = $('fcta'), B1 = $('fb1'), B2 = $('fb2'), FG = $('fing');
function fpos(b) { return [b.offsetLeft + b.offsetWidth / 2 - 30, b.offsetTop + b.offsetHeight / 2 - 10]; }
function cta(t) { const a = %(CI)s, t1 = %(T1)s, t2 = %(T2)s, z = %(CO)s;
  const pin = ease((t - a) / 0.3), pout = ease((t - z) / 0.3);
  FC.style.opacity = Math.min(pin, 1 - pout); FC.style.transform = `translateY(${(1 - pin) * 140 + pout * 140}px)`;
  const p1 = fpos(B1), p2 = fpos(B2), start = [p2[0] + 260, p2[1] + 260];
  let x, y; const m1 = ease((t - a - 0.25) / 0.4), m2 = ease((t - t1 - 0.1) / 0.4);
  if (t < t1 + 0.1) { x = start[0] + (p1[0] - start[0]) * m1; y = start[1] + (p1[1] - start[1]) * m1; }
  else { x = p1[0] + (p2[0] - p1[0]) * m2; y = p1[1] + (p2[1] - p1[1]) * m2; }
  const press = (Math.abs(t - t1) < 0.08 || Math.abs(t - t2) < 0.08) ? 0.82 : 1;
  FG.style.opacity = clamp((t - a - 0.2) / 0.2) * (1 - pout);
  FG.style.transform = `translate(${x}px, ${y}px) scale(${press})`;
  B1.style.transform = `scale(${Math.abs(t - t1) < 0.08 ? 0.93 : 1})`; B2.style.transform = `scale(${Math.abs(t - t2) < 0.08 ? 0.93 : 1})`;
  const d1 = t >= t1, d2 = t >= t2;
  B1.classList.toggle('done', d1); $('fb1t').textContent = d1 ? 'Following ✓' : 'Follow';
  B2.classList.toggle('done', d2); $('fb2t').textContent = d2 ? 'Subscribed ✓' : 'Subscribe'; }
const story = window.setT;
window.setT = (t0) => { story(Math.max(0, t0 - HD));
  const t = t0 === 0 ? 1.3 : t0;   // frame 0 = the finished hook (it is the thumbnail too)
  document.body.classList.toggle('cover', t0 < HD - 0.25);
  const hk = $('hook'); hk.style.opacity = 1 - ease((t0 - (HD - 0.25)) / 0.3); hk.style.display = t0 > HD + 0.1 ? 'none' : 'block';
  hk.querySelector('.hbg').style.transform = `scale(${1.32 - 0.22 * ease(t / 0.45) - 0.06 * clamp(t / HD)})`;
  $('hf').style.opacity = t0 === 0 ? 0 : Math.max(0, 0.6 * (1 - t / 0.16));
  const kn = $('kn');
  if (kn) { const c = ease(clamp(t / (LAND - 0.04))); $('knv').textContent = fmtNum(t >= LAND - 0.04 ? NUM.val : NUM.val * c);
    const sl = clamp((t - LAND + 0.04) / 0.14); kn.style.transform = t < LAND - 0.04 ? `scale(${0.85 + 0.15 * c})` : `scale(${1.25 - 0.25 * ease(sl)})`; }
  const hb = $('hb'); if (hb) { const on = t < 1.3 && Math.floor(t * 6) %% 2 === 1;
    hb.style.background = on ? '#fff' : '#e11d2a'; hb.style.color = on ? '#e11d2a' : '#fff'; $('hbd').style.background = on ? '#e11d2a' : '#fff';
    hb.style.transform = `translateX(${(1 - ease(t / 0.15)) * -1080}px)`; }
  show($('hk'), (t - 0.05) / 0.2, -40, 0);
  const s = clamp((t - LAND) / 0.16), ht = $('ht');
  ht.style.opacity = t < LAND ? 0 : 1; ht.style.transform = `scale(${1.9 - 0.9 * ease(s)})`;
  $('hin').style.transform = `translateX(${shake(t - LAND - 0.16)}px)`;
  cta(t0); prog(t0); };""" % {"K": kind, "NUM": json.dumps(num, ensure_ascii=False) if num else "null", "H": HOOK,
                             "LAND": NUM_LAND if kind == "number" and num else BRK_LAND if kind == "breaking" else 0,
                             "CI": CTA_IN, "T1": TAP1, "T2": TAP2, "CO": CTA_OUT}
    if v.get("hide"):
        css += HIDE_CSS
        js += HIDE_JS % {"REV": v["hide"]["rev"]}
    return css, body, js



# ------------------------------------------------------------------ TV-news look family (owner approved 'alert', 2026-12-12)
# They have their OWN opening (no shared 2 s hook cover), so even the first frame / thumbnail looks different.
OWN_OPENING = {"alert", "live", "paper", "split", "glass"}
THEMES = {   # bar text, main colour, text on the bar, flashing bar?, photo tint (top colour)
    "alert": ("BREAKING NEWS · अभी-अभी", "#e11d2a", "#fff", True, "rgba(120,0,0,.35)"),
}


def _alert_family(v, theme):
    """TV-news alert: coloured bar sliding in at the top, pulsing frame, tinted photo, headline in a white box,
    story lines in coloured boxes, a ticker along the bottom. 'alert' (breaking only) flashes red/white."""
    bar, col, fg, flash, tint = THEMES[theme]
    lines = "".join(f'<div class="al" id="l{i}">{x}</div>' for i, x in enumerate(v["lines"]))
    tick = html.escape(v["headline"])
    css = f"""
#phwrap, #img.photo {{ inset: 0; }} #img {{ background-position: center 25%; filter: saturate(.75) contrast(1.1); }}
.tint {{ position: absolute; inset: 0; background: linear-gradient({tint}, rgba(0,0,0,.55) 40%, rgba(0,0,0,.9) 75%); }}
#frame {{ position: absolute; inset: 0; border: 16px solid {col}; z-index: 7; pointer-events: none; }}
#bar {{ position: absolute; left: 0; right: 0; top: 220px; height: 120px; background: {col}; color: {fg}; display: flex;
        align-items: center; justify-content: center; gap: 22px; font-size: 64px; font-weight: 800; letter-spacing: 2px;
        z-index: 6; overflow: hidden; }}
#bar .d {{ width: 36px; height: 36px; border-radius: 18px; background: {fg}; }}
#bar .shine {{ position: absolute; top: 0; bottom: 0; width: 160px; background: linear-gradient(90deg, rgba(255,255,255,0), rgba(255,255,255,.45), rgba(255,255,255,0)); }}
.logo {{ top: 370px; }} .tag {{ top: 378px; }}
#hd {{ position: absolute; left: 90px; right: 140px; top: 560px; background: #fff; color: #111; font-size: {v['hsize'] - 10}px;
       font-weight: 800; line-height: 1.2; padding: 22px 28px 12px; border-left: 18px solid {col}; border-radius: 8px; }}
#al {{ position: absolute; left: 90px; right: 140px; top: 860px; }}
.al {{ background: {col}; color: {fg}; font-size: 50px; font-weight: 600; line-height: 1.28; padding: 14px 22px 6px;
       border-radius: 10px; margin-bottom: 14px; opacity: 0; box-shadow: 0 8px 24px rgba(0,0,0,.4); }}
#tk {{ position: absolute; left: 0; right: 0; top: 1470px; height: 90px; background: #111; overflow: hidden; z-index: 6;
       border-top: 6px solid {col}; }}
#tk .lab {{ position: absolute; left: 0; top: 0; bottom: 0; background: {col}; color: {fg}; padding: 16px 26px 0; font-size: 44px; font-weight: 800; z-index: 2; }}
#tk .run {{ position: absolute; top: 14px; white-space: nowrap; font-size: 46px; font-weight: 600; color: #fff; }}"""
    body = f"""{_photo(v, "")}<div class="tint"></div><div id="frame"></div>
<div id="bar"><div class="d" id="bd"></div>{bar}<div class="shine" id="sh"></div></div>{_brand(v)}
<div id="hd">{_emoji_spans(html.escape(v["headline"]))}</div><div id="al">{lines}</div>
<div id="tk"><div class="lab">ताज़ा</div><div class="run" id="run">{(tick + " &nbsp;•&nbsp; ") * 4}</div></div>"""
    js = """
const FLASH = %(F)s, COL = '%(C)s', FG = '%(G)s';
const KS = (REEL_S - 1.2) / 10, LS = [1.6 * KS + 0.6, 4.4 * KS + 0.6, 7.2 * KS + 0.6];
(function fitl() { const box = $('al'); let f = 50; const ls = box.querySelectorAll('.al'); ls.forEach((l) => l.style.opacity = 1);
  box.style.top = ($('hd').offsetTop + $('hd').offsetHeight + 30) + 'px';
  while (box.offsetTop + box.scrollHeight > 1450 && f > 38) { f -= 2; ls.forEach((l) => l.style.fontSize = f + 'px'); }
  ls.forEach((l) => l.style.opacity = 0); })();
window.setT = (t0) => { const t = t0 === 0 ? 1.0 : t0;
  const on = FLASH && t0 > 0 && t < 1.6 && Math.floor(t * 6) %% 2 === 1;
  $('bar').style.background = on ? FG : COL; $('bar').style.color = on ? COL : FG;
  $('bd').style.background = on ? COL : FG; $('bar').style.transform = `translateX(${(1 - ease(t / 0.2)) * -1080}px)`;
  $('bd').style.opacity = FLASH ? 1 : 0.4 + 0.6 * Math.abs(Math.sin(t * 4));
  $('sh').style.left = `${-200 + ((t * 700) %% 2400)}px`;
  $('frame').style.opacity = 0.55 + 0.45 * Math.abs(Math.sin(t * 3.2));
  $('img').style.transform = `scale(${1.06 + 0.1 * t / REEL_S})`;
  show($('hd'), (t - 0.25) / 0.3, 0, 0, 1.4);
  document.querySelectorAll('.al').forEach((l, i) => show(l, (t0 - LS[i]) / 0.3, -80, 0));
  $('run').style.left = `${300 - (t * 160) %% ($('run').scrollWidth / 4)}px`;
  show($('logo'), t / 0.3, -60, 0); show($('tag'), t / 0.3, 60, 0); prog(t0); };""" % {
        "F": "true" if flash else "false", "C": col, "G": fg}
    return css, body, js


def alert(v):
    return _alert_family(v, "alert")


def live(v):
    """Live TV broadcast: full-screen photo, blinking 'LIVE' badge + clock, channel-style lower third with the
    headline; the 3 story lines replace each other in a strip under it; ticker at the bottom."""
    lines = "".join(f'<div class="lv" id="l{i}">{x}</div>' for i, x in enumerate(v["lines"]))
    tick = html.escape(v["headline"])
    css = f"""
#phwrap, #img.photo {{ inset: 0; }} #img {{ background-position: center 25%; }}
.tint {{ position: absolute; inset: 0; background: linear-gradient(rgba(0,0,0,.45), rgba(0,0,0,0) 25%, rgba(0,0,0,.15) 45%, rgba(0,0,0,.85) 80%); }}
#live {{ position: absolute; top: 230px; left: 90px; display: flex; align-items: center; gap: 16px; z-index: 6; }}
#live .b {{ background: #e11d2a; padding: 8px 24px 2px; border-radius: 8px; font-size: 52px; font-weight: 800; display: flex; align-items: center; gap: 14px; }}
#live .d {{ width: 26px; height: 26px; border-radius: 13px; background: #fff; }}
#live .c {{ background: rgba(0,0,0,.65); padding: 8px 20px 2px; border-radius: 8px; font-size: 44px; font-weight: 700; }}
#lt {{ position: absolute; left: 0; right: 0; top: 840px; z-index: 5; }}
#lt .k {{ display: inline-block; margin-left: 50px; background: #ffd400; color: #111; font-size: 40px; font-weight: 800; padding: 8px 24px 0; }}
#lt .h {{ background: linear-gradient(90deg, #0b1f5e, #1d4ed8); border-top: 6px solid #ffd400; padding: 24px 110px 14px 50px;
          font-size: {v['hsize'] - 12}px; font-weight: 800; line-height: 1.2; }}
#strip {{ position: relative; background: rgba(255,255,255,.96); color: #111; min-height: 150px; }}
.lv {{ position: absolute; left: 90px; right: 140px; top: 18px; font-size: 48px; font-weight: 600; line-height: 1.28; opacity: 0; }}
#tk {{ position: absolute; left: 0; right: 0; top: 1470px; height: 90px; background: #111; overflow: hidden; z-index: 6; border-top: 6px solid #ffd400; }}
#tk .lab {{ position: absolute; left: 0; top: 0; bottom: 0; background: #ffd400; color: #111; padding: 16px 26px 0; font-size: 44px; font-weight: 800; z-index: 2; }}
#tk .run {{ position: absolute; top: 14px; white-space: nowrap; font-size: 46px; font-weight: 600; }}"""
    body = f"""{_photo(v, "")}<div class="tint"></div>{_brand(v)}
<div id="live"><div class="b"><div class="d" id="ld"></div>LIVE</div><div class="c">{v["date"]}</div></div>
<div id="lt"><div class="k" id="k"><span class="emoji">{v["emoji"]}</span> {v["label"]}</div><div class="h" id="h">{_emoji_spans(html.escape(v["headline"]))}</div>
<div id="strip">{lines}</div></div>
<div id="tk"><div class="lab">ताज़ा</div><div class="run" id="run">{(tick + " &nbsp;•&nbsp; ") * 4}</div></div>"""
    js = """
const KS = (REEL_S - 1.2) / 10, LS = [1.4 * KS + 0.6, 4.4 * KS + 0.6, 7.4 * KS + 0.6];
(function fit() { const s = $('strip'), ls = s.querySelectorAll('.lv'); let f = 48, hmax = 0;
  const tall = () => Math.max(...Array.from(ls, (l) => l.offsetHeight));
  while ($('lt').offsetTop + $('lt').offsetHeight - s.offsetHeight + tall() + 40 > 1460 && f > 36) { f -= 2; ls.forEach((l) => l.style.fontSize = f + 'px'); }
  s.style.height = (tall() + 36) + 'px'; })();
window.setT = (t0) => { const t = t0 === 0 ? 1.0 : t0;
  $('img').style.transform = `scale(${1.04 + 0.12 * t / REEL_S})`;
  $('ld').style.opacity = Math.floor(t * 2.5) % 2 ? 0.25 : 1;
  show($('live'), t / 0.3, -60, 0); show($('k'), (t - 0.1) / 0.3, -80, 0);
  $('h').style.transform = `translateX(${(1 - ease((t - 0.15) / 0.35)) * 1080}px)`;
  show($('strip'), (t0 - LS[0] + 0.3) / 0.3, 0, 30);
  document.querySelectorAll('.lv').forEach((l, i) => { const inn = ease((t0 - LS[i]) / 0.3), out = LS[i + 1] ? ease((t0 - LS[i + 1] + 0.2) / 0.25) : 0;
    l.style.opacity = Math.min(inn, 1 - out); l.style.transform = `translateY(${(1 - inn) * 40 - out * 40}px)`; });
  $('run').style.left = `${300 - (t * 160) % ($('run').scrollWidth / 4)}px`;
  show($('logo'), t / 0.3, -60, 0); show($('tag'), t / 0.3, 60, 0); prog(t0); };"""
    return css, body, js


def paper(v):
    """Newspaper front page: off-white paper, masthead with date, a red 'आज की बड़ी ख़बर' stamp slamming in,
    big headline, photo with a caption line, then the 3 story lines as short column paragraphs with drop marks."""
    lines = "".join(f'<div class="pl" id="l{i}"><b>■</b> {x}</div>' for i, x in enumerate(v["lines"]))
    css = f"""
body {{ background: #f3ede1; color: #161616; }}
.grain {{ position: absolute; inset: 0; background: repeating-linear-gradient(0deg, rgba(0,0,0,.025) 0 2px, rgba(0,0,0,0) 2px 5px); }}
#mast {{ position: absolute; top: 120px; left: 90px; right: 90px; text-align: center; border-bottom: 6px double #161616; padding-bottom: 8px; }}
#mast .n {{ font-size: 92px; font-weight: 800; letter-spacing: 2px; line-height: 1.1; }}
#mast .d {{ display: flex; justify-content: space-between; font-size: 30px; font-weight: 600; border-top: 2px solid #161616; padding-top: 8px; margin-top: 4px; }}
.logo, .tag, .prog {{ display: none; }}
#stamp {{ position: absolute; top: 318px; left: 96px; z-index: 6; border: 8px solid #c8102e; color: #c8102e; font-size: 46px; font-weight: 800;
          padding: 10px 22px 2px; border-radius: 10px; background: rgba(243,237,225,.85); transform-origin: center; }}
#hd {{ position: absolute; top: 430px; left: 90px; right: 140px; font-size: {v['hsize']}px; font-weight: 800; line-height: 1.15; }}
#phwrap, #img.photo {{ left: 50px; right: 50px; width: auto; height: 470px; top: 760px; filter: grayscale(.15) sepia(.15); border: 3px solid #161616; }}
#cap {{ position: absolute; left: 50px; right: 50px; font-size: 28px; color: #555; border-bottom: 2px solid #161616; padding-bottom: 6px; }}
#pls {{ position: absolute; left: 90px; right: 140px; }}
.pl {{ font-size: 44px; font-weight: 600; line-height: 1.3; margin-bottom: 12px; opacity: 0; }}
.pl b {{ color: #c8102e; }}"""
    body = f"""<div class="grain"></div>{_brand(v)}
<div id="mast"><div class="n">ख़बर एक नज़र</div><div class="d"><span>{v["date"]}</span><span>{v["label"]}</span><span>{v["location"] or "भारत"}</span></div></div>
<div id="stamp">आज की बड़ी ख़बर</div><div id="hd">{_emoji_spans(html.escape(v["headline"]))}</div>
{_photo(v, "")}<div id="cap">📷 {v["source"] or "ख़बर एक नज़र"}</div><div id="pls">{lines}</div>"""
    js = """
const KS = (REEL_S - 1.2) / 10, LS = [1.8 * KS + 0.6, 4.6 * KS + 0.6, 7.4 * KS + 0.6];
(function lay() { const hd = $('hd'); let f = parseInt(getComputedStyle(hd).fontSize);
  while (hd.offsetHeight > 330 && f > 56) { f -= 4; hd.style.fontSize = f + 'px'; }
  const ph = $('phwrap') || $('img'); ph.style.top = (hd.offsetTop + hd.offsetHeight + 26) + 'px';
  let h = 470; const pls = $('pls'), ls = pls.querySelectorAll('.pl'); ls.forEach((l) => l.style.opacity = 1); let fs = 44;
  const place = () => { ph.style.height = h + 'px'; $('cap').style.top = (ph.offsetTop + h + 8) + 'px';
    pls.style.top = ($('cap').offsetTop + $('cap').offsetHeight + 18) + 'px'; };
  place(); while (pls.offsetTop + pls.offsetHeight > 1460 && h > 300) { h -= 20; place(); }
  while (pls.offsetTop + pls.offsetHeight > 1460 && fs > 34) { fs -= 2; ls.forEach((l) => l.style.fontSize = fs + 'px'); }
  ls.forEach((l) => l.style.opacity = 0); })();
window.setT = (t0) => { const t = t0 === 0 ? 1.2 : t0;
  show($('mast'), t / 0.3, 0, -30); show($('hd'), (t - 0.15) / 0.35, 0, 30);
  const s = clamp((t - 0.55) / 0.18); $('stamp').style.opacity = t < 0.55 ? 0 : 1;
  $('stamp').style.transform = `rotate(-8deg) scale(${2.2 - 1.2 * ease(s)})`;
  show($('phwrap') || $('img'), (t - 0.3) / 0.4, 0, 0, 0.94); $('img').style.transform = `scale(${1.02 + 0.08 * t / REEL_S})`;
  show($('cap'), (t - 0.5) / 0.3, 0, 0);
  document.querySelectorAll('.pl').forEach((l, i) => show(l, (t0 - LS[i]) / 0.35, 0, 24)); };"""
    return css, body, js


def split(v):
    """Split screen: photo on the top half with a slanted cut, a slanted yellow headline band across the cut,
    then the 3 facts as big numbered red circles 1-2-3 on dark."""
    lines = "".join(f'<div class="sf" id="l{i}"><div class="no">{i + 1}</div><div class="tx">{x}</div></div>' for i, x in enumerate(v["lines"]))
    css = f"""
body {{ background: #101010; }}
#phwrap, #img.photo {{ left: 0; top: 0; width: 1080px; height: 860px; clip-path: polygon(0 0, 100% 0, 100% 78%, 0 100%); }}
#img {{ background-position: center 25%; }}
#band {{ position: absolute; left: -40px; right: -40px; top: 640px; transform: rotate(-4deg); background: #ffd400; color: #111;
         padding: 26px 150px 16px 90px; font-size: {v['hsize'] - 14}px; font-weight: 800; line-height: 1.18; z-index: 5;
         box-shadow: 0 16px 40px rgba(0,0,0,.5); border-top: 10px solid #111; }}
#sfs {{ position: absolute; left: 90px; right: 140px; top: 1000px; }}
.sf {{ display: flex; gap: 26px; align-items: flex-start; margin-bottom: 22px; opacity: 0; }}
.sf .no {{ flex: 0 0 86px; height: 86px; border-radius: 43px; background: #e11d2a; font-size: 56px; font-weight: 800;
           display: flex; align-items: center; justify-content: center; padding-top: 6px; box-sizing: border-box; }}
.sf .tx {{ font-size: 46px; font-weight: 600; line-height: 1.28; padding-top: 8px; }}"""
    body = f"""{_photo(v, "")}{_brand(v)}<div id="band">{_emoji_spans(html.escape(v["headline"]))}</div><div id="sfs">{lines}</div>"""
    js = """
const KS = (REEL_S - 1.2) / 10, LS = [1.6 * KS + 0.6, 4.4 * KS + 0.6, 7.2 * KS + 0.6];
(function fit() { const b = $('band'); let f = parseInt(getComputedStyle(b).fontSize);
  while (b.offsetHeight > 300 && f > 50) { f -= 4; b.style.fontSize = f + 'px'; }
  const box = $('sfs'); box.style.top = (b.offsetTop + b.offsetHeight + 90) + 'px';
  const ls = box.querySelectorAll('.sf'); ls.forEach((l) => l.style.opacity = 1); let fs = 46;
  while (box.offsetTop + box.offsetHeight > 1460 && fs > 36) { fs -= 2; box.querySelectorAll('.tx').forEach((x) => x.style.fontSize = fs + 'px'); }
  ls.forEach((l) => l.style.opacity = 0); })();
window.setT = (t0) => { const t = t0 === 0 ? 1.0 : t0;
  $('img').style.transform = `scale(${1.08 - 0.06 * ease(t / 1.2) + 0.06 * t / REEL_S})`;
  $('band').style.transform = `rotate(-4deg) translateX(${(1 - ease((t - 0.1) / 0.3)) * -1200}px)`;
  document.querySelectorAll('.sf').forEach((l, i) => { const p = (t0 - LS[i]) / 0.3; show(l, p, 0, 30);
    l.querySelector('.no').style.transform = `scale(${p > 0 && p < 1.4 ? 1 + 0.35 * Math.sin(Math.min(p, 1) * Math.PI) : 1})`; });
  show($('logo'), t / 0.3, -60, 0); show($('tag'), t / 0.3, 60, 0); prog(t0); };"""
    return css, body, js


def glass(v):
    """Modern glass: the photo blurred full-screen behind, the same photo as a sharp rounded card that floats in,
    the headline under it in white with a gradient underline, and a frosted-glass panel where the facts appear."""
    lines = "".join(f'<div class="gl" id="l{i}">{x}</div>' for i, x in enumerate(v["lines"]))
    bgimg = f'background-image:url({v["photo"]})' if v["photo"] else f'background: {v["accent"]}'
    css = f"""
body {{ background: #0b0b14; }}
#bgb {{ position: absolute; inset: -80px; background-size: cover; background-position: center; filter: blur(40px) brightness(.55) saturate(1.4); {bgimg}; }}
.glow {{ position: absolute; width: 700px; height: 700px; border-radius: 50%; filter: blur(90px); opacity: .55; }}
#g1 {{ left: -250px; top: 1000px; background: #7c3aed; }} #g2 {{ right: -250px; top: 200px; background: #06b6d4; }}
#phwrap, #img.photo {{ left: 120px; top: 225px; width: 840px; height: 430px; border-radius: 36px; box-shadow: 0 30px 70px rgba(0,0,0,.6);
                       border: 3px solid rgba(255,255,255,.35); }}
#hd {{ position: absolute; left: 100px; right: 140px; top: 690px; font-size: {v['hsize'] - 8}px; font-weight: 800; line-height: 1.18; }}
#ul {{ position: absolute; left: 100px; height: 10px; width: 0; border-radius: 5px; background: linear-gradient(90deg, #06b6d4, #a855f7, #f43f5e); }}
#gp {{ position: absolute; left: 96px; right: 130px; padding: 26px 30px 10px; border-radius: 30px; background: rgba(255,255,255,.12);
       border: 2px solid rgba(255,255,255,.28); backdrop-filter: blur(14px); box-shadow: 0 20px 50px rgba(0,0,0,.35); }}
.gl {{ font-size: 48px; font-weight: 600; line-height: 1.3; margin-bottom: 16px; padding-left: 40px; position: relative; opacity: 0; }}
.gl::before {{ content: ""; position: absolute; left: 0; top: 16px; width: 20px; height: 20px; border-radius: 10px; background: linear-gradient(#06b6d4, #a855f7); }}"""
    body = f"""<div id="bgb"></div><div class="glow" id="g1"></div><div class="glow" id="g2"></div>{_photo(v, "")}{_brand(v)}
<div id="hd">{_emoji_spans(html.escape(v["headline"]))}</div><div id="ul"></div><div id="gp">{lines}</div>"""
    js = """
const KS = (REEL_S - 1.2) / 10, LS = [1.6 * KS + 0.6, 4.4 * KS + 0.6, 7.2 * KS + 0.6];
(function fit() { const hd = $('hd'); let f = parseInt(getComputedStyle(hd).fontSize);
  while (hd.offsetHeight > 280 && f > 52) { f -= 4; hd.style.fontSize = f + 'px'; }
  $('ul').style.top = (hd.offsetTop + hd.offsetHeight + 12) + 'px';
  const gp = $('gp'); gp.style.top = (hd.offsetTop + hd.offsetHeight + 56) + 'px';
  const ls = gp.querySelectorAll('.gl'); ls.forEach((l) => l.style.opacity = 1); let fs = 48;
  while (gp.offsetTop + gp.offsetHeight > 1460 && fs > 34) { fs -= 2; ls.forEach((l) => l.style.fontSize = fs + 'px'); }
  ls.forEach((l) => l.style.opacity = 0); })();
window.setT = (t0) => { const t = t0 === 0 ? 1.2 : t0;
  $('bgb').style.transform = `scale(${1 + 0.08 * t / REEL_S})`;
  $('g1').style.transform = `translate(${80 * Math.sin(t * 0.7)}px, ${-60 * Math.cos(t * 0.5)}px)`;
  $('g2').style.transform = `translate(${-80 * Math.sin(t * 0.6)}px, ${60 * Math.cos(t * 0.8)}px)`;
  const pw = $('phwrap') || $('img'); show(pw, t / 0.45, 0, 120, 0.85);
  pw.style.transform += ` rotate(${(1 - ease(t / 0.45)) * -4 + 0.6 * Math.sin(t * 0.9)}deg)`;
  $('img').style.transform = `scale(${1.03 + 0.08 * t / REEL_S})`;
  show($('hd'), (t - 0.3) / 0.35, 0, 30); $('ul').style.width = `${520 * ease((t - 0.6) / 0.5)}px`;
  show($('gp'), (t0 - LS[0] + 0.35) / 0.35, 0, 40, 0.95);
  document.querySelectorAll('.gl').forEach((l, i) => show(l, (t0 - LS[i]) / 0.3, 40, 0));
  show($('logo'), t / 0.3, -60, 0); show($('tag'), t / 0.3, 60, 0); prog(t0); };"""
    return css, body, js



# ------------------------------------------------------------------ CLEAN formats (owner 2026-12-14: less TV clutter)
# One big visual (moving), big captions of what the anchor is saying (one short phrase at a time), small logo.
# No ticker / LIVE / date / tags. v["caps"] = [[start s, end s, text], ...] on the reel's own clock (see captions()).
CLEAN = {"clean_sub", "clean_chip", "clean_split", "clean_three", "clean_full", "clean_glass"}
CLEAN_JS = """
const CAPS = %(CAPS)s, CHD = %(H)s, KW = %(KW)s, CUTS = %(CUTS)s;
function capAt(T) { for (let i = 0; i < CAPS.length; i++) if (T >= CAPS[i][0] && T < CAPS[i][1]) return i; return -1; }
let _ci = -2, _ws = [];
// owner 2026-12-22: words appear as the anchor says them; numbers, names and places pop in yellow
function wordsHtml(s) { const ws = s.split(/\\s+/).filter(Boolean), L = s.length || 1; let pos = 0;
  return ws.map((w) => { const o = pos / L; pos += w.length + 1; const bare = w.replace(/[!?,।.'"“”‘’:]/g, '');
    const kw = /[0-9०-९₹%%]/.test(w) || KW.some((k) => k && (bare === k || (bare.length > 3 && k.includes(bare))));
    return `<span class="w${kw ? ' kw' : ''}" data-o="${o.toFixed(3)}">${esc(w)}</span>`; }).join(' ').replace(/^/, '<span class="ws">') + '</span>'; }
function caption(T, el, pop) { const i = capAt(T);
  if (i !== _ci) { el.innerHTML = i < 0 ? '' : wordsHtml(CAPS[i][2]); _ci = i; _ws = Array.from(el.querySelectorAll('.w')); }
  if (i < 0) { el.style.opacity = 0; return; }
  const a = ease((T - CAPS[i][0]) / 0.14), span = Math.max(0.3, (CAPS[i][1] - CAPS[i][0]) * 0.8);
  el.style.opacity = 1; el.style.transform = pop(a);
  _ws.forEach((w) => { const p = ease((T - CAPS[i][0] - span * w.dataset.o) / 0.12);
    w.style.opacity = 0.15 + 0.85 * p;
    if (w.classList.contains('kw')) w.style.transform = `scale(${p >= 1 ? 1 : 1.35 - 0.35 * p})`; }); }
function cutFlash(T) { const f = document.getElementById('cutfl'); if (!f) return; let o = 0;
  CUTS.forEach((c) => { const d = T - c; if (d >= 0 && d < 0.16) o = Math.max(o, 0.45 * (1 - d / 0.16)); });
  f.style.opacity = o; }"""


CLEAN_WORD_CSS = """
.w { display: inline-block; } .w.kw { color: #ffd400; }
#cutfl { position: absolute; inset: 0; background: #fff; opacity: 0; z-index: 20; pointer-events: none; }"""


def _clean_js(v, body_js):
    return (CLEAN_JS % {"CAPS": json.dumps(v.get("caps") or [], ensure_ascii=False), "H": HOOK,
                        "KW": json.dumps(v.get("keywords") or [], ensure_ascii=False),
                        "CUTS": json.dumps(v.get("cuts") or [])}) + body_js


def clean_sub(v):
    """1 · Subtitle: the visual fills the screen and slowly pushes in; the anchor's words appear as big white
    subtitles in the middle-low part of the screen (yellow bar under the current phrase)."""
    css = """
#phwrap, #img.photo { inset: 0; } #img { background-position: center 30%; }
.sh { position: absolute; left: 0; right: 0; top: 760px; bottom: 0; background: linear-gradient(rgba(0,0,0,0), rgba(0,0,0,.72) 45%, rgba(0,0,0,.85)); }
.logo { transform: scale(.82); transform-origin: 0 0; }
#cap { position: absolute; left: 90px; right: 140px; top: 1020px; min-height: 300px; display: flex; flex-direction: column;
       align-items: center; justify-content: center; text-align: center; font-size: 84px; font-weight: 800; line-height: 1.22;
       text-shadow: 0 4px 0 #000, 0 0 30px rgba(0,0,0,.9); }
#bar { position: absolute; left: 50%; top: 1350px; width: 160px; height: 10px; margin-left: -80px; border-radius: 5px; background: #ffd400; }"""
    body = (f'{_photo(v, "")}<div class="sh"></div><div class="prog" id="prog" style="display:none"></div><div class="logo" id="logo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>'
            f'<div id="cap"></div><div id="bar"></div>')
    js = _clean_js(v, """
window.setT = (t) => { const T = t + CHD;
  $('img').style.transform = `scale(${1.04 + 0.1 * T / REEL_S})`;
  caption(T, $('cap'), (a) => `scale(${0.86 + 0.14 * a})`);
  const i = capAt(T); $('bar').style.transform = `scaleX(${i < 0 ? 0 : ease((T - CAPS[i][0]) / 0.4)})`; };""")
    return css, body, js


def clean_chip(v):
    """2 · Headline + chips: full-screen visual, the headline in a small dark pill at the top all the time, and the
    anchor's words as white text boxes (black letters) sliding up in the lower third, like creator videos."""
    css = f"""
#phwrap, #img.photo {{ inset: 0; }} #img {{ background-position: center 30%; }}
.sh {{ position: absolute; inset: 0; background: linear-gradient(rgba(0,0,0,.45), rgba(0,0,0,0) 30%, rgba(0,0,0,0) 60%, rgba(0,0,0,.45)); }}
.logo {{ transform: scale(.82); transform-origin: 0 0; }}
#hl {{ position: absolute; left: 90px; right: 140px; top: 230px; background: rgba(0,0,0,.62); border-left: 10px solid #e11d2a;
       border-radius: 16px; padding: 18px 26px 10px; font-size: {max(v['hsize'] - 30, 44)}px; font-weight: 800; line-height: 1.22; }}
#cap {{ position: absolute; left: 90px; right: 140px; top: 1080px; text-align: center; }}
#cap span.c {{ display: inline; background: #fff; color: #111; font-size: 70px; font-weight: 800; line-height: 1.5;
       padding: 6px 18px 0; border-radius: 14px; box-decoration-break: clone; -webkit-box-decoration-break: clone;
       box-shadow: 0 10px 30px rgba(0,0,0,.35); }}"""
    body = (f'{_photo(v, "")}<div class="sh"></div><div class="prog" id="prog" style="display:none"></div><div class="logo" id="logo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>'
            f'<div id="hl">{_head_html(v)}</div><div id="cap"></div>')
    js = _clean_js(v, """
const _cap = caption;
caption = (T, el, pop) => { _cap(T, el, pop); const i = capAt(T);
  if (i >= 0 && !el.firstElementChild) el.innerHTML = `<span class="c">${esc(CAPS[i][2])}</span>`; };
window.setT = (t) => { const T = t + CHD;
  $('img').style.transform = `scale(${1.04 + 0.1 * T / REEL_S})`;
  show($('hl'), (t + 0.1) / 0.4, 0, -40);
  caption(T, $('cap'), (a) => `translateY(${(1 - a) * 70}px)`); };""")
    return css, body, js


def clean_split(v):
    """3 · Split: the visual in the top half, a clean dark bottom half with the anchor's words in very big letters
    (left-aligned, red accent line), and the headline as a small label above them."""
    css = f"""
#phwrap, #img.photo {{ left: 0; top: 0; width: 1080px; height: 1000px; }} #img {{ background-position: center 30%; }}
.sh {{ position: absolute; left: 0; right: 0; top: 760px; height: 240px; background: linear-gradient(rgba(11,11,11,0), #0b0b0b); }}
.logo {{ transform: scale(.82); transform-origin: 0 0; }}
#lab {{ position: absolute; left: 96px; right: 140px; top: 1010px; font-size: 38px; font-weight: 700; color: #ffd400; line-height: 1.25; }}
#acc {{ position: absolute; left: 96px; top: 1110px; width: 12px; height: 300px; border-radius: 6px; background: #e11d2a; }}
#cap {{ position: absolute; left: 136px; right: 140px; top: 1110px; height: 300px; display: flex; align-items: center;
        font-size: 80px; font-weight: 800; line-height: 1.2; }}
/* fact tags (owner 2026-12-21): the key facts stay on screen for people watching without sound */
#tags {{ position: absolute; left: 96px; right: 140px; top: 905px; display: flex; flex-wrap: wrap; gap: 14px; z-index: 6; }}
#tags .tg {{ background: rgba(255,255,255,.95); color: #111; font-size: 38px; font-weight: 800; padding: 10px 20px 4px;
            border-radius: 40px; box-shadow: 0 6px 20px rgba(0,0,0,.45); opacity: 0; white-space: nowrap; }}"""
    lab = html.escape(v["hl"] or v["headline"])
    tags = "".join(f'<div class="tg" id="tg{i}">{_emoji_spans(html.escape(x))}</div>' for i, x in enumerate(v.get("fact_tags") or []))
    body = (f'{_photo(v, "")}<div class="sh"></div><div class="prog" id="prog" style="display:none"></div><div class="logo" id="logo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>'
            f'<div id="tags">{tags}</div><div id="lab">{lab}</div><div id="acc"></div><div id="cap"></div>')
    js = _clean_js(v, """
window.setT = (t) => { const T = t + CHD;
  $('img').style.transform = `scale(${1.03 + 0.1 * T / REEL_S})`;
  show($('lab'), (t + 0.1) / 0.4, -40, 0); $('acc').style.transform = `scaleY(${ease((t + 0.1) / 0.4)})`;
  document.querySelectorAll('#tags .tg').forEach((g, i) => show(g, (t - 0.6 - i * 0.35) / 0.3, 0, 30, 0.8));
  caption(T, $('cap'), (a) => `translateX(${(1 - a) * 60}px)`); };""")
    return css, body, js


def clean_three(v):
    """'3 बातें': the visual on top (a new framing + white flash for every fact, like a cut), and below it the three
    facts popping in one by one as big numbered rows (current one bright, earlier ones dimmed). Facts come from
    post['three'] and appear when the anchor says 'पहली / दूसरी / तीसरी' (three_times())."""
    facts = [html.escape(str(x)) for x in (v.get("three") or [])][:3]
    rows = "".join(f'<div class="r" id="r{i}"><div class="n">{i + 1}</div><div class="f">{x}</div></div>' for i, x in enumerate(facts))
    css = """
#phwrap, #img.photo { left: 0; top: 0; width: 1080px; height: 900px; } #img { background-position: center 30%; }
.sh { position: absolute; left: 0; right: 0; top: 680px; height: 220px; background: linear-gradient(rgba(11,11,11,0), #0b0b0b); }
.logo { transform: scale(.82); transform-origin: 0 0; }
#ttl { position: absolute; left: 96px; right: 140px; top: 900px; font-size: 52px; font-weight: 800; color: #ffd400; }
#rows { position: absolute; left: 96px; right: 140px; top: 990px; display: flex; flex-direction: column; gap: 44px; }
.r { display: flex; align-items: center; gap: 28px; opacity: 0; }
.r .n { flex: none; width: 124px; height: 124px; border-radius: 62px; background: #e11d2a; font-size: 74px; font-weight: 800;
        display: flex; align-items: center; justify-content: center; padding-top: 8px; }
.r .f { font-size: 72px; font-weight: 800; line-height: 1.18; }
.r.old .n { background: #3a3a3a; } .r.old .f { color: #9a9a9a; }
#fl { position: absolute; left: 0; top: 0; width: 1080px; height: 900px; background: #fff; opacity: 0; z-index: 4; }"""
    body = (f'{_photo(v, "")}<div class="sh"></div><div id="fl"></div><div class="prog" id="prog" style="display:none"></div>'
            f'<div class="logo" id="logo"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>'
            f'<div id="ttl">{html.escape(v.get("three_title") or "3 बातें जो जाननी ज़रूरी हैं")}</div><div id="rows">{rows}</div>')
    js = _clean_js(v, """
const FT = """ + json.dumps(v.get("three_t") or []) + """, FRAMES = [[1.12, 0, 0], [1.25, -90, 40], [1.2, 80, -30], [1.3, 0, 60]];
window.setT = (t) => { const T = t + CHD;
  let k = 0; FT.forEach((s, i) => { if (T >= s) k = i + 1; });
  const fr = FRAMES[Math.min(k, 3)], since = k ? T - FT[k - 1] : t;
  $('img').style.transform = `scale(${fr[0] + 0.03 * since}) translate(${fr[1]}px, ${fr[2]}px)`;
  $('fl').style.opacity = k && since < 0.18 ? 0.55 * (1 - since / 0.18) : 0;
  show($('ttl'), (t + 0.1) / 0.4, 0, 30);
  document.querySelectorAll('.r').forEach((r, i) => { show(r, (T - FT[i]) / 0.25, -60, 0, 0.9);
    r.classList.toggle('old', FT[i + 1] !== undefined && T >= FT[i + 1]); }); };""")
    return css, body, js


FORMATS = ("number", "you", "three", "question", "plain")
FORMAT_KIND = {"number": "number", "you": "you", "three": "question", "question": "question", "plain": "question"}
LAST_FORMAT = ""


def pick_format(post, remember=True):
    """The format for a B reel: Gemini's first choice, unless that format was used in 2 of the last 3 B reels —
    then its second choice (reel_format_2), if that passes the checks. Keeps the page from repeating one format."""
    from . import store
    hist = store.load("reel_formats", [])
    first = reel_format(post)
    fmt = first
    if first != "plain" and hist[-3:].count(first) >= 2:
        second = reel_format(post, key="reel_format_2")
        if second not in (first, "plain") or (second == "plain" and str(post.get("reel_format_2", "")).strip() == "plain"):
            fmt = second
    if remember:
        store.save("reel_formats", (hist + [fmt])[-30:])
    return fmt


def reel_format(post, key="reel_format"):
    """Gemini's reel_format (or reel_format_2), double-checked: serious news is always 'plain'; 'number' needs a real
    number; 'three' needs exactly 3 facts and the anchor saying पहली/दूसरी/तीसरी; unknown -> 'plain'."""
    f = str(post.get(key) or "").strip().lower()
    facts = post.get("_facts") or {}
    serious = bool(facts.get("crime") or facts.get("sensitive") or "serious" in str(post.get("voice_tone", "")).lower())
    voice = str(post.get("voice") or "")
    if f not in FORMATS or serious:
        return "plain"
    if f == "number" and not hook_number(post):
        return "plain"
    if f == "question" and "?" not in str(post.get("reel_hook") or "") + voice.split("|")[0]:
        return "plain"   # a question format needs an actual question
    if facts.get("politics") and f in ("question", "you"):
        return "plain"   # political stories: no leading questions, no 'this is for you'
    opening = str(post.get("reel_hook") or "") + " " + voice.split("|")[0]
    if f == "you" and not re.search(r"आप|वालों|वाले हैं|\?", opening):
        return "plain"   # 'you' must actually talk to the viewer
    if f == "three" and not (len([x for x in (post.get("three") or []) if str(x).strip()]) == 3
                             and all(any(w in voice for w in ws) for ws in (("पहली", "पहला", "पहले"), ("दूसरी", "दूसरा", "दूसरे"),
                                                                             ("तीसरी", "तीसरा", "तीसरे")))):
        return "plain"
    return f


# ------------------------------------------------------------------ MODERN templates A + C (owner 2026-12-22)
# The picture fills the screen; one font; words appear as the anchor says them, key words on a yellow marker; small
# logo; fact tags. A = big white words on the picture (calm pictures), C = the words in a soft dark glass panel (busy
# pictures) — chosen by busy(). No separate hook cover: the hook is the first big line of the same design.
NO_COVER = {"clean_full", "clean_glass"}
MODERN_CSS = """
#phwrap, #img.photo { inset: 0; } #img { background-position: center 28%; }
.logo2 { position: absolute; top: 120px; left: 70px; z-index: 6; font-size: 38px; font-weight: 800; color: #fff;
         text-shadow: 0 2px 12px rgba(0,0,0,.55); }
.logo2 b { color: #ffd400; }
.tg { display: inline-block; font-size: 34px; font-weight: 600; padding: 6px 18px 0; border-radius: 30px; color: #fff;
      white-space: nowrap; opacity: 0; margin: 0 12px 12px 0; }
#hk { font-size: 92px; font-weight: 800; line-height: 1.16; }
#cap { font-size: 74px; font-weight: 800; line-height: 1.26; min-height: 190px; }
#txt .w { display: inline-block; } #txt .w.kw { background: #ffd400; color: #111; padding: 0 10px; border-radius: 8px; text-shadow: none; }"""
MODERN_JS = """
window.setT = (t) => { const T = t;   // no hook cover: the page clock is the reel clock
  const im = $('img'); if (im) im.style.transform = `scale(${1.04 + 0.08 * T / REEL_S})`;
  const hk = $('hk'), cap = $('cap');
  if (T < CHD) { const a = ease(T / 0.3); hk.style.opacity = t === 0 ? 1 : Math.min(1, a) * (1 - ease((T - CHD + 0.2) / 0.2));
    hk.style.transform = `scale(${t === 0 ? 1 : 0.9 + 0.1 * a})`; hk.style.display = 'block'; cap.style.display = 'none'; }
  else { hk.style.display = 'none'; cap.style.display = 'block'; caption(T, cap, (a) => `translateY(${(1 - a) * 30}px)`); }
  document.querySelectorAll('.tg').forEach((g, i) => show(g, (T - CHD - 0.4 - i * 0.3) / 0.3, 0, 20, 0.85)); };"""


def _modern_parts(v):
    tags = "".join(f'<div class="tg" id="tg{i}">{_emoji_spans(html.escape(x))}</div>' for i, x in enumerate(v.get("fact_tags") or []))
    hook = v.get("hooktext") or v["headline"]
    return tags, hook


def clean_full(v):
    """A · full-screen: big white words on the picture, a soft dark fade at the bottom."""
    tags, hook = _modern_parts(v)
    css = MODERN_CSS + """
.sh { position: absolute; inset: 0; background: linear-gradient(rgba(0,0,0,.4), rgba(0,0,0,0) 22%, rgba(0,0,0,0) 44%, rgba(0,0,0,.86) 80%); }
#txt { position: absolute; left: 70px; right: 150px; bottom: 470px; color: #fff; text-shadow: 0 4px 20px rgba(0,0,0,.6); }
#tags { margin-bottom: 18px; } .tg { border: 2px solid rgba(255,255,255,.8); background: rgba(0,0,0,.25); }"""
    body = (f'{_photo(v, "")}<div class="sh"></div><div class="prog" id="prog" style="display:none"></div>'
            f'<div class="logo2" id="logo">ख़बर <b>एक नज़र</b></div>'
            f'<div id="txt"><div id="tags">{tags}</div><div id="hk"></div><div id="cap"></div></div>')
    js = _clean_js(v, MODERN_JS + "\n$('hk').innerHTML = wordsHtml(" + json.dumps(hook, ensure_ascii=False) + ");")
    return css, body, js


def clean_glass(v):
    """C · glass: the full picture, the words inside a soft dark rounded panel (readable on busy pictures)."""
    tags, hook = _modern_parts(v)
    css = MODERN_CSS + """
.sh { position: absolute; inset: 0; background: linear-gradient(rgba(0,0,0,.32), rgba(0,0,0,0) 25%, rgba(0,0,0,.2)); }
#txt { position: absolute; left: 50px; right: 130px; bottom: 420px; padding: 40px 46px 30px; border-radius: 44px; color: #fff;
       background: rgba(12,12,16,.66); border: 1px solid rgba(255,255,255,.18); box-shadow: 0 20px 60px rgba(0,0,0,.35); }
#tags { margin-bottom: 14px; } .tg { background: rgba(255,255,255,.14); font-size: 30px; }
#hk { font-size: 86px; } #cap { font-size: 68px; min-height: 172px; }"""
    body = (f'{_photo(v, "")}<div class="sh"></div><div class="prog" id="prog" style="display:none"></div>'
            f'<div class="logo2" id="logo">ख़बर <b>एक नज़र</b></div>'
            f'<div id="txt"><div id="tags">{tags}</div><div id="hk"></div><div id="cap"></div></div>')
    js = _clean_js(v, MODERN_JS + "\n$('hk').innerHTML = wordsHtml(" + json.dumps(hook, ensure_ascii=False) + ");")
    return css, body, js


def busy(path) -> bool:
    """A 'busy' picture (crowds, stadium, lots of detail) gets the glass panel (C); a calm one gets A."""
    from PIL import Image, ImageFilter, ImageStat
    p = Path(path)
    try:
        if p.suffix.lower() in (".mp4", ".mov", ".webm"):
            frame = p.with_name(p.stem + "_busy.jpg")
            subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-ss", "1", "-i", str(p), "-frames:v", "1", str(frame)], check=True)
            p = frame
        im = Image.open(p).convert("L").resize((270, 480))
        edges = ImageStat.Stat(im.crop((0, 230, 270, 480)).filter(ImageFilter.FIND_EDGES)).mean[0]   # where the words sit
        return edges > 18
    except Exception:
        return True


def cut_times(caps, total, min_len=2.8, max_len=5.5):
    """Where the background cuts to the next shot: at the start of a caption phrase (after the 2 s hook), never
    sooner than min_len after the last cut; a long phrase gets a cut in its middle too. Returns [0, c1, …, total]."""
    marks, last = [0.0], 0.0
    if total > 8:   # owner 2026-12-30: something moves in the first 1.5 s (40-60% of viewers leave in the first 3 s)
        marks, last = [0.0, FIRST_CUT], FIRST_CUT
    starts = [c[0] for c in caps if c[0] >= HOOK - 0.05] or [HOOK]
    for s in starts + [total]:
        while s - last > max_len:          # nothing new for a long time: cut anyway
            last += max_len * 0.8
            marks.append(round(last, 2))
        if s - last >= min_len and total - s >= 1.2:
            marks.append(round(s, 2)); last = s
    if total - marks[-1] < 1.2 and len(marks) > 1:
        marks.pop()
    return marks + [round(total, 2)]


WIDE_TOP = 330   # where a horizontal photo starts: below the logo, closer to the text (owner 2026-12-28)


FIT_TOP = 200    # where a 4:5 / square picture starts (below the logo), on a blurred copy of itself


def _photo_ratio(src):
    """width / height of a photo or video file, else None."""
    try:
        if Path(src).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            from PIL import Image
            iw, ih = Image.open(src).size
        else:
            import imageio_ffmpeg
            gen = imageio_ffmpeg.read_frames(str(src))
            iw, ih = next(gen)["size"]
            gen.close()
        return iw / max(ih, 1)
    except Exception:
        return None


def build_montage(sources, marks, out):
    """One background video from several shots (videos and photos): shot k runs from marks[k] to marks[k+1]; every
    shot slowly pans in its own direction (photos too). Sources repeat if there are fewer shots than cuts."""
    W2, H2 = int(W * 1.06) // 2 * 2, int(H * 1.06) // 2 * 2   # owner 2026-12-28: 6% pan room (was 12%: extra blur)
    pans = [("(iw-ow)*t/D", "(ih-oh)/2"), ("(iw-ow)*(1-t/D)", "(ih-oh)/2"), ("(iw-ow)/2", "(ih-oh)*t/D"),
            ("(iw-ow)/2", "(ih-oh)*(1-t/D)"), ("(iw-ow)*t/D", "(ih-oh)*t/D")]
    ins, chains, labels = [], [], []
    for k in range(len(marks) - 1):
        d = round(marks[k + 1] - marks[k], 3)
        src = Path(sources[k % len(sources)])
        reuse = k // len(sources)
        if src.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            ins += ["-loop", "1", "-t", f"{d + 0.2:.2f}", "-i", str(src)]
        else:
            ins += ["-stream_loop", "-1", "-ss", f"{reuse * 2.5:.2f}", "-t", f"{d + 0.2:.2f}", "-i", str(src)]
        x, y = pans[k % len(pans)]
        ar = _photo_ratio(src)
        photo = src.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
        if ar and 0.62 < ar <= 1.15:
            # owner 2026-12-29: keep the original shape — a 4:5 / square picture is shown WHOLE (no cutting, no zoom),
            # on a dark blurred copy of itself that fills the screen
            hf = min(H - FIT_TOP, int(W / ar) // 2 * 2)
            chains.append(f"[{k}:v]fps={FPS},setsar=1,split[a{k}][b{k}];"
                          f"[a{k}]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,crop={W // 4}:{H // 4},"
                          f"boxblur=12:2,scale={W}:{H},eq=brightness=-0.22[bg{k}];"
                          f"[b{k}]scale={W}:{hf}:force_original_aspect_ratio=decrease:flags=lanczos,unsharp=5:5:0.5:5:5:0.0[fg{k}];"
                          f"[bg{k}][fg{k}]overlay=(W-w)/2:{FIT_TOP},trim=duration={d},setpts=PTS-STARTPTS[s{k}]")
        elif ar and ar <= 0.62 and not photo:
            # a tall clip (Instagram reels, Shorts): full screen exactly as it is — no extra zoom
            chains.append(f"[{k}:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1,"
                          f"trim=duration={d},setpts=PTS-STARTPTS[s{k}]")
        elif ar and ar > 1.15 and not photo:
            # a horizontal clip: whole at the top, black below (like horizontal photos), no pan
            hb = min(860, int(W / ar) // 2 * 2)
            chains.append(f"[{k}:v]fps={FPS},scale={W}:{hb}:flags=lanczos,setsar=1,pad={W}:{H}:0:{WIDE_TOP}:black,"
                          f"trim=duration={d},setpts=PTS-STARTPTS[s{k}]")
        elif ar and ar > 1.15:
            # owner 2026-12-28: a horizontal photo is shown WHOLE at the top (below the logo, in the safe area), with
            # a slow pan; the bottom stays black, where our text sits — no cutting, no blurry 3x enlarging
            hb = min(860, int(W / ar) // 2 * 2)
            ws = int(W * 1.05) // 2 * 2
            chains.append(f"[{k}:v]fps={FPS},scale={ws}:-2:flags=lanczos,setsar=1,unsharp=5:5:0.5:5:5:0.0,"
                          f"crop={W}:{hb}:x='(iw-ow)*t/{d}':y='(ih-oh)/2',pad={W}:{H}:0:{WIDE_TOP}:black,"
                          f"trim=duration={d},setpts=PTS-STARTPTS[s{k}]")
        else:
            chains.append(f"[{k}:v]fps={FPS},scale={W2}:{H2}:force_original_aspect_ratio=increase:flags=lanczos,crop={W2}:{H2},setsar=1,"
                          "unsharp=5:5:0.6:5:5:0.0,"
                          f"crop={W}:{H}:x='{x.replace('D', str(d))}':y='{y.replace('D', str(d))}',"
                          f"trim=duration={d},setpts=PTS-STARTPTS[s{k}]")
        labels.append(f"[s{k}]")
    chains = [c.replace(",trim=duration=", ",setsar=1,trim=duration=") for c in chains]   # odd sizes: same pixel shape for concat
    fc = ";".join(chains) + f";{''.join(labels)}concat=n={len(labels)}:v=1:a=0[v]"
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error"] + ins + ["-filter_complex", fc, "-map", "[v]", "-an",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


def three_times(post, voice_secs, outro, cta_at):
    """When the anchor starts each of the 3 facts: where 'पहली/पहला', 'दूसरी/दूसरा', 'तीसरी/तीसरा' fall in her script
    (share of the spoken characters). Without those words: spread evenly between the hook and the call to action."""
    text = " ".join(str(post.get("voice") or "").replace("|", " ").split())
    end = cta_at or SECONDS - 2.6
    if voice_secs and text:
        full = (text + " " + outro) if outro else text
        out = []
        for words in (("पहली", "पहला", "पहले"), ("दूसरी", "दूसरा", "दूसरे"), ("तीसरी", "तीसरा", "तीसरे")):
            i = min((full.find(w) for w in words if full.find(w) >= 0), default=-1)
            out.append(round(max(i / len(full) * voice_secs, HOOK), 2) if i >= 0 else None)
        if all(out) and out == sorted(out):
            return out
    span = (end - HOOK) / 3
    return [round(HOOK + i * span, 2) for i in range(3)]


# owner 2026-12-22: subtitles show numbers as digits ("IPL 2027", "30 घायल") while she still says them in words.
# Lone एक/दो stay words (एक नज़र, "दो" = give); लाख/करोड़ stay words after the digits ("7 लाख करोड़").
_HN = ("एक दो तीन चार पांच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस इक्कीस बाईस तेईस "
       "चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस "
       "चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरेपन चौवन "
       "पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरेसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर "
       "बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी "
       "सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे").split()
HINDI_NUM = {w: i + 1 for i, w in enumerate(_HN)}
HINDI_NUM.update({"पाँच": 5, "छः": 6, "पन्द्रह": 15, "छे": 6})
_MULT = {"सौ": 100, "हज़ार": 1000, "हजार": 1000}


def digits(text: str) -> str:
    """'दो हज़ार सत्ताईस' -> '2027', 'तीस से अधिक' -> '30 से अधिक' (subtitles only)."""
    toks, out, i = str(text).split(" "), [], 0
    while i < len(toks):
        j, total, cur, used, tail = i, 0, 0, 0, ""
        while j < len(toks):
            w = toks[j]; bare = w.rstrip("!?,।.:;'\"”’")
            if bare in HINDI_NUM and not cur % 100 and not (cur and HINDI_NUM[bare] >= 100):
                cur += HINDI_NUM[bare]
            elif bare in _MULT and (cur or bare == "सौ"):
                m = _MULT[bare]
                if m == 100: cur = (cur or 1) * 100
                else: total += (cur or 1) * m; cur = 0
            else:
                break
            used += 1; tail = w[len(bare):]; j += 1
            if tail:
                break
        words = toks[i:i + used]
        if used and not (used == 1 and words[0].rstrip("!?,।.:;'\"”’") in ("एक", "दो")):
            out.append(f"{total + cur}{tail}"); i += used
        else:
            out.append(toks[i]); i += 1
    return " ".join(out)


def captions(post, voice_secs, outro, cta_at):
    """[[start, end, phrase]] for the clean formats: the voice script (without the call to action, which is the end
    card) cut into short phrases (max 6 words), timed by their share of the spoken characters. Phrases spoken during
    the 2 s hook are skipped (the hook shows them big). Silent reel: the story lines, spread evenly."""
    marked = " ".join(str(post.get("voice") or "").split())
    text = " ".join(marked.replace("|", " ").split())
    if voice_secs and text:
        full = (text + " " + outro) if outro else text
        sents = [s for s in re.split(r"(?<=[।!?,])\s+", text) if s.strip()]
        glue = {"के", "की", "का", "में", "से", "को", "पर", "और", "ने", "तक", "लिए", "एक", "है", "हैं", "भी", "ही", "या"}

        def cut(w):   # a whole sentence if it is short; else halves near the middle, not after a joining word
            if len(w) <= 8:
                return [" ".join(w)]
            mid = len(w) / 2
            best = min(range(3, len(w) - 2), key=lambda i: abs(i - mid) + (6 if w[i - 1] in glue else 0)
                       + (2 if w[i] in glue else 0))
            return cut(w[:best]) + cut(w[best:])
        phrases = [ph for s in sents for ph in cut(s.split())]
        if "|" in marked:   # Gemini's own subtitle breaks (they keep word pairs together); long pieces still cut
            phrases = [ph for piece in marked.split("|") if piece.strip() for ph in cut(piece.split())]
        out, pos = [], 0
        for ph in phrases:
            i = full.find(ph, pos)
            i = pos if i < 0 else i
            a, b = i / len(full) * voice_secs, (i + len(ph)) / len(full) * voice_secs
            pos = i + len(ph)
            if b < HOOK + 0.3:
                continue
            out.append([round(max(a, HOOK), 2), round(min(b + 0.15, cta_at or SECONDS), 2), digits(ph.rstrip("।,"))])
        for j in range(len(out) - 1):           # no gaps: a phrase stays until the next one starts
            out[j][1] = out[j + 1][0]
        if outro and cta_at:   # owner 2026-12-28: the spoken ending line is the last subtitle (the panel was empty)
            if out:   # the last news line stays until the ending line starts (no blank moment)
                out[-1][1] = round(cta_at, 2)
            out.append([round(cta_at, 2), round(SECONDS, 2), digits(outro.rstrip("।. "))])
        return out
    lines = [str(x).strip() for x in (post.get("reel_lines") or post.get("points") or []) if str(x).strip()][:3]
    if not lines:
        return []
    span = (SECONDS - 2.6 - HOOK) / len(lines)
    return [[round(HOOK + i * span, 2), round(HOOK + (i + 1) * span, 2), x] for i, x in enumerate(lines)]


VIDEO_CSS = """
html, body { background: transparent !important; }
#hook { background: transparent; }
#img { filter: none !important; transform: none !important; }
"""
# where the footage shows, per layout: (cover height, story height); the rest of the frame is #0b0b0b
VIDEO_BOX = {"clean_full": H, "clean_glass": H, "clean_three": 900, "clean_sub": H, "clean_chip": H, "clean_split": 1000, "story": 720, "bignum": 720, "cards": H, "classic": 1000, "ticker": 960, "cinematic": H, "marker": 860}
COVER_BOX = 1160


def _composite(frames_glob, video, style, out_args, track_args):
    """Footage scaled into the layout's photo box (cover box for the first HOOK seconds), page frames on top."""
    box = VIDEO_BOX.get(style, 720)
    dim = ",eq=brightness=-0.42:saturation=0.8" if style == "cards" else ""   # cards: text sits on the footage
    if style in NO_COVER:   # full-screen from frame 1 (no split: an unused looping branch never ends)
        fc = (f"[0:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[sv];"
              f"color=c=0x0b0b0b:s={W}x{H}:r={FPS}:d={SECONDS}[base];"
              f"[base][sv]overlay=0:0:shortest=1[s2];[s2][1:v]overlay=0:0:format=auto[v]")
    else:
        fc = (f"[0:v]fps={FPS},split[a][b];"
              f"[a]scale={W}:{COVER_BOX}:force_original_aspect_ratio=increase,crop={W}:{COVER_BOX},setsar=1[cv];"
              f"[b]scale={W}:{box}:force_original_aspect_ratio=increase,crop={W}:{box},setsar=1{dim}[sv];"
              f"color=c=0x0b0b0b:s={W}x{H}:r={FPS}:d={SECONDS}[base];"
              f"[base][sv]overlay=0:0[s1];[s1][cv]overlay=0:0:enable='lt(t,{HOOK + 0.05})'[s2];"
              f"[s2][1:v]overlay=0:0:format=auto[v]")
    return (["-stream_loop", "-1", "-i", str(video), "-framerate", str(FPS), "-i", frames_glob] + track_args[0]
            + ["-filter_complex", fc + track_args[1], "-map", "[v]"] + track_args[2] + out_args)

BUILDERS = {"clean_full": clean_full, "clean_glass": clean_glass, "clean_three": clean_three, "clean_sub": clean_sub, "clean_chip": clean_chip, "clean_split": clean_split, "story": story, "classic": classic, "ticker": ticker, "cards": cards, "bignum": bignum, "cinematic": cinematic,
            "marker": marker, "compare": compare, "alert": alert, "live": live, "paper": paper,
            "split": split, "glass": glass}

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
    if "bignum" in ok and not key_number(post)[0]:
        ok.remove("bignum")
    c = post.get("compare") or {}
    nums = [re.sub(r"[^\d.]", "", str(c.get(k, ""))) for k in ("before", "after")]
    if all(nums) and nums[0] != nums[1] and c.get("before_label") and c.get("after_label"):
        ok.append("compare")
    return ok


def pick_style(item, post, remember=True, moving=False):
    """Breaking news → 'alert'. Otherwise the least recently used look that isn't one of the last NO_REPEAT.
    moving=True (real event footage): only looks that show the footage moving, not as a still."""
    if (post.get("_facts") or {}).get("breaking") or item.get("breaking"):
        return "alert"
    from . import store
    hist = store.load("reel_styles", [])
    ok = styles_for(post)
    if moving:
        ok = [s for s in ok if s not in OWN_OPENING and s != "compare"] or ok
    fresh = [s for s in ok if s not in hist[-NO_REPEAT:]] or ok
    last_use = {s: max((i for i, h in enumerate(hist) if h == s), default=-1) for s in fresh}
    oldest = min(last_use.values())
    style = random.Random(item["id"]).choice([s for s in fresh if last_use[s] == oldest])
    if remember:
        store.save("reel_styles", (hist + [style])[-30:])
    return style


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
            "compare": post.get("compare") or {}, "hook": (post.get("reel_hook") or "").strip(),
            "three": post.get("three") or [], "three_title": post.get("three_title") or "",
            "fact_tags": [str(x).strip()[:28] for x in (post.get("fact_tags") or []) if str(x).strip()][:3],

}


def music_tracks():
    return sorted(MUSIC.glob("*.mp3"))


def _audio(track, events, first, voice=None):
    """ffmpeg inputs + filter for the music (starts at full level at 0 s) with the sound effects laid on top.
    Returns (input args, filter text ending in [a], map/codec args). `first` = index of the first audio input."""
    ins, chains, labels, i = [], [], [], first
    fmt = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo"
    if track:
        ins += ["-stream_loop", "-1", "-i", str(track)]   # some tracks are only 15 s: loop to cover long reels
        chains.append(f"[{i}:a]{fmt},atrim=0:{SECONDS},asetpts=PTS-STARTPTS,afade=t=in:d=0.05,"
                      f"afade=t=out:st={SECONDS - 1.2}:d=1.2,volume={0.18 if voice else 0.7}[m]")
    else:
        ins += ["-f", "lavfi", "-t", str(SECONDS), "-i", "anullsrc=r=44100:cl=stereo"]
        chains.append(f"[{i}:a]{fmt}[m]")
    labels.append("[m]")
    i += 1
    for k, (name, at, vol) in enumerate(events):
        f = SFX / f"{name}.mp3"
        if not f.exists():
            continue
        ms = max(0, int(at * 1000))
        ins += ["-i", str(f)]
        chains.append(f"[{i}:a]{fmt},adelay={ms}|{ms},volume={vol}[e{k}]")
        labels.append(f"[e{k}]")
        i += 1
    if voice:
        ins += ["-i", str(voice)]
        chains.append(f"[{i}:a]{fmt},volume=1.5[vo]")
        labels.append("[vo]")
        i += 1
    chains.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first,alimiter=limit=0.95[a]")
    return ins, ";".join(chains), ["-map", "[a]", "-c:a", "aac", "-ar", "48000", "-b:a", "128k"]


def render_reel(item: dict, post: dict, out_path: Path, date_text: str, photo: Path | None = None,
                track: Path | None = None, tall=False, style: str | None = None, video: Path | None = None,
                representative: bool = False, voice: Path | None = None, voice_secs: float = 0.0,
                credit: str = "", opening: str | None = None, cta_at: float = 0.0, hook_photo: bool = False,
                hook_plain: bool = False, extras: list | None = None) -> Path:
    """video = moving footage for the photo areas (frames are then drawn see-through and laid over it).
    credit = on-screen credit for real event footage (e.g. 'वीडियो: DD News'), shown where 'प्रतीकात्मक' would be.
    voice = the anchor's voice-over (.wav, starts at 0 s); the reel is then as long as the voice (min 12 s)."""
    global SECONDS, HOOK, LAST_HIDE
    SECONDS = min(MAX_REEL, max(12.0, round(voice_secs + 0.9, 2))) if voice else 12.0
    hide, LAST_HIDE = hide_plan(item, post, voice_secs if voice else 0.0, end_cta(item)["say"] if voice else "")
    HOOK = hide["hook"] if hide else 2.0   # the opening cover stays until just after the reveal
    from playwright.sync_api import sync_playwright
    global LAST_STYLE, LAST_OPENING, LAST_CTA
    variant = opening or opening_variant(item)
    LAST_OPENING = variant
    global LAST_FORMAT
    fmt = pick_format(post, remember=not style) if variant == "B" else reel_format(post)
    LAST_FORMAT = fmt if variant == "B" else ""
    if not style:   # owner 2026-12-22: every news reel uses template A or C only (C when the first picture is busy)
        first = video or photo
        style = "clean_glass" if (first and busy(first)) else "clean_full"
    style = style or pick_style(item, post, moving=bool(video and credit))
    LAST_STYLE = style
    if video and style == "compare":
        style = "story"   # compare has no photo area
    still = None
    if video and style in OWN_OPENING and hook_photo and photo and not credit:
        video = None   # these looks show one picture: the person's real photo, not a still of a stock clip
    elif video and style in OWN_OPENING:   # these looks are made for a photo: use a still from the stock footage
        still = out_path.parent / f"{out_path.stem}_still.jpg"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-ss", "1", "-i", str(video), "-frames:v", "1",
                        "-q:v", "2", str(still)], check=True)
        photo, tall, video = still, False, None
        representative = "photo"
    blurred = None
    if hook_plain and photo and not video and not credit:
        # a named person but only a topic photo: blur it for the whole reel, so no stranger looks like that person
        blurred = out_path.parent / f"{out_path.stem}_blur.jpg"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", str(photo), "-vf", "gblur=sigma=38,eq=brightness=-0.08",
                        "-q:v", "3", str(blurred)], check=True)
        photo = blurred
    montage, cuts = None, []
    if style in CLEAN and (extras or (photo and not video and (_photo_ratio(photo) or 0) > 0.62)) and not credit and not hook_plain:
        # owner 2026-12-22: several shots instead of one static picture, cut at the anchor's phrases
        caps0 = captions(post, voice_secs if voice else 0.0, end_cta(item)["say"] if voice else "", cta_at)
        srcs = [s for s in ([video] if video else []) + ([photo] if photo and not video else []) + list(extras) if s]
        stock = {str(s) for s in (post.get("_stock_files") or [])}
        srcs = sorted(srcs, key=lambda s: str(s) in stock)   # real pictures of the story first, stock motion after
        first = str(post.get("_first_shot") or "")
        if first:   # the people picture (or the photo of them together) opens the reel
            srcs = [s for s in srcs if str(s) == first] + [s for s in srcs if str(s) != first]
        if len(srcs) >= 2 or (len(srcs) == 1 and (_photo_ratio(srcs[0]) or 0) > 0.62):   # one wide / 4:5 photo: whole, original shape
            marks = cut_times(caps0, SECONDS)
            montage = out_path.parent / f"{out_path.stem}_montage.mp4"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                build_montage(srcs, marks, montage)
                video, cuts = montage, marks[1:-1]
                representative = representative or True
            except Exception as e:
                print(f"  montage failed, single shot instead: {str(e)[:160]}")
                montage = None
    v = _vars(item, post, photo, tall, date_text)
    v["cuts"] = cuts
    val = post.get("value") if isinstance(post.get("value"), dict) else {}
    kws = " ".join([str(post.get("highlight") or ""), str(val.get("who") or ""), str(val.get("when_where") or ""),
                    str(post.get("location") or ""), " ".join(str(x) for x in (post.get("fact_tags") or []))])
    stop = {"में", "से", "पर", "का", "की", "के", "को", "है", "हैं", "था", "थी", "और", "भी", "लिए", "साथ", "बाद", "पहले",
            "तक", "वाले", "वाली", "एक", "यह", "वह", "ये", "वो", "इस", "उस", "कहा", "हुआ", "हुई", "गया", "गई"}
    v["keywords"] = sorted({w.strip("!?,।.'\"“”‘’:()") for w in kws.split() if len(w.strip("!?,।.'\"“”‘’:()")) >= 3
                            and w.strip("!?,।.'\"“”‘’:()") not in stop
                            and not any(ch in w for ch in "📅💰📍🏏📚🗣️🌊☄️")})[:30]
    v["video"], v["representative"] = bool(video), bool(video and representative) or representative == "photo"
    v["hook_photo"] = bool(hook_photo and photo and video and not credit)   # person's photo over a stock clip
    v["hide"] = hide
    v["hook_plain"] = bool(hook_plain and not credit)
    if representative == "photo":
        v["rep_text"] = "प्रतीकात्मक तस्वीर"
    if credit:   # real footage of the event: name the channel instead of 'symbolic'
        v["representative"], v["rep_text"] = True, html.escape(credit)
    if style in CLEAN:
        v["caps"] = captions(post, voice_secs if voice else 0.0, end_cta(item)["say"] if voice else "", cta_at)
        v["three_t"] = three_times(post, voice_secs if voice else 0.0, end_cta(item)["say"] if voice else "", cta_at)
    css, body, js = BUILDERS["story" if style == "bignum" else style](v)
    if style in CLEAN:
        css += CLEAN_WORD_CSS
        body += '<div id="cutfl"></div>'
        js += ("\nconst _cutT = window.setT; window.setT = (t) => { _cutT(t); cutFlash(t" + ("" if style in NO_COVER else " + CHD")
               + "); };")   # story time in the older clean looks, reel time in the modern ones
    kind = hook_kind(post)
    if style == "bignum" and hook_number(post) and not hide:
        kind = "number"
    if style in CLEAN:   # the opening follows the format; breaking news keeps its breaking bar
        kind = "breaking" if (fmt == "plain" and kind == "breaking") else FORMAT_KIND[fmt]
        v["hook_black"] = fmt == "number"
        if kind == "number" and not hook_number(post):
            kind = "question"
    if hide and kind == "number":   # the count-up would show the hidden number at once
        kind = "question"
    if style in OWN_OPENING and variant == "B":   # B: the big hook cover here too (no follow/subscribe taps)
        kind = "breaking" if style == "alert" else kind
        js = js.replace("(REEL_S - 1.2) / 10", f"(REEL_S - 1.2 - {HOOK}) / 10")   # story starts after the hook
        css, body, js = _with_hook(v, css, body, js, kind=kind, num=hook_number(post) if kind == "number" else None,
                                   cta_pos="low", cta=False)
    elif style in NO_COVER:      # modern templates: the hook is part of the design, no cover, no follow taps
        pass
    elif style in OWN_OPENING:   # their own opening: no shared hook cover, no follow/subscribe animation
        kind = "breaking" if style == "alert" else "question"
    else:
        css, body, js = _with_hook(v, css, body, js, kind=kind, num=hook_number(post) if kind == "number" else None,
                                   cta_pos="top" if style in ("story", "bignum") else "low", cta=style not in CLEAN)
    cta = end_cta(item)
    LAST_CTA = cta["key"]
    at = cta_at - 0.15 if voice and cta_at else SECONDS - 2.6   # the moment she starts saying it
    css += """
/* owner 2026-12-22 (D1): no end screen — the last picture stays, a white pill slides up at the bottom */
#endpill { position: absolute; left: 0; right: 0; bottom: 250px; z-index: 30; display: flex; justify-content: center;
  pointer-events: none; opacity: 0; }
#endpill .ep { display: flex; align-items: center; gap: 18px; background: #fff; color: #111; border-radius: 80px;
  padding: 22px 44px 12px; font-size: 52px; font-weight: 800; box-shadow: 0 14px 44px rgba(0,0,0,.45); white-space: nowrap; }
#endpill .ep i { font-style: normal; color: #888; } #endpill .ep b { color: #e11d2a; }"""
    body += (f'<div id="endpill"><div class="ep" id="ep"><span class="emoji">{_emoji_spans(cta["icon"])}</span>'
             f'<span id="ept">{html.escape(cta["text"])}</span><i>·</i><b>ख़बर एक नज़र</b></div></div>')
    js += """
const _endT = window.setT, EAT = %(AT)s, EKEY = '%(K)s';
window.setT = (t0) => { _endT(t0);
  const u = t0 - EAT, e = $('endpill');
  if (t0 === 0 || u < 0) { e.style.opacity = 0; return; }
  const a = ease(u / 0.3); e.style.opacity = a; e.style.transform = `translateY(${(1 - a) * 120}px)`;
  const pop = u > 0.55 && u < 0.75 ? 0.94 : 1;   // a small "tap" on the pill
  $('ep').style.transform = `scale(${pop})`;
  if (EKEY === 'follow' && u >= 0.7) $('ept').textContent = 'Following ✓'; };""" % {"AT": round(at, 2), "K": cta["key"]}
    data = {"before": v["before"], "hl": v["hl"], "after": v["after"]}
    page = (f"<!doctype html><html lang='hi'><head><meta charset='utf-8'><style>"
            f"{_font_css().replace('width: 1080px; height: 1350px;', f'width: {W}px; height: {H}px;')}{COMMON_CSS}{css}"
            f"{VIDEO_CSS if video else ''}"
            f"</style></head><body>{body}<script>const D = {json.dumps(data, ensure_ascii=False)};"
            f"const C = {json.dumps(v['compare'], ensure_ascii=False)};const REEL_S = {SECONDS};{COMMON_JS}{js}\nwindow.setT(0);</script></body></html>")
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
        out_args = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "19",
                    "-movflags", "+faststart", "-t", str(SECONDS), str(out_path)]
        events = sfx_events(kind) + ([("impact", hide["rev"] - 0.03, 1.0)] if hide else [])
        if style in OWN_OPENING or style in CLEAN or style in NO_COVER:   # no follow/subscribe taps in these looks
            events = [e for e in events if e[1] < CTA_IN - 0.1]
        if voice:   # the anchor's first word is on frame 1: opening sounds stay under it
            events = [(n, at, round(vol * (0.4 if at < HOOK else 0.7), 2)) for n, at, vol in events]
        if video:   # inputs: 0 footage (looped), 1 frames, 2 the finished sound track
            # The sound is mixed into its own file first: mixed in the same ffmpeg run as the looping footage, the
            # audio skipped 0.1-0.8 s where the clip looped, which cut off the anchor's last words.
            ins, fc, maps = _audio(track, events, 0, voice)
            mix = tmp / "mix.wav"
            subprocess.run([_ffmpeg(), "-y", "-loglevel", "error"] + ins + ["-filter_complex", fc, "-map", "[a]",
                            "-t", str(SECONDS), str(mix)], check=True)
            cmd = [_ffmpeg(), "-y", "-loglevel", "error"] + _composite(
                str(tmp / "f%04d.png"), video, style, out_args,
                [["-i", str(mix)], "", ["-map", "2:a", "-c:a", "aac", "-ar", "48000", "-b:a", "128k"]])
        else:
            ins, fc, maps = _audio(track, events, 1, voice)
            cmd = ([_ffmpeg(), "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(tmp / "f%04d.jpg")] + ins
                   + ["-filter_complex", fc, "-map", "0:v"] + maps + out_args)
        subprocess.run(cmd, check=True)
    if still:
        still.unlink(missing_ok=True)
    if montage:
        montage.unlink(missing_ok=True)
    if blurred:
        blurred.unlink(missing_ok=True)
    if voice:   # strict: the whole voice must be in the finished reel
        got = audio_seconds(out_path)
        if got < voice_secs + 0.3:
            out_path.unlink(missing_ok=True)
            raise RuntimeError(f"reel audio {got:.1f}s is shorter than the voice {voice_secs:.1f}s")
    return out_path


def audio_seconds(path) -> float:
    """Length of the audio stream of a media file, by decoding it and counting the samples (so a cut-off track shows
    up). Counting beats reading ffmpeg's progress 'time=': for some footage reels that stops early (10.7 s of 17.2 s)."""
    r = subprocess.run([_ffmpeg(), "-v", "error", "-i", str(path), "-vn", "-f", "s16le", "-ac", "1", "-ar", "8000", "-"],
                       capture_output=True)
    return round(len(r.stdout) / 2 / 8000, 2)
