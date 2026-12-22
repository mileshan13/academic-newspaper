# -*- coding: utf-8 -*-
"""学术快报 · 跨邮箱原生 HTML 图文邮件发送器（SMTP_SSL + MIME CID 内联图片）
支持发往任意邮箱（QQ / 163 / Outlook / 高校 .edu.cn / 企业邮箱 / Apple / Gmail）：
- 默认读取 recipients.json 中全部已启用邮箱，复用单条 SMTP_SSL 连接逐封独立发送（彼此隐藏邮箱、送达率高、单点容错）
- 也支持 `--to a@qq.com,b@163.com` 临时指定单个或多个收件人（例如给新订阅者补发当期快讯）
- 正文直接渲染为泛黄老报纸 HTML（纯 table + 全行内 CSS + MSO 兼容），内联 CID 复古插画与数据图，附头版 PNG 与离线 HTML
- 发件凭证只从环境变量 GMAIL_APP_PASSWORD（及 Windows 用户环境变量）读取，不硬编码也不写入记忆文件
"""
import argparse
import html as html_lib
import json
import os
import re
import smtplib
import socket
import ssl
import sys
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
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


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


def load_subscriber_profiles(to_args, recipients_file, fallback_sender):
    """解析最终收件人列表（含模式 A 个人偏好与自定义期刊配置）。"""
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
                        profiles.append(
                            {
                                "email": str(sub["email"]).strip(),
                                "preference": sub.get("preference") or "all",
                                "custom_journals": sub.get("custom_journals") or [],
                                "unsub_token": sub.get("unsub_token") or "",
                            }
                        )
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
                        profiles.append(
                            {
                                "email": em,
                                "preference": entry.get("preference") or "all",
                                "custom_journals": entry.get("custom_journals") or [],
                                "unsub_token": "",
                            }
                        )

        # 4) 最终安全回退：至少发给发件人本人（GMAIL_ADDRESS），确保公开仓库脱敏后不断更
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


