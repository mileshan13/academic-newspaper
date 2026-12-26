# -*- coding: utf-8 -*-
"""学术快报 · 论文原始数据分析图提取引擎（严格学术严谨版 · 严禁重绘或臆造图表）

核心原则（学术严谨零妥协）：
1. 只提取来自论文原文或同名公开预印本 PDF 的真实原始插图（如 Event Study / 趋势图 / 异质性图 / 机制图）；
2. 严禁脚本或大模型自行重绘、合成、臆造任何数据图或示意图；
3. 若论文处于付费墙且无合法公开预印本 PDF，或 PDF 中无符合条件的真实数据分析图，
   则该篇精读保持干净的纯文字排版，绝不强行插图。
4. 对提取出的真实原图仅做「轻度融纸复古风」色彩映射（白底柔和染为旧新闻纸亮底，保留全部原始线条、
   红蓝曲线区分度、坐标刻度与文字，不做任何数据改动或裁切失真）。
"""
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from PIL import Image

try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz  # PyMuPDF legacy alias
    except ImportError:
        fitz = None

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
OA_MAILTO = (os.environ.get("GMAIL_ADDRESS") or "").strip() or "academic-briefing@users.noreply.github.com"

# 轻度融纸复古底色（与 newspaper_gen.py 旧纸色系无缝衔接，同时保证细小坐标轴高对比可读）
BG_LIGHT = (242, 234, 210)

