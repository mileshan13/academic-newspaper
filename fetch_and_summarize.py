# -*- coding: utf-8 -*-
"""学术快报 · 云端自动抓取与大模型精读管线（GitHub Actions 专用 / 跨平台）
数据源（全经管四线均衡 · 零 429 限流）：
1. 英文经济/金融 8 大顶刊：OpenAlex 批量 ISSN 接口（单次请求，零限流，含真实 DOI 与摘要）
2. 英文管理学 10 大顶刊：OpenAlex 批量 ISSN 接口（单次请求，零限流，含真实 DOI 与摘要）
3. 中文经管顶刊：直连《中国工业经济》与《管理科学学报》官方目录及摘要页（自动抓最新卷期与直达链接）
4. 工作论文日更：NBER 官方 RSS（https://www.nber.org/rss/new.xml）
5. 基于 sent_history.json 自动去重，调用 OpenAI 兼容大模型（默认 DashScope kimi-k3.1-pro）
   生成 v4.1 老报纸全经管均衡版 newspaper_content.json，自动匹配 1930s 复古铜版主题插画。
"""
import argparse
import concurrent.futures
import datetime
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

BASE = os.path.dirname(os.path.abspath(__file__))
HISTORY_PATH = os.path.join(BASE, "sent_history.json")
SUBSCRIBERS_CACHE_PATH = os.path.join(BASE, "active_subscribers.json")
OUT_JSON = os.path.join(BASE, "newspaper_content.json")

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
OA_MAILTO = (os.environ.get("GMAIL_ADDRESS") or "").strip() or "academic-briefing@users.noreply.github.com"

# 英文经济学/金融 8 大顶刊（OpenAlex 批量 ISSN）
ECON_FIN_ISSN_MAP = {
    "0002-8282": ("American Economic Review", "AER"),
    "0012-9682": ("Econometrica", "Econometrica"),
    "0022-3808": ("Journal of Political Economy", "JPE"),
    "0033-5533": ("Quarterly Journal of Economics", "QJE"),
    "0034-6527": ("Review of Economic Studies", "REStud"),
    "0022-1082": ("Journal of Finance", "JF"),
    "0304-405X": ("Journal of Financial Economics", "JFE"),
    "0893-9454": ("Review of Financial Studies", "RFS"),
}

# 英文管理学 10 大顶刊（OpenAlex 批量 ISSN）
MGMT_ISSN_MAP = {
    "0025-1909": ("Management Science", "MS"),
    "1047-7039": ("Organization Science", "OS"),
    "0001-8392": ("Administrative Science Quarterly", "ASQ"),
    "0001-4273": ("Academy of Management Journal", "AMJ"),
    "0363-7425": ("Academy of Management Review", "AMR"),
    "0143-2095": ("Strategic Management Journal", "SMJ"),
    "0149-2063": ("Journal of Management", "JOM"),
    "0030-364X": ("Operations Research", "OR"),
    "0732-2399": ("Marketing Science", "MktSci"),
    "0093-5301": ("Journal of Consumer Research", "JCR"),
}

# 预置 1930s 复古铜版主题画库
ILLUSTRATION_THEMES = {
    "ai_tech": {
        "file": "illustrations/ai_tech.jpg",
        "desc": "AI、大模型、数字化转型、算法协同与科技创新议题",
        "default_caption": "图：人机协同共绘数智创新图景（复古铜版画）",
    },
    "finance_capital": {
        "file": "illustrations/finance_capital.jpg",
        "desc": "金融市场、美元资产、货币政策、IPO融资与资本配置议题",
        "default_caption": "图：全球资本权衡与金融枢纽图景（复古铜版画）",
    },
    "org_strategy": {
        "file": "illustrations/org_strategy.jpg",
        "desc": "公司治理、组织架构、战略管理、高管团队与激励制度议题",
        "default_caption": "图：组织博弈与现代公司治理图景（复古铜版画）",
    },
    "macro_industry": {
        "file": "illustrations/macro_industry.jpg",
        "desc": "宏观经济、国际贸易、全球供应链、产业升级与绿色能源议题",
        "default_caption": "图：全球贸易脉络与产业转型图景（复古铜版画）",
    },
}

