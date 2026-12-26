# -*- coding: utf-8 -*-
"""学术快报 v2.7 · 云端全维度 UTD24 ∪ FT50 经管顶刊与工作论文抓取管线（GitHub Actions 专用 / 跨平台）
数据源（面向高校经管 6 大细分方向 · UTD24 ∪ FT50(2026-04-29修订版) 去重并集全部默认启用 + 保留原刊）：
1. 英文经济/计量/金融/会计 25 大顶刊（OpenAlex 4 组并发批量 ISSN，单批 ≤ 7 刊防挤占）
2. 英文管理/战略/创业/组织/心理社会/营销/运营/信息系统 36 大顶刊（OpenAlex 4 组并发批量 ISSN，单批 ≤ 10 刊 + HBR 官方 Atom 桥接）
3. 中文经管 9 大顶刊官网直连（《管理世界》《中国工业经济》《财贸经济》《金融研究》
   《经济理论与经济管理》《管理科学学报》《南开管理评论》《财经研究》《外国经济与管理》）
4. 工作论文日更双源：NBER 官方 RSS + arXiv Economics & Quantitative Finance 官方 RSS（单日限额防淹没）
5. 基于 sent_history.json 自动去重，调用 OpenAI 兼容大模型（默认 DashScope kimi-k3.1-pro，每日仅 1 次调用）
   生成老报纸全经管均衡版 newspaper_content.json，自动匹配 1930s 复古铜版主题插画与论文真图。
"""
import argparse
import concurrent.futures
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

BASE = os.path.dirname(os.path.abspath(__file__))
HISTORY_PATH = os.path.join(BASE, "sent_history.json")
SUBSCRIBERS_CACHE_PATH = os.path.join(BASE, "active_subscribers.json")
TOPICS_PATH = os.path.join(BASE, "topics.json")
OUT_JSON = os.path.join(BASE, "newspaper_content.json")
OUT_PUBLIC_JSON = os.path.join(BASE, "newspaper_public.json")
DELIVERY_LEDGER_PATH = os.path.join(BASE, "delivery_ledger.json")

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
OA_MAILTO = (os.environ.get("GMAIL_ADDRESS") or "").strip() or "academic-briefing@users.noreply.github.com"

# ---- 权威榜单版本溯源（UTD24 ∪ FT50 去重并集默认启用 + 保留全部原有经管顶刊）----
JOURNAL_LIST_PROVENANCE = {
    "utd24": {
        "name": "UTD Top 100 Business School Research Rankings (24 Journals)",
        "version_date": "1990–2026 (live-verified 2026-12-26)",
        "source": "UT Dallas Naveen Jindal School of Management",
        "source_url": "https://jsom.utdallas.edu/the-utd-top-100-business-school-research-rankings/list-of-journals",
        "count": 24,
        "notes": "包含 Journal of Operations Management (JOpM, 0272-6963) 与 INFORMS Journal on Computing (IJOC, OpenAlex issn_l 0899-1499 / print 1091-9856)；不含 Journal of Management (JOM, 0149-2063)。",
    },
    "ft50": {
        "name": "Financial Times Top 50 Research Journals (FT50)",
        "version_date": "2026-04-29 (updating 2016-09 edition)",
        "source": "Financial Times Research Rank (confirmed via Times Higher Education / OUP / Poets&Quants)",
        "source_url": "https://www.ft.com/content/3405a512-5cbb-11e1-8f1f-00144feabdc0",
        "count": 50,
        "added_in_2026": ("1941-6520", "0003-1224", "0956-7976"),
        "removed_in_2026": ("0018-7267", "0167-4544", "0170-8406"),
        "notes": "2026-04-29 修订版新增 AMA/ASR/Psychological Science，移出 Human Relations/JBE/Organization Studies；其中 Organization Studies 属原主池已保留，Human Relations 与 JBE 纳入下一梯队白名单。",
    },
}

# Print/eISSN 与 OpenAlex issn_l 别名归一化映射（防订阅或匹配时重复计刊）
ISSN_ALIASES = {
    "1091-9856": "0899-1499",  # INFORMS Journal on Computing (Print ISSN -> OpenAlex issn_l)
    "1526-5528": "0899-1499",  # INFORMS Journal on Computing (eISSN -> OpenAlex issn_l)
    "2326-3245": "0899-1499",  # INFORMS Journal on Computing (legacy eISSN -> OpenAlex issn_l)
    "1532-9194": "1532-8937",  # MIT Sloan Management Review (Print ISSN -> OpenAlex issn_l)
    "1945-7790": "1945-7782",  # AEJ: Applied Economics (eISSN -> Print ISSN)
    "1945-774X": "1945-7731",  # AEJ: Economic Policy (eISSN -> Print ISSN)
}


def normalize_issn(issn):
    raw = str(issn or "").strip().upper()
    return ISSN_ALIASES.get(raw, raw)


# ---- 英文经管 61 大顶刊默认主池（UTD24[24] ∪ FT50-2026[50] = 51 刊 + 10 保留原刊；分 8 组并发查 OpenAlex，每批 ≤ 10 刊）----

# 批次 1：英文经济学综合 7 大顶刊（Top 5 [FT50] + REStat + JEEA）
ECON_TOP_ISSN_MAP = {
    "0002-8282": ("American Economic Review", "AER"),
    "0012-9682": ("Econometrica", "Econometrica"),
    "0022-3808": ("Journal of Political Economy", "JPE"),
    "0033-5533": ("The Quarterly Journal of Economics", "QJE"),
    "0034-6527": ("The Review of Economic Studies", "REStud"),
    "0034-6535": ("Review of Economics and Statistics", "REStat"),
    "1542-4766": ("Journal of the European Economic Association", "JEEA"),
}

# 批次 2：英文宏观/公共/劳动/计量与政策 7 大顶刊（原有保留高影响力经济计量刊）
ECON_FIELD_METRICS_ISSN_MAP = {
    "0304-3932": ("Journal of Monetary Economics", "JME"),
    "0047-2727": ("Journal of Public Economics", "JPubE"),
    "0734-306X": ("Journal of Labor Economics", "JOLE"),
    "0304-4076": ("Journal of Econometrics", "JoE"),
    "0735-0015": ("Journal of Business & Economic Statistics", "JBES"),
    "1945-7782": ("American Economic Journal: Applied Economics", "AEJ:Applied"),
    "1945-7731": ("American Economic Journal: Economic Policy", "AEJ:Policy"),
}

# 批次 3：英文金融 5 大顶刊（UTD24 3 刊 + FT50 JFQA / RoF）
FIN_CORE_ISSN_MAP = {
    "0022-1082": ("Journal of Finance", "JF"),
    "0304-405X": ("Journal of Financial Economics", "JFE"),
    "0893-9454": ("The Review of Financial Studies", "RFS"),
    "0022-1090": ("Journal of Financial and Quantitative Analysis", "JFQA"),
    "1572-3097": ("Review of Finance", "RoF"),
}

# 批次 4：英文会计 6 大顶刊（UTD24 3 刊 + FT50 CAR / RAST / AOS）
ACCT_CORE_ISSN_MAP = {
    "0165-4101": ("Journal of Accounting and Economics", "JAE"),
    "0021-8456": ("Journal of Accounting Research", "JAR"),
    "0001-4826": ("The Accounting Review", "TAR"),
    "0823-9150": ("Contemporary Accounting Research", "CAR"),
    "1380-6653": ("Review of Accounting Studies", "RAST"),
    "0361-3682": ("Accounting, Organizations and Society", "AOS"),
}

