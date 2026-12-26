# 更新日志 · Changelog

## 2026-12-26 — v2.8「UTD24 ∪ FT50(2026修订版) 全量默认启用 + 三项 P1 安全与可靠性加固」

完成两个独立里程碑升级（均已通过回归测试与实测核验，暂未推送远端、未部署 Cloudflare、未真实发信）：

- **阶段一 · 三项 P1 审查修复（隐私隔离 + 邮箱所有权验证 + 并发与幂等投递）**：
  - **P1-1 严格逐人隐私隔离**：`fetch_and_summarize.py` 与 `newspaper_gen.py` 新增 `build_public_edition()` / `sanitize_public_edition()`，确保 `docs/data/latest.json`、`docs/assets/newspaper_sample.png` 与多人模式 A 共享大模型 Prompt 零外泄任何用户私密选题、关联理由与定向追问；`send_briefing.py` 新增 `build_subscriber_edition()`、`personalize_plain_for_subscriber()` 与 `prepare_subscriber_message_bundle()`，使每位订阅者的 `text/plain`、`text/html`、`briefing_today.html` 与 `newspaper_today.png` 全面隔离；
  - **P1-2 邮箱所有权验证闭环**：`backend/cloudflare-worker/worker.js` 与 `docs/index.html` 全面上线 15 分钟一次性令牌 + 6 位验证码（SHA-256 哈希存储、5 次试错作废、IP/邮箱限流与 60s 冷却、防重放 410、未配发信凭据默认 fail-closed 503），邮件底部退订链接升级为每期 7 天单次有效令牌；
  - **P1-3 并发互斥与投递幂等**：`.github/workflows/daily_briefing.yml` 取消自动 `--force`，引入 workflow 级 `concurrency` 互斥与显式 `force_regenerate` / `retry_failed_only` 开关；`send_briefing.py` 新增本地文件锁 + Worker KV 分布式锁、按 `(期号, 收件人哈希)` 持久化投递账本（`delivery_ledger.json` 零明文邮箱）、`--retry-failed` 单独重试、Resend `Idempotency-Key` 与 SMTP `uncertain` 不确定态安全隔离。
- **阶段二 · UTD24 ∪ FT50（2026-04-29 修订版）全量默认启用（40 刊 → 61 英文主池刊 + 9 中文顶刊）**：
  - **权威版本与来源**：UTD24（24/24，UT Dallas Naveen Jindal School of Management 官方页 2026-12-26 实测核验）与 FT50（50/50，Financial Times 2026-04-29 修订版，新增 AMA / ASR / Psychological Science，移出 Human Relations / JBE / Organization Studies）；去重并集 51 刊 + 10 本保留原刊（含原主池已有的 *Organization Studies* 及 REStat/JEEA/JME/JPubE/JOLE/JoE/JBES/AEJ）= **61 本英文主池顶刊**（分 8 组并发查 OpenAlex，单批 ≤ 10 刊）；
  - **关键刊物核验与桥接**：明确区分 *Journal of Management*（`JOM`, `0149-2063`, FT50）与 *Journal of Operations Management*（`JOpM`, `0272-6963`, UTD24 & FT50）并消除方向包刊名子串误匹配；核实 *INFORMS Journal on Computing*（`IJOC`, UTD24 独有）OpenAlex `issn_l=0899-1499` 并建立 `1091-9856 / 1526-5528` 别名归一化与 INFORMS 代码库标题过滤；针对 *Harvard Business Review*（`0017-8012`）OpenAlex 2021-07 后停更的索引限制，新增官方 Atom 桥接 `fetch_hbr_atom()`；
  - **全链路同步与测试**：同步升级 `fetch_and_summarize.py`、`send_briefing.py`、`backend/cloudflare-worker/worker.js`、`docs/index.html`（70 刊名录墙、6 大方向包、61 刊 OpenAlex 校准列表与非主池热门加追）、`EXPANDED_WHITELIST_ISSNS`（刷新为 20 本非重叠下一梯队刊，含 2016 FT50 移出的 HR/JBE），并新增 `tests/test_utd24_ft50_inventory.py`。

