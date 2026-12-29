"""Daily and weekly reports to Telegram (owner 2026-12-28), from data/metrics.json + the health log + costs.

daily()  — every morning: yesterday's posts and views per platform vs the 7-day average, best/worst reel,
           failures, quality warnings, Gemini cost, and a warning when a platform drops a lot.
weekly() — Mondays: views this week vs last week per platform; what works (topic, hook type, voice, hour, length,
           look, ending, real pictures) — only groups with 5+ reels; top 3 / bottom 3; how viewers watch (stayed %,
           watched %, skip rate); what the comments say; did last week's changes help; 3 suggestions (1 Gemini call).
Ads: reels marked as ads (Ken: "Ken, इस पर ad चल रहा है") are left out of every comparison.
"""

import json
from collections import defaultdict
from datetime import timedelta
from statistics import median

from . import store, health

PLATFORMS = ("Instagram", "Facebook", "YouTube")
MIN_GROUP = 5


def _views(rec, plat, snap="d1"):
    p = rec.get(plat) or {}
    v = (p.get(snap) or p.get("now") or {}).get("views")
    return v if isinstance(v, (int, float)) else None


def _send(text):
    from . import telegram
    for k in range(0, len(text), 3900):
        telegram.send_text(text[k:k + 3900], silent=True)


def _rows(m, since, until, snap="d1"):
    out = []
    for sid, rec in m.items():
        a = rec.get("attrs") or {}
        if a.get("ad") or not (since <= a.get("posted", "") < until):
            continue
        out.append((sid, a, rec))
    return out


def daily(now=None, send=True):
    now = now or store.now_ist()
    m = store.load("metrics", {})
    y0 = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    w0 = (now - timedelta(days=8)).strftime("%Y-%m-%d")
    today = now.strftime("%Y-%m-%d")
    lines = [f"📊 कल ({y0}) का हाल"]
    warn = []
    for plat in PLATFORMS:
        yest = [r for _, a, r in _rows(m, y0, today) if _views(r, plat, "now") is not None]
        week = [r for _, a, r in _rows(m, w0, y0) if _views(r, plat) is not None]
        if not yest:
            lines.append(f"• {plat}: कल कोई पोस्ट नहीं")
            continue
        yv = [_views(r, plat, "now") for r in yest]
        wv = [_views(r, plat) for r in week]
        avg_y, avg_w = sum(yv) / len(yv), (sum(wv) / len(wv) if wv else 0)
        change = f" ({(avg_y / avg_w - 1) * 100:+.0f}% बनाम 7 दिन)" if avg_w else ""
        lines.append(f"• {plat}: {len(yv)} पोस्ट, कुल {sum(yv):,} व्यूज़, औसत {avg_y:.0f}{change}")
        if avg_w and avg_y < avg_w * 0.6 and len(yv) >= 3:
            warn.append(f"⚠️ {plat} पर व्यूज़ 7 दिन के औसत से {100 - avg_y / avg_w * 100:.0f}% कम")
        best = max(yest, key=lambda r: _views(r, plat, "now"))
        worst = min(yest, key=lambda r: _views(r, plat, "now"))
        lines.append(f"   🔝 {_views(best, plat, 'now'):,} — {best['attrs']['headline'][:45]}")
        if len(yest) > 1:
            lines.append(f"   🔻 {_views(worst, plat, 'now'):,} — {worst['attrs']['headline'][:45]}")
    counts, errors = health.day_counts(y0)
    fails = {p: c["fail"] for p, c in counts.items() if c["fail"]}
    if fails:
        lines.append("❌ फ़ेल: " + ", ".join(f"{p} {n}" for p, n in fails.items()))
    qual = [e for e in store.load("events", {}).get(y0, []) if e["kind"] == "quality"]
    if qual:
        lines.append(f"🔍 कमज़ोर क्वालिटी वाली reels: {len(qual)}")
    from .usage import summary_usd, USD_INR
    cost = summary_usd(store.load("gemini_usage", {}).get(y0, {})) * USD_INR
    lines.append(f"💸 Gemini ख़र्च: ₹{cost:.0f}")
    text = "\n".join(lines + warn)
    if send:
        _send(text)
    _to_worker(text)
    return text


def _groups(rows, plat, key, fn=lambda v: v):
    g = defaultdict(list)
    for _, a, r in rows:
        v = _views(r, plat, "d3") or _views(r, plat)
        if v is None or a.get(key) in (None, ""):
            continue
        g[fn(a[key])].append(v)
    return {k: (len(v), median(v)) for k, v in g.items() if len(v) >= MIN_GROUP}