# 向后兼容别名（金融 5 刊 + 会计 6 刊 = 11 刊）
FIN_ACCT_ISSN_MAP = {
    **FIN_CORE_ISSN_MAP,
    **ACCT_CORE_ISSN_MAP,
}

# 批次 5：英文战略、组织理论与一般管理 10 大顶刊（含 JOM = Journal of Management [0149-2063, FT50] 与保留原刊 OrgStud）
MGMT_ORG_ISSN_MAP = {
    "1047-7039": ("Organization Science", "OS"),
    "0001-8392": ("Administrative Science Quarterly", "ASQ"),
    "0001-4273": ("Academy of Management Journal", "AMJ"),
    "0363-7425": ("Academy of Management Review", "AMR"),
    "0143-2095": ("Strategic Management Journal", "SMJ"),
    "0149-2063": ("Journal of Management", "JOM"),
    "0047-2506": ("Journal of International Business Studies", "JIBS"),
    "0048-7333": ("Research Policy", "RP"),
    "0170-8406": ("Organization Studies", "OrgStud"),
    "0022-2380": ("Journal of Management Studies", "JMS"),
}

# 批次 6：英文创业、组织行为、人力资源与行为核心刊 9 大顶刊（含 FT50 2026 新增 AMA / ASR / Psychological Science）
MGMT_ENTREP_OB_ISSN_MAP = {
    "1941-6520": ("Academy of Management Annals", "AMA"),
    "0883-9026": ("Journal of Business Venturing", "JBV"),
    "1042-2587": ("Entrepreneurship Theory and Practice", "ETP"),
    "1932-4391": ("Strategic Entrepreneurship Journal", "SEJ"),
    "0021-9010": ("Journal of Applied Psychology", "JAP"),
    "0749-5978": ("Organizational Behavior and Human Decision Processes", "OBHDP"),
    "0090-4848": ("Human Resource Management", "HRM"),
    "0003-1224": ("American Sociological Review", "ASR"),
    "0956-7976": ("Psychological Science", "PsychSci"),
}

# 批次 7：英文管理科学、运营与数智信息系统 9 大顶刊（含 JOpM = Journal of Operations Management [0272-6963] 与 UTD24 独有 IJOC [0899-1499]）
MGMT_OPS_IS_ISSN_MAP = {
    "0025-1909": ("Management Science", "MS"),
    "0030-364X": ("Operations Research", "OR"),
    "1059-1478": ("Production and Operations Management", "POM"),
    "1523-4614": ("Manufacturing & Service Operations Management", "M&SOM"),
    "0272-6963": ("Journal of Operations Management", "JOpM"),
    "1047-7047": ("Information Systems Research", "ISR"),
    "0276-7783": ("MIS Quarterly", "MISQ"),
    "0899-1499": ("INFORMS Journal on Computing", "IJOC"),
    "0742-1222": ("Journal of Management Information Systems", "JMIS"),
}

# 批次 8：英文市场营销与管理评论 8 大顶刊（注：HBR 在 OpenAlex 2021-07 后停更，同步由官方 Atom 源 fetch_hbr_atom 桥接补齐）
MGMT_MKT_PRAC_ISSN_MAP = {
    "0732-2399": ("Marketing Science", "MktSci"),
    "0093-5301": ("Journal of Consumer Research", "JCR"),
    "0022-2429": ("Journal of Marketing", "JM"),
    "0022-2437": ("Journal of Marketing Research", "JMR"),
    "0092-0703": ("Journal of the Academy of Marketing Science", "JAMS"),
    "1057-7408": ("Journal of Consumer Psychology", "JCP"),
    "1532-8937": ("MIT Sloan Management Review", "SMR"),
    "0017-8012": ("Harvard Business Review", "HBR"),
}

# 向后兼容别名（营销/运营/信管/管理评论合并）
MGMT_MKT_OPS_IS_ISSN_MAP = {
    **MGMT_OPS_IS_ISSN_MAP,
    **MGMT_MKT_PRAC_ISSN_MAP,
}

# 向后兼容的学科总映射（25 经金会计 + 36 管理创业行为运营营销信管 = 61 本英文顶刊）
ECON_FIN_ISSN_MAP = {
    **ECON_TOP_ISSN_MAP,
    **ECON_FIELD_METRICS_ISSN_MAP,
    **FIN_CORE_ISSN_MAP,
    **ACCT_CORE_ISSN_MAP,
}
MGMT_ISSN_MAP = {
    **MGMT_ORG_ISSN_MAP,
    **MGMT_ENTREP_OB_ISSN_MAP,
    **MGMT_OPS_IS_ISSN_MAP,
    **MGMT_MKT_PRAC_ISSN_MAP,
}

# 权威榜单标准 ISSN 集合（用于程序化核验 UTD24[24/24] 与 FT50-2026[50/50] 100% 启用）
UTD24_ISSNS = frozenset({
    # Accounting (3)
    "0001-4826", "0165-4101", "0021-8456",
    # Finance (3)
    "0022-1082", "0304-405X", "0893-9454",
    # Information Systems (3)
    "1047-7047", "0899-1499", "0276-7783",
    # Marketing (4)
    "0093-5301", "0022-2429", "0022-2437", "0732-2399",
    # Management, Operations & Quantitative Methods (5)
    "0025-1909", "0030-364X", "0272-6963", "1523-4614", "1059-1478",
    # Management, Strategy & IB (6)
    "0001-4273", "0363-7425", "0001-8392", "1047-7039", "0047-2506", "0143-2095",
})

FT50_ISSNS = frozenset({
    # Economics (5)
    "0002-8282", "0012-9682", "0022-3808", "0033-5533", "0034-6527",
    # Finance (5)
    "0022-1082", "0304-405X", "0893-9454", "0022-1090", "1572-3097",
    # Accounting (6)
    "0165-4101", "0021-8456", "0001-4826", "0823-9150", "1380-6653", "0361-3682",
    # Management, Strategy, Org & IB (9)
    "0001-4273", "0363-7425", "0001-8392", "1047-7039", "0143-2095",
    "0149-2063", "0047-2506", "0048-7333", "0022-2380",
    # Entrepreneurship, Annals, OB, HRM & Core Behavioral Sciences (9; incl. 2026-04-29 added AMA/ASR/PsychSci)
    "1941-6520", "0883-9026", "1042-2587", "1932-4391", "0021-9010",
    "0749-5978", "0090-4848", "0003-1224", "0956-7976",
    # Operations & Information Systems (8; excludes UTD24-only IJOC)
    "0025-1909", "0030-364X", "1059-1478", "1523-4614", "0272-6963",
    "1047-7047", "0276-7783", "0742-1222",
    # Marketing & Practitioner Reviews (8)
    "0732-2399", "0093-5301", "0022-2429", "0022-2437", "0092-0703",
    "1057-7408", "1532-8937", "0017-8012",
})

ENGLISH_OPENALEX_BATCHES = (
    ("econ_top", ECON_TOP_ISSN_MAP, "econ_fin", 35),
    ("econ_field_metrics", ECON_FIELD_METRICS_ISSN_MAP, "econ_fin", 35),
    ("fin_core", FIN_CORE_ISSN_MAP, "econ_fin", 30),
    ("acct_core", ACCT_CORE_ISSN_MAP, "econ_fin", 30),
    ("mgmt_org", MGMT_ORG_ISSN_MAP, "mgmt", 35),
    ("mgmt_entrep_ob", MGMT_ENTREP_OB_ISSN_MAP, "mgmt", 35),
    ("mgmt_ops_is", MGMT_OPS_IS_ISSN_MAP, "mgmt", 40),
    ("mgmt_mkt_prac", MGMT_MKT_PRAC_ISSN_MAP, "mgmt", 35),
)

