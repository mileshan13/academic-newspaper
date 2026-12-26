# -*- coding: utf-8 -*-
"""复古中文报纸（老报纸摄影质感）+ 交互 HTML 版 + 精排纯文本邮件生成器 —— 每日学术快讯 v4
一源三出：读取同目录 newspaper_content.json
  1. newspaper_today.png  —— 老报纸头版摄影质感图（横排三栏 · 文武线 · 复古铜版数据图 · 朱红印章 · 零截断）
  2. briefing_today.html  —— 复古报纸风格可交互全量版（学科筛选 · 搜索 · 原文直达链接 · 零外部依赖）
  3. email_today.txt      —— 邮件正文精排纯文本（含完整双语书目、4 维精读、一句话核心发现与可点击 URL）
自动确保 PNG + HTML 附件总大小 <= 520 KB（留足余量低于 Gmail 548 KB 附件上限）。
"""
import base64
import html
import io
import json
import os
import random

from PIL import Image, ImageDraw, ImageFont, ImageOps

import paper_figures

FONT_SEARCH_DIRS = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts"),
    "C:/Windows/Fonts",
    "/usr/share/fonts",
    "/usr/local/share/fonts",
]
_FONT_PATH_CACHE = {}


def _find_font_file(filename):
    key = filename.lower()
    if key in _FONT_PATH_CACHE:
        return _FONT_PATH_CACHE[key]
    for base_dir in FONT_SEARCH_DIRS:
        if not os.path.isdir(base_dir):
            continue
        direct = os.path.join(base_dir, filename)
        if os.path.exists(direct):
            _FONT_PATH_CACHE[key] = direct
            return direct
        for root, _, files in os.walk(base_dir):
            for fn in files:
                if fn.lower() == key:
                    full = os.path.join(root, fn)
                    _FONT_PATH_CACHE[key] = full
                    return full
    _FONT_PATH_CACHE[key] = None
    return None


def load_font(candidates, size):
    if isinstance(candidates, str):
        candidates = [candidates]
    for entry in candidates:
        if isinstance(entry, tuple):
            name, idx = entry
        else:
            name, idx = entry, 0
        path = _find_font_file(name)
        if path:
            try:
                return ImageFont.truetype(path, size, index=idx)
            except Exception:
                try:
                    return ImageFont.truetype(path, size)
                except Exception:
                    continue
    return ImageFont.load_default()


# Windows 优先经典中文书报字体；Ubuntu GitHub Actions 自动无缝匹配 AR PL UKai / Noto Serif CJK / Noto Sans CJK
FONT_XINGKAI = ["STXINGKA.TTF", "STKAITI.TTF", "simkai.ttf", "ukai.ttc", "NotoSerifCJK-Bold.ttc", "NotoSerifCJKsc-Bold.otf"]
FONT_KAITI   = ["STKAITI.TTF", "simkai.ttf", "ukai.ttc", "NotoSerifCJK-Regular.ttc", "NotoSerifCJKsc-Regular.otf"]
FONT_SONG    = ["STSONG.TTF", "simsun.ttc", "NotoSerifCJK-Regular.ttc", "NotoSerifCJKsc-Regular.otf", "uming.ttc"]
FONT_HEI     = ["simhei.ttf", "msyhbd.ttc", "NotoSansCJK-Bold.ttc", "NotoSansCJKsc-Bold.otf", "NotoSerifCJK-Bold.ttc"]
FONT_ZHONG   = ["STZHONGS.TTF", "simhei.ttf", "NotoSerifCJK-Bold.ttc", "NotoSerifCJKsc-Bold.otf", "NotoSansCJK-Bold.ttc"]
FONT_FANG    = ["STFANGSO.TTF", "simfang.ttf", "uming.ttc", "NotoSerifCJK-Regular.ttc", "NotoSerifCJKsc-Regular.otf"]
FONT_SERIF   = ["georgia.ttf", "times.ttf", "DejaVuSerif.ttf", "LiberationSerif-Regular.ttf", "NotoSerifCJK-Regular.ttc"]
FONT_SERIF_B = ["georgiab.ttf", "timesbd.ttf", "DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf", "NotoSerifCJK-Bold.ttc"]


def F(family, size):
    return load_font(family, size)


# ---- 老报纸配色（暖旧纸 + 旧墨棕 + 朱红印泥）----
BG      = (234, 224, 192)   # 泛黄旧纸米黄
BG_BOX  = (227, 215, 180)   # 浅压印底色
INK     = (40, 31, 20)      # 旧墨深棕黑
INK_MID = (76, 63, 44)      # 中墨（次级正文）
GRAY    = (114, 98, 72)     # 浅墨（作者/说明）
RED     = (162, 46, 36)     # 朱红印泥（栏目/印章/重点高亮）
LINE    = (72, 59, 41)      # 栏线深棕
LINE_LT = (165, 149, 118)   # 淡分隔线

CAT_LABELS = {
    "econ_fin": "英文·经济金融",
    "mgmt": "英文·管理学",
    "cn_top": "中文·经管顶刊",
    "working_papers": "工作论文 NBER/SSRN",
}


def measure_text(draw, text, font):
    bb = draw.textbbox((0, 0), text, font=font)
    return bb[2] - bb[0], bb[3] - bb[1]


NO_LINE_START = set("。，、；：！？）》】」』·,.;:!?)]%％")


def wrap_text(draw, text, font, max_w):
    """按像素宽度精准换行（中英文混排友好 + 中文避头点，绝不出现行首孤立句号）。"""
    if not text:
        return []
    lines = []
    for para in text.split("\n"):
        if not para:
            lines.append("")
            continue
        cur = ""
        i = 0
        n = len(para)
        while i < n:
            ch = para[i]
            if ch.isascii() and (ch.isalnum() or ch in "-'/.:"):
                j = i + 1
                while j < n and para[j].isascii() and (para[j].isalnum() or para[j] in "-'/.:"):
                    j += 1
                token = para[i:j]
                i = j
            else:
                token = ch
                i += 1
            cand = cur + token
            w = draw.textbbox((0, 0), cand, font=font)[2]
            if w <= max_w:
                cur = cand
            elif len(token) == 1 and token in NO_LINE_START and cur:
                # 避头点：标点跟在上一行尾，允许极微小的标点悬挂
                cur = cand
            else:
                if cur:
                    lines.append(cur.rstrip())
                    token = token.lstrip()
                    if draw.textbbox((0, 0), token, font=font)[2] <= max_w:
                        cur = token
                    else:
                        cur = ""
                        for c in token:
                            if draw.textbbox((0, 0), cur + c, font=font)[2] > max_w and cur:
                                lines.append(cur)
                                cur = c
                            else:
                                cur += c
                else:
                    cur = ""
                    for c in token:
                        if draw.textbbox((0, 0), cur + c, font=font)[2] > max_w and cur:
                            lines.append(cur)
                            cur = c
                        else:
                            cur += c
        if cur:
            lines.append(cur.rstrip())
    return lines


def apply_paper_texture(img, seed_str):
    """老报纸宣纸/新闻纸纤维质感（横向细纤维 + 边缘轻微做旧暗角，兼顾摄影质感与 PNG 高压缩率）。"""
    w, h = img.size
    seed = sum((idx + 1) * ord(ch) for idx, ch in enumerate(seed_str)) + 20261206
    rnd = random.Random(seed)
    d = ImageDraw.Draw(img)
    # 柔和横向纸纹（模拟新闻纸压延纤维，PNG 压缩友好且视觉更像真旧报）
    for _ in range(950):
        x = rnd.randint(0, w - 1)
        y = rnd.randint(0, h - 1)
        ln = rnd.randint(18, 95)
        shade = rnd.choice([(226, 215, 182), (229, 219, 186), (239, 230, 199)])
        d.line([(x, y), (min(w - 1, x + ln), y)], fill=shade, width=1)
    # 轻微左右边缘岁月压痕
    for x in range(0, 34):
        alpha = (34 - x) / 34.0
        dv = int(14 * alpha)
        c = (max(0, BG[0] - dv), max(0, BG[1] - dv), max(0, BG[2] - dv))
        d.line([(x, 0), (x, h - 1)], fill=c, width=1)
        d.line([(w - 1 - x, 0), (w - 1 - x, h - 1)], fill=c, width=1)


def fit_cover(im, target_w, target_h):
    """等比裁切铺满目标矩形，绝不变形拉伸。"""
    src_w, src_h = im.size
    scale = max(target_w / src_w, target_h / src_h)
    nw, nh = max(1, int(round(src_w * scale))), max(1, int(round(src_h * scale)))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    left = (nw - target_w) // 2
    top = (nh - target_h) // 2
    return im.crop((left, top, left + target_w, top + target_h))


def tone_vintage_print(im, preserve_red=True):
    """将 AI 插画柔和融纸：亮部贴合旧纸底色 BG，保留深棕墨线与可选朱红点缀。"""
    im = im.convert("RGB")
    w, h = im.size
    px = im.load()
    br, bg, bb = BG
    ir, ig, ib = INK
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            # 检测明显的朱红/铁锈红强调色并温和保留
            if preserve_red and (r - g > 38) and (r - b > 42) and r > 110:
                nr = int(r * 0.75 + RED[0] * 0.25)
                ng = int(g * 0.65 + RED[1] * 0.35)
                nb = int(b * 0.65 + RED[2] * 0.35)
                px[x, y] = (min(255, nr), min(255, ng), min(255, nb))
            else:
                lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
                # 微增对比，强化版画刀刻感
                lum = max(0.0, min(1.0, (lum - 0.5) * 1.16 + 0.5))
                nr = int(ir + (br - ir) * lum)
                ng = int(ig + (bg - ig) * lum)
                nb = int(ib + (bb - ib) * lum)
                px[x, y] = (nr, ng, nb)
    return im


def draw_copperplate_fallback(canvas, draw, x0, y0, x1, y1, caption="", kind="hero"):
    """当 AI 插画暂缺（如配额受限）时，绘制精致的复古铜版刻画意象图（天平·齿轮·曲线·星网）。"""
    import math
    w = x1 - x0
    h = y1 - y0
    draw.rectangle([x0, y0, x1, y1], fill=BG_BOX, outline=LINE, width=2)
    draw.rectangle([x0 + 5, y0 + 5, x1 - 5, y1 - 5], outline=LINE_LT, width=1)

    # 铜版纸底细密横向刻线（天空/背景影线）
    for yy in range(y0 + 12, y1 - 12, 7):
        draw.line([(x0 + 10, yy), (x1 - 10, yy)], fill=(218, 206, 172), width=1)

    cx = (x0 + x1) // 2
    cy = (y0 + y1) // 2

    if kind == "hero":
        # 1. 背景古典罗盘刻度圆环
        r_big = min(w, h) // 2 - 26
        draw.ellipse([cx - r_big, cy - r_big, cx + r_big, cy + r_big], outline=LINE_LT, width=2)
        draw.ellipse([cx - r_big + 10, cy - r_big + 10, cx + r_big - 10, cy + r_big - 10], outline=LINE_LT, width=1)
        for deg in range(0, 360, 15):
            rad = math.radians(deg)
            r0 = r_big - (10 if deg % 45 == 0 else 5)
            draw.line([
                (cx + int(r0 * math.cos(rad)), cy + int(r0 * math.sin(rad))),
                (cx + int(r_big * math.cos(rad)), cy + int(r_big * math.sin(rad))),
            ], fill=LINE, width=(2 if deg % 45 == 0 else 1))

        # 2. 左侧：宏观曲线网格与上升曲线（朱红主线）
        gx0, gy0, gx1, gy1 = x0 + 28, y0 + 48, cx - 22, y1 - 44
        for t in range(4):
            gy = gy0 + int((gy1 - gy0) * t / 3)
            draw.line([(gx0, gy), (gx1, gy)], fill=LINE_LT, width=1)
        draw.line([(gx0, gy0), (gx0, gy1), (gx1, gy1)], fill=LINE, width=2)
        pts = [
            (gx0 + 6, gy1 - 18),
            (gx0 + int((gx1 - gx0) * 0.28), gy1 - 36),
            (gx0 + int((gx1 - gx0) * 0.52), gy1 - 28),
            (gx0 + int((gx1 - gx0) * 0.76), gy0 + 42),
            (gx1 - 8, gy0 + 16),
        ]
        for i in range(len(pts) - 1):
            draw.line([pts[i], pts[i + 1]], fill=RED, width=3)
        for px_i, py_i in pts:
            draw.ellipse([px_i - 4, py_i - 4, px_i + 4, py_i + 4], fill=BG, outline=RED, width=2)

        # 3. 中央：经世济民古典天平（深墨棕刻线）
        base_y = y1 - 30
        top_y = y0 + 44
        draw.line([(cx, top_y), (cx, base_y)], fill=INK, width=4)
        draw.polygon([(cx - 46, base_y), (cx + 46, base_y), (cx + 28, base_y - 14), (cx - 28, base_y - 14)], fill=INK)
        draw.ellipse([cx - 9, top_y - 9, cx + 9, top_y + 9], fill=RED, outline=INK, width=2)
        # 横梁略微倾斜象征动态均衡
        lx, ly = cx - 78, top_y + 26
        rx, ry = cx + 78, top_y + 12
        draw.line([(lx, ly), (rx, ry)], fill=INK, width=4)
        for px_s, py_s in ((lx, ly), (rx, ry)):
            pan_y = py_s + 54
            draw.line([(px_s, py_s), (px_s - 28, pan_y)], fill=LINE, width=2)
            draw.line([(px_s, py_s), (px_s + 28, pan_y)], fill=LINE, width=2)
            draw.chord([px_s - 30, pan_y - 14, px_s + 30, pan_y + 16], 0, 180, fill=INK_MID, outline=INK, width=2)

        # 4. 右侧：AI 神经网络星图节点
        nodes = [
            (cx + 42, y0 + 66), (cx + 96, y0 + 48), (x1 - 38, y0 + 82),
            (cx + 58, cy + 16), (cx + 126, cy + 4), (x1 - 44, cy + 44),
            (cx + 84, y1 - 56), (x1 - 76, y1 - 48),
        ]
        edges = [(0, 1), (1, 2), (0, 3), (1, 3), (1, 4), (2, 4), (2, 5), (3, 4), (3, 6), (4, 5), (4, 6), (4, 7), (5, 7), (6, 7)]
        for a, b in edges:
            draw.line([nodes[a], nodes[b]], fill=LINE, width=1)
        for idx, (nx, ny) in enumerate(nodes):
            r_n = 7 if idx in (1, 4) else 5
            fc = RED if idx in (1, 4) else INK
            draw.ellipse([nx - r_n, ny - r_n, nx + r_n, ny + r_n], fill=fc, outline=BG, width=1)
    else:
        # 横幅小版画：书卷 + 齿轮 + 网络连接意象
        # 左侧展开书卷
        bx, by = x0 + int(w * 0.26), cy
        draw.polygon([(bx - 64, by - 26), (bx, by - 14), (bx, by + 34), (bx - 64, by + 22)], fill=BG, outline=INK, width=2)
        draw.polygon([(bx + 64, by - 26), (bx, by - 14), (bx, by + 34), (bx + 64, by + 22)], fill=BG, outline=INK, width=2)
        for k in range(-14, 18, 10):
            draw.line([(bx - 52, by + k), (bx - 12, by + k + 6)], fill=LINE_LT, width=1)
            draw.line([(bx + 12, by + k + 6), (bx + 52, by + k)], fill=LINE_LT, width=1)
        # 中央经典齿轮
        gx, gy, gr = cx + 10, cy, 34
        for deg in range(0, 360, 30):
            rad = math.radians(deg)
            tx = gx + int((gr + 8) * math.cos(rad))
            ty = gy + int((gr + 8) * math.sin(rad))
            draw.line([(gx, gy), (tx, ty)], fill=INK, width=6)
        draw.ellipse([gx - gr, gy - gr, gx + gr, gy + gr], fill=BG_BOX, outline=INK, width=3)
        draw.ellipse([gx - 14, gy - 14, gx + 14, gy + 14], fill=RED, outline=INK, width=2)
        # 右侧产业链节点流
        chain_x = [x0 + int(w * 0.68), x0 + int(w * 0.78), x0 + int(w * 0.88)]
        for i, xx in enumerate(chain_x):
            yy = cy + (-18 if i == 1 else 12)
            if i < len(chain_x) - 1:
                ny = cy + (-18 if (i + 1) == 1 else 12)
                draw.line([(xx, yy), (chain_x[i + 1], ny)], fill=LINE, width=2)
            draw.rectangle([xx - 12, yy - 12, xx + 12, yy + 12], fill=(RED if i == 1 else INK), outline=BG, width=1)

    used_h = h
    if caption:
        f_cap = F(FONT_FANG, 20)
        cap_lines = wrap_text(draw, caption, f_cap, w - 4)
        cy_t = y1 + 8
        for ln in cap_lines:
            lw, _ = measure_text(draw, ln, f_cap)
            draw.text((x0 + (w - lw) / 2, cy_t), ln, font=f_cap, fill=GRAY)
            cy_t += 26
        used_h = (cy_t - y0) + 6
    return used_h


