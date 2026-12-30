// Khabar Ek Nazar — Cloudflare Worker
//
// 1. Telegram webhook
//    - ✅/❌ taps are saved instantly (KV) and the button updates within a second
//    - screenshot / news text -> saved as a tip, GitHub "custom" workflow started
//    - questions ("कल कितनी पोस्ट गईं?", "next post kab hai?") -> answered by Gemini from the bot's own data
//    - commands: /next /schedule /status /pending /today /ask /news /fetch /cost /help (+ menu buttons)
// 2. API for the GitHub jobs (Authorization: Bearer API_SECRET):
//      GET  /api/decisions                -> {"<id>": "approved" | "rejected", ...}  (not yet posted)
//      GET  /api/decisions?full=1          -> {"decisions": {id: {decision, at, now}}, "posted": {id: status}}
//      POST /api/posted  {"id","headline","status"} -> posted | failed | expired
//      POST /api/queued  {"id","headline","category","created"} -> remembers a preview for /pending, /next
//      GET  /api/requests, POST /api/request_done {"id"} -> news tips
//      POST /api/usage {"day","totals","posted_by_day"} -> our own Gemini cost log for /cost
//
// Secrets (wrangler secret put): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, API_SECRET, TG_WEBHOOK_SECRET,
//   GH_TOKEN (Actions write on this repo), GH_REPO (owner/name), GEMINI_API_KEY (optional: questions)
// KV binding: KV.  Keys: item:<id>, decision:<id>, posted:<id>, request:<id> (data kept in KV metadata)

const LABEL = { approved: "✅ Approved — will post at next slot", rejected: "❌ Rejected" };
const DAY = 60 * 60 * 24;
const IST_MS = 5.5 * 3600 * 1000;
// keep in sync with .github/workflows/post.yml and generate.yml
// news list every hour at :30 (06:30-23:30, top 5 stories, you pick 🎬/🖼️); Facebook: 8 slots, the BEST approved post each
// (owner 2026-12-12: max 8 a day; past 8 every ✅/🚀/⏫ asks for a second confirmation — see onCallback)
const POST_SLOTS = ["13:00", "14:00", "15:00", "16:00", "17:00"];   // kn/config.py POST_SLOTS_IST (owner 2026-12-31: 5 news; facts 18:30 + 19:30)
const DAILY_POST_LIMIT = 10;   // run.py DAILY_POST_LIMIT
// OWNER'S RULES (2026-12-12): YouTube max 5 · Facebook max 8 · Instagram as many as we have · Stories often.
// Instagram-only slots (kn/config.py IG_ONLY_SLOTS_IST): the post job runs and posts the best approved one to Instagram only.
const IG_SLOTS = ["07:00", "10:00", "12:00", "18:00", "20:00", "22:00"];   // kn/config.py IG_ONLY_SLOTS_IST — Instagram's 8 times are these + 15, 16
const ALL_SLOTS = [...POST_SLOTS, ...IG_SLOTS].sort();
const NEWS_SLOTS = Array.from({ length: 18 }, (_, i) => `${String(6 + i).padStart(2, "0")}:30`);
const EXPIRE_HOURS = 12;   // approved auto-news older than this is skipped (run.py EXPIRE_APPROVED_HOURS)
const isTip = (id) => id.startsWith("t");
const DELAY_NOTE = "(GitHub कभी-कभी 5–20 मिनट देर से चलाता है)";

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json();
}

// Who may tap buttons / send commands: ALLOWED_USERS = "id1,id2" (you + brother). TELEGRAM_CHAT_ID is where the
// bot talks (a group). Without ALLOWED_USERS only TELEGRAM_CHAT_ID itself (a private chat = your user id) counts.
const isAllowed = (env, uid) =>
  String(env.ALLOWED_USERS || env.TELEGRAM_CHAT_ID).split(",").map((s) => s.trim()).includes(String(uid));

const say = (env, chat, text, replyTo) =>
  tg(env, "sendMessage", { chat_id: chat, text, ...(replyTo ? { reply_to_message_id: replyTo } : {}) });

// ---------- time helpers (IST) ----------
const istDate = (ms = Date.now()) => new Date(ms + IST_MS);
const istDay = (ms) => istDate(ms).toISOString().slice(0, 10);
const istTime = (ms) => istDate(ms).toISOString().slice(11, 16);
const toMin = (s) => { const [h, m] = s.split(":").map(Number); return h * 60 + m; };

function nextSlot(slots) {
  const n = istDate();
  const cur = n.getUTCHours() * 60 + n.getUTCMinutes();
  const s = slots.find((x) => toMin(x) > cur);
  return s ? `${s} बजे` : `कल ${slots[0]} बजे`;
}

