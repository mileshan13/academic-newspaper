/**
 * 学术快报 v2.6 · 安全加固版云端订阅、邮箱所有权验证与定时触发服务（Cloudflare Workers + KV，零外部依赖）
 *
 * P1 安全与可靠性契约：
 *   1. 邮箱所有权证明（Double Opt-In / 限时一次性令牌 + 6 位验证码）：
 *      - POST /api/subscribe     -> 仅校验参数、限流并签发 15 分钟单次有效令牌/验证码，绝不未验证直接写入或覆盖已有画像！
 *      - POST /api/unsubscribe   -> 仅校验邮箱、限流并签发 15 分钟单次有效退订确认令牌/验证码（防枚举、防恶意退订他人）！
 *      - GET  /api/verify?token= -> 点击验证邮件中的一次性链接，原子消费令牌、记录防重放标记并生效订阅/变更/退订。
 *      - POST /api/verify        -> 前端提交 6 位一次性验证码或令牌完成闭环（错误超 5 次立即作废防爆破）。
 *      - GET  /api/unsubscribe?token= -> 邮件底部每期独立签发的 7 天单次退订令牌，点击即原子消费防重放。
 *   2. 严格隐私隔离：
 *      - GET /api/internal/subscribers 仅限 Bearer ADMIN_API_TOKEN 拉取；返回活跃且已验证读者及各自私密选题（供发信端逐人隔离匹配），
 *        不再鼓励把任何用户私密选题送入共享大模型 Prompt。
 *   3. 跨触发并发与定时安全：
 *      - POST /api/internal/lock   -> 分布式发信互斥锁（防多触发并发重发）。
 *      - GET/POST /api/internal/ledger -> 按期按收件人哈希持久化投递账本（KV 镜像）。
 *      - scheduled() Cron Trigger  -> 每天 07:58 CST 触发 workflow_dispatch，严格传 force_regenerate="false"，禁止自动 --force！
 *
 * 绑定要求（wrangler.toml / Cloudflare 控制台）：
 *   KV Namespace: SUBSCRIBERS_KV
 *   必填 Secrets:
 *     ADMIN_API_TOKEN     -> 与 GitHub Secret SUBSCRIBER_API_TOKEN 一致的随机长密钥
 *     GITHUB_PAT          -> 具备 actions:write 权限的 GitHub Fine-Grained Token
 *     RESEND_API_KEY      -> 用于向用户邮箱发送所有权确认链接/验证码（未配置时 fail-closed 拒绝未验证写入）
 *     RESEND_FROM         -> 已验证域名的发件人地址（如 "学术快报 <briefing@yourdomain.com>"）
 *   可选 Secrets / Vars:
 *     REFINE_LLM_API_KEY / REFINE_LLM_BASE_URL / REFINE_LLM_MODEL
 *     GITHUB_REPO / GITHUB_WORKFLOW / ALLOWED_ORIGIN
 */

const EMAIL_RE = /^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$/;
const ISSN_RE = /^\d{4}-\d{3}[\dXx]$/;
const OTP_RE = /^\d{6}$/;
const TOKEN_HEX_RE = /^[a-f0-9]{32,128}$/i;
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
const REFINE_DAILY_LIMIT = 5;

const CHALLENGE_TTL_SEC = 900; // 15 分钟
const CHALLENGE_COOLDOWN_SEC = 60; // 同邮箱 60 秒发送冷却
const CHALLENGE_IP_LIMIT = 10; // 每 IP 每 10 分钟最多发起 10 次验证请求
const CHALLENGE_EMAIL_LIMIT = 3; // 同邮箱每 15 分钟最多发起 3 次验证请求
const VERIFY_IP_LIMIT = 20; // 每 IP 每 10 分钟最多 20 次验证尝试
const VERIFY_MAX_OTP_ATTEMPTS = 5; // 单个验证码最多错 5 次即作废
const ISSUE_UNSUB_TTL_SEC = 7 * 86400; // 邮件底部单次退订令牌 7 天有效
const REPLAY_GUARD_TTL_SEC = 86400; // 验证令牌防重放记录 24 小时