## 2026-12-25 — v2.7「重点精读论文原始数据分析图提取引擎（严格学术严谨版）」

为重点精读（`leads` 3 篇）新增**仅限论文真实原图**的 PDF 自动提取与轻度融纸排版能力，严守学术严谨原则（严禁代码重绘或臆造任何数据图，严格满足 PNG + HTML ≤ 520 KB 上限）：

- **新增 `paper_figures.py` 原文真图提取引擎（宁缺毋滥、零代画）**：
  - `fetch_and_summarize.py` 同步采集 OpenAlex（`best_oa_location` / `primary_location` / `locations[]`）、arXiv、NBER 与中文顶刊官网的公开 PDF 直链；
  - 对入选 `leads` 论文按三路公开合法来源提取真实原图：① 原文公开 PDF（`pymupdf` 矢量/位图提取）；② **DOI 期刊原文落地页公开展示的 `<figure>` / 图文摘要**（礼貌访问，遇反爬/403 立即跳过，严格校验图注、分辨率与浅色数据图画布特征，杜绝抓入封面/Logo，角标如实标为 `DOI原图`）；③ 按「精确标题 + 作者姓氏」匹配的 OpenAlex 同篇公开预印本 PDF（角标标为 `预印本原图`）；
  - 使用 `pymupdf` 定位 `Figure / Fig. / 图N` 图注及相邻矢量绘图簇（兼容 Stata/R/LaTeX 矢量图）与位图区域，自动避开 `Table / 表`，裁剪去白边后仅做「轻度融纸复古风」色彩映射（白底染为旧纸色、完整保留原始曲线色彩与坐标刻度，绝不改动任何数据）；
  - **无公开 PDF 或 PDF 中无可提取真实原图时，直接保持干净的纯文字精读排版，绝不重绘、合成或补画任何替代图**。
- **全版面与双通道投递集成**：
  - 邮件原生 HTML（`email_gmail.html`）与离线交互 HTML（`briefing_today.html`）仅为成功提取到真实原图的精读篇目展示原图、来源角标（`论文原图` / `预印本原图`）与原图注；
  - 复古头版 PNG（`newspaper_today.png`）在右栏为首篇有真实原图的精读展示 1 张完整等比缩放原图（绝不裁切坐标轴）；
  - `send_briefing.py` 新增 `discover_lead_figure_cids()`，按邮件正文实际引用的 `cid:lead_fig_N` 动态注入 Gmail SMTP MIME 与 Resend HTTP API 内联附件。

## 2026-12-25 — v2.6「中英文经管顶刊与工作论文数据源全维度扩充（40 英文 + 9 中文 + NBER/arXiv）」

面向全国高校经管 6 大细分方向，完成全部数据源实测验证与结构化扩充（每日仍只调用 **1 次**大模型，暂未推送远端、暂未部署 Cloudflare）：

- **英文经管顶刊主池扩充（18 刊 → 40 刊，OpenAlex 5 组并发批量 ISSN，每批 ≤ 10 刊防挤占）**：
  - 全部 40 本主池刊与 20 本下一梯队白名单刊均经 OpenAlex 真实 API 逐一实测确认 2025–2026 论文返回与 ISSN 准确度；
  - 经济与计量/宏观/公共/劳动（14 刊）：原有 5 大刊 + 新增 REStat、JEEA、JME、JPubE、JOLE、JoE、JBES、AEJ:Applied、AEJ:Policy；
  - 金融与会计（7 刊）：原有金融 3 刊 + 补齐 JFQA 与会计三大刊 JAE、JAR、TAR 升入默认主池；
  - 管理/战略/营销/运营/信管/创新（19 刊）：原有 10 刊 + 补齐 JM、JMR、ISR、MISQ、POM、M&SOM、JIBS、RP、OrgStud；
  - 下一梯队跨刊白名单 `EXPANDED_WHITELIST_ISSNS` 同步升级为 20 本 FT50/交叉学科刊（RoF、CAR、RAST、JEEM、EcoEcon、JDE、JIE、RAND、AEJ:Macro/Micro、JBV、ETP、JOpM、JAP、PPsych、JMIS、JMS、JBE、JAMS、AMA），与主池零重叠且默认关闭预留。