# 预留下一梯队跨刊白名单（20 本经实测的非重叠高质量经管/交叉刊，含 2016 FT50 移出的 HR/JBE；默认 expand_whitelist=False 不启用）
EXPANDED_WHITELIST_ISSNS = {
    "0095-0696": ("Journal of Environmental Economics and Management", "JEEM", "econ_fin"),
    "0921-8009": ("Ecological Economics", "EcoEcon", "econ_fin"),
    "0304-3878": ("Journal of Development Economics", "JDE", "econ_fin"),
    "0022-1996": ("Journal of International Economics", "JIE", "econ_fin"),
    "0741-6261": ("The RAND Journal of Economics", "RAND", "econ_fin"),
    "1945-7707": ("American Economic Journal: Macroeconomics", "AEJ:Macro", "econ_fin"),
    "1945-7669": ("American Economic Journal: Microeconomics", "AEJ:Micro", "econ_fin"),
    "1042-9573": ("Journal of Financial Intermediation", "JFI", "econ_fin"),
    "0929-1199": ("Journal of Corporate Finance", "JCF", "econ_fin"),
    "0378-4266": ("Journal of Banking & Finance", "JBF", "econ_fin"),
    "0278-4254": ("Journal of Accounting and Public Policy", "JAPP", "econ_fin"),
    "0278-0380": ("Auditing: A Journal of Practice & Theory", "AJPT", "econ_fin"),
    "0031-5826": ("Personnel Psychology", "PPsych", "mgmt"),
    "0167-4544": ("Journal of Business Ethics", "JBE", "mgmt"),
    "0018-7267": ("Human Relations", "HR", "mgmt"),
    "0377-2217": ("European Journal of Operational Research", "EJOR", "mgmt"),
    "0022-4359": ("Journal of Retailing", "JR", "mgmt"),
    "0011-7315": ("Decision Sciences", "DS", "mgmt"),
    "0008-1256": ("California Management Review", "CMR", "mgmt"),
    "0894-3796": ("Journal of Organizational Behavior", "JOB", "mgmt"),
}

# arXiv 经济学与量化金融官方 RSS 分类
ARXIV_ECON_QFIN_CATS = ("econ.GN", "econ.EM", "econ.TH", "q-fin.EC", "q-fin.MF", "q-fin.GN")

# 高校经管种子推广版统一契约：3 类高校读者身份 + 6 大细分方向包（对齐 61 英文主池刊 + 9 中文顶刊 + NBER/arXiv）
VALID_ROLES = ("undergrad", "grad", "faculty")
MAX_SHARED_TOPIC_POOL = 12

