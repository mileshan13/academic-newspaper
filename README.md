# 学术快报 · The Academic Chronicle

> **每天早上 8:00，把中英文经济与管理顶刊精粹装订成一封 1930s 复古早报，自动送达高校经管师生邮箱。**

🌐 **在线阅报 & 免费订阅门户（GitHub Pages）**：<https://mileshan13.github.io/academic-newspaper/>

---

## 头版实拍预览

<p align="center">
  <img src="docs/assets/newspaper_sample.png" alt="学术快报复古头版实拍" width="560">
</p>

---

## 核心特性（v2.7 安全加固版 · 全量 UTD24 ∪ FT50 + 70 刊经管数据源）

- **全经管权威多源采集（61 英文顶刊 + 9 中文顶刊 + 2 大工作论文库 = 70 刊 + 2 预印本库）**：
  - **权威榜单版本与去重并集说明**：
    - **UTD24（24/24 默认全启）**：来源 UT Dallas Naveen Jindal School of Management 官方页面（<https://jsom.utdallas.edu/the-utd-top-100-business-school-research-rankings/list-of-journals>，2026-12-26 实时核验）；含 `Journal of Operations Management`（`JOpM`, `0272-6963`）与 UTD24 独有的 `INFORMS Journal on Computing`（`IJOC`, OpenAlex `issn_l 0899-1499` / Print `1091-9856`）。
    - **FT50（50/50 默认全启）**：采用 **Financial Times 2026-04-29 修订版**（自 2016-09 后首次官方更新，新增 *Academy of Management Annals*、*American Sociological Review*、*Psychological Science*，移出 *Human Relations*、*Journal of Business Ethics*、*Organization Studies*）；与 UTD24 去重并集为 **51 刊**，叠加 **10 本保留经管原刊**（含原主池已有的 *Organization Studies* 及 REStat/JEEA/JME/JPubE/JOLE/JoE/JBES/AEJ:Applied/AEJ:Policy）构成 **61 本英文主池顶刊**。
    - **两种 JOM 与 HBR 特别核验**：严格区分 *Journal of Management*（`JOM`, `0149-2063`, FT50，归入战略组织包）与 *Journal of Operations Management*（`JOpM`, `0272-6963`, UTD24 & FT50，归入运营信管包）；*Harvard Business Review*（`HBR`, `0017-8012`）在 OpenAlex `S41416626` 于 2021-07 后停止索引新文，代码已通过官方 Atom 源（`http://feeds.hbr.org/harvardbusiness`）自动桥接补齐。
  - **英文经管 61 大顶刊（OpenAlex 8 组并发批量 ISSN，每批 ≤ 10 刊防挤占 + HBR 官方 Atom）**：
    - 经济综合与计量/公共/宏观（14 刊）：AER、Econometrica、JPE、QJE、REStud、REStat、JEEA、JME、JPubE、JOLE、JoE、JBES、AEJ:Applied、AEJ:Policy；
    - 金融与会计（11 刊）：JF、JFE、RFS、JFQA、RoF、JAE、JAR、TAR、CAR、RAST、AOS；
    - 战略/组织/创业/行为/心理与社会学（19 刊）：OS、ASQ、AMJ、AMR、SMJ、JOM（*Journal of Management*）、JIBS、Research Policy、OrgStud、JMS、AMA、JBV、ETP、SEJ、JAP、OBHDP、HRM、ASR、Psychological Science；
    - 管理科学/运营/信管/营销与管理评论（17 刊）：MS、OR、POM、M&SOM、JOpM（*Journal of Operations Management*）、ISR、MISQ、IJOC（*INFORMS Journal on Computing*）、JMIS、Marketing Science、JCR、JM、JMR、JAMS、JCP、MIT SMR、HBR；
  - **预留下一梯队跨刊白名单（20 刊，与 61 本主池零重叠，默认 `expand_whitelist=false` 可按需开启）**：JEEM、Ecological Economics、JDE、JIE、RAND、AEJ:Macro、AEJ:Micro、JFI、JCF、JBF、JAPP、AJPT、Personnel Psychology、JBE（2016 FT50）、Human Relations（2016 FT50）、EJOR、Journal of Retailing、Decision Sciences、CMR、JOB；
  - **中文经管 9 大顶刊官网直连（单刊独立容错）**：《管理世界》《中国工业经济》《财贸经济》《金融研究》《经济理论与经济管理》《管理科学学报》《南开管理评论》《财经研究》《外国经济与管理》；
  - **工作论文日更双源**：**NBER Working Papers 官方 RSS** + **arXiv Economics & Quantitative Finance 官方 RSS**（`econ.GN / econ.EM / econ.TH / q-fin.EC / q-fin.MF / q-fin.GN`，单日限额防淹没顶刊）；
  - **暂未直连源如实说明**：《经济研究》（官网 502 / Vue SPA）、《经济学（季刊）》（SSL 证书不匹配/连接重置）、《世界经济》《中国管理科学》《系统工程理论与实践》（官网人机验证挑战，遵循合规原则不绕过）、《数量经济技术经济研究》《管理工程学报》《管理评论》（502/超时/404）、《会计研究》（文章详情页需会员登录）、SSRN（403）/ CEPR DP RSS（404）均暂不接入，绝不硬塞脆爬虫或假链接。