- **中文经管顶刊官网直连扩充（2 刊 → 9 刊，全部实测 HTTP 200 且公开直达摘要页）**：
  - 抽象通用 AJCASS / Magtech / SUFE 解析器并加单刊隔离容错，实测稳定直连：《管理世界》《中国工业经济》《财贸经济》《金融研究》《经济理论与经济管理》《管理科学学报》《南开管理评论》（官方 JSON 接口）《财经研究》《外国经济与管理》；
  - **实测受限暂不接入（零脆爬虫原则）**：《经济研究》（502 / Vue SPA）、《经济学（季刊）》（SSL/连接重置）、《世界经济》《中国管理科学》《系统工程理论与实践》（官网人机验证挑战，不绕过）、《数量经济技术经济研究》《管理工程学报》《管理评论》（502/超时/404）、《会计研究》（详情页需登录）。
- **工作论文日更双源（NBER RSS + arXiv Econ & Q-Fin 官方 RSS）**：
  - 新增 `fetch_arxiv_econ_qfin_rss()` 覆盖 `econ.GN / econ.EM / econ.TH / q-fin.EC / q-fin.MF / q-fin.GN`，并在 `select_and_rank_candidates()` 中对 arXiv 设单日上限 3 篇、NBER 上限 5 篇，避免工作论文淹没顶刊；SSRN（403）与 CEPR DP RSS（404）实测不可达已放弃。
- **全链路对齐**：同步更新 `fetch_and_summarize.py`、`send_briefing.py`、`backend/cloudflare-worker/worker.js`、`docs/index.html`（覆盖清单、6 大方向包描述、第 5 步 OpenAlex 40 刊校准列表与热门加追胶囊）及自动化测试。

## 2026-12-25 — v2.5「高校经管种子推广版：身份分层 + 6 大方向包 + 苏格拉底 5 步向导 + 双发信通道」

本期面向全国高校经管院系（50–200 人种子推广阶段）完成前后端、云端共享池与双发信通道的**完整代码升级**（其中 Cloudflare Worker 后端与 Resend 发信通道为**代码已就绪、待部署/待配置 Secret**）：

- **统一高校身份分层 + 经管 6 大细分方向包契约**：
  - 在公开门户（`docs/index.html`）、Cloudflare Worker（`backend/cloudflare-worker/worker.js`）、云端抓取（`fetch_and_summarize.py`）与个性化发信（`send_briefing.py`）全链路对齐 3 类高校读者身份（`undergrad` / `grad` / `faculty`）与 6 大经管细分方向包（`econ_macro_policy` / `finance_asset` / `mgmt_org_strategy` / `accounting_gov` / `marketing_ops_is` / `econometrics_methods`，默认 `all_econ_mgmt` 全经管均衡）。
- **公开门户升级（`docs/index.html`）**：
  - 新增高校读者身份单选卡（实时预览对应导读视角）、经管 6 大方向包快捷点选（最多 2 个，与 OpenAlex 实时搜刊共存），邮箱补全显式支持 `.edu.cn` 并补齐 `@foxmail.com` 及 `.edu.cm/.edu.con` 拼写纠错；
  - 新增**混合轻量版「苏格拉底 5 步选题向导」**：1–4 步自适应追问树（破题定锚与反直觉张力、反向划界排除噪音、分析层面与中外情境、方法论与优先级）+ 第 5 步浏览器直连 OpenAlex 拉取近 2 年核心经管真实文献做 👍/👎 反向校准（零 LLM 成本）；支持末轮可选调用 `/api/topic-refine`，无后端 Key 或限流时无缝使用前端确定性规则生成 `Topic Profile`；最多保存 3 个定制选题；
  - `API_CONFIG` 未配置时继续保持清晰的「前端完整交互演示模式」，绝不假装已接通线上后端。
