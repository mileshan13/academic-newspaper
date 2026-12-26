# 学术快报 v2.5 · 高校经管种子推广版后端与发信通道部署指南

本目录提供 **50–200 人种子推广零成本架构**：
- **Cloudflare Workers + KV（免费层）**：高校读者隐私订阅库（身份分层 + 经管 6 大细分方向包 + 最多 5 本自定义期刊 + 最多 3 条苏格拉底定制选题）、一键退订、可选末轮选题轻量精炼（单 IP 每日限流 5 次）以及 **每日 07:58 CST 精准触发**（确保 08:00 前到达早八收件箱）。
- **双发信通道（Gmail SMTP_SSL / Resend 免费层）**：默认自动切换；配置 `RESEND_API_KEY` + `RESEND_FROM` 即优先走 Resend 商业级投递（免费层 100 封/日、3,000 封/月，`.edu.cn` 与 QQ/163 进箱率更稳），不配置则无缝沿用 Gmail SMTP。

---

## 5 分钟上线步骤

### 第 1 步：创建 Cloudflare KV 并部署 Worker

1. 登录 <https://dash.cloudflare.com/>（支持 GitHub 一键登录）。
2. 进入 **Workers & Pages → KV → Create a namespace**，新建名为 `SUBSCRIBERS_KV` 的命名空间并记下其 `ID`。
3. 方式 A（CLI 推荐）：
   - 将 `SUBSCRIBERS_KV` 的真实 `ID` 填入 `backend/cloudflare-worker/wrangler.toml`。
   - 在 `backend/cloudflare-worker/` 目录运行 `npx wrangler login` 与 `npx wrangler deploy`。
4. 方式 B（网页零 CLI）：
   - 在 Cloudflare 控制台新建 Worker，直接粘贴 `backend/cloudflare-worker/worker.js` 全部代码；
   - 在 **Settings → Bindings** 绑定 KV Namespace：`Variable name = SUBSCRIBERS_KV`；
   - 在 **Settings → Triggers → Cron Triggers** 添加 `58 23 * * *`（北京时间每日 07:58）。

---

### 第 2 步：配置 Cloudflare Worker Secrets 与环境变量

在 Worker 的 **Settings → Variables and Secrets**（或使用 `npx wrangler secret put <NAME>`）按需添加：