def _watch(rows, plat):
    keys = ("stayed_pct", "watched_pct") if plat == "YouTube" else ("avg_watch_s", "skip_rate")
    out = {}
    for k in keys:
        vals = [((r.get(plat) or {}).get("d3") or (r.get(plat) or {}).get("now") or {}).get(k) for _, _, r in rows]
        vals = [v for v in vals if isinstance(v, (int, float))]
        if vals:
            out[k] = round(median(vals), 1)
    return out


def weekly(now=None, send=True):
    now = now or store.now_ist()
    m = store.load("metrics", {})
    t = now.strftime("%Y-%m-%d")
    w1, w2 = (now - timedelta(days=7)).strftime("%Y-%m-%d"), (now - timedelta(days=14)).strftime("%Y-%m-%d")
    this, last = _rows(m, w1, t), _rows(m, w2, w1)
    lines = [f"📈 हफ़्ते की रिपोर्ट ({w1} से {t})"]
    table = {}
    for plat in PLATFORMS:
        a = [v for v in (_views(r, plat, "d3") or _views(r, plat) for _, _, r in this) if v is not None]
        b = [v for v in (_views(r, plat, "d3") or _views(r, plat) for _, _, r in last) if v is not None]
        if not a:
            continue
        ch = (f" ({(sum(a) / sum(b) - 1) * 100:+.0f}% बनाम पिछला हफ़्ता)" if len(b) >= len(a) / 2 and sum(b)
              else " (पिछले हफ़्ते का पूरा डेटा अभी नहीं — तुलना अगले हफ़्ते से)")
        lines.append(f"\n▶️ {plat}: {len(a)} पोस्ट, {sum(a):,} व्यूज़{ch}, आम reel {median(a):.0f}")
        w = _watch(this, plat)
        if w:
            lines.append("   देखने का हाल: " + ", ".join(f"{k} {v}" for k, v in w.items()))
        table[plat] = {"views_this": sum(a), "views_last": sum(b), "typical": median(a), "watch": w, "groups": {}}
        for key, label, fn in (("category", "विषय", lambda v: v), ("hook_style", "hook", lambda v: v), ("voice", "आवाज़", lambda v: v),
                               ("hour", "समय", lambda h: f"{h:02d}:00"), ("secs", "लंबाई", lambda s: "≤15s" if s <= 15 else "16-19s" if s <= 19 else "20s+"),
                               ("style", "लुक", lambda v: {"clean_full": "A", "clean_glass": "C"}.get(v, v)), ("cta", "ending", lambda v: v),
                               ("real_pics", "असली तस्वीरें", lambda v: "हाँ" if v else "नहीं"),
                               ("celeb", "📸 सितारे की पोस्ट से", lambda v: "हाँ" if v else "नहीं")):
            g = _groups(this, plat, key, fn)
            if len(g) >= 2:
                best = sorted(g.items(), key=lambda kv: -kv[1][1])
                table[plat]["groups"][label] = {str(k): v for k, v in best}
                lines.append(f"   {label}: " + " · ".join(f"{k} {v[1]:.0f} ({v[0]})" for k, v in best[:4]))
        ranked = sorted(((v, a2["headline"]) for _, a2, r in this for v in [_views(r, plat, "d3") or _views(r, plat)] if v is not None), reverse=True)
        if ranked:
            lines.append("   🔝 " + " | ".join(f"{v:,} {h[:28]}" for v, h in ranked[:3]))
            lines.append("   🔻 " + " | ".join(f"{v:,} {h[:28]}" for v, h in ranked[-3:]))
    dead = _dead_accounts()
    if dead:
        lines.append("\n📸 इन Bollywood accounts से इस हफ़्ते कोई पोस्ट नहीं आई (हटाने लायक़): " + ", ".join(dead[:15]))
    extra = _comment_insights(now)
    if extra:
        lines.append("\n💬 कमेंट्स में लोग क्या कह रहे हैं:\n" + extra)
    ch = _change_effects(m, now)
    if ch:
        lines.append("\n🔧 बदलावों का असर:\n" + ch)
    tips = _suggestions(table, extra)
    if tips:
        lines.append("\n💡 सुझाव:\n" + tips)
    lines.append(f"\n(सिर्फ़ {MIN_GROUP}+ reels वाले समूह गिने गए; ad वाली पोस्ट बाहर रखी गईं)")
    text = "\n".join(lines)
    if send:
        _send(text)
    _to_worker(text)
    return text


