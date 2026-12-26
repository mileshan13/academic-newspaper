# -*- coding: utf-8 -*-
"""论文原始数据分析图提取引擎（严格学术严谨版：只提取真实 PDF 原图，严禁重绘或臆造）测试套件。"""
import datetime
import os
import sys
import tempfile
import unittest
from unittest import mock

import pymupdf as fitz
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import fetch_and_summarize as fas
import newspaper_gen as ngen
import paper_figures as pf
import send_briefing as sb


def _make_synthetic_paper_pdf_bytes():
    """用 PyMuPDF 构造一份含真实矢量数据分析图（Event Study 折线+置信区间）与 Figure 1 图注的模拟学术 PDF。"""
    doc = fitz.open()
    p0 = doc.new_page(width=595, height=842)
    p0.insert_text((72, 120), "Human-AI Delegation and Organizational Accountability", fontsize=18)
    p0.insert_text((72, 160), "Jane Doe and John Smith (2026)", fontsize=12)

    p1 = doc.new_page(width=595, height=842)
    shape = p1.new_shape()
    shape.draw_line(fitz.Point(100, 120), fitz.Point(100, 320))
    shape.draw_line(fitz.Point(100, 320), fitz.Point(490, 320))
    shape.finish(color=(0, 0, 0), width=1.6, closePath=False)
    for gy in (160, 200, 240, 280):
        shape.draw_line(fitz.Point(100, gy), fitz.Point(490, gy))
    shape.finish(color=(0.75, 0.75, 0.75), width=0.6, closePath=False)
    pts_red = [(130, 250), (190, 245), (250, 248), (310, 210), (370, 175), (430, 150)]
    for i in range(len(pts_red) - 1):
        shape.draw_line(fitz.Point(*pts_red[i]), fitz.Point(*pts_red[i + 1]))
    for px, py in pts_red:
        shape.draw_circle(fitz.Point(px, py), 4.0)
        shape.draw_line(fitz.Point(px, py - 14), fitz.Point(px, py + 14))
    shape.finish(color=(0.82, 0.14, 0.14), width=2.0, closePath=False)
    pts_blue = [(130, 252), (190, 255), (250, 250), (310, 248), (370, 244), (430, 246)]
    for i in range(len(pts_blue) - 1):
        shape.draw_line(fitz.Point(*pts_blue[i]), fitz.Point(*pts_blue[i + 1]))
    for px, py in pts_blue:
        shape.draw_rect(fitz.Rect(px - 3, py - 3, px + 3, py + 3))
    shape.finish(color=(0.12, 0.35, 0.75), width=1.8, closePath=False)
    shape.commit()

    p1.insert_text((100, 108), "Dynamic Event Study Estimates (Treatment vs. Control)", fontsize=11)
    for idx, yr in enumerate(["t-3", "t-2", "t-1", "t0", "t+1", "t+2"]):
        p1.insert_text((122 + idx * 60, 336), yr, fontsize=9)
    p1.insert_text(
        (90, 365),
        "Figure 1: Dynamic Event Study Effect of AI Adoption on Worker Productivity",
        fontsize=11,
    )
    p1.insert_text((90, 460), "Table 1: Baseline Summary Statistics of Sample Firms", fontsize=11)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _make_text_only_pdf_bytes():
    """仅含文字与 Table 1、不含任何 Figure 插图的 PDF。"""
    doc = fitz.open()
    p0 = doc.new_page(width=595, height=842)
    p0.insert_text((72, 120), "Theoretical Model of Banking Fragility", fontsize=16)
    p0.insert_text((72, 200), "Table 1: Summary Statistics", fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


class TestPaperFiguresStrictRigor(unittest.TestCase):
    def test_extract_original_vector_figure_and_light_paper_tone(self):
        pdf_bytes = _make_synthetic_paper_pdf_bytes()
        with tempfile.TemporaryDirectory() as tmpdir:
            out_img = os.path.join(tmpdir, "lead_fig_1.jpg")
            saved, caption = pf.extract_best_figure_from_pdf_bytes(pdf_bytes, out_img)
            self.assertEqual(saved, out_img)
            self.assertTrue(os.path.exists(out_img))
            self.assertIn("原图摘自原文 Fig. 1", caption)
            self.assertIn("Dynamic Event Study", caption)

            im = Image.open(out_img).convert("RGB")
            self.assertGreater(im.width, 250)
            self.assertGreater(im.height, 120)
            # 轻度融纸：背景为暖新闻纸色（R > B），而非刺眼纯白
            r, g, b = im.getpixel((4, 4))
            self.assertLess(b, r)
            self.assertGreater(r, 215)

    def test_no_synthetic_chart_when_paywalled_or_no_figure(self):
        """严格学术严谨：付费墙无公开 PDF 或 PDF 中无 Figure 时，必须返回空，绝不自行绘图！"""
        text_only_pdf = _make_text_only_pdf_bytes()
        with tempfile.TemporaryDirectory() as tmpdir:
            # Case 1: PDF 中无 Figure
            out_img = os.path.join(tmpdir, "no_fig.jpg")
            saved, caption = pf.extract_best_figure_from_pdf_bytes(text_only_pdf, out_img)
            self.assertIsNone(saved)
            self.assertEqual(caption, "")
            self.assertFalse(os.path.exists(out_img))

            # Case 2: 付费墙论文（无 pdf_url / 无公开预印本）-> prepare_lead_figure 必须返回空，不生成任何图片
            paywalled_lead = {
                "title_zh": "付费墙论文无公开PDF",
                "title_en": "Paywalled Empirical Study Without Open Access PDF",
                "authors": "Alice Lee · Bob Chen",
                "question": "某核心问题",
                "method": "双重差分",
                "finding": "效率提升 18.5%，成本下降 7.2%。",
            }
            path, src, cap = pf.prepare_lead_figure(
                paywalled_lead, 1, tmpdir, fetch_pdf=False, allow_preprint_lookup=False
            )
            self.assertIsNone(path)
            self.assertEqual(src, "")
            self.assertEqual(cap, "")
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "lead_fig_1.jpg")))

    def test_oa_preprint_lookup_requires_exact_title_and_author_match(self):
        lead = {
            "title_en": "Human-AI Delegation and Organizational Accountability",
            "authors": "Jane Doe · John Smith",
        }
        fake_resp = {
            "results": [
                # Wrong title -> must reject
                {
                    "title": "Human-AI Delegation in Healthcare",
                    "authorships": [{"author": {"display_name": "Jane Doe"}}],
                    "best_oa_location": {"pdf_url": "https://wrong-title.org/a.pdf"},
                },
                # Exact title, wrong author -> must reject
                {
                    "title": "Human-AI Delegation and Organizational Accountability",
                    "authorships": [{"author": {"display_name": "Completely Different"}}],
                    "best_oa_location": {"pdf_url": "https://wrong-author.org/b.pdf"},
                },
                # Exact title + matching surname -> accept!
                {
                    "title": "Human-AI Delegation and Organizational Accountability",
                    "authorships": [{"author": {"display_name": "Jane M. Doe"}}],
                    "locations": [{"pdf_url": "https://arxiv.org/pdf/2612.12345.pdf"}],
                },
            ]
        }
        with mock.patch.object(pf, "_http_get_json", return_value=fake_resp):
            found = pf.find_oa_preprint_pdf_url(lead)
        self.assertEqual(found, "https://arxiv.org/pdf/2612.12345.pdf")

    def test_doi_landing_page_figure_extraction_and_junk_filtering(self):
        """测试从 DOI 原文落地页提取公开 <figure> 原图，同时严格过滤封面/Logo/表格与暗底图片。"""
        sample_html = """
        <html><body>
          <img src="/assets/journal-cover.jpg" alt="Journal Cover" class="journal-cover" />
          <img src="/assets/publisher-logo.png" alt="Logo" />
          <figure>
            <img src="/assets/table1.png" alt="Table 1 Summary Statistics" />
            <figcaption>Table 1: Summary Statistics of Firms</figcaption>
          </figure>
          <figure class="c-article-section__figure">
            <img data-high-res-src="/media/full/fig1_event_study.png" src="/media/thumb/fig1.png" alt="Figure 1" />
            <figcaption>Figure 1: Dynamic Event Study Effect of Algorithmic Management on Output</figcaption>
          </figure>
        </body></html>
        """
        cands = pf.parse_doi_page_figure_candidates(sample_html, "https://link.springer.com/article/10.1057/test")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0][1], "https://link.springer.com/media/full/fig1_event_study.png")
        self.assertEqual(cands[0][2], "1")

        # 构造一张真实的白底折线图 PNG 字节 vs 一张深色照片封面 PNG 字节
        import io
        from PIL import ImageDraw

        chart_im = Image.new("RGB", (520, 280), (255, 255, 255))
        cd = ImageDraw.Draw(chart_im)
        cd.line([(50, 30), (50, 240), (480, 240)], fill=(0, 0, 0), width=2)
        cd.line([(70, 200), (180, 180), (300, 120), (440, 70)], fill=(200, 35, 35), width=3)
        cd.line([(70, 205), (180, 210), (300, 202), (440, 208)], fill=(30, 90, 195), width=2)
        buf_chart = io.BytesIO()
        chart_im.save(buf_chart, format="PNG")
        chart_bytes = buf_chart.getvalue()

        dark_cover = Image.new("RGB", (520, 280), (25, 35, 55))
        buf_dark = io.BytesIO()
        dark_cover.save(buf_dark, format="PNG")
        dark_bytes = buf_dark.getvalue()

        with tempfile.TemporaryDirectory() as tmpdir:
            out_img = os.path.join(tmpdir, "doi_fig.jpg")
            # 深色封面图应被 _light_canvas_ratio 过滤掉
            with mock.patch.object(pf, "_fetch_html_page", return_value=(sample_html, "https://link.springer.com/article/10.1057/test")):
                with mock.patch.object(pf, "_download_image_bytes", return_value=dark_bytes):
                    saved_bad, _ = pf.extract_best_figure_from_doi_page("https://doi.org/10.1057/test", out_img)
            self.assertIsNone(saved_bad)

            # 真实白底数据图应被成功提取并轻度融纸
            with mock.patch.object(pf, "_fetch_html_page", return_value=(sample_html, "https://link.springer.com/article/10.1057/test")):
                with mock.patch.object(pf, "_download_image_bytes", return_value=chart_bytes):
                    saved_ok, cap = pf.extract_best_figure_from_doi_page("https://doi.org/10.1057/test", out_img)
            self.assertEqual(saved_ok, out_img)
            self.assertIn("DOI 原文页 Fig. 1", cap)
            self.assertTrue(os.path.exists(out_img))

    def test_doi_picture_source_citation_pdf_and_crossref_resolution(self):
        """测试 DOI 页 <picture><source srcset> 解析、citation_pdf_url 提取与 Crossref/OpenAlex 精确 DOI 查询。"""
        html_pic_and_meta = """
        <html><head>
          <meta name="citation_pdf_url" content="https://academic.oup.com/qje/article-pdf/141/1/1/test.pdf" />
        </head><body>
          <figure>
            <picture>
              <source srcset="/media/small.png 300w, /media/lw685/fig2_trend.png 685w" />
              <img src="/media/small.png" alt="Figure 2" />
            </picture>
            <figcaption>Figure 2: Long-Run Trend in Firm Markups</figcaption>
          </figure>
        </body></html>
        """
        cands = pf.parse_doi_page_figure_candidates(html_pic_and_meta, "https://academic.oup.com/qje/article/141/1/1")
        self.assertGreaterEqual(len(cands), 1)
        self.assertEqual(cands[0][1], "https://academic.oup.com/media/lw685/fig2_trend.png")

        pdf_meta = pf.extract_pdf_url_from_doi_html(html_pic_and_meta, "https://academic.oup.com/qje/article/141/1/1")
        self.assertEqual(pdf_meta, "https://academic.oup.com/qje/article-pdf/141/1/1/test.pdf")

        # 若 DOI 页无 <img> 但有 citation_pdf_url，自动用 PyMuPDF 提取该 DOI 官方全文 PDF 的矢量原图
        html_meta_only = '<html><head><meta name="citation_pdf_url" content="/content/pdf/10.1257/aer.test.pdf" /></head><body>No inline figs</body></html>'
        pdf_bytes = _make_synthetic_paper_pdf_bytes()
        with tempfile.TemporaryDirectory() as tmpdir:
            out_img = os.path.join(tmpdir, "doi_pdf_fig.jpg")
            with mock.patch.object(pf, "_fetch_html_page", return_value=(html_meta_only, "https://www.aeaweb.org/articles?id=10.1257/aer.test")):
                with mock.patch.object(pf, "_download_pdf_bytes", return_value=pdf_bytes):
                    saved, cap = pf.extract_best_figure_from_doi_page("https://doi.org/10.1257/aer.test", out_img)
            self.assertEqual(saved, out_img)
            self.assertIn("DOI 全文 PDF Fig. 1", cap)

        # 精确 DOI 提取 + Crossref / OpenAlex 公开注册元数据解析
        self.assertEqual(
            pf.extract_doi_from_lead({"url": "https://doi.org/10.1257/aer.20250001"}),
            "10.1257/aer.20250001",
        )
        def _fake_json(url, timeout=14):
            if "api.openalex.org" in url:
                return {"best_oa_location": {"pdf_url": "https://oa.example.org/aer.pdf"}}
            return {
                "message": {
                    "link": [
                        {"URL": "https://www.aeaweb.org/articles/pdf/doi/10.1257/aer.20250001", "content-type": "application/pdf"}
                    ]
                }
            }
        with mock.patch.object(pf, "_http_get_json", side_effect=_fake_json):
            urls = pf.resolve_doi_pdf_urls("10.1257/aer.20250001")
        self.assertEqual(
            urls,
            [
                "https://oa.example.org/aer.pdf",
                "https://www.aeaweb.org/articles/pdf/doi/10.1257/aer.20250001",
            ],
        )

    def test_openalex_pdf_url_capture_and_partial_lead_rendering(self):
        """测试 OpenAlex locations[] pdf_url 捕获，以及「1 篇有真实原图 + 2 篇付费墙纯文字」的端到端渲染。"""
        work = {
            "best_oa_location": {},
            "primary_location": {"pdf_url": None},
            "locations": [{"pdf_url": "https://repo.example.edu/paper.pdf"}],
        }
        self.assertEqual(fas._extract_openalex_pdf_url(work), "https://repo.example.edu/paper.pdf")

        pdf_bytes = _make_synthetic_paper_pdf_bytes()
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_file = os.path.join(tmpdir, "oa_paper.pdf")
            with open(pdf_file, "wb") as fh:
                fh.write(pdf_bytes)

            edition = {
                "date_g": "2026年12月25日",
                "date_iso": "2026-12-25",
                "weekday": "星期五 · 丙午年仲冬",
                "issue": "第 021 期",
                "motto": "格物致知  ·  经世济民  ·  每日经管顶刊精粹",
                "stats": {
                    "total": 4,
                    "journals_updated": 4,
                    "econ_fin": 1,
                    "mgmt": 2,
                    "cn_top": 1,
                    "working_papers": 0,
                    "topic_matched": 1,
                    "active_topics": ["AI辅助决策与组织问责"],
                },
                "headline": "人机协同决策与信贷配置新证",
                "headline_sub": "仅收录论文原文真实插图，严守学术严谨边界",
                "hero_img": os.path.join(ROOT, "illustrations", "ai_tech.jpg"),
                "hero_caption": "图：人机协同共绘数智创新图景（复古铜版画）",
                "trend_title": "头版 · 跨刊趋势观察",
                "trend_paras": [
                    {"title": "算法介入重塑组织分工", "body": "本期精读聚焦人机协同与金融信贷传导。"}
                ],
                "chart": {
                    "title": "本期经管议题分布",
                    "caption": "口径：当日精选之4种顶刊（共4篇）",
                    "bars": [{"label": "AI与组织", "count": 2}, {"label": "金融与政策", "count": 2}],
                },
                "leads": [
                    {
                        # Lead 1: 付费墙无公开 PDF -> 必须保持纯文字，绝不画图
                        "category": "英文·金融",
                        "title_zh": "货币政策紧缩下的信贷再配置",
                        "title_en": "Monetary Tightening and Credit Reallocation",
                        "authors": "Alice Lee · Bob Chen",
                        "source": "Journal of Finance · 2026年12月",
                        "url": "https://doi.org/10.1111/jofi.2026.2002",
                        "question": "加息周期中银行信贷如何在不同企业间分配？",
                        "method": "高频利率冲击与银企登记面板。",
                        "finding": "抵押品约束放大轻资产企业信贷收缩。",
                        "implication": "提示货币传导评估需区分抵押品渠道。",
                        "keywords": ["货币政策", "信贷配置"],
                    },
                    {
                        # Lead 2: 有公开 PDF 原图 -> 仅此篇插入真实原图，并在头版 PNG 右栏展示！
                        "category": "英文·管理",
                        "title_zh": "人机协同决策中的激励重塑与问责边界",
                        "title_en": "Human-AI Delegation and Organizational Accountability",
                        "authors": "Jane Doe · John Smith",
                        "source": "Management Science · 2026年12月",
                        "url": "https://doi.org/10.1287/mnsc.2026.1001",
                        "pdf_path": pdf_file,
                        "question": "算法介入一线决策时如何改变员工复核意愿？",
                        "method": "随机田野实验与事件研究法。",
                        "finding": "AI采用提升常规效率但削弱高风险复核。",
                        "implication": "需要配套显性纠偏问责机制。",
                        "keywords": ["人机协同", "事件研究"],
                        "matched_topics": ["AI辅助决策与组织问责"],
                        "relevance_note": "直接对应算法介入决策后的激励与责任分配核心议题。",
                        "socratic_questions": ["若外推至中国国企强科层场景，结果是否反转？"],
                    },
                    {
                        # Lead 3: 付费墙无公开 PDF -> 保持纯文字
                        "category": "中文·管理",
                        "title_zh": "平台算法管理对从业者长期技能积累的作用机制",
                        "title_en": "",
                        "authors": "张明 · 李华",
                        "source": "《管理科学学报》2026年第12期",
                        "url": "https://jmsc.tju.edu.cn/article/abstract/20261201",
                        "question": "算法派单如何影响不同资历从业者长期技能？",
                        "method": "准自然实验与异质性检验。",
                        "finding": "路径依赖缩短新手上手时间但抑制资深者隐性经验沉淀。",
                        "implication": "平衡算法控制与长期人力资本积累。",
                        "keywords": ["算法管理", "技能积累"],
                    },
                ],
                "briefs": [
                    {
                        "category": "mgmt",
                        "title_zh": "多平台竞争中的供应链韧性契约",
                        "title_en": "Supply Chain Contracts Under Platform Competition",
                        "authors": "Eva Lin",
                        "source": "OS 2026.12",
                        "tags": ["平台治理", "契约"],
                        "takeaway": "弹性违约金平衡需求波动下的履约效率。",
                        "url": "https://doi.org/10.1287/orsc.2026.3003",
                    }
                ],
                "footer_cols": [
                    {"title": "方法与数据前沿", "body": "事件研究与田野实验结合紧密。"},
                    {"title": "中国议题焦点", "body": "平台算法治理本土实证持续深化。"},
                    {"title": "顶刊上新雷达", "body": "JF、MS 与管理科学学报同日聚焦。"},
                    {"title": "编者案头记", "body": "宁缺毋滥，只录原文真图。"},
                ],
            }

            figs = pf.ensure_lead_figures(edition, tmpdir, fetch_pdf=False, allow_preprint_lookup=False)
            # 只有 Lead #2 有真实原图，Lead #1 和 #3 绝不生成假图！
            self.assertEqual(len(figs), 1)
            self.assertEqual(figs[0][0], 2)
            self.assertEqual(figs[0][2], "pdf_extract")
            self.assertNotIn("figure_path", edition["leads"][0])
            self.assertIn("figure_path", edition["leads"][1])
            self.assertNotIn("figure_path", edition["leads"][2])

            out_html = os.path.join(tmpdir, "briefing_today.html")
            out_gmail = os.path.join(tmpdir, "email_gmail.html")
            out_txt = os.path.join(tmpdir, "email_today.txt")
            out_png = os.path.join(tmpdir, "newspaper_today.png")

            html_sz = ngen.build_html_edition(edition, out_html, tmpdir)
            ngen.build_gmail_html(edition, out_gmail, base_dir=tmpdir)
            ngen.build_email_text(edition, out_txt)
            png_sz, _ = ngen.build_newspaper_png(
                edition, out_png, tmpdir, max_bytes=max(518_000 - html_sz, 180_000)
            )
            self.assertLessEqual(png_sz + html_sz, 520 * 1024)

            with open(out_gmail, encoding="utf-8") as fh:
                gm = fh.read()
            self.assertNotIn("cid:lead_fig_1", gm)
            self.assertIn("cid:lead_fig_2", gm)
            self.assertNotIn("cid:lead_fig_3", gm)

            discovered = sb.discover_lead_figure_cids(out_gmail, edition, tmpdir)
            self.assertEqual([x[0] for x in discovered], ["lead_fig_2"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
