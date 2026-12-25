# -*- coding: utf-8 -*-
"""学术快报 v2.5 · 跨邮箱原生 HTML 图文邮件发送器（Gmail SMTP_SSL + Resend HTTP API 双通道）
支持发往任意邮箱（高校 .edu.cn / QQ / 163 / 126 / Outlook / Foxmail / Apple / Gmail）：
- 双发信通道（`--provider auto | gmail | resend`，默认 auto）：
  - 检测到 `RESEND_API_KEY` 与 `RESEND_FROM` 时自动优先走 Resend `/emails` HTTP API（纯标准库，零新增三方依赖）；
  - 未配置时无缝沿用 Gmail SMTP_SSL（自动复用单条 TLS 连接或系统 HTTP CONNECT 代理）。
- 逐封零成本个性化（模式 A v2.5）：
  - 按每位订阅者的高校身份（`undergrad` / `grad` / `faculty`）注入对应导读语；
  - 按 `custom_topics`、`custom_journals`、`track_packs` 动态匹配专属置顶论文与选题红标；
  - 不同订阅者之间严格隔离互不串台，且避免与公共版面置顶区块重复堆叠。
- 凭证只从环境变量（及 Windows 用户环境变量）读取，不硬编码也不写入仓库。
"""
import argparse
import base64
import html as html_lib
import json
import os
import re
import smtplib
import socket
import ssl
import sys
import urllib.error
import urllib.request
from email.header import Header
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from urllib.parse import urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RECIPIENTS_FILE = os.path.join(BASE, "recipients.json")
ACTIVE_SUBSCRIBERS_FILE = os.path.join(BASE, "active_subscribers.json")
CONTENT_JSON_FILE = os.path.join(BASE, "newspaper_content.json")
PORTAL_URL = "https://mileshan13.github.io/academic-newspaper/"
RESEND_API_URL = "https://api.resend.com/emails"
USER_AGENT = "AcademicNewspaper/2.5"
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")

# 3 类高校读者身份导读契约（与门户 / Worker / fetch_and_summarize 对齐）
ROLE_GUIDES = {
    "undergrad": {
        "badge": "本科生导读",
        "title": "选题启蒙 · 毕设与竞赛视角",
        "tip": "建议先浏览「跨刊趋势观察」把握宏观背景，再挑 1 篇重点精读拆解研究问题与直观结论，尝试把其中的真实场景转化为课程论文、大创或毕业设计选题。",
    },
    "grad": {
        "badge": "硕博研究生导读",
        "title": "顶刊识别策略 · 机制检验与找 Gap",
        "tip": "重点精读卡片中的「数据与方法」识别假设边界，并结合文末「苏格拉底追问」检验竞争性机制、异质性渠道与中国情境下的可迁移研究缺口。",
    },
    "faculty": {
        "badge": "高校教师 / 研究员导读",
        "title": "细分顶刊追踪 · 跨刊新文与边际贡献",
        "tip": "优先扫读下方专属追踪栏与各篇「边际启示」，快速定位细分领域顶刊最新 Online First 进展、跨刊方法迭代与可直接带入组会研讨的前沿文献。",
    },
}

