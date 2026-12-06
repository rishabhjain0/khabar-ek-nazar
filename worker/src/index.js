// Khabar Ek Nazar — Cloudflare Worker
//
// 1. Telegram webhook
//    - ✅/❌ taps are saved instantly (KV) and the button updates within a second
//    - screenshot / news text -> saved as a tip, GitHub "custom" workflow started
//    - questions ("कल कितनी पोस्ट गईं?", "next post kab hai?") -> answered by Gemini from the bot's own data
//    - commands: /next /schedule /status /pending /today /ask /news /help
// 2. API for the GitHub jobs (Authorization: Bearer API_SECRET):
//      GET  /api/decisions                -> {"<id>": "approved" | "rejected", ...}  (not yet posted)
//      POST /api/posted  {"id","headline"} -> marks an item as posted
//      POST /api/queued  {"id","headline","category","created"} -> remembers a preview for /pending, /next
//      GET  /api/requests, POST /api/request_done {"id"} -> news tips
//
// Secrets (wrangler secret put): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, API_SECRET, TG_WEBHOOK_SECRET,
//   GH_TOKEN (Actions write on this repo), GH_REPO (owner/name), GEMINI_API_KEY (optional: questions)
// KV binding: KV.  Keys: item:<id>, decision:<id>, posted:<id>, request:<id> (data kept in KV metadata)

const LABEL = { approved: "✅ Approved — will post at next slot", rejected: "❌ Rejected" };
const DAY = 60 * 60 * 24;
const IST_MS = 5.5 * 3600 * 1000;
// keep in sync with .github/workflows/post.yml and generate.yml
const POST_SLOTS = ["08:00", "09:30", "11:00", "12:30", "14:00", "15:30", "17:00", "18:30", "20:00", "21:30"];
const NEWS_SLOTS = ["07:00", "12:00", "17:00"];
const DELAY_NOTE = "(GitHub कभी-कभी 5–20 मिनट देर से चलाता है)";

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json();
}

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
  const posted = postedKeys.map((k) => ({ id: k.name.slice(7), ...(k.metadata || {}) }))
    .filter((p) => p.at).sort((a, b) => b.at - a.at);
  const postedIds = new Set(postedKeys.map((k) => k.name.slice(7)));
  // older previews (before this version) only have headline:<id>
  const headline = async (id) => items[id]?.headline || (await env.KV.get(`headline:${id}`)) || id;
  const byCreated = (a, b) => a.created - b.created;

  const approved = await Promise.all(Object.keys(dec)
    .filter((id) => dec[id].decision === "approved" && !postedIds.has(id))
    .map(async (id) => ({ id, headline: await headline(id), created: items[id]?.created || dec[id].at || 0 })));
  approved.sort(byCreated);
  const pending = Object.keys(items).filter((id) => !dec[id] && !postedIds.has(id))
    .map((id) => ({ id, headline: items[id].headline, created: items[id].created || 0 })).sort(byCreated);
  const rejected = Object.keys(dec).filter((id) => dec[id].decision === "rejected" && items[id])
    .map((id) => ({ id, headline: items[id].headline, at: dec[id].at || 0 })).sort((a, b) => b.at - a.at);
  const today = istDay();
  const weekAgo = Date.now() - 7 * DAY * 1000;
  return {
    approved, pending, rejected, posted,
    postedToday: posted.filter((p) => istDay(p.at) === today),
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
  const lines = [`⏰ अगली पोस्ट: ${nextSlot(POST_SLOTS)} ${DELAY_NOTE}`];
  if (s.approved.length) {
    lines.push(`📰 जाएगी: ${s.approved[0].headline}`);
    if (s.approved.length > 1) lines.push(`(उसके बाद ${s.approved.length - 1} और लाइन में)`);
  } else {
    lines.push("⚠️ कोई approved पोस्ट नहीं — यह slot खाली जाएगा। Preview पर ✅ दबाएँ।");
  }
  lines.push(`🆕 अगली नई ख़बरें (4 previews): ${nextSlot(NEWS_SLOTS)}`);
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
    "📤 Facebook पोस्ट (हर slot में 1 approved पोस्ट):",
    POST_SLOTS.map((x) => `${mark(x, nextP)} ${x}`).join("   "),
    "",
    "🆕 नई ख़बरें — 4 previews आपके पास:",
    NEWS_SLOTS.map((x) => `${mark(x, nextN)} ${x}`).join("   "),
    "",
    "📨 आपकी भेजी ख़बर: तुरंत (~3–5 मिनट), backup हर 2 घंटे",
    "",
    `आज: ${s.postedToday.length} पोस्ट गईं · ${s.approved.length} approved लाइन में · ${s.pending.length} आपके फ़ैसले का इंतज़ार`,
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
  if (s.approved.length) lines.push("", "लाइन में (इसी क्रम में जाएँगी):", numbered(s.approved));
  return lines.join("\n");
}