TRACK_PACKS = {
    "all_econ_mgmt": {
        "label": "全经管均衡",
        "core_issns": tuple(ECON_FIN_ISSN_MAP.keys()) + tuple(MGMT_ISSN_MAP.keys()),
        "supplement_issns": (),
        "cn_journals": (
            "管理世界", "中国工业经济", "财贸经济", "金融研究",
            "经济理论与经济管理", "管理科学学报", "南开管理评论", "财经研究", "外国经济与管理",
        ),
        "include_nber": True,
        "keywords": (),
    },
    "econ_macro_policy": {
        "label": "宏观经济与公共政策",
        "core_issns": (
            "0002-8282", "0012-9682", "0022-3808", "0033-5533", "0034-6527",
            "0034-6535", "1542-4766", "0304-3932", "0047-2727", "0734-306X",
            "1945-7782", "1945-7731",
        ),
        "supplement_issns": ("0304-3878", "0022-1996"),
        "cn_journals": ("管理世界", "中国工业经济", "财贸经济", "财经研究", "经济理论与经济管理"),
        "include_nber": True,
        "keywords": (),
    },
    "finance_asset": {
        "label": "公司金融与资本市场",
        "core_issns": ("0022-1082", "0304-405X", "0893-9454", "0022-1090", "1572-3097", "0002-8282"),
        "supplement_issns": ("1042-9573", "0929-1199"),
        "cn_journals": ("金融研究", "财贸经济", "财经研究"),
        "include_nber": True,
        "keywords": (),
    },
    "mgmt_org_strategy": {
        "label": "战略管理与组织行为",
        "core_issns": (
            "0001-4273", "0363-7425", "0001-8392", "1047-7039",
            "0143-2095", "0149-2063", "0047-2506", "0048-7333", "0170-8406", "0022-2380",
            "1941-6520", "0883-9026", "1042-2587", "1932-4391", "0021-9010",
            "0749-5978", "0090-4848", "0003-1224", "0956-7976", "0017-8012", "1532-8937",
        ),
        "supplement_issns": ("0031-5826", "0894-3796"),
        "cn_journals": ("管理世界", "南开管理评论", "管理科学学报", "外国经济与管理"),
        "include_nber": False,
        "keywords": (),
    },
    "accounting_gov": {
        "label": "会计审计与公司治理",
        "core_issns": (
            "0165-4101", "0021-8456", "0001-4826", "0823-9150", "1380-6653", "0361-3682",
            "0022-1082", "0304-405X", "0022-1090", "1572-3097",
        ),
        "supplement_issns": ("0278-4254", "0278-0380"),
        "cn_journals": ("管理世界", "财经研究", "南开管理评论", "管理科学学报"),
        "include_nber": False,
        "keywords": (),
    },
    "marketing_ops_is": {
        "label": "营销、运营与数智信息系统",
        "core_issns": (
            "0025-1909", "0030-364X", "1059-1478", "1523-4614", "0272-6963",
            "1047-7047", "0276-7783", "0899-1499", "0742-1222",
            "0732-2399", "0093-5301", "0022-2429", "0022-2437", "0092-0703", "1057-7408",
        ),
        "supplement_issns": ("0377-2217", "0022-4359", "0011-7315"),
        "cn_journals": ("管理科学学报", "外国经济与管理", "南开管理评论"),
        "include_nber": False,
        "keywords": (),
    },
    "econometrics_methods": {
        "label": "计量方法与因果推断",
        "core_issns": (
            "0012-9682", "0304-4076", "0735-0015", "0002-8282", "0033-5533",
            "0022-3808", "0034-6527", "0034-6535", "1945-7782", "0025-1909", "0899-1499",
        ),
        "supplement_issns": (),
        "cn_journals": ("中国工业经济", "管理世界", "财经研究"),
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
    r"service awards|book review|errata|issue editorial|forthcoming|"
    r"code and data repository|online supplement|replication package|fm\s+[ivx]+:)",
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


def _extract_openalex_pdf_url(work):
    """提取 OpenAlex 作品的开源 PDF 链接（遍历 best_oa / primary / locations；无公开 PDF 返回空串）。"""
    best_oa = work.get("best_oa_location") or {}
    prim = work.get("primary_location") or {}
    oa = work.get("open_access") or {}
    cands = [best_oa.get("pdf_url"), prim.get("pdf_url")]
    for loc in work.get("locations") or []:
        if isinstance(loc, dict) and loc.get("pdf_url"):
            cands.append(loc.get("pdf_url"))
    if str(oa.get("oa_url") or "").lower().endswith(".pdf"):
        cands.append(oa.get("oa_url"))
    for cand in cands:
        u = (cand or "").strip()
        if u.startswith(("http://", "https://")):
            return u
    return ""


def _extract_cn_pdf_url(page_html, base_url):
    """从中文顶刊摘要页提取公开 PDF 直链（若无则返回空串）。"""
    m = re.search(r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)["\']', page_html, re.I)
    if not m:
        m = re.search(r'href=["\']([^"\']+(?:\.pdf|createpdf|downloadpdf|fileType=pdf)[^"\']*)["\']', page_html, re.I)
    if not m:
        return ""
    href = html.unescape(m.group(1)).strip()
    if not href:
        return ""
    if href.startswith("http"):
        return href
    return urllib.parse.urljoin(base_url.rstrip("/") + "/", href.lstrip("/"))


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
                    "pdf_url": _extract_openalex_pdf_url(w),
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
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        ct = resp.headers.get("Content-Type", "")
        text = raw.decode("utf-8", errors="replace")
        if "gb" in ct.lower() or "charset=gb" in text[:1000].lower():
            try:
                text = raw.decode("gb18030", errors="replace")
            except Exception:
                pass
        return text


def decode_openalex_abstract(inv_idx):
    if not isinstance(inv_idx, dict) or not inv_idx:
        return ""
    words = {}
    for word, positions in inv_idx.items():
        for pos in positions:
            words[pos] = word
    return " ".join(words[k] for k in sorted(words))[:900]


def fetch_openalex_batch(issn_map, category, per_page=35):
    norm_map = {k.upper(): v for k, v in issn_map.items()}
    # HBR (0017-8012) 在 OpenAlex 于 2021-07 后停止索引，避免无效占用过滤项，由 fetch_hbr_atom() 官方源桥接
    query_issns = [k for k in norm_map.keys() if k != "0017-8012"]
    if not query_issns:
        return []
    issns = "|".join(query_issns)
    year = bj_now().year
    url = (
        f"https://api.openalex.org/works?"
        f"filter=primary_location.source.issn:{issns},publication_year:{year-1}-{year}"
        f"&sort=publication_date:desc&per-page={per_page}&mailto={OA_MAILTO}"
    )
    items = []
    data = None
    last_exc = None
    for attempt in range(2):
        try:
            data = http_get_json(url, timeout=25)
            break
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(0.8)
    if data is None:
        print(f"[WARN] OpenAlex batch {category} failed: {last_exc}", file=sys.stderr)
        return items
    try:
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
                s_up = (s_issn or "").upper()
                if s_up in norm_map:
                    j_name, j_abbr = norm_map[s_up][:2]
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
                    "pdf_url": _extract_openalex_pdf_url(w),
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
            nber_pdf = (
                f"https://www.nber.org/system/files/working_papers/{wp_id}/{wp_id}.pdf"
                if wp_id.startswith("w") else ""
            )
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
                    "pdf_url": nber_pdf,
                    "doi": wp_id,
                    "date": bj_now().strftime("%Y-%m-%d"),
                }
            )
    except Exception as exc:
        print(f"[WARN] NBER RSS failed: {exc}", file=sys.stderr)
    return items


def fetch_arxiv_econ_qfin_rss(categories=ARXIV_ECON_QFIN_CATS, limit_per_cat=4, max_total=12):
    """官方 arXiv RSS（Economics & Quantitative Finance）：零限流、补强计量方法/AI 经济学/量化金融日更。"""
    dc_creator_tag = "{http://purl.org/dc/elements/1.1/}creator"
    today_str = bj_now().strftime("%Y-%m-%d")

    def _fetch_cat(cat):
        out = []
        try:
            xml_txt = http_get_text(f"https://rss.arxiv.org/rss/{cat}", timeout=16)
            root = ET.fromstring(xml_txt)
            for item in root.findall(".//item")[:limit_per_cat]:
                title = clean_html_text(item.findtext("title") or "")
                link = (item.findtext("link") or "").strip()
                if not title or not link or len(title) < 10:
                    continue
                raw_desc = clean_html_text(item.findtext("description") or "")
                m_abs = re.search(r"Abstract:\s*(.+)$", raw_desc, re.S | re.I)
                abstract = (m_abs.group(1) if m_abs else raw_desc).strip()[:850]
                raw_au = clean_html_text(item.findtext(dc_creator_tag) or "")
                au_parts = [p.strip() for p in re.split(r"[,;]+", raw_au) if p.strip()]
                authors = (" · ".join(au_parts[:4]) + (" 等" if len(au_parts) > 4 else "")) if au_parts else "arXiv Authors"
                m_id = re.search(r"/abs/([0-9]{4}\.[0-9]+)", link)
                aid = f"arXiv:{m_id.group(1)}" if m_id else link
                arxiv_pdf = f"https://arxiv.org/pdf/{m_id.group(1)}.pdf" if m_id else ""
                out.append(
                    {
                        "category": "working_papers",
                        "journal": "arXiv Economics & Finance",
                        "journal_abbr": f"arXiv {cat}",
                        "wp_source": "arxiv",
                        "source_label": f"arXiv {cat}",
                        "title": title,
                        "authors": authors,
                        "abstract": abstract,
                        "url": link,
                        "pdf_url": arxiv_pdf,
                        "doi": aid,
                        "date": today_str,
                    }
                )
        except Exception as exc:
            print(f"[WARN] arXiv RSS {cat} failed: {exc}", file=sys.stderr)
        return out

    items = []
    seen = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(categories))) as pool:
        for batch in pool.map(_fetch_cat, categories):
            for it in batch:
                k = item_dedup_key(it)
                if k and k not in seen:
                    seen.add(k)
                    items.append(it)
                    if len(items) >= max_total:
                        return items
    return items


def fetch_hbr_atom(limit=4):
    """Harvard Business Review 官方 Atom 源桥接（OpenAlex S41416626 在 2021-07 后停止索引 HBR 新文，通过官方 Atom 补齐）。"""
    items = []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    try:
        xml_txt = http_get_text("http://feeds.hbr.org/harvardbusiness", timeout=16)
        root = ET.fromstring(xml_txt)
        for entry in root.findall("a:entry", ns):
            title = clean_html_text(entry.findtext("a:title", "", ns) or "")
            if not title or len(title) < 12 or SKIP_TITLE_PATTERNS.search(title):
                continue
            authors = [
                clean_html_text(a.findtext("a:name", "", ns) or "")
                for a in entry.findall("a:author", ns)
            ]
            authors = [a for a in authors if a]
            # 过滤纯编辑部年度盘点/播客合集，保留署名研究与管理实务文章
            if not authors or all(a.lower() in ("hbr editors", "harvard business review") for a in authors):
                continue
            link_el = entry.find("a:link[@rel='alternate']", ns)
            if link_el is None:
                link_el = entry.find("a:link", ns)
            href = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
            if not href:
                continue
            url = href if href.startswith("http") else f"https://hbr.org/{href.lstrip('/')}"
            updated = (
                entry.findtext("a:updated", "", ns)
                or entry.findtext("a:published", "", ns)
                or ""
            ).strip()
            pub_date = updated[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", updated) else bj_now().strftime("%Y-%m-%d")
            ym = pub_date[:7].replace("-", ".")
            summary = clean_html_text(entry.findtext("a:summary", "", ns) or "")[:700]
            items.append(
                {
                    "category": "mgmt",
                    "journal": "Harvard Business Review",
                    "journal_abbr": "HBR",
                    "journal_issn": "0017-8012",
                    "source_label": f"HBR {ym}",
                    "title": title,
                    "authors": " · ".join(authors[:4]) + (" 等" if len(authors) > 4 else ""),
                    "abstract": summary,
                    "url": url,
                    "pdf_url": "",
                    "doi": url,
                    "date": pub_date,
                }
            )
            if len(items) >= limit:
                break
    except Exception as exc:
        print(f"[WARN] HBR Atom feed failed: {exc}", file=sys.stderr)
    return items


CN_SKIP_WORDS = ("征文", "启事", "通知", "公示", "办法", "投稿", "审稿", "声明", "版权", "下载", "简介", "指南", "大赛", "编委会", "广告", "订阅")


def _strip_script_style(raw_html):
    return re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw_html or "", flags=re.S | re.I)