SKIP_TITLE_PATTERNS = re.compile(
    r"^(front matter|back matter|editorial board|table of contents|issue information|"
    r"corrigendum|erratum|retraction|acknowledgment|acknowledgement|index to volume|"
    r"masthead|cover image|list of reviewers|referees|announcement|call for papers|"
    r"service awards|book review|errata|issue editorial|forthcoming)",
    re.IGNORECASE,
)


def bj_now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))


def clean_html_text(raw):
    if not raw:
        return ""
    txt = re.sub(r"<[^>]+>", " ", raw)
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def http_get_json(url, timeout=22):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def http_get_text(url, timeout=18):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def decode_openalex_abstract(inv_idx):
    if not isinstance(inv_idx, dict) or not inv_idx:
        return ""
    words = {}
    for word, positions in inv_idx.items():
        for pos in positions:
            words[pos] = word
    return " ".join(words[k] for k in sorted(words))[:900]


def fetch_openalex_batch(issn_map, category, per_page=35):
    issns = "|".join(issn_map.keys())
    year = bj_now().year
    url = (
        f"https://api.openalex.org/works?"
        f"filter=primary_location.source.issn:{issns},publication_year:{year-1}-{year}"
        f"&sort=publication_date:desc&per-page={per_page}&mailto={OA_MAILTO}"
    )
    items = []
    try:
        data = http_get_json(url, timeout=25)
        for w in data.get("results", []):
            title = clean_html_text(w.get("title") or w.get("display_name") or "")
            if not title or len(title) < 10 or SKIP_TITLE_PATTERNS.search(title):
                continue
            authors = []
            for au in (w.get("authorships") or [])[:5]:
                nm = ((au.get("author") or {}).get("display_name") or "").strip()
                if nm:
                    authors.append(nm)
            if not authors:
                continue
            src = (w.get("primary_location") or {}).get("source") or {}
            src_issns = src.get("issn") or ([src.get("issn_l")] if src.get("issn_l") else [])
            j_name = src.get("display_name") or ""
            j_abbr = j_name
            matched_issn = (src.get("issn_l") or (src_issns[0] if src_issns else "") or "").upper()
            for s_issn in src_issns:
                if s_issn in issn_map:
                    j_name, j_abbr = issn_map[s_issn]
                    matched_issn = s_issn.upper()
                    break
            doi_url = (w.get("doi") or "").strip()
            landing = ((w.get("primary_location") or {}).get("landing_page_url") or "").strip()
            paper_url = doi_url or landing
            if not paper_url:
                continue
            pub_date = (w.get("publication_date") or "").strip() or f"{year}-01-01"
            ym = pub_date[:7].replace("-", ".")
            abstract = decode_openalex_abstract(w.get("abstract_inverted_index"))
            items.append(
                {
                    "category": category,
                    "journal": j_name,
                    "journal_abbr": j_abbr,
                    "journal_issn": matched_issn,
                    "source_label": f"{j_abbr} {ym}",
                    "title": title,
                    "authors": " · ".join(authors[:4]) + (" 等" if len(authors) > 4 else ""),
                    "abstract": abstract,
                    "url": paper_url,
                    "doi": doi_url.replace("https://doi.org/", "") if doi_url.startswith("https://doi.org/") else paper_url,
                    "date": pub_date,
                }
            )
    except Exception as exc:
        print(f"[WARN] OpenAlex batch {category} failed: {exc}", file=sys.stderr)
    return items


def fetch_nber_rss(limit=14):
    items = []
    try:
        xml_txt = http_get_text("https://www.nber.org/rss/new.xml", timeout=20)
        root = ET.fromstring(xml_txt)
        for item in root.findall(".//item")[:limit]:
            raw_title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc = clean_html_text(item.findtext("description") or "")
            if not raw_title or not link:
                continue
            title = raw_title
            authors = "NBER Authors"
            if " -- by " in raw_title:
                title, authors = raw_title.split(" -- by ", 1)
                authors = " · ".join(p.strip() for p in re.split(r",|\band\b", authors) if p.strip())[:80]
            m = re.search(r"/papers/(w\d+)", link)
            wp_id = m.group(1) if m else "WP"
            items.append(
                {
                    "category": "working_papers",
                    "journal": "NBER Working Papers",
                    "journal_abbr": "NBER",
                    "source_label": f"NBER {wp_id}",
                    "title": title.strip(),
                    "authors": authors.strip(),
                    "abstract": desc[:850],
                    "url": link,
                    "doi": wp_id,
                    "date": bj_now().strftime("%Y-%m-%d"),
                }
            )
    except Exception as exc:
        print(f"[WARN] NBER RSS failed: {exc}", file=sys.stderr)
    return items