// 需要跨刊白名单补充刊的经管细分方向包（与 fetch_and_summarize.py EXPANDED_WHITELIST_ISSNS 严格对齐，与 61 本主池零重叠）
const TRACK_PACK_SUPPLEMENT_JOURNALS = {
  econ_macro_policy: [
    { name: "Journal of Development Economics", issn: "0304-3878", abbr: "JDE", category: "econ_fin" },
    { name: "Journal of International Economics", issn: "0022-1996", abbr: "JIE", category: "econ_fin" },
  ],
  finance_asset: [
    { name: "Journal of Financial Intermediation", issn: "1042-9573", abbr: "JFI", category: "econ_fin" },
    { name: "Journal of Corporate Finance", issn: "0929-1199", abbr: "JCF", category: "econ_fin" },
  ],
  mgmt_org_strategy: [
    { name: "Personnel Psychology", issn: "0031-5826", abbr: "PPsych", category: "mgmt" },
    { name: "Journal of Organizational Behavior", issn: "0894-3796", abbr: "JOB", category: "mgmt" },
  ],
  accounting_gov: [
    { name: "Journal of Accounting and Public Policy", issn: "0278-4254", abbr: "JAPP", category: "econ_fin" },
    { name: "Auditing: A Journal of Practice & Theory", issn: "0278-0380", abbr: "AJPT", category: "econ_fin" },
  ],
  marketing_ops_is: [
    { name: "European Journal of Operational Research", issn: "0377-2217", abbr: "EJOR", category: "mgmt" },
    { name: "Journal of Retailing", issn: "0022-4359", abbr: "JR", category: "mgmt" },
    { name: "Decision Sciences", issn: "0011-7315", abbr: "DS", category: "mgmt" },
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

function bytesToHex(bytes) {
  return Array.from(bytes)
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function randomHex(byteLen = 24) {
  const buf = new Uint8Array(byteLen);
  crypto.getRandomValues(buf);
  return bytesToHex(buf);
}

function randomOtp6() {
  const buf = new Uint32Array(1);
  crypto.getRandomValues(buf);
  return String(buf[0] % 1000000).padStart(6, "0");
}

async function sha256Hex(text) {
  const enc = new TextEncoder();
  const digest = await crypto.subtle.digest("SHA-256", enc.encode(String(text || "")));
  return bytesToHex(new Uint8Array(digest));
}

function timingSafeEqualStr(a, b) {
  const sa = String(a || "");
  const sb = String(b || "");
  if (sa.length !== sb.length) return false;
  let diff = 0;
  for (let i = 0; i < sa.length; i++) {
    diff |= sa.charCodeAt(i) ^ sb.charCodeAt(i);
  }
  return diff === 0;
}

function renderStatusHtmlPage(title, kicker, heading, bodyHtml) {
  return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${escapeHtml(title)} · 学术快报</title></head>
<body style="background:#efe7d2;color:#231b12;font-family:'Songti SC','PingFang SC',serif;padding:40px 16px;text-align:center;">
  <div style="max-width:480px;margin:0 auto;background:#f8f3e4;border:2px solid #493b29;padding:28px 24px;">
    <div style="color:#a82b22;font-size:13px;letter-spacing:0.15em;margin-bottom:8px;">${escapeHtml(kicker)}</div>
    <h2 style="margin:0 0 12px;font-size:22px;">${escapeHtml(heading)}</h2>
    <p style="font-size:14.5px;line-height:1.8;color:#4c3e2c;">${bodyHtml}</p>
    <p style="margin-top:20px;"><a href="https://mileshan13.github.io/academic-newspaper/" style="color:#a82b22;text-decoration:none;border-bottom:1px solid #a82b22;">返回《学术快报》首页</a></p>
  </div>
</body></html>`;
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
  if (JSON.stringify(out).length > 4096) {
    return { ok: false, message: "定制选题总内容过长，请精简关键词与说明后重试。" };
  }
  return { ok: true, value: out };
}

async function checkChallengeRateLimits(ip, email, env) {
  const emailHash = (await sha256Hex(`email:${email}`)).slice(0, 20);
  const ipBucket = Math.floor(Date.now() / 600000); // 10 min
  const ipKey = `rl:challenge:ip:${ip}:${ipBucket}`;
  const ipHits = Number((await env.SUBSCRIBERS_KV.get(ipKey)) || "0");
  if (ipHits >= CHALLENGE_IP_LIMIT) {
    return { ok: false, status: 429, message: "请求过于频繁，请 10 分钟后再试。" };
  }

  const cdKey = `cd:challenge:${emailHash}`;
  const inCooldown = await env.SUBSCRIBERS_KV.get(cdKey);
  if (inCooldown) {
    return { ok: false, status: 429, retry_after_sec: CHALLENGE_COOLDOWN_SEC, message: "验证邮件刚发送过，请 60 秒后再重新获取。" };
  }

  const emBucket = Math.floor(Date.now() / 900000); // 15 min
  const emKey = `rl:challenge:email:${emailHash}:${emBucket}`;
  const emHits = Number((await env.SUBSCRIBERS_KV.get(emKey)) || "0");
  if (emHits >= CHALLENGE_EMAIL_LIMIT) {
    return { ok: false, status: 429, message: "该邮箱 15 分钟内请求验证次数已达上限，请稍后再试。" };
  }

  await env.SUBSCRIBERS_KV.put(ipKey, String(ipHits + 1), { expirationTtl: 660 });
  await env.SUBSCRIBERS_KV.put(emKey, String(emHits + 1), { expirationTtl: 960 });
  await env.SUBSCRIBERS_KV.put(cdKey, "1", { expirationTtl: CHALLENGE_COOLDOWN_SEC });
  return { ok: true, emailHash };
}

function formatFromHeader(rawFrom) {
  const s = String(rawFrom || "").trim();
  if (!s) return "";
  return s.includes("<") && s.includes(">") ? s : `学术快报 <${s}>`;
}

async function sendOwnershipVerificationEmail(env, origin, email, action, rawToken, rawCode) {
  // 测试模式显式开关（仅本地单测使用，生产环境不配置）
  if (env.ALLOW_TEST_VERIFY_BYPASS === "true") {
    return { ok: true, testMode: true };
  }
  const apiKey = String(env.RESEND_API_KEY || "").trim();
  const fromAddr = formatFromHeader(env.RESEND_FROM);
  if (!apiKey || !fromAddr) {
    return {
      ok: false,
      status: 503,
      message: "邮箱所有权验证发信通道尚未配置，已拒绝未验证写入，请稍后重试。",
    };
  }

  const actionTitle =
    action === "unsubscribe"
      ? "退订确认"
      : action === "update"
        ? "订阅偏好变更确认"
        : "新读者订阅确认";
  const verifyUrl = `${origin.replace(/\/+$/, "")}/api/verify?token=${encodeURIComponent(rawToken)}`;
  const subject = `【学术快报】请确认您的邮箱所有权（${actionTitle}）`;
  const textBody = [
    `您好，收到来自 ${email} 的《学术快报》${actionTitle}申请。`,
    `为防止他人冒用邮箱，该操作在您确认前不会生效。`,
    "",
    `一次性 6 位验证码：${rawCode}（15 分钟内单次有效）`,
    `或直接点击一次性确认链接：${verifyUrl}`,
    "",
    "若非本人操作，请直接忽略此邮件，您的订阅状态不会发生任何变化。",
  ].join("\n");
  const htmlBody = `<!DOCTYPE html><html lang="zh-CN"><body style="background:#efe7d2;color:#231b12;font-family:'Songti SC','PingFang SC',serif;padding:24px 12px;">
  <div style="max-width:480px;margin:0 auto;background:#f8f3e4;border:2px solid #493b29;padding:24px 20px;">
    <div style="color:#a82b22;font-size:12.5px;letter-spacing:0.15em;margin-bottom:6px;">学术快报 · 邮箱所有权验证</div>
    <h2 style="margin:0 0 10px;font-size:20px;">${escapeHtml(actionTitle)}</h2>
    <p style="font-size:14px;line-height:1.75;color:#4c3e2c;">为保护您的邮箱不被他人冒用订阅、篡改画像或恶意退订，请通过下方一次性验证码或链接确认本次操作（<strong>15 分钟内单次有效</strong>）：</p>
    <div style="margin:14px 0;padding:12px;background:#efe6cc;border:1px dashed #a82b22;text-align:center;">
      <div style="font-size:12px;color:#7a6a52;">6 位一次性验证码</div>
      <div style="font-size:28px;font-weight:700;letter-spacing:6px;color:#a82b22;margin-top:4px;">${escapeHtml(rawCode)}</div>
    </div>
    <p style="text-align:center;margin:16px 0;">
      <a href="${escapeHtml(verifyUrl)}" style="display:inline-block;padding:10px 20px;background:#a82b22;color:#fdf8ec;text-decoration:none;font-weight:700;">点击一键确认（单次有效）</a>
    </p>
    <p style="font-size:12px;color:#7a6a52;line-height:1.6;">如非本人操作，请忽略此邮件，您的订阅状态不会受到任何影响。</p>
  </div></body></html>`;

  try {
    const resp = await fetch("https://api.resend.com/emails", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${apiKey}`,
        "Content-Type": "application/json",
        "User-Agent": "AcademicNewspaperWorker/2.6",
        "Idempotency-Key": `verify-${await sha256Hex(rawToken)}`.slice(0, 64),
      },
      body: JSON.stringify({
        from: fromAddr,
        to: [email],
        subject,
        text: textBody,
        html: htmlBody,
      }),
    });
    if (!resp.ok) {
      return { ok: false, status: 502, message: "验证邮件发送失败，请稍后重试。" };
    }
    return { ok: true, testMode: false };
  } catch {
    return { ok: false, status: 502, message: "验证邮件发送网络异常，请稍后重试。" };
  }
}

