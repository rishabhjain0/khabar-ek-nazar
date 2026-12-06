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
# Cloudflare Worker that receives Telegram taps instantly (optional; without it we poll getUpdates)
WORKER_URL = os.environ.get("WORKER_URL", "").rstrip("/")
WORKER_API_SECRET = os.environ.get("WORKER_API_SECRET", "")

# --- News sources (Google News Hindi sections + BBC Hindi) -----------------
_G = "https://news.google.com/rss/headlines/section/topic/{}?hl=hi&gl=IN&ceid=IN:hi"
FEEDS = [
    # (category key, url)
    ("business", _G.format("BUSINESS")),
    ("sports", _G.format("SPORTS")),
    ("science", _G.format("SCIENCE")),
    ("tech", _G.format("TECHNOLOGY")),
    ("india", _G.format("NATION")),
    ("entertainment", _G.format("ENTERTAINMENT")),
    ("india", "https://feeds.bbci.co.uk/hindi/rss.xml"),
]

CATEGORIES = {
    #  key:            (Hindi label,   emoji, accent colour)
    "business":      ("कारोबार",      "💰", "#0f9d58"),
    "sports":        ("खेल",          "🏏", "#1a73e8"),
    "science":       ("विज्ञान",       "🚀", "#7b1fa2"),
    "tech":          ("टेक",          "📱", "#00838f"),
    "india":         ("देश",          "🗞️", "#e65100"),
    "entertainment": ("मनोरंजन",      "🎬", "#c2185b"),
}

# Only stories from these publishers are used (substring match, case-insensitive)
TRUSTED_SOURCES = [
    "aajtak", "abp", "dainik bhaskar", "jagran", "india tv", "navbharat", "bbc", "prabhat khabar",
    "etv bharat", "amar ujala", "jansatta", "nai dunia", "live hindustan", "hindustan", "ndtv",
    "news18", "zee", "tv9", "patrika", "lallantop", "cricinfo", "olympic", "91mobiles",
    "moneycontrol", "business standard", "economic times", "isro", "pib",
]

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
    # politics / elections
    "भाजपा", "बीजेपी", "कांग्रेस", "चुनाव", "विधायक", "सांसद", "मोदी", "राहुल गांधी", "केजरीवाल",
    "ममता", "योगी", "विपक्ष", "रैली", "मंत्री", "बयान", "bjp", "congress", "election",
    "राजनीत", "सियासत", "परिसीमन", "संसद", "विधानसभा", "गठबंधन", "पार्टी", "नेता",
    "सीएम", "tmc", "गद्दार", "पवार", "फडणवीस", "शिंदे", "ठाकरे", "नीतीश", "तेजस्वी",
    # controversy / outrage
    "विवाद", "भड़के", "भड़कीं", "अपमान", "निशाना", "आरोप", "माफी",
    # crime / violence / accidents
    "हत्या", "मर्डर", "रेप", "बलात्कार", "दुष्कर्म", "गिरफ्तार", "हमला", "हमले", "आतंक", "धमाका",
    "मौत", "मारे गए", "शव", "लाश", "अपराध", "पुलिस", "हादसा", "दुर्घटना", "गोली मार", "गोलीबारी", "चाकू", "घूस", "करप्शन",
    # religion / communal / war
    "मंदिर-मस्जिद", "मस्जिद", "सांप्रदायिक", "दंगा", "धर्मांतरण", "युद्ध", "सेना", "पाकिस्तान",
    # rumour-prone
    "अफवाह", "वायरल वीडियो",
]

# Facebook posting slots (IST) — used only for documentation; schedule lives in .github/workflows
POST_SLOTS_IST = ["08:00", "09:30", "11:00", "12:30", "14:00", "15:30", "17:00", "18:30", "20:00", "21:30"]

KEEP_OUTPUT_DAYS = 7
