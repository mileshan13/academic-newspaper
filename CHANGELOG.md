# 更新日志 · Changelog

## 2026-12-09 — v2.0「复古订阅门户 + 模式 A 架构」

本期把快讯从「本机定时推送」升级为「公开订阅 + 云端零成本运维」的**完整实现代码**；其中 Cloudflare 后端**代码已就绪、待部署接入**：

- **复古报刊订阅门户**（`docs/index.html`，GitHub Pages 在线阅报）：常用邮箱一键补全、拼写防手误、OpenAlex 实时搜刊自动获取 ISSN、一键退订。
- **模式 A 架构**：公共期刊池扩容 + 个人「为您特别追踪」置顶栏；合并全部订阅者加追的额外期刊统一抓取、仅调用 1 次大模型，成本恒定；发信时逐封隐私定制专属置顶区与一键退订链接。
- **Cloudflare Workers + KV 后端**（`backend/cloudflare-worker/`，**代码已就绪、尚未部署**）：隐私 KV 订阅库 + 每天 08:00 精准触发 `workflow_dispatch`，解决 GitHub 原生 `schedule` 偶发延迟/丢单问题。
- **公开订阅门户**：静态门户已上线 <https://mileshan13.github.io/academic-newspaper/>（今日样报自动同步）；**订阅/退订后端未接通**——`docs/index.html` 的 `API_CONFIG` 仍为空，需部署 Worker 后回填地址。
- **隐私与安全**：公开仓库完成脱敏（零个人邮箱/密钥）；订阅者真实邮箱经 GitHub Secrets（`RECIPIENTS`）注入；`sent_dates` 当日幂等锁 + 错峰双保险定时（07:37 / 08:17 CST）。

> ⚠️ **待办**：按 [`backend/DEPLOY.md`](backend/DEPLOY.md) 部署 Cloudflare Worker + KV，并将 Worker 地址回填 `docs/index.html` 与 GitHub Secrets（`SUBSCRIBER_API_URL` / `SUBSCRIBER_API_TOKEN`）。

详见 [`README.md`](README.md) 与 [`backend/DEPLOY.md`](backend/DEPLOY.md)。
