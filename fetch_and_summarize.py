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
TOPICS_PATH = os.path.join(BASE, "topics.json")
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

# 预留跨刊白名单（FT50 / UTD24 / 经管核心补充刊，排除已在 18 刊中的重复项；默认 expand_whitelist=False 不启用）
EXPANDED_WHITELIST_ISSNS = {
    "0165-4101": ("Journal of Accounting and Economics", "JAE", "econ_fin"),
    "0021-8456": ("Journal of Accounting Research", "JAR", "econ_fin"),
    "0001-4826": ("The Accounting Review", "TAR", "econ_fin"),
    "0022-1090": ("Journal of Financial and Quantitative Analysis", "JFQA", "econ_fin"),
    "0034-6535": ("Review of Economics and Statistics", "REStat", "econ_fin"),
    "1047-7047": ("Information Systems Research", "ISR", "mgmt"),
    "0276-7783": ("MIS Quarterly", "MISQ", "mgmt"),
    "0022-2429": ("Journal of Marketing", "JM", "mgmt"),
    "0022-2437": ("Journal of Marketing Research", "JMR", "mgmt"),
    "1059-1478": ("Production and Operations Management", "POM", "mgmt"),
    "1523-4614": ("Manufacturing & Service Operations Management", "M&SOM", "mgmt"),
    "0047-2506": ("Journal of International Business Studies", "JIBS", "mgmt"),
    "0048-7333": ("Research Policy", "RP", "mgmt"),
    "0883-9026": ("Journal of Business Venturing", "JBV", "mgmt"),
    "0272-6963": ("Journal of Operations Management", "JOpM", "mgmt"),
    "0170-8406": ("Organization Studies", "OrgStud", "mgmt"),
}

# 高校经管种子推广版 v2.5 统一契约：3 类高校读者身份 + 6 大细分方向包（与 Worker / 门户 / send_briefing 对齐）
VALID_ROLES = ("undergrad", "grad", "faculty")
MAX_SHARED_TOPIC_POOL = 12

