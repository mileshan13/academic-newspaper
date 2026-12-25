/**
 * 学术快报 v2.5 · 高校经管种子推广版云端订阅与定时触发服务（Cloudflare Workers + KV，零外部依赖）
 *
 * 提供的全部接口：
 *   POST /api/subscribe            -> 用户自助订阅（校验邮箱 + 高校身份 role + 经管方向包 track_packs + 最多 5 本自定义期刊 + 最多 3 条定制选题）
 *   POST /api/unsubscribe          -> 网页端输入邮箱一键退订
 *   GET  /api/unsubscribe?token=.. -> 邮件底部专属链接一键退订（直接渲染温润中文确认页）
 *   POST /api/topic-refine         -> 苏格拉底向导末轮可选轻量精炼（单 IP 每日限流 5 次；未配置密钥或超限时返回 fallback:true 由前端确定性规则兜底）
 *   GET  /api/internal/subscribers -> 仅限 GitHub Actions 凭 Bearer ADMIN_API_TOKEN 拉取：
 *                                     返回全部活跃订阅者 + 去重合并的 custom_journal_pool（含方向包白名单补充刊）+ 上限 12 条的 custom_topic_pool
 *   scheduled() Cron Trigger       -> 每天北京时间 07:58 (UTC 23:58) 精准调用 GitHub workflow_dispatch，
 *                                     预留 2 分钟运行时间，确保 08:00 前准点到达高校早八收件箱！
 *
 * 绑定要求（wrangler.toml / Cloudflare 控制台）：
 *   KV Namespace: SUBSCRIBERS_KV
 *   必填 Secrets:
 *     ADMIN_API_TOKEN     -> 与 GitHub Secret SUBSCRIBER_API_TOKEN 一致的随机长密钥
 *     GITHUB_PAT          -> 具备 actions:write 权限的 GitHub Fine-Grained Token（用于每日 07:58 触发工作流）
 *   可选 Secrets / Vars（末轮选题轻量精炼，不填则自动前端规则兜底）:
 *     REFINE_LLM_API_KEY  -> OpenAI 兼容轻量模型密钥（可选）
 *     REFINE_LLM_BASE_URL -> 默认 https://dashscope.aliyuncs.com/compatible-mode/v1
 *     REFINE_LLM_MODEL    -> 默认 qwen-turbo
 *   Vars:
 *     GITHUB_REPO         -> "mileshan13/academic-newspaper"
 *     GITHUB_WORKFLOW     -> "daily_briefing.yml"
 *     ALLOWED_ORIGIN      -> "*"（或你的站点域名如 "https://mileshan13.github.io"）
 */

const EMAIL_RE = /^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$/;
const ISSN_RE = /^\d{4}-\d{3}[\dXx]$/;
const VALID_PREFS = new Set(["all", "econ_fin", "mgmt", "cn_top"]);
const VALID_ROLES = new Set(["undergrad", "grad", "faculty"]);
const VALID_TRACK_PACKS = new Set([
  "all_econ_mgmt",
  "econ_macro_policy",
  "finance_asset",
  "mgmt_org_strategy",
  "accounting_gov",
  "marketing_ops_is",
  "econometrics_methods",
]);

const MAX_TRACK_PACKS = 2;
const MAX_CUSTOM_JOURNALS = 5;
const MAX_CUSTOM_TOPICS = 3;
const MAX_TOPIC_POOL = 12;
const REFINE_DAILY_LIMIT = 5;

// 需要跨刊白名单补充刊的经管细分方向包（40 本主池已内置 JAE/JAR/TAR/ISR/MISQ/POM 等；此处自动补齐下一梯队 FT50 刊，与 fetch_and_summarize.py 严格对齐）
const TRACK_PACK_SUPPLEMENT_JOURNALS = {
  econ_macro_policy: [
    { name: "Journal of Development Economics", issn: "0304-3878", abbr: "JDE", category: "econ_fin" },
    { name: "Journal of International Economics", issn: "0022-1996", abbr: "JIE", category: "econ_fin" },
  ],
  finance_asset: [
    { name: "Review of Finance", issn: "1572-3097", abbr: "RoF", category: "econ_fin" },
  ],
  mgmt_org_strategy: [
    { name: "Journal of Business Venturing", issn: "0883-9026", abbr: "JBV", category: "mgmt" },
    { name: "Journal of Management Studies", issn: "0022-2380", abbr: "JMS", category: "mgmt" },
  ],
  accounting_gov: [
    { name: "Contemporary Accounting Research", issn: "0823-9150", abbr: "CAR", category: "econ_fin" },
    { name: "Review of Accounting Studies", issn: "1380-6653", abbr: "RAST", category: "econ_fin" },
  ],
  marketing_ops_is: [
    { name: "Journal of Management Information Systems", issn: "0742-1222", abbr: "JMIS", category: "mgmt" },
    { name: "Journal of Operations Management", issn: "0272-6963", abbr: "JOpM", category: "mgmt" },
    { name: "Journal of the Academy of Marketing Science", issn: "0092-0703", abbr: "JAMS", category: "mgmt" },
  ],
};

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

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function todayKeyUTC() {
  return new Date().toISOString().slice(0, 10);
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

function sanitizeStringArray(raw, maxItems, maxLen) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  const seen = new Set();
  for (const item of raw) {
    if (out.length >= maxItems) break;
    const s = String(item || "").trim().slice(0, maxLen);
    if (!s) continue;
    const key = s.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(s);
  }
  return out;
}