# 经管 6 大细分方向包契约（对齐 40 英文顶刊 + 9 中文顶刊 + NBER/arXiv，与 Worker / 门户 / fetch_and_summarize 一致）
TRACK_PACKS = {
    "all_econ_mgmt": {
        "label": "全经管均衡",
        "short": "全经管",
        "issns": set(),
        "journal_keywords": (),
        "include_nber": False,
        "topic_keywords": (),
    },
    "econ_macro_policy": {
        "label": "宏观经济与公共政策",
        "short": "宏观政策",
        "issns": {
            "0002-8282", "0012-9682", "0022-3808", "0033-5533", "0034-6527",
            "0034-6535", "1542-4766", "0304-3932", "0047-2727", "0734-306X",
            "1945-7782", "1945-7731", "0304-3878", "0022-1996",
        },
        "journal_keywords": (
            "american economic review", "aer", "econometrica", "political economy", "jpe",
            "quarterly journal of economics", "qje", "review of economic studies", "restud",
            "review of economics and statistics", "restat", "european economic association", "jeea",
            "monetary economics", "jme", "public economics", "jpube", "labor economics", "jole",
            "aej:applied", "aej:policy", "arxiv econ.gn", "arxiv econ.th",
            "管理世界", "中国工业经济", "财贸经济", "财经研究", "经济理论与经济管理",
        ),
        "include_nber": True,
        "topic_keywords": (),
    },
    "finance_asset": {
        "label": "公司金融与资本市场",
        "short": "金融资本",
        "issns": {"0022-1082", "0304-405X", "0893-9454", "0022-1090", "0002-8282", "1572-3097"},
        "journal_keywords": (
            "journal of finance", "jf ", "jfe", "financial economics",
            "review of financial studies", "rfs", "financial and quantitative analysis", "jfqa",
            "review of finance", "american economic review", "aer",
            "arxiv q-fin", "金融研究", "财贸经济", "财经研究",
        ),
        "include_nber": True,
        "topic_keywords": (),
    },
    "mgmt_org_strategy": {
        "label": "战略管理与组织行为",
        "short": "战略组织",
        "issns": {
            "0001-4273", "0363-7425", "0001-8392", "1047-7039",
            "0143-2095", "0149-2063", "0047-2506", "0048-7333", "0170-8406",
            "0883-9026", "0022-2380",
        },
        "journal_keywords": (
            "academy of management", "amj", "amr", "administrative science", "asq",
            "organization science", "strategic management", "smj", "journal of management", "jom",
            "international business studies", "jibs", "research policy", "organization studies",
            "管理世界", "南开管理评论", "管理科学学报", "外国经济与管理",
        ),
        "include_nber": False,
        "topic_keywords": (),
    },
    "accounting_gov": {
        "label": "会计审计与公司治理",
        "short": "会计治理",
        "issns": {
            "0165-4101", "0021-8456", "0001-4826", "0022-1082", "0304-405X",
            "0022-1090", "0823-9150", "1380-6653",
        },
        "journal_keywords": (
            "accounting and economics", "jae", "accounting research", "jar",
            "accounting review", "tar", "contemporary accounting", "review of accounting studies",
            "journal of finance", "financial economics", "jfe", "jfqa",
            "管理世界", "财经研究", "南开管理评论", "管理科学学报",
        ),
        "include_nber": False,
        "topic_keywords": ("accounting", "audit", "earnings", "disclosure", "corporate governance", "会计", "审计", "盈余", "信息披露", "公司治理"),
    },
    "marketing_ops_is": {
        "label": "营销、运营与数智信息系统",
        "short": "营销运营IS",
        "issns": {
            "0025-1909", "0030-364X", "0732-2399", "0093-5301", "0022-2429",
            "0022-2437", "1047-7047", "0276-7783", "1059-1478", "1523-4614",
            "0742-1222", "0272-6963", "0092-0703",
        },
        "journal_keywords": (
            "management science", "operations research", "marketing science", "mktsci",
            "consumer research", "jcr", "journal of marketing", "marketing research", "jmr",
            "information systems research", "isr", "mis quarterly", "misq",
            "production and operations", "pom", "manufacturing & service", "m&som",
            "管理科学学报", "外国经济与管理", "南开管理评论",
        ),
        "include_nber": False,
        "topic_keywords": (),
    },
    "econometrics_methods": {
        "label": "计量方法与因果推断",
        "short": "计量因果",
        "issns": {
            "0012-9682", "0304-4076", "0735-0015", "0002-8282", "0033-5533",
            "0022-3808", "0034-6527", "0034-6535", "1945-7782", "0025-1909",
        },
        "journal_keywords": (
            "econometrica", "journal of econometrics", "business & economic statistics",
            "business and economic statistics", "jbes", "arxiv econ.em",
        ),
        "include_nber": False,
        "topic_keywords": (
            "causal", "difference-in-differences", "did", "regression discontinuity", "rdd",
            "instrumental variable", "synthetic control", "econometric", "identification",
            "twfe", "estimator", "因果", "双重差分", "断点回归", "工具变量", "合成控制", "计量", "识别策略",
        ),
    },
}

_TOPIC_PIN_BLOCK_RE = re.compile(r"\s*<!-- 定制选题直击 -->.*?<!-- /定制选题直击 -->\s*", re.S)
_TOPIC_CHIP_RE = re.compile(r"<!-- topic-chip:([^>]+) -->.*?<!-- /topic-chip -->", re.S)
_TOPIC_REL_RE = re.compile(r"<!-- topic-rel:([^>]+) -->.*?<!-- /topic-rel -->", re.S)


def get_env_with_registry_fallback(name):
    """先读当前进程环境变量；在 Windows 下若为空再尝试读 HKCU\\Environment。"""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                v, _ = winreg.QueryValueEx(key, name)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        except OSError:
            pass
    return ""


def detect_system_http_proxy():
    """读取环境变量或 Windows 系统 HTTP 代理（如 127.0.0.1:3067），供 SMTP_SSL 隧道使用。"""
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        raw = os.environ.get(key, "").strip()
        if raw:
            u = urlparse(raw if "://" in raw else f"http://{raw}")
            if u.hostname and u.port:
                return u.hostname, u.port
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                if enabled:
                    srv, _ = winreg.QueryValueEx(key, "ProxyServer")
                    if isinstance(srv, str) and srv.strip():
                        part = srv.strip()
                        if "=" in part:
                            kv = dict(item.split("=", 1) for item in part.split(";") if "=" in item)
                            part = kv.get("https") or kv.get("http") or ""
                        u = urlparse(part if "://" in part else f"http://{part}")
                        if u.hostname and u.port:
                            return u.hostname, u.port
        except OSError:
            pass
    return None


