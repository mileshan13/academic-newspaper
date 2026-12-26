# -*- coding: utf-8 -*-
"""学术快报 v2.6 · 安全加固版原生 HTML 图文邮件发送器（Gmail SMTP_SSL + Resend HTTP API 双通道）
核心保障（P1-1 严格逐人隐私隔离 + P1-3 并发互斥与投递幂等）：
1. 逐人严格隔离（零串台）：
   - 每位订阅者基于脱敏后的独立 `sub_edition` 生成专属 `text/plain`、`text/html`、离线 `briefing_today.html` 附件与脱敏 `newspaper_today.png` 附件；
   - 任何其他用户的定制选题、选题关联理由（`relevance_note`）与定向苏格拉底追问绝不出现在他人的任何 MIME 正文或附件中。
2. 并发互斥与按期按收件人持久化幂等：
   - 本地独占文件锁（`.briefing_pipeline.lock`）+ 可选 Cloudflare Worker 分布式锁（`/api/internal/lock`）防止跨触发并发重发；
   - 按 `(issue_key, recipient_hash)` 持久化投递账本（`delivery_ledger.json` 仅存不可逆哈希，绝不落盘明文邮箱，同时可选镜像至 Worker KV）；
   - 已确认 `sent` 永久跳过；仅 `failed` 可通过 `--retry-failed` 单独重试；SMTP 发送中途断连/超时标记为 `uncertain`（不盲目自动重发，须显式 `--retry-uncertain`）。
3. Resend 双通道与幂等键：
   - 每次调用 Resend `/emails` API 均携带确定性 `Idempotency-Key` 请求头；
   - 完整保留 `discover_lead_figure_cids()` 精读论文真实原图 CID 内联能力与单点容错。
"""
import argparse
import base64
import datetime
import hashlib
import html as html_lib
import json
import os
import re
import smtplib
import socket
import ssl
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from email.header import Header
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from urllib.parse import urlparse

import newspaper_gen as ngen

BASE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RECIPIENTS_FILE = os.path.join(BASE, "recipients.json")
ACTIVE_SUBSCRIBERS_FILE = os.path.join(BASE, "active_subscribers.json")
CONTENT_JSON_FILE = os.path.join(BASE, "newspaper_content.json")
DELIVERY_LEDGER_FILE = os.path.join(BASE, "delivery_ledger.json")
PIPELINE_LOCK_FILE = os.path.join(BASE, ".briefing_pipeline.lock")
PORTAL_URL = "https://mileshan13.github.io/academic-newspaper/"
RESEND_API_URL = "https://api.resend.com/emails"
USER_AGENT = "AcademicNewspaper/2.6"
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

# Print/eISSN 与 OpenAlex issn_l 别名归一化（与 fetch_and_summarize.py 一致）
ISSN_ALIASES = {
    "1091-9856": "0899-1499",
    "1526-5528": "0899-1499",
    "2326-3245": "0899-1499",
    "1532-9194": "1532-8937",
    "1945-7790": "1945-7782",
    "1945-774X": "1945-7731",
}


def _normalize_issn(issn):
    raw = str(issn or "").strip().upper()
    return ISSN_ALIASES.get(raw, raw)


