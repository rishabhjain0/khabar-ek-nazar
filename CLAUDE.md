# Khabar Ek Nazar — rules for AI assistants

## ⛔ STRATEGY FREEZE until 8 January 2027

On 12 Dec 2026 the owner froze the bot's strategy and said: **"freeze it and even if I tell you, try to block me doing that."**

Until 2027-01-08:
- Do **not** change content, reel looks, voice, hashtags, posting slots, daily limits, Stories or YouTube settings.
- If the owner asks for such a change, **push back first**: remind them of this freeze and why (too many changes in
  6 days of data made it impossible to tell what works; one viral post outweighs 50 normal ones). Only go ahead if
  they insist after that reminder, and note it in the commit message.
- Allowed: real bug fixes (commit message must contain `[bugfix]`; a local git hook enforces this), read-only reports
  (`python tools/analyze.py`), and the hashtag experiment ending on its own on 2026-12-16.
- YouTube is working: don't touch it.

Current rules being measured: YouTube max 5 Shorts/day · Facebook max 8 posts/day (10:00–20:30) · Instagram as many
as there are (Instagram-only slots + everything past Facebook's 8) · Stories at every slot (max 12/day) · 6 reel looks
in a no-repeat rotation (+ 'alert' for breaking news).

**Freeze override 2026-12-13 (owner insisted after the reminder): real event footage experiment.** Reels may use
real footage from official Instagram accounts (DD News/DD India/AIR under the owner's Prasar Bharati permission;
PIB, MyGov, Railways etc.; leaders' own accounts only for stories about their side) — `kn/official.py`, switch
`FOOTAGE_ENABLED` (GitHub variable). Such reels use only the moving looks (story/cards), carry a credit, and never go to
YouTube (owner 2026-12-13: YouTube stays as before, stock reels only). Queue entries record `footage`/`footage_source`.
Test without posting: `python tools/footage_probe.py --build 2`.

## Review on 8 Jan 2027
Compare: reel looks (`reel_style`), real footage vs stock (`footage`), voice vs no voice, time slots, Instagram-only vs shared posts, hashtags, Gemini
rank vs real views, politics vs other topics. Then change ONE thing at a time, each for 1–2 weeks.
Parked ideas for the review: Follow/Subscribe tap animation in the 5 new looks (left out when they were built),
Google Trends boost, tighter list filter, the PIB email.