def personalize_html_for_subscriber(html_body, profile, edition_data, api_base):
    """模式 A 零额外大模型成本个性化：按订阅者的自定义期刊/方向置顶「为您特别追踪」，并注入专属退订链接。"""
    out = html_body
    pref = (profile.get("preference") or "all").strip()
    custom_js = profile.get("custom_journals") or []

    # 1) 匹配专属置顶论文
    if edition_data and (custom_js or pref in ("econ_fin", "mgmt", "cn_top")):
        wanted_issns = {(c.get("issn") or "").strip().upper() for c in custom_js if c.get("issn")}
        wanted_names = [(c.get("name") or "").strip().lower() for c in custom_js if c.get("name")]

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
            all_papers.append(
                {
                    "title": ld.get("title_zh") or "",
                    "source": ld.get("source") or "",
                    "summary": ld.get("finding") or "",
                    "url": ld.get("url") or "",
                    "cat": cat_key,
                    "issn": (ld.get("journal_issn") or "").upper(),
                    "jname": (ld.get("journal_name") or "").lower(),
                }
            )
        for br in edition_data.get("briefs") or []:
            mt = [str(x).strip() for x in (br.get("matched_topics") or []) if str(x).strip()]
            if mt:
                if (br.get("url") or "").strip():
                    topic_pinned_urls.add((br.get("url") or "").strip())
                if (br.get("title_zh") or "").strip():
                    topic_pinned_titles.add((br.get("title_zh") or "").strip())
            all_papers.append(
                {
                    "title": br.get("title_zh") or "",
                    "source": br.get("source") or "",
                    "summary": br.get("takeaway") or "",
                    "url": br.get("url") or "",
                    "cat": br.get("category") or "",
                    "issn": (br.get("journal_issn") or "").upper(),
                    "jname": (br.get("journal_name") or "").lower(),
                }
            )

        has_topic_pin = "<!-- 定制选题直击 -->" in out
        pinned = []
        for p in all_papers:
            # 避免与顶部「定制选题直击」重复堆叠同一篇论文
            if has_topic_pin and (
                (p["url"] and p["url"] in topic_pinned_urls)
                or (p["title"] and p["title"] in topic_pinned_titles)
            ):
                continue
            by_custom = (p["issn"] and p["issn"] in wanted_issns) or any(
                wn and (wn in p["jname"] or wn in p["source"].lower()) for wn in wanted_names
            )
            by_pref = pref in ("econ_fin", "mgmt", "cn_top") and p["cat"] == pref
            if by_custom:
                pinned.insert(0, (p, "自定义加追"))
            elif by_pref and len(pinned) < 4:
                pinned.append((p, "偏好方向"))

        if pinned:
            rows_html = []
            for p, reason in pinned[:4]:
                t_esc = html_lib.escape(p["title"])
                s_esc = html_lib.escape(p["source"])
                d_esc = html_lib.escape(p["summary"])
                u_esc = html_lib.escape(p["url"])
                link = (
                    f"<a href='{u_esc}' target='_blank' style='color:#281f14;text-decoration:none;border-bottom:1px solid #a22e24;'>"
                    f"<strong>{t_esc}</strong> <span style='color:#a22e24;font-size:12px;'>&nearr;</span></a>"
                    if u_esc
                    else f"<strong>{t_esc}</strong>"
                )
                rows_html.append(
                    f"<tr><td style='padding:8px 10px;border-bottom:1px dashed #d3c29c;'>"
                    f"<div style='font-size:14px;line-height:1.45;'>"
                    f"<span style='display:inline-block;padding:1px 6px;margin-right:6px;font-size:11px;color:#fff;background-color:#a22e24;'>{reason}</span>"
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

    # 2) 在页脚追加一键退订与官网链接
    token = (profile.get("unsub_token") or "").strip()
    unsub_url = f"{api_base}/api/unsubscribe?token={token}" if (api_base and token) else f"{PORTAL_URL}#faq"
    unsub_note = (
        f"<div style='margin-top:6px;font-size:11.5px;color:#8a7a5e;'>"
        f"<a href='{PORTAL_URL}' target='_blank' style='color:#75654b;text-decoration:underline;'>在线阅报与分享给朋友</a>"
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
    """构建标准 RFC MIME 报文（兼容 Gmail / QQ / 163 / Outlook / Apple Mail）。"""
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
    ap = argparse.ArgumentParser(description="向任意邮箱发送学术快报原生 HTML 图文邮件")
    ap.add_argument("--to", action="append", help="指定单个或多个收件人（逗号/空格分隔或重复 --to）；省略时自动读 recipients.json")
    ap.add_argument("--recipients-file", default=DEFAULT_RECIPIENTS_FILE, help="订阅名单 JSON 路径")
    ap.add_argument("--subject", default="", help="邮件主题（省略时自动按当期日期生成）")
    ap.add_argument("--plain", default=os.path.join(BASE, "email_today.txt"))
    ap.add_argument("--html", default=os.path.join(BASE, "email_gmail.html"))
    ap.add_argument("--hero", default=os.path.join(BASE, "hero_inline.jpg"))
    ap.add_argument("--chart", default=os.path.join(BASE, "chart_inline.png"))
    ap.add_argument("--attach-png", default=os.path.join(BASE, "newspaper_today.png"))
    ap.add_argument("--attach-html", default=os.path.join(BASE, "briefing_today.html"))
    ap.add_argument("--no-attachments", action="store_true", help="仅发原生 HTML 正文，不附额外附件")
    ap.add_argument("--dry-run", action="store_true", help="仅构建并校验 MIME 报文，不真正发送")
    args = ap.parse_args()

    sender = get_env_with_registry_fallback("GMAIL_ADDRESS")
    app_pwd = get_env_with_registry_fallback("GMAIL_APP_PASSWORD").replace(" ", "")

    profiles, invalid, api_base = load_subscriber_profiles(args.to, args.recipients_file, sender)
    if invalid:
        print(f"WARN: 跳过无效邮箱格式: {', '.join(invalid)}", file=sys.stderr)
    if not profiles and args.dry_run:
        profiles = [{"email": "dry-run@example.com", "preference": "all", "custom_journals": [], "unsub_token": ""}]
    if not profiles:
        print("ERROR: 没有有效的收件人邮箱。请配置 SUBSCRIBER_API_URL / RECIPIENTS / GMAIL_ADDRESS 或 recipients.json。", file=sys.stderr)
        raise SystemExit(1)
    if not sender:
        sender = profiles[0]["email"]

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
    sample_raw = build_mime_message(
        sender, profiles[0]["email"], subject, plain_body, sample_html, cid_blobs, att_blobs
    ).as_bytes()
    print(
        f"MIME ready: {len(sample_raw):,} bytes/msg | From={sender} | "
        f"Recipients={len(profiles)} | CIDs=hero_illus,topic_chart | Attachments={len(att_blobs)}"
    )

    if args.dry_run:
        print("DRY RUN complete (not sent).")
        return

    if not app_pwd:
        print(
            "ERROR: 未检测到环境变量 GMAIL_APP_PASSWORD。",
            file=sys.stderr,
        )
        raise SystemExit(2)

    sent = []
    failed = []
    smtp, route = open_gmail_smtp(sender, app_pwd)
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