- **Cloudflare Worker 后端升级（`backend/cloudflare-worker/` · 代码已就绪、待部署）**：
  - `/api/subscribe` 严格校验 `role`、`track_packs`（≤2）、`custom_journals`（≤5）、`custom_topics`（≤3 且限制单字段与总长度防 KV 滥用）；
  - `/api/internal/subscribers` 升级返回含身份与选题的活跃订阅者列表、合并方向包白名单补充刊的 `custom_journal_pool`，以及按热度与优先级收敛至最多 12 条的 `custom_topic_pool`；
  - 新增 `/api/topic-refine` 末轮可选轻量精炼接口（KV 单 IP 每日限流 5 次，超限返回 HTTP 429 + `{fallback: true}`，未配置 `REFINE_LLM_API_KEY` 直接返回 `{ok: true, fallback: true}`）；
  - `wrangler.toml` Cron 调整为 `58 23 * * *`（北京时间每日 07:58，预留 2 分钟运行时间确保 08:00 前送达早八收件箱）；同步升级 [`backend/DEPLOY.md`](backend/DEPLOY.md)。
- **云端共享池与双发信通道（`fetch_and_summarize.py` + `send_briefing.py` + `.github/workflows/daily_briefing.yml`）**：
  - `fetch_and_summarize.py` 同步拉取并合并去重 `custom_topic_pool` 与方向包白名单补充刊（会计 JAE/JAR/TAR、营销信息系统 ISR/MISQ/POM），仍维持每日 1 次大模型调用；
  - `send_briefing.py` 升级 `personalize_html_for_subscriber()` 实现逐封零成本个性化（身份导读语 + 定制选题红标 + 自定义期刊 + 细分方向包专属置顶），多人场景下严格隔离不同订阅者的私有选题互不串台且不重复堆叠；
  - 新增 `--provider auto | gmail | resend` 双发信通道，纯标准库实现 Resend `/emails` HTTP API 投递（支持 CID 内联图 + PNG/HTML 附件），并在工作流中预留 `RESEND_API_KEY` 与 `RESEND_FROM` 可选 Secret（**代码已就绪、待配置 Secret**）。

---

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

---

## 2026-12-09 — v2.0「复古订阅门户 + 模式 A 架构」

本期把快讯从「本机定时推送」升级为「公开订阅 + 云端零成本运维」的**完整实现代码**；其中 Cloudflare 后端**代码已就绪、待部署接入**：

- **复古报刊订阅门户**（`docs/index.html`，GitHub Pages 在线阅报）：常用邮箱一键补全、拼写防手误、OpenAlex 实时搜刊自动获取 ISSN、一键退订。
- **模式 A 架构**：公共期刊池扩容 + 个人「为您特别追踪」置顶栏；合并全部订阅者加追的额外期刊统一抓取、仅调用 1 次大模型，成本恒定；发信时逐封隐私定制专属置顶区与一键退订链接。
- **Cloudflare Workers + KV 后端**（`backend/cloudflare-worker/`，**代码已就绪、尚未部署**）：隐私 KV 订阅库 + 精准触发 `workflow_dispatch`，解决 GitHub 原生 `schedule` 偶发延迟/丢单问题。
- **隐私与安全**：公开仓库完成脱敏（零个人邮箱/密钥）；订阅者真实邮箱经 GitHub Secrets（`RECIPIENTS`）注入；`sent_dates` 当日幂等锁 + 错峰双保险定时（07:37 / 08:17 CST）。

详见 [`README.md`](README.md) 与 [`backend/DEPLOY.md`](backend/DEPLOY.md)。
