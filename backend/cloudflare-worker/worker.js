/**
 * 学术快报 v2.0 · 模式 A 云端订阅与定时触发服务（Cloudflare Workers + KV，零外部依赖）
 *
 * 提供的全部接口：
 *   POST /api/subscribe            -> 用户自助订阅（校验邮箱 + 存储偏好与最多5本自定义期刊 ISSN）
 *   POST /api/unsubscribe          -> 网页端输入邮箱一键退订
 *   GET  /api/unsubscribe?token=.. -> 邮件底部专属链接一键退订（直接渲染温润中文确认页）
 *   GET  /api/internal/subscribers -> 仅限 GitHub Actions 凭 Bearer ADMIN_API_TOKEN 拉取：
 *                                     返回全部启用订阅者 + 去重合并后的自定义期刊池（模式 A）
 *   scheduled() Cron Trigger       -> 每天北京时间 08:00 (UTC 00:00) 精准调用 GitHub workflow_dispatch，
 *                                     彻底解决 GitHub Actions 原生 schedule 偶发丢单问题！
 *
 * 绑定要求（wrangler.toml / Cloudflare 控制台）：
 *   KV Namespace: SUBSCRIBERS_KV
 *   Secrets:
 *     ADMIN_API_TOKEN  -> 与 GitHub Secret SUBSCRIBER_API_TOKEN 一致的随机长密钥
 *     GITHUB_PAT       -> 具备 actions:write 权限的 GitHub Fine-Grained Token（仅用于每日 08:00 触发工作流）
 *   Vars:
 *     GITHUB_REPO      -> "mileshan13/academic-newspaper"
 *     GITHUB_WORKFLOW  -> "daily_briefing.yml"
 *     ALLOWED_ORIGIN   -> "*"（或你的站点域名如 "https://mileshan13.github.io"）
 */

const EMAIL_RE = /^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$/;
const ISSN_RE = /^\d{4}-\d{3}[\dXx]$/;
const VALID_PREFS = new Set(["all", "econ_fin", "mgmt", "cn_top"]);

function corsHeaders(env) {
  return {
    "Access-Control-Allow-Origin": env.ALLOWED_ORIGIN || "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
  };
}

function jsonResp(data, status, env) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...corsHeaders(env) },
  });
}

function htmlResp(body, status = 200) {
  return new Response(body, {
    status,
    headers: { "Content-Type": "text/html; charset=utf-8" },
  });
}

async function makeUnsubToken(email, secret) {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode(secret || "academic-newspaper-default-salt"),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode(email.toLowerCase()));
  return Array.from(new Uint8Array(sig))
    .slice(0, 16)
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function sanitizeCustomJournals(rawList) {
  if (!Array.isArray(rawList)) return [];
  const out = [];
  const seen = new Set();
  for (const item of rawList.slice(0, 5)) {
    if (!item || typeof item !== "object") continue;
    const name = String(item.name || "").trim().slice(0, 100);
    const issn = String(item.issn || "").trim().toUpperCase();
    if (!name) continue;
    const validIssn = ISSN_RE.test(issn) ? issn : "";
    const key = validIssn || name.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ name, issn: validIssn });
  }
  return out;
}

async function handleSubscribe(request, env) {
  // 轻量 IP 频率保护：每 IP 每分钟最多 15 次
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const rlKey = `rl:${ip}:${Math.floor(Date.now() / 60000)}`;
  const hits = Number((await env.SUBSCRIBERS_KV.get(rlKey)) || "0");
  if (hits >= 15) {
    return jsonResp({ ok: false, message: "操作过于频繁，请 1 分钟后再试。" }, 429, env);
  }
  await env.SUBSCRIBERS_KV.put(rlKey, String(hits + 1), { expirationTtl: 120 });

  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, message: "请求格式有误。" }, 400, env);
  }

  const email = String(body.email || "").trim().toLowerCase();
  if (!EMAIL_RE.test(email) || email.length > 160) {
    return jsonResp({ ok: false, message: "邮箱格式不正确，请检查是否包含 @ 与正确后缀。" }, 400, env);
  }

  const preference = VALID_PREFS.has(body.preference) ? body.preference : "all";
  const custom_journals = sanitizeCustomJournals(body.custom_journals);
  const token = await makeUnsubToken(email, env.ADMIN_API_TOKEN);
  const nowIso = new Date().toISOString();

  const existingRaw = await env.SUBSCRIBERS_KV.get(`sub:${email}`);
  const existing = existingRaw ? JSON.parse(existingRaw) : null;

  const record = {
    email,
    preference,
    custom_journals,
    enabled: true,
    token,
    created_at: existing?.created_at || nowIso,
    updated_at: nowIso,
  };

  await env.SUBSCRIBERS_KV.put(`sub:${email}`, JSON.stringify(record));
  await env.SUBSCRIBERS_KV.put(`tok:${token}`, email);

  return jsonResp(
    {
      ok: true,
      message: "订阅成功！明早 08:00 起将准时送达您的邮箱。",
      email,
      preference,
      custom_journals,
    },
    200,
    env
  );
}