// ---------- data ----------
async function listAll(env, prefix) {
  const out = [];
  let cursor;
  do {
    const page = await env.KV.list({ prefix, cursor });
    out.push(...page.keys);
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  return out;
}

async function decisionMap(env) {
  const out = {};
  for (const k of await listAll(env, "decision:")) {
    out[k.name.slice(9)] = k.metadata || JSON.parse((await env.KV.get(k.name)) || "{}");
  }
  return out;
}

async function snapshot(env) {
  const [itemKeys, dec, postedKeys, reqKeys] = await Promise.all([
    listAll(env, "item:"), decisionMap(env), listAll(env, "posted:"), listAll(env, "request:"),
  ]);
  const items = Object.fromEntries(itemKeys.map((k) => [k.name.slice(5), k.metadata || {}]));
  const done = postedKeys.map((k) => ({ id: k.name.slice(7), status: "posted", ...(k.metadata || {}) }));
  const doneIds = new Set(done.map((p) => p.id));
  const posted = done.filter((p) => p.at && p.status === "posted").sort((a, b) => b.at - a.at);
  // older previews (before this version) only have headline:<id>
  const headline = async (id) => items[id]?.headline || (await env.KV.get(`headline:${id}`)) || id;
  const byCreated = (a, b) => a.created - b.created;

  const stale = Date.now() - EXPIRE_HOURS * 3600 * 1000;
  const all = await Promise.all(Object.keys(dec)
    .filter((id) => dec[id].decision === "approved" && !doneIds.has(id))
    .map(async (id) => ({ id, headline: await headline(id), now: !!dec[id].now, pri: dec[id].pri || 0,
                          created: items[id]?.created || dec[id].at || 0,
                          score: items[id]?.score || (isTip(id) ? 25 : 10) })));
  // same order as run.py: 🚀 items go immediately; then ⏫ "first" items (last tapped first);
  // then the best (trending score, -1/hour waiting); stale auto-news (not ⏫) is skipped
  const keep = (r) => isTip(r.id) || r.pri || r.created > stale;
  const postingNow = all.filter((r) => r.now);
  const rank = (r) => (r.score || 10) - (Date.now() - r.created) / 3600000;   // same as run.py best_rank
  const approved = all.filter((r) => !r.now && keep(r)).sort((a, b) => (b.pri - a.pri) || (rank(b) - rank(a)));
  const expiring = all.filter((r) => !r.now && !keep(r));
  const pending = Object.keys(items).filter((id) => !dec[id] && !doneIds.has(id))
    .map((id) => ({ id, headline: items[id].headline, created: items[id].created || 0 })).sort(byCreated);
  const rejected = Object.keys(dec).filter((id) => dec[id].decision === "rejected" && items[id])
    .map((id) => ({ id, headline: items[id].headline, at: dec[id].at || 0 })).sort((a, b) => b.at - a.at);
  const today = istDay();
  const weekAgo = Date.now() - 7 * DAY * 1000;
  return {
    approved, postingNow, expiring, pending, rejected, posted,
    postedToday: posted.filter((p) => istDay(p.at) === today && p.fb !== false && !p.id.startsWith("z")),   // "z…" = fact reels (extra)   // Facebook only (max 8)
    igOnlyToday: posted.filter((p) => istDay(p.at) === today && p.fb === false),
    postedWeek: posted.filter((p) => p.at > weekAgo).length,
    tipsWaiting: reqKeys.length,
  };
}

// ---------- replies ----------
function numbered(rows, n = 10) {
  const lines = rows.slice(0, n).map((r, i) => `${i + 1}. ${r.headline}`);
  if (rows.length > n) lines.push(`…और ${rows.length - n}`);
  return lines.join("\n");
}

function nextText(s) {
  const lines = [];
  if (s.postingNow.length) lines.push(`🚀 अभी पोस्ट हो रही: ${s.postingNow.map((r) => r.headline).join(" · ")}`);
  lines.push(`⏰ अगली पोस्ट: ${nextSlot(POST_SLOTS)} ${DELAY_NOTE}`);
  if (s.postedToday.length >= DAILY_POST_LIMIT) {
    lines.push(`🛑 आज की ${DAILY_POST_LIMIT} पोस्ट पूरी — बाकी slots खाली जाएँगे (अब approved ख़बरें सिर्फ़ Instagram पर जाएँगी)`);
  } else if (s.approved.length) {
    lines.push(`📰 जाएगी: ${s.approved[0].headline}`);
    if (s.approved.length > 1) lines.push(`(उसके बाद ${s.approved.length - 1} और लाइन में)`);
  } else {
    lines.push("⚠️ कोई approved पोस्ट नहीं — यह slot खाली जाएगा। Preview पर ✅ दबाएँ।");
  }
  if (s.expiring.length) lines.push(`⌛ ${s.expiring.length} approved ख़बर ${EXPIRE_HOURS} घंटे से पुरानी — पोस्ट नहीं होगी`);
  lines.push(`🆕 अगली ख़बरों की सूची (5 ख़बरें): ${nextSlot(NEWS_SLOTS)}`);
  return lines.join("\n");
}

function scheduleText(s) {
  const n = istDate();
  const cur = n.getUTCHours() * 60 + n.getUTCMinutes();
  const nextP = POST_SLOTS.find((x) => toMin(x) > cur);
  const nextN = NEWS_SLOTS.find((x) => toMin(x) > cur);
  const mark = (x, next) => (toMin(x) <= cur ? "✔️" : x === next ? "▶️" : "▫️");
  return [
    "🗓 रोज़ का schedule (IST)",
    "",
    `📤 Facebook पोस्ट (हर slot में सबसे बढ़िया 1 approved पोस्ट, दिन में max ${DAILY_POST_LIMIT}):`,
    POST_SLOTS.map((x) => `${mark(x, nextP)} ${x}`).join("   "),
    "",
    "🆕 हर घंटे 5 सबसे trending ख़बरों की सूची — आप 🎬 Reel चुनें, फिर preview पर ✅:",
    NEWS_SLOTS.map((x) => `${mark(x, nextN)} ${x}`).join("   "),
    "",
    "📨 आपकी भेजी ख़बर: preview ~3–5 मिनट में; ✅ दबाते ही पोस्ट",
    "🚀 Post now: किसी भी preview पर — ~1–2 मिनट में Facebook पर",
    `⌛ Approved ख़बर ${EXPIRE_HOURS} घंटे में पोस्ट न हो तो skip (सबसे ताज़ा पहले जाती है)`,
    "",
    `आज: FB ${s.postedToday.length}/${DAILY_POST_LIMIT} पोस्ट + सिर्फ़ Instagram ${s.igOnlyToday.length} · ${s.approved.length} approved लाइन में · ${s.pending.length} आपके फ़ैसले का इंतज़ार`,
    DELAY_NOTE,
  ].join("\n");
}

function statusText(s) {
  const lines = [
    "📊 Status",
    `✅ Approved, लाइन में: ${s.approved.length}`,
    `⏳ आपके फ़ैसले का इंतज़ार: ${s.pending.length}`,
    `📤 आज पोस्ट हुईं: ${s.postedToday.length}  ·  पिछले 7 दिन: ${s.postedWeek}`,
  ];
  if (s.tipsWaiting) lines.push(`📨 आपकी भेजी ख़बरें बन रही हैं: ${s.tipsWaiting}`);
  lines.push("", `⏰ अगली पोस्ट: ${nextSlot(POST_SLOTS)}`);
  if (s.postingNow.length) lines.push("", `🚀 अभी पोस्ट हो रही: ${s.postingNow.length}`);
  if (s.approved.length) lines.push("", "लाइन में (इसी क्रम में जाएँगी):", numbered(s.approved));
  if (s.expiring.length) lines.push("", `⌛ पुरानी, skip होंगी: ${s.expiring.length}`);
  return lines.join("\n");
}

const HELP = [
  "🤖 ख़बर एक नज़र bot",
  "",
  "• हर घंटे 5 ख़बरों की सूची: 🎬 दबाएँ → reel का preview आएगा",
  "• Preview पर ✅ लाइन में · ❌ हटाओ · ⏫ अगले slot में सबसे पहले · 🚀 अभी",
  "• 📌 ऊपर pinned डैशबोर्ड: आज की गिनती, जगह, अगली पोस्ट, ख़र्च",
  "• कोई slot ख़ाली रहे तो bot ख़ुद सुरक्षित ख़बर डाल देता है (🤖)",
  "• 🚀 Post now — वह ख़बर 1–2 मिनट में Facebook पर",
  "• कोई भी ख़बर text या screenshot में भेजें — मैं जाँच कर पोस्ट बनाऊँगा",
  "• कुछ भी पूछें, जैसे: \"अगली पोस्ट कब है?\" \"आज कितनी पोस्ट गईं?\"",
  "",
  "/queue — सारी ख़बरें क्रम में: 🚀 अभी पोस्ट, ⏫ सबसे पहले, ✅/❌",
  "/next — अगली पोस्ट कब और कौन-सी",
  "/schedule — पूरा दिन का schedule",
  "/status — गिनती + approved लाइन",
  "/pending — जिन पर आपने ✅/❌ नहीं दबाया",
  "/today — आज पोस्ट हुई ख़बरें",
  "/ask <सवाल> — ज़रूर सवाल समझा जाए",
  "/news <ख़बर> — ज़रूर ख़बर समझी जाए",
  "/fetch (🔍) — अभी नई ख़बरों की सूची (5 ख़बरें)",
  "📊 आज — डैशबोर्ड नीचे लाओ",
  "/cost (💰) — Gemini ख़र्च: आज, महीना, प्रति post",
].join("\n");

// ---------- Gemini: is it a question or a news tip? answer questions ----------
const ASK_PROMPT = `You are the assistant inside the Telegram bot of "ख़बर एक नज़र", an automated Hindi news Facebook page.
Only the page owner talks to you. Their message:
"""{q}"""

{mode}

How the system works: every hour (06:30-23:30 IST) it fetches Hindi news from trusted publishers, skips
crime/religion/war/controversy (politics allowed, kept neutral), ranks stories by how trending they are (Google News top stories, how many
publishers cover it, freshness) and sends the 5 most trending as a list here, each with 🎬 Reel buttons (photo posts are off).
Only the stories the owner picks are written with Gemini (headline + description + photo, and a 10-second reel if
🎬 was picked) and come back as previews ~2-4 minutes later. The owner then taps ✅/❌ or 🚀 Post now (posts within
~1-2 minutes).
Rules: YouTube max 7 Shorts a day (11:00, 13:00, 15:00, 17:00, 18:30, 20:00, 21:30); Facebook max 5 news posts a day (13:00-17:00) + 2 fact reels (18:30, 19:30); Instagram gets ONLY Bollywood/entertainment; Stories (FB+IG) at every slot,
max 12 a day. At 5 Facebook slots (13:00-17:00, hourly) the BEST approved post (highest trending score, minus 1 point per hour
waiting; ⏫ ones first) goes to Facebook (and to Instagram only if it is Bollywood or sports). After 9 posts in a day, every ✅/🚀/⏫ tap
asks for a second confirmation ('हाँ, Instagram पर पोस्ट करो' posts it right away on Instagram ONLY). Instagram-only slots
Instagram posts at most 8 reels a day, at 07:00, 10:00, 12:00, 15:00, 16:00, 18:00, 20:00, 22:00 — a Bollywood reel (the Facebook one of that hour if it fits, else an approved one, else the bot makes one itself, no preview).
Approved auto-news not posted within 12 hours is skipped as stale. News the owner sends (text/screenshot) is
fact-checked and turned into a preview with a verdict (confirmed / possible / likely false), never rejected; when
the owner approves it, it is posted immediately. The owner can also tap "🔍 नई ख़बरें खोजो" (or /fetch) to get fresh previews right away, and "💰 ख़र्च" (/cost)
for the page's own Gemini cost report (data below in gemini_cost). GitHub may start scheduled jobs 5-20 minutes late. Commands: /queue (list in posting order with 🚀 post now / ⏫ move to front / ✅ / ❌ buttons) /next /schedule /status /today.

Live data (IST):
{data}

Answer using ONLY this data and description. Short (max ~8 lines), plain text, no markdown, same language and
style as the owner (Hindi / Hinglish / English). If the data can't answer it (e.g. likes/reach on Facebook),
say so honestly and suggest what they can check instead.
Return ONLY JSON: {"type": "question" or "news", "answer": "..."}`;

const MODE_DECIDE = `First decide: is this (a) a question / request to the bot about the page, posts, approvals, schedule,
costs or how things work -> type "question"; or (b) a news item, headline, forwarded news text or a claim they want
turned into a post -> type "news" (answer can be empty). If unsure, choose "news".`;
const MODE_QUESTION = `It is a question (type "question").`;

async function askGemini(env, q, s, decide) {
  const data = {
    now: `${istDay()} ${istTime(Date.now())}`,
    post_slots: POST_SLOTS, news_batch_slots: NEWS_SLOTS,
    next_post_slot: nextSlot(POST_SLOTS), next_news_batch: nextSlot(NEWS_SLOTS),
    next_post_will_be: s.approved[0]?.headline || null,
    approved_waiting_in_order: s.approved.slice(0, 15).map((r) => r.headline),
    waiting_for_owner_decision: s.pending.slice(0, 15).map((r) => r.headline),
    rejected_recent: s.rejected.slice(0, 10).map((r) => r.headline),
    posted_today: s.postedToday.map((p) => ({ time: istTime(p.at), headline: p.headline })),
    posted_recent: s.posted.slice(0, 15).map((p) => ({ when: `${istDay(p.at)} ${istTime(p.at)}`, headline: p.headline })),
    posting_right_now: s.postingNow.map((r) => r.headline),
    approved_but_too_old_will_be_skipped: s.expiring.map((r) => r.headline),
    posted_last_7_days: s.postedWeek,
    owner_tips_being_processed: s.tipsWaiting,
    gemini_cost: await costSummary(env),
  };
  const prompt = ASK_PROMPT.replace("{q}", q).replace("{mode}", decide ? MODE_DECIDE : MODE_QUESTION)
    .replace("{data}", JSON.stringify(data, null, 1));
  const model = env.GEMINI_MODEL || "gemini-flash-lite-latest";
  const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-goog-api-key": env.GEMINI_API_KEY },
    body: JSON.stringify({
      contents: [{ parts: [{ text: prompt }] }],
      generationConfig: { temperature: 0.2, responseMimeType: "application/json" },
    }),
    signal: AbortSignal.timeout(25000),
  });
  if (!r.ok) throw new Error(`Gemini ${r.status}`);
  const j = await r.json();
  await recordBotUsage(env, j).catch(() => {});
  const text = (j.candidates?.[0]?.content?.parts || []).map((p) => p.text || "").join("");
  return JSON.parse(text.replace(/^```(json)?|```$/g, "").trim());
}

async function onQuestion(env, msg, q, decide) {
  const chat = msg.chat.id;
  if (!env.GEMINI_API_KEY) {
    if (decide) return onNewsTip(env, msg);
    return say(env, chat, "सवालों के लिए Gemini key सेट नहीं है। /next /schedule /status इस्तेमाल करें।", msg.message_id);
  }
  const s = await snapshot(env);
  let out;
  try {
    out = await askGemini(env, q, s, decide);
  } catch (e) {
    if (decide) return onNewsTip(env, msg);   // never lose a news tip
    return say(env, chat, `⚠️ जवाब नहीं बन पाया (${e.message}). /next /status आज़माएँ।`, msg.message_id);
  }
  if (decide && out.type !== "question") return onNewsTip(env, msg);
  return say(env, chat, (out.answer || "🤔 समझ नहीं पाया, दोबारा पूछें।") +
    (decide ? "\n\n(अगर यह ख़बर थी: /news के साथ भेजें)" : ""), msg.message_id);
}