- **P1 级安全隐私与投递可靠性保障**：
  - **严格逐人隐私隔离**：公开 JSON（`docs/data/latest.json`）、公开样报图（`docs/assets/newspaper_sample.png`）与多人模式 A 共享大模型输入严禁包含任何订阅者私有选题、理由与定向追问；发信时为每位订阅者生成完全隔离的 `text/plain`、`text/html`、`briefing_today.html` 与 `newspaper_today.png`；
  - **邮箱所有权验证闭环**：订阅、画像更新与退订均须经 15 分钟单次有效链接/6 位验证码确认（含限流、冷却与防重放）；发信后端未配置验证邮件凭据时默认 fail-closed 拒绝未验证写入；
  - **并发互斥与持久化幂等**：自动 Cron 与默认 `workflow_dispatch` 禁止自动 `--force`；支持本地文件锁 + Worker 分布式锁、按 `(期号, 收件人哈希)` 持久化投递账本（绝不落盘明文邮箱）、仅重试失败项（`--retry-failed`）、Resend `Idempotency-Key` 及 SMTP 不确定态隔离（`uncertain` 不盲目自动重发）。
- **高校经管身份分层 + 6 大细分方向包契约**：
  - **3 类高校读者身份（`role`）**：`undergrad`（本科生：选题启蒙、毕设/竞赛视角与通俗导读）、`grad`（硕博研究生：顶刊识别策略、机制检验与苏格拉底追问找 Gap）、`faculty`（高校教师/研究员：细分顶刊追踪、跨刊新文与边际学术贡献）；
  - **经管 6 大细分方向包（`track_packs`，支持选 1–2 个或默认全经管均衡 `all_econ_mgmt`）**：宏观经济与公共政策（`econ_macro_policy`）、公司金融与资本市场（`finance_asset`）、战略管理与组织行为（`mgmt_org_strategy`）、会计审计与公司治理（`accounting_gov`，自动关联 JAE/JAR/TAR 白名单）、营销/运营与数智信息系统（`marketing_ops_is`，自动关联 ISR/MISQ/POM 白名单）、计量方法与因果推断（`econometrics_methods`）。
- **混合轻量版「苏格拉底 5 步选题向导」（`docs/index.html`）**：
  - 前 4 步自适应追问树（破题定锚与反直觉张力 → 反向划界生成 `exclude_terms` → 分析层面与中外情境 → 方法论与优先级）+ 第 5 步浏览器直连 OpenAlex 拉取近 2 年核心经管真实论文做 👍/👎 反向校准（零 LLM 成本、抗刷、秒开）；
  - 末轮支持可选调用 Worker `/api/topic-refine` 做轻量总结（单 IP 每日限流 5 次），未配置模型或限流时无缝降级为前端确定性规则引擎生成标准 `Topic Profile`，每位读者最多保存 3 条定制选题。
- **大模型四维深度精读 + 苏格拉底追问**：调用 OpenAI 兼容大模型（默认阿里云百炼 `kimi-k3.1-pro`）按 **「研究问题 · 数据方法 · 核心发现 · 边际启示」** 四维框架批量编译，每篇重点精读附带 1–2 条**苏格拉底式批判/延伸追问**；后置脚本强校验 URL、剔除空类占位条并复核统计口径。
- **模式 A 多人共享池 + 逐封隐私零成本个性化**：
  - 合并全部活跃订阅者的自定义期刊、细分方向包白名单补充刊与去重定制选题池（上限收敛至 12 条，每日仍仅 1 次大模型调用，成本恒定）；
  - 发信时 `personalize_html_for_subscriber()` 按每位订阅者的 `role`、`track_packs`、`custom_journals`、`custom_topics` 逐封定制身份导读语与专属置顶红标，不同订阅者之间严格隔离互不串台。
- **双发信通道（Gmail SMTP_SSL + Resend 免费层）**：
  - `send_briefing.py --provider auto | gmail | resend`（默认 `auto`）：配置 `RESEND_API_KEY` 与 `RESEND_FROM` 后自动优先走 Resend HTTP API（纯 Python 标准库，零新增三方依赖，附带 CID 内联图 + PNG/HTML 附件），未配置则沿用 Gmail SMTP_SSL。