def fetch_cie_cn(limit=8):
    """直连《中国工业经济》官网抓最新卷期真实论文与摘要。"""
    items = []
    base = "https://ciejournal.ajcass.com"
    try:
        body = http_get_text(base + "/", timeout=15)
        raw_links = re.findall(r'<a[^>]+href="(/Magazine/Show\?id=\d+)"[^>]*>(.*?)</a>', body, re.S)
        seen = set()
        picked = []
        for href, text in raw_links:
            t = clean_html_text(text)
            if not t or "下载" in t or len(t) < 7 or href in seen:
                continue
            seen.add(href)
            picked.append((base + href, t))
            if len(picked) >= limit:
                break

        for url, title in picked:
            authors = "《中国工业经济》作者"
            abstract = ""
            issue_label = f"《中国工业经济》{bj_now().year}年"
            try:
                pg = http_get_text(url, timeout=12)
                m_abs = re.search(r"摘要[：:]\s*</[^>]+>\s*<[^>]+>(.*?)</", pg, re.S) or re.search(
                    r'class="[^"]*abs[^"]*"[^>]*>(.*?)</', pg, re.S | re.I
                )
                if m_abs:
                    abstract = clean_html_text(m_abs.group(1))[:700]
                m_meta_desc = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', pg, re.I)
                if not abstract and m_meta_desc:
                    abstract = clean_html_text(m_meta_desc.group(1))[:700]
                m_au = re.search(r'<meta[^>]+name="citation_author"[^>]+content="([^"]+)"', pg, re.I)
                if m_au:
                    authors = clean_html_text(m_au.group(1))
                m_iss = re.search(r"(202\d)\s*年\s*第?\s*(\d{1,2})\s*期", pg)
                if m_iss:
                    issue_label = f"《中国工业经济》{m_iss.group(1)}年第{int(m_iss.group(2))}期"
            except Exception:
                pass
            items.append(
                {
                    "category": "cn_top",
                    "journal": "《中国工业经济》",
                    "journal_abbr": "《中国工业经济》",
                    "source_label": issue_label,
                    "title": title,
                    "authors": authors,
                    "abstract": abstract,
                    "url": url,
                    "doi": url,
                    "date": bj_now().strftime("%Y-%m-%d"),
                }
            )
    except Exception as exc:
        print(f"[WARN] 中国工业经济 fetch failed: {exc}", file=sys.stderr)
    return items


def fetch_jmsc_cn(limit=8):
    """直连《管理科学学报》官网抓最新卷期真实论文与摘要。"""
    items = []
    base = "https://jmsc.tju.edu.cn"
    try:
        body = http_get_text(base + "/", timeout=15)
        raw_links = re.findall(r'<a[^>]+href="([^"]*article/abstract/\d+)"[^>]*>(.*?)</a>', body, re.S)
        seen = set()
        picked = []
        for href, text in raw_links:
            t = clean_html_text(text)
            if not t or len(t) < 7 or not re.search(r"[\u4e00-\u9fff]{5,}", t):
                continue
            full_url = href if href.startswith("http") else f"{base}/{href.lstrip('/')}"
            if full_url in seen:
                continue
            seen.add(full_url)
            picked.append((full_url, t))
            if len(picked) >= limit:
                break

        for url, title in picked:
            authors = "《管理科学学报》作者"
            abstract = ""
            issue_label = f"《管理科学学报》{bj_now().year}年"
            try:
                pg = http_get_text(url, timeout=12)
                au_list = re.findall(r'<meta[^>]+name="citation_author"[^>]+content="([^"]+)"', pg, re.I)
                if au_list:
                    authors = " · ".join(clean_html_text(a) for a in au_list[:4])
                m_abs = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', pg, re.I)
                if m_abs:
                    abstract = clean_html_text(m_abs.group(1))[:700]
                m_id = re.search(r"/abstract/(202\d)(\d{2})\d+", url)
                if m_id:
                    issue_label = f"《管理科学学报》{m_id.group(1)}年第{int(m_id.group(2))}期"
            except Exception:
                pass
            items.append(
                {
                    "category": "cn_top",
                    "journal": "《管理科学学报》",
                    "journal_abbr": "《管理科学学报》",
                    "source_label": issue_label,
                    "title": title,
                    "authors": authors,
                    "abstract": abstract,
                    "url": url,
                    "doi": url,
                    "date": bj_now().strftime("%Y-%m-%d"),
                }
            )
    except Exception as exc:
        print(f"[WARN] 管理科学学报 fetch failed: {exc}", file=sys.stderr)
    return items