// ---------- our own Gemini cost log (the key is shared with other apps, so Google's bill can't tell) ----------
// keep in sync with kn/config.py
const PRICE_IN = 0.30 / 1e6, PRICE_OUT = 2.50 / 1e6, SEARCH_FREE = 5000, SEARCH_PRICE = 14 / 1000, USD_INR = 88;
const KIND_LABEL = {
  research: "🔎 ख़बर की जाँच (Google search)", write: "✍️ पोस्ट लिखना", photo_check: "🖼️ फोटो चुनना",
  tip_read: "📨 आपकी भेजी ख़बरें पढ़ना", facts: "📊 रोज़ के फ़ैक्ट", check: "📰 एडिटर जाँच", quiz: "❓ आज का सवाल", bot: "💬 bot के जवाब",
  reply: "🗨️ कमेंट के जवाब", voice: "🎙️ रील की आवाज़",
};
const inr = (usd) => `₹${(usd * USD_INR).toFixed(usd * USD_INR < 10 ? 2 : 0)}`;

async function recordBotUsage(env, j) {
  const u = j.usageMetadata || {};
  const tin = (u.promptTokenCount || 0) + (u.toolUsePromptTokenCount || 0);
  const tout = (u.candidatesTokenCount || 0) + (u.thoughtsTokenCount || 0);
  const key = `usage:bot:${istDay()}`;
  const t = (await env.KV.get(key, "json")) || { calls: 0, in: 0, out: 0, searches: 0, usd: 0 };
  t.calls += 1; t.in += tin; t.out += tout; t.usd += tin * PRICE_IN + tout * PRICE_OUT;
  await env.KV.put(key, JSON.stringify(t), { expirationTtl: DAY * 400 });
}

async function usageDays(env, month) {   // {"2026-12-07": {research: {...}, _previews: {...}, bot: {...}}}
  const days = {};
  for (const src of ["py", "bot"]) {
    for (const k of await listAll(env, `usage:${src}:${month}`)) {
      const day = k.name.split(":")[2];
      const v = await env.KV.get(k.name, "json");
      days[day] = days[day] || {};
      if (src === "bot") days[day].bot = v; else Object.assign(days[day], v);
    }
  }
  return days;
}

// only: list of days to include (default: every day in `days`); posts counted for the same days / month
function aggregate(days, posted, only, month) {
  const a = { usd: 0, kinds: {}, previews: 0, previewsUsd: 0, skipped: 0, skippedUsd: 0, tips: 0, tipsUsd: 0,
    searches: 0, tin: 0, tout: 0, calls: 0, posts: 0, days: 0 };
  for (const [day, d] of Object.entries(days)) {
    if (only && !only.includes(day)) continue;
    a.days += 1;
    for (const [k, v] of Object.entries(d)) {
      if (!v) continue;
      if (k === "_previews") { a.previews += v.n; a.previewsUsd += v.usd; continue; }
      if (k === "_skipped") { a.skipped += v.n; a.skippedUsd += v.usd; continue; }
      if (k === "_tips") { a.tips += v.n; a.tipsUsd += v.usd; continue; }
      if (k.startsWith("_")) continue;
      const t = (a.kinds[k] = a.kinds[k] || { usd: 0, calls: 0 });
      t.usd += v.usd; t.calls += v.calls;
      a.usd += v.usd; a.calls += v.calls; a.searches += v.searches || 0; a.tin += v.in; a.tout += v.out;
    }
  }
  for (const [day, n] of Object.entries(posted)) {
    if (only ? only.includes(day) : day.slice(0, 7) === month) a.posts += n;
  }
  return a;
}

const monthOf = (offset) => {
  const n = istDate();
  return new Date(Date.UTC(n.getUTCFullYear(), n.getUTCMonth() + offset, 1)).toISOString().slice(0, 7);
};

async function costSummary(env) {
  const posted = (await env.KV.get("stat:posted_by_day", "json")) || {};
  const m = aggregate(await usageDays(env, monthOf(0)), posted, null, monthOf(0));
  return { this_month_inr: +(m.usd * USD_INR).toFixed(2), previews: m.previews, facebook_posts: m.posts,
    per_post_inr: m.posts ? +((m.usd * USD_INR) / m.posts).toFixed(2) : null, google_searches: m.searches,
    note: "page's own Gemini cost, tracked by us (key shared with other apps); full report: /cost" };
}

async function costText(env) {
  const posted = (await env.KV.get("stat:posted_by_day", "json")) || {};
  const cur = await usageDays(env, monthOf(0));
  const prev = await usageDays(env, monthOf(-1));
  const today = istDay(), yday = istDay(Date.now() - DAY * 1000);
  const t = aggregate(cur, posted, [today]);
  const y = aggregate({ ...prev, ...cur }, posted, [yday]);
  const m = aggregate(cur, posted, null, monthOf(0));
  const p = aggregate(prev, posted, null, monthOf(-1));
  const n = istDate();
  const daysInMonth = new Date(Date.UTC(n.getUTCFullYear(), n.getUTCMonth() + 1, 0)).getUTCDate();
  const first = Object.keys(cur).sort()[0];
  const tracked = first ? Number(today.slice(8)) - Number(first.slice(8)) + 1 : 0;
  const L = ["💰 Gemini ख़र्च — सिर्फ़ इस पेज का (हमारा अपना हिसाब)", ""];
  const dayLine = (label, a) => `${label}: ${inr(a.usd)}  •  ${a.previews} previews  •  ${a.posts} posts`;
  L.push(dayLine("📅 आज", t), dayLine("📅 कल", y), "");
  if (!m.days) L.push("इस महीने का अभी कोई हिसाब नहीं (अगले news batch के बाद दिखेगा)।");
  else {
    L.push(`🗓️ इस महीने: ${inr(m.usd)} ($${m.usd.toFixed(3)})` +
      (first > `${monthOf(0)}-01` ? `  — हिसाब ${Number(first.slice(8))} तारीख़ से` : ""));
    L.push(`   • रोज़ का औसत: ${inr(m.usd / tracked)}   • पूरे महीने का अनुमान: ${inr((m.usd / tracked) * daysInMonth)}`);
    L.push(`   • प्रति preview: ${m.previews ? inr(m.previewsUsd / m.previews) : "-"}  (${m.previews} previews)`);
    L.push(`   • प्रति Facebook post: ${m.posts ? inr(m.usd / m.posts) : "-"}  (${m.posts} posts; रिजेक्ट/skip हुई ख़बरों का ख़र्च भी शामिल)`);
    if (m.skipped) L.push(`   • skip हुई ख़बरें: ${m.skipped} (${inr(m.skippedUsd)} — जाँच में पुरानी/संवेदनशील निकलीं)`);
    if (m.tips) L.push(`   • आपकी भेजी ख़बरें: ${m.tips} (प्रति ख़बर ${inr(m.tipsUsd / m.tips)})`);
    L.push("", "🧾 किस काम में (इस महीने):");
    for (const [k, v] of Object.entries(m.kinds).sort((a, b) => b[1].usd - a[1].usd)) {
      L.push(`   ${KIND_LABEL[k] || k}: ${inr(v.usd)}  (${v.calls} calls, ${m.usd ? Math.round((v.usd / m.usd) * 100) : 0}%)`);
    }
    const over = Math.max(0, m.searches - SEARCH_FREE);
    L.push("", `🔍 Google search: इस महीने ${m.searches} (key पर ${SEARCH_FREE.toLocaleString("en-IN")}/महीना free; दूसरे apps के searches भी इसी में गिने जाते हैं)`);
    L.push(over ? `   ⚠️ हमारे ही ${over} searches free से ऊपर: +${inr(over * SEARCH_PRICE)}`
      : `   free quota ख़त्म हो जाए तो इनका ख़र्च: +${inr(m.searches * SEARCH_PRICE)}`);
    L.push(`🔢 Tokens: input ${(m.tin / 1e6).toFixed(2)}M, output ${(m.tout / 1e6).toFixed(2)}M, ${m.calls} calls`);
  }
  if (p.days) L.push("", `⏮️ पिछला महीना: ${inr(p.usd)}  •  ${p.posts} posts  •  प्रति post ${p.posts ? inr(p.usd / p.posts) : "-"}`);
  L.push("", `Rate: Gemini 3.5 Flash-Lite $0.30 in / $2.50 out per 1M tokens, $1 = ₹${USD_INR}`);
  return L.join("\n");
}

// ---------- menu buttons (always visible under the chat box) ----------
const BTN = { fetch: "🔍 नई ख़बरें", queue: "📋 लाइन", today: "📊 आज", cost: "💰 ख़र्च" };
const BTN_ACTION = { [BTN.fetch]: "fetch", [BTN.queue]: "queue", [BTN.today]: "today", [BTN.cost]: "cost",
  "🔍 नई ख़बरें खोजो": "fetch", "📋 Queue": "queue", "⏰ अगली पोस्ट": "today" };   // older keyboard labels
const MENU = { keyboard: [[{ text: BTN.fetch }, { text: BTN.queue }], [{ text: BTN.today }, { text: BTN.cost }]],
  resize_keyboard: true, is_persistent: true };

async function onFetch(env, chat) {
  const last = Number((await env.KV.get("fetch:last")) || 0);
  if (Date.now() - last < 3 * 60 * 1000) {
    return say(env, chat, "⏳ अभी-अभी खोज शुरू की है — 1-2 मिनट में सूची आ जाएगी।");
  }
  await env.KV.put("fetch:last", String(Date.now()), { expirationTtl: 600 });
  const ok = await startWorkflow(env, "generate.yml");
  return say(env, chat, ok
    ? "🔍 नई ख़बरें खोज रहा हूँ — 5 सबसे trending ख़बरों की सूची ~1-2 मिनट में; जो चाहिए उस पर 🎬 दबाएँ।"
    : "⚠️ खोज शुरू नहीं हो पाई (GitHub). थोड़ी देर बाद फिर दबाएँ।");
}

// ---------- approvals ----------
function keyboard(id, decision, now, label) {
  // after a decision, show the result plus a way to change your mind
  if (now) return { inline_keyboard: [[{ text: "🚀 Posting now — ~1-3 min", callback_data: "x" }]] };
  if (decision === "approved") {
    return { inline_keyboard: [[{ text: label || LABEL.approved, callback_data: "x" }],
      [{ text: "🚀 Post now", callback_data: `p:${id}` }, { text: "⏫ सबसे पहले", callback_data: `u:${id}` },
       { text: "↩️ ❌", callback_data: `r:${id}` }]] };
  }
  return { inline_keyboard: [[{ text: LABEL.rejected, callback_data: "x" }],
    [{ text: "↩️ Change to ✅", callback_data: `a:${id}` }]] };
}