- **一源四出复古多模态引擎 + 论文原图提取引擎**（`newspaper_gen.py` + `paper_figures.py`）：
  1. 泛黄新闻纸摄影质感头版 PNG（跨平台字体适配 + 中文避头点 + 4 套 1930s 复古铜版主题画库融纸 + 矢量铜版柱状图 + 首篇有公开原图精读的真实论文数据图）；
  2. **论文原始数据分析图提取（严格学术严谨 · 严禁重绘或臆造）**：按三路公开合法来源顺序提取原文真实 `Figure / 图` 矢量或位图插图——① 公开 PDF（OpenAlex OA `best_oa_location` / `locations`、arXiv、NBER、中文顶刊公开 PDF）；② **DOI 期刊原文落地页公开展示的 Figures / 图文摘要**（礼貌访问，遇 403/人机验证立即跳过，严格过滤封面/Logo/表格）；③ 按「精确标题 + 作者姓氏」匹配的 OpenAlex 同篇公开预印本 PDF；提取后仅做「轻度融纸复古风」（仅暖化白底、完整保留红蓝曲线与原始坐标刻度，绝不改动任何数据）；三路均无真实原图时保持干净纯文字精读，绝不代画；
  3. 单文件离线可筛选交互 HTML 全量版（PNG + HTML 严格控制在 ≤ 520 KB）；
  4. 100% 兼容 **高校 `.edu.cn` / QQ / 163 / Outlook / Apple Mail / Gmail** 的原生 MIME HTML 图文邮件正文及精排纯文本回退。

> ⚠️ **部署状态如实说明**：
> - 静态门户与每日样报自动同步已运行于 GitHub Pages（`docs/index.html` 中 `API_CONFIG` 当前留空，自动运行于「前端完整交互演示模式」）；
> - **Cloudflare Worker + KV 订阅后端（含 07:58 CST 精准定时触发与 `/api/topic-refine`）及 Resend 发信通道均已代码就绪、待部署与配置 Secret**，详见 [`backend/DEPLOY.md`](backend/DEPLOY.md)。

---

## 系统架构

```mermaid
flowchart LR
  U["高校经管师生<br/>本科 / 硕博 / 教师"] -->|"身份 + 方向包 + 苏格拉底5步选题"| P["复古订阅门户<br/>docs/index.html (GitHub Pages)"]
  P -.->|"第5步实时文献校准"| OA["OpenAlex 公开 API"]
  P -->|"POST /api/subscribe<br/>(可选 /api/topic-refine)"| W["Cloudflare Worker + KV<br/>(隐私存储 + 限流 + 一键退订)"]
  W -->|"每日 07:58 CST Cron 精准触发<br/>workflow_dispatch"| GA["GitHub Actions 云端流水线"]
  GA -->|"1. 拉取活跃读者 + 共享期刊/选题池"| W
  GA -->|"2. 并发拉取真实文献元数据"| SRC["OpenAlex 61顶刊(8批并发)+HBR Atom<br/>9中文顶刊官网 + NBER/arXiv RSS"]
  SRC -->|"3. 四维精读 + 苏格拉底追问 (1次调用)"| LLM["大模型 API (kimi-k3.1-pro)"]
  LLM -->|"4. 一源四出渲染 (PNG+HTML<=520KB)"| GEN["newspaper_gen.py"]
  GEN -->|"5a. 逐封隔离个性化群发"| MAIL["Resend API / Gmail SMTP<br/>(.edu.cn / QQ / 163 / Gmail)"]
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
| `GMAIL_ADDRESS` | Gmail 通道必填 | 发件邮箱（如 `yourname@gmail.com`） |
| `GMAIL_APP_PASSWORD` | Gmail 通道必填 | Gmail 16 位应用专用密码 |
| `RESEND_API_KEY` | Resend 通道可选 | Resend API Key（**代码已就绪、待配置 Secret**；与 `RESEND_FROM` 同配时 `--provider auto` 自动优先走 Resend） |
| `RESEND_FROM` | Resend 通道可选 | 已验证域名的发件地址（如 `briefing@yourdomain.com`） |
| `RECIPIENTS` | 可选 | 逗号分隔收件人列表（未接订阅后端时使用；不填则默认发给发件人本人） |
| `SUBSCRIBER_API_URL` | 可选 | Cloudflare Worker 根地址（**代码已就绪、待部署**，见 [`backend/DEPLOY.md`](backend/DEPLOY.md)） |
| `SUBSCRIBER_API_TOKEN` | 可选 | 与 Worker `ADMIN_API_TOKEN` 一致的内部拉取密钥 |
| `CUSTOM_TOPICS` | 可选 | 本地/单人苏格拉底定制选题 JSON（格式见 [`topics.example.json`](topics.example.json)，可与云端选题池自动合并去重） |

### 2. 开启公开订阅门户（GitHub Pages）
在 `Settings → Pages` 将 Branch 设为 `main`、目录选 `/docs`，保存后即刻生成公开阅报与订阅网址。

### 3. 部署 Cloudflare Worker 后端与 Resend 发信通道
详见 [`backend/DEPLOY.md`](backend/DEPLOY.md)（按顺序 5 分钟完成 KV 建库、Secrets 注入、回填 `API_CONFIG` 与 07:58 CST 精准定时验证）。
