// Khabar Ek Nazar — Cloudflare Worker
//
// 1. Telegram webhook: your ✅/❌ taps are saved instantly (KV) and the button updates within a second.
//    Commands: /status  /help
// 2. API for the GitHub post job (needs API_SECRET):
//      GET  /api/decisions         -> {"<id>": "approved" | "rejected", ...}  (not yet posted)
//      POST /api/posted  {"id"}     -> marks an item as posted (removed from decisions)
//      POST /api/queued  {"id","headline"} -> remembers headline for /status
//
// Secrets (wrangler secret put): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, API_SECRET, TG_WEBHOOK_SECRET
// KV binding: KV

const LABEL = { approved: "✅ Approved — will post at next slot", rejected: "❌ Rejected" };

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json();
}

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
  await env.KV.put(`decision:${id}`, JSON.stringify({ decision, at: Date.now() }), { expirationTtl: 60 * 60 * 24 * 14 });
  await Promise.all([
    tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: LABEL[decision] }),
    tg(env, "editMessageReplyMarkup", {
      chat_id: cb.message.chat.id, message_id: cb.message.message_id, reply_markup: keyboard(id, decision),
    }),
  ]);
}

async function decisions(env) {
  const out = {};
  let cursor;
  do {
    const page = await env.KV.list({ prefix: "decision:", cursor });
    for (const k of page.keys) {
      const v = JSON.parse((await env.KV.get(k.name)) || "{}");
      out[k.name.slice(9)] = v.decision;
    }
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  return out;
}

async function onMessage(env, msg) {
  if (String(msg.chat.id) !== String(env.TELEGRAM_CHAT_ID)) return;
  const text = (msg.text || "").trim();
  if (text.startsWith("/status")) {
    const d = await decisions(env);
    const approved = Object.entries(d).filter(([, v]) => v === "approved").map(([k]) => k);
    const lines = await Promise.all(approved.slice(0, 10).map(async (id) => `• ${(await env.KV.get(`headline:${id}`)) || id}`));
    const reply = approved.length
      ? `✅ ${approved.length} approved, waiting to post:\n${lines.join("\n")}`
      : "No approved posts waiting. Approve some previews ✅";
    return tg(env, "sendMessage", { chat_id: msg.chat.id, text: reply });
  }
  return tg(env, "sendMessage", {
    chat_id: msg.chat.id,
    text: "Tap ✅ / ❌ under each preview. Your choice is saved instantly.\n/status — approved posts waiting",
  });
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
      if (update.callback_query) await onCallback(env, update.callback_query);
      else if (update.message) await onMessage(env, update.message);
      return new Response("ok");
    }

    if (url.pathname.startsWith("/api/")) {
      if (request.headers.get("Authorization") !== `Bearer ${env.API_SECRET}`) return json({ error: "unauthorized" }, 401);
      if (url.pathname === "/api/decisions" && request.method === "GET") return json(await decisions(env));
      if (url.pathname === "/api/posted" && request.method === "POST") {
        const { id } = await request.json();
        await env.KV.delete(`decision:${id}`);
        await env.KV.put(`posted:${id}`, "1", { expirationTtl: 60 * 60 * 24 * 30 });
        return json({ ok: true });
      }
      if (url.pathname === "/api/queued" && request.method === "POST") {
        const { id, headline } = await request.json();
        await env.KV.put(`headline:${id}`, headline || "", { expirationTtl: 60 * 60 * 24 * 14 });
        return json({ ok: true });
      }
    }
    return new Response("Khabar Ek Nazar bot", { status: 200 });
  },
};