async function createPendingChallenge(env, emailHash, email, action, payload) {
  const rawToken = randomHex(24);
  const rawCode = randomOtp6();
  const tokenHash = await sha256Hex(`tok:${rawToken}`);
  const codeHash = await sha256Hex(`otp:${email}:${action}:${rawCode}`);
  const expiresAt = Date.now() + CHALLENGE_TTL_SEC * 1000;

  // 若存在同邮箱同动作的旧待验证记录，先作废旧令牌，避免多枚令牌并存重放
  const codeIdxKey = `pending_code:${emailHash}:${action}`;
  const prevIdxRaw = await env.SUBSCRIBERS_KV.get(codeIdxKey);
  if (prevIdxRaw) {
    try {
      const prevIdx = JSON.parse(prevIdxRaw);
      if (prevIdx.token_hash) {
        await env.SUBSCRIBERS_KV.delete(`pending:${prevIdx.token_hash}`);
      }
    } catch {
      // ignore malformed previous entry
    }
  }

  const pendingRec = {
    email,
    email_hash: emailHash,
    action,
    payload,
    token_hash: tokenHash,
    code_hash: codeHash,
    attempts: 0,
    expires_at: expiresAt,
    created_at: new Date().toISOString(),
  };

  await env.SUBSCRIBERS_KV.put(`pending:${tokenHash}`, JSON.stringify(pendingRec), {
    expirationTtl: CHALLENGE_TTL_SEC,
  });
  await env.SUBSCRIBERS_KV.put(
    codeIdxKey,
    JSON.stringify({ token_hash: tokenHash, expires_at: expiresAt }),
    { expirationTtl: CHALLENGE_TTL_SEC }
  );

  return { rawToken, rawCode, tokenHash, codeIdxKey, expiresAt };
}

