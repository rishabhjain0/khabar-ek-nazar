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

**Freeze override 2026-12-20 (owner insisted after the reminder): stronger hooks + no image posts.** Data (126 reels):
hits = a famous face/name + hot topic, or a money/health scare; Instagram average watch about 5 s; image posts 1–13
views on Instagram, the quiz 0 comments. Changes: (1) the writer's reel_hook/voice rules ask for an open loop (no
answer in the hook, payoff in the 2nd spoken sentence), the famous name first, one of 4 patterns (name + surprise /
your pocket / danger nearby / open question); (2) the opening cover shows the person's real photo (Commons/og/PIB with
`photo_person`) over a stock clip (`hook_photo`), and the "number" format no longer opens on a black screen;
(3) `PHOTO_POSTS` off (`KN_PHOTO_POSTS=1` brings it back): every post is made as a reel, a post whose reel failed is
skipped (status `skipped`), the quiz is off (`KN_QUIZ=1`). Compare reels before/after 2026-12-20 at the review.
Same day, also at the owner's request: (4) the format A/B test ENDED — every reel is "B" (clean formats), YouTube
too (owner, later the same day: the YouTube "A" copy is PARKED, `YT_COPY_A` off — bring it back only when the owner
says so, `KN_YT_COPY_A=1`). When on, reels ranked ≥ `YT_COPY_MIN_RANK` (6) also get a YouTube copy rendered as "A" (`video_yt`, `yt_style`; stored
in Telegram as `tg_file_yt`, message deleted at once; YouTube falls back to the main reel). A had ~3× the views of B on
YouTube (989 vs 340 median, 9 each). (5) HIDDEN-WORD HOOK TEST, 50/50 by story id (`kn/reel.py hide_plan`, switch
`KN_HIDE_TEST=0`): Gemini picks `hook_hide` (1-2 true words of reel_hook) and `hide_said` (where the anchor says it,
2nd sentence); the word sits under a yellow "?" with a filling bar and is revealed (flash + impact) when she says it,
the opening cover lasting until just after (max ~4 s). Never on death/accident/crime/breaking. Queue: `hook_hide`
"on"/"off" ("" = not eligible), `hide_word`. Compare on/off on Instagram skip rate and average watch, YouTube stayed-to-watch.
Photos: a story about a named person (`photo_person`) with no real photo of them gets its topic photo BLURRED for the
whole reel (`hook_plain`), so no stranger looks like that person. Voice fix (bug, same day): gemini-3.8-flash-tts broke on 2026-12-18 (slow, repeated takes) → 3.1 Flash TTS preview,
2.5 as backup.

**2026-12-21 (owner):** the daily quiz ('आज का सवाल') was removed completely (it got no engagement).

**2026-12-22 (owner): daily facts.** Each morning (first news run after 08:00) `kn/facts.py` finds ~12 true,
surprising, easy facts with Google (India + world, no country comparisons), checks them in a separate Google call
and sends 8 to Telegram with ✅n buttons (Worker: `fa:` callback, /api/factdecs, /api/factdone). ✅ = the fact line
(`data/facts.json`). At 2 random news-run times a day (`facts_state.json`, ≥3 h apart, 09:30-21:30) `run.py
_fact_turn` turns the oldest fact into a reel and posts it directly. Fact ids start with "z"; fact reels do not
count toward Facebook's daily news limit.

## Review on 8 Jan 2027
Compare: format A vs B (`opening`) and the B formats (`reel_format`), end cards (`end_cta`), reel looks (`reel_style`), real footage vs stock (`footage`), voice vs no voice, time slots, Instagram-only vs shared posts, hashtags, Gemini
rank vs real views, politics vs other topics. Then change ONE thing at a time, each for 1–2 weeks.
Parked ideas for the review: Follow/Subscribe tap animation in the 5 new looks (left out when they were built),
Google Trends boost, tighter list filter, the PIB email.