TRACK_PACKS = {
    "all_econ_mgmt": {
        "label": "全经管均衡",
        "core_issns": tuple(ECON_FIN_ISSN_MAP.keys()) + tuple(MGMT_ISSN_MAP.keys()),
        "supplement_issns": (),
        "cn_journals": ("中国工业经济", "管理科学学报"),
        "include_nber": True,
        "keywords": (),
    },
    "econ_macro_policy": {
        "label": "宏观经济与公共政策",
        "core_issns": ("0002-8282", "0012-9682", "0022-3808", "0033-5533", "0034-6527"),
        "supplement_issns": (),
        "cn_journals": ("中国工业经济",),
        "include_nber": True,
        "keywords": (),
    },
    "finance_asset": {
        "label": "公司金融与资本市场",
        "core_issns": ("0022-1082", "0304-405X", "0893-9454", "0002-8282"),
        "supplement_issns": (),
        "cn_journals": (),
        "include_nber": True,
        "keywords": (),
    },
    "mgmt_org_strategy": {
        "label": "战略管理与组织行为",
        "core_issns": ("0001-4273", "0363-7425", "0001-8392", "1047-7039", "0143-2095", "0149-2063"),
        "supplement_issns": (),
        "cn_journals": ("管理科学学报",),
        "include_nber": False,
        "keywords": (),
    },
    "accounting_gov": {
        "label": "会计审计与公司治理",
        "core_issns": ("0022-1082", "0304-405X"),
        "supplement_issns": ("0165-4101", "0021-8456", "0001-4826"),
        "cn_journals": ("管理科学学报",),
        "include_nber": False,
        "keywords": (),
    },
    "marketing_ops_is": {
        "label": "营销、运营与数智信息系统",
        "core_issns": ("0025-1909", "0030-364X", "0732-2399", "0093-5301"),
        "supplement_issns": ("1047-7047", "0276-7783", "1059-1478"),
        "cn_journals": ("管理科学学报",),
        "include_nber": False,
        "keywords": (),
    },
    "econometrics_methods": {
        "label": "计量方法与因果推断",
        "core_issns": ("0012-9682", "0002-8282", "0033-5533", "0022-3808", "0034-6527", "0025-1909"),
        "supplement_issns": (),
        "cn_journals": (),
        "include_nber": False,
        "keywords": (
            "causal", "difference-in-differences", "did", "regression discontinuity", "rdd",
            "instrumental variable", "synthetic control", "econometric", "identification",
            "因果", "双重差分", "断点回归", "工具变量", "合成控制", "计量", "识别策略",
        ),
    },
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

PLACEHOLDER_TITLE_PATTERNS = re.compile(
    r"(暂缺|无新增|占位|待补充|暂无更新|本期空缺|今日空缺|本日无|今日无新增|候选暂缺|暂无符合)",
    re.IGNORECASE,
)


def _empty_topics_config():
    return {
        "version": 1,
        "expand_whitelist": False,
        "whitelist_lookback_days": 21,
        "max_whitelist_per_topic": 4,
        "topics": [],
    }


def _normalize_str_list(val):
    if isinstance(val, str):
        parts = [p.strip() for p in re.split(r"[,，;；\n]+", val) if p.strip()]
        return parts
    if isinstance(val, list):
        out = []
        for x in val:
            s = str(x).strip() if x is not None else ""
            if s and s not in out:
                out.append(s)
        return out
    return []


def _normalize_topic_entry(t, idx=1):
    if not isinstance(t, dict):
        return None
    topic_name = str(t.get("topic_name") or "").strip()[:48]
    if not topic_name:
        return None
    priority = str(t.get("priority") or "normal").strip().lower()
    if priority not in ("must", "normal"):
        priority = "normal"
    return {
        "id": str(t.get("id") or f"topic_{idx}").strip()[:48],
        "topic_name": topic_name,
        "core_question": str(t.get("core_question") or "").strip()[:180],
        "include_terms": _normalize_str_list(t.get("include_terms"))[:12],
        "exclude_terms": _normalize_str_list(t.get("exclude_terms"))[:12],
        "context_pref": str(t.get("context_pref") or "").strip()[:80],
        "method_pref": _normalize_str_list(t.get("method_pref"))[:6],
        "priority": priority,
        "screening_rubric": str(t.get("screening_rubric") or "").strip()[:240],
    }


def merge_topic_configs(base_cfg, remote_topics, max_topics=MAX_SHARED_TOPIC_POOL):
    """合并本地/Secret CUSTOM_TOPICS 与模式 A 云端去重聚合选题池，上限收敛至 max_topics 条保证每日大模型成本恒定。"""
    cfg = dict(base_cfg or _empty_topics_config())
    merged_map = {}
    order = []

    def _upsert(raw_t):
        norm = _normalize_topic_entry(raw_t, idx=len(order) + 1)
        if not norm:
            return
        key = norm["topic_name"].lower()
        if key not in merged_map:
            if len(order) >= max_topics:
                return
            merged_map[key] = norm
            order.append(key)
        else:
            cur = merged_map[key]
            if norm["priority"] == "must":
                cur["priority"] = "must"
            if not cur["core_question"] and norm["core_question"]:
                cur["core_question"] = norm["core_question"]
            if not cur["screening_rubric"] and norm["screening_rubric"]:
                cur["screening_rubric"] = norm["screening_rubric"]
            if not cur["context_pref"] and norm["context_pref"]:
                cur["context_pref"] = norm["context_pref"]
            cur["include_terms"] = _normalize_str_list(cur["include_terms"] + norm["include_terms"])[:12]
            cur["exclude_terms"] = _normalize_str_list(cur["exclude_terms"] + norm["exclude_terms"])[:12]
            cur["method_pref"] = _normalize_str_list(cur["method_pref"] + norm["method_pref"])[:6]

    for t in (cfg.get("topics") or []):
        _upsert(t)
    for t in (remote_topics or []):
        _upsert(t)

    cfg["topics"] = [merged_map[k] for k in order]
    return cfg


def collect_track_pack_supplement_issns(subscribers):
    """当活跃订阅者选中需要白名单补充刊的细分方向包（如会计/营销信息系统）时，自动收集对应 ISSN 并入共享拉取池。"""
    sup_map = {}
    default_issns = set(ECON_FIN_ISSN_MAP.keys()) | set(MGMT_ISSN_MAP.keys())
    for sub in subscribers or []:
        if not isinstance(sub, dict):
            continue
        packs = sub.get("track_packs") or []
        if isinstance(packs, str):
            packs = [packs]
        for pk in packs:
            meta = TRACK_PACKS.get(str(pk).strip())
            if not meta:
                continue
            for issn in meta.get("supplement_issns") or ():
                up = issn.upper()
                if up in default_issns or up in sup_map:
                    continue
                if up in EXPANDED_WHITELIST_ISSNS:
                    sup_map[up] = EXPANDED_WHITELIST_ISSNS[up]
    return sup_map


def load_custom_topics(topics_path=None):
    """加载苏格拉底定制选题配置：优先读环境变量 CUSTOM_TOPICS，其次读本地 topics.json。
    兼容完整对象格式与直接传入 topics 列表；未配置或为空时返回空配置，确保 100% 向后兼容。
    """
    raw_text = (os.environ.get("CUSTOM_TOPICS") or "").strip()
    source_label = "env:CUSTOM_TOPICS"
    if not raw_text:
        path = topics_path or TOPICS_PATH
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    raw_text = fh.read().strip()
                source_label = path
            except Exception as exc:
                print(f"[WARN] 读取本地选题文件失败 ({path}): {exc}", file=sys.stderr)
                return _empty_topics_config()
        else:
            return _empty_topics_config()

    if not raw_text:
        return _empty_topics_config()

    try:
        parsed = json.loads(raw_text)
    except Exception as exc:
        print(f"[WARN] 解析定制选题 JSON 失败 ({source_label})，已降级为空配置: {exc}", file=sys.stderr)
        return _empty_topics_config()

    cfg = _empty_topics_config()
    if isinstance(parsed, list):
        raw_topics = parsed
    elif isinstance(parsed, dict):
        cfg["version"] = int(parsed.get("version") or 1)
        cfg["expand_whitelist"] = bool(parsed.get("expand_whitelist", False))
        try:
            cfg["whitelist_lookback_days"] = max(1, int(parsed.get("whitelist_lookback_days") or 21))
        except (TypeError, ValueError):
            cfg["whitelist_lookback_days"] = 21
        try:
            cfg["max_whitelist_per_topic"] = max(1, int(parsed.get("max_whitelist_per_topic") or 4))
        except (TypeError, ValueError):
            cfg["max_whitelist_per_topic"] = 4
        raw_topics = parsed.get("topics") or []
    else:
        return cfg

    norm_topics = []
    for idx, t in enumerate(raw_topics, 1):
        norm = _normalize_topic_entry(t, idx=idx)
        if norm:
            norm_topics.append(norm)
    cfg["topics"] = norm_topics
    return cfg


def score_candidate_against_topics(item, topics):
    """一级零成本粗筛与加权：基于标题 + 摘要（大小写不敏感）评估候选文献与定制选题的匹配度。"""
    if isinstance(topics, dict):
        topics = topics.get("topics") or []
    if not topics:
        return {
            "matched_topics": [],
            "matched_terms": [],
            "topic_score": 0.0,
            "excluded_all": False,
        }

    haystack = f"{item.get('title') or ''} {item.get('abstract') or ''}".lower()
    matched_topics = []
    matched_terms = []
    topic_score = 0.0
    excluded_count = 0

    for t in topics:
        if not isinstance(t, dict):
            continue
        excl_terms = [x.lower() for x in (t.get("exclude_terms") or []) if x]
        if any(term in haystack for term in excl_terms):
            excluded_count += 1
            continue

        incl_terms = [x for x in (t.get("include_terms") or []) if x]
        hits = [term for term in incl_terms if term.lower() in haystack]
        if hits:
            tname = str(t.get("topic_name") or "").strip()
            if tname and tname not in matched_topics:
                matched_topics.append(tname)
            matched_terms.extend(hits)
            is_must = str(t.get("priority") or "").strip().lower() == "must"
            topic_score += (3.0 if is_must else 1.0) + len(hits) * (2.0 if is_must else 1.0)

    valid_topic_cnt = sum(1 for t in topics if isinstance(t, dict) and str(t.get("topic_name") or "").strip())
    excluded_all = bool(valid_topic_cnt > 0 and excluded_count == valid_topic_cnt and not matched_topics)
    if excluded_all:
        topic_score = -1.0

    return {
        "matched_topics": matched_topics,
        "matched_terms": matched_terms,
        "topic_score": topic_score,
        "excluded_all": excluded_all,
    }


def build_whitelist_openalex_url(topic, lookback_days=21, per_page=10, ref_date=None):
    """为单条定制选题构造跨刊白名单 OpenAlex 查询 URL（仅使用英文 include_terms）。"""
    include_terms = topic.get("include_terms") or []
    en_terms = [t.strip() for t in include_terms if isinstance(t, str) and re.search(r"[A-Za-z]", t)]
    if not en_terms:
        return ""
    ref_d = ref_date or bj_now().date()
    from_date = (ref_d - datetime.timedelta(days=max(1, int(lookback_days)))).isoformat()
    issns = "|".join(EXPANDED_WHITELIST_ISSNS.keys())
    search_q = " OR ".join(f'"{t}"' if " " in t else t for t in en_terms[:6])
    params = urllib.parse.urlencode(
        {
            "filter": f"primary_location.source.issn:{issns},from_publication_date:{from_date}",
            "search": search_q,
            "sort": "publication_date:desc",
            "per-page": str(max(1, int(per_page))),
            "mailto": OA_MAILTO,
        },
        safe=":|,-",
    )
    return f"https://api.openalex.org/works?{params}"


def fetch_topic_whitelist_candidates(topic_cfg, sent_keys):
    """预留跨刊白名单补抓扩展接口：默认 expand_whitelist=False 时跳过，不发送额外网络请求。"""
    if not topic_cfg or not topic_cfg.get("expand_whitelist"):
        print("      跨刊白名单扩展未启用（已预留）")
        return []

    topics = topic_cfg.get("topics") or []
    if not topics:
        print("      跨刊白名单扩展未启用（无有效定制选题）")
        return []

    lookback_days = int(topic_cfg.get("whitelist_lookback_days") or 21)
    max_per_topic = int(topic_cfg.get("max_whitelist_per_topic") or 4)
    sent_set = set(sent_keys or [])
    year = bj_now().year

    def _fetch_one(topic):
        url = build_whitelist_openalex_url(
            topic, lookback_days=lookback_days, per_page=max(max_per_topic * 3, 12)
        )
        if not url:
            return []
        excl_terms = [x.lower() for x in (topic.get("exclude_terms") or []) if x]
        collected = []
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
                cat = "mgmt"
                matched_issn = (src.get("issn_l") or (src_issns[0] if src_issns else "") or "").upper()
                for s_issn in src_issns:
                    s_up = (s_issn or "").upper()
                    if s_up in EXPANDED_WHITELIST_ISSNS:
                        j_name, j_abbr, cat = EXPANDED_WHITELIST_ISSNS[s_up]
                        matched_issn = s_up
                        break
                doi_url = (w.get("doi") or "").strip()
                landing = ((w.get("primary_location") or {}).get("landing_page_url") or "").strip()
                paper_url = doi_url or landing
                if not paper_url:
                    continue
                pub_date = (w.get("publication_date") or "").strip() or f"{year}-01-01"
                ym = pub_date[:7].replace("-", ".")
                abstract = decode_openalex_abstract(w.get("abstract_inverted_index"))
                haystack = f"{title} {abstract}".lower()
                if any(term in haystack for term in excl_terms):
                    continue
                item = {
                    "category": cat,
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
                    "from_whitelist": True,
                }
                if item_dedup_key(item) in sent_set:
                    continue
                collected.append(item)
                if len(collected) >= max_per_topic:
                    break
        except Exception as exc:
            print(f"[WARN] Whitelist OpenAlex fetch failed ({topic.get('id', 'topic')}): {exc}", file=sys.stderr)
        return collected

    merged = []
    local_seen = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(topics))) as pool:
        futs = [pool.submit(_fetch_one, t) for t in topics]
        for fut in concurrent.futures.as_completed(futs):
            for it in (fut.result() or []):
                k = item_dedup_key(it)
                if k and k not in local_seen and k not in sent_set:
                    local_seen.add(k)
                    merged.append(it)
    return merged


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
    """模式 A（v2.5）：从云端订阅 API 拉取活跃读者、去重自定义期刊池（含方向包白名单补充刊）与共享选题池（未配置时优雅跳过）。"""
    api_base = (os.environ.get("SUBSCRIBER_API_URL") or "").strip().rstrip("/")
    api_token = (os.environ.get("SUBSCRIBER_API_TOKEN") or "").strip()
    if not api_base or not api_token:
        return [], {}, []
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

        # 1) 合并云端 custom_journal_pool
        for item in data.get("custom_journal_pool") or []:
            if not isinstance(item, dict):
                continue
            issn = (item.get("issn") or "").strip().upper()
            name = (item.get("name") or "").strip()
            if not issn or not name or issn in default_issns:
                continue
            if issn in EXPANDED_WHITELIST_ISSNS:
                custom_map[issn] = EXPANDED_WHITELIST_ISSNS[issn]
            else:
                abbr = (item.get("abbr") or name[:18]).strip()
                cat = item.get("category") if item.get("category") in ("econ_fin", "mgmt") else "mgmt"
                custom_map[issn] = (name, abbr, cat)

        # 2) 按活跃订阅者选中的经管细分方向包自动补齐所需白名单补充刊（如会计 JAE/JAR/TAR、营销信息系统 ISR/MISQ/POM）
        for issn, meta in collect_track_pack_supplement_issns(subs).items():
            if issn not in custom_map:
                custom_map[issn] = meta

        # 3) 解析共享选题池（优先用 Worker 聚合后的 custom_topic_pool，否则从订阅者 custom_topics 本地汇聚）
        raw_topic_pool = data.get("custom_topic_pool")
        if not isinstance(raw_topic_pool, list):
            raw_topic_pool = []
            for s in subs:
                if isinstance(s, dict):
                    raw_topic_pool.extend(s.get("custom_topics") or [])
        remote_topics = merge_topic_configs(_empty_topics_config(), raw_topic_pool, max_topics=MAX_SHARED_TOPIC_POOL)["topics"]

        with open(SUBSCRIBERS_CACHE_PATH, "w", encoding="utf-8") as fh:
            json.dump(
                {"api_base": api_base, "subscribers": subs, "custom_topic_pool": remote_topics},
                fh,
                ensure_ascii=False,
                indent=2,
            )
        print(
            f"      已同步云端订阅名单：{len(subs)} 位读者，"
            f"共享加追期刊 {len(custom_map)} 种，共享定制选题 {len(remote_topics)} 项"
        )
        return subs, custom_map, remote_topics
    except Exception as exc:
        print(f"[WARN] 拉取云端订阅名单失败（将回退本地/Secret 配置）: {exc}", file=sys.stderr)
        return [], {}, []