async function rollbackPendingChallenge(env, tokenHash, codeIdxKey) {
  await env.SUBSCRIBERS_KV.delete(`pending:${tokenHash}`);
  await env.SUBSCRIBERS_KV.delete(codeIdxKey);
}

async function applyVerifiedAction(env, pendingRec) {
  const email = pendingRec.email;
  const action = pendingRec.action;
  const nowIso = new Date().toISOString();
  const existingRaw = await env.SUBSCRIBERS_KV.get(`sub:${email}`);
  const existing = existingRaw ? JSON.parse(existingRaw) : null;

  if (action === "unsubscribe") {
    if (existing) {
      existing.enabled = false;
      existing.unsubscribed_at = nowIso;
      existing.updated_at = nowIso;
      await env.SUBSCRIBERS_KV.put(`sub:${email}`, JSON.stringify(existing));
    }
    return { ok: true, action: "unsubscribe", email };
  }

  const p = pendingRec.payload || {};
  const record = {
    email,
    role: p.role || "grad",
    track_packs: p.track_packs || ["all_econ_mgmt"],
    preference: p.preference || "all",
    custom_journals: p.custom_journals || [],
    custom_topics: p.custom_topics || [],
    enabled: true,
    verified: true,
    verified_at: nowIso,
    created_at: existing?.created_at || nowIso,
    updated_at: nowIso,
  };
  await env.SUBSCRIBERS_KV.put(`sub:${email}`, JSON.stringify(record));
  return {
    ok: true,
    action: existing ? "update" : "subscribe",
    email,
    role: record.role,
    track_packs: record.track_packs,
    preference: record.preference,
    custom_journals: record.custom_journals,
    custom_topics: record.custom_topics,
  };
}

async function consumeAndApplyPending(env, pendingRec) {
  const usedKey = `used:${pendingRec.token_hash}`;
  const alreadyUsed = await env.SUBSCRIBERS_KV.get(usedKey);
  if (alreadyUsed) {
    return { ok: false, status: 410, message: "该确认令牌已使用，请勿重复提交。" };
  }
  if (Date.now() > Number(pendingRec.expires_at || 0)) {
    await rollbackPendingChallenge(
      env,
      pendingRec.token_hash,
      `pending_code:${pendingRec.email_hash}:${pendingRec.action}`
    );
    return { ok: false, status: 410, message: "确认令牌已过期（有效期 15 分钟），请重新提交申请。" };
  }

  // 先标记已消费并删除待验证记录（防重放），再落库生效
  await env.SUBSCRIBERS_KV.put(usedKey, "1", { expirationTtl: REPLAY_GUARD_TTL_SEC });
  await rollbackPendingChallenge(
    env,
    pendingRec.token_hash,
    `pending_code:${pendingRec.email_hash}:${pendingRec.action}`
  );
  return applyVerifiedAction(env, pendingRec);
}

async function handleSubscribe(request, env) {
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

  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const rl = await checkChallengeRateLimits(ip, email, env);
  if (!rl.ok) {
    return jsonResp(
      { ok: false, message: rl.message, retry_after_sec: rl.retry_after_sec },
      rl.status,
      env
    );
  }

  const existingRaw = await env.SUBSCRIBERS_KV.get(`sub:${email}`);
  const action = existingRaw ? "update" : "subscribe";
  const payload = {
    role: roleCheck.value,
    track_packs: packsCheck.value,
    preference: derivePreferenceFromPacks(body.preference, packsCheck.value),
    custom_journals: journalsCheck.value,
    custom_topics: topicsCheck.value,
  };

  const challenge = await createPendingChallenge(env, rl.emailHash, email, action, payload);
  const origin = new URL(request.url).origin;
  const mailRes = await sendOwnershipVerificationEmail(
    env,
    origin,
    email,
    action,
    challenge.rawToken,
    challenge.rawCode
  );
  if (!mailRes.ok) {
    await rollbackPendingChallenge(env, challenge.tokenHash, challenge.codeIdxKey);
    return jsonResp({ ok: false, message: mailRes.message }, mailRes.status || 503, env);
  }

  const respBody = {
    ok: true,
    verification_required: true,
    action,
    email,
    expires_in: CHALLENGE_TTL_SEC,
    message:
      action === "update"
        ? "已向您的邮箱发送偏好变更确认链接与 6 位验证码（15 分钟内单次有效），验证前原订阅配置不会改变。"
        : "已向您的邮箱发送订阅确认链接与 6 位验证码（15 分钟内单次有效），请查收并完成邮箱所有权验证。",
  };
  if (mailRes.testMode) {
    respBody._test_token = challenge.rawToken;
    respBody._test_code = challenge.rawCode;
  }
  return jsonResp(respBody, 202, env);
}