function validateAndSanitizeRole(rawRole) {
  if (rawRole === undefined || rawRole === null || rawRole === "") {
    return { ok: true, value: "grad" };
  }
  const role = String(rawRole).trim().toLowerCase();
  if (!VALID_ROLES.has(role)) {
    return { ok: false, message: "高校读者身份参数无效（仅支持 undergrad / grad / faculty）。" };
  }
  return { ok: true, value: role };
}

function validateAndSanitizeTrackPacks(rawPacks) {
  if (rawPacks === undefined || rawPacks === null) {
    return { ok: true, value: ["all_econ_mgmt"] };
  }
  if (!Array.isArray(rawPacks)) {
    return { ok: false, message: "经管方向包参数格式有误。" };
  }
  const cleaned = [];
  const seen = new Set();
  for (const item of rawPacks) {
    const key = String(item || "").trim();
    if (!key) continue;
    if (!VALID_TRACK_PACKS.has(key)) {
      return { ok: false, message: `不支持的经管方向包：${key.slice(0, 32)}` };
    }
    if (!seen.has(key)) {
      seen.add(key);
      cleaned.push(key);
    }
  }
  if (!cleaned.length || cleaned.includes("all_econ_mgmt")) {
    return { ok: true, value: ["all_econ_mgmt"] };
  }
  if (cleaned.length > MAX_TRACK_PACKS) {
    return { ok: false, message: `细分方向包最多选择 ${MAX_TRACK_PACKS} 个。` };
  }
  return { ok: true, value: cleaned };
}

function derivePreferenceFromPacks(rawPref, trackPacks) {
  if (VALID_PREFS.has(rawPref)) return rawPref;
  if (!Array.isArray(trackPacks) || !trackPacks.length || trackPacks.includes("all_econ_mgmt")) {
    return "all";
  }
  const econSet = new Set(["econ_macro_policy", "finance_asset", "accounting_gov", "econometrics_methods"]);
  const mgmtSet = new Set(["mgmt_org_strategy", "marketing_ops_is"]);
  const hasEcon = trackPacks.some((p) => econSet.has(p));
  const hasMgmt = trackPacks.some((p) => mgmtSet.has(p));
  if (hasEcon && !hasMgmt) return "econ_fin";
  if (hasMgmt && !hasEcon) return "mgmt";
  return "all";
}