def load_history():
    if os.path.exists(HISTORY_PATH):
        try:
            with open(HISTORY_PATH, encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            pass
    return {"last_issue": 4, "sent_keys": [], "sent_dates": []}


def save_history(hist, new_keys, date_iso, issue_num):
    seen = list(hist.get("sent_keys") or [])
    for k in new_keys:
        if k and k not in seen:
            seen.append(k)
    hist["sent_keys"] = seen[-1200:]
    hist["last_issue"] = issue_num
    dates = list(hist.get("sent_dates") or [])
    if date_iso not in dates:
        dates.append(date_iso)
    hist["sent_dates"] = dates[-90:]
    with open(HISTORY_PATH, "w", encoding="utf-8") as fh:
        json.dump(hist, fh, ensure_ascii=False, indent=2)


def item_dedup_key(item):
    doi = (item.get("doi") or "").strip().lower()
    if doi:
        return doi
    url = (item.get("url") or "").strip().lower()
    if url:
        return url
    return re.sub(r"\W+", "", (item.get("title") or "").lower())[:60]


def pull_remote_subscribers():
    """模式 A：从云端订阅 API 拉取活跃读者与去重后的自定义期刊池（未配置时优雅跳过）。"""
    api_base = (os.environ.get("SUBSCRIBER_API_URL") or "").strip().rstrip("/")
    api_token = (os.environ.get("SUBSCRIBER_API_TOKEN") or "").strip()
    if not api_base or not api_token:
        return [], {}
    url = f"{api_base}/api/internal/subscribers"
    try:
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {api_token}", "User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        subs = data.get("subscribers") or []
        custom_map = {}
        default_issns = set(ECON_FIN_ISSN_MAP.keys()) | set(MGMT_ISSN_MAP.keys())
        for item in data.get("custom_journal_pool") or []:
            issn = (item.get("issn") or "").strip().upper()
            name = (item.get("name") or "").strip()
            if issn and name and issn not in default_issns:
                custom_map[issn] = (name, name[:18])
        with open(SUBSCRIBERS_CACHE_PATH, "w", encoding="utf-8") as fh:
            json.dump({"api_base": api_base, "subscribers": subs}, fh, ensure_ascii=False, indent=2)
        print(f"      已同步云端订阅名单：{len(subs)} 位读者，额外加追期刊 {len(custom_map)} 种")
        return subs, custom_map
    except Exception as exc:
        print(f"[WARN] 拉取云端订阅名单失败（将回退本地/Secret 配置）: {exc}", file=sys.stderr)
        return [], {}


def fetch_all_candidates(sent_keys, custom_issn_map=None):
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [
            pool.submit(fetch_openalex_batch, ECON_FIN_ISSN_MAP, "econ_fin", 35),
            pool.submit(fetch_openalex_batch, MGMT_ISSN_MAP, "mgmt", 35),
            pool.submit(fetch_nber_rss, 14),
            pool.submit(fetch_cie_cn, 8),
            pool.submit(fetch_jmsc_cn, 8),
        ]
        if custom_issn_map:
            # 模式 A 公共期刊池扩容：把所有订阅者加追的额外期刊一次性批量拉回
            futs.append(pool.submit(fetch_openalex_batch, custom_issn_map, "mgmt", 20))
        all_items = []
        for fut in concurrent.futures.as_completed(futs):
            try:
                all_items.extend(fut.result() or [])
            except Exception:
                pass

    sent_set = set(sent_keys or [])
    dedup = []
    local_seen = set()
    for it in all_items:
        k = item_dedup_key(it)
        if not k or k in sent_set or k in local_seen:
            continue
        local_seen.add(k)
        dedup.append(it)

    custom_issns = set((custom_issn_map or {}).keys())
    by_cat = {"econ_fin": [], "mgmt": [], "cn_top": [], "working_papers": []}
    for it in dedup:
        by_cat.setdefault(it["category"], []).append(it)
    for cat in by_cat:
        # 优先保留用户自定义加追的期刊，其次按日期和摘要完整性倒序
        by_cat[cat].sort(
            key=lambda x: ((x.get("journal_issn") or "") in custom_issns, x.get("date") or "", bool(x.get("abstract"))),
            reverse=True,
        )

    selected_pool = []
    for cat, cap in [("econ_fin", 12), ("mgmt", 14), ("cn_top", 10), ("working_papers", 10)]:
        per_j = {}
        for it in by_cat[cat]:
            j = it["journal_abbr"]
            max_per_j = 5 if cat == "cn_top" else 3
            if per_j.get(j, 0) >= max_per_j:
                continue
            per_j[j] = per_j.get(j, 0) + 1
            selected_pool.append(it)
            if sum(1 for x in selected_pool if x["category"] == cat) >= cap:
                break
    return selected_pool


def format_weekday_zh(dt):
    wmap = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    stems = "甲乙丙丁戊己庚辛壬癸"
    branches = "子丑寅卯辰巳午未申酉戌亥"
    gz = stems[(dt.year - 4) % 10] + branches[(dt.year - 4) % 12] + "年"
    seasons = {
        1: "仲冬", 2: "孟春", 3: "仲春", 4: "暮春", 5: "孟夏", 6: "仲夏",
        7: "季夏", 8: "孟秋", 9: "仲秋", 10: "季秋", 11: "孟冬", 12: "仲冬",
    }
    return f"{wmap[dt.weekday()]} · {gz}{seasons[dt.month]}"


def call_llm(base_url, api_key, model, system_prompt, user_prompt):
    endpoint = base_url.rstrip("/") + "/chat/completions"
    base_payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": 8192,
    }
    # 阿里云百炼 kimi-k3/qwen3 等推理模型支持 enable_thinking=False，既避免思考过程占满输出上限又提速 5 倍；
    # 若更换为其他 OpenAI 兼容服务商不识别该参数，自动回退标准 payload。
    attempts = []
    if "dashscope" in base_url.lower() or "kimi-k" in model.lower():
        p1 = dict(base_payload, enable_thinking=False)
        attempts.append(p1)
    attempts.append(base_payload)

    last_err = None
    for payload in attempts:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": USER_AGENT,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=240) as resp:
                raw = json.loads(resp.read().decode("utf-8", errors="replace"))
            msg = raw["choices"][0]["message"]
            content = (msg.get("content") or "").strip()
            if not content:
                raise RuntimeError(f"LLM returned empty content (finish_reason={raw['choices'][0].get('finish_reason')})")
            return content
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")[:500]
            last_err = RuntimeError(f"LLM HTTP {e.code}: {err_body}")
            if e.code == 400 and "enable_thinking" in payload:
                continue
            raise last_err from e
    raise last_err