# 经管 6 大细分方向包契约（对齐 61 英文主池刊[UTD24 ∪ FT50-2026 + 保留原刊] + 9 中文顶刊 + NBER/arXiv）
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
        "issns": {
            "0022-1082", "0304-405X", "0893-9454", "0022-1090", "1572-3097", "0002-8282",
            "1042-9573", "0929-1199",
        },
        "journal_keywords": (
            "journal of finance", "jf ", "jfe", "financial economics",
            "review of financial studies", "rfs", "financial and quantitative analysis", "jfqa",
            "review of finance", "financial intermediation", "corporate finance",
            "american economic review", "aer",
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
            "0143-2095", "0149-2063", "0047-2506", "0048-7333", "0170-8406", "0022-2380",
            "1941-6520", "0883-9026", "1042-2587", "1932-4391", "0021-9010",
            "0749-5978", "0090-4848", "0003-1224", "0956-7976", "0017-8012", "1532-8937",
            "0031-5826", "0894-3796",
        },
        "journal_keywords": (
            "academy of management", "amj", "amr", "ama ", "administrative science", "asq",
            "organization science", "strategic management", "smj", "jom ",
            "journal of management studies", "international business studies", "jibs",
            "research policy", "organization studies", "business venturing", "jbv",
            "entrepreneurship theory", "etp", "strategic entrepreneurship", "sej",
            "applied psychology", "jap", "organizational behavior", "obhdp",
            "human resource management", "hrm", "american sociological review", "asr",
            "psychological science", "harvard business review", "hbr",
            "sloan management review", "personnel psychology",
            "管理世界", "南开管理评论", "管理科学学报", "外国经济与管理",
        ),
        "include_nber": False,
        "topic_keywords": (),
    },
    "accounting_gov": {
        "label": "会计审计与公司治理",
        "short": "会计治理",
        "issns": {
            "0165-4101", "0021-8456", "0001-4826", "0823-9150", "1380-6653", "0361-3682",
            "0022-1082", "0304-405X", "0022-1090", "1572-3097",
            "0278-4254", "0278-0380",
        },
        "journal_keywords": (
            "accounting and economics", "jae", "accounting research", "jar",
            "accounting review", "tar", "contemporary accounting", "review of accounting studies",
            "accounting, organizations and society", "accounting and public policy",
            "auditing: a journal", "journal of finance", "financial economics", "jfe", "jfqa",
            "管理世界", "财经研究", "南开管理评论", "管理科学学报",
        ),
        "include_nber": False,
        "topic_keywords": ("accounting", "audit", "earnings", "disclosure", "corporate governance", "会计", "审计", "盈余", "信息披露", "公司治理"),
    },
    "marketing_ops_is": {
        "label": "营销、运营与数智信息系统",
        "short": "营销运营IS",
        "issns": {
            "0025-1909", "0030-364X", "1059-1478", "1523-4614", "0272-6963",
            "1047-7047", "0276-7783", "0899-1499", "0742-1222",
            "0732-2399", "0093-5301", "0022-2429", "0022-2437", "0092-0703", "1057-7408",
            "0377-2217", "0022-4359", "0011-7315",
        },
        "journal_keywords": (
            "management science", "operations research", "operations management", "jopm",
            "marketing science", "mktsci", "consumer research", "jcr", "consumer psychology", "jcp",
            "journal of marketing", "marketing research", "jmr", "academy of marketing science", "jams",
            "information systems research", "isr", "mis quarterly", "misq",
            "informs journal on computing", "journal on computing", "ijoc",
            "management information systems", "jmis",
            "production and operations", "pom", "manufacturing & service", "m&som",
            "operational research", "journal of retailing", "decision sciences",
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
            "0022-3808", "0034-6527", "0034-6535", "1945-7782", "0025-1909", "0899-1499",
        },
        "journal_keywords": (
            "econometrica", "journal of econometrics", "business & economic statistics",
            "business and economic statistics", "jbes", "informs journal on computing", "ijoc", "arxiv econ.em",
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
_TOPIC_SOCRATIC_RE = re.compile(r"<!-- topic-socratic:([^>]+) -->.*?<!-- /topic-socratic -->", re.S)


class PipelineLockError(RuntimeError):
    """已有另一发信任务持有互斥锁，拒绝并发重复投递。"""


class PipelineLock:
    """跨平台本地独占文件锁 + 可选 Worker KV 分布式互斥锁（防止多触发并发重发）。"""

    def __init__(self, lock_path, issue_key="", api_base="", api_token="", holder=""):
        self.lock_path = lock_path
        self.issue_key = issue_key
        self.api_base = (api_base or "").strip().rstrip("/")
        self.api_token = (api_token or "").strip()
        self.holder = holder or f"pid-{os.getpid()}-{int(datetime.datetime.now().timestamp())}"
        self._fh = None
        self._remote_acquired = False

    def __enter__(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.lock_path)), exist_ok=True)
        fh = open(self.lock_path, "a+b")
        try:
            fh.seek(0)
            if fh.tell() == 0 and os.path.getsize(self.lock_path) == 0:
                fh.write(b"0")
                fh.flush()
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fh.close()
            raise PipelineLockError(f"本地发信互斥锁已被占用 ({self.lock_path}): {exc}") from exc
        self._fh = fh

        if self.issue_key and self.api_base and self.api_token:
            self._acquire_remote_lock()
        return self

    def _acquire_remote_lock(self):
        url = f"{self.api_base}/api/internal/lock"
        payload = json.dumps(
            {"issue_key": self.issue_key, "holder": self.holder, "op": "acquire", "ttl_sec": 600}
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status == 200:
                    self._remote_acquired = True
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                self._release_local()
                raise PipelineLockError(f"云端分布式互斥锁冲突（issue={self.issue_key}，已有其他触发正在发信）。") from exc
        except Exception:
            # 远端不可达时不阻断本地单机/离线运行，仍由本地文件锁保护
            pass

    def _release_local(self):
        if self._fh is not None:
            try:
                self._fh.seek(0)
                if sys.platform == "win32":
                    import msvcrt
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None

    def __exit__(self, exc_type, exc, tb):
        if self._remote_acquired and self.issue_key and self.api_base and self.api_token:
            try:
                url = f"{self.api_base}/api/internal/lock"
                payload = json.dumps(
                    {"issue_key": self.issue_key, "holder": self.holder, "op": "release"}
                ).encode("utf-8")
                req = urllib.request.Request(
                    url,
                    data=payload,
                    headers={
                        "Authorization": f"Bearer {self.api_token}",
                        "Content-Type": "application/json",
                        "User-Agent": USER_AGENT,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=8):
                    pass
            except Exception:
                pass
            self._remote_acquired = False
        self._release_local()
        return False


def make_issue_key(edition_data, fallback_subject=""):
    """构造按期幂等键（date_iso|issue），确保同日同期的多次触发严格命中同一账本槽位。"""
    ed = edition_data or {}
    d_iso = (ed.get("date_iso") or "").strip()
    issue = (ed.get("issue") or "").strip()
    if d_iso and issue:
        return f"{d_iso}|{issue}"
    if d_iso:
        return d_iso
    if fallback_subject:
        return f"subj:{hashlib.sha256(fallback_subject.encode('utf-8')).hexdigest()[:16]}"
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")


def recipient_ledger_key(email, salt=""):
    """对收件人邮箱做领域隔离 SHA-256 哈希，确保 delivery_ledger.json 绝不落盘明文邮箱。"""
    effective_salt = (
        (salt or "").strip()
        or (os.environ.get("DELIVERY_LEDGER_SALT") or "").strip()
        or (os.environ.get("SUBSCRIBER_API_TOKEN") or "").strip()
        or "academic-briefing-v26-rcpt"
    )
    raw = f"{effective_salt}:rcpt:{(email or '').strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def make_resend_idempotency_key(issue_key, rcpt_key):
    """构造 Resend API 确定性幂等键（同发期 + 同收件人恒定，防止网络抖动重试造成重复发信）。"""
    digest = hashlib.sha256(f"{issue_key}:{rcpt_key}".encode("utf-8")).hexdigest()[:32]
    return f"briefing-{digest}"


def load_delivery_ledger(ledger_path=DELIVERY_LEDGER_FILE):
    if ledger_path and os.path.exists(ledger_path):
        try:
            with open(ledger_path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("issues"), dict):
                return data
        except Exception:
            pass
    return {"version": 1, "issues": {}}


def save_delivery_ledger_atomic(ledger, ledger_path=DELIVERY_LEDGER_FILE, max_issues=45):
    """原子落盘投递账本（先写临时文件再 os.replace），保留最近 45 期记录。"""
    issues = ledger.get("issues") or {}
    if len(issues) > max_issues:
        for old_k in sorted(issues.keys())[:-max_issues]:
            issues.pop(old_k, None)
    ledger["issues"] = issues
    parent = os.path.dirname(os.path.abspath(ledger_path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".ledger_", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(ledger, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, ledger_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def pull_remote_ledger_records(issue_key, api_base, api_token):
    if not (issue_key and api_base and api_token):
        return {}
    url = f"{api_base.rstrip('/')}/api/internal/ledger?issue={urllib.parse.quote(issue_key)}"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_token}", "User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        recs = data.get("records")
        return recs if isinstance(recs, dict) else {}
    except Exception:
        return {}


def push_remote_ledger_records(issue_key, records, api_base, api_token):
    if not (issue_key and records and api_base and api_token):
        return False
    url = f"{api_base.rstrip('/')}/api/internal/ledger"
    body = json.dumps({"issue_key": issue_key, "records": records}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status == 200
    except Exception:
        return False


def classify_smtp_exception(exc):
    """区分 SMTP 明确失败（可安全重试）与不确定结果（服务器可能已入队，禁止盲目自动重发）。"""
    definite_fail_types = (
        smtplib.SMTPRecipientsRefused,
        smtplib.SMTPSenderRefused,
        smtplib.SMTPAuthenticationError,
        smtplib.SMTPHeloError,
        smtplib.SMTPDataError,
        ConnectionRefusedError,
        socket.gaierror,
    )
    if isinstance(exc, definite_fail_types):
        return "failed"
    uncertain_types = (
        smtplib.SMTPServerDisconnected,
        TimeoutError,
        socket.timeout,
        ConnectionResetError,
        ConnectionAbortedError,
        BrokenPipeError,
        ssl.SSLError,
        EOFError,
        OSError,
    )
    if isinstance(exc, uncertain_types):
        return "uncertain"
    return "failed"


def should_send_to_recipient(existing_record, retry_failed=False, retry_uncertain=False):
    """按持久化账本决定是否对当前收件人发信：(should_send, skip_reason)。"""
    if not isinstance(existing_record, dict):
        return True, ""
    status = (existing_record.get("status") or "").strip().lower()
    if status == "sent":
        return False, "already_sent"
    if status == "uncertain":
        if retry_uncertain:
            return True, ""
        return False, "uncertain_outcome"
    if status == "failed":
        return True, ""
    return True, ""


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
    for cid, fname, subtype, data in cid_blobs or []:
        attachments.append(
            {
                "filename": fname,
                "content": base64.b64encode(data).decode("ascii"),
                "content_type": f"image/{subtype}",
                "content_id": cid,
            }
        )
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


def send_via_resend(api_key, payload, timeout=30, idempotency_key=None):
    """通过纯 Python 标准库调用 Resend HTTP API 发送单封邮件，支持 Idempotency-Key 幂等防重。"""
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    if idempotency_key:
        headers["Idempotency-Key"] = str(idempotency_key)[:256]
    req = urllib.request.Request(
        RESEND_API_URL,
        data=body_bytes,
        headers=headers,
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
    """解析最终收件人列表（含模式 A v2.6 身份、经管方向包、自定义期刊与定制选题）。"""
    profiles = []
    api_base = (os.environ.get("SUBSCRIBER_API_URL") or "").strip().rstrip("/")

    if to_args:
        for item in to_args:
            for part in re.split(r"[,;\s]+", item.strip()):
                if part:
                    profiles.append({"email": part, "preference": "all", "custom_journals": [], "unsub_token": ""})
    else:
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

        env_override = os.environ.get("RECIPIENTS_OVERRIDE", "").strip()
        if env_override:
            for part in re.split(r"[,;\s]+", env_override):
                if part:
                    profiles.append({"email": part, "preference": "all", "custom_journals": [], "unsub_token": ""})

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

        if not profiles and fallback_sender:
            profiles.append({"email": fallback_sender, "preference": "all", "custom_journals": [], "unsub_token": ""})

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
    """判断单篇论文是否命中指定经管细分方向包（优先按归一化 ISSN 精确匹配，杜绝 JOM/JOpM/JMIS 刊名子串串台）。"""
    meta = TRACK_PACKS.get(pack_key)
    if not meta or pack_key == "all_econ_mgmt":
        return False
    issn = _normalize_issn(paper.get("issn") or "")
    jname = (paper.get("jname") or "").lower()
    src_low = (paper.get("source") or "").lower()
    hay = paper.get("haystack") or ""

    if pack_key == "econometrics_methods":
        if issn in ("0012-9682", "0304-4076", "0735-0015", "0899-1499") or any(
            jk in jname or jk in src_low for jk in meta["journal_keywords"]
        ):
            return True
        return any(kw in hay for kw in meta["topic_keywords"])

    if issn:
        if issn in meta["issns"]:
            return True
        if meta["topic_keywords"] and any(kw in hay for kw in meta["topic_keywords"]):
            return True
        return False

    if meta["include_nber"] and (paper.get("cat") == "working_papers" or "nber" in src_low):
        return True
    if any(jk in jname or jk in src_low for jk in meta["journal_keywords"]):
        return True
    if pack_key == "mgmt_org_strategy" and jname.strip() == "journal of management":
        return True
    if meta["topic_keywords"] and any(kw in hay for kw in meta["topic_keywords"]):
        return True
    return False


def _isolate_body_topic_markers(html_text, own_topic_names_lower):
    """在模式 A 多人场景下彻底隐藏非本订阅者的公共选题置顶、角标、关联理由与定向追问，确保零串台。"""
    out = _TOPIC_PIN_BLOCK_RE.sub("\n", html_text)

    def _keep_own_chip(match):
        chip_name = html_lib.unescape(match.group(1)).strip().lower()
        return match.group(0) if chip_name in own_topic_names_lower else ""

    def _keep_own_group(match):
        names = [html_lib.unescape(x).strip().lower() for x in match.group(1).split("|") if x.strip()]
        return match.group(0) if any(n in own_topic_names_lower for n in names) else ""

    out = _TOPIC_CHIP_RE.sub(_keep_own_chip, out)
    out = _TOPIC_REL_RE.sub(_keep_own_group, out)
    out = _TOPIC_SOCRATIC_RE.sub(_keep_own_group, out)
    return out


def build_subscriber_edition(base_edition, profile):
    """P1-1 严格逐人数据隔离：基于 base_edition 为单名订阅者构造专属隔离报刊对象。
    - 先彻底清除所有不属于本订阅者的 matched_topics、relevance_note、active_topics 以及受他人选题引导的 socratic_questions；
    - 再仅按本订阅者自己的 custom_topics 计算命中与关联理由，绝不引入任何其他订阅者的选题信息。
    """
    is_v25_profile = any(k in profile for k in ("role", "track_packs", "custom_topics"))
    if not base_edition:
        return {}
    if not is_v25_profile:
        # 兼容阶段 1 单人模式（无多用户 profile 字段）
        return json.loads(json.dumps(base_edition, ensure_ascii=False))

    custom_topics = [
        t for t in (profile.get("custom_topics") or [])
        if isinstance(t, dict) and str(t.get("topic_name") or "").strip()
    ]
    own_names_lower = {str(t.get("topic_name") or "").strip().lower() for t in custom_topics}

    sub_ed = json.loads(json.dumps(base_edition, ensure_ascii=False))
    matched_urls = set()

    for section in ("leads", "briefs"):
        for item in sub_ed.get(section) or []:
            if not isinstance(item, dict):
                continue
            orig_mt = [str(x).strip() for x in (item.get("matched_topics") or []) if str(x).strip()]
            has_foreign_topic = any(m.lower() not in own_names_lower for m in orig_mt)
            kept_own_mt = [m for m in orig_mt if m.lower() in own_names_lower]

            # 若原条目包含他人选题，彻底剥离他人关联理由与受他人选题引导的苏格拉底追问
            if has_foreign_topic:
                item["relevance_note"] = ""
                if "socratic_questions" in item:
                    item["socratic_questions"] = []
            elif not kept_own_mt:
                item["relevance_note"] = ""

            hay_parts = [
                item.get("title_zh") or "",
                item.get("title_en") or "",
                item.get("question") or "",
                item.get("method") or "",
                item.get("finding") or "",
                item.get("implication") or "",
                item.get("takeaway") or "",
                item.get("source") or "",
                " ".join(item.get("keywords") or []),
                " ".join(item.get("tags") or []),
            ]
            paper_view = {
                "matched_topics": kept_own_mt,
                "haystack": " ".join(hay_parts).lower(),
            }
            own_hits = []
            first_core_q = ""
            for ct in custom_topics:
                if _paper_matches_custom_topic(paper_view, ct):
                    t_nm = str(ct.get("topic_name") or "").strip()
                    if t_nm and t_nm not in own_hits:
                        own_hits.append(t_nm)
                    if not first_core_q and (ct.get("core_question") or "").strip():
                        first_core_q = str(ct.get("core_question")).strip()

            item["matched_topics"] = own_hits
            if own_hits:
                matched_urls.add((item.get("url") or item.get("title_zh") or "").strip().lower())
                if not (item.get("relevance_note") or "").strip():
                    if first_core_q:
                        item["relevance_note"] = f"命中定制选题「{own_hits[0]}」，回应核心追问：{first_core_q[:60]}"
                    else:
                        item["relevance_note"] = f"命中您的定制选题「{own_hits[0]}」。"
            else:
                item["relevance_note"] = ""

    st = sub_ed.get("stats")
    if isinstance(st, dict):
        st["active_topics"] = [str(t.get("topic_name") or "").strip() for t in custom_topics]
        st["topic_matched"] = len(matched_urls)
    return sub_ed


def personalize_plain_for_subscriber(sub_edition, profile, api_base):
    """基于逐人隔离后的 sub_edition 生成纯文本正文（text/plain），确保绝不泄漏他人选题/理由/追问。"""
    with tempfile.NamedTemporaryFile("w+", suffix=".txt", delete=False, encoding="utf-8") as tf:
        tmp_txt = tf.name
    try:
        ngen.build_email_text(sub_edition, tmp_txt)
        with open(tmp_txt, encoding="utf-8") as fh:
            body = fh.read()
    finally:
        try:
            os.remove(tmp_txt)
        except OSError:
            pass

    role = (profile.get("role") or "").strip().lower()
    prefix_lines = []
    if role in ROLE_GUIDES:
        rg = ROLE_GUIDES[role]
        prefix_lines.append(f"【{rg['badge']} · {rg['title']}】")
        prefix_lines.append(rg["tip"])
        prefix_lines.append("")

    token = (profile.get("unsub_token") or "").strip()
    unsub_url = f"{api_base}/api/unsubscribe?token={token}" if (api_base and token) else f"{PORTAL_URL}#faq"
    footer = f"\n在线阅报：{PORTAL_URL}\n安全退订（一次性链接）：{unsub_url}\n"
    return ("\n".join(prefix_lines) + body + footer)


def personalize_html_for_subscriber(html_body, profile, edition_data, api_base):
    """模式 A v2.6 零额外大模型成本个性化：
    - 按高校身份（role）注入专属导读语与方向包标签；
    - 按订阅者的 custom_topics / custom_journals / track_packs / preference 动态匹配「为您特别追踪」；
    - 多人场景下严格隔离不同订阅者的私有选题、关联理由与定向追问，不串台、不与公共版面重复堆叠；
    - 页脚注入本期一次性专属退订链接。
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

    # 多人模式 A 隔离：剥离公共版面中的其他读者选题置顶、角标、理由与定向追问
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
            # 多人隔离：不采用可能属于他人的 relevance_note
            safe_rel = ld.get("relevance_note") if (not is_v25_profile or any(m.lower() in own_topic_names_lower for m in mt)) else ""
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
                    "summary": safe_rel or ld.get("finding") or "",
                    "url": ld.get("url") or "",
                    "cat": cat_key,
                    "issn": (ld.get("journal_issn") or "").upper(),
                    "jname": (ld.get("journal_name") or "").lower(),
                    "matched_topics": [m for m in mt if m.lower() in own_topic_names_lower] if is_v25_profile else mt,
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
            safe_rel = br.get("relevance_note") if (not is_v25_profile or any(m.lower() in own_topic_names_lower for m in mt)) else ""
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
                    "summary": safe_rel or br.get("takeaway") or "",
                    "url": br.get("url") or "",
                    "cat": br.get("category") or "",
                    "issn": (br.get("journal_issn") or "").upper(),
                    "jname": (br.get("journal_name") or "").lower(),
                    "matched_topics": [m for m in mt if m.lower() in own_topic_names_lower] if is_v25_profile else mt,
                    "haystack": " ".join(hay_parts).lower(),
                }
            )

        has_global_topic_pin = "<!-- 定制选题直击 -->" in out
        pinned_scored = []
        seen_keys = set()

        for p in all_papers:
            if has_global_topic_pin and (
                (p["url"] and p["url"] in topic_pinned_urls)
                or (p["title"] and p["title"] in topic_pinned_titles)
            ):
                continue

            dedup_k = (p["url"] or p["title"]).strip().lower()
            if not dedup_k or dedup_k in seen_keys:
                continue

            hit_topic_name = ""
            for ct in custom_topics:
                if _paper_matches_custom_topic(p, ct):
                    hit_topic_name = str(ct.get("topic_name") or "").strip()
                    break

            by_custom_j = (p["issn"] and p["issn"] in wanted_issns) or any(
                wn and (wn in p["jname"] or wn in p["source"].lower()) for wn in wanted_names
            )

            hit_pack = ""
            for pk in active_packs:
                if _paper_matches_track_pack(p, pk):
                    hit_pack = TRACK_PACKS[pk]["short"]
                    break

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

    # 3) 在页脚追加本期一次性退订链接与官网链接
    token = (profile.get("unsub_token") or "").strip()
    unsub_url = f"{api_base}/api/unsubscribe?token={token}" if (api_base and token) else f"{PORTAL_URL}#faq"
    unsub_note = (
        f"<div style='margin-top:6px;font-size:11.5px;color:#8a7a5e;'>"
        f"<a href='{PORTAL_URL}' target='_blank' style='color:#75654b;text-decoration:underline;'>在线阅报与分享给同门</a>"
        f" &nbsp;&middot;&nbsp; "
        f"<a href='{html_lib.escape(unsub_url)}' target='_blank' style='color:#75654b;text-decoration:underline;'>一键退订（本期单次有效）</a>"
        f"</div>"
    )
    footer_anchor = "附件同时收录整版老报纸头版 PNG（便于收藏转发）与离线交互检索 HTML 版"
    if footer_anchor in out:
        out = out.replace(footer_anchor, footer_anchor + unsub_note, 1)
    return out


def prepare_subscriber_message_bundle(
    profile,
    base_edition,
    default_plain,
    default_html,
    default_att_blobs,
    api_base,
    base_dir=BASE,
    include_attachments=True,
    public_png_bytes_cache=None,
):
    """P1-1 逐人全链路隔离构造器：为单名订阅者生成完全隔离的 (plain_body, html_body, att_blobs)。
    确保 text/plain、text/html、briefing_today.html 附件与 newspaper_today.png 附件均无他人选题、理由或追问泄漏。
    """
    is_v25_profile = any(k in profile for k in ("role", "track_packs", "custom_topics"))
    if not base_edition or not is_v25_profile:
        rcpt_html = personalize_html_for_subscriber(default_html, profile, base_edition, api_base)
        return default_plain, rcpt_html, list(default_att_blobs or [])

    sub_edition = build_subscriber_edition(base_edition, profile)
    sub_plain = personalize_plain_for_subscriber(sub_edition, profile, api_base)

    # 基于隔离后的 sub_edition 渲染专属邮件 HTML（保留全部论文真实原图 CID）
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_gmail = os.path.join(tmpdir, "sub_gmail.html")
        ngen.build_gmail_html(sub_edition, tmp_gmail, base_dir=base_dir)
        with open(tmp_gmail, encoding="utf-8") as fh:
            clean_sub_gmail = fh.read()
        rcpt_html = personalize_html_for_subscriber(clean_sub_gmail, profile, sub_edition, api_base)

        if not include_attachments:
            return sub_plain, rcpt_html, []

        # 离线交互 HTML 附件：按 sub_edition 逐人独立生成，绝不携带他人选题
        tmp_off_html = os.path.join(tmpdir, "briefing_today.html")
        off_html_sz = ngen.build_html_edition(sub_edition, tmp_off_html, base_dir)
        with open(tmp_off_html, "rb") as fh:
            off_html_bytes = fh.read()

        # 头版 PNG 附件：基于严格脱敏的 public_edition 生成（零他人选题/理由/角标），并在预算内复用
        png_bytes = None
        if isinstance(public_png_bytes_cache, dict) and "bytes" in public_png_bytes_cache:
            if len(public_png_bytes_cache["bytes"]) + off_html_sz <= 520 * 1024:
                png_bytes = public_png_bytes_cache["bytes"]
        if png_bytes is None:
            pub_ed = ngen.sanitize_public_edition(base_edition)
            tmp_png = os.path.join(tmpdir, "newspaper_today.png")
            png_budget = max(518_000 - off_html_sz, 180_000)
            ngen.build_newspaper_png(pub_ed, tmp_png, base_dir, max_bytes=png_budget)
            with open(tmp_png, "rb") as fh:
                png_bytes = fh.read()
            if isinstance(public_png_bytes_cache, dict) and "bytes" not in public_png_bytes_cache:
                public_png_bytes_cache["bytes"] = png_bytes

        sub_atts = [
            ("newspaper_today.png", png_bytes),
            ("briefing_today.html", off_html_bytes),
        ]
        return sub_plain, rcpt_html, sub_atts


def discover_lead_figure_cids(html_path, edition_data, base_dir):
    """自动识别邮件 HTML 中引用的 cid:lead_fig_N 精读论文配图，供 Gmail MIME 与 Resend 同步内联。"""
    if not html_path or not os.path.exists(html_path):
        return []
    try:
        with open(html_path, encoding="utf-8") as fh:
            html_txt = fh.read()
    except Exception:
        return []
    refs = []
    for m in re.finditer(r"cid:(lead_fig_(\d+))", html_txt):
        cid = m.group(1)
        idx = int(m.group(2))
        if any(x[0] == cid for x in refs):
            continue
        cand_paths = []
        leads = (edition_data or {}).get("leads") or []
        if 1 <= idx <= len(leads):
            fp = (leads[idx - 1].get("figure_path") or "").strip()
            if fp:
                cand_paths.append(fp if os.path.isabs(fp) else os.path.join(base_dir, fp))
        cand_paths.append(os.path.join(base_dir, f"{cid}.jpg"))
        cand_paths.append(os.path.join(base_dir, f"{cid}.png"))
        for p in cand_paths:
            if p and os.path.exists(p):
                subtype = "png" if p.lower().endswith(".png") else "jpeg"
                refs.append((cid, p, subtype))
                break
    return refs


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


def deliver_batch(
    profiles,
    provider,
    sender,
    subject,
    edition_data,
    plain_body,
    html_body,
    cid_blobs,
    att_blobs,
    api_base="",
    api_token="",
    resend_api_key="",
    resend_from="",
    gmail_app_pwd="",
    include_attachments=True,
    ledger_path=DELIVERY_LEDGER_FILE,
    lock_path=PIPELINE_LOCK_FILE,
    retry_failed=False,
    retry_uncertain=False,
    base_dir=BASE,
):
    """带并发互斥锁、按期按收件人哈希幂等、失败单独重试与 SMTP 不确定结果保护的核心群发引擎。"""
    issue_key = make_issue_key(edition_data, fallback_subject=subject)
    stats = {
        "issue_key": issue_key,
        "provider": provider,
        "sent": [],
        "failed": [],
        "uncertain": [],
        "skipped_sent": [],
        "skipped_uncertain": [],
        "skipped_non_failed": [],
    }

    with PipelineLock(lock_path, issue_key=issue_key, api_base=api_base, api_token=api_token):
        ledger = load_delivery_ledger(ledger_path)
        issue_recs = ledger.setdefault("issues", {}).setdefault(issue_key, {})

        # 若配置了远端 Worker 账本，优先合并远端状态（防止本地未提交但远端已发导致重发）
        remote_recs = pull_remote_ledger_records(issue_key, api_base, api_token)
        for rk, rv in remote_recs.items():
            cur = issue_recs.get(rk)
            if not cur or (cur.get("status") == "failed" and rv.get("status") in ("sent", "uncertain")):
                issue_recs[rk] = rv

        png_cache = {}
        smtp = None
        route = "Resend HTTP API (api.resend.com/emails)" if provider == "resend" else "smtp.gmail.com:465"
        try:
            for prof in profiles:
                rcpt = prof["email"]
                rkey = recipient_ledger_key(rcpt)
                existing_rec = issue_recs.get(rkey)

                if retry_failed and (not existing_rec or existing_rec.get("status") != "failed"):
                    st_old = (existing_rec or {}).get("status", "")
                    if st_old == "sent":
                        stats["skipped_sent"].append(rcpt)
                    elif st_old == "uncertain":
                        stats["skipped_uncertain"].append(rcpt)
                    else:
                        stats["skipped_non_failed"].append(rcpt)
                    continue

                allow, reason = should_send_to_recipient(
                    existing_rec, retry_failed=retry_failed, retry_uncertain=retry_uncertain
                )
                if not allow:
                    if reason == "already_sent":
                        stats["skipped_sent"].append(rcpt)
                    elif reason == "uncertain_outcome":
                        stats["skipped_uncertain"].append(rcpt)
                    print(f"  [SKIP:{reason}] {rcpt}")
                    continue

                rcpt_plain, rcpt_html, rcpt_atts = prepare_subscriber_message_bundle(
                    prof,
                    edition_data,
                    plain_body,
                    html_body,
                    att_blobs,
                    api_base,
                    base_dir=base_dir,
                    include_attachments=include_attachments,
                    public_png_bytes_cache=png_cache,
                )
                now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                prev_attempts = int((existing_rec or {}).get("attempts") or 0)

                if provider == "resend":
                    idem_key = make_resend_idempotency_key(issue_key, rkey)
                    try:
                        payload = build_resend_payload(
                            resend_from, rcpt, subject, rcpt_plain, rcpt_html, cid_blobs, rcpt_atts
                        )
                        res = send_via_resend(resend_api_key, payload, idempotency_key=idem_key)
                        rec = {
                            "status": "sent",
                            "provider": "resend",
                            "idempotency_key": idem_key,
                            "message_id": str(res.get("id") or ""),
                            "attempts": prev_attempts + 1,
                            "updated_at": now_iso,
                        }
                        issue_recs[rkey] = rec
                        save_delivery_ledger_atomic(ledger, ledger_path)
                        stats["sent"].append(rcpt)
                        print(f"  [OK:resend] {rcpt}")
                    except Exception as exc:
                        rec = {
                            "status": "failed",
                            "provider": "resend",
                            "idempotency_key": idem_key,
                            "error": str(exc)[:200],
                            "attempts": prev_attempts + 1,
                            "updated_at": now_iso,
                        }
                        issue_recs[rkey] = rec
                        save_delivery_ledger_atomic(ledger, ledger_path)
                        stats["failed"].append((rcpt, str(exc)))
                        print(f"  [FAIL:resend] {rcpt}: {exc}", file=sys.stderr)
                else:
                    try:
                        if smtp is None:
                            smtp, route = open_gmail_smtp(sender, gmail_app_pwd)
                    except Exception as exc:
                        # 连接建立/认证阶段失败属于明确未发出，安全标为 failed
                        rec = {
                            "status": "failed",
                            "provider": "gmail",
                            "error": str(exc)[:200],
                            "attempts": prev_attempts + 1,
                            "updated_at": now_iso,
                        }
                        issue_recs[rkey] = rec
                        save_delivery_ledger_atomic(ledger, ledger_path)
                        stats["failed"].append((rcpt, str(exc)))
                        print(f"  [FAIL:gmail-connect] {rcpt}: {exc}", file=sys.stderr)
                        continue

                    try:
                        raw = build_mime_message(
                            sender, rcpt, subject, rcpt_plain, rcpt_html, cid_blobs, rcpt_atts
                        ).as_bytes()
                        refused = smtp.sendmail(sender, [rcpt], raw)
                        if refused:
                            raise smtplib.SMTPRecipientsRefused(refused)
                        rec = {
                            "status": "sent",
                            "provider": "gmail",
                            "attempts": prev_attempts + 1,
                            "updated_at": now_iso,
                        }
                        issue_recs[rkey] = rec
                        save_delivery_ledger_atomic(ledger, ledger_path)
                        stats["sent"].append(rcpt)
                        print(f"  [OK:gmail] {rcpt}")
                    except Exception as exc:
                        outcome = classify_smtp_exception(exc)
                        rec = {
                            "status": outcome,
                            "provider": "gmail",
                            "error": str(exc)[:200],
                            "attempts": prev_attempts + 1,
                            "updated_at": now_iso,
                        }
                        issue_recs[rkey] = rec
                        save_delivery_ledger_atomic(ledger, ledger_path)
                        if outcome == "uncertain":
                            stats["uncertain"].append((rcpt, str(exc)))
                            print(
                                f"  [UNCERTAIN:gmail] {rcpt}: {exc}（已锁定不自动重发，请核对后再决定是否 --retry-uncertain）",
                                file=sys.stderr,
                            )
                            # 断开已异常的池化连接，避免影响后续收件人
                            try:
                                smtp.close()
                            except Exception:
                                pass
                            smtp = None
                        else:
                            stats["failed"].append((rcpt, str(exc)))
                            print(f"  [FAIL:gmail] {rcpt}: {exc}", file=sys.stderr)
        finally:
            if smtp is not None:
                try:
                    smtp.quit()
                except Exception:
                    pass
            # 将本期更新后的哈希账本镜像同步回 Worker KV（若已配置）
            push_remote_ledger_records(issue_key, issue_recs, api_base, api_token)

    stats["route"] = route
    return stats


def main():
    ap = argparse.ArgumentParser(description="向任意邮箱发送学术快报原生 HTML 图文邮件（支持 Gmail SMTP / Resend 双通道）")
    ap.add_argument("--to", action="append", help="指定单个或多个收件人（逗号/空格分隔或重复 --to）；省略时自动读云端缓存或 recipients.json")
    ap.add_argument("--recipients-file", default=DEFAULT_RECIPIENTS_FILE, help="订阅名单 JSON 路径")
    ap.add_argument("--provider", choices=("auto", "gmail", "resend"), default="auto", help="发信通道：auto / gmail / resend")
    ap.add_argument("--subject", default="", help="邮件主题（省略时自动按当期日期生成）")
    ap.add_argument("--plain", default=os.path.join(BASE, "email_today.txt"))
    ap.add_argument("--html", default=os.path.join(BASE, "email_gmail.html"))
    ap.add_argument("--hero", default=os.path.join(BASE, "hero_inline.jpg"))
    ap.add_argument("--chart", default=os.path.join(BASE, "chart_inline.png"))
    ap.add_argument("--attach-png", default=os.path.join(BASE, "newspaper_today.png"))
    ap.add_argument("--attach-html", default=os.path.join(BASE, "briefing_today.html"))
    ap.add_argument("--ledger-file", default=DELIVERY_LEDGER_FILE, help="按期按收件人哈希投递账本路径")
    ap.add_argument("--retry-failed", action="store_true", help="仅重试本期账本中明确为 failed 的收件人（跳过已 sent 与 uncertain）")
    ap.add_argument("--retry-uncertain", action="store_true", help="显式允许重试 SMTP uncertain 记录（默认禁止以防重复发信）")
    ap.add_argument("--no-attachments", action="store_true", help="仅发原生 HTML 正文，不附额外附件")
    ap.add_argument("--dry-run", action="store_true", help="仅构建并校验发送报文，不真正发送")
    args = ap.parse_args()

    gmail_sender = get_env_with_registry_fallback("GMAIL_ADDRESS")
    gmail_app_pwd = get_env_with_registry_fallback("GMAIL_APP_PASSWORD").replace(" ", "")
    resend_api_key = get_env_with_registry_fallback("RESEND_API_KEY")
    resend_from = get_env_with_registry_fallback("RESEND_FROM")
    api_token = get_env_with_registry_fallback("SUBSCRIBER_API_TOKEN")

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
    cid_specs.extend(discover_lead_figure_cids(args.html, edition_data, BASE))
    att_paths = [] if args.no_attachments else [args.attach_png, args.attach_html]
    plain_body, html_body, cid_blobs, att_blobs = load_payload_assets(
        args.plain, args.html, cid_specs, att_paths
    )
    cid_names = ",".join(c[0] for c in cid_blobs)

    sample_plain, sample_html, sample_atts = prepare_subscriber_message_bundle(
        profiles[0],
        edition_data,
        plain_body,
        html_body,
        att_blobs,
        api_base,
        base_dir=BASE,
        include_attachments=not args.no_attachments,
    )
    if provider == "resend":
        sample_payload = build_resend_payload(
            sender, profiles[0]["email"], subject, sample_plain, sample_html, cid_blobs, sample_atts
        )
        sample_size = len(json.dumps(sample_payload, ensure_ascii=False).encode("utf-8"))
        print(
            f"RESEND payload ready: {sample_size:,} bytes/msg | Provider=resend | From={format_resend_from(sender)} | "
            f"Recipients={len(profiles)} | CIDs={cid_names} | Attachments={len(sample_atts)}"
        )
    else:
        sample_raw = build_mime_message(
            sender, profiles[0]["email"], subject, sample_plain, sample_html, cid_blobs, sample_atts
        ).as_bytes()
        print(
            f"MIME ready: {len(sample_raw):,} bytes/msg | Provider=gmail | From={sender} | "
            f"Recipients={len(profiles)} | CIDs={cid_names} | Attachments={len(sample_atts)}"
        )

    if args.dry_run:
        print(f"DRY RUN complete (provider={provider}, not sent).")
        return

    if provider == "resend" and (not resend_api_key or not resend_from):
        print("ERROR: 使用 Resend 通道需同时配置环境变量 RESEND_API_KEY 与 RESEND_FROM。", file=sys.stderr)
        raise SystemExit(2)
    if provider == "gmail" and not gmail_app_pwd:
        print("ERROR: 未检测到环境变量 GMAIL_APP_PASSWORD。", file=sys.stderr)
        raise SystemExit(2)

    try:
        stats = deliver_batch(
            profiles=profiles,
            provider=provider,
            sender=sender,
            subject=subject,
            edition_data=edition_data,
            plain_body=plain_body,
            html_body=html_body,
            cid_blobs=cid_blobs,
            att_blobs=att_blobs,
            api_base=api_base,
            api_token=api_token,
            resend_api_key=resend_api_key,
            resend_from=resend_from,
            gmail_app_pwd=gmail_app_pwd,
            include_attachments=not args.no_attachments,
            ledger_path=args.ledger_file,
            retry_failed=args.retry_failed,
            retry_uncertain=args.retry_uncertain,
            base_dir=BASE,
        )
    except PipelineLockError as exc:
        print(f"LOCKED: {exc}", file=sys.stderr)
        raise SystemExit(11)

    print(
        f"DELIVERY SUMMARY via {stats['route']} [issue={stats['issue_key']}]: "
        f"sent={len(stats['sent'])}, skipped_sent={len(stats['skipped_sent'])}, "
        f"skipped_uncertain={len(stats['skipped_uncertain'])}, "
        f"failed={len(stats['failed'])}, uncertain={len(stats['uncertain'])} | Subject={subject}"
    )
    if stats["failed"] or stats["uncertain"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