def _comment_insights(now):
    """Comments of the last days -> main questions / complaints / requests (1 cheap Gemini call)."""
    try:
        from . import comments
        from .rewrite import _json_call
        cs = [c for c in comments.collect(now, set()) if c.get("text")][:150]
        if len(cs) < 5:
            return ""
        r = _json_call("नीचे हमारे हिंदी न्यूज़ पेज की reels पर दर्शकों के कमेंट हैं (ख़बर | कमेंट)। 3-5 सबसे अहम बातें बताओ — "
                       "लोग क्या पूछ रहे हैं, किस बात से नाराज़ या ख़ुश हैं, कौन-सी ख़बरें और चाहते हैं। छोटी, साफ़ हिंदी पंक्तियाँ।\n"
                       + "\n".join(f"{c['headline'][:40]} | {c['text'][:120]}" for c in cs)
                       + '\nकेवल JSON: {"points": ["..."]}', kind="check")
        return "\n".join(f"• {p}" for p in (r.get("points") or [])[:5])
    except Exception as e:
        print(f"  comment insights skipped: {e}")
        return ""


def _change_effects(m, now):
    """data/changes.json: [{"date", "what", "platforms"}] — views of the 7 days after vs the 7 days before."""
    out = []
    for c in store.load("changes", []):
        d = c.get("date", "")
        try:
            from datetime import datetime
            day = datetime.fromisoformat(d)
        except ValueError:
            continue
        if not (7 <= (now.replace(tzinfo=None) - day).days <= 21):
            continue
        before = _rows(m, (day - timedelta(days=7)).strftime("%Y-%m-%d"), d)
        after = _rows(m, d, (day + timedelta(days=7)).strftime("%Y-%m-%d"))
        parts = []
        for plat in c.get("platforms") or PLATFORMS:
            a = [v for v in (_views(r, plat, "d3") or _views(r, plat) for _, _, r in after) if v is not None]
            b = [v for v in (_views(r, plat, "d3") or _views(r, plat) for _, _, r in before) if v is not None]
            if len(a) >= MIN_GROUP and len(b) >= MIN_GROUP:
                parts.append(f"{plat} आम reel {median(b):.0f} → {median(a):.0f}")
        if parts:
            out.append(f"• {d} — {c['what']}: " + ", ".join(parts))
    return "\n".join(out)


def _suggestions(table, comments_text):
    if not table:
        return ""
    try:
        from .rewrite import _json_call
        r = _json_call("तुम एक सोशल मीडिया एनालिस्ट हो। हमारे हिंदी न्यूज़ पेज (Instagram, Facebook, YouTube पर छोटी reels) का इस हफ़्ते का "
                       "डेटा नीचे है (समूह: नाम -> [reels की संख्या, आम व्यूज़])। सिर्फ़ इस डेटा से 3 ठोस, छोटे सुझाव दो जो व्यूज़/"
                       "engagement बढ़ाएँ — हर सुझाव में कौन-सा प्लेटफ़ॉर्म और कौन-सा नंबर देखकर कहा। अंदाज़े से नई बात मत गढ़ो।\n"
                       + json.dumps(table, ensure_ascii=False)[:6000] + "\nकमेंट्स: " + comments_text[:800]
                       + '\nकेवल JSON: {"tips": ["..."]}', kind="check")
        return "\n".join(f"{i}. {t}" for i, t in enumerate((r.get("tips") or [])[:3], 1))
    except Exception as e:
        print(f"  suggestions skipped: {e}")
        return ""


def _to_worker(text):
    """Ken answers questions about performance from the latest report."""
    try:
        from . import telegram
        if telegram.worker_enabled():
            telegram._worker("POST", "/api/insights", json={"text": text[:3500]})
    except Exception as e:
        print(f"  report not sent to Ken: {e}")


def _dead_accounts():
    """Bollywood accounts that were read but gave no post in the footage library's last 72 h (owner 2026-12-29)."""
    try:
        from . import footage, store
        idx = store.load("footage_index", {})
        active = {p["handle"] for p in idx.get("posts", {}).values()}
        return sorted(h for h in footage.accounts() if h in idx.get("swept", {}) and h not in active)
    except Exception:
        return []