async function handleUnsubscribePost(request, env) {
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, message: "请求格式有误。" }, 400, env);
  }
  const email = String(body.email || "").trim().toLowerCase();
  if (!EMAIL_RE.test(email) || email.length > 160) {
    return jsonResp({ ok: false, message: "请输入正确的邮箱地址。" }, 400, env);
  }

  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const rl = await checkChallengeRateLimits(ip, email, env);
  if (!rl.ok) {
    return jsonResp(
      { ok: false, message: rl.message, retry_after_sec: rl.retry_after_sec },
      rl.status,
      env
    );
  }

  const raw = await env.SUBSCRIBERS_KV.get(`sub:${email}`);
  const existing = raw ? JSON.parse(raw) : null;
  let testHints = null;

  // 仅对已存在且启用的订阅实际发信；对外返回统一文案防邮箱枚举，绝不未验证直接退订
  if (existing && existing.enabled) {
    const challenge = await createPendingChallenge(env, rl.emailHash, email, "unsubscribe", {});
    const origin = new URL(request.url).origin;
    const mailRes = await sendOwnershipVerificationEmail(
      env,
      origin,
      email,
      "unsubscribe",
      challenge.rawToken,
      challenge.rawCode
    );
    if (!mailRes.ok) {
      await rollbackPendingChallenge(env, challenge.tokenHash, challenge.codeIdxKey);
      return jsonResp({ ok: false, message: mailRes.message }, mailRes.status || 503, env);
    }
    if (mailRes.testMode) {
      testHints = { _test_token: challenge.rawToken, _test_code: challenge.rawCode };
    }
  } else if (env.ALLOW_TEST_VERIFY_BYPASS !== "true" && (!env.RESEND_API_KEY || !env.RESEND_FROM)) {
    return jsonResp(
      { ok: false, message: "邮箱所有权验证发信通道尚未配置，无法发起退订确认。" },
      503,
      env
    );
  }

  return jsonResp(
    {
      ok: true,
      verification_required: true,
      action: "unsubscribe",
      email,
      expires_in: CHALLENGE_TTL_SEC,
      message: "若该邮箱处于订阅状态，一次性退订确认链接与 6 位验证码已发送至该邮箱（15 分钟内单次有效）。",
      ...(testHints || {}),
    },
    202,
    env
  );
}

async function handleVerifyGet(url, request, env) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const ipKey = `rl:verify:ip:${ip}:${Math.floor(Date.now() / 600000)}`;
  const hits = Number((await env.SUBSCRIBERS_KV.get(ipKey)) || "0");
  if (hits >= VERIFY_IP_LIMIT) {
    return htmlResp(
      renderStatusHtmlPage("请求过多", "学术快报 · 验证保护", "操作过于频繁", "请 10 分钟后再试。"),
      429
    );
  }
  await env.SUBSCRIBERS_KV.put(ipKey, String(hits + 1), { expirationTtl: 660 });

  const rawToken = (url.searchParams.get("token") || "").trim();
  if (!TOKEN_HEX_RE.test(rawToken)) {
    return htmlResp(
      renderStatusHtmlPage("链接无效", "学术快报 · 邮箱验证", "确认链接无效", "该确认链接格式无效，请返回门户重新发起。"),
      400
    );
  }

  const tokenHash = await sha256Hex(`tok:${rawToken}`);
  if (await env.SUBSCRIBERS_KV.get(`used:${tokenHash}`)) {
    return htmlResp(
      renderStatusHtmlPage("链接已使用", "学术快报 · 防重放保护", "该确认链接已使用", "一次性确认链接仅可生效一次，无需重复点击。"),
      410
    );
  }

  const rawPending = await env.SUBSCRIBERS_KV.get(`pending:${tokenHash}`);
  if (!rawPending) {
    return htmlResp(
      renderStatusHtmlPage("链接已失效", "学术快报 · 邮箱验证", "确认链接已过期或无效", "链接有效期为 15 分钟，请返回门户重新提交申请。"),
      410
    );
  }

  const pendingRec = JSON.parse(rawPending);
  const res = await consumeAndApplyPending(env, pendingRec);
  if (!res.ok) {
    return htmlResp(
      renderStatusHtmlPage("验证失败", "学术快报 · 邮箱验证", "未能完成验证", escapeHtml(res.message)),
      res.status || 410
    );
  }

  if (res.action === "unsubscribe") {
    return htmlResp(
      renderStatusHtmlPage(
        "退订已生效",
        "学术快报 · 退订回执",
        "邮箱验证通过，退订已生效",
        `已确认邮箱所有权并取消 <strong>${escapeHtml(res.email)}</strong> 的每日推送，明日起不再发送。`
      ),
      200
    );
  }
  const heading = res.action === "update" ? "订阅偏好变更已生效" : "订阅已激活";
  return htmlResp(
    renderStatusHtmlPage(
      heading,
      "学术快报 · 订阅回执",
      heading,
      `已验证 <strong>${escapeHtml(res.email)}</strong> 的邮箱所有权，明早 08:00 前将按最新偏好准时送达。`
    ),
    200
  );
}