class ProxySMTP_SSL(smtplib.SMTP_SSL):
    """通过标准 HTTP CONNECT 代理建立 TLS 隧道的 SMTP_SSL 客户端。"""

    def __init__(self, host, port, proxy_host, proxy_port, timeout=30, context=None):
        self._proxy_host = proxy_host
        self._proxy_port = proxy_port
        super().__init__(host=host, port=port, timeout=timeout, context=context)

    def _get_socket(self, host, port, timeout):
        raw_sock = socket.create_connection((self._proxy_host, self._proxy_port), timeout)
        connect_req = f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode("ascii")
        raw_sock.sendall(connect_req)
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = raw_sock.recv(4096)
            if not chunk:
                raw_sock.close()
                raise OSError("HTTP proxy closed connection during CONNECT")
            resp += chunk
        status_line = resp.split(b"\r\n", 1)[0].decode("latin1", errors="replace")
        if " 200 " not in status_line:
            raw_sock.close()
            raise OSError(f"HTTP proxy CONNECT failed: {status_line}")
        ctx = self.context or ssl.create_default_context()
        return ctx.wrap_socket(raw_sock, server_hostname=host)


def _smtp_login_plain(smtp, user, password):
    """直接使用 AUTH PLAIN 认证，确保凭据错误时返回清晰 535 信息。"""
    smtp.ehlo_or_helo_if_needed()
    smtp.user = user
    smtp.password = password
    smtp.auth("PLAIN", smtp.auth_plain, initial_response_ok=True)


def open_gmail_smtp(sender, app_pwd):
    """建立并认证一条可复用的 Gmail SMTP_SSL 连接（自动走系统代理或直连）。"""
    proxy = detect_system_http_proxy()
    ctx = ssl.create_default_context()
    if proxy:
        ph, pp = proxy
        smtp = ProxySMTP_SSL("smtp.gmail.com", 465, ph, pp, timeout=30, context=ctx)
        route = f"smtp.gmail.com:465 via proxy {ph}:{pp}"
    else:
        smtp = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30, context=ctx)
        route = "smtp.gmail.com:465 (direct)"
    _smtp_login_plain(smtp, sender, app_pwd)
    return smtp, route


def resolve_delivery_provider(requested_provider, resend_api_key, resend_from):
    """根据 --provider 与环境变量解析最终发信通道（auto / gmail / resend）。"""
    req = (requested_provider or "auto").strip().lower()
    if req == "resend":
        return "resend"
    if req == "gmail":
        return "gmail"
    if (resend_api_key or "").strip() and (resend_from or "").strip():
        return "resend"
    return "gmail"


def format_resend_from(raw_from):
    raw = (raw_from or "").strip()
    if not raw:
        return ""
    if "<" in raw and ">" in raw:
        return raw
    return f"学术快报 <{raw}>"


def _guess_content_type(filename):
    low = (filename or "").lower()
    if low.endswith(".png"):
        return "image/png"
    if low.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if low.endswith((".html", ".htm")):
        return "text/html"
    return "application/octet-stream"


def build_resend_payload(from_addr, recipient, subject, plain_body, html_body, cid_blobs, att_blobs):
    """构造 Resend /emails API JSON payload（原生 HTML + 纯文本 + CID 内联图 + PNG/HTML 附件）。"""
    attachments = []
    # 内联 CID 图片（QQ / 163 / 高校 .edu.cn / Outlook / Apple Mail / Gmail 均原生支持 cid: 渲染）
    for cid, fname, subtype, data in cid_blobs or []:
        attachments.append(
            {
                "filename": fname,
                "content": base64.b64encode(data).decode("ascii"),
                "content_type": f"image/{subtype}",
                "content_id": cid,
            }
        )
    # 常规附件（头版 PNG + 离线交互 HTML）
    for fname, data in att_blobs or []:
        attachments.append(
            {
                "filename": fname,
                "content": base64.b64encode(data).decode("ascii"),
                "content_type": _guess_content_type(fname),
            }
        )

    payload = {
        "from": format_resend_from(from_addr),
        "to": [recipient],
        "subject": subject,
        "html": html_body,
        "text": plain_body,
    }
    if attachments:
        payload["attachments"] = attachments
    return payload


def send_via_resend(api_key, payload, timeout=30):
    """通过纯 Python 标准库调用 Resend HTTP API 发送单封邮件。"""
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        RESEND_API_URL,
        data=body_bytes,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {"status": resp.status}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"Resend HTTP {exc.code}: {err_body}") from exc


def _normalize_profile_dict(raw):
    prof = {
        "email": str(raw.get("email") or "").strip(),
        "preference": raw.get("preference") or "all",
        "custom_journals": raw.get("custom_journals") or [],
        "unsub_token": raw.get("unsub_token") or "",
    }
    if "role" in raw:
        prof["role"] = str(raw.get("role") or "").strip().lower()
    if "track_packs" in raw:
        tp = raw.get("track_packs")
        prof["track_packs"] = list(tp) if isinstance(tp, list) else ([tp] if tp else [])
    if "custom_topics" in raw:
        ct = raw.get("custom_topics")
        prof["custom_topics"] = list(ct) if isinstance(ct, list) else []
    return prof