def extract_json_object(text):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if m:
        text = m.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


def build_prompts(candidates, dt, issue_num):
    date_g = f"{dt.year}年{dt.month}月{dt.day}日"
    date_iso = dt.strftime("%Y-%m-%d")
    weekday = format_weekday_zh(dt)

    theme_desc = "\n".join(f"- `{k}`: {v['desc']}" for k, v in ILLUSTRATION_THEMES.items())

    cand_lines = []
    for idx, c in enumerate(candidates, 1):
        abs_snip = (c.get("abstract") or "（原摘要未公开，请仅依据标题与期刊领域客观提炼研究议题，严禁捏造具体数字）")[:480]
        cand_lines.append(
            f"[{idx}] cat={c['category']} | source={c['source_label']} | journal={c['journal']} | "
            f"date={c['date']} | authors={c['authors']} | url={c['url']}\n"
            f"    title: {c['title']}\n"
            f"    abstract: {abs_snip}"
        )

    system_prompt = (
        "你是资深经管学术报刊总编辑，负责将真实抓取的最新经管顶刊与 NBER 论文编译为「学术快报 v4.1 老报纸全经管均衡版」JSON。\n"
        "严格要求：\n"
        "1. 只能从用户提供的候选文献中挑选，严禁捏造任何论文标题、作者、期刊、URL 或摘要中未出现的定量数字！\n"
        "2. 每篇入选文献必须原样保留候选列表中的 `url` 字段。\n"
        "3. 严格输出单个合法 JSON 对象，不要输出任何额外解释文字。"
    )

    user_prompt = f"""请基于以下真实抓取的最新经管顶刊与工作论文候选列表，为 {date_g}（第 {issue_num:03d} 期）编排一期「全经管均衡」学术快报 JSON。

【硬性编排规范】
1. 总共精选 14–16 篇文献（3 篇 `leads` + 11–13 篇 `briefs`），均衡覆盖 4 类：`econ_fin`（英文经济/金融）、`mgmt`（英文管理学）、`cn_top`（中文经管顶刊）、`working_papers`（NBER）。同一文献不得重复入选。
2. `leads` 必须正好 3 篇（英文经济/金融 + 英文管理学 + 中文顶刊各 1 篇），每篇含：
   - category（"英文·经济" / "英文·金融" / "英文·管理" / "中文·经济" / "中文·管理"）
   - title_zh（准确雅致的中文标题，12–22字）
   - title_en（英文原题；中文论文填 ""）
   - authors（作者）
   - source（期刊与卷期，如 "Journal of Finance · 2026年12月"）
   - url（原样复制候选 url）
   - question（核心研究问题，25–42字）
   - method（数据与识别策略/方法，28–46字）
   - finding（核心发现，45–75字；严禁捏造原摘要未出现的数字）
   - implication（边际贡献或学术启示，30–48字）
   - keywords（3个简短中文关键词）
3. `briefs` 收录其余 11–13 篇，每条含：
   - category（必须是 "econ_fin" / "mgmt" / "cn_top" / "working_papers" 之一）
   - title_zh（中文标题，10–22字）
   - title_en（英文原题；中文论文填 ""）
   - authors（简短作者）
   - source（简短期刊与年月）
   - tags（2个方法或主题标签）
   - takeaway（28–44字核心发现或研究要点）
   - url（原样复制候选 url）
4. 头条与中栏：
   - `headline`：提炼当日真实核心学术议题，**严格 12–16 个汉字**，禁用空洞套话。
   - `headline_sub`：22–34 字副题。
   - `hero_theme`：从以下 4 个键名中选最契合当日头条的 1 个：
{theme_desc}
   - `hero_caption`：**严格 18–24 个汉字**，单行图注（以 `图：` 开头，结尾含 `（复古铜版画）`）。
   - `trend_paras`：恰好 3 段跨刊趋势观察，每段 `title` **严格 12–16 字**，`body` 100–135 字，横向串联多篇论文。
   - `chart.bars`：4–5 个议题分类及篇数，**各 bar 的 count 之和等于 leads + briefs 总篇数**，每个 label 5–7 字。
5. `footer_cols`：恰好 4 格，标题固定为：`方法与数据前沿`、`中国议题焦点`、`顶刊上新雷达`、`编者案头记`，每格 `body` 50–68 字，紧扣当日真实文献，保留温润复古笔调，禁写假天气与老黄历。

【固定元字段请原样填入】
- `date_g`: "{date_g}"
- `date_iso`: "{date_iso}"
- `weekday`: "{weekday}"
- `issue`: "第 {issue_num:03d} 期"
- `motto`: "格物致知  ·  经世济民  ·  每日经管顶刊精粹"
- `trend_title`: "头版 · 跨刊趋势观察"

【候选文献列表（共 {len(candidates)} 篇，均来自实时官方学术数据源）】
{chr(10).join(cand_lines)}

请只输出严格合法的 JSON 对象。"""
    return system_prompt, user_prompt