def select_and_rank_candidates(all_items, sent_keys, custom_issn_map=None, topic_cfg=None):
    """去重、定制选题一级粗筛打分与保底入选（命中定制选题的文献优先排序并突破单刊上限）。"""
    sent_set = set(sent_keys or [])
    active_topics = (topic_cfg or {}).get("topics") or []

    dedup = []
    local_seen = set()
    for it in all_items:
        k = item_dedup_key(it)
        if not k or k in sent_set or k in local_seen:
            continue
        local_seen.add(k)
        item_copy = dict(it)
        if active_topics:
            score_info = score_candidate_against_topics(item_copy, active_topics)
            item_copy["matched_topics"] = score_info["matched_topics"]
            item_copy["topic_score"] = score_info["topic_score"]
            item_copy["excluded_all"] = score_info["excluded_all"]
            if item_copy.get("from_whitelist") and item_copy["excluded_all"]:
                continue
        else:
            item_copy.setdefault("matched_topics", [])
            item_copy.setdefault("topic_score", 0.0)
            item_copy.setdefault("excluded_all", False)
        dedup.append(item_copy)

    custom_issns = set((custom_issn_map or {}).keys())
    by_cat = {"econ_fin": [], "mgmt": [], "cn_top": [], "working_papers": []}
    for it in dedup:
        by_cat.setdefault(it["category"], []).append(it)
    for cat in by_cat:
        # 优先保留命中定制选题的高分文献，其次排除被全选题过滤的低优文献，再按自定义期刊/日期/摘要完整度倒序
        by_cat[cat].sort(
            key=lambda x: (
                x.get("topic_score", 0.0) > 0,
                x.get("topic_score", 0.0),
                not x.get("excluded_all", False),
                (x.get("journal_issn") or "") in custom_issns,
                x.get("date") or "",
                bool(x.get("abstract")),
            ),
            reverse=True,
        )

    selected_pool = []
    for cat, cap in [("econ_fin", 12), ("mgmt", 14), ("cn_top", 10), ("working_papers", 10)]:
        cat_picked = []
        picked_keys = set()
        per_j = {}

        # 第一轮：命中定制选题（topic_score > 0）的论文直接进入保底候选池，突破单刊上限
        for it in by_cat[cat]:
            if it.get("topic_score", 0.0) > 0:
                k = item_dedup_key(it)
                cat_picked.append(it)
                picked_keys.add(k)
                j = it["journal_abbr"]
                per_j[j] = per_j.get(j, 0) + 1

        # 第二轮：常规候选补足至类别上限（遵守单刊上限）
        for it in by_cat[cat]:
            if len(cat_picked) >= cap:
                break
            k = item_dedup_key(it)
            if k in picked_keys:
                continue
            j = it["journal_abbr"]
            max_per_j = 5 if cat == "cn_top" else 3
            if per_j.get(j, 0) >= max_per_j:
                continue
            per_j[j] = per_j.get(j, 0) + 1
            cat_picked.append(it)
            picked_keys.add(k)

        selected_pool.extend(cat_picked)
    return selected_pool