def load_subscriber_profiles(to_args, recipients_file, fallback_sender):
    """解析最终收件人列表（含模式 A v2.5 身份、经管方向包、自定义期刊与定制选题）。"""
    profiles = []
    api_base = (os.environ.get("SUBSCRIBER_API_URL") or "").strip().rstrip("/")

    if to_args:
        for item in to_args:
            for part in re.split(r"[,;\s]+", item.strip()):
                if part:
                    profiles.append({"email": part, "preference": "all", "custom_journals": [], "unsub_token": ""})
    else:
        # 1) 模式 A 云端订阅名单缓存（由 fetch_and_summarize.py 拉取）
        if os.path.exists(ACTIVE_SUBSCRIBERS_FILE):
            try:
                with open(ACTIVE_SUBSCRIBERS_FILE, encoding="utf-8") as fh:
                    cached = json.load(fh)
                api_base = api_base or (cached.get("api_base") or "").strip().rstrip("/")
                for sub in cached.get("subscribers") or []:
                    if isinstance(sub, dict) and sub.get("email"):
                        profiles.append(_normalize_profile_dict(sub))
            except Exception:
                pass

        # 2) GitHub Secret RECIPIENTS_OVERRIDE（逗号/换行分隔，不写入公开仓库）
        env_override = os.environ.get("RECIPIENTS_OVERRIDE", "").strip()
        if env_override:
            for part in re.split(r"[,;\s]+", env_override):
                if part:
                    profiles.append({"email": part, "preference": "all", "custom_journals": [], "unsub_token": ""})

        # 3) 本地 recipients.json（用于本地运行或私有配置）
        if not profiles and os.path.exists(recipients_file):
            with open(recipients_file, encoding="utf-8") as fh:
                data = json.load(fh)
            for entry in data.get("recipients", []):
                if isinstance(entry, str):
                    profiles.append({"email": entry.strip(), "preference": "all", "custom_journals": [], "unsub_token": ""})
                elif isinstance(entry, dict) and entry.get("enabled", True):
                    em = (entry.get("email") or "").strip()
                    if em:
                        profiles.append(_normalize_profile_dict(entry))

        # 4) 最终安全回退：至少发给发件人本人（GMAIL_ADDRESS / RESEND_FROM），确保公开仓库脱敏后不断更
        if not profiles and fallback_sender:
            profiles.append({"email": fallback_sender, "preference": "all", "custom_journals": [], "unsub_token": ""})

    # 去重并校验邮箱格式（优先保留包含自定义配置的云端档案）
    seen = set()
    valid = []
    invalid = []
    for p in profiles:
        em = (p.get("email") or "").strip()
        if not em:
            continue
        key = em.lower()
        if key in seen:
            continue
        seen.add(key)
        if EMAIL_RE.match(em):
            p["email"] = em
            valid.append(p)
        else:
            invalid.append(em)
    return valid, invalid, api_base


def _paper_matches_custom_topic(paper, topic):
    """判断单篇论文是否命中某位订阅者的单条定制选题（先核对 matched_topics，再零成本关键词匹配 + 排除词过滤）。"""
    t_name = str(topic.get("topic_name") or "").strip()
    if not t_name:
        return False
    paper_mt = {str(x).strip().lower() for x in (paper.get("matched_topics") or []) if str(x).strip()}
    if t_name.lower() in paper_mt:
        return True

    excl_terms = [str(x).strip().lower() for x in (topic.get("exclude_terms") or []) if str(x).strip()]
    hay = paper.get("haystack") or ""
    if excl_terms and any(ex in hay for ex in excl_terms):
        return False

    incl_terms = [str(x).strip().lower() for x in (topic.get("include_terms") or []) if str(x).strip()]
    if incl_terms and any(inc in hay for inc in incl_terms):
        return True
    return False


def _paper_matches_track_pack(paper, pack_key):
    """判断单篇论文是否命中指定经管细分方向包。"""
    meta = TRACK_PACKS.get(pack_key)
    if not meta or pack_key == "all_econ_mgmt":
        return False
    issn = paper.get("issn") or ""
    jname = paper.get("jname") or ""
    src_low = (paper.get("source") or "").lower()
    hay = paper.get("haystack") or ""

    if pack_key == "econometrics_methods":
        # 计量方法方向包：命中计量顶刊（Econometrica / JoE / JBES / arXiv econ.EM）或计量识别关键词
        if issn in ("0012-9682", "0304-4076", "0735-0015") or any(
            jk in jname or jk in src_low for jk in meta["journal_keywords"]
        ):
            return True
        return any(kw in hay for kw in meta["topic_keywords"])

    if issn and issn in meta["issns"]:
        return True
    if meta["include_nber"] and (paper.get("cat") == "working_papers" or "nber" in src_low):
        return True
    if any(jk in jname or jk in src_low for jk in meta["journal_keywords"]):
        return True
    if meta["topic_keywords"] and any(kw in hay for kw in meta["topic_keywords"]):
        return True
    return False


def _isolate_body_topic_markers(html_text, own_topic_names_lower):
    """在模式 A 多人场景下隐藏非本订阅者的公共选题角标与关联框，确保不同订阅者间严格零串台。"""
    out = _TOPIC_PIN_BLOCK_RE.sub("\n", html_text)

    def _keep_own_chip(match):
        chip_name = html_lib.unescape(match.group(1)).strip().lower()
        return match.group(0) if chip_name in own_topic_names_lower else ""

    def _keep_own_rel(match):
        names = [html_lib.unescape(x).strip().lower() for x in match.group(1).split("|") if x.strip()]
        return match.group(0) if any(n in own_topic_names_lower for n in names) else ""

    out = _TOPIC_CHIP_RE.sub(_keep_own_chip, out)
    out = _TOPIC_REL_RE.sub(_keep_own_rel, out)
    return out