def fetch_ajcass_cn(base_url, journal_name, limit=6):
    """通用 AJCASS 期刊平台解析器（适用于《中国工业经济》《财贸经济》等社科院系官网）。"""
    items = []
    base = base_url.rstrip("/")
    try:
        body = http_get_text(base + "/", timeout=14)
        raw_links = re.findall(r'<a[^>]+href=["\'](/Magazine/Show\?(?:id|ID)=\d+)["\'][^>]*>(.*?)</a>', body, re.S)
        seen = set()
        picked = []
        for href, text in raw_links:
            t = re.sub(r"^\[\d+\]\s*", "", clean_html_text(text)).strip()
            if not t or len(t) < 7 or any(w in t for w in CN_SKIP_WORDS):
                continue
            full_url = base + href
            if full_url in seen:
                continue
            seen.add(full_url)
            picked.append((full_url, t))
            if len(picked) >= limit:
                break

        for url, title in picked:
            authors = f"{journal_name}作者"
            abstract = ""
            pdf_url = ""
            issue_label = f"{journal_name}{bj_now().year}年"
            try:
                pg = http_get_text(url, timeout=11)
                pdf_url = _extract_cn_pdf_url(pg, base)
                plain = clean_html_text(_strip_script_style(pg))
                m_abs = (
                    re.search(r"【摘要】\s*(.{20,1800}?)(?:【关键词】|【中图分类号】|【基金项目】|【引文|查看全文|$)", plain)
                    or re.search(r"摘要[：:]\s*</[^>]+>\s*<[^>]+>(.*?)</", pg, re.S)
                    or re.search(r'class="[^"]*abs[^"]*"[^>]*>(.*?)</', pg, re.S | re.I)
                )
                if m_abs:
                    abstract = clean_html_text(m_abs.group(1))[:700]
                m_meta_desc = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', pg, re.I)
                if not abstract and m_meta_desc:
                    abstract = clean_html_text(m_meta_desc.group(1))[:700]
                m_au_box = re.search(r"【作者】\s*(.{2,80}?)(?:【单位】|【摘要】|【机构】)", plain)
                m_au = re.search(r'<meta[^>]+name="citation_author"[^>]+content="([^"]+)"', pg, re.I)
                if m_au:
                    authors = clean_html_text(m_au.group(1))
                elif m_au_box:
                    au_s = re.sub(r"\s+", " · ", m_au_box.group(1).strip())
                    if au_s:
                        authors = au_s[:80]
                m_iss = re.search(r"(202\d)\s*年\s*第?\s*(\d{1,2})\s*期", pg)
                if m_iss:
                    issue_label = f"{journal_name}{m_iss.group(1)}年第{int(m_iss.group(2))}期"
            except Exception:
                pass
            items.append(
                {
                    "category": "cn_top",
                    "journal": journal_name,
                    "journal_abbr": journal_name,
                    "source_label": issue_label,
                    "title": title,
                    "authors": authors,
                    "abstract": abstract,
                    "url": url,
                    "pdf_url": pdf_url,
                    "doi": url,
                    "date": bj_now().strftime("%Y-%m-%d"),
                }
            )
    except Exception as exc:
        print(f"[WARN] {journal_name} (AJCASS) fetch failed: {exc}", file=sys.stderr)
    return items


def fetch_cie_cn(limit=6):
    """直连《中国工业经济》官网抓最新卷期真实论文与摘要。"""
    return fetch_ajcass_cn("https://ciejournal.ajcass.com", "《中国工业经济》", limit=limit)


def fetch_cmjj_cn(limit=6):
    """直连《财贸经济》官网抓最新卷期真实论文与摘要。"""
    return fetch_ajcass_cn("https://cmjj.ajcass.com", "《财贸经济》", limit=limit)


def fetch_magtech_cn(current_url, journal_name, limit=6):
    """通用 Magtech 期刊平台解析器（适用于《金融研究》《经济理论与经济管理》等开放目录页）。"""
    items = []
    try:
        body = http_get_text(current_url, timeout=14)
        raw_links = re.findall(
            r'<a[^>]+href=["\']([^"\']*(?:/CN/abstract/abstract\d+\.shtml|/CN/Y202\d/V\d+/I\d+/\d+)[^"\']*)["\'][^>]*>(.*?)</a>',
            body,
            re.S | re.I,
        )
        seen = set()
        picked = []
        for href, text in raw_links:
            t = clean_html_text(text)
            if not t or len(re.findall(r"[\u4e00-\u9fff]", t)) < 6 or any(w in t for w in CN_SKIP_WORDS):
                continue
            full_url = urllib.parse.urljoin(current_url, html.unescape(href))
            if full_url in seen:
                continue
            seen.add(full_url)
            picked.append((full_url, t))
            if len(picked) >= limit:
                break

        for url, title in picked:
            authors = f"{journal_name}作者"
            abstract = ""
            pdf_url = ""
            issue_label = f"{journal_name}{bj_now().year}年"
            pub_date = bj_now().strftime("%Y-%m-%d")
            try:
                pg = http_get_text(url, timeout=12)
                pdf_url = _extract_cn_pdf_url(pg, url)
                dc_aus = re.findall(r'<meta[^>]+name=["\']DC\.Contributor["\'][^>]+content=["\']([^"\']+)["\']', pg, re.I)
                cit_aus = re.findall(r'<meta[^>]+name=["\']citation_authors?["\'][^>]+content=["\']([^"\']+)["\']', pg, re.I)
                zh_aus = [clean_html_text(a) for a in dc_aus if re.search(r"[\u4e00-\u9fff]", a)]
                if not zh_aus:
                    zh_aus = [clean_html_text(a) for a in cit_aus if re.search(r"[\u4e00-\u9fff]", a)]
                if zh_aus:
                    flat = []
                    for a in zh_aus:
                        for p in re.split(r"[,，;；]+", a):
                            if p.strip() and p.strip() not in flat:
                                flat.append(p.strip())
                    authors = " · ".join(flat[:4]) + (" 等" if len(flat) > 4 else "")
                m_desc = re.findall(r'<meta[^>]+name=["\']Description["\'][^>]+content=["\']([^"\']+)["\']', pg, re.I)
                zh_desc = [
                    clean_html_text(d)
                    for d in m_desc
                    if len(re.findall(r"[\u4e00-\u9fff]", d)) >= 40 and not d.strip().endswith(("...", "……"))
                ]
                if zh_desc:
                    abstract = zh_desc[0][:700]
                else:
                    plain = clean_html_text(_strip_script_style(pg))
                    for m in re.finditer(r"摘\s*要[：:\s]+(.{30,1800}?)(?:关键词|Key\s*words|中图分类号|参考文献|基金项目|Abstract)", plain):
                        cand_abs = m.group(1).strip()
                        if len(re.findall(r"[\u4e00-\u9fff]", cand_abs)) >= 20:
                            abstract = cand_abs[:700]
                            break
                m_date = re.search(r'<meta[^>]+name=["\'](?:citation_publication_date|DC\.Date)["\'][^>]+content=["\'](\d{4}-\d{2}-\d{2})["\']', pg, re.I)
                if m_date:
                    pub_date = m_date.group(1)
                m_iss = re.search(r'<meta[^>]+name=["\']citation_issue["\'][^>]+content=["\'](\d{1,2})["\']', pg, re.I)
                if m_iss:
                    issue_label = f"{journal_name}{pub_date[:4]}年第{int(m_iss.group(1))}期"
            except Exception:
                pass
            items.append(
                {
                    "category": "cn_top",
                    "journal": journal_name,
                    "journal_abbr": journal_name,
                    "source_label": issue_label,
                    "title": title,
                    "authors": authors,
                    "abstract": abstract,
                    "url": url,
                    "pdf_url": pdf_url,
                    "doi": url,
                    "date": pub_date,
                }
            )
    except Exception as exc:
        print(f"[WARN] {journal_name} (Magtech) fetch failed: {exc}", file=sys.stderr)
    return items