def fetch_all_candidates(sent_keys, custom_issn_map=None, topic_cfg=None):
    with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
        futs = [
            pool.submit(fetch_openalex_batch, ECON_FIN_ISSN_MAP, "econ_fin", 35),
            pool.submit(fetch_openalex_batch, MGMT_ISSN_MAP, "mgmt", 35),
            pool.submit(fetch_nber_rss, 14),
            pool.submit(fetch_cie_cn, 8),
            pool.submit(fetch_jmsc_cn, 8),
        ]
        if custom_issn_map:
            # 模式 A 公共期刊池扩容：按学科大类拆分（兼容 2 元组与 3 元组），一次性批量拉回
            econ_custom = {}
            mgmt_custom = {}
            for issn, val in custom_issn_map.items():
                if isinstance(val, (tuple, list)) and len(val) >= 3:
                    name, abbr, cat = val[0], val[1], val[2]
                else:
                    name, abbr = val[0], val[1]
                    cat = EXPANDED_WHITELIST_ISSNS[issn][2] if issn in EXPANDED_WHITELIST_ISSNS else "mgmt"
                if cat == "econ_fin":
                    econ_custom[issn] = (name, abbr)
                else:
                    mgmt_custom[issn] = (name, abbr)
            if econ_custom:
                futs.append(pool.submit(fetch_openalex_batch, econ_custom, "econ_fin", 20))
            if mgmt_custom:
                futs.append(pool.submit(fetch_openalex_batch, mgmt_custom, "mgmt", 20))
        all_items = []
        for fut in concurrent.futures.as_completed(futs):
            try:
                all_items.extend(fut.result() or [])
            except Exception:
                pass

    whitelist_items = fetch_topic_whitelist_candidates(topic_cfg or _empty_topics_config(), sent_keys)
    if whitelist_items:
        all_items.extend(whitelist_items)

    return select_and_rank_candidates(
        all_items, sent_keys, custom_issn_map=custom_issn_map, topic_cfg=topic_cfg
    )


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


