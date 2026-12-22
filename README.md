# 学术快报 · The Academic Chronicle

> **每天早上 8:00，把中英文经济与管理顶刊精粹装订成一封 1930s 复古早报，自动送达订阅者邮箱。**

🌐 **在线阅报 & 免费订阅门户（GitHub Pages）**：<https://mileshan13.github.io/academic-newspaper/>

---

## 头版实拍预览

<p align="center">
  <img src="docs/assets/newspaper_sample.png" alt="学术快报复古头版实拍" width="560">
</p>

---

## 核心特性（v2.0 模式 A 架构）

- **全经管多源真实采集（零模型幻觉）**：并发整合 **OpenAlex 批量 ISSN 接口**（18 本英文经管顶刊：AER / Econometrica / JPE / QJE / REStud / JF / JFE / RFS / MS / OS / ASQ / AMJ / AMR / SMJ 等）、**NBER 官方 RSS** 与 **中文顶刊官网直连**，配合 `sent_history.json` 持久化 DOI 去重，绝不编造文献与链接。
- **大模型四维深度精读 + 苏格拉底追问**：调用 OpenAI 兼容大模型（默认阿里云百炼 `kimi-k3.1-pro`）按 **「研究问题 · 数据方法 · 核心发现 · 边际启示」** 四维框架批量编译，每篇重点精读附带 1–2 条**苏格拉底式批判/延伸追问**；后置脚本强校验 URL、剔除空类占位条并复核统计口径。
- **苏格拉底选题定制（阶段 1 单人 MVP · 代码已就绪，配置 `CUSTOM_TOPICS` 即启用）**：
  - 公开仓库仅提供脱敏样例 [`topics.example.json`](topics.example.json)，私有选题通过 GitHub Secret `CUSTOM_TOPICS` 或本地未追踪的 `topics.json`（已加入 `.gitignore`）注入；未配置时 100% 向后兼容；
  - 一级零成本粗筛按 `include_terms` / `exclude_terms` 与 `priority` 打分，命中论文突破单刊 3 篇上限进入保底候选池；大模型按选题标尺定向精读并输出 `matched_topics` 与 `relevance_note`；邮件正文紧接报头置顶「定制选题直击」，离线 HTML 增加「定制选题」筛选按钮，头版 PNG 报目栏显示命中篇数；
  - 跨刊白名单补抓接口（16 本 FT50 / UTD24 经管补充刊 ISSN）**代码已就绪、默认 `expand_whitelist=false` 预留待开启**；
  - **阶段 2（门户 Web 苏格拉底对话与 Cloudflare Worker 多人定制后端）尚未部署**。
- **一源四出复古多模态引擎**（`newspaper_gen.py`）：
  1. 泛黄新闻纸摄影质感头版 PNG（跨平台字体适配 + 中文避头点 + 4 套 1930s 复古铜版主题画库自动匹配融纸 + 矢量铜版柱状图）；
  2. 单文件离线可筛选交互 HTML 全量版；
  3. 100% 兼容 **Gmail / QQ / 163 / Windows Outlook / Apple Mail** 的原生 MIME HTML 图文邮件正文（纯 `<table>` + 行内 CSS + CID 内联图片）；
  4. 精排纯文本回退正文。
- **零门槛自助订阅 & 模式 A 额外期刊点单**：
  - 复古报刊门户（`docs/index.html`）内置常用邮箱一键补全、拼写防手误、**OpenAlex 实时搜刊自动获取 ISSN**、一键退订弹窗；
  - 后台采用 **模式 A（公共期刊池扩容 + 个人「为您特别追踪」置顶栏）**：合并所有订阅者加追的额外期刊统一抓取并仅调用 1 次大模型，成本恒定；发信时为每位订阅者逐封隐私定制专属置顶区与一键退订链接。
- **Serverless 零成本云端运维**：GitHub Actions 负责每日抓取、排印、投递并自动同步更新 GitHub Pages 官网；配套 Cloudflare Workers（`backend/cloudflare-worker/`）提供隐私 KV 订阅库与每天 08:00 精准触发 `workflow_dispatch`。

---

## 系统架构

```mermaid
flowchart LR
  U["读者 / 手机微信"] -->|"输邮箱 + 选偏好/额外期刊"| P["复古订阅门户<br/>docs/index.html (GitHub Pages)"]
  P -->|"POST /api/subscribe"| W["Cloudflare Worker + KV<br/>(隐私存储 + 一键退订)"]
  W -->|"每天 08:00 Cron 精准触发<br/>workflow_dispatch"| GA["GitHub Actions 云端流水线"]
  GA -->|"1. 拉取活跃订阅者与自定义 ISSN 池"| W
  GA -->|"2. 并发拉取真实文献元数据"| SRC["OpenAlex 18顶刊 + 自定义池<br/>NBER RSS + 中文顶刊官网"]
  SRC -->|"3. 四维精读编译 (1次调用)"| LLM["大模型 API (kimi-k3.1-pro)"]
  LLM -->|"4. 一源四出渲染"| GEN["newspaper_gen.py<br/>PNG / 离线HTML / MIME HTML"]
  GEN -->|"5a. 逐封隐私个性化群发"| SMTP["SMTP_SSL (QQ/163/Outlook/Gmail)"]
  GEN -->|"5b. 自动回写去重与官网样报"| P
```

---

## 快速部署与复刻

### 1. 配置 GitHub Repository Secrets
在 `Settings → Secrets and variables → Actions → Repository secrets` 添加：

| Secret 名称 | 必填 | 说明 |
|---|---|---|
| `LLM_API_KEY` | 必填 | OpenAI 兼容大模型密钥（如阿里云百炼 / Gemini / DeepSeek） |
| `LLM_BASE_URL` | 可选 | 默认 `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `LLM_MODEL` | 可选 | 默认 `kimi-k3.1-pro` |
| `GMAIL_ADDRESS` | 必填 | 发件邮箱（如 `yourname@gmail.com`） |
| `GMAIL_APP_PASSWORD` | 必填 | Gmail 16 位应用专用密码 |
| `RECIPIENTS` | 可选 | 逗号分隔收件人列表（未接订阅后端时使用；不填则默认发给 `GMAIL_ADDRESS`） |
| `SUBSCRIBER_API_URL` | 可选 | 模式 A 云端订阅 Worker 根地址（见 `backend/DEPLOY.md`，**尚未部署**） |
| `SUBSCRIBER_API_TOKEN` | 可选 | 与 Worker `ADMIN_API_TOKEN` 一致的内部拉取密钥 |
| `CUSTOM_TOPICS` | 可选 | 苏格拉底选题定制 JSON（格式见 [`topics.example.json`](topics.example.json)，不填则按默认全经管均衡推送） |

### 2. 开启公开订阅门户（GitHub Pages）
在 `Settings → Pages` 将 Branch 设为 `main`、目录选 `/docs`，保存后即刻生成公开阅报与订阅网址。

### 3. 部署模式 A 订阅后端与 08:00 精准定时
详见 [`backend/DEPLOY.md`](backend/DEPLOY.md)（5 分钟完成 Cloudflare Workers + KV 部署，彻底解决 GitHub 原生 `schedule` 偶发延迟/丢单问题）。