def measure_illus_block(draw, img_h, caption, max_w):
    if img_h <= 0:
        return 0
    used = img_h
    if caption:
        f_cap = F(FONT_FANG, 20)
        used += 8 + len(wrap_text(draw, caption, f_cap, max_w - 4)) * 26 + 6
    return used


def draw_vintage_illustration(canvas, draw, x0, y0, x1, y1, img_path, caption="", preserve_red=True, fallback_kind="hero"):
    """在报纸栏内贴入复古版画插图（支持 AI 插画融纸贴入，无图时自动启用复古铜版刻画兜底）。"""
    if not img_path or not os.path.exists(img_path):
        return draw_copperplate_fallback(canvas, draw, x0, y0, x1, y1, caption=caption, kind=fallback_kind)
    w = x1 - x0
    h = y1 - y0
    im = Image.open(img_path)
    im = fit_cover(im, w - 8, h - 8)
    im = tone_vintage_print(im, preserve_red=preserve_red)
    draw.rectangle([x0, y0, x1, y1], fill=BG_BOX, outline=LINE, width=2)
    canvas.paste(im, (x0 + 4, y0 + 4))
    draw.rectangle([x0 + 4, y0 + 4, x1 - 4, y1 - 4], outline=LINE_LT, width=1)
    used_h = h
    if caption:
        f_cap = F(FONT_FANG, 20)
        cap_lines = wrap_text(draw, caption, f_cap, w - 4)
        cy = y1 + 8
        for ln in cap_lines:
            lw, _ = measure_text(draw, ln, f_cap)
            draw.text((x0 + (w - lw) / 2, cy), ln, font=f_cap, fill=GRAY)
            cy += 26
        used_h = (cy - y0) + 6
    return used_h


def build_fallback_svg_uri(kind="hero"):
    """HTML 离线版在暂无 AI 插图时的精致复古铜版 SVG 兜底。"""
    if kind == "hero":
        svg = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 640 340'>"
            "<rect width='640' height='340' fill='#e6dab8'/>"
            "<rect x='8' y='8' width='624' height='324' fill='none' stroke='#75654b' stroke-width='1.5'/>"
            "<circle cx='320' cy='170' r='126' fill='none' stroke='#b6a47e' stroke-width='1.5' stroke-dasharray='4 4'/>"
            "<polyline points='44,268 110,234 156,248 214,158 262,102' fill='none' stroke='#a22e24' stroke-width='3.5'/>"
            "<line x1='40' y1='96' x2='40' y2='276' stroke='#4a3d2a' stroke-width='2'/>"
            "<line x1='40' y1='276' x2='266' y2='276' stroke='#4a3d2a' stroke-width='2'/>"
            "<line x1='320' y1='56' x2='320' y2='290' stroke='#281f14' stroke-width='4.5'/>"
            "<polygon points='266,292 374,292 354,274 286,274' fill='#281f14'/>"
            "<line x1='236' y1='96' x2='404' y2='78' stroke='#281f14' stroke-width='4'/>"
            "<circle cx='320' cy='56' r='9' fill='#a22e24' stroke='#281f14' stroke-width='2'/>"
            "<path d='M206,156 Q236,184 266,156 Z' fill='#4c3f2c' stroke='#281f14' stroke-width='2'/>"
            "<path d='M374,140 Q404,168 434,140 Z' fill='#4c3f2c' stroke='#281f14' stroke-width='2'/>"
            "<line x1='236' y1='96' x2='208' y2='156' stroke='#4a3d2a' stroke-width='1.6'/>"
            "<line x1='236' y1='96' x2='264' y2='156' stroke='#4a3d2a' stroke-width='1.6'/>"
            "<line x1='404' y1='78' x2='376' y2='140' stroke='#4a3d2a' stroke-width='1.6'/>"
            "<line x1='404' y1='78' x2='432' y2='140' stroke='#4a3d2a' stroke-width='1.6'/>"
            "<g stroke='#4a3d2a' stroke-width='1.4'>"
            "<line x1='448' y1='98' x2='516' y2='76'/><line x1='516' y1='76' x2='582' y2='122'/>"
            "<line x1='448' y1='98' x2='486' y2='188'/><line x1='516' y1='76' x2='542' y2='176'/>"
            "<line x1='582' y1='122' x2='542' y2='176'/><line x1='486' y1='188' x2='542' y2='176'/>"
            "<line x1='486' y1='188' x2='522' y2='264'/><line x1='542' y1='176' x2='586' y2='244'/>"
            "<line x1='522' y1='264' x2='586' y2='244'/></g>"
            "<circle cx='448' cy='98' r='6' fill='#281f14'/><circle cx='516' cy='76' r='8' fill='#a22e24'/>"
            "<circle cx='582' cy='122' r='6' fill='#281f14'/><circle cx='486' cy='188' r='6' fill='#281f14'/>"
            "<circle cx='542' cy='176' r='8' fill='#a22e24'/><circle cx='522' cy='264' r='6' fill='#281f14'/>"
            "<circle cx='586' cy='244' r='6' fill='#281f14'/></svg>"
        )
    else:
        svg = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 640 200'>"
            "<rect width='640' height='200' fill='#e6dab8'/>"
            "<rect x='8' y='8' width='624' height='184' fill='none' stroke='#75654b' stroke-width='1.5'/>"
            "<polygon points='84,62 178,76 178,148 84,134' fill='#f5eedb' stroke='#281f14' stroke-width='2'/>"
            "<polygon points='272,62 178,76 178,148 272,134' fill='#f5eedb' stroke='#281f14' stroke-width='2'/>"
            "<circle cx='356' cy='102' r='44' fill='none' stroke='#281f14' stroke-width='7' stroke-dasharray='12 8'/>"
            "<circle cx='356' cy='102' r='34' fill='#e6dab8' stroke='#281f14' stroke-width='3'/>"
            "<circle cx='356' cy='102' r='13' fill='#a22e24' stroke='#281f14' stroke-width='2'/>"
            "<polyline points='442,126 504,76 566,120' fill='none' stroke='#4a3d2a' stroke-width='2.5'/>"
            "<rect x='430' y='114' width='24' height='24' fill='#281f14'/>"
            "<rect x='492' y='64' width='24' height='24' fill='#a22e24'/>"
            "<rect x='554' y='108' width='24' height='24' fill='#281f14'/></svg>"
        )
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def img_to_data_uri(img_path, max_w=560, quality=62, fallback_kind="hero"):
    """将插图转为轻量 WebP/JPEG Data URI（无 AI 图时自动回退复古铜版 SVG），确保离线 HTML 图文并茂且体积精巧。"""
    if not img_path or not os.path.exists(img_path):
        return build_fallback_svg_uri(fallback_kind)
    im = Image.open(img_path).convert("RGB")
    if im.width > max_w:
        nh = max(1, int(round(im.height * (max_w / im.width))))
        im = im.resize((max_w, nh), Image.Resampling.LANCZOS)
    im = tone_vintage_print(im, preserve_red=True)
    buf = io.BytesIO()
    try:
        im.save(buf, format="WEBP", quality=quality, method=6)
        mime = "image/webp"
    except Exception:
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=quality, optimize=True)
        mime = "image/jpeg"
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def chart_img_to_data_uri(img_path, max_w=540, quality=62):
    """将已完成轻度融纸处理的论文数据分析图编码为轻量 WebP/JPEG Data URI（保留曲线色彩与坐标清晰度）。"""
    if not img_path or not os.path.exists(img_path):
        return ""
    im = Image.open(img_path).convert("RGB")
    if im.width > max_w:
        nh = max(1, int(round(im.height * (max_w / im.width))))
        im = im.resize((max_w, nh), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    try:
        im.save(buf, format="WEBP", quality=quality, method=6)
        mime = "image/webp"
    except Exception:
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=quality, optimize=True)
        mime = "image/jpeg"
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _fig_source_label(src_kind):
    return {
        "pdf_extract": "论文原图",
        "doi_page": "DOI原图",
        "preprint_extract": "预印本原图",
    }.get(src_kind or "", "论文原图")


def _resolve_lead_fig_path(ld, base_dir):
    raw = (ld.get("figure_path") or "").strip()
    if not raw:
        return ""
    full = raw if os.path.isabs(raw) else os.path.join(base_dir, raw)
    return full if os.path.exists(full) else ""