// /queue: one message with everything waiting, in posting order, with buttons per item.
// Button data "q:<action>:<id>" so the list re-draws itself after each tap.
const short = (t, n = 60) => (t && t.length > n ? t.slice(0, n - 1) + "…" : t || "");

function queueView(s) {
  const lines = [];
  const kb = [];
  let n = 0;
  if (s.postingNow.length) {
    lines.push("🚀 अभी पोस्ट हो रही:", ...s.postingNow.map((r) => `• ${short(r.headline)}`), "");
  }
  if (s.approved.length) {
    lines.push(`📋 Approved — इसी क्रम में जाएँगी (अगली: ${nextSlot(POST_SLOTS)}):`);
    for (const r of s.approved.slice(0, 10)) {
      n++;
      lines.push(`${n}. ${r.pri ? "⏫ " : ""}${short(r.headline)}`);
      kb.push([{ text: `🚀 ${n} अभी`, callback_data: `q:p:${r.id}` },
               { text: `⏫ ${n} सबसे पहले`, callback_data: `q:u:${r.id}` },
               { text: `❌ ${n}`, callback_data: `q:r:${r.id}` }]);
    }
  } else {
    lines.push("📋 कोई approved पोस्ट नहीं — अगला slot खाली जाएगा।");
  }
  if (s.pending.length) {
    lines.push("", "⏳ आपके फ़ैसले का इंतज़ार:");
    for (const r of s.pending.slice(-8).reverse()) {   // newest first
      n++;
      lines.push(`${n}. ${short(r.headline)}`);
      kb.push([{ text: `✅ ${n}`, callback_data: `q:a:${r.id}` },
               { text: `🚀 ${n} अभी`, callback_data: `q:p:${r.id}` },
               { text: `❌ ${n}`, callback_data: `q:r:${r.id}` }]);
    }
  }
  if (s.expiring.length) {
    lines.push("", `⌛ ${EXPIRE_HOURS} घंटे से पुरानी — skip होंगी (⏫ या 🚀 से बचाएँ):`);
    for (const r of s.expiring.slice(0, 5)) {
      n++;
      lines.push(`${n}. ${short(r.headline)}`);
      kb.push([{ text: `🚀 ${n} अभी`, callback_data: `q:p:${r.id}` },
               { text: `⏫ ${n} सबसे पहले`, callback_data: `q:u:${r.id}` },
               { text: `❌ ${n}`, callback_data: `q:r:${r.id}` }]);
    }
  }
  lines.push("", "🚀 = 1-2 मिनट में पोस्ट · ⏫ = अगले slot में सबसे पहले");
  kb.push([{ text: "🔄 Refresh", callback_data: "q:x:0" }]);
  return { text: lines.join("\n"), reply_markup: { inline_keyboard: kb } };
}

async function onCallback(env, cb) {
  if (!isAllowed(env, cb.from.id)) {
    return tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Not allowed" });
  }
  const parts = (cb.data || "").split(":");
  if (parts[0] === "k") return onPick(env, cb, parts[1], parts[2]);
  if (parts[0] === "kp" || parts[0] === "kx") return onKenPlan(env, cb, parts[0] === "kp", parts[1]);
  if (parts[0] === "fa") return onFactPick(env, cb, parts[1]);
  if (parts[0] === "t") return onTipFormat(env, cb, parts[1], parts[2]);
  if (parts[0] === "d") {
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id });
    const chat = cb.message.chat.id;
    if (parts[1] === "f") return onFetch(env, chat);
    if (parts[1] === "c") return say(env, chat, await costText(env));
    return tg(env, "sendMessage", { chat_id: chat, ...queueView(await snapshot(env)) });
  }
  if (parts[0] === "n") {   // second confirmation declined: nothing changes
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "ठीक है, पोस्ट नहीं होगी" });
    return tg(env, "deleteMessage", { chat_id: cb.message.chat.id, message_id: cb.message.message_id });
  }
  const confirmed = parts[0] === "c" || parts[0] === "cf";   // second confirmation = 🚀 post now
  const fbForce = parts[0] === "cf";                            // ...and on Facebook too, past the daily limit
  let msg = cb.message;                 // the message whose buttons are updated afterwards
  if (confirmed) {
    await tg(env, "deleteMessage", { chat_id: cb.message.chat.id, message_id: cb.message.message_id });
    msg = cb.message.reply_to_message || cb.message;
    parts.splice(0, 2, ...(parts[1] === "q" ? ["q", "p"] : ["p"]));   // c:q:<id> (from /queue) or c:m:<id>
  }
  const fromList = parts[0] === "q";
  const [action, id] = fromList ? parts.slice(1) : parts;
  const redraw = async () => {
    const v = queueView(await snapshot(env));
    return tg(env, "editMessageText", { chat_id: msg.chat.id, message_id: msg.message_id, ...v });
  };
  if (fromList && action === "x") {
    await redraw();
    return tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "🔄 Updated" });
  }
  if (!id || !["a", "r", "p", "u"].includes(action)) {
    return tg(env, "answerCallbackQuery", { callback_query_id: cb.id });
  }
  const prev = await env.KV.getWithMetadata(`posted:${id}`);
  let retry = false;
  if (prev.value) {
    if ((prev.metadata?.status || "posted") === "posted") {
      await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Already posted on Facebook" });
      return fromList ? redraw() : null;
    }
    await env.KV.delete(`posted:${id}`);   // failed / expired: tapping again retries
    retry = true;
  }
  const old = JSON.parse((await env.KV.get(`decision:${id}`)) || "{}");
  const decision = action === "r" ? "rejected" : "approved";
  if (decision === "approved" && !confirmed) {   // daily limit reached: ask a second time
    const done = (await snapshot(env)).postedToday.length;
    if (done >= DAILY_POST_LIMIT) {
      if (retry) await env.KV.put(`posted:${id}`, prev.value, { metadata: prev.metadata });   // keep its old state
      await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `⚠️ आज ${done} पोस्ट हो चुकी हैं — दोबारा पुष्टि करें` });
      return tg(env, "sendMessage", {
        chat_id: msg.chat.id, reply_to_message_id: msg.message_id,
        text: `⚠️ आज Facebook पर ${done} पोस्ट हो चुकी हैं (रोज़ की सीमा ${DAILY_POST_LIMIT})।\nअभी कहाँ पोस्ट करें?`,
        // owner 2026-12-15: past the limit, Facebook can still be chosen on purpose
        reply_markup: { inline_keyboard: [[{ text: "📸 सिर्फ़ Instagram", callback_data: `c:${fromList ? "q" : "m"}:${id}` },
          { text: "📘 Facebook + Instagram", callback_data: `cf:${fromList ? "q" : "m"}:${id}` }],
          [{ text: "❌ नहीं", callback_data: `n:${id}` }]] },
      });
    }
  }
  // 🚀, your own news (tips) and retries post immediately; normal news waits for its slot
  const now = decision === "approved" && (action === "p" || (action === "a" && (isTip(id) || retry)));
  // ⏫ puts it first in line (the latest ⏫ wins); an earlier ⏫ is kept when re-approving
  const pri = decision === "approved" ? (action === "u" ? Date.now() : old.pri || 0) : 0;
  const meta = { decision, at: Date.now(), now, pri, ...(fbForce && decision === "approved" ? { fb: true } : {}) };
  await env.KV.put(`decision:${id}`, JSON.stringify(meta), { expirationTtl: DAY * 14, metadata: meta });
  let note = action === "u" ? "⏫ अगले slot में सबसे पहले जाएगी" : LABEL[decision];
  if (now) {
    const started = await startWorkflow(env, "post.yml", { mode: "now" });
    note = started ? "🚀 Posting now — ~1-2 min" : "✅ Approved — will post at next slot (instant start failed)";
  }
  await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: note });
  if (fromList) { await redraw(); return refreshDashboard(env); }
  if (decision === "rejected") {   // a rejected preview just leaves the chat
    await tg(env, "deleteMessage", { chat_id: msg.chat.id, message_id: msg.message_id });
    return refreshDashboard(env);
  }
  const snap = await snapshot(env);   // one snapshot for the "#2 · ~18:30" label AND the dashboard
  await tg(env, "editMessageReplyMarkup", {
    chat_id: msg.chat.id, message_id: msg.message_id,
    reply_markup: keyboard(id, decision, now, now ? "" : placeLabel(snap, id)),
  });
  return refreshDashboard(env, false, snap);
}

// "✅ लाइन में #2 · ~18:30" — where an approved post sits and roughly when it goes out
function laterSlots(s) {
  const n = istDate(); const cur = n.getUTCHours() * 60 + n.getUTCMinutes();
  let later = ALL_SLOTS.filter((x) => toMin(x) > cur);   // after Facebook's 8, the rest go to Instagram only
  return later;
}

function placeLabel(s, id) {
  const i = s.approved.findIndex((r) => r.id === id);
  if (i < 0) return LABEL.approved;
  const slots = laterSlots(s);
  return i < slots.length ? `✅ लाइन में #${i + 1} · ~${slots[i]}` : `✅ लाइन में #${i + 1} · आज जगह नहीं (⏫ से आगे करें)`;
}

// ---------- 📌 dashboard: ONE pinned message, edited in place ----------
async function dashText(env, s) {
  const slots = laterSlots(s);
  const free = slots.length - s.approved.length;
  const today = istDay();
  const [py, bot, posted] = await Promise.all([env.KV.get(`usage:py:${today}`, "json"),
    env.KV.get(`usage:bot:${today}`, "json"), env.KV.get("stat:posted_by_day", "json")]);
  const t = aggregate({ [today]: { ...(py || {}), ...(bot ? { bot } : {}) } }, posted || {}, [today]);
  const L = [
    `📊 आज · ${istDay()}   (${istTime(Date.now())} पर अपडेट)`,
    `📤 FB ${s.postedToday.length}/${DAILY_POST_LIMIT} · सिर्फ़ IG ${s.igOnlyToday.length}   ⏰ अगली: ${nextSlot(ALL_SLOTS)}`,
    `📋 लाइन में ${s.approved.length} · ${free > 0 ? `🟢 ${free} जगह बची` : "🟡 जगह नहीं"}  (${slots.length} slots बचे)`,
  ];
  if (s.pending.length) L.push(`⏳ आपके फ़ैसले का इंतज़ार: ${s.pending.length} preview`);
  if (!s.approved.length && slots.length) L.push("🤖 लाइन खाली है — अगले slot पर bot ख़ुद अच्छी ख़बर चुनकर डालेगा");
  L.push(`💰 आज का ख़र्च: ${inr(t.usd)}`);
  // owner 2026-12-21: what happened today lives here (no separate messages)
  const done = s.posted.filter((p) => istDay(p.at) === today).slice(0, 12);
  if (done.length) {
    L.push("", "✅ आज पोस्ट हुईं:");
    for (const p of done) L.push(`${istTime(p.at)} ${p.fb === false ? "IG" : "FB+IG"} · ${(p.headline || p.id).slice(0, 42)}`);
  }
  const notes = (await env.KV.get(`notes:${today}`, "json")) || [];
  if (notes.length) L.push("", "📝 अपडेट:", ...notes.slice(-6));
  return L.join("\n").slice(0, 4000);
}