def fetch_sufe_cn(latest_url, journal_name, limit=6):
    """通用上海财经大学期刊社平台解析器（适用于《财经研究》《外国经济与管理》）。"""
    items = []
    try:
        body = http_get_text(latest_url, timeout=14)
        raw_links = re.findall(
            r'<a[^>]+href=["\'](/J/[^"\']+/Article/Details/[^"\']+)["\'][^>]*>(.*?)</a>',
            body,
            re.S | re.I,
        )
        seen = set()
        picked = []
        for href, text in raw_links:
            t = clean_html_text(text).rstrip("*").strip()
            if not t or t == "摘要" or len(re.findall(r"[\u4e00-\u9fff]", t)) < 6 or any(w in t for w in CN_SKIP_WORDS):
                continue
            full_url = urllib.parse.urljoin(latest_url, html.unescape(href))
            if full_url in seen:
                continue
            seen.add(full_url)
            picked.append((full_url, t))
            if len(picked) >= limit:
                break

        for url, title in picked:
            authors = f"{journal_name}作者"
            abstract = ""
            pdf_url = ""
            issue_label = f"{journal_name}{bj_now().year}年"
            try:
                pg = http_get_text(url, timeout=12)
                pdf_url = _extract_cn_pdf_url(pg, url)
                plain = clean_html_text(_strip_script_style(pg))
                m_iss = re.search(r"(202\d)\s*年\s*第?\s*(\d{1,2})\s*期", plain)
                if m_iss:
                    issue_label = f"{journal_name}{m_iss.group(1)}年第{int(m_iss.group(2))}期"
                m_au = re.search(r"\[1\]\s*([^\.\n]{2,50})\.", plain)
                if m_au:
                    au_parts = [p.strip() for p in re.split(r"[,，、]+", m_au.group(1)) if p.strip()]
                    if au_parts:
                        authors = " · ".join(au_parts[:4]) + (" 等" if len(au_parts) > 4 else "")
                m_abs = re.search(r"摘要[：:\s]+(.{30,900})", plain)
                if m_abs:
                    raw_abs = re.split(r"(?:关\s*键\s*词|Abstract|作者简介|基金项目|参考文献|分类号)", m_abs.group(1), maxsplit=1)[0]
                    abstract = raw_abs.strip()[:700]
            except Exception:
                pass
            items.append(
                {
                    "category": "cn_top",
                    "journal": journal_name,
                    "journal_abbr": journal_name,
                    "source_label": issue_label,
                    "title": title,
                    "authors": authors,
                    "abstract": abstract,
                    "url": url,
                    "pdf_url": pdf_url,
                    "doi": url,
                    "date": bj_now().strftime("%Y-%m-%d"),
                }
            )
    except Exception as exc:
        print(f"[WARN] {journal_name} (SUFE) fetch failed: {exc}", file=sys.stderr)
    return items


def fetch_mwm_cn(limit=6):
    """直连《管理世界》官网抓最新卷期真实论文、作者与完整摘要。"""
    items = []
    base = "http://www.mwm.net.cn"
    try:
        body = http_get_text(base + "/web/", timeout=14)
        raw_links = re.findall(r'<a[^>]+href=["\'](/web/xq\?leafId=\d+&(?:amp;)?docId=\d+)["\'][^>]*>(.*?)</a>', body, re.S | re.I)
        seen = set()
        picked = []
        for href, text in raw_links:
            t = clean_html_text(text)
            if not t or len(re.findall(r"[\u4e00-\u9fff]", t)) < 7 or any(w in t for w in CN_SKIP_WORDS):
                continue
            full_url = base + html.unescape(href)
            if full_url in seen:
                continue
            seen.add(full_url)
            picked.append((full_url, t))
            if len(picked) >= limit:
                break

        for url, title in picked:
            authors = "《管理世界》作者"
            abstract = ""
            issue_label = f"《管理世界》{bj_now().year}年"
            pub_date = bj_now().strftime("%Y-%m-%d")
            try:
                pg = http_get_text(url, timeout=11)
                plain = clean_html_text(_strip_script_style(pg))
                m_au = re.search(r"作者[：:]\s*([^\s摘要]{2,40})", plain)
                if m_au:
                    authors = m_au.group(1).strip()
                m_abs = re.search(r"摘要[：:]\s*(.{30,780}?)(?:关键词[：:]|作者[：:]|文章刊发|$)", plain)
                if m_abs:
                    abstract = m_abs.group(1).strip()[:700]
                m_iss = re.search(r"《管理世界》[，,]?\s*(202\d)\s*年第\s*(\d{1,2})\s*期", plain)
                if m_iss:
                    issue_label = f"《管理世界》{m_iss.group(1)}年第{int(m_iss.group(2))}期"
                m_dt = re.search(r"(202\d)年(\d{1,2})月(\d{1,2})日", plain)
                if m_dt:
                    pub_date = f"{m_dt.group(1)}-{int(m_dt.group(2)):02d}-{int(m_dt.group(3)):02d}"
            except Exception:
                pass
            items.append(
                {
                    "category": "cn_top",
                    "journal": "《管理世界》",
                    "journal_abbr": "《管理世界》",
                    "source_label": issue_label,
                    "title": title,
                    "authors": authors,
                    "abstract": abstract,
                    "url": url,
                    "doi": url,
                    "date": pub_date,
                }
            )
    except Exception as exc:
        print(f"[WARN] 《管理世界》 fetch failed: {exc}", file=sys.stderr)
    return items


