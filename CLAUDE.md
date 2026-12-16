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

Current rules being measured: YouTube max 5 Shorts/day · Facebook max 10 posts/day (06:30–20:30; owner 2026-12-15: 06:30 and 07:30 are auto slots — best of 3 safe stories as a reel, posted at once, silent note) · Instagram as many
as there are (Instagram-only slots + everything past Facebook's 8) · Stories at every slot (max 12/day) · 6 reel looks
in a no-repeat rotation (+ 'alert' for breaking news).

**Freeze override 2026-12-13 (owner insisted after the reminder): real event footage experiment.** Reels may use
real footage from official Instagram accounts (DD News/DD India/AIR under the owner's Prasar Bharati permission;
PIB, MyGov, Railways etc.; leaders' own accounts only for stories about their side) — `kn/official.py`, switch
`FOOTAGE_ENABLED` (GitHub variable). Such reels use only the moving looks (story/cards), carry a credit, and never go to
YouTube (owner 2026-12-13: YouTube stays as before, stock reels only). Queue entries record `footage`/`footage_source`.
Test without posting: `python tools/footage_probe.py --build 2`.

**Freeze override 2026-12-14 (owner insisted after the reminder): reel FORMAT A/B test.** Half the reels (by story id,
`kn/reel.py opening_variant`, switch `OPENING_AB=0` = all A) are "B": the clean split formats — question / number /
you (POV) / three (3 बातें) / plain — chosen per story by Gemini (`reel_format`, `reel_format_2`) and checked in
`reel_format()`/`pick_format()` (serious news always plain; no repeat of one format in 2 of the last 3). "A" = the
looks as before (paper look removed). All reels: the anchor's last line is a call to action with a matching red end
card (`END_CTAS`), a mid-reel comment badge, wider side margins, max 17.5 s (shorter voice, at most 20 % faster).
Queue entries record `opening`, `reel_format`, `end_cta`. Samples/dry run: `tools/format_samples.py`,
`tools/format_probe.py --stories 8 --build 3 --send`. Also fixed: audio-length check misread video reels; voice cut
at the end of video reels (audio now mixed separately).

**2026-12-16 (owner):** auto-posts (empty-slot auto-fill, incl. 06:30/07:30) no longer skip politics, crime or small
quality notes; they still skip sensitive stories and ones Google could not confirm / that look old.

## Review on 8 Jan 2027
Compare: format A vs B (`opening`) and the B formats (`reel_format`), end cards (`end_cta`), reel looks (`reel_style`), real footage vs stock (`footage`), voice vs no voice, time slots, Instagram-only vs shared posts, hashtags, Gemini
rank vs real views, politics vs other topics. Then change ONE thing at a time, each for 1–2 weeks.
Parked ideas for the review: Follow/Subscribe tap animation in the 5 new looks (left out when they were built),
Google Trends boost, tighter list filter, the PIB email.