def personalize_html_for_subscriber(html_body, profile, edition_data, api_base):
    """模式 A v2.5 零额外大模型成本个性化：
    - 按高校身份（role）注入专属导读语与方向包标签；
    - 按订阅者的 custom_topics / custom_journals / track_packs / preference 动态匹配「为您特别追踪」；
    - 多人场景下严格隔离不同订阅者的私有选题，不串台、不与公共版面重复堆叠；
    - 页脚注入专属一键退订链接。
    """
    out = html_body
    is_v25_profile = any(k in profile for k in ("role", "track_packs", "custom_topics"))

    role = (profile.get("role") or "").strip().lower()
    raw_packs = profile.get("track_packs") or []
    if isinstance(raw_packs, str):
        raw_packs = [raw_packs]
    active_packs = [p for p in raw_packs if p in TRACK_PACKS and p != "all_econ_mgmt"][:2]
    pref = (profile.get("preference") or "all").strip()
    custom_js = profile.get("custom_journals") or []
    custom_topics = [t for t in (profile.get("custom_topics") or []) if isinstance(t, dict) and str(t.get("topic_name") or "").strip()]
    own_topic_names_lower = {str(t.get("topic_name") or "").strip().lower() for t in custom_topics}

    # 多人模式 A 隔离：剥离公共版面中的其他读者选题置顶与角标，只保留本订阅者自己的选题红标
    if is_v25_profile:
        out = _isolate_body_topic_markers(out, own_topic_names_lower)

    # 1) 高校身份导读语区块（置于头条大标题之前）
    if role in ROLE_GUIDES:
        rg = ROLE_GUIDES[role]
        pack_tags_html = ""
        if active_packs:
            pack_tags_html = "".join(
                f"<span style='display:inline-block;padding:1px 6px;margin-left:5px;font-size:11px;"
                f"color:#4c3f2c;background-color:#e6dab8;border:1px solid #c0b08d;'>"
                f"{html_lib.escape(TRACK_PACKS[pk]['label'])}</span>"
                for pk in active_packs
            )
        role_block = (
            "\n  <!-- 高校身份导读 -->\n"
            "  <table width='100%' cellpadding='0' cellspacing='0' border='0' "
            "style='margin:12px 0 4px 0;background-color:#f6efdc;border:1px solid #b5a582;border-left:4px solid #a22e24;border-collapse:collapse;'>"
            "<tr><td style='padding:9px 12px;'>"
            "<div style='font-size:12.5px;font-weight:700;color:#281f14;margin-bottom:3px;'>"
            f"<span style='display:inline-block;padding:1px 7px;margin-right:6px;font-size:11px;color:#faf2dc;background-color:#a22e24;'>{html_lib.escape(rg['badge'])}</span>"
            f"{html_lib.escape(rg['title'])}{pack_tags_html}</div>"
            f"<div style='font-size:12.5px;line-height:1.65;color:#4c3f2c;'>{html_lib.escape(rg['tip'])}</div>"
            "</td></tr></table>\n"
        )
        head_anchor = "<!-- 头条大标题 -->"
        if head_anchor in out:
            out = out.replace(head_anchor, role_block + "  " + head_anchor, 1)

    # 2) 动态匹配专属置顶论文（custom_topics > custom_journals > track_packs > legacy preference）
    need_matching = bool(
        edition_data
        and (custom_topics or custom_js or active_packs or pref in ("econ_fin", "mgmt", "cn_top"))
    )
    if need_matching:
        wanted_issns = {(c.get("issn") or "").strip().upper() for c in custom_js if isinstance(c, dict) and c.get("issn")}
        wanted_names = [(c.get("name") or "").strip().lower() for c in custom_js if isinstance(c, dict) and c.get("name")]

        all_papers = []
        topic_pinned_urls = set()
        topic_pinned_titles = set()
        for ld in edition_data.get("leads") or []:
            cat_txt = ld.get("category") or ""
            cat_key = "mgmt" if ("管理" in cat_txt and "中文" not in cat_txt) else ("cn_top" if "中文" in cat_txt else "econ_fin")
            mt = [str(x).strip() for x in (ld.get("matched_topics") or []) if str(x).strip()]
            if mt:
                if (ld.get("url") or "").strip():
                    topic_pinned_urls.add((ld.get("url") or "").strip())
                if (ld.get("title_zh") or "").strip():
                    topic_pinned_titles.add((ld.get("title_zh") or "").strip())
            hay_parts = [
                ld.get("title_zh") or "",
                ld.get("title_en") or "",
                ld.get("question") or "",
                ld.get("method") or "",
                ld.get("finding") or "",
                ld.get("implication") or "",
                ld.get("source") or "",
                " ".join(ld.get("keywords") or []),
            ]
            all_papers.append(
                {
                    "title": ld.get("title_zh") or "",
                    "source": ld.get("source") or "",
                    "summary": ld.get("relevance_note") or ld.get("finding") or "",
                    "url": ld.get("url") or "",
                    "cat": cat_key,
                    "issn": (ld.get("journal_issn") or "").upper(),
                    "jname": (ld.get("journal_name") or "").lower(),
                    "matched_topics": mt,
                    "haystack": " ".join(hay_parts).lower(),
                }
            )
        for br in edition_data.get("briefs") or []:
            mt = [str(x).strip() for x in (br.get("matched_topics") or []) if str(x).strip()]
            if mt:
                if (br.get("url") or "").strip():
                    topic_pinned_urls.add((br.get("url") or "").strip())
                if (br.get("title_zh") or "").strip():
                    topic_pinned_titles.add((br.get("title_zh") or "").strip())
            hay_parts = [
                br.get("title_zh") or "",
                br.get("title_en") or "",
                br.get("takeaway") or "",
                br.get("source") or "",
                " ".join(br.get("tags") or []),
            ]
            all_papers.append(
                {
                    "title": br.get("title_zh") or "",
                    "source": br.get("source") or "",
                    "summary": br.get("relevance_note") or br.get("takeaway") or "",
                    "url": br.get("url") or "",
                    "cat": br.get("category") or "",
                    "issn": (br.get("journal_issn") or "").upper(),
                    "jname": (br.get("journal_name") or "").lower(),
                    "matched_topics": mt,
                    "haystack": " ".join(hay_parts).lower(),
                }
            )

        has_global_topic_pin = "<!-- 定制选题直击 -->" in out
        pinned_scored = []
        seen_keys = set()

        for p in all_papers:
            # 阶段 1 单人模式兼容：避免与保留的顶部「定制选题直击」重复堆叠同一篇论文
            if has_global_topic_pin and (
                (p["url"] and p["url"] in topic_pinned_urls)
                or (p["title"] and p["title"] in topic_pinned_titles)
            ):
                continue

            dedup_k = (p["url"] or p["title"]).strip().lower()
            if not dedup_k or dedup_k in seen_keys:
                continue

            # 优先级 1：命中本订阅者定制选题（红标）
            hit_topic_name = ""
            for ct in custom_topics:
                if _paper_matches_custom_topic(p, ct):
                    hit_topic_name = str(ct.get("topic_name") or "").strip()
                    break

            # 优先级 2：命中自定义加追期刊
            by_custom_j = (p["issn"] and p["issn"] in wanted_issns) or any(
                wn and (wn in p["jname"] or wn in p["source"].lower()) for wn in wanted_names
            )

            # 优先级 3：命中选中的经管细分方向包
            hit_pack = ""
            for pk in active_packs:
                if _paper_matches_track_pack(p, pk):
                    hit_pack = TRACK_PACKS[pk]["short"]
                    break

            # 优先级 4：兼容旧版 preference
            by_pref = (not active_packs) and pref in ("econ_fin", "mgmt", "cn_top") and p["cat"] == pref

            if hit_topic_name:
                seen_keys.add(dedup_k)
                pinned_scored.append((3, p, f"选题·{hit_topic_name}", True))
            elif by_custom_j:
                seen_keys.add(dedup_k)
                pinned_scored.append((2, p, "自定义加追", False))
            elif hit_pack:
                seen_keys.add(dedup_k)
                pinned_scored.append((1, p, f"方向·{hit_pack}", False))
            elif by_pref:
                seen_keys.add(dedup_k)
                pinned_scored.append((0, p, "偏好方向", False))

        pinned_scored.sort(key=lambda x: x[0], reverse=True)
        pinned = pinned_scored[:5]

        if pinned:
            rows_html = []
            for _, p, reason, is_topic in pinned:
                t_esc = html_lib.escape(p["title"])
                s_esc = html_lib.escape(p["source"])
                d_esc = html_lib.escape(p["summary"])
                u_esc = html_lib.escape(p["url"])
                r_esc = html_lib.escape(reason)
                badge_bg = "#a22e24" if is_topic else "#4a3d2a"
                link = (
                    f"<a href='{u_esc}' target='_blank' style='color:#281f14;text-decoration:none;border-bottom:1px solid #a22e24;'>"
                    f"<strong>{t_esc}</strong> <span style='color:#a22e24;font-size:12px;'>&nearr;</span></a>"
                    if u_esc
                    else f"<strong>{t_esc}</strong>"
                )
                rows_html.append(
                    f"<tr><td style='padding:8px 10px;border-bottom:1px dashed #d3c29c;'>"
                    f"<div style='font-size:14px;line-height:1.45;'>"
                    f"<span style='display:inline-block;padding:1px 6px;margin-right:6px;font-size:11px;font-weight:700;color:#fff;background-color:{badge_bg};'>{r_esc}</span>"
                    f"{link} <span style='font-size:12px;color:#75654b;'>｜ {s_esc}</span></div>"
                    f"<div style='font-size:12.5px;color:#4c3f2c;line-height:1.6;margin-top:3px;'>{d_esc}</div>"
                    f"</td></tr>"
                )
            pin_block = (
                "<div style='margin:14px 0 16px 0;border:1.5px solid #a22e24;background-color:#fdf7e7;'>"
                "<div style='padding:7px 12px;background-color:#a22e24;color:#fdf8ec;font-size:13.5px;font-weight:700;letter-spacing:1px;'>"
                "&#9733; 为您特别追踪 · 专属置顶</div>"
                "<table width='100%' cellpadding='0' cellspacing='0' border='0'>"
                f"{''.join(rows_html)}</table></div>"
            )
            anchor = "<!-- 重点精读"
            if anchor in out:
                out = out.replace(anchor, pin_block + "\n  " + anchor, 1)

    # 3) 在页脚追加一键退订与官网链接
    token = (profile.get("unsub_token") or "").strip()
    unsub_url = f"{api_base}/api/unsubscribe?token={token}" if (api_base and token) else f"{PORTAL_URL}#faq"
    unsub_note = (
        f"<div style='margin-top:6px;font-size:11.5px;color:#8a7a5e;'>"
        f"<a href='{PORTAL_URL}' target='_blank' style='color:#75654b;text-decoration:underline;'>在线阅报与分享给同门</a>"
        f" &nbsp;&middot;&nbsp; "
        f"<a href='{html_lib.escape(unsub_url)}' target='_blank' style='color:#75654b;text-decoration:underline;'>一键退订 / 管理偏好</a>"
        f"</div>"
    )
    footer_anchor = "附件同时收录整版老报纸头版 PNG（便于收藏转发）与离线交互检索 HTML 版"
    if footer_anchor in out:
        out = out.replace(footer_anchor, footer_anchor + unsub_note, 1)
    return out