async function handleVerifyPost(request, env) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const ipKey = `rl:verify:ip:${ip}:${Math.floor(Date.now() / 600000)}`;
  const hits = Number((await env.SUBSCRIBERS_KV.get(ipKey)) || "0");
  if (hits >= VERIFY_IP_LIMIT) {
    return jsonResp({ ok: false, message: "验证尝试过于频繁，请 10 分钟后再试。" }, 429, env);
  }
  await env.SUBSCRIBERS_KV.put(ipKey, String(hits + 1), { expirationTtl: 660 });

  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, message: "请求格式有误。" }, 400, env);
  }

  // 模式 1：提交一次性 token
  if (body.token) {
    const rawToken = String(body.token || "").trim();
    if (!TOKEN_HEX_RE.test(rawToken)) {
      return jsonResp({ ok: false, message: "令牌格式无效。" }, 400, env);
    }
    const tokenHash = await sha256Hex(`tok:${rawToken}`);
    if (await env.SUBSCRIBERS_KV.get(`used:${tokenHash}`)) {
      return jsonResp({ ok: false, message: "该确认令牌已使用，不可重复提交。" }, 410, env);
    }
    const rawPending = await env.SUBSCRIBERS_KV.get(`pending:${tokenHash}`);
    if (!rawPending) {
      return jsonResp({ ok: false, message: "确认令牌已过期或无效，请重新申请。" }, 410, env);
    }
    const res = await consumeAndApplyPending(env, JSON.parse(rawPending));
    return jsonResp(res, res.ok ? 200 : res.status || 410, env);
  }

  // 模式 2：提交 email + action + 6 位验证码
  const email = String(body.email || "").trim().toLowerCase();
  const code = String(body.code || "").trim();
  const reqAction = String(body.action || "subscribe").trim().toLowerCase();
  if (!EMAIL_RE.test(email) || !OTP_RE.test(code)) {
    return jsonResp({ ok: false, message: "请输入正确的邮箱与 6 位数字验证码。" }, 400, env);
  }

  const emailHash = (await sha256Hex(`email:${email}`)).slice(0, 20);
  const candidateActions =
    reqAction === "unsubscribe" ? ["unsubscribe"] : ["subscribe", "update"];

  let matchedIdxKey = "";
  let pendingRec = null;
  for (const act of candidateActions) {
    const idxKey = `pending_code:${emailHash}:${act}`;
    const idxRaw = await env.SUBSCRIBERS_KV.get(idxKey);
    if (!idxRaw) continue;
    const idxObj = JSON.parse(idxRaw);
    const pRaw = idxObj.token_hash ? await env.SUBSCRIBERS_KV.get(`pending:${idxObj.token_hash}`) : null;
    if (pRaw) {
      matchedIdxKey = idxKey;
      pendingRec = JSON.parse(pRaw);
      break;
    }
  }

  if (!pendingRec) {
    return jsonResp({ ok: false, message: "验证码不存在或已过期（15 分钟内有效），请重新获取。" }, 410, env);
  }
  if (Date.now() > Number(pendingRec.expires_at || 0)) {
    await rollbackPendingChallenge(env, pendingRec.token_hash, matchedIdxKey);
    return jsonResp({ ok: false, message: "验证码已过期，请重新获取。" }, 410, env);
  }

  const expectedHash = await sha256Hex(`otp:${email}:${pendingRec.action}:${code}`);
  if (!timingSafeEqualStr(expectedHash, pendingRec.code_hash)) {
    const nextAttempts = Number(pendingRec.attempts || 0) + 1;
    if (nextAttempts >= VERIFY_MAX_OTP_ATTEMPTS) {
      await rollbackPendingChallenge(env, pendingRec.token_hash, matchedIdxKey);
      return jsonResp(
        { ok: false, message: "验证码连续错误次数过多，本次申请已自动作废，请重新获取。" },
        429,
        env
      );
    }
    pendingRec.attempts = nextAttempts;
    const remainSec = Math.max(60, Math.ceil((pendingRec.expires_at - Date.now()) / 1000));
    await env.SUBSCRIBERS_KV.put(`pending:${pendingRec.token_hash}`, JSON.stringify(pendingRec), {
      expirationTtl: remainSec,
    });
    return jsonResp(
      {
        ok: false,
        message: `验证码不正确，还可重试 ${VERIFY_MAX_OTP_ATTEMPTS - nextAttempts} 次。`,
      },
      400,
      env
    );
  }

  const res = await consumeAndApplyPending(env, pendingRec);
  if (!res.ok) {
    return jsonResp({ ok: false, message: res.message }, res.status || 410, env);
  }
  const okMsg =
    res.action === "unsubscribe"
      ? `已验证邮箱所有权并取消 ${res.email} 的订阅，明日起不再发送。`
      : res.action === "update"
        ? "邮箱所有权验证通过，您的订阅偏好变更已生效！"
        : "邮箱所有权验证通过，订阅已激活！明早 08:00 前准时送达。";
  return jsonResp({ ...res, message: okMsg }, 200, env);
}

