"""All settings in one place. Secrets come from environment variables (GitHub Secrets / .env)."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUTPUT = ROOT / "output"
FONTS = ROOT / "fonts"

PAGE_NAME = "ख़बर एक नज़र"
PAGE_NAME_EN = "Khabar Ek Nazar"

# --- Secrets / environment -------------------------------------------------
# Locally: put keys in a .env file (never committed). On GitHub: repository Secrets.
_env = ROOT / ".env"
if _env.exists():
    for _line in _env.read_text(encoding="utf-8").splitlines():
        if "=" in _line and not _line.lstrip().startswith("#"):
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"'))

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "")
# Public page link: sent to Wikimedia as contact info in the bot's User-Agent (their bot policy asks for it)
PAGE_URL = "https://www.facebook.com/1430398736830534"
FB_PAGE_TOKEN = os.environ.get("FB_PAGE_TOKEN", "")
FB_GRAPH_VERSION = os.environ.get("FB_GRAPH_VERSION", "")  # empty = app default version
IG_USER_ID = os.environ.get("IG_USER_ID", "")   # Instagram Business account linked to the Page (empty = FB only)
# Cloudflare Worker that receives Telegram taps instantly (optional; without it we poll getUpdates)
WORKER_URL = os.environ.get("WORKER_URL", "").rstrip("/")
WORKER_API_SECRET = os.environ.get("WORKER_API_SECRET", "")

# --- News sources (Google News Hindi sections + BBC Hindi) -----------------
_G = "https://news.google.com/rss/headlines/section/topic/{}?hl=hi&gl=IN&ceid=IN:hi"
# Google News search (last 24h) for topics that have no section of their own
_S = "https://news.google.com/rss/search?q={}+when:1d&hl=hi&gl=IN&ceid=IN:hi"
FEEDS = [
    # (category key, url)
    ("business", _G.format("BUSINESS")),
    ("sports", _G.format("SPORTS")),
    ("science", _G.format("SCIENCE")),
    ("tech", _G.format("TECHNOLOGY")),
    ("india", _G.format("NATION")),
    ("entertainment", _G.format("ENTERTAINMENT")),
    # owner 2026-12-29: more Bollywood for Instagram (text + photos only, never their videos). 3rd value = source name
    ("entertainment", _S.format("बॉलीवुड")),
    ("entertainment", _S.format("बिग+बॉस+OR+टीवी+सीरियल+OR+टीवी+एक्ट्रेस")),
    ("entertainment", "https://hindi.news18.com/rss/khabar/entertainment/entertainment.xml", "News18 हिंदी"),
    ("entertainment", "https://www.amarujala.com/rss/entertainment.xml", "Amar Ujala"),
    ("entertainment", "https://www.abplive.com/entertainment/feed", "ABP Live"),
    ("entertainment", "https://hindi.filmibeat.com/rss/filmibeat-hindi-fb.xml", "Filmibeat हिंदी"),
    ("entertainment", "https://www.koimoi.com/feed/", "Koimoi"),
    ("entertainment", "https://www.bollywoodhungama.com/feed/", "Bollywood Hungama"),
    ("entertainment", "https://www.pinkvilla.com/rss.xml", "Pinkvilla"),
    ("india", "https://feeds.bbci.co.uk/hindi/rss.xml"),
    ("sports", _S.format("क्रिकेट+टीम+इंडिया")),
    ("jobs", _S.format("सरकारी+नौकरी+भर्ती")),
    ("jobs", _S.format("रिजल्ट+जारी")),
    ("jobs", _S.format("एडमिट+कार्ड+परीक्षा")),
    ("yojana", _S.format("योजना+किस्त")),
    ("yojana", _S.format("सरकारी+योजना+लाभ")),
    ("yojana", _S.format("नियम+बदले+पैसा")),
    ("defence", _S.format("भारतीय+सेना")),
    ("defence", _S.format("DRDO+मिसाइल+परीक्षण")),
    ("defence", _S.format("वायुसेना+नौसेना")),
    ("inspiring", _S.format("प्रेरणादायक+कहानी")),
    ("inspiring", _S.format("संघर्ष+सफलता+कहानी")),
    ("politics", _S.format("पीएम+मोदी")),
    ("politics", _S.format("राहुल+गांधी")),
    ("politics", _S.format("अमित+शाह+OR+योगी+आदित्यनाथ")),
    ("politics", _S.format("केजरीवाल+OR+ममता+बनर्जी+OR+अखिलेश+यादव")),
    ("politics", _S.format("कैबिनेट+फैसला")),
]

# These don't trend on Google News Top stories as often but get lots of shares; small score bonus so they show up
CATEGORY_BOOST = {"inspiring": 3, "politics": 2, "entertainment": 3}   # owner 2026-12-28: no boost for jobs/yojana/defence
# owner 2026-12-28 (views since 15 Dec, all 3 platforms): schemes, jobs, tech, science and defence did badly everywhere.
# They are left out of the hourly news list and the auto-fill; only real breaking news of these kinds still comes through.
LIST_SKIP = {"yojana", "jobs", "tech", "science", "defence"}
# owner 2026-12-22: hot topics (crime, accidents, Bollywood) get a push in the news lists. Legal limits stay in the
# writer and research rules: no sexual-crime victim identity, no minors, no graphic images, no communal topics.
HOT_WORDS = ["हत्या", "मर्डर", "गिरफ्तार", "गिरफ़्तार", "हादसा", "हादसे", "भगदड़", "आग ", "फायरिंग", "गोली", "एनकाउंटर",
             "ठगी", "धोखाधड़ी", "लूट", "डकैती", "अपहरण", "एक्सीडेंट", "टक्कर", "पुलिस", "छापा", "रेड", "सीबीआई", "ईडी",
             "बॉलीवुड", "एक्ट्रेस", "अभिनेत्री", "शादी", "तलाक", "ब्रेकअप", "डेटिंग", "वायरल", "बयान पर बवाल"]
HOT_BOOST = 3

CATEGORIES = {
    #  key:            (Hindi label,   emoji, accent colour)
    "business":      ("कारोबार",      "💰", "#0f9d58"),
    "sports":        ("खेल",          "🏏", "#1a73e8"),
    "science":       ("विज्ञान",       "🚀", "#7b1fa2"),
    "tech":          ("टेक",          "📱", "#00838f"),
    "india":         ("देश",          "🗞️", "#e65100"),
    "entertainment": ("मनोरंजन",      "🎬", "#c2185b"),
    "jobs":          ("नौकरी-परीक्षा", "🎓", "#3949ab"),
    "yojana":        ("योजना-पैसा",   "📋", "#00897b"),
    "defence":       ("सेना",          "🪖", "#556b2f"),
    "inspiring":     ("प्रेरणा",        "🌟", "#f9a825"),
    "politics":      ("राजनीति",       "🏛️", "#6d4c41"),
}

# Only stories from these publishers are used (substring match, case-insensitive)
TRUSTED_SOURCES = [
    "aajtak", "abp", "dainik bhaskar", "jagran", "india tv", "navbharat", "bbc", "prabhat khabar",
    "etv bharat", "amar ujala", "jansatta", "nai dunia", "live hindustan", "hindustan", "ndtv",
    "news18", "zee", "tv9", "patrika", "lallantop", "cricinfo", "olympic", "91mobiles",
    "moneycontrol", "business standard", "economic times", "isro", "pib", "news24", "times now",
    "republic bharat", "zee business", "jagran josh", "the better india",
    "filmibeat", "koimoi", "bollywood hungama", "pinkvilla",   # owner 2026-12-29: Bollywood sources
]

# --- Gemini prices (USD) for OUR cost log (kn/usage.py). gemini-flash-lite-latest = Gemini 3.5 Flash-Lite.
# Check https://ai.google.dev/gemini-api/docs/pricing if you change model.
GEMINI_PRICE_IN = 0.30 / 1_000_000      # per input token (text + image + search results)
GEMINI_PRICE_OUT = 2.50 / 1_000_000     # per output token (incl. thinking)
SEARCH_FREE_PER_MONTH = 5000            # Google Search grounding: free per month PER KEY (shared with other apps!)
SEARCH_PRICE = 14 / 1000                # per search after the free quota
USD_INR = 88

# Google News "Top stories" (Hindi): a story in here is trending right now
TOP_STORIES_FEED = "https://news.google.com/rss?hl=hi&gl=IN&ceid=IN:hi"

POSTS_PER_BATCH = 2          # previews per run; generate runs every 2 hours (see generate.yml)
MAX_PER_CATEGORY = 1         # per run, so each batch mixes topics
MAX_NEWS_AGE_HOURS = 24      # older stories are never picked
MAX_EVENT_AGE_DAYS = 2       # the event itself (not the article) must be this recent; republished old news is skipped
REPEAT_WINDOW_HOURS = 48     # don't cover the same story again (other publisher's headline) within this
EXPIRE_APPROVED_HOURS = 12   # approved auto-news not posted within this is skipped as stale

# Topics the page never covers (checked in headline + summary, case-insensitive).
# Gemini also flags sensitive stories; this list is the cheap first filter.
BLOCKED_KEYWORDS = [
    # 2026-12-09: politics, political fights, crime and accidents are ALLOWED (written neutrally, approved by hand —
    # see WRITE_PROMPT rule 0). Only religion/caste/community clashes and rumours stay blocked: those bring platform
    # strikes and police complaints. Gemini's SENSITIVE check catches the rest (unofficial war/terror news, victims).
    "मंदिर-मस्जिद", "मस्जिद", "सांप्रदायिक", "दंगा", "धर्मांतरण", "लव जिहाद", "लिंचिंग", "जातीय हिंसा",
    # rumour-prone
    "अफवाह", "वायरल वीडियो",
]

# Facebook posting slots (IST) — used only for documentation; schedule lives in .github/workflows
# Facebook: at most 8 posts a day (owner 2026-12-12: reach per post fell with 12-17 a day; night 21-23 posts did
# worst, evening 18-21 best), the BEST approved one at each of the 8 slots. Breaking news also counts.
# Past 8, the Telegram bot asks for a second confirmation before anything is posted (worker/src/index.js).
# (news lists still every hour, 06:30-23:30: approvals at night go out from 10:00 the next day)
POST_SLOTS_IST = ["13:00", "14:00", "15:00", "16:00", "17:00"]   # owner 2026-12-31: 5 news (18 and 19 became the 2 fact reels, 18:30 + 19:30)
# (30 Dec: 13:00-19:00; 11 and 12 dropped, median 12-13 views)
# (was 11:00-19:00, owner 2026-12-28)   # owner 2026-12-28: Facebook works 13-19 (morning slots got 7-15 views, 20:30 got 30)
DAILY_POST_LIMIT = 5    # one per Facebook news slot (owner 2026-12-31; 30 Dec: 7, before: 9)
# OWNER'S RULES (2026-12-12, FB 8 -> 10 on 2026-12-15): YouTube max 5 a day · Facebook max 10 a day · Instagram as many as we have · Stories often.
# Instagram-only slots: the best approved post goes to Instagram only (no auto-fill there). At a Facebook slot after
# Facebook's 8, and for 🚀 after 8, posts go to Instagram only as well.
# owner 2026-12-28 (later): Instagram posts at most 8 reels a day, at these times only (best hours, no 09:00/14:00 dips)
IG_TIMES = ["07:00", "10:00", "12:00", "15:00", "16:00", "18:00", "20:00", "22:00"]
IG_DAILY_LIMIT = 8
IG_ONLY_SLOTS_IST = [t for t in IG_TIMES if t not in POST_SLOTS_IST]   # 07:00, 10:00, 12:00, 18:00, 20:00, 22:00 (the rest are Facebook slots too)
# owner 2026-12-28: Instagram gets only Bollywood/entertainment and sports (592 / 141 views vs politics 65, schemes 42).
# At the Instagram-only slots the bot posts an approved one, or makes one itself and posts it (no Telegram message).
IG_TOPICS = {"entertainment"}   # owner 2026-12-29: Bollywood/entertainment only (sports removed: not working on Instagram)
ALL_SLOTS_IST = sorted(POST_SLOTS_IST + IG_ONLY_SLOTS_IST)
# 🚨 Breaking news (run.py _breaking, in the hourly list job): a story on Google News Top stories (🔥), at most
# BREAKING_MAX_AGE_H old, with trending score >= BREAKING_MIN_SCORE is written + made into a voiced reel right away,
# APPROVED BY ITSELF (owner's decision 2026-12-10) and posted at the very next slot, before everything else.
# ❌ on its preview still stops it. A story whose fact check finds a problem waits for ✅ instead.
BREAKING_MIN_SCORE = 19
BREAKING_MAX_AGE_H = 3
BREAKING_DAILY_LIMIT = 4
BREAKING_PER_RUN = 2
# ⭐ untapped 🔥 stories with at least CARRY_MIN_SCORE stay in the hourly list for CARRY_HOURS (max CARRY_MAX per list)
CARRY_MIN_SCORE = 16
CARRY_HOURS = 3
CARRY_MAX = 2
# Comment replies (kn/comments.py): after each post run, one Gemini call answers all new comments on posts from
# the last few days, each reply ending with a follow invite. Spaced out so it never looks like a spam burst.
REPLY_WINDOW_DAYS = 10   # owner 2026-12-28: was 3 — comments on older reels (20 of 32 in 14 days) were never seen
MAX_REPLIES_PER_RUN = 25
REPLY_GAP_SECONDS = 4
# YouTube: only the best reels go up as Shorts — at most YT_DAILY_LIMIT a day, at these slots, YT_MIN_GAP_HOURS apart.
# At each YouTube slot the highest-'rank' reel posted (on FB/IG) in the last 12 hours that isn't on YouTube yet is uploaded.
YT_SLOTS_IST = ["11:00", "13:00", "15:00", "17:00", "18:30", "20:00", "21:30"]   # owner 2026-12-28: 7 a day, 4 in the evening (18:30/21:30 = news runs, 20:00 = Instagram slot)
YT_DAILY_LIMIT = 7   # owner 2026-12-28 (was 6)
YT_MIN_GAP_HOURS = 1   # 19:30 and 20:30 are an hour apart; checked with 20 minutes' slack (uploads finish late)
# owner 2026-12-23 (YouTube Analytics to 20 Dec): sports 40% / politics 37% of viewers stayed, jobs-schemes 11-16%,
# business 21%, tech 17%; reels of 13 s or less got ~310 views vs ~1,000 for 14-20 s. So YouTube takes the first
# group first, the last group only when nothing else was posted, and prefers reels of 14 s or more.
YT_TOPIC_TIERS = [{"entertainment"}, {"politics"}, {"india", "business", "sports"},   # owner 2026-12-31: the same Bollywood
                  {"defence", "inspiring", "science", "tech", "jobs", "yojana"}]                  # reels as Instagram (median 961 vs sports 158)
YT_MIX_EVERY = 5   # every 5th Short of the day ignores the topic order (keeps learning what else works)
# owner 2026-12-28: Facebook — no Bollywood (16 views; it goes to Instagram/YouTube); India news, sports and politics
# first (157 / 149 / 121), the rest as a mix (a bonus in the ranking, not a hard rule)
FB_SKIP = {"entertainment"}
FB_TOPIC_BONUS = {"india": 3, "sports": 3, "politics": 3}
YT_MIN_SECONDS = 14
# Stories (Facebook + Instagram, kn/stories.py): the best-ranked post of the last 12 hours that isn't a Story yet is
# shared again as a 24-hour Story at these slots (photo posts on a 9:16 blurred canvas; reels as they are).
STORY_SLOTS_IST = ALL_SLOTS_IST   # owner 2026-12-12: Stories more often — every slot, at most 12 a day, 1 h apart
STORY_DAILY_LIMIT = 12
STORY_MIN_GAP_HOURS = 1
# Voice-over on reels (kn/voice.py): Gemini TTS reads post['voice'] (spoken hook first, then a short description)
# in one fixed female voice, with the mood set per story. The reel is as long as the voice. KN_VOICE=0 turns it off.
VOICE_ON = os.environ.get("KN_VOICE", "1") != "0"
VOICE_NAME = "Kore"
VOICE_MALE = ""   # owner 2026-12-10: female voice (Kore) only. Set to "Charon" to bring back the male anchor
VOICE_MALE_CATEGORIES = {"politics", "defence", "sports", "business"}
# owner 2026-12-23: from 24 Dec every reel is read in the "in-between" style (digital news presenter: clear and
# credible, warm, not a loud anchor) by one of 3 voices, about a third each (by story id): Sulafat (owner's pick),
# Achernar, Kore. The voice used is kept on the queue entry (voice_name) to compare them later.
VOICE_SET = ["Sulafat", "Achernar", "Kore"]
VOICE_SET_FROM = "2026-12-24"
VOICE_OUTRO = "जुड़े रहिए ख़बर एक नज़र के साथ।"   # always the last words of every voice-over
# 2026-12-18 gemini-3.8-flash-tts broke (about 1 word/s, repeats the script, reads style notes): almost every reel went
# out silent. Tested 2026-12-20: 3.1 Flash TTS preview ~2.9 words/s, script right 2/2; 2.5 Flash TTS the backup.
VOICE_MODEL = "gemini-3.1-flash-tts-preview"
VOICE_MODEL_BACKUP = "gemini-2.5-flash-preview-tts"   # used when the main model answers with an error
VOICE_PRICE = (1.00 / 1_000_000, 18.00 / 1_000_000)   # in (text) / out (audio, 25 tokens a second): 2027 prices
# owner 2026-12-20 (freeze override): image posts reached 1-13 views on Instagram, so every post is a reel and a
# post whose reel failed is not posted (KN_PHOTO_POSTS=1 brings photos back). The quiz was removed on 2026-12-21.
PHOTO_POSTS = os.environ.get("KN_PHOTO_POSTS", "0") == "1"
# owner 2026-12-22: news reels cut between several shots (clip + up to 2 more + the real photo); KN_MONTAGE=0 = one shot
MONTAGE_ON = os.environ.get("KN_MONTAGE", "1") != "0"
# owner 2026-12-20 (later): YouTube uses B too; the "A" copy is PARKED until the owner says to bring it back (KN_YT_COPY_A=1)
YT_COPY_A = os.environ.get("KN_YT_COPY_A", "0") == "1"
YT_COPY_MIN_RANK = 6   # owner 2026-12-20: reels ranked this or higher also get a YouTube "A" copy (YouTube takes the best)
# the stronger Flash model: research's last try. Its price here is a deliberately high estimate so /cost never
# under-reports.
SMART_MODEL = "gemini-flash-latest"
SMART_PRICE = (1.50 / 1_000_000, 7.50 / 1_000_000)   # 3.8 Flash from 1 Jan 2027 (was 1.00/6.00)        # scheduled slots stop once this many posts went out today (🚀 Post now still works)

KEEP_OUTPUT_DAYS = 7


# Hashtag experiment (owner, 2026-12-12): for a few days every new post also gets 2 very widely used, trending tags
# (common, but huge volume), picked in rotation so we can later compare reach per tag. Ends automatically.
HASHTAG_TEST_UNTIL = "2026-12-16"          # IST date; no extra tags after this day
HASHTAG_TEST_POOL = ["#viral", "#trending", "#news", "#breakingnews", "#india", "#trendingnow", "#viralnews",
                     "#latestnews"]
HASHTAG_TEST_POOL_2 = ["#1mviews", "#creator", "#foryoupage", "#originalcreator"]   # owner's tags: +1 per post

# owner 2026-12-31: fact reels paused for some time (cost: fact research + writing on the stronger model,
# median 204 views vs 282 for news). True = the daily fact menu and the 2 fact reels come back.
FACTS_ON = True   # owner 2026-12-31: back on — 2 a day at 18:30 and 19:30 (Facebook), from the 98-fact line, no daily menu