const DASH_KB = { inline_keyboard: [[{ text: "🔍 नई ख़बरें", callback_data: "d:f" }, { text: "📋 लाइन", callback_data: "d:q" },
  { text: "💰 ख़र्च", callback_data: "d:c" }]] };

// KV free plan: 1,000 list operations a day, and every snapshot() lists 4 prefixes — so the dashboard is
// redrawn only when something happens (never on the clock) and re-uses a snapshot when one is at hand.
async function refreshDashboard(env, repost = false, snap = null) {
  try {
    const text = await dashText(env, snap || await snapshot(env));
    const chat = env.TELEGRAM_CHAT_ID;
    const old = await env.KV.get("dash:msg");
    if (old && !repost) {
      const r = await tg(env, "editMessageText", { chat_id: chat, message_id: Number(old), text, reply_markup: DASH_KB });
      if (r.ok || (r.description || "").includes("not modified")) return r;
    }
    if (old) await tg(env, "deleteMessage", { chat_id: chat, message_id: Number(old) });
    const m = await tg(env, "sendMessage", { chat_id: chat, text, reply_markup: DASH_KB, disable_notification: true });
    if (m.ok) {
      await env.KV.put("dash:msg", String(m.result.message_id));
      await tg(env, "pinChatMessage", { chat_id: chat, message_id: m.result.message_id, disable_notification: true });
    }
    return m;
  } catch (e) {
    console.log("dashboard failed", e);
  }
}

// ---------- hourly news list: you pick 🎬 Reel / 🖼️ Post / ❌ (Gemini works only on picked stories) ----------
// ---------- daily facts (owner 2026-12-22): ✅n on the fact menu puts that fact in the fact line ----------
async function onFactPick(env, cb, id) {
  if (!id) return tg(env, "answerCallbackQuery", { callback_query_id: cb.id });
  await env.KV.put(`factdec:${id}`, "approved", { expirationTtl: DAY * 7 });
  const rows = (cb.message.reply_markup && cb.message.reply_markup.inline_keyboard) || [];
  for (const r of rows) for (const b of r) {
    if (b.callback_data === `fa:${id}`) { b.text = b.text.replace("✅", "✔️"); b.callback_data = "x"; }
  }
  await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "✔️ फ़ैक्ट लाइन में जुड़ गया" });
  return tg(env, "editMessageReplyMarkup", {
    chat_id: cb.message.chat.id, message_id: cb.message.message_id, reply_markup: { inline_keyboard: rows },
  });
}

async function onPick(env, cb, fmt, id) {
  const rows = (cb.message.reply_markup && cb.message.reply_markup.inline_keyboard) || [];
  const kind = fmt === "r" ? "🎬 Reel" : "🖼️ Post";
  const req = { id: `k${id}`, kind: "pick", item: id, format: fmt === "r" ? "reel" : "photo", at: Date.now() };
  await env.KV.put(`request:${req.id}`, JSON.stringify(req), { expirationTtl: DAY * 3 });
  const last = Number((await env.KV.get("custom:last")) || 0);
  let started = true;
  if (Date.now() - last > 60 * 1000) {   // taps within a minute share one GitHub run (saves free minutes)
    started = await startWorkflow(env, "custom.yml");
    if (started) await env.KV.put("custom:last", String(Date.now()), { expirationTtl: 600 });
  }
  const note = started ? `${kind} बन रही है — 2-4 मिनट में preview आएगा` : "अगले run में बनेगी";
  // both buttons of that story (🎬n and 🖼n) become "⏳n"
  for (const r of rows) for (const b of r) {
    if ((b.callback_data || "").endsWith(`:${id}`)) { b.text = `⏳${(b.text.match(/\d+/) || [""])[0]}`; b.callback_data = "x"; }
  }
  await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: note });
  return tg(env, "editMessageReplyMarkup", {
    chat_id: cb.message.chat.id, message_id: cb.message.message_id, reply_markup: { inline_keyboard: rows },
  });
}

// ---------- Ken: the helper you call by name in the group (owner 2026-12-23) ----------
// Ken answers only messages that contain "Ken"/"केन". Reply to a reel preview and Ken knows which story you mean.
// It answers questions, asks when something is unclear, suggests, and for a change it shows a plan with ✅/❌;
// ✅ puts a {kind: "ken"} request in the same queue as news tips (run.py _ken_job rebuilds the story and replies
// in the thread). Ken never posts anything: the new version waits for the normal ✅ Approve.
const KEN_RE = /(^|[^a-z\u0900-\u097f])(ken|केन)(?=$|[^a-z\u0900-\u097f])/i;
const KEN_PROMPT = `You are Ken, the helper inside the Telegram group of "ख़बर एक नज़र" (an automated Hindi news page that
posts short news reels on Facebook, Instagram and YouTube). Two owners talk to you. Reply in the language they use
(usually Hinglish / Hindi), short and friendly, like a smart teammate. Never use the word "AI".

What you can do for a reel story (only these):
- change the words: headline, hook (first line), the spoken script (shorter/longer, tone, simpler, add/remove a point)
- re-check the facts with a fresh Google search and correct numbers/names
- use other pictures than last time; take pictures from given Instagram usernames; use a photo they sent in this message
- template "A" (big words on a full-screen picture) or "C" (words in a dark glass panel)
- answer questions about a story (why this picture, which source, why this rank) or about the page, from the DATA below
- FIND NEW NEWS on any topic they ask for ("India vs Zimbabwe की ख़बर", "आज की crime news", "Sensex update", "नई सरकारी
  नौकरियाँ / jobs / भर्ती", "कोई नई योजना", "Bollywood news"): use action
  "find_news" with topic = a clear English+Hindi search topic. You will search Google and they pick which story becomes a reel.
Never say you cannot search: for any "find / search / latest / ढूँढो / बताओ क्या नया है" request use "find_news".
- MARK AN AD: when they say a reel has / had a paid ad (boost) running ("इस पर ad चल रहा है", "ye boosted tha"), use action
  "mark_ad" with story_id — that reel is then left out of the performance reports.
- PERFORMANCE QUESTIONS ("kal kaisa gaya?", "kaunsi voice best hai?", "views kyun gire?"): answer from latest_report in DATA;
  if it doesn't have the answer, say so and that the full report comes every morning at 9 and on Mondays.
You cannot: post or approve anything (they press ✅ Approve on the preview), add music, or use TV-channel footage.

Decide one action:
- "answer": a question you can answer from DATA, or small talk.
- "ask": the request is unclear or you don't know which story they mean — ask ONE short question.
- "find_news": they want a new story / the latest news on a topic. reply = one short line like "ढूँढ रहा हूँ…".
- "propose": a clear change. Fill plan. reply = one or two lines saying exactly what you will change (and, if useful,
  one suggestion). They will press ✅ to start it.
When a story has an obvious weakness you notice in DATA (no real picture, warnings), you may suggest a fix in reply.
story_id must be the id of a story in DATA (the replied-to story, or one they clearly mean from the recent list).

DATA:
{data}

Conversation so far (oldest first):
{conv}

Message now: {msg}
They attached a photo to this message: {photo}

Return ONLY JSON:
{"action": "answer"|"ask"|"propose"|"find_news"|"mark_ad", "reply": "...", "story_id": "", "topic": "",
 "plan": {"summary": "short Hindi summary of the change", "text": "exact instruction for the words, or empty",
          "recheck": false, "new_pictures": false, "instagram": [], "use_photo": false, "template": ""}}`;