async function handleUnsubscribeGet(url, request, env) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const ipKey = `rl:unsub:ip:${ip}:${Math.floor(Date.now() / 600000)}`;
  const hits = Number((await env.SUBSCRIBERS_KV.get(ipKey)) || "0");
  if (hits >= VERIFY_IP_LIMIT) {
    return htmlResp(
      renderStatusHtmlPage("请求过多", "学术快报 · 安全保护", "操作过于频繁", "请稍后再试。"),
      429
    );
  }
  await env.SUBSCRIBERS_KV.put(ipKey, String(hits + 1), { expirationTtl: 660 });

  const rawToken = (url.searchParams.get("token") || "").trim();
  if (!TOKEN_HEX_RE.test(rawToken)) {
    return htmlResp(
      renderStatusHtmlPage("退订链接无效", "学术快报 · 退订回执", "退订链接无效", "该退订链接无效或已过期，您也可在门户通过邮箱验证码自助退订。"),
      400
    );
  }

  const tokenHash = await sha256Hex(`unsub:${rawToken}`);
  if (await env.SUBSCRIBERS_KV.get(`used_unsub:${tokenHash}`)) {
    return htmlResp(
      renderStatusHtmlPage("退订链接已使用", "学术快报 · 防重放保护", "该退订链接已使用", "每期邮件底部的退订链接仅限单次使用，您的退订已生效，无需重复操作。"),
      410
    );
  }

  const tokRaw = await env.SUBSCRIBERS_KV.get(`unsub_tok:${tokenHash}`);
  if (!tokRaw) {
    return htmlResp(
      renderStatusHtmlPage("退订链接已过期", "学术快报 · 退订回执", "退订链接已过期或无效", "该期退订链接有效期为 7 天，已自动失效。请使用最新一期邮件底部链接或在门户通过邮箱验证码退订。"),
      410
    );
  }

  const tokRec = JSON.parse(tokRaw);
  if (Date.now() > Number(tokRec.expires_at || 0)) {
    await env.SUBSCRIBERS_KV.delete(`unsub_tok:${tokenHash}`);
    return htmlResp(
      renderStatusHtmlPage("退订链接已过期", "学术快报 · 退订回执", "退订链接已过期", "该期退订链接已超过 7 天有效期，请使用最新一期邮件底部链接或在门户通过邮箱验证码退订。"),
      410
    );
  }

  // 原子消费防重放，再关闭订阅
  await env.SUBSCRIBERS_KV.put(`used_unsub:${tokenHash}`, "1", { expirationTtl: ISSUE_UNSUB_TTL_SEC });
  await env.SUBSCRIBERS_KV.delete(`unsub_tok:${tokenHash}`);

  const email = tokRec.email;
  const subRaw = await env.SUBSCRIBERS_KV.get(`sub:${email}`);
  if (subRaw) {
    const rec = JSON.parse(subRaw);
    rec.enabled = false;
    rec.unsubscribed_at = new Date().toISOString();
    rec.updated_at = rec.unsubscribed_at;
    await env.SUBSCRIBERS_KV.put(`sub:${email}`, JSON.stringify(rec));
  }

  return htmlResp(
    renderStatusHtmlPage(
      "退订确认",
      "学术快报 · 退订回执",
      "退订已生效",
      `已为您取消 <strong>${escapeHtml(email)}</strong> 的《学术快报》每日推送，明日起不再打扰。该一次性退订链接现已失效。`
    ),
    200
  );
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
        "User-Agent": "AcademicNewspaperWorker/2.6",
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

function isAuthorizedInternal(request, env) {
  const auth = request.headers.get("Authorization") || "";
  if (!env.ADMIN_API_TOKEN) return false;
  return timingSafeEqualStr(auth, `Bearer ${env.ADMIN_API_TOKEN}`);
}

async function handleInternalSubscribers(request, env) {
  if (!isAuthorizedInternal(request, env)) {
    return jsonResp({ ok: false, message: "Unauthorized" }, 401, env);
  }

  const subscribers = [];
  const customPoolMap = new Map();
  const activePacks = new Set();
  const anonymousIncludeTerms = new Set();
  let cursor = undefined;

  do {
    const listed = await env.SUBSCRIBERS_KV.list({ prefix: "sub:", cursor });
    cursor = listed.list_complete ? undefined : listed.cursor;
    for (const k of listed.keys) {
      const raw = await env.SUBSCRIBERS_KV.get(k.name);
      if (!raw) continue;
      const rec = JSON.parse(raw);
      if (!rec.enabled || rec.verified === false) continue;

      const role = VALID_ROLES.has(rec.role) ? rec.role : "grad";
      const track_packs =
        Array.isArray(rec.track_packs) && rec.track_packs.length ? rec.track_packs : ["all_econ_mgmt"];
      const custom_journals = Array.isArray(rec.custom_journals) ? rec.custom_journals : [];
      const custom_topics = Array.isArray(rec.custom_topics) ? rec.custom_topics : [];

      // 为本期邮件签发一枚 7 天有效、单次消费的专属退订令牌（证明收件箱所有权 + 防重放）
      const issueUnsubToken = randomHex(24);
      const issueUnsubHash = await sha256Hex(`unsub:${issueUnsubToken}`);
      await env.SUBSCRIBERS_KV.put(
        `unsub_tok:${issueUnsubHash}`,
        JSON.stringify({
          email: rec.email,
          issued_at: new Date().toISOString(),
          expires_at: Date.now() + ISSUE_UNSUB_TTL_SEC * 1000,
        }),
        { expirationTtl: ISSUE_UNSUB_TTL_SEC }
      );

      subscribers.push({
        email: rec.email,
        role,
        track_packs,
        preference: rec.preference || "all",
        custom_journals,
        custom_topics,
        unsub_token: issueUnsubToken,
      });

      for (const ct of custom_topics) {
        for (const term of ct.include_terms || []) {
          const s = String(term || "").trim();
          if (s && anonymousIncludeTerms.size < 60) anonymousIncludeTerms.add(s);
        }
      }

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

  return jsonResp(
    {
      ok: true,
      count: subscribers.length,
      subscribers,
      active_track_packs: Array.from(activePacks),
      custom_journal_pool: Array.from(customPoolMap.values()),
      // P1-1 严格隔离：不再返回聚合的用户选题名称/core_question 供共享 Prompt 使用，仅提供匿名检索词提示
      custom_topic_pool: [],
      anonymous_boost_terms: Array.from(anonymousIncludeTerms),
    },
    200,
    env
  );
}

async function handleInternalLock(request, env) {
  if (!isAuthorizedInternal(request, env)) {
    return jsonResp({ ok: false, message: "Unauthorized" }, 401, env);
  }
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, message: "Invalid JSON" }, 400, env);
  }
  const issueKey = String(body.issue_key || "").trim().slice(0, 64);
  const holder = String(body.holder || "").trim().slice(0, 80);
  const op = String(body.op || "acquire").trim().toLowerCase();
  const ttlSec = Math.min(1800, Math.max(60, Number(body.ttl_sec || 600)));
  if (!issueKey || !holder) {
    return jsonResp({ ok: false, message: "Missing issue_key or holder" }, 400, env);
  }
  const lockKey = `lock:issue:${issueKey}`;
  const existingRaw = await env.SUBSCRIBERS_KV.get(lockKey);
  const existing = existingRaw ? JSON.parse(existingRaw) : null;

  if (op === "release") {
    if (existing && existing.holder === holder) {
      await env.SUBSCRIBERS_KV.delete(lockKey);
    }
    return jsonResp({ ok: true, released: true }, 200, env);
  }

  if (existing && existing.holder !== holder && Date.now() < Number(existing.expires_at || 0)) {
    return jsonResp(
      { ok: false, locked: true, holder: existing.holder, expires_at: existing.expires_at },
      409,
      env
    );
  }

  const expiresAt = Date.now() + ttlSec * 1000;
  await env.SUBSCRIBERS_KV.put(
    lockKey,
    JSON.stringify({ holder, expires_at: expiresAt, acquired_at: new Date().toISOString() }),
    { expirationTtl: ttlSec }
  );
  return jsonResp({ ok: true, acquired: true, holder, expires_at: expiresAt }, 200, env);
}