def build_prompts(candidates, dt, issue_num, topic_cfg=None):
    date_g = f"{dt.year}年{dt.month}月{dt.day}日"
    date_iso = dt.strftime("%Y-%m-%d")
    weekday = format_weekday_zh(dt)

    theme_desc = "\n".join(f"- `{k}`: {v['desc']}" for k, v in ILLUSTRATION_THEMES.items())

    cat_counts = {"econ_fin": 0, "mgmt": 0, "cn_top": 0, "working_papers": 0}
    for c in candidates:
        if c.get("category") in cat_counts:
            cat_counts[c["category"]] += 1
    empty_cats = [k for k, v in cat_counts.items() if v == 0]
    cat_summary = (
        f"econ_fin={cat_counts['econ_fin']} 篇, mgmt={cat_counts['mgmt']} 篇, "
        f"cn_top={cat_counts['cn_top']} 篇, working_papers={cat_counts['working_papers']} 篇"
    )
    if empty_cats:
        empty_cat_rule = (
            f"注意：今日以下类别真实候选为 0：{', '.join(empty_cats)}。"
            "候选为 0 的类别严禁编造任何占位条目（严禁输出「暂缺」「无新增」「占位」「待补充」等伪造记录）！"
            "空出的 leads 席位请优先分配给命中定制选题的高价值论文，或分配给其余有真实候选的类别。"
        )
    else:
        empty_cat_rule = (
            "严禁编造任何「暂缺 / 无新增 / 占位 / 待补充」等占位条目；每条入选文献必须严格对应下方真实候选。"
        )

    active_topics = (topic_cfg or {}).get("topics") or []
    topic_matched_cand_cnt = sum(1 for c in candidates if c.get("matched_topics"))
    if active_topics:
        topic_lines = []
        for idx_t, t in enumerate(active_topics, 1):
            m_pref = " / ".join(t.get("method_pref") or []) or "不限"
            ctx = t.get("context_pref") or "不限"
            topic_lines.append(
                f"{idx_t}. 选题名称：`{t['topic_name']}`（priority={t.get('priority', 'normal')}）\n"
                f"   - 核心追问（core_question）：{t.get('core_question') or '无'}\n"
                f"   - 情境与方法偏好：{ctx} ｜ {m_pref}\n"
                f"   - 筛选标尺（screening_rubric）：{t.get('screening_rubric') or '无'}"
            )
        topic_block = (
            "\n【读者苏格拉底定制选题（已启用）】\n"
            + "\n".join(topic_lines)
            + "\n定制选题编排与标注要求：\n"
            "- 在候选允许时（当前一级粗筛命中候选 "
            f"{topic_matched_cand_cnt} 篇），至少锁定 1 篇命中定制选题的高质量论文进入 `leads` 重点精读，其余版面保持全经管大盘均衡；\n"
            "- 对每篇入选的 `leads` 和 `briefs`，均须输出 `matched_topics`（字符串数组，须与上述 `选题名称` 逐字一致；未命中则输出 `[]`）"
            "与 `relevance_note`（命中时 20–45 字，具体说明论文与该选题 `core_question` 的关联角度，严禁捏造原摘要未出现的数字；未命中输出 `\"\"`）；\n"
            "- 命中定制选题的 `leads` 精读，其 `socratic_questions` 须优先围绕用户 `core_question` 展开深度批判或延伸追问。\n"
        )
        topic_field_hint_lead = (
            "   - matched_topics（命中的定制选题名称数组，须与上方配置一致；未命中填 []）\n"
            "   - relevance_note（命中定制选题时填 20–45 字关联说明，不捏造数字；未命中填 \"\"）\n"
        )
        topic_field_hint_brief = (
            "   - matched_topics（命中的定制选题名称数组，须与上方配置一致；未命中填 []）\n"
            "   - relevance_note（命中定制选题时填 20–45 字关联说明；未命中填 \"\"）\n"
        )
    else:
        topic_block = ""
        topic_field_hint_lead = ""
        topic_field_hint_brief = ""

    cand_lines = []
    for idx, c in enumerate(candidates, 1):
        abs_snip = (c.get("abstract") or "（原摘要未公开，请仅依据标题与期刊领域客观提炼研究议题，严禁捏造具体数字）")[:480]
        extra_meta = ""
        if c.get("matched_topics"):
            extra_meta += f" | matched_topics={', '.join(c['matched_topics'])}"
        if c.get("from_whitelist"):
            extra_meta += " | source_type=whitelist"
        cand_lines.append(
            f"[{idx}] cat={c['category']} | source={c['source_label']} | journal={c['journal']} | "
            f"date={c['date']} | authors={c['authors']} | url={c['url']}{extra_meta}\n"
            f"    title: {c['title']}\n"
            f"    abstract: {abs_snip}"
        )

    target_max = min(16, len(candidates))
    target_min = min(14, len(candidates))
    lead_target = min(3, len(candidates))
    brief_min = max(0, target_min - lead_target)
    brief_max = max(0, target_max - lead_target)

    system_prompt = (
        "你是资深经管学术报刊总编辑，负责将真实抓取的最新经管顶刊与 NBER 论文编译为「学术快报 v4.1 老报纸全经管均衡版」JSON。\n"
        "严格要求：\n"
        "1. 只能从用户提供的候选文献中挑选，严禁捏造任何论文标题、作者、期刊、URL 或摘要中未出现的定量数字！\n"
        "2. 若某个学科大类今日候选为 0，严禁编造「暂缺 / 无新增 / 占位」等伪造条目。\n"
        "3. 每篇入选文献必须原样保留候选列表中的 `url` 字段。\n"
        "4. 严格输出单个合法 JSON 对象，不要输出任何额外解释文字。"
    )

    user_prompt = f"""请基于以下真实抓取的最新经管顶刊与工作论文候选列表，为 {date_g}（第 {issue_num:03d} 期）编排一期「全经管均衡」学术快报 JSON。

【今日四类真实候选分布】
{cat_summary}
{empty_cat_rule}
{topic_block}
【硬性编排规范】
1. 总共精选 {target_min}–{target_max} 篇真实文献（{lead_target} 篇 `leads` + {brief_min}–{brief_max} 篇 `briefs`），在有候选的类别间尽量均衡覆盖 4 类：`econ_fin`（英文经济/金融）、`mgmt`（英文管理学）、`cn_top`（中文经管顶刊）、`working_papers`（NBER）。同一文献不得重复入选。
2. `leads` 共 {lead_target} 篇（若四类均有候选，优先英文经济/金融 + 英文管理学 + 中文顶刊各 1 篇；若某类候选为 0，空出席位优先分配给命中定制选题的高价值论文或其余有候选类别），每篇含：
   - category（"英文·经济" / "英文·金融" / "英文·管理" / "中文·经济" / "中文·管理" / "工作论文·NBER"）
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
   - socratic_questions（1–2 个苏格拉底式批判/延伸追问字符串数组，每题 24–55 字，聚焦识别假设边界、中国/异质情境外推失效点、竞争性机制或可延伸研究切入点）
{topic_field_hint_lead}3. `briefs` 收录其余 {brief_min}–{brief_max} 篇，每条含：
   - category（必须是 "econ_fin" / "mgmt" / "cn_top" / "working_papers" 之一，且须与原候选 cat 一致）
   - title_zh（中文标题，10–22字）
   - title_en（英文原题；中文论文填 ""）
   - authors（简短作者）
   - source（简短期刊与年月）
   - tags（2个方法或主题标签）
   - takeaway（28–44字核心发现或研究要点）
   - url（原样复制候选 url）
{topic_field_hint_brief}4. 头条与中栏：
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


def sanitize_and_finalize(data, candidates, dt, issue_num, topic_cfg=None):
    valid_urls = {c["url"].strip() for c in candidates if c.get("url")}
    url_by_title = {}
    cand_by_url = {}
    for c in candidates:
        u = (c.get("url") or "").strip()
        if not u:
            continue
        cand_by_url[u] = c
        t_raw = (c.get("title") or "").strip().lower()
        if t_raw:
            url_by_title[t_raw] = u

    active_topic_names = [
        str(t.get("topic_name") or "").strip()
        for t in ((topic_cfg or {}).get("topics") or [])
        if isinstance(t, dict) and str(t.get("topic_name") or "").strip()
    ]
    active_topic_set = set(active_topic_names)

    def resolve_valid_url(item):
        u = (item.get("url") or "").strip()
        if u in valid_urls:
            return u
        for key in ("title_en", "title_zh", "title"):
            t = (item.get(key) or "").strip().lower()
            if t and t in url_by_title:
                return url_by_title[t]
        return None

    def is_placeholder_item(item):
        t_zh = (item.get("title_zh") or item.get("title") or "").strip()
        if not t_zh:
            return True
        if PLACEHOLDER_TITLE_PATTERNS.search(t_zh):
            return True
        for k in ("source", "authors"):
            v = str(item.get(k) or "")
            if PLACEHOLDER_TITLE_PATTERNS.search(v):
                return True
        return False

    def normalize_matched_topics(item):
        if not active_topic_set:
            return []
        raw = item.get("matched_topics")
        if isinstance(raw, str):
            raw_list = [x.strip() for x in re.split(r"[,，;；]+", raw) if x.strip()]
        elif isinstance(raw, list):
            raw_list = [str(x).strip() for x in raw if x is not None and str(x).strip()]
        else:
            raw_list = []
        out = []
        for name in raw_list:
            if name in active_topic_set and name not in out:
                out.append(name)
        return out

    def normalize_socratic_questions(item):
        raw = item.get("socratic_questions")
        if isinstance(raw, str):
            raw_list = [raw.strip()] if raw.strip() else []
        elif isinstance(raw, list):
            raw_list = [str(x).strip() for x in raw if x is not None and str(x).strip()]
        else:
            raw_list = []
        out = []
        for q in raw_list:
            if q and q not in out:
                out.append(q)
            if len(out) >= 2:
                break
        return out

    used_urls = set()
    leads = []
    for raw_ld in (data.get("leads") or []):
        if len(leads) >= 3 or not isinstance(raw_ld, dict):
            continue
        if is_placeholder_item(raw_ld):
            continue
        resolved_url = resolve_valid_url(raw_ld)
        if not resolved_url or resolved_url in used_urls:
            continue
        used_urls.add(resolved_url)
        ld = dict(raw_ld)
        ld["url"] = resolved_url
        ld["keywords"] = (ld.get("keywords") or ["经管前沿"])[:3]
        src_c = cand_by_url.get(resolved_url)
        if src_c:
            ld["journal_issn"] = src_c.get("journal_issn", "")
            ld["journal_name"] = src_c.get("journal", "")
        mt = normalize_matched_topics(ld)
        ld["matched_topics"] = mt
        ld["relevance_note"] = str(ld.get("relevance_note") or "").strip()[:120] if mt else ""
        ld["socratic_questions"] = normalize_socratic_questions(ld)
        leads.append(ld)

    briefs = []
    for raw_br in (data.get("briefs") or []):
        if len(briefs) >= 14 or not isinstance(raw_br, dict):
            continue
        if is_placeholder_item(raw_br):
            continue
        resolved_url = resolve_valid_url(raw_br)
        if not resolved_url or resolved_url in used_urls:
            continue
        used_urls.add(resolved_url)
        br = dict(raw_br)
        br["url"] = resolved_url
        src_c = cand_by_url.get(resolved_url)
        if src_c and src_c.get("category") in ("econ_fin", "mgmt", "cn_top", "working_papers"):
            br["category"] = src_c["category"]
        elif br.get("category") not in ("econ_fin", "mgmt", "cn_top", "working_papers"):
            br["category"] = "econ_fin"
        br["tags"] = (br.get("tags") or ["实证研究"])[:2]
        if src_c:
            br["journal_issn"] = src_c.get("journal_issn", "")
            br["journal_name"] = src_c.get("journal", "")
        mt = normalize_matched_topics(br)
        br["matched_topics"] = mt
        br["relevance_note"] = str(br.get("relevance_note") or "").strip()[:120] if mt else ""
        briefs.append(br)

    counts = {"econ_fin": 0, "mgmt": 0, "cn_top": 0, "working_papers": 0}
    journals = set()
    topic_matched_urls = set()
    for ld in leads:
        src_c = cand_by_url.get(ld["url"])
        if src_c and src_c.get("category") in counts:
            counts[src_c["category"]] += 1
        else:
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
        if ld.get("matched_topics"):
            topic_matched_urls.add(ld["url"])

    for br in briefs:
        counts[br["category"]] += 1
        journals.add((br.get("source") or "").split()[0].strip())
        if br.get("matched_topics"):
            topic_matched_urls.add(br["url"])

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

    chart = dict(data.get("chart") or {})
    bars = [b for b in (chart.get("bars") or []) if isinstance(b, dict) and b.get("label") and int(b.get("count", 0)) > 0][:5]
    if not bars:
        default_bars = [
            {"label": "经济与金融", "count": counts["econ_fin"]},
            {"label": "组织与管理", "count": counts["mgmt"]},
            {"label": "中文经管前沿", "count": counts["cn_top"]},
            {"label": "工作论文速递", "count": counts["working_papers"]},
        ]
        bars = [b for b in default_bars if b["count"] > 0]
        if not bars:
            bars = [{"label": "经济与金融", "count": 1}]
    else:
        bars = [{"label": str(b["label"]), "count": int(b["count"])} for b in bars]
        if total > 0:
            diff = total - sum(b["count"] for b in bars)
            if diff > 0:
                bars[0]["count"] += diff
            elif diff < 0:
                rem = -diff
                for b in sorted(bars, key=lambda x: x["count"], reverse=True):
                    if rem <= 0:
                        break
                    can_cut = max(0, b["count"] - 1)
                    cut = min(can_cut, rem)
                    b["count"] -= cut
                    rem -= cut
                if rem > 0:
                    while len(bars) > 1 and rem > 0:
                        popped = bars.pop()
                        rem -= popped["count"]
                    if rem < 0:
                        bars[0]["count"] += -rem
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
            "topic_matched": len(topic_matched_urls),
            "active_topics": active_topic_names,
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
    topic_cfg = load_custom_topics()
    _, custom_issn_map, remote_topics = pull_remote_subscribers()
    if remote_topics:
        topic_cfg = merge_topic_configs(topic_cfg, remote_topics, max_topics=MAX_SHARED_TOPIC_POOL)
    if topic_cfg.get("topics"):
        print(
            f"      已加载定制选题配置：{len(topic_cfg['topics'])} 项"
            f"（含云端共享池 {len(remote_topics)} 项；跨刊白名单：{'已启用' if topic_cfg.get('expand_whitelist') else '未启用/预留'}）"
        )
    candidates = fetch_all_candidates(
        hist.get("sent_keys"), custom_issn_map=custom_issn_map, topic_cfg=topic_cfg
    )
    cat_counts = {}
    for c in candidates:
        cat_counts[c["category"]] = cat_counts.get(c["category"], 0) + 1
    topic_cand_hits = sum(1 for c in candidates if c.get("matched_topics"))
    print(
        f"      抓取到未推送候选文献 {len(candidates)} 篇：{cat_counts}"
        + (f"（一级粗筛命中定制选题 {topic_cand_hits} 篇）" if topic_cfg.get("topics") else "")
    )

    if len(candidates) < 3:
        print("NO_UPDATES: 今日无足够新增文献。")
        raise SystemExit(10)

    print(f"[2/3] 正在调用大模型 ({model} @ {base_url}) 生成全经管四维精读与报版内容...")
    sys_prompt, user_prompt = build_prompts(candidates, dt, issue_num, topic_cfg=topic_cfg)
    raw_text = call_llm(base_url, api_key, model, sys_prompt, user_prompt)
    parsed = extract_json_object(raw_text)
    final_data = sanitize_and_finalize(parsed, candidates, dt, issue_num, topic_cfg=topic_cfg)

    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(final_data, fh, ensure_ascii=False, indent=2)

    if not args.dry_history:
        used_urls = {x.get("url") for x in (final_data["leads"] + final_data["briefs"])}
        new_keys = [item_dedup_key(c) for c in candidates if c.get("url") in used_urls]
        save_history(hist, new_keys, final_data["date_iso"], issue_num)

    st = final_data["stats"]
    topic_info_str = f" | 选题命中={st.get('topic_matched', 0)}" if st.get("active_topics") else ""
    print(
        f"[3/3] 已写入 {OUT_JSON} | {final_data['issue']} | 头条：《{final_data['headline']}》 | "
        f"共 {st['total']} 篇 / {st['journals_updated']} 种刊物 "
        f"(经金{st['econ_fin']}/管理{st['mgmt']}/中文{st['cn_top']}/WP{st['working_papers']})"
        f"{topic_info_str} | 插画={final_data['hero_img'] or '矢量兜底'}"
    )


if __name__ == "__main__":
    main()