async function handleUnsubscribePost(request, env) {
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, message: "请求格式有误。" }, 400, env);
  }
  const email = String(body.email || "").trim().toLowerCase();
  if (!EMAIL_RE.test(email)) {
    return jsonResp({ ok: false, message: "请输入正确的邮箱地址。" }, 400, env);
  }
  const raw = await env.SUBSCRIBERS_KV.get(`sub:${email}`);
  if (raw) {
    const rec = JSON.parse(raw);
    rec.enabled = false;
    rec.updated_at = new Date().toISOString();
    await env.SUBSCRIBERS_KV.put(`sub:${email}`, JSON.stringify(rec));
  }
  return jsonResp({ ok: true, message: `已取消 ${email} 的订阅，明日起不再发送。` }, 200, env);
}

async function handleUnsubscribeGet(url, env) {
  const token = (url.searchParams.get("token") || "").trim();
  let email = "";
  if (token) {
    email = (await env.SUBSCRIBERS_KV.get(`tok:${token}`)) || "";
    if (email) {
      const raw = await env.SUBSCRIBERS_KV.get(`sub:${email}`);
      if (raw) {
        const rec = JSON.parse(raw);
        rec.enabled = false;
        rec.updated_at = new Date().toISOString();
        await env.SUBSCRIBERS_KV.put(`sub:${email}`, JSON.stringify(rec));
      }
    }
  }
  const msg = email
    ? `已为您取消 <strong>${email}</strong> 的《学术快报》每日推送，明日起不再打扰。随时欢迎再次订阅！`
    : "该退订链接无效或已退订，无需重复操作。";
  return htmlResp(`<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>退订确认 · 学术快报</title></head>
<body style="background:#efe7d2;color:#231b12;font-family:'Songti SC','PingFang SC',serif;padding:40px 16px;text-align:center;">
  <div style="max-width:460px;margin:0 auto;background:#f8f3e4;border:2px solid #493b29;padding:28px 24px;">
    <div style="color:#a82b22;font-size:13px;letter-spacing:0.15em;margin-bottom:8px;">学术快报 · 退订回执</div>
    <h2 style="margin:0 0 12px;font-size:22px;">退订已生效</h2>
    <p style="font-size:14.5px;line-height:1.8;color:#4c3e2c;">${msg}</p>
    <p style="margin-top:20px;"><a href="https://mileshan13.github.io/academic-newspaper/" style="color:#a82b22;text-decoration:none;border-bottom:1px solid #a82b22;">返回《学术快报》首页</a></p>
  </div>
</body></html>`);
}

async function handleInternalSubscribers(request, env) {
  const auth = request.headers.get("Authorization") || "";
  if (!env.ADMIN_API_TOKEN || auth !== `Bearer ${env.ADMIN_API_TOKEN}`) {
    return jsonResp({ ok: false, message: "Unauthorized" }, 401, env);
  }

  const subscribers = [];
  const customPoolMap = new Map();
  let cursor = undefined;

  do {
    const listed = await env.SUBSCRIBERS_KV.list({ prefix: "sub:", cursor });
    cursor = listed.list_complete ? undefined : listed.cursor;
    for (const k of listed.keys) {
      const raw = await env.SUBSCRIBERS_KV.get(k.name);
      if (!raw) continue;
      const rec = JSON.parse(raw);
      if (!rec.enabled) continue;
      subscribers.push({
        email: rec.email,
        preference: rec.preference || "all",
        custom_journals: rec.custom_journals || [],
        unsub_token: rec.token || "",
      });
      for (const cj of rec.custom_journals || []) {
        if (cj.issn && !customPoolMap.has(cj.issn)) {
          customPoolMap.set(cj.issn, { name: cj.name, issn: cj.issn });
        }
      }
    }
  } while (cursor);

  return jsonResp(
    {
      ok: true,
      count: subscribers.length,
      subscribers,
      custom_journal_pool: Array.from(customPoolMap.values()),
    },
    200,
    env
  );
}

async function triggerGitHubWorkflow(env) {
  if (!env.GITHUB_PAT) {
    console.warn("GITHUB_PAT not configured; skipping workflow dispatch.");
    return;
  }
  const repo = env.GITHUB_REPO || "mileshan13/academic-newspaper";
  const workflow = env.GITHUB_WORKFLOW || "daily_briefing.yml";
  const resp = await fetch(
    `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${env.GITHUB_PAT}`,
        "User-Agent": "AcademicNewspaperCron/2.0",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref: "main", inputs: { dry_run: "false" } }),
    }
  );
  console.log("GitHub workflow_dispatch status:", resp.status);
}

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: corsHeaders(env) });
    }
    const url = new URL(request.url);
    if (url.pathname === "/api/subscribe" && request.method === "POST") {
      return handleSubscribe(request, env);
    }
    if (url.pathname === "/api/unsubscribe" && request.method === "POST") {
      return handleUnsubscribePost(request, env);
    }
    if (url.pathname === "/api/unsubscribe" && request.method === "GET") {
      return handleUnsubscribeGet(url, env);
    }
    if (url.pathname === "/api/internal/subscribers" && request.method === "GET") {
      return handleInternalSubscribers(request, env);
    }
    if (url.pathname === "/health") {
      return jsonResp({ ok: true, service: "academic-newspaper-api", mode: "A" }, 200, env);
    }
    return jsonResp({ ok: false, message: "Not Found" }, 404, env);
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(triggerGitHubWorkflow(env));
  },
};