CAPTION_RE = re.compile(
    r"^\s*(?:(?:Figure|Fig\.?)\s*([0-9A-Za-z]+)|图\s*([0-9一二三四五六七八九十]+))\s*[:.：—\-]?\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
TABLE_CAPTION_RE = re.compile(r"^\s*(?:Table\s*\d+|表\s*[0-9一二三四五六七八九十]+)", re.IGNORECASE)
NOTE_PROSE_RE = re.compile(
    r"^\s*(?:Notes?\s*[:.]|Sources?\s*[:.]|注\s*[：:]|资料来源|数据来源|说明\s*[：:])",
    re.IGNORECASE,
)
DATA_CHART_KEYWORDS = re.compile(
    r"(effect|event\s*study|trend|distribut|heterogen|mechanism|result|estimate|impact|"
    r"coeff|dynamic|did|diff|scatter|time\s*series|share|rate|growth|response|impulse|"
    r"趋势|效应|分布|机制|估计|对比|动态|异质|演变|检验|回归|冲击)",
    re.IGNORECASE,
)
BOT_CHALLENGE_RE = re.compile(
    r"(cf-turnstile|challenges\.cloudflare\.com|just a moment|verify you are human|"
    r"g-recaptcha|hcaptcha|captcha-delivery|px-captcha)",
    re.IGNORECASE,
)
JUNK_IMG_RE = re.compile(
    r"(logo|banner|cover|avatar|portrait|headshot|author[_-]?img|icon|badge|orcid|"
    r"crossmark|creativecommons|cc-by|twitter|facebook|linkedin|wechat|weibo|qrcode|"
    r"advert|sponsor|pixel|spacer|blank|placeholder|equation|eqn|inline-formula|"
    r"mathml|table[_-]?\d|sprite|button|arrow|thumbnail_cover)",
    re.IGNORECASE,
)
GRAPHICAL_ABS_RE = re.compile(r"(graphical\s+abstract|图文摘要|视觉摘要)", re.IGNORECASE)


def tone_chart_vintage_paper(im, paper_rgb=BG_LIGHT, ink_rgb=(34, 26, 17)):
    """轻度融纸复古风：纯白底柔和染为旧新闻纸底色，深黑文字/坐标映为旧墨棕，
    同时完整保留原始曲线色彩（红/蓝/绿等）与坐标刻度清晰度，不改动任何数据内容。
    """
    im = im.convert("RGB")
    pr, pg, pb = paper_rgb
    ir, ig, ib = ink_rgb
    lut_r = [int(round(ir + (pr - ir) * (v / 255.0))) for v in range(256)]
    lut_g = [int(round(ig + (pg - ig) * (v / 255.0))) for v in range(256)]
    lut_b = [int(round(ib + (pb - ib) * (v / 255.0))) for v in range(256)]
    return im.point(lut_r + lut_g + lut_b)


def trim_white_margin(im, white_thresh=246, pad=10):
    """裁去 PDF 原始图块裁剪后四周多余纯白边距，保留完整坐标轴与柔和留白。"""
    rgb = im.convert("RGB")
    gray = rgb.convert("L")
    mask = gray.point(lambda p: 255 if p < white_thresh else 0)
    bbox = mask.getbbox()
    if not bbox:
        return rgb
    x0 = max(0, bbox[0] - pad)
    y0 = max(0, bbox[1] - pad)
    x1 = min(rgb.width, bbox[2] + pad)
    y1 = min(rgb.height, bbox[3] + pad)
    if (x1 - x0) < 40 or (y1 - y0) < 30:
        return rgb
    return rgb.crop((x0, y0, x1, y1))


def _ink_ratio(im):
    """估算图块内有效笔墨像素比例，过滤空白框或纯黑误裁块。"""
    small = im.convert("L").resize((120, 80))
    px = list(small.get_flattened_data()) if hasattr(small, "get_flattened_data") else list(small.getdata())
    if not px:
        return 0.0
    ink = sum(1 for v in px if v < 232)
    return ink / len(px)


def _light_canvas_ratio(im):
    """估算图片浅色/白底像素占比，用于区分真实学术数据图表与深色照片/期刊封面。"""
    small = im.convert("L").resize((120, 80))
    px = list(small.get_flattened_data()) if hasattr(small, "get_flattened_data") else list(small.getdata())
    if not px:
        return 0.0
    light = sum(1 for v in px if v >= 208)
    return light / len(px)


class _DOIFigureHTMLParser(HTMLParser):
    """零外部依赖解析 DOI 落地页 HTML 中公开展示的 <figure> / <img> 学术插图与图注。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.figures = []
        self._fig_depth = 0
        self._fig_imgs = []
        self._fig_cap_parts = []
        self._fig_text_parts = []
        self._in_figcaption = 0
        self._in_caption_div = 0
        self._skip_depth = 0

    @staticmethod
    def _pick_img_url(attrs_dict):
        for key in (
            "data-high-res-src",
            "data-original",
            "data-zoom-src",
            "data-full-src",
            "data-src",
            "data-lazy-src",
            "src",
        ):
            val = (attrs_dict.get(key) or "").strip()
            if val and not val.startswith("data:"):
                return val
        srcset = (attrs_dict.get("srcset") or attrs_dict.get("data-srcset") or "").strip()
        if srcset:
            parts = [p.strip().split()[0] for p in srcset.split(",") if p.strip()]
            if parts:
                return parts[-1]
        return ""

    @staticmethod
    def _is_fig_container(tag, attrs_dict):
        if tag == "figure":
            return True
        if tag in ("div", "section"):
            cls = (attrs_dict.get("class") or "").lower()
            if re.search(r"\b(?:fig|figure|c-article-section__figure|article-figure|figure-wrap|graphic-abstract)\b", cls):
                return True
        return False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style", "noscript", "svg"):
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        if self._fig_depth == 0 and self._is_fig_container(t, ad):
            self._fig_depth = 1
            self._fig_imgs = []
            self._fig_cap_parts = []
            self._fig_text_parts = []
            self._in_figcaption = 0
            self._in_caption_div = 0
            return

        if self._fig_depth > 0:
            if t not in ("img", "br", "hr", "input", "meta", "link", "source"):
                self._fig_depth += 1
            if t == "figcaption":
                self._in_figcaption += 1
            elif t in ("div", "p", "span") and re.search(r"caption|fig-title|figure-title", ad.get("class", ""), re.I):
                self._in_caption_div += 1
            elif t == "source":
                # 支持 Springer / Oxford / Wiley 常用的 <figure><picture><source srcset="..."></picture></figure>
                srcset = (ad.get("srcset") or ad.get("data-srcset") or "").strip()
                if srcset:
                    parts = [p.strip().split()[0] for p in srcset.split(",") if p.strip()]
                    if parts:
                        self._fig_imgs.append(
                            {
                                "src": parts[-1],
                                "alt": "",
                                "title": "",
                                "cls": (ad.get("class") or "").strip(),
                            }
                        )
            elif t == "img":
                img_u = self._pick_img_url(ad)
                if img_u:
                    self._fig_imgs.append(
                        {
                            "src": img_u,
                            "alt": (ad.get("alt") or "").strip(),
                            "title": (ad.get("title") or "").strip(),
                            "cls": (ad.get("class") or "").strip(),
                        }
                    )
            return

        # 容器外单独出现的明确标注 Figure / 图N 的 <img>（例如部分中文期刊详情页或 Springer/Atypon 简版）
        if t == "img":
            img_u = self._pick_img_url(ad)
            alt = (ad.get("alt") or "").strip()
            title = (ad.get("title") or "").strip()
            cls = (ad.get("class") or "").strip()
            label_txt = alt or title
            if img_u and label_txt and (CAPTION_RE.match(label_txt) or GRAPHICAL_ABS_RE.search(label_txt)):
                self.figures.append(
                    {
                        "src": img_u,
                        "alt": alt,
                        "title": title,
                        "cls": cls,
                        "caption": label_txt,
                        "in_figure": False,
                    }
                )

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if self._fig_depth > 0:
            if t == "figcaption" and self._in_figcaption > 0:
                self._in_figcaption -= 1
            elif self._in_caption_div > 0 and t in ("div", "p", "span"):
                self._in_caption_div -= 1
            if t not in ("img", "br", "hr", "input", "meta", "link", "source"):
                self._fig_depth -= 1
            if self._fig_depth == 0:
                cap_txt = re.sub(r"\s+", " ", " ".join(self._fig_cap_parts)).strip()
                if not cap_txt:
                    cap_txt = re.sub(r"\s+", " ", " ".join(self._fig_text_parts)).strip()
                for im_info in self._fig_imgs:
                    self.figures.append(
                        {
                            "src": im_info["src"],
                            "alt": im_info["alt"],
                            "title": im_info["title"],
                            "cls": im_info["cls"],
                            "caption": cap_txt or im_info["alt"] or im_info["title"],
                            "in_figure": True,
                        }
                    )

    def handle_data(self, data):
        if self._skip_depth > 0 or self._fig_depth == 0:
            return
        txt = (data or "").strip()
        if not txt:
            return
        if self._in_figcaption > 0 or self._in_caption_div > 0:
            self._fig_cap_parts.append(txt)
        elif len(self._fig_text_parts) < 20:
            self._fig_text_parts.append(txt)


def _fetch_html_page(url, timeout=15, max_bytes=2 * 1024 * 1024):
    """礼貌获取 DOI 落地页 HTML（跟随标准重定向；遇 403 / 反爬人机验证立即放弃，绝不绕过）。"""
    if not url or not str(url).startswith(("http://", "https://")):
        return "", ""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl() or url
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "html" not in ctype and "xml" not in ctype:
                return "", final_url
            raw = resp.read(max_bytes)
            text = raw.decode("utf-8", errors="replace")
            if BOT_CHALLENGE_RE.search(text[:6000]):
                return "", final_url
            return text, final_url
    except Exception:
        return "", ""


def _download_image_bytes(img_url, referer="", timeout=14, max_bytes=6 * 1024 * 1024):
    if not img_url or not str(img_url).startswith(("http://", "https://")):
        return None
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "image/avif,image/webp,image/png,image/jpeg,*/*;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(img_url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "svg" in ctype or "html" in ctype:
                return None
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes or len(data) < 1200:
                return None
            return data
    except Exception:
        return None


def parse_doi_page_figure_candidates(page_html, base_url):
    """从 DOI 落地页 HTML 解析并排序公开学术数据分析图候选（严格排除 Logo/封面/表格/公式）。"""
    if not page_html:
        return []
    parser = _DOIFigureHTMLParser()
    try:
        parser.feed(page_html)
    except Exception:
        return []

    scored = []
    seen_urls = set()
    for item in parser.figures:
        raw_src = (item.get("src") or "").strip()
        if not raw_src:
            continue
        low_src = raw_src.lower()
        if low_src.endswith((".svg", ".gif", ".ico")):
            continue
        full_url = urllib.parse.urljoin(base_url, raw_src)
        if not full_url.startswith(("http://", "https://")) or full_url in seen_urls:
            continue

        cap = re.sub(r"\s+", " ", (item.get("caption") or "").strip())
        alt = (item.get("alt") or "").strip()
        cls = (item.get("cls") or "").strip()
        meta_blob = f"{full_url} {alt} {cls}"

        if JUNK_IMG_RE.search(meta_blob):
            continue
        if cap and TABLE_CAPTION_RE.match(cap):
            continue

        m_cap = CAPTION_RE.match(cap) or CAPTION_RE.match(alt)
        is_ga = bool(GRAPHICAL_ABS_RE.search(cap) or GRAPHICAL_ABS_RE.search(alt))
        if not m_cap and not is_ga:
            continue

        seen_urls.add(full_url)
        fig_id = ""
        cap_rest = cap
        if m_cap:
            fig_id = (m_cap.group(1) or m_cap.group(2) or "").strip()
            cap_rest = re.sub(r"\s+", " ", (m_cap.group(3) or "").strip())

        score = 12.0 if m_cap else 6.0
        if item.get("in_figure"):
            score += 3.0
        if DATA_CHART_KEYWORDS.search(cap_rest or cap):
            score += 8.0
        if fig_id in ("1", "2", "一", "二"):
            score += 4.0
        elif fig_id in ("3", "三"):
            score += 2.0
        if "full" in low_src or "high" in low_src or "lw685" in low_src or "large" in low_src:
            score += 2.0

        scored.append((score, full_url, fig_id, cap_rest, is_ga))

    scored.sort(key=lambda x: x[0], reverse=True)
    return scored


def extract_best_figure_from_doi_page(article_url, out_path, timeout=15, max_width=760, allow_page_pdf=True):
    """从 DOI 期刊原文落地页提取论文真实数据分析原图并做轻度融纸保存：
    1) 优先解析落地页 HTML 中公开展示的 <figure> / <picture> 高清原图（严格过滤封面/Logo/表格/暗底图）；
    2) 若页面 HTML 未内嵌图片，自动检查页面 <meta name="citation_pdf_url"> 等官方全文 PDF 直链并用 PyMuPDF 提取矢量原图。
    """
    page_html, final_url = _fetch_html_page(article_url, timeout=timeout)
    if not page_html:
        return None, ""

    base_u = final_url or article_url
    candidates = parse_doi_page_figure_candidates(page_html, base_u)
    for _, img_url, fig_id, cap_rest, is_ga in candidates[:4]:
        img_bytes = _download_image_bytes(img_url, referer=base_u, timeout=14)
        if not img_bytes:
            continue
        try:
            im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        except Exception:
            continue

        if im.width < 260 or im.height < 140:
            continue
        aspect = im.width / max(im.height, 1.0)
        if aspect < 0.72 or aspect > 3.6:
            continue

        im = trim_white_margin(im, white_thresh=246, pad=10)
        ratio = _ink_ratio(im)
        light_ratio = _light_canvas_ratio(im)
        if ratio < 0.015 or ratio > 0.78 or light_ratio < 0.32:
            continue

        if im.width > max_width:
            nh = max(1, int(round(im.height * (max_width / im.width))))
            im = im.resize((max_width, nh), Image.Resampling.LANCZOS)

        im = tone_chart_vintage_paper(im, paper_rgb=BG_LIGHT)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        if out_path.lower().endswith((".jpg", ".jpeg")):
            im.save(out_path, format="JPEG", quality=86, optimize=True)
        else:
            im.save(out_path, format="PNG", optimize=True)

        short_desc = (cap_rest or "")[:44].rstrip(" .,;:")
        if fig_id:
            is_cn = bool(re.search(r"[\u4e00-\u9fff]", short_desc)) or fig_id in "一二三四五六七八九十"
            lbl = f"图 {fig_id}" if is_cn else f"Fig. {fig_id}"
            caption = f"原图摘自 DOI 原文页 {lbl}" + (f"：{short_desc}" if short_desc else "")
        elif is_ga:
            caption = "原图摘自 DOI 原文页图文摘要"
        else:
            caption = f"原图摘自 DOI 原文页：{short_desc}" if short_desc else "原图摘自 DOI 原文页"
        return out_path, caption

    if allow_page_pdf:
        page_pdf_url = extract_pdf_url_from_doi_html(page_html, base_u)
        if page_pdf_url:
            saved, cap = extract_best_figure_from_pdf_url(
                page_pdf_url, out_path, timeout=timeout, source_prefix="DOI 全文 PDF"
            )
            if saved:
                return saved, cap

    return None, ""


def _download_pdf_bytes(pdf_url, timeout=18, max_bytes=24 * 1024 * 1024):
    if not pdf_url or not str(pdf_url).startswith(("http://", "https://")):
        return None
    req = urllib.request.Request(
        pdf_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/pdf,application/octet-stream;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                return None
            if data[:4] == b"%PDF" or "pdf" in ctype:
                return data
    except Exception:
        return None
    return None


def _norm_title_tokens(title):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", (title or "").lower()).strip()


def _extract_first_surname(authors_str):
    s = (authors_str or "").strip()
    if not s:
        return ""
    first = re.split(r"[·,;，、]+", s)[0].strip()
    if not first:
        return ""
    if re.search(r"[\u4e00-\u9fff]", first):
        return first
    parts = [p for p in re.split(r"\s+", first) if p]
    return parts[-1].lower() if parts else ""


def _http_get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _pick_pdf_from_openalex_work(work):
    if not isinstance(work, dict):
        return ""
    cands = []
    best_oa = work.get("best_oa_location") or {}
    prim = work.get("primary_location") or {}
    if best_oa.get("pdf_url"):
        cands.append(best_oa["pdf_url"])
    if prim.get("pdf_url"):
        cands.append(prim["pdf_url"])
    for loc in work.get("locations") or []:
        if isinstance(loc, dict) and loc.get("pdf_url"):
            cands.append(loc["pdf_url"])
    oa = work.get("open_access") or {}
    oa_u = str(oa.get("oa_url") or "").strip()
    if oa_u.lower().endswith(".pdf"):
        cands.append(oa_u)
    for u in cands:
        u_s = str(u or "").strip()
        if u_s.startswith(("http://", "https://")):
            return u_s
    return ""


def extract_doi_from_lead(lead):
    """从 lead 的 doi 或 url 字段提取规范 DOI（如 10.1257/aer.20250001）。"""
    for raw in (lead.get("doi"), lead.get("url")):
        s = (raw or "").strip()
        if not s:
            continue
        m = re.search(r"(10\.\d{4,9}/[^\s\"'<>]+)", s)
        if m:
            return m.group(1).rstrip(".,;)")
    return ""


def extract_pdf_url_from_doi_html(page_html, base_url):
    """从 DOI 期刊原文落地页 HTML 提取官方全文 PDF 链接（优先 HighWire citation_pdf_url）。"""
    if not page_html:
        return ""
    patterns = (
        r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']citation_pdf_url["\']',
        r'<link[^>]+type=["\']application/pdf["\'][^>]+href=["\']([^"\']+)["\']',
        r'<a[^>]+href=["\']([^"\']*(?:/content/pdf/|/article-pdf/|/doi/pdf/|\.pdf(?:\?[^"\']*)?))["\']',
    )
    for pat in patterns:
        m = re.search(pat, page_html, re.I)
        if m:
            href = m.group(1).strip()
            if href and not href.startswith("javascript:"):
                full = urllib.parse.urljoin(base_url, href)
                if full.startswith(("http://", "https://")):
                    return full
    return ""


def resolve_doi_pdf_urls(doi, timeout=14):
    """通过公开 DOI 注册元数据接口（OpenAlex DOI 接口 + Crossref API）检索该精确 DOI 关联的全文 PDF 链接。"""
    if not doi:
        return []
    urls = []
    seen = set()

    def _add(u):
        u_s = str(u or "").strip()
        if u_s.startswith(("http://", "https://")) and u_s not in seen:
            seen.add(u_s)
            urls.append(u_s)

    # 1) OpenAlex 精确 DOI 查询
    try:
        oa_url = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi, safe='/')}?mailto={OA_MAILTO}"
        w = _http_get_json(oa_url, timeout=timeout)
        p = _pick_pdf_from_openalex_work(w)
        if p:
            _add(p)
    except Exception:
        pass

    # 2) Crossref 官方公开 DOI 元数据接口（link 数组中常含 application/pdf 全文链接）
    try:
        cr_url = f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='/')}"
        cr = _http_get_json(cr_url, timeout=timeout)
        msg = cr.get("message") or {}
        for lk in msg.get("link") or []:
            if not isinstance(lk, dict):
                continue
            ctype = str(lk.get("content-type") or "").lower()
            lu = str(lk.get("URL") or "").strip()
            if "pdf" in ctype or lu.lower().endswith(".pdf"):
                _add(lu)
    except Exception:
        pass

    return urls


def find_oa_preprint_pdf_url(lead, timeout=15):
    """当精选论文正刊处于付费墙无公开 PDF 时，严格按「精确标题 + 作者姓氏」在 OpenAlex
    查找同一篇论文的合法开源预印本/工作论文 PDF（绝不误配其他论文）。
    """
    raw_title = (lead.get("title_en") or lead.get("title_zh") or lead.get("title") or "").strip()
    norm_target = _norm_title_tokens(raw_title)
    if not norm_target or len(norm_target) < 12:
        return ""
    surname = _extract_first_surname(lead.get("authors") or lead.get("author") or "")

    params = urllib.parse.urlencode(
        {
            "search": raw_title[:160],
            "filter": "has_fulltext:true",
            "per-page": "5",
            "mailto": OA_MAILTO,
        }
    )
    url = f"https://api.openalex.org/works?{params}"
    try:
        data = _http_get_json(url, timeout=timeout)
    except Exception:
        return ""

    for w in data.get("results") or []:
        w_title = _norm_title_tokens(w.get("title") or w.get("display_name") or "")
        if not w_title or w_title != norm_target:
            continue
        if surname:
            au_names = " ".join(
                ((au.get("author") or {}).get("display_name") or "").lower()
                for au in (w.get("authorships") or [])
            )
            if surname.lower() not in au_names:
                continue
        pdf_u = _pick_pdf_from_openalex_work(w)
        if pdf_u:
            return pdf_u
    return ""


def _rect_union(rects):
    x0 = min(r.x0 for r in rects)
    y0 = min(r.y0 for r in rects)
    x1 = max(r.x1 for r in rects)
    y1 = max(r.y1 for r in rects)
    return fitz.Rect(x0, y0, x1, y1)


def _collect_page_graphic_rects(page):
    """收集页面上全部有效位图区域与矢量绘图簇区域（覆盖 Stata/R/LaTeX/matplotlib 矢量数据图）。"""
    pw, ph = page.rect.width, page.rect.height
    rects = []

    try:
        for info in page.get_image_info(xrefs=False):
            r = fitz.Rect(info["bbox"])
            if r.width >= pw * 0.12 and r.height >= ph * 0.06:
                rects.append(r)
    except Exception:
        pass

    try:
        clusters = page.cluster_drawings(x_tolerance=14, y_tolerance=14)
        for c in clusters:
            r = fitz.Rect(c)
            if r.width >= pw * 0.16 and r.height >= ph * 0.08:
                if r.width > pw * 0.96 and r.height > ph * 0.90:
                    continue
                rects.append(r)
    except Exception:
        pass

    merged = []
    for r in sorted(rects, key=lambda a: (a.y0, a.x0)):
        placed = False
        for idx, m in enumerate(merged):
            expanded = fitz.Rect(m.x0 - 26, m.y0 - 22, m.x1 + 26, m.y1 + 22)
            if expanded.intersects(r):
                merged[idx] = _rect_union([m, r])
                placed = True
                break
        if not placed:
            merged.append(r)
    return merged


def extract_best_figure_from_pdf_bytes(pdf_bytes, out_path, max_pages=36, max_width=760, source_prefix="原文"):
    """从论文真实 PDF 字节流中提取 1 张最具代表性的原始数据分析图并轻度融纸保存。
    若 PDF 无符合条件的真实插图，返回 (None, "")，绝不自行绘图替代。
    """
    if fitz is None or not pdf_bytes:
        return None, ""

    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return None, ""

    candidates = []
    try:
        page_limit = min(len(doc), max_pages)
        for pno in range(page_limit):
            page = doc[pno]
            pw, ph = page.rect.width, page.rect.height
            if pw <= 0 or ph <= 0:
                continue

            g_rects = _collect_page_graphic_rects(page)
            if not g_rects:
                continue

            cap_blocks = []
            other_text_blocks = []
            try:
                blocks = page.get_text("blocks")
            except Exception:
                blocks = []
            for blk in blocks:
                if len(blk) < 5:
                    continue
                bx0, by0, bx1, by1, btxt = blk[0], blk[1], blk[2], blk[3], (blk[4] or "").strip()
                if not btxt:
                    continue
                brect = fitz.Rect(bx0, by0, bx1, by1)
                if TABLE_CAPTION_RE.match(btxt):
                    other_text_blocks.append((brect, btxt, True))
                    continue
                m = CAPTION_RE.match(btxt)
                if m:
                    fig_id = (m.group(1) or m.group(2) or "").strip()
                    rest = re.sub(r"\s+", " ", (m.group(3) or "").strip())
                    cap_blocks.append((brect, fig_id, rest))
                else:
                    clean_b = re.sub(r"\s+", " ", btxt)
                    is_prose = bool(NOTE_PROSE_RE.match(clean_b) or len(clean_b) >= 115)
                    other_text_blocks.append((brect, clean_b, is_prose))

            for cap_rect, fig_id, cap_rest in cap_blocks:
                near = []
                for gr in g_rects:
                    above_gap = cap_rect.y0 - gr.y1
                    below_gap = gr.y0 - cap_rect.y1
                    if -16 <= above_gap <= ph * 0.18:
                        near.append((gr, abs(above_gap)))
                    elif -16 <= below_gap <= ph * 0.18:
                        near.append((gr, abs(below_gap)))
                if not near:
                    continue

                chart_rect = _rect_union([x[0] for x in near])
                # 吸收紧邻坐标轴外侧的短轴标题/子图标题（避免裁断 X 轴说明），同时避开图注、Notes 与正文段落
                ext_rect = fitz.Rect(chart_rect)
                for tr, _, is_prose in other_text_blocks:
                    if is_prose:
                        continue
                    horiz_overlap = min(tr.x1, chart_rect.x1 + pw * 0.06) - max(tr.x0, chart_rect.x0 - pw * 0.06)
                    if horiz_overlap <= 0:
                        continue
                    if (
                        (chart_rect.y0 - ph * 0.055 <= tr.y0 and tr.y1 <= chart_rect.y1 + ph * 0.055)
                        and not tr.intersects(cap_rect)
                    ):
                        ext_rect = _rect_union([ext_rect, tr])

                pad_x = pw * 0.035
                pad_y = ph * 0.018
                crop = fitz.Rect(
                    max(12, ext_rect.x0 - pad_x),
                    max(18, ext_rect.y0 - pad_y),
                    min(pw - 12, ext_rect.x1 + pad_x),
                    min(ph - 18, ext_rect.y1 + pad_y),
                )
                # 严格避开图注本身与紧邻的 Notes / 正文段落
                if crop.y1 > cap_rect.y0 and chart_rect.y1 <= cap_rect.y0 + 10:
                    crop.y1 = max(crop.y0 + 40, cap_rect.y0 - 3)
                elif crop.y0 < cap_rect.y1 and chart_rect.y0 >= cap_rect.y1 - 10:
                    crop.y0 = min(crop.y1 - 40, cap_rect.y1 + 3)

                for tr, _, is_prose in other_text_blocks:
                    if not is_prose:
                        continue
                    if tr.y0 >= chart_rect.y1 - 4 and crop.y1 > tr.y0 - 2:
                        crop.y1 = max(crop.y0 + 40, tr.y0 - 3)
                    elif tr.y1 <= chart_rect.y0 + 4 and crop.y0 < tr.y1 + 2:
                        crop.y0 = min(crop.y1 - 40, tr.y1 + 3)

                cw, ch = crop.width, crop.height
                if cw < pw * 0.28 or ch < ph * 0.11 or ch > ph * 0.72:
                    continue
                aspect = cw / max(ch, 1.0)
                if aspect < 0.75 or aspect > 3.6:
                    continue

                score = 10.0
                if DATA_CHART_KEYWORDS.search(cap_rest):
                    score += 8.0
                if fig_id in ("1", "2", "一", "二"):
                    score += 4.0
                elif fig_id in ("3", "三"):
                    score += 2.0
                if 1.2 <= aspect <= 2.4:
                    score += 3.0
                if pno == 0:
                    score -= 3.0

                candidates.append((score, pno, crop, fig_id, cap_rest))

        if not candidates:
            return None, ""

        candidates.sort(key=lambda x: x[0], reverse=True)
        for _, pno, crop, fig_id, cap_rest in candidates[:5]:
            page = doc[pno]
            pix = page.get_pixmap(clip=crop, matrix=fitz.Matrix(2.0, 2.0), alpha=False)
            im = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
            im = trim_white_margin(im, white_thresh=246, pad=12)
            ratio = _ink_ratio(im)
            if ratio < 0.015 or ratio > 0.75:
                continue
            if im.width > max_width:
                nh = max(1, int(round(im.height * (max_width / im.width))))
                im = im.resize((max_width, nh), Image.Resampling.LANCZOS)

            im = tone_chart_vintage_paper(im, paper_rgb=BG_LIGHT)
            os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
            if out_path.lower().endswith((".jpg", ".jpeg")):
                im.save(out_path, format="JPEG", quality=86, optimize=True)
            else:
                im.save(out_path, format="PNG", optimize=True)

            short_desc = cap_rest[:44].rstrip(" .,;:")
            if fig_id:
                is_cn = bool(re.search(r"[\u4e00-\u9fff]", cap_rest)) or fig_id in "一二三四五六七八九十"
                lbl = f"图 {fig_id}" if is_cn else f"Fig. {fig_id}"
                caption = f"原图摘自{source_prefix} {lbl}" + (f"：{short_desc}" if short_desc else "")
            else:
                caption = f"{source_prefix}原图：{short_desc}" if short_desc else f"{source_prefix}原始数据分析图"
            return out_path, caption
    finally:
        doc.close()

    return None, ""


def extract_best_figure_from_pdf_url(pdf_url, out_path, timeout=18, source_prefix="原文"):
    """下载公开 PDF 并提取最具代表性的论文原始数据分析图。"""
    pdf_bytes = _download_pdf_bytes(pdf_url, timeout=timeout)
    if not pdf_bytes:
        return None, ""
    return extract_best_figure_from_pdf_bytes(pdf_bytes, out_path, source_prefix=source_prefix)


def prepare_lead_figure(lead, idx, out_dir, fetch_pdf=True, allow_preprint_lookup=True):
    """严格学术版配图提取（以 DOI 原文全文为核心，只摘原文真图，严禁重绘或臆造）：
    1) 本地 PDF 或论文自带官方全文 PDF（OpenAlex / arXiv / NBER / 中文顶刊）；
    2) 论文 DOI 原文落地页（`https://doi.org/{doi}` 或原文 `url`）：优先提取页面 `<figure>/<picture>` 高清原图，
       同时识别页面 `<meta name="citation_pdf_url">` 全文 PDF 并用 PyMuPDF 提取矢量原图；
    3) 精确 DOI 注册接口检索（OpenAlex DOI 接口 + Crossref DOI API）发现的官方/开源全文 PDF；
    4) OpenAlex 精确标题 + 作者姓氏匹配的同篇公开预印本 PDF。
    全部合法公开途径均无真实原图时返回 (None, "", "")，保持干净纯文字精读。
    """
    out_path = os.path.join(out_dir, f"lead_fig_{idx}.jpg")
    tried_pdfs = set()

    # 1) 若已预先指定真实存在的原图路径（如人工校验提供或已提前提取）
    existing = (lead.get("figure_path") or "").strip()
    if existing:
        abs_ex = existing if os.path.isabs(existing) else os.path.join(out_dir, existing)
        if os.path.exists(abs_ex):
            return (
                abs_ex,
                lead.get("figure_source") or "pdf_extract",
                lead.get("figure_caption") or "论文原始数据分析图",
            )

    # 2) 本地 PDF 路径提取（测试或本地归档场景）
    pdf_path = (lead.get("pdf_path") or "").strip()
    if pdf_path and os.path.exists(pdf_path):
        try:
            with open(pdf_path, "rb") as fh:
                saved, cap = extract_best_figure_from_pdf_bytes(fh.read(), out_path, source_prefix="原文")
            if saved:
                return saved, "pdf_extract", cap
        except Exception as exc:
            print(f"[WARN] 本地 PDF 原图提取失败 (lead {idx}): {exc}", file=sys.stderr)

    # 3) 直接从论文自带的全文 PDF URL 提取
    pdf_url = (lead.get("pdf_url") or "").strip()
    if fetch_pdf and pdf_url:
        tried_pdfs.add(pdf_url)
        saved, cap = extract_best_figure_from_pdf_url(pdf_url, out_path, source_prefix="原文")
        if saved:
            return saved, "pdf_extract", cap

    # 4) 访问 DOI 期刊原文落地页（提取页面公开 <figure>/<picture> 原图，或通过页面 citation_pdf_url 抓全文 PDF 原图）
    doi = extract_doi_from_lead(lead)
    article_url = (lead.get("url") or "").strip() or (f"https://doi.org/{doi}" if doi else "")
    if fetch_pdf and article_url:
        saved, cap = extract_best_figure_from_doi_page(article_url, out_path, allow_page_pdf=True)
        if saved:
            return saved, "doi_page", cap

    # 5) 通过精确 DOI 查询 OpenAlex / Crossref 公开注册元数据中的全文 PDF 链接
    if fetch_pdf and doi:
        for doi_pdf in resolve_doi_pdf_urls(doi):
            if doi_pdf in tried_pdfs:
                continue
            tried_pdfs.add(doi_pdf)
            saved, cap = extract_best_figure_from_pdf_url(doi_pdf, out_path, source_prefix="DOI 全文")
            if saved:
                return saved, "doi_page", cap

    # 6) 按精确标题+作者姓氏查同篇论文的 OpenAlex 公开预印本 PDF
    if fetch_pdf and allow_preprint_lookup:
        preprint_pdf = find_oa_preprint_pdf_url(lead)
        if preprint_pdf and preprint_pdf not in tried_pdfs:
            saved, cap = extract_best_figure_from_pdf_url(preprint_pdf, out_path, source_prefix="公开预印本")
            if saved:
                return saved, "preprint_extract", cap

    # 严格学术严谨：无真实可提取原图时返回空，绝不重绘或合成假图
    return None, "", ""


def ensure_lead_figures(C, base_dir, fetch_pdf=True, allow_preprint_lookup=True):
    """为当期 leads（最多 3 篇）尝试提取真实论文原图；无公开原图的篇目保持纯文字不强行配图。"""
    results = []
    for idx, ld in enumerate(C.get("leads") or [], 1):
        try:
            abs_path, src_kind, caption = prepare_lead_figure(
                ld, idx, base_dir, fetch_pdf=fetch_pdf, allow_preprint_lookup=allow_preprint_lookup
            )
            if abs_path:
                rel_path = os.path.relpath(abs_path, base_dir).replace("\\", "/")
                ld["figure_path"] = rel_path
                ld["figure_source"] = src_kind
                ld["figure_caption"] = caption
                results.append((idx, abs_path, src_kind, caption))
            else:
                ld.pop("figure_path", None)
                ld.pop("figure_source", None)
                ld.pop("figure_caption", None)
        except Exception as exc:
            print(f"[WARN] 提取精读论文原图失败 (lead {idx}): {exc}", file=sys.stderr)
    return results