def fetch_nbr_cn(limit=6):
    """直连《南开管理评论》官方 JSON 接口抓最新期真实论文、作者与摘要。"""
    items = []
    base = "https://nbr.nankai.edu.cn"
    try:
        issues = http_get_json(f"{base}/nkglpl/ajax/issue_list", timeout=14)
        if not isinstance(issues, list) or not issues:
            return []
        latest = next((x for x in issues if str(x.get("has_article") or "") == "1"), issues[0])
        year_id = str(latest.get("year_id") or bj_now().year)
        quarter_id = str(latest.get("quarter_id") or "1")
        arts = http_get_json(f"{base}/nkglpl/article/issue_data/{year_id}_{quarter_id}", timeout=14)
        if not isinstance(arts, list):
            return []
        for a in arts:
            if not isinstance(a, dict):
                continue
            title = clean_html_text(a.get("title") or "")
            if not title or len(re.findall(r"[\u4e00-\u9fff]", title)) < 6 or any(w in title for w in CN_SKIP_WORDS):
                continue
            rel_url = (a.get("abstract_url") or "").strip()
            if not rel_url:
                continue
            full_url = rel_url if rel_url.startswith("http") else f"{base}/{rel_url.lstrip('/')}"
            au_list = a.get("display_author_array") or a.get("author_array") or []
            if isinstance(au_list, list) and au_list:
                authors = " · ".join(clean_html_text(x) for x in au_list[:4] if x) + (" 等" if len(au_list) > 4 else "")
            else:
                authors = "《南开管理评论》作者"
            abstract = clean_html_text(a.get("abstract") or "")[:700]
            iss = str(a.get("issue") or quarter_id)
            yr = str(a.get("year_id") or year_id)
            pub_t = (a.get("publish_time") or "").strip()[:10] or bj_now().strftime("%Y-%m-%d")
            raw_pdf = (a.get("pdf_url") or a.get("file_url") or "").strip()
            nbr_pdf = (
                raw_pdf if raw_pdf.startswith("http") else (f"{base}/{raw_pdf.lstrip('/')}" if raw_pdf else "")
            )
            items.append(
                {
                    "category": "cn_top",
                    "journal": "《南开管理评论》",
                    "journal_abbr": "《南开管理评论》",
                    "source_label": f"《南开管理评论》{yr}年第{iss}期",
                    "title": title,
                    "authors": authors,
                    "abstract": abstract,
                    "url": full_url,
                    "pdf_url": nbr_pdf,
                    "doi": full_url,
                    "date": pub_t,
                }
            )
            if len(items) >= limit:
                break
    except Exception as exc:
        print(f"[WARN] 《南开管理评论》 fetch failed: {exc}", file=sys.stderr)
    return items


def fetch_jmsc_cn(limit=6):
    """直连《管理科学学报》官网抓最新卷期真实论文与摘要。"""
    items = []
    base = "https://jmsc.tju.edu.cn"
    try:
        body = http_get_text(base + "/", timeout=14)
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
            pdf_url = ""
            issue_label = f"《管理科学学报》{bj_now().year}年"
            try:
                pg = http_get_text(url, timeout=11)
                pdf_url = _extract_cn_pdf_url(pg, base)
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
                    "pdf_url": pdf_url,
                    "doi": url,
                    "date": bj_now().strftime("%Y-%m-%d"),
                }
            )
    except Exception as exc:
        print(f"[WARN] 管理科学学报 fetch failed: {exc}", file=sys.stderr)
    return items


# 9 本实测可达的中文经管顶刊并发抓取清单（单刊独立容错，不拖垮整期任务）
CN_JOURNAL_FETCHERS = (
    ("《管理世界》", lambda: fetch_mwm_cn(5)),
    ("《中国工业经济》", lambda: fetch_cie_cn(5)),
    ("《财贸经济》", lambda: fetch_cmjj_cn(5)),
    ("《金融研究》", lambda: fetch_magtech_cn("http://www.jryj.org.cn/CN/1002-7246/current.shtml", "《金融研究》", 5)),
    ("《经济理论与经济管理》", lambda: fetch_magtech_cn("http://jjll.ruc.edu.cn/CN/1000-596X/current.shtml", "《经济理论与经济管理》", 5)),
    ("《管理科学学报》", lambda: fetch_jmsc_cn(5)),
    ("《南开管理评论》", lambda: fetch_nbr_cn(5)),
    ("《财经研究》", lambda: fetch_sufe_cn("https://cjyj.sufe.edu.cn/J/CJYJ/Article/Latest", "《财经研究》", 5)),
    ("《外国经济与管理》", lambda: fetch_sufe_cn("https://cjyj.sufe.edu.cn/J/WJGL/Article/Latest", "《外国经济与管理》", 5)),
)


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

        # 1) 合并云端 custom_journal_pool（先做 Print/eISSN -> issn_l 别名归一化）
        for item in data.get("custom_journal_pool") or []:
            if not isinstance(item, dict):
                continue
            issn = normalize_issn(item.get("issn") or "")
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


def build_public_edition(edition_data):
    """生成严格脱敏的公开版 JSON：剥离全部私密定制选题、选题关联理由与受私密选题引导的追问。
    确保公共 JSON（docs/data/latest.json）与公开样报图绝不泄漏任何订阅者的私密选题信息。
    """
    pub = json.loads(json.dumps(edition_data or {}, ensure_ascii=False))
    st = pub.get("stats")
    if isinstance(st, dict):
        st["active_topics"] = []
        st["topic_matched"] = 0
    for section in ("leads", "briefs"):
        for item in pub.get(section) or []:
            if not isinstance(item, dict):
                continue
            had_private_topic = bool([str(x).strip() for x in (item.get("matched_topics") or []) if str(x).strip()])
            item["matched_topics"] = []
            item["relevance_note"] = ""
            if had_private_topic and "socratic_questions" in item:
                # 曾受私密选题 core_question 引导的追问不得外泄至公共版面
                item["socratic_questions"] = []
    return pub


def extract_anonymous_boost_terms(remote_topics):
    """仅提取匿名检索词用于候选池留存加权，严禁把任何用户选题名/核心追问/筛选标尺送入共享大模型 Prompt。"""
    terms = []
    seen = set()
    for t in remote_topics or []:
        if not isinstance(t, dict):
            continue
        for term in t.get("include_terms") or []:
            s = str(term or "").strip().lower()
            if len(s) >= 2 and s not in seen:
                seen.add(s)
                terms.append(s)
                if len(terms) >= 60:
                    return terms
    return terms


