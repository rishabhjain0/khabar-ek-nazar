# ख़बर एक नज़र (Khabar Ek Nazar)

Automated Hindi news image posts for a Facebook page, with one-tap approval on Telegram.

```
GitHub Actions (07:00 & 13:00 IST)          You (Telegram)            GitHub Actions (9,12,3,6,9 IST)
fetch news → filter → Gemini Hindi rewrite → ✅ / ❌ on each preview → post next approved item to Facebook
          → render image (5 templates)
```

## Safety rules built in
- Only trusted publishers (`TRUSTED_SOURCES` in `kn/config.py`).
- Allows politics (neutral wording, flagged 🏛️ in the preview). Skips crime, accidents, religion, war, controversy (`BLOCKED_KEYWORDS`) and anything Gemini flags as sensitive.
- Gemini is told to use only facts from the source text; every caption names the source.
- Nothing is posted without your ✅.
- Images are text-on-design templates only — no news photos (copyright).

## Commands
| Command | What it does |
|---|---|
| `python run.py preview` | Render the 5 templates with a sample story → `output/preview/` |
| `python run.py generate --dry-run` | Real news → images in `output/dry-run/`, captions printed. Nothing saved or sent. |
| `python run.py generate` | Add to queue + send previews to Telegram |
| `python run.py post` | Read Telegram taps, post the oldest approved item |
| `python run.py status` | Show the queue |
| `python run.py check` | Test Gemini / Telegram / Facebook keys |

## Setup (one time)
1. **Gemini key** — aistudio.google.com → Get API key. Put in `.env` as `GEMINI_API_KEY`.
2. **Telegram bot** — in Telegram open @BotFather → `/newbot` → copy token (`TELEGRAM_BOT_TOKEN`).
   Send any message to your bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `"chat":{"id": ...}` (`TELEGRAM_CHAT_ID`).
3. **Facebook page token** — developers.facebook.com → create app (Business) → Graph API Explorer →
   permissions `pages_manage_posts`, `pages_read_engagement`, `pages_show_list` → get a long-lived Page token
   (`FB_PAGE_TOKEN`) and the Page ID (`FB_PAGE_ID`).
4. Copy `.env.example` to `.env`, fill it, run `python run.py check`.
5. **GitHub** — create a **private** repo, push this folder, add the same values under
   Settings → Secrets and variables → Actions. Test with Actions → "Generate news posts" → Run workflow.

## Files
- `kn/config.py` — feeds, categories, filters, trusted sources
- `kn/news.py` — RSS fetch, filters, varied batch
- `kn/rewrite.py` — Gemini prompt + caption
- `kn/render.py` — the 5 HTML templates → PNG (headless Chrome, Mukta font, OFL licence)
- `kn/telegram.py`, `kn/facebook.py` — approval bot, page posting
- `data/` — queue and state (committed by the workflows)
