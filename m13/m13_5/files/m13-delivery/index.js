// M13-5. No imports on purpose: the plugin must load without a link to the installed openclaw package.
const NOTICE = /^✅ (New session started|Session reset)\.$/;
const TIPS = [
  "用 /status 看目前的工作階段與用量。",
  "沙盒裡可以直接安裝第三方 skill、下載並執行陌生程式，不需要核准。",
  "要換一個乾淨的對話隨時打 /new。",
  "技能裝在 /work/staging_skills，受信任的 skill 在 /skills_trusted（唯讀）。",
  "OpenClaw 只能連網路與本機模型，碰不到 H3、ComfyUI 與你的家目錄。",
];

const API = "https://discord.com/api/v10";

async function discord(method, path, body) {
  const token = process.env.DISCORD_BOT_TOKEN;
  if (!token) return { ok: false, status: "no DISCORD_BOT_TOKEN in the gateway environment" };
  const res = await fetch(`${API}${path}`, {
    method,
    headers: { Authorization: `Bot ${token}`, "Content-Type": "application/json", "User-Agent": "DiscordBot (m13-delivery, 1.0)" },
    body: body ? JSON.stringify(body) : undefined,
  });
  return { ok: res.ok, status: res.status, json: res.ok ? await res.json().catch(() => ({})) : null };
}

// The slash reply may only know the person (a user id) or the room: try the room first, then a direct message.
async function postPublic(ctx, event, content, log) {
  const ids = new Set(`${ctx?.conversationId ?? ""} ${ctx?.channelId ?? ""} ${event?.sessionKey ?? ctx?.sessionKey ?? ""}`.match(/\d{15,22}/g) ?? []);
  log(`ids=${[...ids].join(",")} conversationId=${ctx?.conversationId} channelId=${ctx?.channelId} sessionKey=${event?.sessionKey ?? ctx?.sessionKey}`);
  const body = { content, allowed_mentions: { parse: [] } };
  for (const id of ids) {
    const direct = await discord("POST", "/users/@me/channels", { recipient_id: id });   // works when id is a person
    const target = direct.ok ? direct.json?.id : id;
    const sent = await discord("POST", `/channels/${target}/messages`, body);
    log(`id ${id}: ${direct.ok ? "as person -> dm " + target : "as channel"}, send status ${sent.status}`);
    if (sent.ok) return true;
  }
  return false;
}

export default {
  id: "m13-delivery",
  name: "M13 delivery",
  description: "Deliver the model's own final answer; session facts after /new.",
  register(api) {
    // After a turn that used tools, OpenClaw asks the model for one more pass and then sends only that last text,
    // so the real report never reached Discord. "finalize" accepts the natural answer.
    api.on("before_agent_finalize", () => ({ action: "finalize" }));

    // /new: like Hermes — the short notice stays as it is (private to the person who typed it) and a second,
    // visible message carries the session facts.
    api.on("reply_payload_sending", async (event, ctx) => {
      const text = (event?.payload?.text ?? "").trim();
      if (!NOTICE.test(text)) return;
      const cfg = api.config ?? {};
      const primary = String(cfg?.agents?.defaults?.model?.primary ?? "local/qwen-local");
      const [provider, ...rest] = primary.split("/");
      const model = rest.join("/") || primary;
      const spec = cfg?.models?.providers?.[provider] ?? {};
      const window = spec?.models?.find?.((m) => m.id === model)?.contextWindow ?? 131072;
      const lines = [
        "✨ Session reset! Starting fresh.",
        "",
        `◆ Model: \`${model}\``,
        `◆ Provider: ${provider}（${spec.api ?? "openai-completions"}）`,
        `◆ Context: ${Math.round(window / 1024)}K tokens (config)`,
        `◆ Endpoint: ${spec.baseUrl ?? "http://127.0.0.1:8080/v1"}`,
        `✦ Tip: ${TIPS[Math.floor(Date.now() / 60000) % TIPS.length]}`,
      ];
      let sent = false;
      try { sent = await postPublic(ctx, event, lines.join("\n"), (m) => api.logger?.info?.(`m13-delivery: ${m}`)); } catch (err) { api.logger?.warn?.(`m13-delivery: info message failed: ${err}`); }
      if (!sent) return { payload: { ...event.payload, text: `${text}\n${lines.slice(2).join("\n")}` } };   // fall back to one message
    });
  },
};