def load_payload_assets(plain_path, html_path, cid_specs, attachment_paths):
    """一次性读取正文与图片/附件字节到内存，多收件人复用零重复 I/O。"""
    with open(plain_path, encoding="utf-8") as fh:
        plain_body = fh.read()
    with open(html_path, encoding="utf-8") as fh:
        html_body = fh.read()

    cid_blobs = []
    for cid, path, subtype in cid_specs:
        if not path or not os.path.exists(path):
            raise FileNotFoundError(f"Missing inline CID image: {path}")
        with open(path, "rb") as fh:
            cid_blobs.append((cid, os.path.basename(path), subtype, fh.read()))

    att_blobs = []
    for path in attachment_paths:
        if not path or not os.path.exists(path):
            continue
        with open(path, "rb") as fh:
            att_blobs.append((os.path.basename(path), fh.read()))

    return plain_body, html_body, cid_blobs, att_blobs


def build_mime_message(sender, recipient, subject, plain_body, html_body, cid_blobs, att_blobs):
    """构建标准 RFC MIME 报文（兼容 Gmail / QQ / 163 / Outlook / Apple Mail / 高校 .edu.cn）。"""
    msg = MIMEMultipart("mixed")
    msg["From"] = formataddr((str(Header("学术快报", "utf-8")), sender))
    msg["To"] = recipient
    msg["Subject"] = str(Header(subject, "utf-8"))
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="gmail.com")

    related = MIMEMultipart("related")
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(plain_body, "plain", "utf-8"))
    alt.attach(MIMEText(html_body, "html", "utf-8"))
    related.attach(alt)

    for cid, fname, subtype, data in cid_blobs:
        img_part = MIMEImage(data, _subtype=subtype)
        img_part.add_header("Content-ID", f"<{cid}>")
        img_part.add_header("X-Attachment-Id", cid)
        img_part.add_header("Content-Disposition", "inline", filename=fname)
        related.attach(img_part)

    msg.attach(related)

    for fname, data in att_blobs:
        if fname.lower().endswith(".png"):
            part = MIMEImage(data, _subtype="png")
        elif fname.lower().endswith((".jpg", ".jpeg")):
            part = MIMEImage(data, _subtype="jpeg")
        else:
            part = MIMEApplication(data, _subtype="octet-stream")
        part.add_header("Content-Disposition", "attachment", filename=fname)
        msg.attach(part)

    return msg