async function onKen(env, msg) {
  const chat = msg.chat.id;
  const text = (msg.text || msg.caption || "").trim();
  const photo = msg.photo ? msg.photo[msg.photo.length - 1].file_id
    : (msg.document && (msg.document.mime_type || "").startsWith("image/") ? msg.document.file_id : null);
  if (!env.GEMINI_API_KEY) return say(env, chat, "🤖 Ken: Gemini key सेट नहीं है।", msg.message_id);
  const rt = msg.reply_to_message;
  const sid = rt ? await env.KV.get(`kenmsg:${rt.message_id}`) : null;
  const thread = sid || "chat";
  const [ctx, conv, s] = await Promise.all([
    sid ? env.KV.get(`kenctx:${sid}`, "json") : null, env.KV.get(`kenconv:${thread}`, "json"), snapshot(env)]);
  const recent = [...s.pending, ...s.approved].slice(0, 25).map((r) => ({ id: r.id, headline: r.headline,
    state: s.pending.includes(r) ? "waiting for approval" : "approved" }));
  const data = {
    now: `${istDay()} ${istTime(Date.now())}`,
    replied_story: ctx || (sid ? { id: sid } : null),
    replied_message_text: rt && !sid ? String(rt.text || rt.caption || "").slice(0, 600) : undefined,
    recent_stories: recent,
    posted_today: s.postedToday.map((p) => ({ time: istTime(p.at), headline: p.headline })),
    latest_report: (await env.KV.get("insights:latest")) || "(no report yet)",
  };
  const convText = (conv || []).map((c) => `${c.who}: ${c.text}`).join("\n") || "(none)";
  const prompt = KEN_PROMPT.replace("{data}", () => JSON.stringify(data, null, 1)).replace("{conv}", () => convText)
    .replace("{msg}", () => text || "(no text)").replace("{photo}", photo ? "yes" : "no");   // functions: no "$" surprises
  let out;
  try {
    const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${env.KEN_MODEL || "gemini-flash-latest"}:generateContent`, {
      method: "POST", headers: { "content-type": "application/json", "x-goog-api-key": env.GEMINI_API_KEY },
      body: JSON.stringify({ contents: [{ parts: [{ text: prompt }] }],
        generationConfig: { temperature: 0.3, responseMimeType: "application/json" } }),
      signal: AbortSignal.timeout(28000),
    });
    if (!r.ok) throw new Error(`Gemini ${r.status}`);
    const j = await r.json();
    await recordBotUsage(env, j).catch(() => {});
    out = JSON.parse((j.candidates?.[0]?.content?.parts || []).map((p) => p.text || "").join("")
      .replace(/^```(json)?|```$/g, "").trim());
  } catch (e) {
    return say(env, chat, `🤖 Ken: अभी जवाब नहीं बन पाया (${e.message}). एक बार फिर लिखिए।`, msg.message_id);
  }
  let reply = String(out.reply || "🤔 समझ नहीं पाया, थोड़ा और बताइए?");
  const story = String(out.story_id || sid || "");
  let sent;
  if (out.action === "mark_ad" && story) {
    await env.KV.put(`ad:${story}`, "1", { expirationTtl: DAY * 60 });
    sent = await say(env, chat, `🤖 Ken: ${reply || "ठीक है — इस reel को ad वाली मानकर रिपोर्ट से बाहर रखूँगा।"}`, msg.message_id);
  } else if (out.action === "find_news" && (out.topic || text)) {
    sent = await kenFindNews(env, msg, String(out.topic || text));
    reply = sent && sent.summary ? sent.summary : reply;
  } else if (out.action === "propose" && story) {
    const plan = { ...(out.plan || {}) };
    if (plan.use_photo && photo) plan.photo_file = photo;
    delete plan.use_photo;
    const pid = `${Date.now().toString(36)}${Math.floor(Math.random() * 1e4)}`;
    await env.KV.put(`kenplan:${pid}`, JSON.stringify({ story, plan, reply_to: msg.message_id }), { expirationTtl: DAY });
    sent = await tg(env, "sendMessage", { chat_id: chat, reply_to_message_id: msg.message_id, text: `🤖 Ken: ${reply}`,
      reply_markup: { inline_keyboard: [[{ text: "✅ बनाओ", callback_data: `kp:${pid}` }, { text: "❌ रहने दो", callback_data: `kx:${pid}` }]] } });
  } else {
    sent = await say(env, chat, `🤖 Ken: ${reply}`, msg.message_id);
  }
  const mid = sent && sent.result && sent.result.message_id;
  if (mid && story) await env.KV.put(`kenmsg:${mid}`, story, { expirationTtl: DAY * 5 });   // replies to Ken keep the story
  const turns = [...(conv || []), { who: (msg.from && msg.from.first_name) || "Owner", text: text.slice(0, 400) + (photo ? " [photo]" : "") },
    { who: "Ken", text: reply.slice(0, 400) }].slice(-12);
  await env.KV.put(`kenconv:${story || thread}`, JSON.stringify(turns), { expirationTtl: DAY * 2 });
}

// Ken "find news": one Google-grounded Gemini call -> up to 3 recent stories, each with a 🎬 button. A tap sends
// the story into the normal news-tip path (Google check + reel), exactly like a tip you send yourself.
async function kenFindNews(env, msg, topic) {
  const chat = msg.chat.id;
  const prompt = `Search Google News for the LATEST news (last 48 hours, India time now ${istDay()} ${istTime(Date.now())}) about:
${topic}
Use reliable Indian/international news publishers. Pick up to 3 DIFFERENT real stories, newest and most important first.
Return ONLY a JSON array: [{"headline_hi": "Hindi headline, max 80 chars", "line_hi": "one Hindi line with the key fact",
"date": "YYYY-MM-DD", "source": "publisher name"}]. If nothing recent exists, return [].`;
  let list = [];
  try {
    const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${env.KEN_MODEL || "gemini-flash-latest"}:generateContent`, {
      method: "POST", headers: { "content-type": "application/json", "x-goog-api-key": env.GEMINI_API_KEY },
      body: JSON.stringify({ contents: [{ parts: [{ text: prompt }] }], tools: [{ google_search: {} }],
        generationConfig: { temperature: 0.2 } }),
      signal: AbortSignal.timeout(28000),
    });
    if (!r.ok) throw new Error(`Gemini ${r.status}`);
    const j = await r.json();
    await recordBotUsage(env, j).catch(() => {});
    const t = (j.candidates?.[0]?.content?.parts || []).map((p) => p.text || "").join("");
    const m = t.match(/\[[\s\S]*\]/);
    list = m ? JSON.parse(m[0]) : [];
  } catch (e) {
    return say(env, chat, `🤖 Ken: ख़बर ढूँढ नहीं पाया (${e.message}). थोड़ी देर में फिर कहिए।`, msg.message_id);
  }
  list = (Array.isArray(list) ? list : []).filter((x) => x && x.headline_hi).slice(0, 3);
  if (!list.length) return say(env, chat, `🤖 Ken: "${topic}" पर पिछले 2 दिन की कोई पक्की ख़बर नहीं मिली।`, msg.message_id);
  const rows = [];
  const lines = [];
  for (const [i, x] of list.entries()) {
    const id = `u${msg.message_id}k${i}`;
    const tipText = `${x.headline_hi}\n${x.line_hi || ""}\n(स्रोत: ${x.source || "-"}, ${x.date || ""})`;
    await env.KV.put(`tip:${id}`, JSON.stringify({ id, text: tipText, file_id: null, at: Date.now() }), { expirationTtl: DAY * 3 });
    lines.push(`${i + 1}. ${x.headline_hi}\n   ${x.line_hi || ""} — ${x.source || ""} (${x.date || ""})`);
    rows.push([{ text: `🎬 ${i + 1} की reel`, callback_data: `t:r:${id}` }]);
  }
  rows.push([{ text: "❌ कोई नहीं", callback_data: `t:x:u${msg.message_id}k0` }]);
  const summary = `"${topic}" पर ${list.length} ख़बरें मिलीं`;
  const res = await tg(env, "sendMessage", { chat_id: chat, reply_to_message_id: msg.message_id,
    text: `🤖 Ken: ${summary} — किसकी reel बनाऊँ?\n\n${lines.join("\n\n")}`, reply_markup: { inline_keyboard: rows } });
  return { ...(res || {}), summary };
}

async function onKenPlan(env, cb, yes, pid) {
  const chat = cb.message.chat.id, mid = cb.message.message_id;
  const p = await env.KV.get(`kenplan:${pid}`, "json");
  if (!p) {
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "यह प्लान पुराना हो गया — Ken को फिर से बताइए" });
    return tg(env, "editMessageReplyMarkup", { chat_id: chat, message_id: mid, reply_markup: { inline_keyboard: [] } });
  }
  await env.KV.delete(`kenplan:${pid}`);
  const base = String(cb.message.text || "");
  if (!yes) {
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "ठीक है, कुछ नहीं बदला" });
    return tg(env, "editMessageText", { chat_id: chat, message_id: mid, text: `${base}\n\n❌ रहने दिया` });
  }
  await env.KV.delete(`decision:${p.story}`);   // the old approval is for the old version: the new one waits for ✅
  const req = { id: `ken${pid}`, kind: "ken", story: p.story, plan: p.plan, reply_to: p.reply_to, at: Date.now() };
  await env.KV.put(`request:${req.id}`, JSON.stringify(req), { expirationTtl: DAY * 3 });
  const last = Number((await env.KV.get("custom:last")) || 0);
  let started = true;
  if (Date.now() - last > 60 * 1000) {
    started = await startWorkflow(env, "custom.yml");
    if (started) await env.KV.put("custom:last", String(Date.now()), { expirationTtl: 600 });
  }
  await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "बना रहा हूँ" });
  await refreshDashboard(env).catch(() => {});
  return tg(env, "editMessageText", { chat_id: chat, message_id: mid,
    text: `${base}\n\n🔁 बना रहा हूँ — ${started ? "लगभग 5 मिनट" : "अगले run में"}। नया वर्ज़न इसी thread में आएगा।` });
}

// ---------- news tips ----------
const GH_HEADERS = (env) => ({ Authorization: `Bearer ${env.GH_TOKEN}`, Accept: "application/vnd.github+json",
  "User-Agent": "khabar-ek-nazar-bot", "Content-Type": "application/json" });

// Owner 2026-12-23: jobs run on the owner's PC (a GitHub runner named "pc" in Docker) whenever it is online — no
// GitHub minutes — and on GitHub's machines otherwise. The answer is kept 2 minutes (one GitHub call per burst).
async function pickRunner(env) {
  if (env.PC_RUNNER === "off") return "ubuntu-latest";
  const cached = await env.KV.get("runner:pick");
  if (cached) return cached;
  let pick = "ubuntu-latest";
  try {
    const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/runners`, { headers: GH_HEADERS(env) });
    if (r.ok) {
      const pc = ((await r.json()).runners || []).find((x) => x.name === "pc");
      if (pc && pc.status === "online") pick = "pc";
    }
  } catch (e) { /* GitHub busy: use its machines */ }
  await env.KV.put("runner:pick", pick, { expirationTtl: 120 });
  return pick;
}

async function startWorkflow(env, file, inputs, runner) {
  // start a GitHub Actions workflow immediately (on the PC when it is online)
  const where = runner || (await pickRunner(env));
  if (where === "pc") await env.KV.put(`lastinputs:${file}`, JSON.stringify(inputs || {}), { expirationTtl: 7200 });   // for the rescue
  const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/workflows/${file}/dispatches`, {
    method: "POST", headers: GH_HEADERS(env),
    body: JSON.stringify({ ref: "main", inputs: { ...(inputs || {}), runner: where } }),
  });
  return r.status === 204;
}

// Safety net (every 30 min): a job waiting for the PC more than 5 minutes (PC went to sleep / offline) is cancelled
// and started again on GitHub's machines with the same inputs.
async function rescueStuckRuns(env) {
  try {
    const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/runs?status=queued&per_page=30`, { headers: GH_HEADERS(env) });
    if (!r.ok) return;
    for (const run of (await r.json()).workflow_runs || []) {
      if (Date.now() - Date.parse(run.created_at) < 5 * 60 * 1000) continue;
      const jr = await fetch(run.jobs_url, { headers: GH_HEADERS(env) });
      const jobs = jr.ok ? (await jr.json()).jobs || [] : [];
      if (!jobs.some((j) => (j.labels || []).includes("pc") && j.status === "queued")) continue;
      const file = String(run.path || "").split("/").pop();
      const inputs = (await env.KV.get(`lastinputs:${file}`, "json")) || {};   // the GitHub API does not return a run's inputs
      await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/runs/${run.id}/cancel`, { method: "POST", headers: GH_HEADERS(env) });
      await env.KV.put("runner:pick", "ubuntu-latest", { expirationTtl: 1800 });   // trust GitHub for the next half hour
      if (file) await startWorkflow(env, file, inputs, "ubuntu-latest");
    }
  } catch (e) { console.log("rescue failed", e && e.message); }
}

