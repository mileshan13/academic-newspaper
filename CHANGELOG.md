# 更新日志 · Changelog

## 2026-12-22 — v2.1「苏格拉底选题定制 · 阶段 1 单人 MVP」

本期完成**阶段 1 单人版苏格拉底选题定制**与空类防占位修复的完整代码实现（配置 GitHub Secret `CUSTOM_TOPICS` 或本地 `topics.json` 即可启用；未配置时 100% 向后兼容）：

- **脱敏选题画像与隐私隔离**（**代码已就绪**）：新增 [`topics.example.json`](topics.example.json) 标准 Schema，将 `topics.json` 加入 `.gitignore`，并在 `.github/workflows/daily_briefing.yml` 接入 `CUSTOM_TOPICS` Secret，避免公开仓库暴露个人研究选题。
- **一级粗筛加权与定向精读**（**代码已就绪**）：`fetch_and_summarize.py` 新增 `load_custom_topics()` 与 `score_candidate_against_topics()`，按 `include_terms` / `exclude_terms` / `priority` 零成本加权；命中论文突破单刊上限进入保底候选池，并在 Prompt 中注入选题标尺，要求锁定至少 1 篇命中论文进重点精读、输出 `matched_topics` / `relevance_note`，同时为每篇 `leads` 精读新增 1–2 条 `socratic_questions`（苏格拉底追问）。
- **跨刊白名单补抓接口**（**代码已就绪、默认关闭预留待开启**）：预留 16 本 FT50 / UTD24 经管核心补充刊 `EXPANDED_WHITELIST_ISSNS` 与 `fetch_topic_whitelist_candidates()`；默认 `expand_whitelist=false` 不发额外请求，设为 `true` 后按英文关键词并发检索 OpenAlex 并应用排除词与去重。
- **高优先级缺陷修复（空类防占位）**：当某学科大类当日真实候选为 0（如 `cn_top=0`）时，Prompt 显式禁止编造占位条目，且 `sanitize_and_finalize()` 强制剔除无法在真实候选中匹配 URL 或包含「暂缺 / 无新增 / 占位 / 待补充」等占位词的条目，不再回退伪造链接或污染 `stats`。
- **一源四出渲染升级**（`newspaper_gen.py` + `send_briefing.py`）：
  - 邮件原生 HTML 紧接报头新增复古「定制选题直击」置顶区块（与模式 A「为您特别追踪」自动去重防堆叠），精读卡片底部新增复古印墨细线框「苏格拉底追问」；
  - 头版 PNG 报目栏在 `topic_matched > 0` 时展示朱红「选题命中 X 篇」角标，严守 PNG + HTML ≤ 520 KB 预算；
  - 离线交互 HTML 新增「定制选题（N）」筛选按钮、朱红选题徽章、`relevance_note` 与 `socratic_questions`；纯文本回退同步输出。
- **未上线说明**：**阶段 2（门户 Web 苏格拉底对话与 Cloudflare Worker 多人定制后端）仍未部署**；公开静态门户 <https://mileshan13.github.io/academic-newspaper/> 仅维持每日样报自动同步。

## 2026-12-09 — v2.0「复古订阅门户 + 模式 A 架构」

本期把快讯从「本机定时推送」升级为「公开订阅 + 云端零成本运维」的**完整实现代码**；其中 Cloudflare 后端**代码已就绪、待部署接入**：

- **复古报刊订阅门户**（`docs/index.html`，GitHub Pages 在线阅报）：常用邮箱一键补全、拼写防手误、OpenAlex 实时搜刊自动获取 ISSN、一键退订。
- **模式 A 架构**：公共期刊池扩容 + 个人「为您特别追踪」置顶栏；合并全部订阅者加追的额外期刊统一抓取、仅调用 1 次大模型，成本恒定；发信时逐封隐私定制专属置顶区与一键退订链接。
- **Cloudflare Workers + KV 后端**（`backend/cloudflare-worker/`，**代码已就绪、尚未部署**）：隐私 KV 订阅库 + 每天 08:00 精准触发 `workflow_dispatch`，解决 GitHub 原生 `schedule` 偶发延迟/丢单问题。
- **公开订阅门户**：静态门户已上线 <https://mileshan13.github.io/academic-newspaper/>（今日样报自动同步）；**订阅/退订后端未接通**——`docs/index.html` 的 `API_CONFIG` 仍为空，需部署 Worker 后回填地址。
- **隐私与安全**：公开仓库完成脱敏（零个人邮箱/密钥）；订阅者真实邮箱经 GitHub Secrets（`RECIPIENTS`）注入；`sent_dates` 当日幂等锁 + 错峰双保险定时（07:37 / 08:17 CST）。

> ⚠️ **待办**：按 [`backend/DEPLOY.md`](backend/DEPLOY.md) 部署 Cloudflare Worker + KV，并将 Worker 地址回填 `docs/index.html` 与 GitHub Secrets（`SUBSCRIBER_API_URL` / `SUBSCRIBER_API_TOKEN`）。

详见 [`README.md`](README.md) 与 [`backend/DEPLOY.md`](backend/DEPLOY.md)。
