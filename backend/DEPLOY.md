# 学术快报 v2.0 · 模式 A 云端订阅与精准定时部署指南

本目录提供 **零成本、零服务器** 的自助订阅 + 退订 + 08:00 精准定时触发后端（Cloudflare Workers + KV）。

## 5 分钟上线步骤

1. **创建 Cloudflare Worker 与 KV 存储**
   - 登录 <https://dash.cloudflare.com/>（支持 GitHub 一键登录）。
   - 进入 **Workers & Pages → KV → Create a namespace**，新建名为 `SUBSCRIBERS_KV` 的命名空间并记下其 `ID`。
   - 将 `ID` 填入 `wrangler.toml`，或直接在 Cloudflare 网页新建一个 Worker，粘贴 `worker.js` 内容并绑定 `SUBSCRIBERS_KV`。
2. **在 Cloudflare Worker 设置 2 个加密 Secret**
   - `ADMIN_API_TOKEN`：任意一串高强度随机密钥（例如 32 位随机字符，供 GitHub Actions 拉取订阅名单）。
   - `GITHUB_PAT`：在 GitHub 生成一枚仅限 `academic-newspaper` 仓库、权限为 `Actions: Read and write` 的 Fine-grained PAT（用于每天 08:00 精准触发 `workflow_dispatch`）。
3. **对接前端与 GitHub Actions**
   - 在 `docs/index.html` 顶部 `API_CONFIG` 填入你的 Worker 地址（如 `https://academic-newspaper-api.<your-subdomain>.workers.dev/api/subscribe` 与 `/api/unsubscribe`）。
   - 在 GitHub 仓库 `Settings → Secrets → Actions` 新增 2 个 Secret：
     - `SUBSCRIBER_API_URL`：你的 Worker 根地址（如 `https://academic-newspaper-api.<your-subdomain>.workers.dev`）
     - `SUBSCRIBER_API_TOKEN`：与上面一致的 `ADMIN_API_TOKEN`
4. **验证生效**
   - 访问 `https://<你的Worker地址>/health`，返回 `{"ok":true,"service":"academic-newspaper-api","mode":"A"}` 即表示已就绪！
   - 若面向国内手机微信无梯子用户，建议在 Cloudflare 控制台为该 Worker 绑定一枚自定义二级域名（如 `api.yourdomain.com`），即可实现国内微信 100% 秒开。