async function onNewsTip(env, msg, textOverride) {
  const photo = msg.photo ? msg.photo[msg.photo.length - 1] : null;   // largest size
  const doc = msg.document && (msg.document.mime_type || "").startsWith("image/") ? msg.document : null;
  const req = {
    id: `u${msg.message_id}`,
    text: (textOverride ?? (msg.text || msg.caption || "")).trim(),
    file_id: photo ? photo.file_id : doc ? doc.file_id : null,
    at: Date.now(),
  };
  if (!req.text && !req.file_id) return say(env, msg.chat.id, "ख़बर का text या screenshot भेजें।", msg.message_id);
  // first ask the format; the request goes to GitHub only after your tap (see onTipFormat)
  await env.KV.put(`tip:${req.id}`, JSON.stringify(req), { expirationTtl: DAY * 3 });
  return tg(env, "sendMessage", {
    chat_id: msg.chat.id, reply_to_message_id: msg.message_id, text: "📥 मिल गया! इसे क्या बनाऊँ?",
    reply_markup: { inline_keyboard: [[{ text: "🎬 Reel बनाओ", callback_data: `t:r:${req.id}` },
      { text: "❌ रहने दो", callback_data: `t:x:${req.id}` }]] },   // photo posts are off (owner 2026-12-21)
  });
}

async function onTipFormat(env, cb, fmt, id) {
  const chat = cb.message.chat.id, mid = cb.message.message_id;
  const req = await env.KV.get(`tip:${id}`, "json");
  if (!req) {
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "यह पहले ही चुना जा चुका है" });
    return tg(env, "deleteMessage", { chat_id: chat, message_id: mid });
  }
  await env.KV.delete(`tip:${id}`);
  if (fmt === "x") {
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "ठीक है, छोड़ दिया" });
    return tg(env, "deleteMessage", { chat_id: chat, message_id: mid });
  }
  req.format = fmt === "r" ? "reel" : "photo";
  await env.KV.put(`request:${req.id}`, JSON.stringify(req), { expirationTtl: DAY * 3 });
  const last = Number((await env.KV.get("custom:last")) || 0);
  let started = true;
  if (Date.now() - last > 60 * 1000) {   // taps within a minute share one GitHub run
    started = await startWorkflow(env, "custom.yml");
    if (started) await env.KV.put("custom:last", String(Date.now()), { expirationTtl: 600 });
  }
  const kind = fmt === "r" ? "🎬 Reel" : "🖼️ Post";
  await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `${kind} बनेगी` });
  return tg(env, "editMessageText", { chat_id: chat, message_id: mid, text: started
    ? `⏳ ${kind} बन रही है — ख़बर की जाँच करके ~3-5 मिनट में preview आएगा`
    : `⏳ ${kind} अगले run में बनेगी` });
}

// ---------- messages ----------
async function onMessage(env, msg) {
  // /id: tells anyone their chat id and user id (needed to set up the team group)
  if (/^\/id(@\w+)?$/i.test((msg.text || "").trim())) {
    await env.KV.put(`seen:${msg.chat.id}:${msg.from && msg.from.id}`, JSON.stringify({
      chat: msg.chat.id, type: msg.chat.type, title: msg.chat.title || "", user: msg.from && msg.from.id,
      name: (msg.from && msg.from.first_name) || "", at: Date.now() }), { expirationTtl: 7 * DAY });
    return say(env, msg.chat.id, `chat: ${msg.chat.id}\nyou: ${msg.from && msg.from.id} (${(msg.from && msg.from.first_name) || ""})`, msg.message_id);
  }
  if (String(msg.chat.id) !== String(env.TELEGRAM_CHAT_ID) || !isAllowed(env, msg.from && msg.from.id)) return;
  const chat = msg.chat.id;
  if (KEN_RE.test(msg.text || msg.caption || "")) return onKen(env, msg);   // "Ken, …" (also with a photo)
  if (msg.photo || msg.document) return onNewsTip(env, msg);
  const text = (msg.text || "").trim();
  if (!text) return;
  // in the team group, normal chat between you two is ignored; the bot only reacts to commands, menu buttons,
  // "?question", links, forwarded news, or replies to its own messages
  if (msg.chat.type !== "private" && !text.startsWith("/") && !BTN_ACTION[text] && !text.startsWith("?")
      && !/https?:\/\//.test(text) && !msg.forward_origin && !msg.forward_date
      && !(msg.reply_to_message && msg.reply_to_message.from && msg.reply_to_message.from.is_bot)) return;

  if (text.startsWith("/")) {
    const cmd = text.split(/[\s@]/)[0].toLowerCase();
    const rest = text.slice(text.split(/\s/)[0].length).trim();
    if (cmd === "/ask") return rest ? onQuestion(env, msg, rest, false) : say(env, chat, "/ask के बाद सवाल लिखें");
    if (cmd === "/news") return onNewsTip(env, msg, rest);
    if (cmd === "/fetch") return onFetch(env, chat);
    if (cmd === "/cost") return say(env, chat, await costText(env));
    if (["/next", "/schedule", "/status", "/pending", "/today", "/queue"].includes(cmd)) {
      const s = await snapshot(env);
      if (cmd === "/next") return say(env, chat, nextText(s));
      if (cmd === "/schedule") return say(env, chat, scheduleText(s));
      if (cmd === "/status") return say(env, chat, statusText(s));
      if (cmd === "/queue" || cmd === "/pending") return tg(env, "sendMessage", { chat_id: chat, ...queueView(s) });
      return say(env, chat, s.postedToday.length
        ? `📤 आज ${s.postedToday.length} पोस्ट गईं:\n` + s.postedToday.slice().reverse()
          .map((p) => `${istTime(p.at)} — ${p.headline || p.id}`).join("\n")
        : "आज अभी तक कोई पोस्ट नहीं गई।\n" + nextText(s));
    }
    return tg(env, "sendMessage", { chat_id: chat, text: HELP, reply_markup: MENU });   // /start /menu /help
  }
  const act = BTN_ACTION[text];
  if (act === "fetch") return onFetch(env, chat);
  if (act === "cost") return say(env, chat, await costText(env));
  if (act === "today") return refreshDashboard(env, true);
  if (act === "queue") return tg(env, "sendMessage", { chat_id: chat, ...queueView(await snapshot(env)) });
  if (text.startsWith("?")) return onQuestion(env, msg, text.slice(1).trim(), false);
  return onQuestion(env, msg, text, true);   // question about the bot, or a news tip? Gemini decides
}

function infoPage(path) {
  const privacy = `<h1>Privacy Policy — ख़बर एक नज़र</h1>
<p>Last updated: 8 December 2026</p>
<p>"ख़बर एक नज़र" is a Hindi news page on Facebook, Instagram and YouTube. Its tools ("khabar ek Nazar poster" for
Facebook/Instagram and "Khabar Ek Nazar Uploader" for YouTube) are used only by the page's own administrator to
publish our own news posts and short videos to our own accounts.</p>
<h2>What we collect</h2>
<p>Nothing from the public. The app does not log in visitors, does not read anyone's profile, messages, friends or
comments, and does not use cookies or tracking. It only publishes posts to our own Page.</p>
<h2>Data we store</h2>
<p>Only our own content: post text, images and posting times, kept to run the Page. No personal data of users.</p>
<h2>Sharing</h2>
<p>We do not sell or share any data.</p>
<h2>YouTube (YouTube API Services)</h2>
<p>Our uploader uses YouTube API Services only to upload our own short videos to our own channel and to read the view
counts of those videos for our internal daily report. It is used by one person (the channel owner); no other user
signs in, and no YouTube user data is collected, shared or sold. View counts are kept for at most 30 days.</p>
<p><b>Deletion:</b> we keep no YouTube user data. Our own stored view counts are deleted automatically after 30 days;
to have anything removed sooner, message us on Facebook and we delete it within 7 days. You can revoke our tool's
access at any time (link below).</p>
<p>By using YouTube features you agree to the <a href="https://www.youtube.com/t/terms">YouTube Terms of Service</a>.
See also the <a href="https://policies.google.com/privacy">Google Privacy Policy</a>. Access can be revoked at any time
at <a href="https://security.google.com/settings/security/permissions">Google security settings</a>.</p>
<h2>Instagram</h2>
<p>We publish the same posts to our own Instagram account through Meta's official API; no Instagram user data is read.</p>
<h2>Photos</h2>
<p>Photos are from our own library or freely licensed Wikimedia Commons images, credited in each post.</p>
<h2>Contact</h2>
<p>Message the Page on Facebook: <a href="https://www.facebook.com/1430398736830534">ख़बर एक नज़र</a>.</p>`;
  const deletion = `<h1>Data deletion — ख़बर एक नज़र</h1>
<p>This app stores no personal data about Facebook users; it only publishes posts to our own Page.</p>
<p>If you still want something removed (for example a comment you think we stored), message the Page on Facebook:
<a href="https://www.facebook.com/1430398736830534">ख़बर एक नज़र</a>, and we will delete it within 7 days.</p>
<p>You can also remove the app at any time: Facebook → Settings &amp; privacy → Settings → Business integrations.</p>`;
  const yt = `<svg width="22" height="16" viewBox="0 0 28 20" style="vertical-align:-3px"><rect width="28" height="20" rx="5" fill="#FF0000"/><path d="M11 5.5v9l8-4.5z" fill="#fff"/></svg>`;
  const foot = `<hr style="margin-top:40px"><p style="font-size:14px;color:#666">
<a href="/">Home</a> · <a href="/privacy">Privacy Policy</a> · <a href="/terms">Terms of Service</a> ·
<a href="/data-deletion">Data deletion</a> · <a href="https://www.youtube.com/t/terms">YouTube Terms of Service</a> ·
<a href="https://policies.google.com/privacy">Google Privacy Policy</a></p>`;
  const home = `<div style="display:flex;align-items:center;gap:0;margin-bottom:8px">
<span style="background:#e11d2a;color:#fff;font-weight:800;font-size:30px;padding:6px 14px;border-radius:8px 0 0 8px">ख़बर</span>
<span style="background:#fff;color:#e11d2a;font-weight:800;font-size:30px;padding:6px 14px;border:2px solid #e11d2a;border-radius:0 8px 8px 0">एक नज़र</span></div>
<p style="font-size:18px">देश की ज़रूरी ख़बरें, आसान हिंदी में — Khabar Ek Nazar is a small independent Hindi news page.</p>
<h2>Follow us</h2>
<p>${yt} <b>YouTube</b>: <a href="https://www.youtube.com/@khabareknazar.n">ख़बर एक नज़र - Khabar Ek Nazar (@khabareknazar.n)</a> — short Hindi news videos (Shorts)</p>
<p>📘 <b>Facebook</b>: <a href="https://www.facebook.com/1430398736830534">ख़बर एक नज़र</a></p>
<p>📸 <b>Instagram</b>: <a href="https://www.instagram.com/khabareknazar.n">@khabareknazar.n</a></p>
<h2>About our tools</h2>
<p>We publish only our own content to our own accounts using official APIs. Our YouTube uploader ("Khabar Ek Nazar
Uploader") uses YouTube API Services to upload our own Shorts; it is used only by the channel owner. Read how we handle
data in our <a href="/privacy"><b>Privacy Policy</b></a>.</p>`;
  const terms = `<h1>Terms of Service — ख़बर एक नज़र</h1>
<p>Last updated: 8 December 2026</p>
<p>These terms apply to the "ख़बर एक नज़र" (Khabar Ek Nazar) news page and its internal publishing tools.</p>
<h2>1. Our content</h2>
<p>We publish short Hindi news summaries, images and short videos on our own Facebook Page, Instagram account and
YouTube channel. News is summarised from trusted publishers (credited in each post) and checked before publishing.
Content is for general information only and is not professional, legal or financial advice.</p>
<h2>2. Our tools</h2>
<p>Our publishing tools ("khabar ek Nazar poster" and "Khabar Ek Nazar Uploader") are private and used only by the
page owner. They are not offered to the public, and no other person can sign in to them.</p>
<h2>3. YouTube</h2>
<p>Our uploader uses YouTube API Services. By watching or interacting with our YouTube content you agree to the
<a href="https://www.youtube.com/t/terms">YouTube Terms of Service</a>; Google's handling of data is described in the
<a href="https://policies.google.com/privacy">Google Privacy Policy</a>.</p>
<h2>4. Images and music</h2>
<p>Photos are from our own library or freely licensed Wikimedia Commons images (credited); music is royalty-free
(Mixkit license).</p>
<h2>5. Corrections and contact</h2>
<p>If something we published is wrong, message us on <a href="https://www.facebook.com/1430398736830534">Facebook</a>
and we will correct or remove it.</p>
<h2>6. Privacy</h2>
<p>See our <a href="/privacy">Privacy Policy</a>.</p>`;
  const body = (path === "/" ? home : path === "/terms" ? terms : path === "/privacy" ? privacy : deletion) + foot;
  return new Response(`<!doctype html><html lang="hi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>ख़बर एक नज़र</title>
<style>body{font-family:system-ui,sans-serif;max-width:720px;margin:40px auto;padding:0 16px;line-height:1.6;color:#222}</style>
</head><body>${body}</body></html>`, { headers: { "content-type": "text/html; charset=utf-8" } });
}