def select_and_rank_candidates(all_items, sent_keys, custom_issn_map=None, topic_cfg=None, anonymous_boost_terms=None):
    """去重、定制选题一级粗筛打分与保底入选（命中定制选题的文献优先排序并突破单刊上限）。
    支持 anonymous_boost_terms：在多用户模式 A 下仅做匿名候选留存加权，绝不暴露任何用户选题名给共享大模型。
    """
    sent_set = set(sent_keys or [])
    active_topics = (topic_cfg or {}).get("topics") or []
    anon_terms = [str(x).strip().lower() for x in (anonymous_boost_terms or []) if str(x).strip()]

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
            if anon_terms:
                hay = f"{item_copy.get('title') or ''} {item_copy.get('abstract') or ''}".lower()
                anon_hits = sum(1 for term in anon_terms if term in hay)
                if anon_hits > 0:
                    item_copy["anon_boost_score"] = min(float(anon_hits), 5.0)
        item_copy.setdefault("anon_boost_score", 0.0)
        dedup.append(item_copy)

    custom_issns = set((custom_issn_map or {}).keys())
    by_cat = {"econ_fin": [], "mgmt": [], "cn_top": [], "working_papers": []}
    for it in dedup:
        by_cat.setdefault(it["category"], []).append(it)
    for cat in by_cat:
        # 优先保留命中定制选题的高分文献，其次匿名留存加权，再排除被全选题过滤的低优文献，最后按自定义期刊/日期/摘要完整度倒序
        by_cat[cat].sort(
            key=lambda x: (
                x.get("topic_score", 0.0) > 0,
                x.get("topic_score", 0.0),
                x.get("anon_boost_score", 0.0),
                not x.get("excluded_all", False),
                (x.get("journal_issn") or "") in custom_issns,
                x.get("date") or "",
                bool(x.get("abstract")),
            ),
            reverse=True,
        )

    selected_pool = []
    # 四大类配额均衡（覆盖 61 英文主池顶刊[UTD24 ∪ FT50 + 保留原刊] + 9 中文顶刊 + NBER/arXiv，每日仍只 1 次大模型调用，总候选 ≤ 60 篇）
    for cat, cap in [("econ_fin", 18), ("mgmt", 20), ("cn_top", 14), ("working_papers", 8)]:
        cat_picked = []
        picked_keys = set()
        per_j = {}
        arxiv_cnt = 0
        nber_cnt = 0

        # 第一轮：命中定制选题（topic_score > 0）的论文直接进入保底候选池，突破单刊上限
        for it in by_cat[cat]:
            if it.get("topic_score", 0.0) > 0:
                k = item_dedup_key(it)
                cat_picked.append(it)
                picked_keys.add(k)
                j = it["journal_abbr"]
                per_j[j] = per_j.get(j, 0) + 1
                if cat == "working_papers":
                    if it.get("wp_source") == "arxiv" or str(j).startswith("arXiv"):
                        arxiv_cnt += 1
                    else:
                        nber_cnt += 1

        # 第二轮：常规候选补足至类别上限（遵守单刊上限，且工作论文中 arXiv 上限 3 篇、NBER 上限 5 篇防止淹没顶刊）
        for it in by_cat[cat]:
            if len(cat_picked) >= cap:
                break
            k = item_dedup_key(it)
            if k in picked_keys:
                continue
            j = it["journal_abbr"]
            if cat == "working_papers":
                is_arxiv = it.get("wp_source") == "arxiv" or str(j).startswith("arXiv")
                if is_arxiv:
                    if arxiv_cnt >= 3 or per_j.get(j, 0) >= 2:
                        continue
                else:
                    if nber_cnt >= 5:
                        continue
            else:
                max_per_j = 2
                if per_j.get(j, 0) >= max_per_j:
                    continue
            per_j[j] = per_j.get(j, 0) + 1
            if cat == "working_papers":
                if it.get("wp_source") == "arxiv" or str(j).startswith("arXiv"):
                    arxiv_cnt += 1
                else:
                    nber_cnt += 1
            cat_picked.append(it)
            picked_keys.add(k)

        selected_pool.extend(cat_picked)
    return selected_pool


def fetch_all_candidates(sent_keys, custom_issn_map=None, topic_cfg=None, anonymous_boost_terms=None):
    with concurrent.futures.ThreadPoolExecutor(max_workers=14) as pool:
        futs = []
        # 1) 英文 61 大经管顶刊（UTD24 ∪ FT50-2026 + 保留原刊）分 8 组并发批量拉取 OpenAlex，单批 ≤ 10 刊
        for _, batch_map, batch_cat, per_page in ENGLISH_OPENALEX_BATCHES:
            futs.append(pool.submit(fetch_openalex_batch, batch_map, batch_cat, per_page))
        # 1b) HBR 官方 Atom 桥接（OpenAlex S41416626 2021-07 后停止索引新文）
        futs.append(pool.submit(fetch_hbr_atom, 4))
        # 2) 工作论文双源：NBER 官方 RSS + arXiv Econ/Q-Fin 官方 RSS
        futs.append(pool.submit(fetch_nber_rss, 14))
        futs.append(pool.submit(fetch_arxiv_econ_qfin_rss, ARXIV_ECON_QFIN_CATS, 4, 12))
        # 3) 中文 9 大经管顶刊官网并发直连（单刊独立容错）
        for _, cn_fn in CN_JOURNAL_FETCHERS:
            futs.append(pool.submit(cn_fn))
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
        all_items,
        sent_keys,
        custom_issn_map=custom_issn_map,
        topic_cfg=topic_cfg,
        anonymous_boost_terms=anonymous_boost_terms,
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
1. 总共精选 {target_min}–{target_max} 篇真实文献（{lead_target} 篇 `leads` + {brief_min}–{brief_max} 篇 `briefs`），在有候选的类别间尽量均衡覆盖 4 类：`econ_fin`（英文经济/金融/会计/计量）、`mgmt`（英文管理/战略/营销/运营/信管）、`cn_top`（中文经管顶刊）、`working_papers`（NBER / arXiv 经管工作论文）。同一文献不得重复入选。
2. `leads` 共 {lead_target} 篇（若四类均有候选，优先英文经济/金融/会计 + 英文管理/营销/信管 + 中文顶刊各 1 篇；若某类候选为 0，空出席位优先分配给命中定制选题的高价值论文或其余有候选类别），每篇含：
   - category（"英文·经济" / "英文·金融" / "英文·会计" / "英文·管理" / "中文·经济" / "中文·管理" / "工作论文·NBER" / "工作论文·arXiv"）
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
            if src_c.get("doi") and not ld.get("doi"):
                ld["doi"] = src_c.get("doi", "")
            if src_c.get("pdf_url") and not ld.get("pdf_url"):
                ld["pdf_url"] = src_c.get("pdf_url", "")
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
    ap.add_argument("--force", action="store_true", help="忽略当日已发送记录，强制重新生成一期（仅手动显式开启）")
    ap.add_argument("--sync-subscribers-only", action="store_true", help="仅同步云端订阅名单缓存，不抓文献也不调大模型（供失败重试模式使用）")
    args = ap.parse_args()

    if args.sync_subscribers_only:
        pull_remote_subscribers()
        return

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
    remote_subs, custom_issn_map, remote_topics = pull_remote_subscribers()
    # 严格隐私隔离（P1-1）：多用户模式 A 下，严禁将任何订阅者的私密定制选题、core_question 或 screening_rubric
    # 注入共享大模型 Prompt 或公共 JSON；仅做匿名关键词候选留存，逐人选题匹配在 send_briefing.py 隔离完成。
    is_multi_user_mode = len(remote_subs) > 0
    if is_multi_user_mode:
        shared_prompt_topic_cfg = _empty_topics_config()
        anon_boost = extract_anonymous_boost_terms(remote_topics)
        print(
            f"      多用户隐私隔离已启用：{len(remote_subs)} 位活跃读者，"
            f"共享大模型输入零用户选题泄漏（匿名留存词 {len(anon_boost)} 项）"
        )
    else:
        shared_prompt_topic_cfg = topic_cfg
        anon_boost = []
        if shared_prompt_topic_cfg.get("topics"):
            print(
                f"      已加载单人定制选题配置：{len(shared_prompt_topic_cfg['topics'])} 项"
                f"（跨刊白名单：{'已启用' if shared_prompt_topic_cfg.get('expand_whitelist') else '未启用/预留'}）"
            )
    candidates = fetch_all_candidates(
        hist.get("sent_keys"),
        custom_issn_map=custom_issn_map,
        topic_cfg=shared_prompt_topic_cfg,
        anonymous_boost_terms=anon_boost,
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
    sys_prompt, user_prompt = build_prompts(candidates, dt, issue_num, topic_cfg=shared_prompt_topic_cfg)
    raw_text = call_llm(base_url, api_key, model, sys_prompt, user_prompt)
    parsed = extract_json_object(raw_text)
    final_data = sanitize_and_finalize(parsed, candidates, dt, issue_num, topic_cfg=shared_prompt_topic_cfg)

    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(final_data, fh, ensure_ascii=False, indent=2)
    public_data = build_public_edition(final_data)
    with open(OUT_PUBLIC_JSON, "w", encoding="utf-8") as fh:
        json.dump(public_data, fh, ensure_ascii=False, indent=2)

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