async function handleInternalLedger(request, url, env) {
  if (!isAuthorizedInternal(request, env)) {
    return jsonResp({ ok: false, message: "Unauthorized" }, 401, env);
  }
  if (request.method === "GET") {
    const issueKey = String(url.searchParams.get("issue") || "").trim().slice(0, 64);
    if (!issueKey) return jsonResp({ ok: false, message: "Missing issue" }, 400, env);
    const raw = await env.SUBSCRIBERS_KV.get(`ledger:${issueKey}`);
    return jsonResp({ ok: true, issue: issueKey, records: raw ? JSON.parse(raw) : {} }, 200, env);
  }
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, message: "Invalid JSON" }, 400, env);
  }
  const issueKey = String(body.issue_key || "").trim().slice(0, 64);
  const records = body.records && typeof body.records === "object" ? body.records : null;
  if (!issueKey || !records) {
    return jsonResp({ ok: false, message: "Missing issue_key or records" }, 400, env);
  }
  const existingRaw = await env.SUBSCRIBERS_KV.get(`ledger:${issueKey}`);
  const merged = existingRaw ? JSON.parse(existingRaw) : {};
  for (const [k, v] of Object.entries(records)) {
    // 禁止把已 sent 或 uncertain 的记录降级覆盖，除非显式传 force_status=true
    const cur = merged[k];
    if (cur && (cur.status === "sent" || cur.status === "uncertain") && v.status === "failed") {
      continue;
    }
    merged[k] = v;
  }
  await env.SUBSCRIBERS_KV.put(`ledger:${issueKey}`, JSON.stringify(merged), {
    expirationTtl: 30 * 86400,
  });
  return jsonResp({ ok: true, issue: issueKey, count: Object.keys(merged).length }, 200, env);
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
        "User-Agent": "AcademicNewspaperCron/2.6",
        "Content-Type": "application/json",
      },
      // 严禁自动传 force_regenerate="true"，确保与 GitHub schedule 严格幂等
      body: JSON.stringify({
        ref: "main",
        inputs: { dry_run: "false", force_regenerate: "false", retry_failed_only: "false" },
      }),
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
      return handleUnsubscribeGet(url, request, env);
    }
    if (url.pathname === "/api/verify" && request.method === "GET") {
      return handleVerifyGet(url, request, env);
    }
    if (url.pathname === "/api/verify" && request.method === "POST") {
      return handleVerifyPost(request, env);
    }
    if (url.pathname === "/api/topic-refine" && request.method === "POST") {
      return handleTopicRefine(request, env);
    }
    if (url.pathname === "/api/internal/subscribers" && request.method === "GET") {
      return handleInternalSubscribers(request, env);
    }
    if (url.pathname === "/api/internal/lock" && request.method === "POST") {
      return handleInternalLock(request, env);
    }
    if (url.pathname === "/api/internal/ledger" && (request.method === "GET" || request.method === "POST")) {
      return handleInternalLedger(request, url, env);
    }
    if (url.pathname === "/health") {
      return jsonResp(
        {
          ok: true,
          service: "academic-newspaper-api",
          version: "2.6",
          mode: "A",
          ownership_verification: "required",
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