const HELP = [
  "🤖 ख़बर एक नज़र bot",
  "",
  "• Preview के नीचे ✅ / ❌ दबाएँ — तुरंत save होता है",
  "• कोई भी ख़बर text या screenshot में भेजें — मैं जाँच कर पोस्ट बनाऊँगा",
  "• कुछ भी पूछें, जैसे: \"अगली पोस्ट कब है?\" \"आज कितनी पोस्ट गईं?\"",
  "",
  "/next — अगली पोस्ट कब और कौन-सी",
  "/schedule — पूरा दिन का schedule",
  "/status — गिनती + approved लाइन",
  "/pending — जिन पर आपने ✅/❌ नहीं दबाया",
  "/today — आज पोस्ट हुई ख़बरें",
  "/ask <सवाल> — ज़रूर सवाल समझा जाए",
  "/news <ख़बर> — ज़रूर ख़बर समझी जाए",
].join("\n");

// ---------- Gemini: is it a question or a news tip? answer questions ----------
const ASK_PROMPT = `You are the assistant inside the Telegram bot of "ख़बर एक नज़र", an automated Hindi news Facebook page.
Only the page owner talks to you. Their message:
"""{q}"""

{mode}

How the system works: 3 times a day (07:00, 12:00, 17:00 IST) it fetches Hindi news from trusted publishers, skips
politics/crime/religion/war/controversy, writes 4 posts with Gemini (headline + description + photo from its own
library) and sends previews here. The owner taps ✅/❌. 10 times a day (post slots) the OLDEST approved post goes to
Facebook; if none is approved the slot is skipped. News the owner sends (text/screenshot) is fact-checked and turned
into a preview with a verdict (confirmed / possible / likely false); it is never rejected. GitHub may start jobs
5-20 minutes late. Commands: /next /schedule /status /pending /today.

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
    posted_last_7_days: s.postedWeek,
    owner_tips_being_processed: s.tipsWaiting,
  };
  const prompt = ASK_PROMPT.replace("{q}", q).replace("{mode}", decide ? MODE_DECIDE : MODE_QUESTION)
    .replace("{data}", JSON.stringify(data, null, 1));
  const model = env.GEMINI_MODEL || "gemini-flash-lite-latest";
  const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${env.GEMINI_API_KEY}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      contents: [{ parts: [{ text: prompt }] }],
      generationConfig: { temperature: 0.2, responseMimeType: "application/json" },
    }),
    signal: AbortSignal.timeout(25000),
  });
  if (!r.ok) throw new Error(`Gemini ${r.status}`);
  const j = await r.json();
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

// ---------- approvals ----------
function keyboard(id, decision) {
  // after a decision, show the result plus a way to change your mind
  const flip = decision === "approved"
    ? { text: "↩️ Change to ❌", callback_data: `r:${id}` }
    : { text: "↩️ Change to ✅", callback_data: `a:${id}` };
  return { inline_keyboard: [[{ text: LABEL[decision], callback_data: "x" }], [flip]] };
}

async function onCallback(env, cb) {
  if (String(cb.from.id) !== String(env.TELEGRAM_CHAT_ID)) {
    return tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Not allowed" });
  }
  const [action, id] = (cb.data || "").split(":");
  if (!id || !["a", "r"].includes(action)) {
    return tg(env, "answerCallbackQuery", { callback_query_id: cb.id });
  }
  if (await env.KV.get(`posted:${id}`)) {
    return tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Already posted on Facebook" });
  }
  const decision = action === "a" ? "approved" : "rejected";
  const meta = { decision, at: Date.now() };
  await env.KV.put(`decision:${id}`, JSON.stringify(meta), { expirationTtl: DAY * 14, metadata: meta });
  await Promise.all([
    tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: LABEL[decision] }),
    tg(env, "editMessageReplyMarkup", {
      chat_id: cb.message.chat.id, message_id: cb.message.message_id, reply_markup: keyboard(id, decision),
    }),
  ]);
}

// ---------- news tips ----------
async function startCustomJob(env) {
  // start the GitHub "custom" workflow immediately
  const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/workflows/custom.yml/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`, Accept: "application/vnd.github+json",
      "User-Agent": "khabar-ek-nazar-bot", "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref: "main" }),
  });
  return r.status === 204;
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
  await env.KV.put(`request:${req.id}`, JSON.stringify(req), { expirationTtl: DAY * 3 });
  const started = await startCustomJob(env);
  return say(env, msg.chat.id, started
    ? "📥 मिल गया! ख़बर की जाँच करके पोस्ट तैयार कर रहा हूँ (~3-5 मिनट)।"
    : "📥 मिल गया! अगले scheduled run में पोस्ट तैयार होगी।", msg.message_id);
}

