# -*- coding: utf-8 -*-
"""学术快报 · 跨邮箱原生 HTML 图文邮件发送器（SMTP_SSL + MIME CID 内联图片）
支持发往任意邮箱（QQ / 163 / Outlook / 高校 .edu.cn / 企业邮箱 / Apple / Gmail）：
- 默认读取 recipients.json 中全部已启用邮箱，复用单条 SMTP_SSL 连接逐封独立发送（彼此隐藏邮箱、送达率高、单点容错）
- 也支持 `--to a@qq.com,b@163.com` 临时指定单个或多个收件人（例如给新订阅者补发当期快讯）
- 正文直接渲染为泛黄老报纸 HTML（纯 table + 全行内 CSS + MSO 兼容），内联 CID 复古插画与数据图，附头版 PNG 与离线 HTML
- 发件凭证只从环境变量 GMAIL_APP_PASSWORD（及 Windows 用户环境变量）读取，不硬编码也不写入记忆文件
"""
import argparse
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
DEFAULT_SENDER = "mileshan13@gmail.com"
DEFAULT_RECIPIENTS_FILE = os.path.join(BASE, "recipients.json")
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


def load_recipients(to_args, recipients_file):
    """解析最终收件人列表：优先命令行 --to；其次环境变量 RECIPIENTS_OVERRIDE；否则读取 recipients.json。"""
    raw = []
    env_override = os.environ.get("RECIPIENTS_OVERRIDE", "").strip()
    if to_args:
        for item in to_args:
            for part in re.split(r"[,;\s]+", item.strip()):
                if part:
                    raw.append(part)
    elif env_override:
        for part in re.split(r"[,;\s]+", env_override):
            if part:
                raw.append(part)
    elif os.path.exists(recipients_file):
        with open(recipients_file, encoding="utf-8") as fh:
            data = json.load(fh)
        for entry in data.get("recipients", []):
            if isinstance(entry, str):
                raw.append(entry.strip())
            elif isinstance(entry, dict) and entry.get("enabled", True):
                em = (entry.get("email") or "").strip()
                if em:
                    raw.append(em)
    else:
        raw.append(DEFAULT_SENDER)

    # 去重并校验格式
    seen = set()
    valid = []
    invalid = []
    for em in raw:
        key = em.lower()
        if key in seen:
            continue
        seen.add(key)
        if EMAIL_RE.match(em):
            valid.append(em)
        else:
            invalid.append(em)
    return valid, invalid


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
    ap.add_argument("--subject", required=True, help="邮件主题")
    ap.add_argument("--plain", default=os.path.join(BASE, "email_today.txt"))
    ap.add_argument("--html", default=os.path.join(BASE, "email_gmail.html"))
    ap.add_argument("--hero", default=os.path.join(BASE, "hero_inline.jpg"))
    ap.add_argument("--chart", default=os.path.join(BASE, "chart_inline.png"))
    ap.add_argument("--attach-png", default=os.path.join(BASE, "newspaper_today.png"))
    ap.add_argument("--attach-html", default=os.path.join(BASE, "briefing_today.html"))
    ap.add_argument("--no-attachments", action="store_true", help="仅发原生 HTML 正文，不附额外附件")
    ap.add_argument("--dry-run", action="store_true", help="仅构建并校验 MIME 报文，不真正发送")
    args = ap.parse_args()

    sender = get_env_with_registry_fallback("GMAIL_ADDRESS") or DEFAULT_SENDER
    app_pwd = get_env_with_registry_fallback("GMAIL_APP_PASSWORD").replace(" ", "")

    recipients, invalid = load_recipients(args.to, args.recipients_file)
    if invalid:
        print(f"WARN: 跳过无效邮箱格式: {', '.join(invalid)}", file=sys.stderr)
    if not recipients:
        print("ERROR: 没有有效的收件人邮箱。请先用 manage_recipients.py add <email> 添加。", file=sys.stderr)
        raise SystemExit(1)

    cid_specs = [
        ("hero_illus", args.hero, "jpeg"),
        ("topic_chart", args.chart, "png"),
    ]
    att_paths = [] if args.no_attachments else [args.attach_png, args.attach_html]
    plain_body, html_body, cid_blobs, att_blobs = load_payload_assets(
        args.plain, args.html, cid_specs, att_paths
    )

    sample_raw = build_mime_message(
        sender, recipients[0], args.subject, plain_body, html_body, cid_blobs, att_blobs
    ).as_bytes()
    print(
        f"MIME ready: {len(sample_raw):,} bytes/msg | From={sender} | "
        f"Recipients={len(recipients)} ({', '.join(recipients)}) | "
        f"CIDs=hero_illus,topic_chart | Attachments={len(att_blobs)}"
    )

    if args.dry_run:
        print("DRY RUN complete (not sent).")
        return

    if not app_pwd:
        print(
            "ERROR: 未检测到环境变量 GMAIL_APP_PASSWORD。\n"
            "请在 PowerShell 运行：\n"
            '  [Environment]::SetEnvironmentVariable("GMAIL_APP_PASSWORD", "你的16位应用专用密码", "User")\n'
            "然后重试。",
            file=sys.stderr,
        )
        raise SystemExit(2)

    sent = []
    failed = []
    smtp, route = open_gmail_smtp(sender, app_pwd)
    try:
        for rcpt in recipients:
            try:
                raw = build_mime_message(
                    sender, rcpt, args.subject, plain_body, html_body, cid_blobs, att_blobs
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
        f"DELIVERY SUMMARY via {route}: {len(sent)}/{len(recipients)} sent"
        + (f", {len(failed)} failed" if failed else "")
        + f" | Subject={args.subject}"
    )
    if not sent:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