def main():
    ap = argparse.ArgumentParser(description="向任意邮箱发送学术快报原生 HTML 图文邮件（支持 Gmail SMTP / Resend 双通道）")
    ap.add_argument("--to", action="append", help="指定单个或多个收件人（逗号/空格分隔或重复 --to）；省略时自动读云端缓存或 recipients.json")
    ap.add_argument("--recipients-file", default=DEFAULT_RECIPIENTS_FILE, help="订阅名单 JSON 路径")
    ap.add_argument("--provider", choices=("auto", "gmail", "resend"), default="auto", help="发信通道：auto（有 Resend 凭据优先 Resend，否则 Gmail）/ gmail / resend")
    ap.add_argument("--subject", default="", help="邮件主题（省略时自动按当期日期生成）")
    ap.add_argument("--plain", default=os.path.join(BASE, "email_today.txt"))
    ap.add_argument("--html", default=os.path.join(BASE, "email_gmail.html"))
    ap.add_argument("--hero", default=os.path.join(BASE, "hero_inline.jpg"))
    ap.add_argument("--chart", default=os.path.join(BASE, "chart_inline.png"))
    ap.add_argument("--attach-png", default=os.path.join(BASE, "newspaper_today.png"))
    ap.add_argument("--attach-html", default=os.path.join(BASE, "briefing_today.html"))
    ap.add_argument("--no-attachments", action="store_true", help="仅发原生 HTML 正文，不附额外附件")
    ap.add_argument("--dry-run", action="store_true", help="仅构建并校验发送报文，不真正发送")
    args = ap.parse_args()

    gmail_sender = get_env_with_registry_fallback("GMAIL_ADDRESS")
    gmail_app_pwd = get_env_with_registry_fallback("GMAIL_APP_PASSWORD").replace(" ", "")
    resend_api_key = get_env_with_registry_fallback("RESEND_API_KEY")
    resend_from = get_env_with_registry_fallback("RESEND_FROM")

    provider = resolve_delivery_provider(args.provider, resend_api_key, resend_from)
    fallback_sender = gmail_sender or resend_from

    profiles, invalid, api_base = load_subscriber_profiles(args.to, args.recipients_file, fallback_sender)
    if invalid:
        print(f"WARN: 跳过无效邮箱格式: {', '.join(invalid)}", file=sys.stderr)
    if not profiles and args.dry_run:
        profiles = [{"email": "dry-run@example.com", "preference": "all", "custom_journals": [], "unsub_token": ""}]
    if not profiles:
        print("ERROR: 没有有效的收件人邮箱。请配置 SUBSCRIBER_API_URL / RECIPIENTS / GMAIL_ADDRESS 或 recipients.json。", file=sys.stderr)
        raise SystemExit(1)

    sender = (resend_from if provider == "resend" else gmail_sender) or profiles[0]["email"]

    edition_data = None
    if os.path.exists(CONTENT_JSON_FILE):
        try:
            with open(CONTENT_JSON_FILE, encoding="utf-8") as fh:
                edition_data = json.load(fh)
        except Exception:
            pass

    subject = (args.subject or "").strip()
    if not subject:
        d_iso = (edition_data or {}).get("date_iso") or "演练"
        subject = f"【学术快报】{d_iso}" + ("（演练）" if args.dry_run else "")

    cid_specs = [
        ("hero_illus", args.hero, "jpeg"),
        ("topic_chart", args.chart, "png"),
    ]
    att_paths = [] if args.no_attachments else [args.attach_png, args.attach_html]
    plain_body, html_body, cid_blobs, att_blobs = load_payload_assets(
        args.plain, args.html, cid_specs, att_paths
    )

    sample_html = personalize_html_for_subscriber(html_body, profiles[0], edition_data, api_base)
    if provider == "resend":
        sample_payload = build_resend_payload(
            sender, profiles[0]["email"], subject, plain_body, sample_html, cid_blobs, att_blobs
        )
        sample_size = len(json.dumps(sample_payload, ensure_ascii=False).encode("utf-8"))
        print(
            f"RESEND payload ready: {sample_size:,} bytes/msg | Provider=resend | From={format_resend_from(sender)} | "
            f"Recipients={len(profiles)} | CIDs=hero_illus,topic_chart | Attachments={len(att_blobs)}"
        )
    else:
        sample_raw = build_mime_message(
            sender, profiles[0]["email"], subject, plain_body, sample_html, cid_blobs, att_blobs
        ).as_bytes()
        print(
            f"MIME ready: {len(sample_raw):,} bytes/msg | Provider=gmail | From={sender} | "
            f"Recipients={len(profiles)} | CIDs=hero_illus,topic_chart | Attachments={len(att_blobs)}"
        )

    if args.dry_run:
        print(f"DRY RUN complete (provider={provider}, not sent).")
        return

    sent = []
    failed = []
    if provider == "resend":
        if not resend_api_key or not resend_from:
            print("ERROR: 使用 Resend 通道需同时配置环境变量 RESEND_API_KEY 与 RESEND_FROM。", file=sys.stderr)
            raise SystemExit(2)
        route = "Resend HTTP API (api.resend.com/emails)"
        for prof in profiles:
            rcpt = prof["email"]
            try:
                rcpt_html = personalize_html_for_subscriber(html_body, prof, edition_data, api_base)
                payload = build_resend_payload(
                    resend_from, rcpt, subject, plain_body, rcpt_html, cid_blobs, att_blobs
                )
                send_via_resend(resend_api_key, payload)
                sent.append(rcpt)
                print(f"  [OK] {rcpt}")
            except Exception as exc:
                failed.append((rcpt, str(exc)))
                print(f"  [FAIL] {rcpt}: {exc}", file=sys.stderr)
    else:
        if not gmail_app_pwd:
            print("ERROR: 未检测到环境变量 GMAIL_APP_PASSWORD。", file=sys.stderr)
            raise SystemExit(2)
        smtp, route = open_gmail_smtp(sender, gmail_app_pwd)
        try:
            for prof in profiles:
                rcpt = prof["email"]
                try:
                    rcpt_html = personalize_html_for_subscriber(html_body, prof, edition_data, api_base)
                    raw = build_mime_message(
                        sender, rcpt, subject, plain_body, rcpt_html, cid_blobs, att_blobs
                    ).as_bytes()
                    smtp.sendmail(sender, [rcpt], raw)
                    sent.append(rcpt)
                    print(f"  [OK] {rcpt}")
                except Exception as exc:
                    failed.append((rcpt, str(exc)))
                    print(f"  [FAIL] {rcpt}: {exc}", file=sys.stderr)
        finally:
            try:
                smtp.quit()
            except Exception:
                pass

    print(
        f"DELIVERY SUMMARY via {route}: {len(sent)}/{len(profiles)} sent"
        + (f", {len(failed)} failed" if failed else "")
        + f" | Subject={subject}"
    )
    if not sent:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
