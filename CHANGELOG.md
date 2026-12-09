# 更新日志 · Changelog

## 2026-12-09 — v2.0「复古订阅门户 + 模式 A 架构」

本期优化把快讯从「本机定时推送」升级为「公开订阅 + 云端零成本运维」：

- **复古报刊订阅门户**（`docs/index.html`，GitHub Pages 在线阅报）：常用邮箱一键补全、拼写防手误、OpenAlex 实时搜刊自动获取 ISSN、一键退订。
- **模式 A 架构**：公共期刊池扩容 + 个人「为您特别追踪」置顶栏；合并全部订阅者加追的额外期刊统一抓取、仅调用 1 次大模型，成本恒定；发信时逐封隐私定制专属置顶区与一键退订链接。
- **Cloudflare Workers + KV 后端**（`backend/cloudflare-worker/`）：隐私 KV 订阅库 + 每天 08:00 精准触发 `workflow_dispatch`，解决 GitHub 原生 `schedule` 偶发延迟/丢单问题。
- **公开订阅门户上线**：<https://mileshan13.github.io/academic-newspaper/>，今日样报自动同步。
- **隐私与安全**：公开仓库完成脱敏（零个人邮箱/密钥）；订阅者真实邮箱经 GitHub Secrets（`RECIPIENTS`）注入；`sent_dates` 当日幂等锁 + 错峰双保险定时（07:37 / 08:17 CST）。

详见 [`README.md`](README.md) 与 [`backend/DEPLOY.md`](backend/DEPLOY.md)。