// ---------- messages ----------
async function onMessage(env, msg) {
  if (String(msg.chat.id) !== String(env.TELEGRAM_CHAT_ID)) return;
  const chat = msg.chat.id;
  if (msg.photo || msg.document) return onNewsTip(env, msg);
  const text = (msg.text || "").trim();
  if (!text) return;

  if (text.startsWith("/")) {
    const cmd = text.split(/[\s@]/)[0].toLowerCase();
    const rest = text.slice(text.split(/\s/)[0].length).trim();
    if (cmd === "/ask") return rest ? onQuestion(env, msg, rest, false) : say(env, chat, "/ask के बाद सवाल लिखें");
    if (cmd === "/news") return onNewsTip(env, msg, rest);
    if (["/next", "/schedule", "/status", "/pending", "/today"].includes(cmd)) {
      const s = await snapshot(env);
      if (cmd === "/next") return say(env, chat, nextText(s));
      if (cmd === "/schedule") return say(env, chat, scheduleText(s));
      if (cmd === "/status") return say(env, chat, statusText(s));
      if (cmd === "/pending") {
        return say(env, chat, s.pending.length
          ? `⏳ ${s.pending.length} previews पर आपका ✅/❌ बाकी:\n${numbered(s.pending, 15)}\n\n(ऊपर chat में preview ढूँढकर दबाएँ)`
          : "✅ सब previews पर फ़ैसला हो चुका है।");
      }
      return say(env, chat, s.postedToday.length
        ? `📤 आज ${s.postedToday.length} पोस्ट गईं:\n` + s.postedToday.slice().reverse()
          .map((p) => `${istTime(p.at)} — ${p.headline || p.id}`).join("\n")
        : "आज अभी तक कोई पोस्ट नहीं गई।\n" + nextText(s));
    }
    return say(env, chat, HELP);
  }
  if (text.startsWith("?")) return onQuestion(env, msg, text.slice(1).trim(), false);
  return onQuestion(env, msg, text, true);   // question about the bot, or a news tip? Gemini decides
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
        return json(Object.fromEntries(Object.entries(d).map(([k, v]) => [k, v.decision])));
      }
      if (url.pathname === "/api/posted" && request.method === "POST") {
        const { id, headline } = await request.json();
        await env.KV.delete(`decision:${id}`);
        await env.KV.put(`posted:${id}`, "1", {
          expirationTtl: DAY * 30, metadata: { at: Date.now(), headline: (headline || "").slice(0, 150) },
        });
        return json({ ok: true });
      }
      if (url.pathname === "/api/requests" && request.method === "GET") {
        const out = [];
        for (const k of await listAll(env, "request:")) out.push(JSON.parse(await env.KV.get(k.name)));
        return json(out);
      }
      if (url.pathname === "/api/request_done" && request.method === "POST") {
        const { id } = await request.json();
        await env.KV.delete(`request:${id}`);
        return json({ ok: true });
      }
      if (url.pathname === "/api/queued" && request.method === "POST") {
        const { id, headline, category, created } = await request.json();
        await env.KV.put(`item:${id}`, "1", {
          expirationTtl: DAY * 14,
          metadata: { headline: (headline || "").slice(0, 150), category: category || "", created: created || Date.now() },
        });
        return json({ ok: true });
      }
    }
    return new Response("Khabar Ek Nazar bot", { status: 200 });
  },
};