function validateAndSanitizeCustomJournals(rawList) {
  if (rawList === undefined || rawList === null) {
    return { ok: true, value: [] };
  }
  if (!Array.isArray(rawList)) {
    return { ok: false, message: "自定义期刊参数格式有误。" };
  }
  if (rawList.length > MAX_CUSTOM_JOURNALS) {
    return { ok: false, message: `每位读者最多可额外加追 ${MAX_CUSTOM_JOURNALS} 本期刊。` };
  }
  const out = [];
  const seen = new Set();
  for (const item of rawList) {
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
  return { ok: true, value: out };
}

function validateAndSanitizeCustomTopics(rawList) {
  if (rawList === undefined || rawList === null) {
    return { ok: true, value: [] };
  }
  if (!Array.isArray(rawList)) {
    return { ok: false, message: "定制选题参数格式有误。" };
  }
  if (rawList.length > MAX_CUSTOM_TOPICS) {
    return { ok: false, message: `每位读者最多保存 ${MAX_CUSTOM_TOPICS} 个定制选题。` };
  }
  const out = [];
  const seenNames = new Set();
  for (let i = 0; i < rawList.length; i++) {
    const item = rawList[i];
    if (!item || typeof item !== "object") {
      return { ok: false, message: "定制选题条目格式有误。" };
    }
    const topic_name = String(item.topic_name || "").trim().slice(0, 48);
    if (!topic_name) {
      return { ok: false, message: "定制选题缺少 topic_name。" };
    }
    const normName = topic_name.toLowerCase();
    if (seenNames.has(normName)) continue;
    seenNames.add(normName);

    const rawId = String(item.id || `topic_${i + 1}`)
      .trim()
      .replace(/[^A-Za-z0-9_\-]/g, "_")
      .slice(0, 48);
    const priorityRaw = String(item.priority || "normal").trim().toLowerCase();
    const priority = priorityRaw === "must" ? "must" : "normal";

    out.push({
      id: rawId || `topic_${i + 1}`,
      topic_name,
      core_question: String(item.core_question || "").trim().slice(0, 180),
      include_terms: sanitizeStringArray(item.include_terms, 10, 48),
      exclude_terms: sanitizeStringArray(item.exclude_terms, 10, 48),
      context_pref: String(item.context_pref || "").trim().slice(0, 80),
      method_pref: sanitizeStringArray(item.method_pref, 6, 32),
      priority,
      screening_rubric: String(item.screening_rubric || "").trim().slice(0, 240),
    });
  }
  // 防止超大 JSON 滥用 KV 存储
  if (JSON.stringify(out).length > 4096) {
    return { ok: false, message: "定制选题总内容过长，请精简关键词与说明后重试。" };
  }
  return { ok: true, value: out };
}

function mergeTopicPool(subscribers) {
  const buckets = new Map();
  for (const sub of subscribers) {
    for (const t of sub.custom_topics || []) {
      const name = String(t.topic_name || "").trim();
      if (!name) continue;
      const key = name.toLowerCase();
      if (!buckets.has(key)) {
        buckets.set(key, {
          id: t.id || `pool_${buckets.size + 1}`,
          topic_name: name,
          core_question: t.core_question || "",
          include_terms: [...(t.include_terms || [])],
          exclude_terms: [...(t.exclude_terms || [])],
          context_pref: t.context_pref || "",
          method_pref: [...(t.method_pref || [])],
          priority: t.priority === "must" ? "must" : "normal",
          screening_rubric: t.screening_rubric || "",
          subscriber_count: 1,
        });
      } else {
        const cur = buckets.get(key);
        cur.subscriber_count += 1;
        if (t.priority === "must") cur.priority = "must";
        if (!cur.core_question && t.core_question) cur.core_question = t.core_question;
        if (!cur.screening_rubric && t.screening_rubric) cur.screening_rubric = t.screening_rubric;
        if (!cur.context_pref && t.context_pref) cur.context_pref = t.context_pref;
        cur.include_terms = sanitizeStringArray(
          [...cur.include_terms, ...(t.include_terms || [])],
          12,
          48
        );
        cur.exclude_terms = sanitizeStringArray(
          [...cur.exclude_terms, ...(t.exclude_terms || [])],
          12,
          48
        );
        cur.method_pref = sanitizeStringArray(
          [...cur.method_pref, ...(t.method_pref || [])],
          6,
          32
        );
      }
    }
  }

  return Array.from(buckets.values())
    .sort((a, b) => {
      if (b.subscriber_count !== a.subscriber_count) return b.subscriber_count - a.subscriber_count;
      if ((b.priority === "must") !== (a.priority === "must")) return b.priority === "must" ? 1 : -1;
      return a.topic_name.localeCompare(b.topic_name);
    })
    .slice(0, MAX_TOPIC_POOL);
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

  const roleCheck = validateAndSanitizeRole(body.role);
  if (!roleCheck.ok) return jsonResp({ ok: false, message: roleCheck.message }, 400, env);

  const packsCheck = validateAndSanitizeTrackPacks(body.track_packs);
  if (!packsCheck.ok) return jsonResp({ ok: false, message: packsCheck.message }, 400, env);

  const journalsCheck = validateAndSanitizeCustomJournals(body.custom_journals);
  if (!journalsCheck.ok) return jsonResp({ ok: false, message: journalsCheck.message }, 400, env);

  const topicsCheck = validateAndSanitizeCustomTopics(body.custom_topics);
  if (!topicsCheck.ok) return jsonResp({ ok: false, message: topicsCheck.message }, 400, env);

  const role = roleCheck.value;
  const track_packs = packsCheck.value;
  const preference = derivePreferenceFromPacks(body.preference, track_packs);
  const custom_journals = journalsCheck.value;
  const custom_topics = topicsCheck.value;

  const token = await makeUnsubToken(email, env.ADMIN_API_TOKEN);
  const nowIso = new Date().toISOString();

  const existingRaw = await env.SUBSCRIBERS_KV.get(`sub:${email}`);
  const existing = existingRaw ? JSON.parse(existingRaw) : null;

  const record = {
    email,
    role,
    track_packs,
    preference,
    custom_journals,
    custom_topics,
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
      message: "订阅成功！明早 08:00 前将准时送达您的邮箱。",
      email,
      role,
      track_packs,
      preference,
      custom_journals,
      custom_topics,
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
    ? `已为您取消 <strong>${escapeHtml(email)}</strong> 的《学术快报》每日推送，明日起不再打扰。随时欢迎再次订阅！`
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

async function handleTopicRefine(request, env) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const dateStr = todayKeyUTC();
  const rlKey = `rl:refine:${ip}:${dateStr}`;
  const hits = Number((await env.SUBSCRIBERS_KV.get(rlKey)) || "0");
  if (hits >= REFINE_DAILY_LIMIT) {
    return jsonResp(
      {
        ok: false,
        fallback: true,
        message: "今日智能选题精炼次数已达上限（每 IP 每日 5 次），已自动切回本地规则生成。",
      },
      429,
      env
    );
  }

  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, fallback: true, message: "请求格式有误。" }, 400, env);
  }

  const topicName = String(body.topic_name || "").trim().slice(0, 60);
  if (!topicName) {
    return jsonResp({ ok: false, fallback: true, message: "缺少 topic_name。" }, 400, env);
  }

  // 若未配置可选精炼模型 Secret，直接返回 fallback:true 由前端确定性规则引擎生成
  if (!env.REFINE_LLM_API_KEY) {
    return jsonResp({ ok: true, fallback: true, reason: "llm_not_configured" }, 200, env);
  }

  await env.SUBSCRIBERS_KV.put(rlKey, String(hits + 1), { expirationTtl: 86400 });

  const tension = String(body.tension || "").trim().slice(0, 140);
  const contextPref = String(body.context_pref || "").trim().slice(0, 80);
  const role = VALID_ROLES.has(body.role) ? body.role : "grad";
  const includeTerms = sanitizeStringArray(body.include_terms, 8, 48);
  const excludeTerms = sanitizeStringArray(body.exclude_terms, 8, 48);
  const methodPref = sanitizeStringArray(body.method_pref, 5, 32);
  const likedTitles = sanitizeStringArray(body.liked_titles, 3, 120);
  const dislikedTitles = sanitizeStringArray(body.disliked_titles, 3, 120);

  const baseUrl = String(env.REFINE_LLM_BASE_URL || "https://dashscope.aliyuncs.com/compatible-mode/v1").replace(
    /\/+$/,
    ""
  );
  const model = String(env.REFINE_LLM_MODEL || "qwen-turbo").trim();

  const prompt = [
    "你是经管顶刊选题顾问，请根据以下苏格拉底 5 步校准结果，输出严格 JSON（不含额外文字）：",
    `{"core_question":"一句35-70字精炼学术核心追问","screening_rubric":"一句45-95字文献保留与排除标尺"}`,
    `读者身份：${role}`,
    `议题：${topicName}`,
    tension ? `反直觉张力：${tension}` : "",
    contextPref ? `分析层面与情境：${contextPref}` : "",
    methodPref.length ? `方法偏好：${methodPref.join(" / ")}` : "",
    includeTerms.length ? `核心词：${includeTerms.join(", ")}` : "",
    excludeTerms.length ? `排除噪音词：${excludeTerms.join(", ")}` : "",
    likedTitles.length ? `用户标为想看的样例文献：${likedTitles.join("；")}` : "",
    dislikedTitles.length ? `用户标为跑偏的样例文献：${dislikedTitles.join("；")}` : "",
  ]
    .filter(Boolean)
    .join("\n");

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const resp = await fetch(`${baseUrl}/chat/completions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${env.REFINE_LLM_API_KEY}`,
        "User-Agent": "AcademicNewspaperWorker/2.5",
      },
      body: JSON.stringify({
        model,
        temperature: 0.3,
        max_tokens: 260,
        messages: [
          { role: "system", content: "严格输出单个合法 JSON 对象，字段仅限 core_question 与 screening_rubric。" },
          { role: "user", content: prompt },
        ],
      }),
      signal: controller.signal,
    });
    if (!resp.ok) {
      return jsonResp({ ok: true, fallback: true, reason: `upstream_http_${resp.status}` }, 200, env);
    }
    const raw = await resp.json();
    const text = String(raw?.choices?.[0]?.message?.content || "").trim();
    const start = text.indexOf("{");
    const end = text.lastIndexOf("}");
    if (start === -1 || end <= start) {
      return jsonResp({ ok: true, fallback: true, reason: "invalid_json" }, 200, env);
    }
    const parsed = JSON.parse(text.slice(start, end + 1));
    const core_question = String(parsed.core_question || "").trim().slice(0, 180);
    const screening_rubric = String(parsed.screening_rubric || "").trim().slice(0, 240);
    if (!core_question || !screening_rubric) {
      return jsonResp({ ok: true, fallback: true, reason: "empty_fields" }, 200, env);
    }
    return jsonResp(
      {
        ok: true,
        fallback: false,
        core_question,
        screening_rubric,
        remaining_today: Math.max(0, REFINE_DAILY_LIMIT - (hits + 1)),
      },
      200,
      env
    );
  } catch {
    return jsonResp({ ok: true, fallback: true, reason: "upstream_error" }, 200, env);
  } finally {
    clearTimeout(timer);
  }
}

