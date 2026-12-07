# 学术快报 · GitHub Actions 云端每日自动推送

每天 **北京时间 08:00** 由 GitHub Actions 云端自动运行（关电脑、不开 Orca、无需代理）：
1. 实时抓取 **18 本英文经管顶刊（Crossref API）+ 10 本中文经管顶刊（OpenAlex API）+ NBER 最新工作论文（RSS）**；
2. 基于 `sent_history.json` 自动去重，绝不重复推送；
3. 调用 OpenAI 兼容大模型（默认阿里云百炼 `kimi-k3.1-pro`）按全经管均衡原则生成四维深度精读、跨刊趋势观察与学术微栏，并自动匹配 1930s 复古铜版主题插画；
4. 排印复古老报纸头版 PNG + 离线交互 HTML + 兼容 Gmail/QQ/163/Outlook 的原生 HTML 图文邮件，逐封隐私发送给 `recipients.json` 中全部启用邮箱。

## GitHub Secrets 配置（Settings → Secrets and variables → Actions）

| Secret 名称 | 示例 / 说明 |
|---|---|
| `LLM_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `LLM_API_KEY` | 你的大模型 API Key（绝不写入代码） |
| `LLM_MODEL` | `kimi-k3.1-pro` |
| `GMAIL_ADDRESS` | `mileshan13@gmail.com` |
| `GMAIL_APP_PASSWORD` | Gmail 16 位应用专用密码 |

## 管理订阅者（支持任意 QQ / 163 / Outlook / 校园 / Gmail 邮箱）
- 直接在 GitHub 网页编辑 `recipients.json` 增删邮箱，或本地运行 `python manage_recipients.py add xxx@qq.com` 后推送即可。
- 也可在仓库 **Actions → 每日学术快讯自动推送 → Run workflow** 随时一键手动补发或演练。