function json(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "content-type": "application/json" } });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/telegram" && request.method === "POST") {
      if (request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.TG_WEBHOOK_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const update = await request.json();
      try {
        if (update.callback_query) await onCallback(env, update.callback_query);
        else if (update.message) await onMessage(env, update.message);
      } catch (e) {
        console.log("update failed", e && e.stack);   // reply 200 anyway so Telegram doesn't resend forever
      }
      return new Response("ok");
    }

    if (url.pathname.startsWith("/api/")) {
      if (request.headers.get("Authorization") !== `Bearer ${env.API_SECRET}`) return json({ error: "unauthorized" }, 401);
      if (url.pathname === "/api/decisions" && request.method === "GET") {
        const d = await decisionMap(env);
        if (url.searchParams.get("full")) {
          const posted = {};
          for (const k of await listAll(env, "posted:")) posted[k.name.slice(7)] = k.metadata?.status || "posted";
          return json({ decisions: d, posted });
        }
        return json(Object.fromEntries(Object.entries(d).map(([k, v]) => [k, v.decision])));
      }
      if (url.pathname === "/api/posted" && request.method === "POST") {
        const { id, headline, status, fb } = await request.json();   // status: posted | failed | expired; fb=false: Instagram only
        await env.KV.delete(`decision:${id}`);
        await env.KV.put(`posted:${id}`, "1", {
          expirationTtl: DAY * 30,
          metadata: { at: Date.now(), headline: (headline || "").slice(0, 150), status: status || "posted", ...(fb === false ? { fb: false } : {}) },
        });
        await refreshDashboard(env);
        return json({ ok: true });
      }
      if (url.pathname === "/api/factdecs" && request.method === "GET") {
        const keys = await listAll(env, "factdec:");
        return json({ ids: keys.map((k) => k.name.slice(8)) });
      }
      if (url.pathname === "/api/factdone" && request.method === "POST") {
        const { ids } = await request.json();
        await Promise.all((ids || []).map((id) => env.KV.delete(`factdec:${id}`)));
        return json({ ok: true });
      }
      if (url.pathname === "/api/note" && request.method === "POST") {   // owner 2026-12-21: info notes live in the dashboard
        const { text } = await request.json();
        const key = `notes:${istDay()}`;
        const notes = (await env.KV.get(key, "json")) || [];
        notes.push(`${istTime(Date.now())} ${String(text || "").slice(0, 90)}`);
        await env.KV.put(key, JSON.stringify(notes.slice(-12)), { expirationTtl: DAY * 3 });
        await refreshDashboard(env);
        return json({ ok: true });
      }
      if (url.pathname === "/api/dashboard" && request.method === "POST") {
        await refreshDashboard(env, !!(await request.json().catch(() => ({}))).repost);
        return json({ ok: true });
      }
      if (url.pathname === "/api/requests" && request.method === "GET") {
        const out = [];
        for (const k of await listAll(env, "request:")) {
          const v = await env.KV.get(k.name, "json");   // a just-deleted key can still be listed for a while
          if (v) out.push(v);
        }
        return json(out);
      }
      if (url.pathname === "/api/request_done" && request.method === "POST") {
        const { id } = await request.json();
        await env.KV.delete(`request:${id}`);
        return json({ ok: true });
      }
      if (url.pathname === "/api/usage" && request.method === "POST") {
        const { day, totals, posted_by_day } = await request.json();
        if (day && totals) await env.KV.put(`usage:py:${day}`, JSON.stringify(totals), { expirationTtl: DAY * 400 });
        if (posted_by_day) await env.KV.put("stat:posted_by_day", JSON.stringify(posted_by_day));
        return json({ ok: true });
      }
      if (url.pathname === "/api/insights" && request.method === "POST") {   // the latest report, for Ken
        const { text } = await request.json();
        await env.KV.put("insights:latest", String(text || "").slice(0, 3500), { expirationTtl: DAY * 10 });
        return json({ ok: true });
      }
      if (url.pathname === "/api/ads" && request.method === "GET") {   // reels marked as ads (left out of reports)
        const keys = await listAll(env, "ad:");
        return json({ ids: keys.map((k) => k.name.slice(3)) });
      }
      if (url.pathname === "/api/kenctx" && request.method === "POST") {   // which story a preview is (for Ken)
        const { msg, ctx } = await request.json();
        if (ctx && ctx.id) {
          await env.KV.put(`kenctx:${ctx.id}`, JSON.stringify(ctx), { expirationTtl: DAY * 5 });
          if (msg) await env.KV.put(`kenmsg:${msg}`, String(ctx.id), { expirationTtl: DAY * 5 });
        }
        return json({ ok: true });
      }
      if (url.pathname === "/api/queued" && request.method === "POST") {
        const { id, headline, category, created, score } = await request.json();
        await env.KV.put(`item:${id}`, "1", {
          expirationTtl: DAY * 14,
          metadata: { headline: (headline || "").slice(0, 150), category: category || "", created: created || Date.now(),
            score: score || 10 },
        });
        return json({ ok: true });
      }
    }
    // public pages Meta requires before the app can go Live (Privacy Policy + data deletion instructions)
    if (["/", "/privacy", "/terms", "/data-deletion"].includes(url.pathname)) return infoPage(url.pathname);
    return new Response("Not found", { status: 404 });
  },

  // the clock (wrangler.toml [triggers]): start whichever GitHub job is due at this IST time
  async scheduled(event, env, ctx) {
    // cron fires at :00/:30 UTC (= :30/:00 IST); round to the nearest half hour in case it is a few seconds off
    const half = 30 * 60 * 1000;
    const t = istTime(Math.round(event.scheduledTime / half) * half);   // "HH:MM" IST
    const jobs = [];
    const isPost = ALL_SLOTS.includes(t), isNews = NEWS_SLOTS.includes(t);   // Instagram-only slots run the post job too
    if (isPost && isNews) jobs.push(startWorkflow(env, "generate.yml", { post: "slot" }));   // one run does both
    else {
      // An Instagram-only slot with nothing approved has nothing to post: don't start a job for it (saves GitHub
      // Actions minutes). Its Story / leftover work is done by the next half-hourly news run ("catch-up").
      let skip = false;   // owner 2026-12-28: Instagram-only slots always run — the bot makes its own Bollywood/sports reel
      if (isPost && !skip) jobs.push(startWorkflow(env, "post.yml", { mode: "slot" }));
      if (isNews) jobs.push(startWorkflow(env, "generate.yml"));
    }
    if (t === "22:00") jobs.push(startWorkflow(env, "post.yml", { mode: "summary" }));
    if (t === "09:00") jobs.push(startWorkflow(env, "post.yml", { mode: "insights" }));   // owner 2026-12-28: numbers + reports
    // safety net: a news tip still waiting 10+ minutes (its instant start failed)
    const waiting = await env.KV.list({ prefix: "request:" });
    if (waiting.keys.length) {
      const reqs = await Promise.all(waiting.keys.map((k) => env.KV.get(k.name, "json")));
      if (reqs.some((r) => r && Date.now() - r.at > 10 * 60 * 1000)) jobs.push(startWorkflow(env, "custom.yml"));
    }
    jobs.push(rescueStuckRuns(env));
    ctx.waitUntil(Promise.all(jobs));
  },
};