async function handleInternalSubscribers(request, env) {
  const auth = request.headers.get("Authorization") || "";
  if (!env.ADMIN_API_TOKEN || auth !== `Bearer ${env.ADMIN_API_TOKEN}`) {
    return jsonResp({ ok: false, message: "Unauthorized" }, 401, env);
  }

  const subscribers = [];
  const customPoolMap = new Map();
  const activePacks = new Set();
  let cursor = undefined;

  do {
    const listed = await env.SUBSCRIBERS_KV.list({ prefix: "sub:", cursor });
    cursor = listed.list_complete ? undefined : listed.cursor;
    for (const k of listed.keys) {
      const raw = await env.SUBSCRIBERS_KV.get(k.name);
      if (!raw) continue;
      const rec = JSON.parse(raw);
      if (!rec.enabled) continue;
      const role = VALID_ROLES.has(rec.role) ? rec.role : "grad";
      const track_packs =
        Array.isArray(rec.track_packs) && rec.track_packs.length ? rec.track_packs : ["all_econ_mgmt"];
      const custom_journals = Array.isArray(rec.custom_journals) ? rec.custom_journals : [];
      const custom_topics = Array.isArray(rec.custom_topics) ? rec.custom_topics : [];

      subscribers.push({
        email: rec.email,
        role,
        track_packs,
        preference: rec.preference || "all",
        custom_journals,
        custom_topics,
        unsub_token: rec.token || "",
      });

      for (const cj of custom_journals) {
        if (cj.issn && !customPoolMap.has(cj.issn)) {
          customPoolMap.set(cj.issn, { name: cj.name, issn: cj.issn, source: "custom" });
        }
      }

      for (const pack of track_packs) {
        activePacks.add(pack);
        const supList = TRACK_PACK_SUPPLEMENT_JOURNALS[pack] || [];
        for (const sj of supList) {
          if (!customPoolMap.has(sj.issn)) {
            customPoolMap.set(sj.issn, {
              name: sj.name,
              issn: sj.issn,
              abbr: sj.abbr,
              category: sj.category,
              source: `track_pack:${pack}`,
            });
          }
        }
      }
    }
  } while (cursor);

  const custom_topic_pool = mergeTopicPool(subscribers);

  return jsonResp(
    {
      ok: true,
      count: subscribers.length,
      subscribers,
      active_track_packs: Array.from(activePacks),
      custom_journal_pool: Array.from(customPoolMap.values()),
      custom_topic_pool,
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
        "User-Agent": "AcademicNewspaperCron/2.5",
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
    if (url.pathname === "/api/topic-refine" && request.method === "POST") {
      return handleTopicRefine(request, env);
    }
    if (url.pathname === "/api/internal/subscribers" && request.method === "GET") {
      return handleInternalSubscribers(request, env);
    }
    if (url.pathname === "/health") {
      return jsonResp(
        {
          ok: true,
          service: "academic-newspaper-api",
          version: "2.5",
          mode: "A",
          refine_llm_enabled: Boolean(env.REFINE_LLM_API_KEY),
        },
        200,
        env
      );
    }
    return jsonResp({ ok: false, message: "Not Found" }, 404, env);
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(triggerGitHubWorkflow(env));
  },
};