def sanitize_and_finalize(data, candidates, dt, issue_num):
    valid_urls = {c["url"] for c in candidates if c.get("url")}
    url_by_title = {c["title"].lower(): c["url"] for c in candidates if c.get("title") and c.get("url")}

    def fix_url(item):
        u = (item.get("url") or "").strip()
        if u in valid_urls:
            return u
        te = (item.get("title_en") or item.get("title_zh") or "").strip().lower()
        if te in url_by_title:
            return url_by_title[te]
        return u if u.startswith("http") else "https://www.nber.org/papers"

    leads = (data.get("leads") or [])[:3]
    briefs = (data.get("briefs") or [])[:14]

    cand_by_url = {c["url"]: c for c in candidates if c.get("url")}
    for ld in leads:
        ld["url"] = fix_url(ld)
        ld["keywords"] = (ld.get("keywords") or ["经管前沿"])[:3]
        src_c = cand_by_url.get(ld["url"])
        if src_c:
            ld["journal_issn"] = src_c.get("journal_issn", "")
            ld["journal_name"] = src_c.get("journal", "")

    for br in briefs:
        br["url"] = fix_url(br)
        if br.get("category") not in ("econ_fin", "mgmt", "cn_top", "working_papers"):
            br["category"] = "econ_fin"
        br["tags"] = (br.get("tags") or ["实证研究"])[:2]
        src_c = cand_by_url.get(br["url"])
        if src_c:
            br["journal_issn"] = src_c.get("journal_issn", "")
            br["journal_name"] = src_c.get("journal", "")

    counts = {"econ_fin": 0, "mgmt": 0, "cn_top": 0, "working_papers": 0}
    journals = set()
    for ld in leads:
        cat_txt = ld.get("category") or ""
        if "管理" in cat_txt and "中文" not in cat_txt:
            counts["mgmt"] += 1
        elif "中文" in cat_txt:
            counts["cn_top"] += 1
        elif "工作" in cat_txt or "NBER" in (ld.get("source") or ""):
            counts["working_papers"] += 1
        else:
            counts["econ_fin"] += 1
        journals.add((ld.get("source") or "").split("·")[0].strip())

    for br in briefs:
        counts[br["category"]] += 1
        journals.add((br.get("source") or "").split()[0].strip())

    total = len(leads) + len(briefs)
    journals.discard("")

    theme_key = (data.get("hero_theme") or "finance_capital").strip()
    if theme_key not in ILLUSTRATION_THEMES:
        theme_key = "finance_capital"
    theme_info = ILLUSTRATION_THEMES[theme_key]
    hero_path = theme_info["file"] if os.path.exists(os.path.join(BASE, theme_info["file"])) else ""

    hero_caption = (data.get("hero_caption") or theme_info["default_caption"]).strip()
    if len(hero_caption) > 25:
        hero_caption = theme_info["default_caption"]

    chart = data.get("chart") or {}
    bars = [b for b in (chart.get("bars") or []) if isinstance(b, dict) and b.get("label") and int(b.get("count", 0)) > 0][:5]
    if not bars:
        bars = [
            {"label": "经济与金融", "count": max(1, counts["econ_fin"])},
            {"label": "组织与管理", "count": max(1, counts["mgmt"])},
            {"label": "中文经管前沿", "count": max(1, counts["cn_top"])},
            {"label": "工作论文速递", "count": max(1, counts["working_papers"])},
        ]
    else:
        for b in bars:
            b["count"] = int(b["count"])
        diff = total - sum(b["count"] for b in bars)
        if diff != 0:
            bars[0]["count"] = max(1, bars[0]["count"] + diff)
    chart["title"] = chart.get("title") or "本期经管议题分布"
    chart["caption"] = f"口径：当日精选之{len(journals)}种顶刊与工作论文（共{total}篇）"
    chart["bars"] = bars

    trend_paras = []
    for p in (data.get("trend_paras") or [])[:3]:
        t = (p.get("title") or "").strip()[:17]
        trend_paras.append({"title": t, "body": (p.get("body") or "").strip()})

    date_g = f"{dt.year}年{dt.month}月{dt.day}日"
    date_iso = dt.strftime("%Y-%m-%d")

    return {
        "date_g": date_g,
        "date_iso": date_iso,
        "weekday": format_weekday_zh(dt),
        "issue": f"第 {issue_num:03d} 期",
        "motto": "格物致知  ·  经世济民  ·  每日经管顶刊精粹",
        "stats": {
            "total": total,
            "journals_updated": len(journals),
            "econ_fin": counts["econ_fin"],
            "mgmt": counts["mgmt"],
            "cn_top": counts["cn_top"],
            "working_papers": counts["working_papers"],
        },
        "headline": (data.get("headline") or "经管顶刊前沿与实证新声").strip()[:18],
        "headline_sub": (data.get("headline_sub") or "").strip(),
        "hero_img": hero_path,
        "hero_caption": hero_caption,
        "trend_title": "头版 · 跨刊趋势观察",
        "trend_paras": trend_paras,
        "chart": chart,
        "leads": leads,
        "briefs": briefs,
        "footer_cols": (data.get("footer_cols") or [])[:4],
        "out_png": "newspaper_today.png",
        "out_html": "briefing_today.html",
        "out_txt": "email_today.txt",
    }