def draw_vintage_chart(draw, x0, y0, x1, y1, chart):
    """复古铜版/木刻质感横向条形图：米黄底 + 双细框 + 斜纹影线柱体 + 朱红高亮最高项。"""
    w = x1 - x0
    h = y1 - y0
    # 浅旧纸框底 + 复古双框
    draw.rectangle([x0, y0, x1, y1], fill=BG_BOX, outline=LINE, width=2)
    draw.rectangle([x0 + 5, y0 + 5, x1 - 5, y1 - 5], outline=LINE_LT, width=1)

    title = chart.get("title", "本期学科与议题分布")
    f_title = F(FONT_ZHONG, 26)
    tw, _ = measure_text(draw, title, f_title)
    draw.text((x0 + (w - tw) / 2, y0 + 18), title, font=f_title, fill=INK)
    # 标题下方装饰短线
    draw.line([(x0 + 28, y0 + 54), (x1 - 28, y0 + 54)], fill=LINE_LT, width=1)

    bars = chart.get("bars", [])
    if not bars:
        return
    max_val = max(max(b.get("count", 0) for b in bars), 1)
    n = len(bars)

    top_pad = y0 + 70
    bot_pad = y1 - 52
    avail_h = max(bot_pad - top_pad, 80)
    row_h = avail_h / n
    bar_h = min(int(row_h * 0.54), 30)

    f_lbl = F(FONT_SONG, 23)
    f_num = F(FONT_ZHONG, 22)

    # 计算标签列宽
    max_lbl_w = max(measure_text(draw, b["label"], f_lbl)[0] for b in bars)
    lbl_x = x0 + 22
    bar_x0 = lbl_x + max_lbl_w + 16
    bar_x1 = x1 - 74
    bar_max_w = max(bar_x1 - bar_x0, 60)

    # 竖向参考淡虚线（25%, 50%, 75%, 100%）
    for frac in (0.25, 0.5, 0.75, 1.0):
        gx = int(bar_x0 + bar_max_w * frac)
        for gy in range(top_pad - 4, bot_pad + 4, 8):
            draw.line([(gx, gy), (gx, min(gy + 3, bot_pad + 4))], fill=LINE_LT, width=1)

    # 纵轴基线
    draw.line([(bar_x0, top_pad - 6), (bar_x0, bot_pad + 6)], fill=LINE, width=2)

    for idx, b in enumerate(bars):
        val = b.get("count", 0)
        cy = int(top_pad + idx * row_h + row_h / 2)
        by0 = cy - bar_h // 2
        by1 = by0 + bar_h

        # 标签右对齐到纵轴前
        lw, lh = measure_text(draw, b["label"], f_lbl)
        draw.text((bar_x0 - 12 - lw, cy - lh // 2 - 2), b["label"], font=f_lbl, fill=INK)

        # 柱体
        bw = max(int(bar_max_w * (val / max_val)), 8) if val > 0 else 2
        is_top = (val == max_val)
        fill_c = RED if is_top else (88, 72, 50)
        draw.rectangle([bar_x0 + 1, by0, bar_x0 + bw, by1], fill=fill_c, outline=INK, width=1)

        # 铜版细斜线纹理（复古印刷质感）
        hatch_c = (195, 92, 80) if is_top else (130, 112, 84)
        step = 9
        for hx in range(bar_x0 + 4, bar_x0 + bw + bar_h, step):
            x_start = max(bar_x0 + 2, hx - bar_h)
            y_start = by1 - (x_start - (hx - bar_h))
            x_end = min(bar_x0 + bw - 1, hx)
            y_end = by1 - (x_end - (hx - bar_h))
            if x_start < x_end:
                draw.line([(x_start, y_start), (x_end, y_end)], fill=hatch_c, width=1)

        # 数值
        num_txt = f"{val}篇"
        nw, nh = measure_text(draw, num_txt, f_num)
        draw.text((bar_x0 + bw + 10, cy - nh // 2 - 1), num_txt, font=f_num, fill=(RED if is_top else INK))

    # 底部图注
    caption = chart.get("caption", "数据口径：当日中英文顶刊与工作论文新增")
    f_cap = F(FONT_FANG, 19)
    cw, _ = measure_text(draw, caption, f_cap)
    draw.text((x0 + (w - cw) / 2, y1 - 34), caption, font=f_cap, fill=GRAY)


def build_runs_height(draw, runs, max_w):
    y = 0
    for item in runs:
        kind = item[0]
        if kind == "head":
            _, text, f, _ = item
            y += f.size + 18
        elif kind == "subhead":
            _, text, f, _ = item
            lines = wrap_text(draw, text, f, max_w)
            y += len(lines) * (f.size + 8) + 8
        elif kind == "para":
            _, text, f, _, gap = item
            lines = wrap_text(draw, text, f, max_w)
            y += len(lines) * (f.size + 10) + gap
        elif kind == "kv":
            _, label, body, f_lbl, f_body, gap = item
            full = label + body
            lines = wrap_text(draw, full, f_body, max_w)
            y += len(lines) * (f_body.size + 10) + gap
        elif kind == "rule":
            y += item[1]
        elif kind == "fig":
            _, _, fig_h, caption, gap = item
            y += fig_h
            if caption:
                f_cap = F(FONT_FANG, 19)
                y += 6 + len(wrap_text(draw, caption, f_cap, max_w - 4)) * 24 + 4
            y += gap
        elif kind == "space":
            y += item[1]
    return y


def render_runs(draw, x, y_start, runs, max_w, canvas=None):
    y = y_start
    for item in runs:
        kind = item[0]
        if kind == "head":
            _, text, f, color = item
            # 栏目小标：朱红竖条 + 黑体标题 + 底淡线
            draw.rectangle([x, y + 4, x + 7, y + f.size + 2], fill=RED)
            draw.text((x + 16, y), text, font=f, fill=color)
            draw.line([(x, y + f.size + 10), (x + max_w, y + f.size + 10)], fill=LINE_LT, width=1)
            y += f.size + 18
        elif kind == "subhead":
            _, text, f, color = item
            for ln in wrap_text(draw, text, f, max_w):
                draw.text((x, y), ln, font=f, fill=color)
                y += f.size + 8
            y += 8
        elif kind == "para":
            _, text, f, color, gap = item
            for ln in wrap_text(draw, text, f, max_w):
                draw.text((x, y), ln, font=f, fill=color)
                y += f.size + 10
            y += gap
        elif kind == "kv":
            _, label, body, f_lbl, f_body, gap = item
            lines = wrap_text(draw, label + body, f_body, max_w)
            for idx, ln in enumerate(lines):
                if idx == 0 and ln.startswith(label):
                    draw.text((x, y), label, font=f_lbl, fill=INK)
                    lw = measure_text(draw, label, f_lbl)[0]
                    draw.text((x + lw, y), ln[len(label):], font=f_body, fill=INK_MID)
                else:
                    draw.text((x, y), ln, font=f_body, fill=INK_MID)
                y += f_body.size + 10
            y += gap
        elif kind == "rule":
            _, h_gap, dotted = item
            ry = y + h_gap // 2
            if dotted:
                for dx in range(x, x + max_w, 10):
                    draw.line([(dx, ry), (min(dx + 4, x + max_w), ry)], fill=LINE_LT, width=1)
            else:
                draw.line([(x, ry), (x + max_w, ry)], fill=LINE_LT, width=1)
            y += h_gap
        elif kind == "fig":
            _, fig_path, fig_h, caption, gap = item
            fx0, fy0, fx1, fy1 = x, y, x + max_w, y + fig_h
            draw.rectangle([fx0, fy0, fx1, fy1], fill=(242, 234, 210), outline=LINE, width=2)
            draw.rectangle([fx0 + 3, fy0 + 3, fx1 - 3, fy1 - 3], outline=LINE_LT, width=1)
            if canvas is not None and fig_path and os.path.exists(fig_path):
                try:
                    fim = Image.open(fig_path).convert("RGB")
                    inner_w_f = max(1, max_w - 10)
                    inner_h_f = max(1, fig_h - 10)
                    # 等比完整缩放（绝不裁切坐标轴和图例）
                    scale = min(inner_w_f / fim.width, inner_h_f / fim.height)
                    nw = max(1, int(round(fim.width * scale)))
                    nh = max(1, int(round(fim.height * scale)))
                    fim = fim.resize((nw, nh), Image.Resampling.LANCZOS)
                    px = fx0 + 5 + (inner_w_f - nw) // 2
                    py = fy0 + 5 + (inner_h_f - nh) // 2
                    canvas.paste(fim, (px, py))
                except Exception:
                    pass
            y = fy1
            if caption:
                f_cap = F(FONT_FANG, 19)
                y += 6
                for ln in wrap_text(draw, caption, f_cap, max_w - 4):
                    lw, _ = measure_text(draw, ln, f_cap)
                    draw.text((x + (max_w - lw) / 2, y), ln, font=f_cap, fill=GRAY)
                    y += 24
                y += 4
            y += gap
        elif kind == "space":
            y += item[1]
    return y


def sanitize_public_edition(C):
    """生成严格脱敏的公开版报刊对象：清除全部私密定制选题、关联理由与受私密选题引导的追问。"""
    pub = json.loads(json.dumps(C or {}, ensure_ascii=False))
    st = pub.get("stats")
    if isinstance(st, dict):
        st["active_topics"] = []
        st["topic_matched"] = 0
    for section in ("leads", "briefs"):
        for item in pub.get(section) or []:
            if not isinstance(item, dict):
                continue
            had_topic = bool([str(x).strip() for x in (item.get("matched_topics") or []) if str(x).strip()])
            item["matched_topics"] = []
            item["relevance_note"] = ""
            if had_topic and "socratic_questions" in item:
                item["socratic_questions"] = []
    return pub


def collect_topic_matched_papers(C):
    """收集本期命中定制选题的去重论文列表（精读优先，其次速览）。"""
    hits = []
    seen = set()
    for kind, items in (("lead", C.get("leads", [])), ("brief", C.get("briefs", []))):
        for item in items:
            mt = [str(x).strip() for x in (item.get("matched_topics") or []) if str(x).strip()]
            if not mt:
                continue
            key = (item.get("url") or "").strip().lower() or (
                item.get("title_zh") or item.get("title") or ""
            ).strip().lower()
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            hits.append(
                {
                    "kind": kind,
                    "title": item.get("title_zh") or item.get("title", ""),
                    "source": item.get("source", ""),
                    "url": item.get("url", ""),
                    "matched_topics": mt,
                    "relevance_note": (item.get("relevance_note") or "").strip(),
                    "fallback_summary": (
                        item.get("finding") or item.get("abstract") or item.get("takeaway") or ""
                    ).strip(),
                }
            )
    return hits


def select_balanced_briefs(briefs, max_items=9):
    """全经管均衡抽选头版速递条目（轮询英文经金 / 英文管理 / 中文顶刊 / 工作论文）。"""
    order = ["econ_fin", "mgmt", "cn_top", "working_papers"]
    buckets = {k: [] for k in order}
    other = []
    for b in briefs:
        c = b.get("category", "")
        if c in buckets:
            buckets[c].append(b)
        else:
            other.append(b)
    selected = []
    while len(selected) < max_items:
        added = False
        for k in order:
            if buckets[k] and len(selected) < max_items:
                selected.append(buckets[k].pop(0))
                added = True
        if not added:
            break
    while other and len(selected) < max_items:
        selected.append(other.pop(0))
    return selected


def build_newspaper_png(C, out_png, base_dir, max_bytes=450_000):
    W = 1680
    MX0, MX1 = 58, W - 58
    inner_w = MX1 - MX0

    # 解析主插图路径（支持相对路径）
    hero_img_raw = C.get("hero_img", "")
    hero_img_path = ""
    if hero_img_raw:
        hero_img_path = hero_img_raw if os.path.isabs(hero_img_raw) else os.path.join(base_dir, hero_img_raw)
    hero_caption = C.get("hero_caption", "图：本期头版核心学术议题意象（复古铜版画）")

    # 用临时画布做精准排版测高
    tmp = Image.new("RGB", (W, 100), BG)
    td = ImageDraw.Draw(tmp)

    # 三栏宽（左 31% / 中 33% / 右 36%）
    gap_col = 28
    avail_cols = inner_w - 2 * gap_col
    w_left = int(avail_cols * 0.31)
    w_mid = int(avail_cols * 0.33)
    w_right = avail_cols - w_left - w_mid
    LX = MX0
    CX = LX + w_left + gap_col
    RX = CX + w_mid + gap_col

    # ---- 测算头条区高度 ----
    TOPY = 42
    ROW_H = 128
    slog_y = TOPY + ROW_H + 28
    head_y = slog_y + 62

    headline = C.get("headline", "经管顶刊前沿速递")
    f_head = F(FONT_HEI, 78 if len(headline) <= 14 else 64)
    head_lines = wrap_text(td, headline, f_head, inner_w - 20)
    head_h = len(head_lines) * (f_head.size + 14)

    sub_text = C.get("headline_sub", "")
    f_sub = F(FONT_KAITI, 34)
    sub_lines = wrap_text(td, sub_text, f_sub, inner_w - 10)
    sub_y = head_y + head_h + 10
    sub_h = len(sub_lines) * (f_sub.size + 10)

    cols_y = sub_y + sub_h + 34

    # ---- 组装右栏：【重点精读】（全经管均衡 3 篇）+ 【本期方法与主题索引】----
    right_runs = [("head", "重点精读 · 深度拆解", F(FONT_HEI, 32), INK)]
    leads = C.get("leads", [])
    png_lead_fig_inserted = False
    for idx, ld in enumerate(leads):
        cat = ld.get("category", "")
        t_zh = ld.get("title_zh") or ld.get("title", "")
        t_en = ld.get("title_en", "")
        header_line = f"〔{cat}〕{t_zh}" if cat else f"◆ {t_zh}"
        right_runs.append(("subhead", header_line, F(FONT_ZHONG, 28), INK))
        if t_en:
            right_runs.append(("para", t_en, F(FONT_SERIF, 21), GRAY, 4))
        meta = f"{ld.get('authors') or ld.get('author', '')} ｜ {ld.get('source', '')}"
        right_runs.append(("para", meta, F(FONT_FANG, 22), GRAY, 8))

        # 头版 PNG 仅在首篇具有真实可提取论文原图的精读中插入 1 张原图，兼顾清晰度与 520 KB 附件上限
        if not png_lead_fig_inserted:
            fig_path = _resolve_lead_fig_path(ld, base_dir)
            if fig_path:
                fig_h = min(int(round(w_right * 0.49)), 265)
                src_tag = _fig_source_label(ld.get("figure_source"))
                raw_cap = (ld.get("figure_caption") or "论文原始数据分析图").strip()
                cap_txt = f"〔{src_tag}〕{raw_cap}"
                right_runs.append(("fig", fig_path, fig_h, cap_txt, 10))
                png_lead_fig_inserted = True

        q = ld.get("question", "")
        m = ld.get("method", "")
        fnd = ld.get("finding", "") or ld.get("abstract", "")
        imp = ld.get("implication", "")
        if q or m:
            qm_text = "；".join(x for x in [q, m] if x)
            right_runs.append(("kv", "问题与方法：", qm_text, F(FONT_ZHONG, 23), F(FONT_SONG, 23), 6))
        if fnd:
            right_runs.append(("kv", "核心发现：", fnd, F(FONT_ZHONG, 23), F(FONT_SONG, 23), 6))
        if imp:
            right_runs.append(("kv", "边际启示：", imp, F(FONT_ZHONG, 23), F(FONT_SONG, 23), 6))

        kws = ld.get("keywords", [])
        if isinstance(kws, list):
            kw_str = " · ".join(kws)
        else:
            kw_str = str(kws)
        if kw_str:
            right_runs.append(("para", f"关键词：{kw_str}", F(FONT_FANG, 21), RED, 8))

        if idx < len(leads) - 1:
            right_runs.append(("rule", 22, True))

    # 从 leads 与 briefs 自动汇聚本期高频关键词/方法标签，放在右栏底部平衡三栏高度
    tag_pool = []
    seen_tags = set()
    for ld in leads:
        kws = ld.get("keywords", [])
        if isinstance(kws, str):
            kws = [k.strip() for k in kws.split("·") if k.strip()]
        for k in kws:
            if k not in seen_tags:
                seen_tags.add(k)
                tag_pool.append(k)
    for b in C.get("briefs", []):
        for k in b.get("tags", []):
            if k not in seen_tags:
                seen_tags.add(k)
                tag_pool.append(k)
    if tag_pool:
        right_runs.append(("rule", 22, False))
        right_runs.append(("head", "本期方法与主题索引", F(FONT_HEI, 28), INK))
        right_runs.append(("para", " · ".join(tag_pool[:18]), F(FONT_FANG, 22), RED, 6))

    h_right = build_runs_height(td, right_runs, w_right)

    # ---- 组装中栏：【AI 复古铜版主插图】 + 【跨刊趋势观察】 + 【复古铜版数据图】----
    hero_h = int(round(w_mid * 0.62))  # 3:2 经典报刊主版画比例（约 512x318）
    hero_block_h = measure_illus_block(td, hero_h, hero_caption, w_mid)
    chart_h = 370

    mid_runs = [("head", C.get("trend_title", "头版 · 跨刊趋势观察"), F(FONT_HEI, 32), INK)]
    trend_paras = C.get("trend_paras") or C.get("mid_paras", [])
    for p in trend_paras:
        if isinstance(p, dict):
            mid_runs.append(("subhead", "■ " + p.get("title", ""), F(FONT_ZHONG, 26), INK))
            mid_runs.append(("para", p.get("body", ""), F(FONT_SONG, 26), INK_MID, 18))
        else:
            mid_runs.append(("para", p, F(FONT_SONG, 26), INK_MID, 18))

    h_mid_text = build_runs_height(td, mid_runs, w_mid)
    h_mid = hero_block_h + 22 + h_mid_text + 20 + chart_h

    # ---- 组装左栏：【前沿速递】（按右/中栏高度智能装填，永不拦腰截断！）----
    target_col_h = max(h_right, h_mid)
    all_briefs = C.get("briefs", [])
    balanced = select_balanced_briefs(all_briefs, max_items=len(all_briefs))

    left_runs = [("head", "前沿速递 · 全科精选", F(FONT_HEI, 32), INK)]
    shown_count = 0
    note_reserve = 95  # 给末尾提示行预留空间

    for idx, b in enumerate(balanced):
        cat_short = {
            "econ_fin": "经金",
            "mgmt": "管理",
            "cn_top": "中文",
            "working_papers": "WP",
        }.get(b.get("category", ""), "文献")
        t_zh = b.get("title_zh") or b.get("title", "")
        src = b.get("source", "")
        auth = b.get("authors", "")
        take = b.get("takeaway", "")

        cand = []
        if shown_count > 0:
            cand.append(("rule", 16, True))
        cand.append(("subhead", f"[{cat_short}]《{t_zh}》", F(FONT_ZHONG, 25), INK))
        meta_b = f"{auth} · {src}" if src else auth
        cand.append(("para", meta_b, F(FONT_FANG, 21), GRAY, 4))
        if take:
            cand.append(("para", take, F(FONT_SONG, 22), INK_MID, 6))

        test_h = build_runs_height(td, left_runs + cand, w_left)
        if shown_count >= 5 and test_h + note_reserve > target_col_h + 60:
            break
        left_runs.extend(cand)
        shown_count += 1

    remain = len(all_briefs) - shown_count
    if remain > 0:
        left_runs.append(("rule", 18, False))
        left_runs.append((
            "para",
            f"※ 本版精选 {shown_count} 篇；其余 {remain} 篇双语书目、核心发现及全部原文直达链接，详见邮件正文与 HTML 交互版。",
            F(FONT_FANG, 21),
            RED,
            4,
        ))
    else:
        left_runs.append(("rule", 18, False))
        left_runs.append((
            "para",
            "※ 全部文献之双语原题与原文直达链接，详见邮件正文与 HTML 交互版。",
            F(FONT_FANG, 21),
            GRAY,
            4,
        ))

    h_left = build_runs_height(td, left_runs, w_left)
    cols_h = max(h_left, h_mid, h_right)
    cols_bottom = cols_y + cols_h + 18

    # ---- 测算底栏四格动态高度（零裁切！）----
    footer_cols = C.get("footer_cols", [])
    n_fcols = max(len(footer_cols), 1)
    f_gap = 20
    fcol_w = (inner_w - (n_fcols - 1) * f_gap) // n_fcols
    f_ftitle = F(FONT_ZHONG, 26)
    f_fbody = F(FONT_FANG, 22)

    max_f_h = 120
    for fc in footer_cols:
        blines = wrap_text(td, fc.get("body", ""), f_fbody, fcol_w - 8)
        fh = 44 + len(blines) * 32 + 12
        max_f_h = max(max_f_h, fh)

    fy = cols_bottom + 26
    colophon_y = fy + max_f_h + 24
    H = colophon_y + 52

    # ================= 创建正式画布并渲染 =================
    img = Image.new("RGB", (W, H), BG)
    apply_paper_texture(img, C.get("date_iso", C.get("date_g", "2026")))
    d = ImageDraw.Draw(img)

    def hline(y, x0, x1, thick, color=LINE):
        d.rectangle([x0, y, x1, y + thick - 1], fill=color)

    def vline(x, y0, y1, thick, color=LINE):
        d.rectangle([x, y0, x + thick - 1, y1], fill=color)

    def center_in(x0, x1, y, s, f, color=INK):
        tw, _ = measure_text(d, s, f)
        d.text((x0 + (x1 - x0 - tw) / 2, y), s, font=f, fill=color)

    # ---- 报头左框：【本期报目】（真实数据，复古排印）----
    box_w = 296
    wx0, wx1 = MX0, MX0 + box_w
    d.rectangle([wx0, TOPY, wx1, TOPY + ROW_H], fill=BG_BOX, outline=LINE, width=2)
    d.rectangle([wx0 + 4, TOPY + 4, wx1 - 4, TOPY + ROW_H - 4], outline=LINE_LT, width=1)

    st = C.get("stats", {})
    total_n = st.get("total", len(leads) + len(all_briefs))
    j_n = st.get("journals_updated", 0)
    ef_n = st.get("econ_fin", 0)
    mg_n = st.get("mgmt", 0)
    cn_n = st.get("cn_top", 0)
    wp_n = st.get("working_papers", 0)
    tm_n = int(st.get("topic_matched") or 0) or len(collect_topic_matched_papers(C))

    if tm_n > 0:
        center_in(wx0, wx1, TOPY + 8, "本 期 报 目", F(FONT_ZHONG, 21), INK)
        hline(TOPY + 35, wx0 + 18, wx1 - 18, 1, LINE_LT)
        center_in(wx0, wx1, TOPY + 41, f"收录 {total_n} 篇 · 覆刊 {j_n} 种", F(FONT_ZHONG, 19), INK)
        center_in(wx0, wx1, TOPY + 65, f"经金{ef_n} · 管理{mg_n} · 中文{cn_n} · WP{wp_n}", F(FONT_FANG, 17), INK_MID)
        bx0, by0, bx1, by1 = wx0 + 36, TOPY + 90, wx1 - 36, TOPY + 118
        d.rectangle([bx0, by0, bx1, by1], fill=RED)
        center_in(bx0, bx1, by0 + 4, f"选题命中 {tm_n} 篇", F(FONT_ZHONG, 18), (248, 240, 222))
    else:
        center_in(wx0, wx1, TOPY + 12, "本 期 报 目", F(FONT_ZHONG, 23), INK)
        hline(TOPY + 44, wx0 + 18, wx1 - 18, 1, LINE_LT)
        center_in(wx0, wx1, TOPY + 52, f"收录 {total_n} 篇 · 覆刊 {j_n} 种", F(FONT_ZHONG, 21), RED)
        center_in(wx0, wx1, TOPY + 80, f"经金 {ef_n} ｜ 管理 {mg_n}", F(FONT_FANG, 19), INK_MID)
        center_in(wx0, wx1, TOPY + 102, f"中文 {cn_n} ｜ WP {wp_n}", F(FONT_FANG, 19), INK_MID)

    # ---- 报头中央：华文行楷「学术快报」+ 英文复古副标 ----
    center_in(wx1, MX1 - box_w, TOPY - 10, "学术快报", F(FONT_XINGKAI, 114), INK)
    # 两侧细微复古装饰线
    mid_cx = W // 2
    d.line([(wx1 + 36, TOPY + 114), (mid_cx - 255, TOPY + 114)], fill=LINE_LT, width=1)
    d.line([(mid_cx + 255, TOPY + 114), (MX1 - box_w - 36, TOPY + 114)], fill=LINE_LT, width=1)
    center_in(wx1, MX1 - box_w, TOPY + 102, "THE ACADEMIC CHRONICLE · ECON & MGMT", F(FONT_SERIF, 18), GRAY)

    # ---- 报头右框：公历 + 农历干支 + 期号 ----
    rx0, rx1 = MX1 - box_w, MX1
    d.rectangle([rx0, TOPY, rx1, TOPY + ROW_H], fill=BG_BOX, outline=LINE, width=2)
    d.rectangle([rx0 + 4, TOPY + 4, rx1 - 4, TOPY + ROW_H - 4], outline=LINE_LT, width=1)
    center_in(rx0, rx1, TOPY + 14, C.get("date_g", ""), F(FONT_ZHONG, 24), INK)
    hline(TOPY + 48, rx0 + 18, rx1 - 18, 1, LINE_LT)
    center_in(rx0, rx1, TOPY + 56, C.get("weekday", ""), F(FONT_FANG, 21), INK_MID)
    center_in(rx0, rx1, TOPY + 88, C.get("issue", ""), F(FONT_ZHONG, 22), RED)

    # ---- 文武双线（民国/传统老报经典分隔）----
    hline(TOPY + ROW_H + 14, MX0, MX1, 4, LINE)
    hline(TOPY + ROW_H + 20, MX0, MX1, 1, LINE)

    motto = C.get("motto", "格物致知  ·  经世济民  ·  每日经管顶刊精粹")
    center_in(MX0, MX1, slog_y, motto, F(FONT_KAITI, 28), INK_MID)
    hline(slog_y + 42, MX0, MX1, 2, LINE)

    # ---- 头条大标题 + 副题 ----
    y_cur = head_y
    for ln in head_lines:
        d.text((MX0, y_cur), ln, font=f_head, fill=INK)
        y_cur += f_head.size + 14
    y_cur = sub_y
    for ln in sub_lines:
        d.text((MX0, y_cur), ln, font=f_sub, fill=GRAY)
        y_cur += f_sub.size + 10
    hline(cols_y - 16, MX0, MX1, 1, LINE_LT)

    # ---- 栏间竖线 ----
    vline(LX + w_left + gap_col // 2, cols_y, cols_bottom, 1, LINE)
    vline(CX + w_mid + gap_col // 2, cols_y, cols_bottom, 1, LINE)

    # ---- 渲染三栏 ----
    render_runs(d, LX, cols_y, left_runs, w_left)
    # 中栏：上方 AI 复古铜版插图 + 中段跨刊趋势观察 + 下方复古铜版数据分布图
    used_hero = draw_vintage_illustration(
        img, d, CX, cols_y, CX + w_mid, cols_y + hero_h,
        hero_img_path, caption=hero_caption, preserve_red=True, fallback_kind="hero"
    )
    mid_end_y = render_runs(d, CX, cols_y + used_hero + 18, mid_runs, w_mid)
    chart_y0 = max(mid_end_y + 12, cols_bottom - chart_h - 14)
    draw_vintage_chart(d, CX, chart_y0, CX + w_mid, chart_y0 + chart_h, C.get("chart", {}))
    render_runs(d, RX, cols_y, right_runs, w_right, canvas=img)

    # ---- 底栏四格（文武双线 + 动态高度）----
    hline(fy - 16, MX0, MX1, 3, LINE)
    hline(fy - 11, MX0, MX1, 1, LINE)

    for i in range(n_fcols - 1):
        vx = MX0 + (i + 1) * fcol_w + i * f_gap + f_gap // 2
        vline(vx, fy + 2, fy + max_f_h - 6, 1, LINE_LT)

    for i, fc in enumerate(footer_cols):
        fx = MX0 + i * (fcol_w + f_gap)
        # 矢量朱红菱形徽标 + 中宋小标（跨字体永不缺字）
        dy = fy + 15
        d.polygon([(fx + 7, dy - 7), (fx + 14, dy), (fx + 7, dy + 7), (fx, dy)], fill=RED)
        d.text((fx + 22, fy), fc.get("title", ""), font=f_ftitle, fill=INK)
        yy = fy + 40
        for ln in wrap_text(d, fc.get("body", ""), f_fbody, fcol_w - 6):
            d.text((fx, yy), ln, font=f_fbody, fill=INK_MID)
            yy += 32

    # ---- 报尾版权线 ----
    hline(colophon_y - 10, MX0, MX1, 1, LINE_LT)
    colophon = (
        f"学术快报 · {C.get('issue', '')} · 每日北京时间八时排印 · "
        "完整双语书目、方法标签与原文直达链接见邮件正文及 HTML 附件"
    )
    center_in(MX0, MX1, colophon_y + 4, colophon, F(FONT_FANG, 20), GRAY)

    # ---- 朱红复古印章（叠压在报头右下方文武线上，不遮正文）----
    ss = 84
    sx0, sy0 = MX1 - 116, TOPY + ROW_H + 10
    d.rectangle([sx0, sy0, sx0 + ss, sy0 + ss], fill=RED)
    d.rectangle([sx0 + 5, sy0 + 5, sx0 + ss - 5, sy0 + ss - 5], outline=(244, 236, 212), width=2)
    f_seal = F(FONT_ZHONG, 32)
    for idx, ch in enumerate("快报"):
        cw, _ = measure_text(d, ch, f_seal)
        d.text((sx0 + (ss - cw) / 2, sy0 + 8 + idx * 35), ch, font=f_seal, fill=(248, 240, 222))

    # ---- 压缩保存：严格控制在 max_bytes 以内 ----
    # 先尝试全尺寸 48/32/24 色量化；若仍超预算再温和缩放到 0.90/0.82/0.74
    for scale in (1.0, 0.90, 0.82, 0.74, 0.68):
        work = img if scale == 1.0 else img.resize(
            (int(W * scale), int(H * scale)), Image.Resampling.LANCZOS
        )
        for colors in (48, 32, 24, 16):
            work.convert("RGB").quantize(
                colors=colors, dither=Image.Dither.NONE
            ).save(out_png, optimize=True)
            sz = os.path.getsize(out_png)
            if sz <= max_bytes:
                return sz, work.size
    return os.path.getsize(out_png), img.size


def build_html_edition(C, out_html, base_dir):
    """生成复古报纸风格可交互全量 HTML 版（单文件零外链、嵌入复古插画、支持学科筛选与关键词搜索）。"""
    esc = html.escape
    leads = C.get("leads", [])
    briefs = C.get("briefs", [])
    st = C.get("stats", {})
    chart = C.get("chart", {})
    bars = chart.get("bars", [])
    max_bar = max((b.get("count", 0) for b in bars), default=1) or 1

    hero_img_raw = C.get("hero_img", "")
    hero_img_path = ""
    if hero_img_raw:
        hero_img_path = hero_img_raw if os.path.isabs(hero_img_raw) else os.path.join(base_dir, hero_img_raw)
    hero_uri = img_to_data_uri(hero_img_path, max_w=640, quality=68, fallback_kind="hero")
    hero_caption = C.get("hero_caption", "图：本期头版核心学术议题意象（复古铜版画）")

    # 统计各学科条数（用于筛选按钮）
    counts = {k: 0 for k in CAT_LABELS}
    brief_topic_count = 0
    for b in briefs:
        k = b.get("category", "")
        if k in counts:
            counts[k] += 1
        if [str(x).strip() for x in (b.get("matched_topics") or []) if str(x).strip()]:
            brief_topic_count += 1
    topic_hits = collect_topic_matched_papers(C)
    tm_n = int(st.get("topic_matched") or 0) or len(topic_hits)

    # 1. 趋势段 HTML
    trend_html = []
    for p in C.get("trend_paras") or C.get("mid_paras", []):
        if isinstance(p, dict):
            trend_html.append(
                f"<div class='trend-item'><h4>■ {esc(p.get('title', ''))}</h4>"
                f"<p>{esc(p.get('body', ''))}</p></div>"
            )
        else:
            trend_html.append(f"<p>{esc(str(p))}</p>")

    # 2. 复古条形图 HTML
    bars_html = []
    for b in bars:
        cnt = b.get("count", 0)
        pct = round(cnt / max_bar * 100, 1)
        top_cls = " top" if cnt == max_bar else ""
        bars_html.append(
            f"<div class='bar-row'>"
            f"<span class='bar-lbl'>{esc(b.get('label', ''))}</span>"
            f"<div class='bar-track'><div class='bar-fill{top_cls}' style='width:{pct}%'></div></div>"
            f"<span class='bar-val{top_cls}'>{cnt}篇</span>"
            f"</div>"
        )

    # 3. 重点精读卡片 HTML
    leads_html = []
    for ld in leads:
        t_zh = ld.get("title_zh") or ld.get("title", "")
        t_en = ld.get("title_en", "")
        url = ld.get("url", "")
        cat = ld.get("category", "")
        kws = ld.get("keywords", [])
        if isinstance(kws, str):
            kws = [k.strip() for k in kws.split("·") if k.strip()]
        kw_html = "".join(f"<span class='kw'>{esc(k)}</span>" for k in kws)
        mt_list = [str(x).strip() for x in (ld.get("matched_topics") or []) if str(x).strip()]
        topic_badges_html = (
            "<div class='topic-badges'>"
            + "".join(f"<span class='topic-badge'>{esc(tp)}</span>" for tp in mt_list)
            + "</div>"
            if mt_list else ""
        )
        rel_note = (ld.get("relevance_note") or "").strip()
        rel_html = (
            f"<div class='rel-note'><strong>选题关联：</strong>{esc(rel_note)}</div>"
            if (mt_list and rel_note) else ""
        )
        socratic_qs = [str(q).strip() for q in (ld.get("socratic_questions") or []) if str(q).strip()][:2]
        if socratic_qs:
            q_items = "".join(f"<li>{esc(q)}</li>" for q in socratic_qs)
            socratic_html = (
                "<div class='socratic-box'>"
                "<div class='socratic-title'>❖ 苏格拉底追问</div>"
                f"<ol class='socratic-list'>{q_items}</ol>"
                "</div>"
            )
        else:
            socratic_html = ""
        link_btn = (
            f"<a class='paper-link' href='{esc(url)}' target='_blank' rel='noopener'>直达原文 ↗</a>"
            if url else ""
        )
        q_html = f"<dt>核心问题</dt><dd>{esc(ld['question'])}</dd>" if ld.get("question") else ""
        m_html = f"<dt>数据与方法</dt><dd>{esc(ld['method'])}</dd>" if ld.get("method") else ""
        fnd_val = ld.get("finding") or ld.get("abstract", "")
        f_html = f"<dt>核心发现</dt><dd>{esc(fnd_val)}</dd>" if fnd_val else ""
        imp_html = f"<dt>边际启示</dt><dd>{esc(ld['implication'])}</dd>" if ld.get("implication") else ""
        en_html = f"<div class='en-title'>{esc(t_en)}</div>" if t_en else ""
        fig_path = _resolve_lead_fig_path(ld, base_dir)
        if fig_path:
            fig_uri = chart_img_to_data_uri(fig_path, max_w=520, quality=60)
            fig_tag = _fig_source_label(ld.get("figure_source"))
            fig_cap = (ld.get("figure_caption") or "论文核心数据分析图").strip()
            fig_html = (
                f"<figure class='lead-fig-box'>"
                f"<img src='{fig_uri}' alt='{esc(fig_cap)}'>"
                f"<figcaption class='lead-fig-cap'><span class='fig-src-tag'>{esc(fig_tag)}</span>{esc(fig_cap)}</figcaption>"
                f"</figure>"
            )
        else:
            fig_html = ""
        leads_html.append(
            f"<article class='lead-card'>"
            f"<div class='lead-top'><span class='cat-badge'>{esc(cat)}</span>{link_btn}</div>"
            f"{topic_badges_html}"
            f"<h3>{esc(t_zh)}</h3>"
            f"{en_html}"
            f"<div class='meta'>{esc(ld.get('authors') or ld.get('author', ''))} ｜ {esc(ld.get('source', ''))}</div>"
            f"{rel_html}"
            f"{fig_html}"
            f"<dl class='lead-dl'>{q_html}{m_html}{f_html}{imp_html}</dl>"
            f"{socratic_html}"
            f"<div class='kws'>{kw_html}</div>"
            f"</article>"
        )

    # 4. 全量速览 HTML
    briefs_html = []
    for b in briefs:
        cat = b.get("category", "other")
        cat_name = CAT_LABELS.get(cat, "其他")
        t_zh = b.get("title_zh") or b.get("title", "")
        t_en = b.get("title_en", "")
        url = b.get("url", "")
        tags = b.get("tags", [])
        tags_html = "".join(f"<span class='tag'>{esc(t)}</span>" for t in tags)
        mt_list = [str(x).strip() for x in (b.get("matched_topics") or []) if str(x).strip()]
        has_topic = "1" if mt_list else "0"
        topic_badges_html = (
            "<div class='topic-badges'>"
            + "".join(f"<span class='topic-badge'>{esc(tp)}</span>" for tp in mt_list)
            + "</div>"
            if mt_list else ""
        )
        rel_note = (b.get("relevance_note") or "").strip()
        rel_html = (
            f"<div class='rel-note'><strong>选题关联：</strong>{esc(rel_note)}</div>"
            if (mt_list and rel_note) else ""
        )
        title_block = (
            f"<a href='{esc(url)}' target='_blank' rel='noopener'>{esc(t_zh)} ↗</a>"
            if url else esc(t_zh)
        )
        en_b_html = f"<div class='brief-en'>{esc(t_en)}</div>" if t_en else ""
        take_html = f"<div class='brief-take'>{esc(b['takeaway'])}</div>" if b.get("takeaway") else ""
        tags_wrap = f"<div class='brief-tags'>{tags_html}</div>" if tags_html else ""
        search_blob = (
            f"{t_zh} {t_en} {b.get('authors', '')} {b.get('source', '')} {b.get('takeaway', '')} "
            f"{' '.join(tags)} {' '.join(mt_list)} {rel_note}"
        ).lower()
        briefs_html.append(
            f"<div class='brief-item' data-cat='{esc(cat)}' data-topic='{has_topic}' data-q='{esc(search_blob)}'>"
            f"<div class='brief-head'>"
            f"<span class='brief-cat'>{esc(cat_name)}</span>"
            f"<span class='brief-src'>{esc(b.get('source', ''))}</span>"
            f"</div>"
            f"{topic_badges_html}"
            f"<div class='brief-title'>{title_block}</div>"
            f"{en_b_html}"
            f"<div class='brief-auth'>{esc(b.get('authors', ''))}</div>"
            f"{rel_html}"
            f"{take_html}"
            f"{tags_wrap}"
            f"</div>"
        )

    # 5. 底栏四格 HTML
    footer_html = "".join(
        f"<div class='fcol'><h4>❖ {esc(fc.get('title', ''))}</h4>"
        f"<p>{esc(fc.get('body', '')).replace(chr(10), '<br>')}</p></div>"
        for fc in C.get("footer_cols", [])
    )

    filter_btns = [f"<button class='fbtn active' data-filter='all'>全部 ({len(briefs)})</button>"]
    if tm_n > 0:
        btn_n = brief_topic_count if brief_topic_count > 0 else tm_n
        filter_btns.append(f"<button class='fbtn topic-btn' data-filter='topic'>定制选题（{btn_n}）</button>")
    for k, label in CAT_LABELS.items():
        if counts[k] > 0:
            filter_btns.append(f"<button class='fbtn' data-filter='{k}'>{esc(label)} ({counts[k]})</button>")

    mbox_topic_line = f"<div class='mred'>选题命中 {tm_n} 篇</div>" if tm_n > 0 else ""
    topic_empty_hint = (
        "<div id='topic-empty-hint' class='topic-empty-hint' style='display:none;'>"
        "本期命中的定制选题论文均已入选上方「重点精读」栏目。</div>"
        if tm_n > 0 else ""
    )

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>学术快报 · {esc(C.get('date_g', ''))} · {esc(C.get('issue', ''))}</title>
<style>
  :root {{
    --paper: #efe6cc;
    --paper-deep: #e6dab8;
    --card: #f5eedb;
    --ink: #281f14;
    --ink-mid: #4c3f2c;
    --muted: #75654b;
    --red: #a22e24;
    --rule: #4a3d2a;
    --rule-lt: #c0b08d;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 24px 14px 48px;
    background: #d8ccb0;
    color: var(--ink);
    font-family: "Songti SC", "STSong", "Noto Serif SC", "SimSun", Georgia, serif;
    line-height: 1.68;
  }}
  .sheet {{
    max-width: 1080px; margin: 0 auto;
    background: var(--paper);
    border: 1px solid #b5a582;
    box-shadow: 0 10px 32px rgba(40,31,20,.18);
    padding: 28px 34px 36px;
    position: relative;
  }}
  .masthead {{
    display: grid; grid-template-columns: 200px 1fr 200px;
    gap: 16px; align-items: center;
    padding-bottom: 14px;
    border-bottom: 4px double var(--rule);
  }}
  .mbox {{
    border: 1.5px solid var(--rule);
    background: var(--paper-deep);
    padding: 8px 10px; text-align: center; font-size: 13px;
  }}
  .mbox .mtitle {{ font-weight: 700; border-bottom: 1px solid var(--rule-lt); padding-bottom: 3px; margin-bottom: 4px; }}
  .mbox .mred {{ color: var(--red); font-weight: 700; }}
  .brand {{ text-align: center; }}
  .brand h1 {{
    margin: 0; font-size: 52px; letter-spacing: 10px; line-height: 1.1;
    font-family: "STXingkai", "Kaiti SC", "STKaiti", serif; font-weight: 600;
  }}
  .brand .en {{ font-size: 11px; letter-spacing: 2.5px; color: var(--muted); margin-top: 4px; font-family: Georgia, serif; }}
  .motto {{
    text-align: center; font-size: 15px; color: var(--ink-mid);
    padding: 8px 0; border-bottom: 1.5px solid var(--rule);
    font-family: "Kaiti SC", "STKaiti", serif; letter-spacing: 2px;
  }}
  .seal {{
    position: absolute; top: 122px; right: 44px;
    width: 48px; height: 48px; background: var(--red); color: #faf2dc;
    border: 2px solid #f2e8cc; outline: 2px solid var(--red);
    display: flex; align-items: center; justify-content: center;
    font-size: 15px; font-weight: 700; line-height: 1.05; text-align: center;
    writing-mode: vertical-rl; letter-spacing: 2px;
  }}
  .hero {{ padding: 18px 0 14px; border-bottom: 1px solid var(--rule-lt); }}
  .hero h2 {{ margin: 0 0 6px; font-size: 32px; line-height: 1.25; font-family: "PingFang SC", "SimHei", serif; }}
  .hero .sub {{ color: var(--muted); font-size: 17px; font-family: "Kaiti SC", "STKaiti", serif; }}
  .top-grid {{
    display: grid; grid-template-columns: 1.1fr 0.9fr; gap: 22px;
    padding: 18px 0; border-bottom: 2px solid var(--rule);
  }}
  .sec-title {{
    margin: 0 0 12px; font-size: 18px; padding-left: 10px;
    border-left: 4px solid var(--red); border-bottom: 1px solid var(--rule-lt);
    padding-bottom: 5px; font-family: "SimHei", sans-serif;
  }}
  .trend-item h4 {{ margin: 8px 0 3px; font-size: 15px; color: var(--ink); }}
  .trend-item p {{ margin: 0 0 8px; font-size: 14.5px; color: var(--ink-mid); }}
  .chart-box {{
    border: 1.5px solid var(--rule); background: var(--paper-deep);
    padding: 14px 16px;
  }}
  .illus-box {{
    border: 1.5px solid var(--rule); background: var(--paper-deep);
    padding: 8px; margin-bottom: 14px; text-align: center;
  }}
  .illus-box img {{
    width: 100%; height: auto; display: block;
    border: 1px solid var(--rule-lt);
  }}
  .illus-cap {{
    font-size: 12.5px; color: var(--muted); margin-top: 6px;
    font-family: "FangSong", "STFangsong", serif;
  }}
  .chart-box h4 {{ margin: 0 0 12px; text-align: center; font-size: 15px; border-bottom: 1px solid var(--rule-lt); padding-bottom: 6px; }}
  .bar-row {{ display: grid; grid-template-columns: 96px 1fr 44px; gap: 8px; align-items: center; margin: 9px 0; font-size: 13.5px; }}
  .bar-lbl {{ text-align: right; }}
  .bar-track {{ background: rgba(74,61,42,.12); height: 18px; border-left: 1.5px solid var(--rule); }}
  .bar-fill {{
    height: 100%; background: repeating-linear-gradient(45deg, #5a4932, #5a4932 5px, #705c40 5px, #705c40 9px);
  }}
  .bar-fill.top {{
    background: repeating-linear-gradient(45deg, var(--red), var(--red) 5px, #bd4237 5px, #bd4237 9px);
  }}
  .bar-val {{ font-family: Georgia, serif; font-weight: 700; font-size: 13px; }}
  .bar-val.top {{ color: var(--red); }}
  .chart-cap {{ text-align: center; font-size: 12px; color: var(--muted); margin-top: 10px; }}
  .leads-wrap {{ padding: 20px 0; border-bottom: 2px solid var(--rule); }}
  .leads-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 16px; }}
  .lead-card {{
    background: var(--card); border: 1px solid var(--rule-lt);
    border-top: 3px solid var(--rule); padding: 14px 16px;
    display: flex; flex-direction: column;
  }}
  .lead-top {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }}
  .cat-badge {{ font-size: 12px; background: var(--paper-deep); border: 1px solid var(--rule-lt); padding: 1px 7px; color: var(--ink-mid); }}
  .paper-link {{ font-size: 12.5px; color: var(--red); text-decoration: none; font-weight: 700; }}
  .paper-link:hover {{ text-decoration: underline; }}
  .lead-card h3 {{ margin: 2px 0; font-size: 18px; line-height: 1.35; }}
  .en-title {{ font-size: 13px; color: var(--muted); font-family: Georgia, serif; font-style: italic; margin-bottom: 4px; }}
  .meta {{ font-size: 12.5px; color: var(--muted); margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px dashed var(--rule-lt); }}
  .lead-dl {{ margin: 0; font-size: 13.8px; flex: 1; }}
  .lead-dl dt {{ font-weight: 700; color: var(--ink); margin-top: 6px; font-size: 13px; }}
  .lead-dl dd {{ margin: 1px 0 4px 0; color: var(--ink-mid); }}
  .kws {{ margin-top: 10px; padding-top: 8px; border-top: 1px dotted var(--rule-lt); display: flex; flex-wrap: wrap; gap: 6px; }}
  .kw {{ font-size: 12px; color: var(--red); background: rgba(162,46,36,.08); padding: 1px 7px; }}
  .lead-fig-box {{ margin: 8px 0 10px; padding: 6px; border: 1px solid var(--rule); background: #f2ead2; text-align: center; }}
  .lead-fig-box img {{ width: 100%; height: auto; display: block; border: 1px solid var(--rule-lt); }}
  .lead-fig-cap {{ font-size: 12px; color: var(--muted); margin-top: 5px; line-height: 1.45; font-family: "FangSong", "STFangsong", serif; }}
  .fig-src-tag {{ display: inline-block; margin-right: 5px; padding: 0 5px; font-size: 11px; color: #faf2dc; background: var(--rule); font-family: "SimHei", sans-serif; }}
  .topic-badges {{ display: flex; flex-wrap: wrap; gap: 5px; margin: 4px 0 5px; }}
  .topic-badge {{ font-size: 11.5px; color: #faf2dc; background: var(--red); padding: 1px 7px; font-weight: 700; letter-spacing: .3px; }}
  .rel-note {{ font-size: 12.8px; color: var(--ink-mid); background: rgba(162,46,36,.07); border-left: 3px solid var(--red); padding: 5px 9px; margin: 5px 0 7px; line-height: 1.55; }}
  .socratic-box {{ margin-top: 10px; padding: 9px 11px; border: 1px solid var(--rule); background: var(--paper-deep); }}
  .socratic-title {{ font-size: 12.8px; font-weight: 700; color: var(--red); margin-bottom: 5px; letter-spacing: .5px; }}
  .socratic-list {{ margin: 0; padding-left: 18px; font-size: 13px; color: var(--ink-mid); line-height: 1.62; }}
  .socratic-list li {{ margin-bottom: 4px; }}
  .socratic-list li:last-child {{ margin-bottom: 0; }}
  .fbtn.topic-btn {{ border-color: var(--red); color: var(--red); font-weight: 700; }}
  .fbtn.topic-btn.active {{ background: var(--red); color: #faf2dc; border-color: var(--red); }}
  .topic-empty-hint {{ margin-top: 10px; padding: 10px 14px; border: 1px dashed var(--rule-lt); background: var(--card); color: var(--muted); font-size: 13px; text-align: center; }}
  .briefs-wrap {{ padding: 20px 0; border-bottom: 3px double var(--rule); }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; margin-bottom: 14px; }}
  .filters {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .fbtn {{
    background: var(--paper-deep); border: 1px solid var(--rule-lt); color: var(--ink);
    padding: 5px 11px; font-size: 13px; cursor: pointer; font-family: inherit;
  }}
  .fbtn.active {{ background: var(--ink); color: var(--paper); border-color: var(--ink); }}
  .search {{
    padding: 5px 10px; border: 1px solid var(--rule); background: var(--card);
    color: var(--ink); font-size: 13px; min-width: 210px; font-family: inherit;
  }}
  .briefs-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }}
  .brief-item {{
    background: var(--card); border: 1px solid var(--rule-lt); padding: 11px 13px;
  }}
  .brief-item.hidden {{ display: none; }}
  .brief-head {{ display: flex; justify-content: space-between; font-size: 11.5px; color: var(--muted); margin-bottom: 4px; }}
  .brief-cat {{ color: var(--red); font-weight: 700; }}
  .brief-title {{ font-size: 15px; font-weight: 700; line-height: 1.35; }}
  .brief-title a {{ color: var(--ink); text-decoration: none; }}
  .brief-title a:hover {{ color: var(--red); text-decoration: underline; }}
  .brief-en {{ font-size: 12px; color: var(--muted); font-family: Georgia, serif; font-style: italic; margin-top: 2px; }}
  .brief-auth {{ font-size: 12.5px; color: var(--muted); margin: 3px 0 6px; }}
  .brief-take {{ font-size: 13.5px; color: var(--ink-mid); }}
  .brief-tags {{ margin-top: 7px; display: flex; flex-wrap: wrap; gap: 5px; }}
  .tag {{ font-size: 11.5px; color: var(--ink-mid); background: var(--paper-deep); padding: 1px 6px; border: 1px solid var(--rule-lt); }}
  .footer-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; padding-top: 16px; }}
  .fcol {{ border-right: 1px solid var(--rule-lt); padding-right: 12px; }}
  .fcol:last-child {{ border-right: none; padding-right: 0; }}
  .fcol h4 {{ margin: 0 0 6px; font-size: 15px; }}
  .fcol p {{ margin: 0; font-size: 13px; color: var(--ink-mid); }}
  .colophon {{ text-align: center; font-size: 12px; color: var(--muted); margin-top: 18px; padding-top: 10px; border-top: 1px solid var(--rule-lt); }}
  @media (max-width: 780px) {{
    .sheet {{ padding: 18px 16px; }}
    .masthead {{ grid-template-columns: 1fr; text-align: center; }}
    .seal {{ display: none; }}
    .top-grid, .footer-grid {{ grid-template-columns: 1fr; }}
    .fcol {{ border-right: none; border-bottom: 1px solid var(--rule-lt); padding: 0 0 10px; }}
  }}
</style>
</head>
<body>
<div class="sheet">
  <div class="seal">快报</div>
  <header class="masthead">
    <div class="mbox">
      <div class="mtitle">本 期 报 目</div>
      <div class="mred">收录 {st.get('total', len(leads) + len(briefs))} 篇 · 覆刊 {st.get('journals_updated', 0)} 种</div>
      <div>经金 {st.get('econ_fin', 0)} ｜ 管理 {st.get('mgmt', 0)}</div>
      <div>中文 {st.get('cn_top', 0)} ｜ WP {st.get('working_papers', 0)}</div>
      {mbox_topic_line}
    </div>
    <div class="brand">
      <h1>学术快报</h1>
      <div class="en">THE ACADEMIC CHRONICLE · ECON &amp; MGMT</div>
    </div>
    <div class="mbox">
      <div class="mtitle">{esc(C.get('date_g', ''))}</div>
      <div>{esc(C.get('weekday', ''))}</div>
      <div class="mred">{esc(C.get('issue', ''))}</div>
    </div>
  </header>
  <div class="motto">{esc(C.get('motto', ''))}</div>

  <section class="hero">
    <h2>{esc(C.get('headline', ''))}</h2>
    <div class="sub">{esc(C.get('headline_sub', ''))}</div>
  </section>

  <section class="top-grid">
    <div>
      <h3 class="sec-title">{esc(C.get('trend_title', '头版 · 跨刊趋势观察'))}</h3>
      {''.join(trend_html)}
    </div>
    <div>
      <figure class="illus-box" style="margin:0 0 14px;">
        <img src="{hero_uri}" alt="{esc(hero_caption)}">
        <figcaption class="illus-cap">{esc(hero_caption)}</figcaption>
      </figure>
      <div class="chart-box">
        <h4>{esc(chart.get('title', '本期学科与议题分布'))}</h4>
        {''.join(bars_html)}
        <div class="chart-cap">{esc(chart.get('caption', ''))}</div>
      </div>
    </div>
  </section>

  <section class="leads-wrap">
    <h3 class="sec-title">重点精读 · 深度拆解（全经管均衡）</h3>
    <div class="leads-grid">{''.join(leads_html)}</div>
  </section>

  <section class="briefs-wrap">
    <h3 class="sec-title">全量速览 · 可筛选检索</h3>
    <div class="toolbar">
      <div class="filters">{''.join(filter_btns)}</div>
      <input class="search" id="q" type="search" placeholder="搜索标题、作者、期刊或方法标签…">
    </div>
    <div class="briefs-grid" id="bgrid">{''.join(briefs_html)}</div>
    {topic_empty_hint}
  </section>

  <footer class="footer-grid">{footer_html}</footer>
  <div class="colophon">学术快报 · {esc(C.get('issue', ''))} · 每日北京时间八时排印 · 离线单文件可长期归档检索</div>
</div>
<script>
(function(){{
  var cur='all', qEl=document.getElementById('q'), items=Array.from(document.querySelectorAll('.brief-item'));
  var hintEl=document.getElementById('topic-empty-hint');
  function apply(){{
    var q=(qEl.value||'').trim().toLowerCase(), visible=0;
    items.forEach(function(el){{
      var okCat=(cur==='all'||(cur==='topic'?el.dataset.topic==='1':el.dataset.cat===cur));
      var okQ=(!q||el.dataset.q.indexOf(q)!==-1);
      var show=(okCat&&okQ);
      el.classList.toggle('hidden', !show);
      if(show) visible++;
    }});
    if(hintEl){{ hintEl.style.display=(cur==='topic'&&visible===0)?'block':'none'; }}
  }}
  document.querySelectorAll('.fbtn').forEach(function(btn){{
    btn.addEventListener('click', function(){{
      document.querySelectorAll('.fbtn').forEach(function(b){{ b.classList.remove('active'); }});
      btn.classList.add('active'); cur=btn.dataset.filter; apply();
    }});
  }});
  qEl.addEventListener('input', apply);
}})();
</script>
</body>
</html>
"""
    with open(out_html, "w", encoding="utf-8") as fh:
        fh.write(doc)
    return os.path.getsize(out_html)


def build_email_text(C, out_txt):
    """生成邮件正文精排纯文本（Gmail 自动将 URL 渲染为可点击超链接）。"""
    st = C.get("stats", {})
    leads = C.get("leads", [])
    briefs = C.get("briefs", [])
    topic_hits = collect_topic_matched_papers(C)
    tm_n = int(st.get("topic_matched") or 0) or len(topic_hits)
    active_topics = [str(x).strip() for x in (st.get("active_topics") or []) if str(x).strip()]
    topic_stat_suffix = f" ｜ 定制选题命中 {tm_n} 篇" if tm_n > 0 else ""

    lines = [
        "学 术 快 报（老报纸全经管均衡版）",
        f"{C.get('date_g', '')} · {C.get('weekday', '')} · {C.get('issue', '')}",
        f"本期报目：收录 {st.get('total', len(leads) + len(briefs))} 篇 ｜ 覆刊 {st.get('journals_updated', 0)} 种"
        f"（经金 {st.get('econ_fin', 0)} / 管理 {st.get('mgmt', 0)} / 中文 {st.get('cn_top', 0)} / WP {st.get('working_papers', 0)}）"
        f"{topic_stat_suffix}",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"【今日头条】{C.get('headline', '')}",
        f"  {C.get('headline_sub', '')}",
        "",
        "※ 附件含两份复古报版：① 老报纸头版 PNG（一眼速览）；② 可筛选检索的复古 HTML 全量版（支持按学科过滤）。",
        "",
    ]

    if topic_hits:
        lines.append(f"【定制选题直击 · 本期命中 {len(topic_hits)} 篇】")
        if active_topics:
            lines.append(f"  当前追踪选题：{' / '.join(active_topics)}")
        for h in topic_hits:
            t_tags = " ".join(f"[{tp}]" for tp in h["matched_topics"])
            kind_lbl = "【精读】" if h["kind"] == "lead" else ""
            lines.append(f"★ {t_tags} {kind_lbl}《{h['title']}》 ｜ {h['source']}")
            note = h["relevance_note"] or h["fallback_summary"]
            if note:
                lines.append(f"  关联说明：{note}")
            if h["url"]:
                lines.append(f"  原文链接：{h['url']}")
        lines.append("")

    lines.append(f"【{C.get('trend_title', '跨刊趋势观察')}】")
    for p in C.get("trend_paras") or C.get("mid_paras", []):
        if isinstance(p, dict):
            lines.append(f"■ {p.get('title', '')}：{p.get('body', '')}")
        else:
            lines.append(f"· {p}")

    lines += ["", "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━", "【重点精读 · 深度拆解】", ""]
    for idx, ld in enumerate(leads, 1):
        t_zh = ld.get("title_zh") or ld.get("title", "")
        t_en = ld.get("title_en", "")
        cat = ld.get("category", "")
        lines.append(f"{idx}. 〔{cat}〕{t_zh}" if cat else f"{idx}. {t_zh}")
        if t_en:
            lines.append(f"   {t_en}")
        lines.append(f"   作者与来源：{ld.get('authors') or ld.get('author', '')} ｜ {ld.get('source', '')}")
        mt_list = [str(x).strip() for x in (ld.get("matched_topics") or []) if str(x).strip()]
        if mt_list:
            lines.append(f"   命中选题：{' · '.join(mt_list)}")
            if (ld.get("relevance_note") or "").strip():
                lines.append(f"   选题关联：{ld['relevance_note'].strip()}")
        if ld.get("question"):
            lines.append(f"   核心问题：{ld['question']}")
        if ld.get("method"):
            lines.append(f"   数据与方法：{ld['method']}")
        if ld.get("finding") or ld.get("abstract"):
            lines.append(f"   核心发现：{ld.get('finding') or ld.get('abstract')}")
        if ld.get("implication"):
            lines.append(f"   边际启示：{ld['implication']}")
        if (ld.get("figure_caption") or "").strip():
            src_tag = _fig_source_label(ld.get("figure_source"))
            lines.append(f"   核心配图：[{src_tag}] {ld['figure_caption'].strip()}（详见 HTML 版内联图）")
        socratic_qs = [str(q).strip() for q in (ld.get("socratic_questions") or []) if str(q).strip()][:2]
        if socratic_qs:
            lines.append("   苏格拉底追问：")
            for q_idx, q_txt in enumerate(socratic_qs, 1):
                lines.append(f"     {q_idx}. {q_txt}")
        kws = ld.get("keywords", [])
        kw_s = " · ".join(kws) if isinstance(kws, list) else str(kws)
        if kw_s:
            lines.append(f"   关键词：{kw_s}")
        if ld.get("url"):
            lines.append(f"   原文链接：{ld['url']}")
        lines.append("")

    lines += ["━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━", "【全量速览 · 按学科分组】", ""]
    grouped = {k: [] for k in CAT_LABELS}
    other = []
    for b in briefs:
        c = b.get("category", "")
        if c in grouped:
            grouped[c].append(b)
        else:
            other.append(b)

    for k, label in CAT_LABELS.items():
        if not grouped[k]:
            continue
        lines.append(f"—— {label}（{len(grouped[k])} 篇）——")
        for b in grouped[k]:
            t_zh = b.get("title_zh") or b.get("title", "")
            t_en = b.get("title_en", "")
            tags = " ".join(f"[{t}]" for t in b.get("tags", []))
            title_line = f"· 《{t_zh}》" + (f" ({t_en})" if t_en else "") + (f" {tags}" if tags else "")
            lines.append(title_line)
            lines.append(f"  {b.get('authors', '')} ｜ {b.get('source', '')}")
            mt_list = [str(x).strip() for x in (b.get("matched_topics") or []) if str(x).strip()]
            if mt_list:
                lines.append(f"  命中选题：{' · '.join(mt_list)}")
                if (b.get("relevance_note") or "").strip():
                    lines.append(f"  选题关联：{b['relevance_note'].strip()}")
            if b.get("takeaway"):
                lines.append(f"  要点：{b['takeaway']}")
            if b.get("url"):
                lines.append(f"  链接：{b['url']}")
        lines.append("")

    if other:
        lines.append(f"—— 其他文献（{len(other)} 篇）——")
        for b in other:
            t_zh = b.get("title_zh") or b.get("title", "")
            lines.append(f"· 《{t_zh}》 —— {b.get('authors', '')} ｜ {b.get('source', '')}")
            if b.get("takeaway"):
                lines.append(f"  要点：{b['takeaway']}")
            if b.get("url"):
                lines.append(f"  链接：{b['url']}")
        lines.append("")

    fcols = C.get("footer_cols", [])
    if fcols:
        lines += ["━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━", "【今日学术微栏】"]
        for fc in fcols:
            body_1 = fc.get("body", "").replace("\n", " ")
            lines.append(f"❖ {fc.get('title', '')}：{body_1}")

    lines += [
        "",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"学术快报 · 每日清晨八时（北京时间）排印 · {C.get('issue', '')}",
    ]
    text = "\n".join(lines) + "\n"
    with open(out_txt, "w", encoding="utf-8") as fh:
        fh.write(text)
    return os.path.getsize(out_txt)


def export_inline_assets(C, base_dir):
    """导出供 Gmail CID 内联使用的独立图片：hero_inline.jpg（融纸复古主插画）与 chart_inline.png（复古铜版数据图）。"""
    hero_out = os.path.join(base_dir, "hero_inline.jpg")
    chart_out = os.path.join(base_dir, "chart_inline.png")

    # 1. 导出融纸后的复古主插画（宽 640px，16:10，内嵌复古双细框）
    hero_w, hero_h = 640, 384
    h_canvas = Image.new("RGB", (hero_w, hero_h), BG)
    hd = ImageDraw.Draw(h_canvas)
    hero_raw = C.get("hero_img", "")
    hero_path = ""
    if hero_raw:
        hero_path = hero_raw if os.path.isabs(hero_raw) else os.path.join(base_dir, hero_raw)
    draw_vintage_illustration(
        h_canvas, hd, 0, 0, hero_w - 1, hero_h - 1,
        hero_path, caption="", preserve_red=True, fallback_kind="hero"
    )
    h_canvas.save(hero_out, format="JPEG", quality=86, optimize=True)

    # 2. 导出独立的复古铜版议题分布图（宽 640px，高 360px）
    cw, ch = 640, 360
    c_canvas = Image.new("RGB", (cw, ch), BG)
    cd = ImageDraw.Draw(c_canvas)
    draw_vintage_chart(cd, 0, 0, cw - 1, ch - 1, C.get("chart", {}))
    c_canvas.convert("RGB").quantize(colors=48, dither=Image.Dither.NONE).save(chart_out, optimize=True)

    return hero_out, chart_out


def build_gmail_html(C, out_gmail_html, base_dir=None):
    """生成 100% 兼容 Gmail（桌面端+移动端）的原生 MIME HTML 邮件正文：
    纯 table 布局 + 全行内 CSS + CID 内联插画（cid:hero_illus / cid:topic_chart / cid:lead_fig_1..3），
    无需外部图床、无 JS、不依赖 <style> 块，打开邮件即见图文并茂老报纸版。
    """
    esc = html.escape
    leads = C.get("leads", [])
    briefs = C.get("briefs", [])
    st = C.get("stats", {})
    hero_caption = C.get("hero_caption", "图：本期头版核心学术议题意象（AI 复古铜版画）")
    asset_base = base_dir or os.path.dirname(os.path.abspath(out_gmail_html))

    font_serif = "'Songti SC','STSong','SimSun',Georgia,serif"
    font_head = "'STZhongsong','SimHei','PingFang SC',Georgia,serif"
    font_kai = "'STKaiti','Kaiti SC','KaiTi',Georgia,serif"
    font_brand = "'STXingkai','STKaiti','Kaiti SC',Georgia,serif"

    topic_hits = collect_topic_matched_papers(C)
    tm_n = int(st.get("topic_matched") or 0) or len(topic_hits)

    # ---- 定制选题直击（纯 table + 全行内 CSS，兼容 Gmail / QQ / 163 / Outlook）----
    if topic_hits:
        th_rows = []
        for idx_h, h in enumerate(topic_hits):
            badges_html = "".join(
                f"<span style='display:inline-block;padding:1px 6px;margin:0 5px 2px 0;"
                f"font-size:11px;font-weight:700;color:#faf2dc;background-color:#a22e24;'>{esc(tp)}</span>"
                for tp in h["matched_topics"]
            )
            kind_badge = (
                "<span style='display:inline-block;padding:1px 5px;margin:0 5px 2px 0;"
                "font-size:11px;color:#4c3f2c;background-color:#e6dab8;border:1px solid #c0b08d;'>精读</span>"
                if h["kind"] == "lead" else ""
            )
            title_html = (
                f"<a href='{esc(h['url'])}' target='_blank' style='color:#281f14;text-decoration:none;"
                f"border-bottom:1px solid #a22e24;'><strong>{esc(h['title'])}</strong> "
                f"<span style='color:#a22e24;font-size:12px;'>&nearr;</span></a>"
                if h["url"] else f"<strong>{esc(h['title'])}</strong>"
            )
            note_txt = h["relevance_note"] or h["fallback_summary"]
            note_html = (
                f"<div style='font-size:12.5px;color:#4c3f2c;line-height:1.62;margin-top:4px;font-family:{font_serif};'>"
                f"{esc(note_txt)}</div>"
                if note_txt else ""
            )
            border_b = "border-bottom:1px dashed #d3c29c;" if idx_h < len(topic_hits) - 1 else ""
            th_rows.append(
                f"<tr><td style='padding:9px 12px;{border_b}'>"
                f"<div style='font-size:14px;line-height:1.5;font-family:{font_head};'>"
                f"{badges_html}{kind_badge}{title_html}"
                f" <span style='font-size:12px;color:#75654b;font-weight:400;'>｜ {esc(h['source'])}</span>"
                f"</div>{note_html}</td></tr>"
            )
        topic_pin_block = (
            "\n  <!-- 定制选题直击 -->\n"
            "  <table width='100%' cellpadding='0' cellspacing='0' border='0' "
            "style='margin:14px 0 4px 0;border:1.5px solid #a22e24;background-color:#fdf7e7;border-collapse:collapse;'>\n"
            f"  <tr><td style='padding:7px 12px;background-color:#a22e24;color:#fdf8ec;font-size:13.5px;"
            f"font-weight:700;letter-spacing:1px;font-family:{font_head};'>"
            f"&#9733; 定制选题直击 &middot; 本期命中 {len(topic_hits)} 篇</td></tr>\n"
            f"  {''.join(th_rows)}\n"
            "  </table>\n"
            "  <!-- /定制选题直击 -->\n"
        )
    else:
        topic_pin_block = ""

    masthead_topic_line = (
        f"<div style='font-size:11px;font-weight:700;color:#a22e24;margin-top:2px;'>选题命中 {tm_n} 篇</div>"
        if tm_n > 0 else ""
    )

    # ---- 跨刊趋势观察段 ----
    trend_blocks = []
    for p in C.get("trend_paras") or C.get("mid_paras", []):
        if isinstance(p, dict):
            trend_blocks.append(
                f"<p style='margin:10px 0 4px 0;font-size:15px;font-weight:700;color:#281f14;font-family:{font_head};'>"
                f"&#9632; {esc(p.get('title', ''))}</p>"
                f"<p style='margin:0 0 10px 0;font-size:14.5px;line-height:1.75;color:#4c3f2c;font-family:{font_serif};'>"
                f"{esc(p.get('body', ''))}</p>"
            )
        else:
            trend_blocks.append(
                f"<p style='margin:0 0 10px 0;font-size:14.5px;line-height:1.75;color:#4c3f2c;font-family:{font_serif};'>"
                f"{esc(str(p))}</p>"
            )

    # ---- 重点精读卡片 ----
    lead_rows = []
    for idx_ld, ld in enumerate(leads, 1):
        cat = ld.get("category", "")
        t_zh = ld.get("title_zh") or ld.get("title", "")
        t_en = ld.get("title_en", "")
        url = ld.get("url", "")
        kws = ld.get("keywords", [])
        if isinstance(kws, str):
            kws = [k.strip() for k in kws.split("·") if k.strip()]
        kw_spans = " ".join(
            f"<span style='display:inline-block;margin:2px 4px 2px 0;padding:2px 8px;"
            f"font-size:12px;color:#a22e24;background-color:#efe1d4;border:1px solid #d9b9ad;'>{esc(k)}</span>"
            for k in kws
        )
        link_td = (
            f"<a href='{esc(url)}' target='_blank' style='display:inline-block;padding:3px 10px;"
            f"font-size:12px;font-weight:700;color:#faf2dc;background-color:#a22e24;text-decoration:none;'>直达原文 &nearr;</a>"
            if url else ""
        )
        en_line = (
            f"<div style='font-size:13px;font-style:italic;color:#75654b;font-family:Georgia,serif;margin:2px 0 4px 0;'>"
            f"{esc(t_en)}</div>"
            if t_en else ""
        )
        items_html = []
        for lbl, key in (("核心问题", "question"), ("数据与方法", "method"), ("核心发现", "finding"), ("边际启示", "implication")):
            val = ld.get(key) or (ld.get("abstract", "") if key == "finding" else "")
            if val:
                items_html.append(
                    f"<p style='margin:5px 0;font-size:14px;line-height:1.7;color:#4c3f2c;font-family:{font_serif};'>"
                    f"<strong style='color:#281f14;'>{lbl}：</strong>{esc(val)}</p>"
                )
        mt_list = [str(x).strip() for x in (ld.get("matched_topics") or []) if str(x).strip()]
        mt_spans = "".join(
            f"<!-- topic-chip:{esc(tp)} --><span style='display:inline-block;padding:2px 7px;margin-left:5px;font-size:11px;font-weight:700;"
            f"color:#faf2dc;background-color:#a22e24;'>{esc(tp)}</span><!-- /topic-chip -->"
            for tp in mt_list
        )
        rel_note = (ld.get("relevance_note") or "").strip()
        rel_box = (
            f"<!-- topic-rel:{esc('|'.join(mt_list))} --><div style='margin:0 0 8px 0;padding:6px 10px;background-color:#f3e7d0;"
            f"border-left:3px solid #a22e24;font-size:12.8px;line-height:1.6;color:#4c3f2c;font-family:{font_serif};'>"
            f"<strong style='color:#a22e24;'>选题关联：</strong>{esc(rel_note)}</div><!-- /topic-rel -->"
            if (mt_list and rel_note) else ""
        )
        socratic_qs = [str(q).strip() for q in (ld.get("socratic_questions") or []) if str(q).strip()][:2]
        if socratic_qs:
            sq_rows = "".join(
                f"<tr><td style='padding:3px 0;font-size:13px;line-height:1.65;color:#4c3f2c;font-family:{font_serif};'>"
                f"<strong style='color:#281f14;'>Q{qi}.</strong> {esc(qt)}</td></tr>"
                for qi, qt in enumerate(socratic_qs, 1)
            )
            socratic_box = (
                f"<table width='100%' cellpadding='0' cellspacing='0' border='0' "
                f"style='margin-top:10px;background-color:#ede2c4;border:1px solid #4a3d2a;border-collapse:collapse;'>"
                f"<tr><td style='padding:8px 11px;'>"
                f"<div style='font-size:12.5px;font-weight:700;color:#a22e24;margin-bottom:4px;"
                f"letter-spacing:0.6px;font-family:{font_head};'>&#9670; 苏格拉底追问</div>"
                f"<table width='100%' cellpadding='0' cellspacing='0' border='0'>{sq_rows}</table>"
                f"</td></tr></table>"
            )
            if mt_list:
                socratic_box = f"<!-- topic-socratic:{esc('|'.join(mt_list))} -->{socratic_box}<!-- /topic-socratic -->"
        else:
            socratic_box = ""
        fig_path = _resolve_lead_fig_path(ld, asset_base)
        if fig_path:
            fig_cid = f"lead_fig_{idx_ld}"
            fig_tag = _fig_source_label(ld.get("figure_source"))
            fig_cap = (ld.get("figure_caption") or "论文核心数据分析图").strip()
            fig_table = (
                f"<table width='100%' cellpadding='0' cellspacing='0' border='0' "
                f"style='margin:8px 0 10px 0;background-color:#f2ead2;border:1px solid #4a3d2a;border-collapse:collapse;'>"
                f"<tr><td align='center' style='padding:7px 7px 6px 7px;'>"
                f"<img src='cid:{fig_cid}' alt='{esc(fig_cap)}' width='580' "
                f"style='display:block;width:100%;max-width:580px;height:auto;border:1px solid #c0b08d;'>"
                f"<div style='font-size:11.5px;line-height:1.5;color:#75654b;margin-top:5px;font-family:{font_serif};'>"
                f"<span style='display:inline-block;padding:0 5px;margin-right:5px;font-size:10.5px;color:#faf2dc;background-color:#4a3d2a;'>{esc(fig_tag)}</span>"
                f"{esc(fig_cap)}</div>"
                f"</td></tr></table>"
            )
        else:
            fig_table = ""
        lead_rows.append(
            f"<table width='100%' cellpadding='0' cellspacing='0' border='0' "
            f"style='margin-bottom:14px;background-color:#f6efdc;border:1px solid #c5b48e;border-top:3px solid #4a3d2a;'>"
            f"<tr><td style='padding:14px 16px;'>"
            f"<table width='100%' cellpadding='0' cellspacing='0' border='0'><tr>"
            f"<td align='left'><span style='display:inline-block;padding:2px 8px;font-size:12px;color:#4c3f2c;"
            f"background-color:#e6dab8;border:1px solid #c0b08d;'>{esc(cat)}</span>{mt_spans}</td>"
            f"<td align='right'>{link_td}</td>"
            f"</tr></table>"
            f"<div style='margin:8px 0 2px 0;font-size:18px;font-weight:700;line-height:1.35;color:#281f14;font-family:{font_head};'>"
            f"{esc(t_zh)}</div>"
            f"{en_line}"
            f"<div style='font-size:12.5px;color:#75654b;padding-bottom:8px;margin-bottom:8px;border-bottom:1px dashed #c0b08d;'>"
            f"{esc(ld.get('authors') or ld.get('author', ''))} ｜ {esc(ld.get('source', ''))}</div>"
            f"{rel_box}"
            f"{fig_table}"
            f"{''.join(items_html)}"
            f"{socratic_box}"
            f"<div style='margin-top:8px;padding-top:6px;border-top:1px dotted #c5b48e;'>{kw_spans}</div>"
            f"</td></tr></table>"
        )

    # ---- 全量速览（按学科分节）----
    grouped = {k: [] for k in CAT_LABELS}
    other = []
    for b in briefs:
        c = b.get("category", "")
        if c in grouped:
            grouped[c].append(b)
        else:
            other.append(b)

    brief_sections = []
    for k, label in CAT_LABELS.items():
        rows = grouped[k]
        if not rows:
            continue
        item_trs = []
        for b in rows:
            t_zh = b.get("title_zh") or b.get("title", "")
            t_en = b.get("title_en", "")
            url = b.get("url", "")
            tags = b.get("tags", [])
            tag_spans = " ".join(
                f"<span style='display:inline-block;margin:2px 4px 0 0;padding:1px 6px;font-size:11px;"
                f"color:#4c3f2c;background-color:#e6dab8;border:1px solid #c5b48e;'>{esc(t)}</span>"
                for t in tags
            )
            title_link = (
                f"<a href='{esc(url)}' target='_blank' style='color:#281f14;text-decoration:none;border-bottom:1px solid #a22e24;'>"
                f"{esc(t_zh)} <span style='color:#a22e24;font-size:12px;'>&nearr;</span></a>"
                if url else esc(t_zh)
            )
            en_b = (
                f"<div style='font-size:12px;font-style:italic;color:#75654b;font-family:Georgia,serif;margin-top:2px;'>"
                f"{esc(t_en)}</div>"
                if t_en else ""
            )
            take = (
                f"<div style='font-size:13.5px;line-height:1.65;color:#4c3f2c;margin-top:4px;font-family:{font_serif};'>"
                f"{esc(b['takeaway'])}</div>"
                if b.get("takeaway") else ""
            )
            mt_list = [str(x).strip() for x in (b.get("matched_topics") or []) if str(x).strip()]
            mt_div = (
                "<div style='margin-bottom:4px;'>"
                + "".join(
                    f"<!-- topic-chip:{esc(tp)} --><span style='display:inline-block;padding:1px 6px;margin:0 4px 2px 0;font-size:11px;"
                    f"font-weight:700;color:#faf2dc;background-color:#a22e24;'>{esc(tp)}</span><!-- /topic-chip -->"
                    for tp in mt_list
                )
                + "</div>"
                if mt_list else ""
            )
            rel_note = (b.get("relevance_note") or "").strip()
            rel_div = (
                f"<!-- topic-rel:{esc('|'.join(mt_list))} --><div style='margin-top:4px;padding:4px 8px;background-color:#f3e7d0;"
                f"border-left:3px solid #a22e24;font-size:12.5px;line-height:1.55;color:#4c3f2c;font-family:{font_serif};'>"
                f"<strong style='color:#a22e24;'>选题关联：</strong>{esc(rel_note)}</div><!-- /topic-rel -->"
                if (mt_list and rel_note) else ""
            )
            tag_div = f"<div style='margin-top:5px;'>{tag_spans}</div>" if tag_spans else ""
            item_trs.append(
                f"<tr><td style='padding:10px 12px;background-color:#f6efdc;border-bottom:1px dashed #c5b48e;'>"
                f"{mt_div}"
                f"<div style='font-size:15px;font-weight:700;line-height:1.4;font-family:{font_head};'>{title_link}</div>"
                f"{en_b}"
                f"<div style='font-size:12px;color:#75654b;margin-top:2px;'>"
                f"{esc(b.get('authors', ''))} ｜ <strong style='color:#4c3f2c;'>{esc(b.get('source', ''))}</strong></div>"
                f"{rel_div}"
                f"{take}"
                f"{tag_div}"
                f"</td></tr>"
            )
        brief_sections.append(
            f"<div style='margin:14px 0 6px 0;font-size:14px;font-weight:700;color:#a22e24;"
            f"border-bottom:1px solid #c0b08d;padding-bottom:4px;font-family:{font_head};'>"
            f"&#9670; {esc(label)}（{len(rows)} 篇）</div>"
            f"<table width='100%' cellpadding='0' cellspacing='0' border='0' style='border:1px solid #c5b48e;'>"
            f"{''.join(item_trs)}</table>"
        )

    # ---- 底栏四格（2x2 表格，手机与桌面 Gmail 均完美适配）----
    fcols = C.get("footer_cols", [])
    footer_rows = []
    for i in range(0, len(fcols), 2):
        pair = fcols[i:i + 2]
        tds = []
        for fc in pair:
            body_html = esc(fc.get("body", "")).replace("\n", "<br>")
            tds.append(
                f"<td width='50%' valign='top' style='padding:10px 12px;background-color:#e8ddb9;border:1px solid #c5b48e;'>"
                f"<div style='font-size:14px;font-weight:700;color:#281f14;margin-bottom:5px;font-family:{font_head};'>"
                f"<span style='color:#a22e24;'>&#9670;</span> {esc(fc.get('title', ''))}</div>"
                f"<div style='font-size:13px;line-height:1.65;color:#4c3f2c;font-family:{font_serif};'>{body_html}</div>"
                f"</td>"
            )
        if len(tds) == 1:
            tds.append("<td width='50%'></td>")
        footer_rows.append(f"<tr>{''.join(tds)}</tr>")

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN" xmlns="http://www.w3.org/1999/xhtml">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<title>学术快报 · {esc(C.get('date_g', ''))}</title>
</head>
<body style="margin:0;padding:0;background-color:#d8ccb0;color:#281f14;font-family:{font_serif};-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%;">
<table width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#d8ccb0;padding:18px 8px;border-collapse:collapse;">
<tr><td align="center">
<!--[if mso]><table width="680" cellpadding="0" cellspacing="0" border="0" align="center"><tr><td><![endif]-->
<table width="680" cellpadding="0" cellspacing="0" border="0" style="max-width:680px;width:100%;background-color:#efe6cc;border:1px solid #b5a582;border-collapse:collapse;">
<tr><td style="padding:22px 24px 26px 24px;">

  <!-- 报头三栏 -->
  <table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-bottom:4px double #4a3d2a;padding-bottom:12px;">
  <tr>
    <td width="27%" valign="middle" align="center" style="background-color:#e6dab8;border:1px solid #4a3d2a;padding:7px 6px;">
      <div style="font-size:12px;font-weight:700;color:#281f14;border-bottom:1px solid #c0b08d;padding-bottom:3px;margin-bottom:4px;font-family:{font_head};">本 期 报 目</div>
      <div style="font-size:12px;font-weight:700;color:#a22e24;">收录 {st.get('total', len(leads) + len(briefs))} 篇 · 覆刊 {st.get('journals_updated', 0)} 种</div>
      <div style="font-size:11px;color:#4c3f2c;margin-top:2px;">经金 {st.get('econ_fin', 0)} ｜ 管理 {st.get('mgmt', 0)}</div>
      <div style="font-size:11px;color:#4c3f2c;">中文 {st.get('cn_top', 0)} ｜ WP {st.get('working_papers', 0)}</div>
      {masthead_topic_line}
    </td>
    <td width="46%" valign="middle" align="center" style="padding:0 8px;">
      <div style="font-size:40px;font-weight:700;letter-spacing:6px;line-height:1.15;color:#281f14;font-family:{font_brand};">学术快报</div>
      <div style="font-size:10px;letter-spacing:1.8px;color:#75654b;font-family:Georgia,serif;margin-top:4px;">THE ACADEMIC CHRONICLE &middot; ECON &amp; MGMT</div>
    </td>
    <td width="27%" valign="middle" align="center" style="background-color:#e6dab8;border:1px solid #4a3d2a;padding:7px 6px;">
      <div style="font-size:12.5px;font-weight:700;color:#281f14;border-bottom:1px solid #c0b08d;padding-bottom:3px;margin-bottom:4px;font-family:{font_head};">{esc(C.get('date_g', ''))}</div>
      <div style="font-size:11px;color:#4c3f2c;">{esc(C.get('weekday', ''))}</div>
      <div style="font-size:12px;font-weight:700;color:#a22e24;margin-top:3px;">{esc(C.get('issue', ''))}</div>
    </td>
  </tr>
  </table>

  <!-- 口号 + 朱红方章 -->
  <table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-bottom:1.5px solid #4a3d2a;">
  <tr>
    <td align="center" style="padding:8px 0;font-size:14px;color:#4c3f2c;letter-spacing:1.5px;font-family:{font_kai};">
      {esc(C.get('motto', ''))}
    </td>
    <td width="46" align="right" valign="middle" style="padding:4px 0;">
      <span style="display:inline-block;background-color:#a22e24;color:#faf2dc;font-size:12px;font-weight:700;padding:3px 6px;border:1px solid #f2e8cc;letter-spacing:1px;">快报</span>
    </td>
  </tr>
  </table>
{topic_pin_block}
  <!-- 头条大标题 -->
  <div style="padding:16px 0 12px 0;border-bottom:1px solid #c0b08d;">
    <div style="font-size:26px;font-weight:700;line-height:1.3;color:#281f14;font-family:{font_head};">{esc(C.get('headline', ''))}</div>
    <div style="font-size:15px;line-height:1.5;color:#75654b;margin-top:6px;font-family:{font_kai};">{esc(C.get('headline_sub', ''))}</div>
  </div>

  <!-- AI 复古铜版主插画（CID 内联，打开邮件直接可见） -->
  <table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:16px 0 14px 0;">
  <tr><td align="center" style="background-color:#e6dab8;border:1px solid #4a3d2a;padding:8px;">
    <img src="cid:hero_illus" alt="{esc(hero_caption)}" width="612" style="display:block;width:100%;max-width:612px;height:auto;border:0;">
    <div style="font-size:12px;color:#75654b;margin-top:6px;font-family:{font_serif};">{esc(hero_caption)}</div>
  </td></tr>
  </table>

  <!-- 头版 · 跨刊趋势观察 -->
  <div style="margin:16px 0 10px 0;padding:0 0 5px 10px;border-left:4px solid #a22e24;border-bottom:1px solid #c0b08d;font-size:17px;font-weight:700;color:#281f14;font-family:{font_head};">
    {esc(C.get('trend_title', '头版 · 跨刊趋势观察'))}
  </div>
  {''.join(trend_blocks)}

  <!-- 复古铜版议题分布图（CID 内联） -->
  <table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:14px 0 18px 0;">
  <tr><td align="center">
    <img src="cid:topic_chart" alt="本期经管议题分布" width="612" style="display:block;width:100%;max-width:612px;height:auto;border:0;">
  </td></tr>
  </table>

  <!-- 重点精读 · 深度拆解 -->
  <div style="margin:18px 0 12px 0;padding:0 0 5px 10px;border-left:4px solid #a22e24;border-bottom:1px solid #c0b08d;font-size:17px;font-weight:700;color:#281f14;font-family:{font_head};">
    重点精读 · 深度拆解（全经管均衡）
  </div>
  {''.join(lead_rows)}

  <!-- 全量速览 · 按学科分组 -->
  <div style="margin:20px 0 10px 0;padding:0 0 5px 10px;border-left:4px solid #a22e24;border-bottom:1px solid #c0b08d;font-size:17px;font-weight:700;color:#281f14;font-family:{font_head};">
    全量速览 · 按学科直达原文
  </div>
  {''.join(brief_sections)}

  <!-- 底栏四格学术微栏 -->
  <div style="margin:20px 0 10px 0;padding:0 0 5px 10px;border-left:4px solid #a22e24;border-bottom:1px solid #c0b08d;font-size:16px;font-weight:700;color:#281f14;font-family:{font_head};">
    今日学术微栏
  </div>
  <table width="100%" cellpadding="0" cellspacing="6" border="0" style="border-collapse:separate;">
    {''.join(footer_rows)}
  </table>

  <!-- 报尾版权行 -->
  <div style="margin-top:18px;padding-top:10px;border-top:2px double #4a3d2a;text-align:center;font-size:12px;color:#75654b;line-height:1.6;">
    学术快报 &middot; {esc(C.get('issue', ''))} &middot; 每日北京时间八时排印<br>
    附件同时收录整版老报纸头版 PNG（便于收藏转发）与离线交互检索 HTML 版
  </div>

</td></tr>
</table>
<!--[if mso]></td></tr></table><![endif]-->

</td></tr>
</table>
</body>
</html>
"""
    with open(out_gmail_html, "w", encoding="utf-8") as fh:
        fh.write(doc)
    return os.path.getsize(out_gmail_html)


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(base, "newspaper_content.json"), encoding="utf-8") as fh:
        C = json.load(fh)

    def resolve(key, default_name):
        p = C.get(key) or default_name
        return p if os.path.isabs(p) else os.path.join(base, p)

    out_png = resolve("out_png", C.get("out", "newspaper_today.png"))
    out_html = resolve("out_html", "briefing_today.html")
    out_txt = resolve("out_txt", "email_today.txt")
    out_gmail_html = resolve("out_gmail_html", "email_gmail.html")

    # 严格学术严谨模式：仅从公开 PDF / 同名公开预印本提取论文真实原始数据分析图，严禁重绘或臆造
    lead_figs = paper_figures.ensure_lead_figures(C, base, fetch_pdf=True)
    with open(os.path.join(base, "newspaper_content.json"), "w", encoding="utf-8") as fh:
        json.dump(C, fh, ensure_ascii=False, indent=2)

    # 严格公开脱敏产物（P1-1）：供官网 docs/data/latest.json 与 docs/assets/newspaper_sample.png 使用，
    # 确保任何个人定制选题、关联理由与定向追问绝不进入公开仓库或样报图
    pub_C = sanitize_public_edition(C)
    out_pub_json = os.path.join(base, "newspaper_public.json")
    out_pub_png = os.path.join(base, "newspaper_public.png")
    with open(out_pub_json, "w", encoding="utf-8") as fh:
        json.dump(pub_C, fh, ensure_ascii=False, indent=2)

    html_sz = build_html_edition(C, out_html, base)
    gmail_html_sz = build_gmail_html(C, out_gmail_html, base_dir=base)
    txt_sz = build_email_text(C, out_txt)
    hero_inline, chart_inline = export_inline_assets(C, base)
    # 留出余量，确保 PNG + HTML <= 520 KB（532,480 bytes；以 518,000 bytes 为目标严格留足余量）
    png_budget = max(518_000 - html_sz, 180_000)
    png_sz, dims = build_newspaper_png(C, out_png, base, max_bytes=png_budget)
    pub_png_sz, _ = build_newspaper_png(pub_C, out_pub_png, base, max_bytes=png_budget)

    total_att = png_sz + html_sz
    print(f"PNG       : {out_png} ({png_sz:,} bytes, {dims[0]}x{dims[1]})")
    print(f"PNG(pub)  : {out_pub_png} ({pub_png_sz:,} bytes)")
    print(f"JSON(pub) : {out_pub_json}")
    print(f"HTML(off) : {out_html} ({html_sz:,} bytes)")
    print(f"HTML(mail): {out_gmail_html} ({gmail_html_sz:,} bytes)")
    print(f"CID HERO  : {hero_inline} ({os.path.getsize(hero_inline):,} bytes)")
    print(f"CID CHART : {chart_inline} ({os.path.getsize(chart_inline):,} bytes)")
    for idx_f, fpath, fsrc, _ in lead_figs:
        print(f"CID LEAD{idx_f} : {fpath} ({os.path.getsize(fpath):,} bytes, source={fsrc})")
    print(f"TXT       : {out_txt} ({txt_sz:,} bytes)")
    print(f"TOTAL ATTACHMENTS (PNG+HTML): {total_att:,} bytes / 532,480 bytes (520 KB) limit")
    if total_att > 520 * 1024:
        raise SystemExit("ERROR: Combined attachments exceed 520 KB limit!")


if __name__ == "__main__":
    main()