| 名称 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `ADMIN_API_TOKEN` | Secret | **必填** | 32 位以上随机长密钥，供 GitHub Actions 鉴权拉取订阅名单、分布式互斥锁与投递账本（须与 GitHub Secret `SUBSCRIBER_API_TOKEN` 一致） |
| `GITHUB_PAT` | Secret | **必填** | 仅限 `academic-newspaper` 仓库、权限为 `Actions: Read and write` 的 GitHub Fine-Grained PAT，用于每天 07:58 触发 `workflow_dispatch`（自动传 `force_regenerate=false`，禁止自动覆盖重发） |
| `RESEND_API_KEY` | Secret | **必填（验证发信）** | 用于发送订阅 / 偏好变更 / 退订的**邮箱所有权一次性验证链接与 6 位验证码**（未配置时 fail-closed 拒绝未验证写入，防止冒用他人邮箱） |
| `RESEND_FROM` | Var/Secret | **必填（验证发信）** | 已在 Resend 验证域名的发件地址，如 `学术快报 <briefing@yourdomain.com>` |
| `GITHUB_REPO` | Var | 已有默认 | 默认 `mileshan13/academic-newspaper`（Fork 仓库请改为你的 `owner/repo`） |
| `GITHUB_WORKFLOW` | Var | 已有默认 | 默认 `daily_briefing.yml` |
| `ALLOWED_ORIGIN` | Var | 已有默认 | 默认 `*`，上线后建议收紧为你的门户域名（如 `https://mileshan13.github.io`） |
| `REFINE_LLM_API_KEY` | Secret | 可选 | 苏格拉底向导第 5 步末轮轻量总结密钥（不填则自动返回 `fallback:true`，由前端确定性规则零报错生成，**零 LLM 成本**） |
| `REFINE_LLM_BASE_URL` | Var | 可选 | 配合 `REFINE_LLM_API_KEY` 使用，默认 `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `REFINE_LLM_MODEL` | Var | 可选 | 配合 `REFINE_LLM_API_KEY` 使用，默认 `qwen-turbo` |

---

### 第 3 步：回填公开门户 `docs/index.html` 的 `API_CONFIG`

打开 [`docs/index.html`](../docs/index.html)，找到脚本顶部 `const API_CONFIG = { ... }`，将你的 Worker 域名填入（若面向国内手机微信无代理用户，建议先在 Cloudflare 为 Worker 绑定一枚自有二级域名如 `api.yourdomain.com`）：

```javascript
const API_CONFIG = {
  subscribeUrl: "https://academic-newspaper-api.<your-subdomain>.workers.dev/api/subscribe",
  unsubscribeUrl: "https://academic-newspaper-api.<your-subdomain>.workers.dev/api/unsubscribe",
  verifyUrl: "https://academic-newspaper-api.<your-subdomain>.workers.dev/api/verify",
  refineTopicUrl: "https://academic-newspaper-api.<your-subdomain>.workers.dev/api/topic-refine", // 可选，留空则纯前端规则生成
};
```

> 提示：`subscribeUrl` 留空时，门户会自动保持清晰的「前端完整交互演示模式」，不会假装已接通线上后端。

---

### 第 4 步：配置 GitHub Repository Secrets（订阅拉取 + 发信通道）

在 GitHub 仓库进入 **Settings → Secrets and variables → Actions → Repository secrets** 添加：

| GitHub Secret | 必填 | 说明 |
|---|---|---|
| `SUBSCRIBER_API_URL` | **接通订阅必填** | Worker 根地址（不含末尾斜杠，如 `https://academic-newspaper-api.<your-subdomain>.workers.dev`） |
| `SUBSCRIBER_API_TOKEN` | **接通订阅必填** | 与 Worker 中 `ADMIN_API_TOKEN` 完全一致的随机长密钥 |
| `GMAIL_ADDRESS` | Gmail 通道必填 | 发件 Gmail 地址（不配置 Resend 时生效） |
| `GMAIL_APP_PASSWORD` | Gmail 通道必填 | Google 账号开启两步验证后生成的 16 位应用专用密码 |
| `RESEND_API_KEY` | Resend 通道可选 | Resend API Key（`re_...`）；与 `RESEND_FROM` 同时配置时，`send_briefing.py --provider auto` 自动优先走 Resend |
| `RESEND_FROM` | Resend 通道可选 | 已在 Resend 验证发信域名的发件地址，如 `briefing@yourdomain.com` 或 `学术快报 <briefing@yourdomain.com>` |

#### Resend 免费层配置要点（面向高校 `.edu.cn` / QQ / 163 推荐）
1. 注册 <https://resend.com/>（免费层含每日 100 封、每月 3,000 封，足够 50–100 人每日种子推广）。
2. 在 **Domains** 添加你的发信域名，按提示在 DNS 服务商（如 Cloudflare DNS）补齐 **SPF / DKIM / DMARC** TXT 记录直至状态变为 `Verified`。
3. 在 **API Keys** 创建一枚仅具备 `Sending access` 权限的 Key，填入 GitHub Secret `RESEND_API_KEY`，并将 `briefing@你的域名` 填入 `RESEND_FROM`。
4. 若某日达到 Resend 免费层上限或尚未准备自有域名，无需改代码——留空 `RESEND_API_KEY` 即可继续走 Gmail SMTP_SSL，或在手动演练时通过 `--provider gmail` / `--provider resend` 显式指定通道。

---

### 第 5 步：上线自检

1. 浏览器访问 `https://<你的Worker地址>/health`，返回 `{"ok":true,"service":"academic-newspaper-api","version":"2.5","mode":"A",...}` 即部署成功。
2. 在门户填入测试邮箱，选择身份、1–2 个经管方向包并走完 5 步苏格拉底选题向导，提交后确认无报错。
3. 在 GitHub Actions 手动运行 `每日学术快讯自动推送`（勾选 `dry_run = true`），检查日志确认：
   - 成功同步云端订阅者数量、方向包补充刊与共享选题池（上限 12 条）；
   - `send_briefing.py --dry-run` 准确命中预期发信通道（`resend` 或 `gmail`）且附件总大小 ≤ 520 KB。