def main():
    ap = argparse.ArgumentParser(description="抓取最新经管文献并调用大模型生成 newspaper_content.json")
    ap.add_argument("--dry-history", action="store_true", help="不更新 sent_history.json（用于测试）")
    ap.add_argument("--force", action="store_true", help="忽略当日已发送记录，强制重新生成一期（用于手动补发）")
    args = ap.parse_args()

    base_url = (os.environ.get("LLM_BASE_URL") or "").strip() or "https://dashscope.aliyuncs.com/compatible-mode/v1"
    api_key = (os.environ.get("LLM_API_KEY") or "").strip()
    model = (os.environ.get("LLM_MODEL") or "").strip() or "kimi-k3.1-pro"
    if not api_key:
        print("ERROR: 缺少环境变量 LLM_API_KEY（请检查 GitHub Secrets 中的 LLM_API_KEY 是否拼写正确）", file=sys.stderr)
        raise SystemExit(2)

    dt = bj_now()
    date_iso = dt.strftime("%Y-%m-%d")
    hist = load_history()

    if not args.force and not args.dry_history and date_iso in (hist.get("sent_dates") or []):
        print(f"ALREADY_SENT: 今日 ({date_iso}) 已完成云端推送，自动跳过重复发送。")
        raise SystemExit(10)

    issue_num = int(hist.get("last_issue", 4)) + 1

    print(f"[1/3] 正在从 OpenAlex / NBER RSS / 中文顶刊官网抓取最新文献 ({dt.strftime('%Y-%m-%d')})...")
    _, custom_issn_map = pull_remote_subscribers()
    candidates = fetch_all_candidates(hist.get("sent_keys"), custom_issn_map=custom_issn_map)
    cat_counts = {}
    for c in candidates:
        cat_counts[c["category"]] = cat_counts.get(c["category"], 0) + 1
    print(f"      抓取到未推送候选文献 {len(candidates)} 篇：{cat_counts}")

    if len(candidates) < 3:
        print("NO_UPDATES: 今日无足够新增文献。")
        raise SystemExit(10)

    print(f"[2/3] 正在调用大模型 ({model} @ {base_url}) 生成全经管四维精读与报版内容...")
    sys_prompt, user_prompt = build_prompts(candidates, dt, issue_num)
    raw_text = call_llm(base_url, api_key, model, sys_prompt, user_prompt)
    parsed = extract_json_object(raw_text)
    final_data = sanitize_and_finalize(parsed, candidates, dt, issue_num)

    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(final_data, fh, ensure_ascii=False, indent=2)

    if not args.dry_history:
        used_urls = {x.get("url") for x in (final_data["leads"] + final_data["briefs"])}
        new_keys = [item_dedup_key(c) for c in candidates if c.get("url") in used_urls]
        save_history(hist, new_keys, final_data["date_iso"], issue_num)

    st = final_data["stats"]
    print(
        f"[3/3] 已写入 {OUT_JSON} | {final_data['issue']} | 头条：《{final_data['headline']}》 | "
        f"共 {st['total']} 篇 / {st['journals_updated']} 种刊物 "
        f"(经金{st['econ_fin']}/管理{st['mgmt']}/中文{st['cn_top']}/WP{st['working_papers']}) | "
        f"插画={final_data['hero_img'] or '矢量兜底'}"
    )


if __name__ == "__main__":
    main()
