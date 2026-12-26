# -*- coding: utf-8 -*-
"""苏格拉底选题定制（阶段 1 单人 MVP）自动化验证测试套件。"""
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import fetch_and_summarize as fas
import newspaper_gen as ngen
import send_briefing as sb


def _sample_topic_cfg(expand_whitelist=False):
    return {
        "version": 1,
        "expand_whitelist": expand_whitelist,
        "whitelist_lookback_days": 21,
        "max_whitelist_per_topic": 4,
        "topics": [
            {
                "id": "ai_org_decision",
                "topic_name": "AI辅助决策与组织问责",
                "core_question": "算法介入人类决策时，如何重塑激励、技能积累与责任分配",
                "include_terms": [
                    "algorithmic decision",
                    "AI adoption",
                    "human-AI",
                    "人工智能决策",
                    "算法管理",
                ],
                "exclude_terms": ["pretraining", "computer vision", "算力芯片"],
                "context_pref": "企业与组织微观实证",
                "method_pref": ["田野实验", "DID", "结构模型"],
                "priority": "must",
                "screening_rubric": "优先保留研究AI如何改变组织分工、员工行为或决策权配置的论文。",
            }
        ],
    }


def _make_cand(idx, cat="mgmt", j_abbr="MS", journal="Management Science", title="", abstract="", url="", from_whitelist=False):
    return {
        "category": cat,
        "journal": journal,
        "journal_abbr": j_abbr,
        "journal_issn": "0025-1909" if j_abbr == "MS" else "0002-8282",
        "source_label": f"{j_abbr} 2026.12",
        "title": title or f"Empirical Study Number {idx}",
        "authors": f"Author A{idx} · Author B{idx}",
        "abstract": abstract or "Standard empirical economics paper.",
        "url": url or f"https://doi.org/10.1234/paper.{idx}",
        "doi": f"10.1234/paper.{idx}",
        "date": f"2026-12-{(idx % 20) + 1:02d}",
        "from_whitelist": from_whitelist,
    }


class TestSocraticTopicsPipeline(unittest.TestCase):
    def test_load_custom_topics_modes_and_backward_compat(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_file = os.path.join(tmpdir, "topics.json")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CUSTOM_TOPICS", None)
                cfg = fas.load_custom_topics(topics_path=missing_file)
                self.assertEqual(cfg["topics"], [])
                self.assertFalse(cfg["expand_whitelist"])

            # Local topics.json fallback
            example_path = os.path.join(ROOT, "topics.example.json")
            with open(example_path, encoding="utf-8") as fh:
                example_raw = fh.read()
            local_file = os.path.join(tmpdir, "topics.json")
            with open(local_file, "w", encoding="utf-8") as fh:
                fh.write(example_raw)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CUSTOM_TOPICS", None)
                cfg = fas.load_custom_topics(topics_path=local_file)
                self.assertEqual(len(cfg["topics"]), 1)
                self.assertEqual(cfg["topics"][0]["topic_name"], "AI辅助决策与组织问责")
                self.assertFalse(cfg["expand_whitelist"])

            # Env CUSTOM_TOPICS direct list compatibility + precedence
            direct_list = json.dumps(
                [
                    {
                        "id": "t2",
                        "topic_name": "平台治理与算法定价",
                        "include_terms": ["algorithmic pricing"],
                        "exclude_terms": ["hardware"],
                        "priority": "normal",
                    }
                ],
                ensure_ascii=False,
            )
            with mock.patch.dict(os.environ, {"CUSTOM_TOPICS": direct_list}, clear=False):
                cfg = fas.load_custom_topics(topics_path=local_file)
                self.assertEqual(len(cfg["topics"]), 1)
                self.assertEqual(cfg["topics"][0]["topic_name"], "平台治理与算法定价")

            # Malformed JSON gracefully degrades
            with mock.patch.dict(os.environ, {"CUSTOM_TOPICS": "{bad json"}, clear=False):
                cfg = fas.load_custom_topics(topics_path=missing_file)
                self.assertEqual(cfg["topics"], [])

    def test_topic_scoring_exclusions_and_bypass_journal_cap(self):
        cfg = _sample_topic_cfg(expand_whitelist=False)
        topics = cfg["topics"] + [
            {
                "id": "normal_topic",
                "topic_name": "常规组织激励",
                "include_terms": ["worker incentive"],
                "exclude_terms": ["computer vision"],
                "priority": "normal",
            }
        ]

        # 1) Must-topic scores higher than normal-topic
        must_item = _make_cand(1, title="Human-AI Collaboration and AI Adoption in Firms")
        norm_item = _make_cand(2, title="Worker Incentive Schemes in Retail")
        excl_item = _make_cand(3, title="Human-AI Pretraining for Computer Vision Benchmarks")
        res_must = fas.score_candidate_against_topics(must_item, topics)
        res_norm = fas.score_candidate_against_topics(norm_item, topics)
        res_excl = fas.score_candidate_against_topics(excl_item, topics)

        self.assertIn("AI辅助决策与组织问责", res_must["matched_topics"])
        self.assertGreater(res_must["topic_score"], res_norm["topic_score"])
        self.assertEqual(res_excl["matched_topics"], [])
        self.assertTrue(res_excl["excluded_all"])
        self.assertEqual(res_excl["topic_score"], -1.0)

        # 2) 5 papers from same journal (MS) matching topic bypass single-journal cap (3)
        cands = []
        for i in range(1, 6):
            cands.append(
                _make_cand(
                    i,
                    cat="mgmt",
                    j_abbr="MS",
                    title=f"Algorithmic Decision Accountability Study {i}",
                    abstract="Field experiment on AI adoption and delegation.",
                )
            )
        # 4 non-matched MS papers (should be blocked since MS already >= 3)
        for i in range(6, 10):
            cands.append(_make_cand(i, cat="mgmt", j_abbr="MS", title=f"Unrelated Inventory Study {i}"))
        # 1 excluded whitelist paper (must be dropped)
        cands.append(
            _make_cand(
                10,
                cat="mgmt",
                j_abbr="ISR",
                journal="Information Systems Research",
                title="Pretraining Computer Vision Models",
                from_whitelist=True,
            )
        )
        # 1 regular excluded top-journal paper (kept at lowest priority)
        cands.append(
            _make_cand(
                11,
                cat="mgmt",
                j_abbr="AMJ",
                journal="Academy of Management Journal",
                title="Computer Vision and Pretraining Survey",
                from_whitelist=False,
            )
        )

        ranked = fas.select_and_rank_candidates(cands, sent_keys=[], topic_cfg=cfg)
        ranked_urls = [x["url"] for x in ranked]
        # All 5 matched MS papers must survive and lead
        for i in range(1, 6):
            self.assertIn(f"https://doi.org/10.1234/paper.{i}", ranked_urls[:5])
        # Unrelated MS papers capped out
        for i in range(6, 10):
            self.assertNotIn(f"https://doi.org/10.1234/paper.{i}", ranked_urls)
        # Excluded whitelist item dropped
        self.assertNotIn("https://doi.org/10.1234/paper.10", ranked_urls)

        # Prompt explicitly annotates matched_topics
        _, user_prompt = fas.build_prompts(ranked, datetime.datetime(2026, 12, 22, 8, 0), 18, topic_cfg=cfg)
        self.assertIn("matched_topics=AI辅助决策与组织问责", user_prompt)
        self.assertIn("读者苏格拉底定制选题", user_prompt)

    def test_whitelist_toggle_and_openalex_query(self):
        # Verify zero ISSN overlap with expanded core 40 journals
        core_issns = set(fas.ECON_FIN_ISSN_MAP.keys()) | set(fas.MGMT_ISSN_MAP.keys())
        wl_issns = set(fas.EXPANDED_WHITELIST_ISSNS.keys())
        self.assertEqual(len(core_issns), 61)
        self.assertEqual(core_issns & wl_issns, set())
        self.assertGreaterEqual(len(wl_issns), 15)

        # Default expand_whitelist=False: zero network requests + log message
        cfg_off = _sample_topic_cfg(expand_whitelist=False)
        buf = io.StringIO()
        with mock.patch.object(fas, "http_get_json", side_effect=AssertionError("Should not call network")):
            with redirect_stdout(buf):
                items = fas.fetch_topic_whitelist_candidates(cfg_off, sent_keys=[])
        self.assertEqual(items, [])
        self.assertIn("跨刊白名单扩展未启用（已预留）", buf.getvalue())

        # expand_whitelist=True: URL construction + exclude_terms & sent_keys filtering
        cfg_on = _sample_topic_cfg(expand_whitelist=True)
        url = fas.build_whitelist_openalex_url(
            cfg_on["topics"][0], lookback_days=21, per_page=10, ref_date=datetime.date(2026, 12, 22)
        )
        self.assertIn("https://api.openalex.org/works?", url)
        self.assertIn("primary_location.source.issn:", url)
        self.assertIn("0377-2217", url)  # EJOR (next-tier whitelist)
        self.assertIn("from_publication_date:2026-12-01", url)
        self.assertIn("algorithmic+decision", url)
        self.assertNotIn("人工智能决策", url)

        fake_oa_resp = {
            "results": [
                {
                    "title": "Human-AI Delegation and Organizational Accountability",
                    "authorships": [{"author": {"display_name": "Jane Doe"}}],
                    "primary_location": {
                        "source": {"display_name": "European Journal of Operational Research", "issn": ["0377-2217"], "issn_l": "0377-2217"},
                        "landing_page_url": "https://ejor.org/1",
                    },
                    "doi": "https://doi.org/10.1016/j.ejor.2026.001",
                    "publication_date": "2026-12-15",
                    "abstract_inverted_index": {"Algorithmic": [0], "decision": [1], "incentives": [2]},
                },
                {
                    "title": "Pretraining Vision Backbones for Warehouse Sorting",
                    "authorships": [{"author": {"display_name": "John Smith"}}],
                    "primary_location": {
                        "source": {"display_name": "Decision Sciences", "issn": ["0011-7315"]},
                    },
                    "doi": "https://doi.org/10.1111/deci.2026.002",
                    "publication_date": "2026-12-16",
                    "abstract_inverted_index": {"Computer": [0], "vision": [1], "pretraining": [2]},
                },
                {
                    "title": "Already Sent AI Adoption Study",
                    "authorships": [{"author": {"display_name": "Alice Lee"}}],
                    "primary_location": {
                        "source": {"display_name": "Journal of Environmental Economics and Management", "issn": ["0095-0696"]},
                    },
                    "doi": "https://doi.org/10.1016/j.jeem.2026.999",
                    "publication_date": "2026-12-14",
                    "abstract_inverted_index": {"AI": [0], "adoption": [1]},
                },
            ]
        }
        with mock.patch.object(fas, "http_get_json", return_value=fake_oa_resp) as m_get:
            wl_items = fas.fetch_topic_whitelist_candidates(
                cfg_on, sent_keys=["10.1016/j.jeem.2026.999"]
            )
            self.assertEqual(m_get.call_count, 1)
        self.assertEqual(len(wl_items), 1)
        self.assertEqual(wl_items[0]["journal_abbr"], "EJOR")
        self.assertTrue(wl_items[0]["from_whitelist"])

    def test_empty_category_anti_placeholder_and_stats(self):
        cfg = _sample_topic_cfg(expand_whitelist=False)
        # Zero cn_top candidates!
        candidates = [
            _make_cand(1, cat="econ_fin", j_abbr="AER", journal="American Economic Review", title="Monetary Policy and Credit"),
            _make_cand(2, cat="mgmt", j_abbr="MS", journal="Management Science", title="Human-AI Decision Making in Teams"),
            _make_cand(3, cat="working_papers", j_abbr="NBER", journal="NBER Working Papers", title="AI Adoption and Labor Productivity"),
        ]
        dt = datetime.datetime(2026, 12, 22, 8, 0)
        _, uprompt = fas.build_prompts(candidates, dt, 18, topic_cfg=cfg)
        self.assertIn("cn_top=0 篇", uprompt)
        self.assertIn("候选为 0 的类别严禁编造任何占位条目", uprompt)

        # Simulate LLM hallucinating a cn_top placeholder + an invalid URL entry
        llm_out = {
            "headline": "人机协同决策与货币传导",
            "headline_sub": "顶刊聚焦算法问责机制与宏微观实证边界",
            "hero_theme": "ai_tech",
            "hero_caption": "图：人机协同决策与组织问责图景（复古铜版画）",
            "trend_paras": [
                {"title": "算法介入重塑决策权分配", "body": "本期实证聚焦人机协同下的激励与责任边界。"}
            ],
            "chart": {"title": "本期经管议题分布", "bars": [{"label": "AI与组织", "count": 2}, {"label": "宏观金融", "count": 2}]},
            "leads": [
                {
                    "category": "英文·管理",
                    "title_zh": "团队中的人机协同决策与问责机制",
                    "title_en": "Human-AI Decision Making in Teams",
                    "authors": "Author A2 · Author B2",
                    "source": "Management Science · 2026年12月",
                    "url": "https://doi.org/10.1234/paper.2",
                    "question": "算法建议如何影响组织内决策权与责任归属？",
                    "method": "基于田野实验与双重差分识别策略。",
                    "finding": "引入可解释提示后员工采纳率上升但责任模糊度增加。",
                    "implication": "揭示了算法治理中激励相容设计的关键边界。",
                    "keywords": ["人机协同", "算法问责", "田野实验"],
                    "matched_topics": ["AI辅助决策与组织问责", "不存在的伪选题"],
                    "relevance_note": "直接回应算法介入决策后的激励重塑与责任分配机制。",
                    "socratic_questions": [
                        "若将实验场景迁移至强科层制的中国国企，责任规避效应是否会放大？",
                        "算法透明度提升究竟改善了技能积累，还是诱发了自动化依赖？",
                        "第三条多余追问应被自动截断。",
                    ],
                },
                {
                    "category": "中文·经济",
                    "title_zh": "本期中文顶刊候选暂缺",
                    "title_en": "",
                    "authors": "暂无",
                    "source": "中文顶刊",
                    "url": "",
                    "finding": "今日无新增中文文献。",
                },
                {
                    "category": "英文·经济",
                    "title_zh": "货币政策与信贷渠道",
                    "title_en": "Monetary Policy and Credit",
                    "authors": "Author A1 · Author B1",
                    "source": "American Economic Review · 2026年12月",
                    "url": "https://doi.org/10.1234/paper.1",
                    "finding": "货币紧缩对高杠杆企业信贷约束更显著。",
                    "socratic_questions": ["在利率走廊框架下，中小银行传导异质性是否仍由资本充足率主导？"],
                },
            ],
            "briefs": [
                {
                    "category": "working_papers",
                    "title_zh": "AI采用与劳动生产率分化",
                    "title_en": "AI Adoption and Labor Productivity",
                    "authors": "Author A3",
                    "source": "NBER w99999",
                    "tags": ["AI采用", "生产率"],
                    "takeaway": "企业级AI部署扩大了高技能与低技能岗位绩效差距。",
                    "url": "",  # missing url -> resolved by title_en
                    "matched_topics": ["AI辅助决策与组织问责"],
                    "relevance_note": "考察企业AI采用对员工技能积累与绩效分化的影响。",
                },
                {
                    "category": "cn_top",
                    "title_zh": "中文顶刊无新增占位说明",
                    "title_en": "",
                    "authors": "编者",
                    "source": "暂无",
                    "url": "https://www.nber.org/papers",
                },
                {
                    "category": "econ_fin",
                    "title_zh": "凭空捏造的不存在论文",
                    "title_en": "Totally Hallucinated Paper",
                    "authors": "Fake Author",
                    "source": "QJE 2026.12",
                    "url": "https://doi.org/10.9999/fake",
                },
            ],
            "footer_cols": [{"title": "方法与数据前沿", "body": "田野实验与微观面板数据持续深化。"}],
        }

        final = fas.sanitize_and_finalize(llm_out, candidates, dt, 18, topic_cfg=cfg)
        self.assertEqual(len(final["leads"]), 2)
        self.assertEqual(len(final["briefs"]), 1)
        all_items = final["leads"] + final["briefs"]
        for it in all_items:
            self.assertNotIn("暂缺", it["title_zh"])
            self.assertNotIn("占位", it["title_zh"])
            self.assertNotEqual(it["url"], "https://www.nber.org/papers")
        self.assertEqual(final["stats"]["cn_top"], 0)
        self.assertEqual(final["stats"]["total"], 3)
        self.assertEqual(final["stats"]["topic_matched"], 2)
        self.assertEqual(final["stats"]["active_topics"], ["AI辅助决策与组织问责"])
        self.assertEqual(final["leads"][0]["matched_topics"], ["AI辅助决策与组织问责"])
        self.assertEqual(len(final["leads"][0]["socratic_questions"]), 2)
        self.assertEqual(sum(b["count"] for b in final["chart"]["bars"]), final["stats"]["total"])

    def test_end_to_end_rendering_and_mode_a_compat(self):
        edition = {
            "date_g": "2026年12月22日",
            "date_iso": "2026-12-22",
            "weekday": "星期二 · 丙午年仲冬",
            "issue": "第 018 期",
            "motto": "格物致知  ·  经世济民  ·  每日经管顶刊精粹",
            "stats": {
                "total": 4,
                "journals_updated": 4,
                "econ_fin": 1,
                "mgmt": 2,
                "cn_top": 0,
                "working_papers": 1,
                "topic_matched": 2,
                "active_topics": ["AI辅助决策与组织问责"],
            },
            "headline": "人机协同决策与组织问责",
            "headline_sub": "顶刊聚焦算法介入下的激励重塑、技能积累与责任边界",
            "hero_img": "illustrations/ai_tech.jpg",
            "hero_caption": "图：人机协同共绘数智创新图景（复古铜版画）",
            "trend_title": "头版 · 跨刊趋势观察",
            "trend_paras": [
                {
                    "title": "算法介入重塑组织决策权",
                    "body": "管理科学最新实证表明，AI 建议并非中性工具，其介入会重塑基层员工的努力配置与责任归属，迫使企业重新设计考核与复核制度。",
                },
                {
                    "title": "技能互补与分化机制显现",
                    "body": "工作论文揭示，AI 采用在不同资历员工间产生异质性技能外溢，新手借助工具缩小差距的同时，高阶判断力的长期积累机制仍待检验。",
                },
                {
                    "title": "微观识别与制度边界并进",
                    "body": "跨刊证据显示，从田野实验到行政面板数据，学界正把治理约束和行为反馈直接嵌入因果框架，提升结论的外推可信度。",
                },
            ],
            "chart": {
                "title": "本期经管议题分布",
                "caption": "口径：当日精选之4种顶刊与工作论文（共4篇）",
                "bars": [
                    {"label": "AI与组织治理", "count": 2},
                    {"label": "宏观与金融", "count": 1},
                    {"label": "工作论文前沿", "count": 1},
                ],
            },
            "leads": [
                {
                    "category": "英文·管理",
                    "title_zh": "人机协同决策中的激励重塑与问责边界",
                    "title_en": "Human-AI Decision Making and Accountability in Organizations",
                    "authors": "Jane Doe · John Smith",
                    "source": "Management Science · 2026年12月",
                    "url": "https://doi.org/10.1287/mnsc.2026.1001",
                    "journal_issn": "0025-1909",
                    "journal_name": "Management Science",
                    "question": "算法辅助决策如何改变员工的自主判断投入与事后责任承担？",
                    "method": "依托大型服务企业随机田野实验，追踪决策日志与绩效考核数据。",
                    "finding": "引入算法评分后决策效率提升，但责任共担机制削弱了高风险案卷的人工复核意愿。",
                    "implication": "表明人机协同绩效高度依赖问责规则与激励结构的配套设计。",
                    "keywords": ["人机协同", "算法问责", "田野实验"],
                    "matched_topics": ["AI辅助决策与组织问责"],
                    "relevance_note": "直接检验算法介入决策时组织激励与责任分配的权衡机制。",
                    "socratic_questions": [
                        "若在强科层问责的中国大型国企推行同类算法辅助，人工复核惰性是否会因追责不对称而进一步加剧？",
                        "长期依赖算法评分是否会侵蚀初级员工隐性判断力的技能积累，进而削弱组织未来的人才梯队？",
                    ],
                },
                {
                    "category": "英文·经济",
                    "title_zh": "货币紧缩周期中的企业信贷错配识别",
                    "title_en": "Monetary Tightening and Credit Reallocation",
                    "authors": "Alice Lee · Bob Chen",
                    "source": "American Economic Review · 2026年12月",
                    "url": "https://doi.org/10.1257/aer.2026.2002",
                    "journal_issn": "0002-8282",
                    "journal_name": "American Economic Review",
                    "question": "加息周期中银行信贷如何在不同生产率企业间重新配置？",
                    "method": "利用高频货币政策冲击与银企信贷登记面板构建工具变量识别。",
                    "finding": "紧缩冲击下抵押品约束主导信贷收缩，高生产率轻资产企业受挤压更明显。",
                    "implication": "提示货币传导评估需区分资产担保渠道与真实生产率信号。",
                    "keywords": ["货币政策", "信贷配置", "高频冲击"],
                    "matched_topics": [],
                    "relevance_note": "",
                    "socratic_questions": [
                        "在间接融资主导且存在隐性担保的新兴市场中，抵押品渠道与所有制偏好该如何分离识别？",
                    ],
                },
            ],
            "briefs": [
                {
                    "category": "working_papers",
                    "title_zh": "生成式AI部署与企业内部技能结构演变",
                    "title_en": "Generative AI Adoption and Internal Skill Evolution",
                    "authors": "Chris Park · Dana Wu",
                    "source": "NBER w34567",
                    "tags": ["AI采用", "技能积累"],
                    "takeaway": "企业引入AI工具后标准化任务产出提升，但跨岗位隐性经验传承周期拉长。",
                    "url": "https://www.nber.org/papers/w34567",
                    "journal_issn": "",
                    "journal_name": "NBER Working Papers",
                    "matched_topics": ["AI辅助决策与组织问责"],
                    "relevance_note": "从技能积累维度切入，呼应算法介入对员工长期人力资本的影响。",
                },
                {
                    "category": "mgmt",
                    "title_zh": "多平台竞争中的供应链韧性契约设计",
                    "title_en": "Supply Chain Resilience Contracts Under Platform Competition",
                    "authors": "Eva Lin · Frank Zhou",
                    "source": "Organization Science 2026.12",
                    "tags": ["平台治理", "契约设计"],
                    "takeaway": "揭示双边平台在需求波动下如何通过弹性违约金平衡库存风险与履约效率。",
                    "url": "https://doi.org/10.1287/orsc.2026.3003",
                    "journal_issn": "1047-7039",
                    "journal_name": "Organization Science",
                    "matched_topics": [],
                    "relevance_note": "",
                },
            ],
            "footer_cols": [
                {"title": "方法与数据前沿", "body": "田野实验与高频工具变量并进，微观行为与因果识别结合日趋紧密。"},
                {"title": "中国议题焦点", "body": "本期中文顶刊暂无新增，相关制度外推问题已融入苏格拉底追问。"},
                {"title": "顶刊上新雷达", "body": "MS、AER、OS 与 NBER 同步上新，人机协同与信贷传导为当日主轴。"},
                {"title": "编者案头记", "body": "阅读实证文献贵在追问边界：何种情境成立、何种制度失效。"},
            ],
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            out_html = os.path.join(tmpdir, "briefing_today.html")
            out_gmail = os.path.join(tmpdir, "email_gmail.html")
            out_txt = os.path.join(tmpdir, "email_today.txt")
            out_png = os.path.join(tmpdir, "newspaper_today.png")

            html_sz = ngen.build_html_edition(edition, out_html, ROOT)
            gmail_sz = ngen.build_gmail_html(edition, out_gmail)
            txt_sz = ngen.build_email_text(edition, out_txt)
            png_budget = max(518_000 - html_sz, 180_000)
            png_sz, dims = ngen.build_newspaper_png(edition, out_png, ROOT, max_bytes=png_budget)

            self.assertGreater(gmail_sz, 1000)
            self.assertGreater(txt_sz, 200)
            self.assertLessEqual(png_sz + html_sz, 520 * 1024)
            self.assertGreater(dims[0], 800)

            with open(out_html, encoding="utf-8") as fh:
                off_html = fh.read()
            self.assertIn("定制选题（1）", off_html)
            self.assertIn("data-topic='1'", off_html)
            self.assertIn("苏格拉底追问", off_html)
            self.assertIn("直接检验算法介入决策时组织激励与责任分配的权衡机制", off_html)

            with open(out_gmail, encoding="utf-8") as fh:
                mail_html = fh.read()
            self.assertIn("<!-- 定制选题直击 -->", mail_html)
            self.assertIn("定制选题直击", mail_html)
            self.assertIn("苏格拉底追问", mail_html)
            self.assertIn("选题命中 2 篇", mail_html)

            with open(out_txt, encoding="utf-8") as fh:
                txt = fh.read()
            self.assertIn("定制选题命中 2 篇", txt)
            self.assertIn("【定制选题直击", txt)
            self.assertIn("苏格拉底追问：", txt)

            # Mode A compatibility: overlapping paper (MS 0025-1909) must NOT duplicate;
            # non-overlapping custom journal (OS 1047-7039) still appears in Mode A pin block.
            sub_profile = {
                "email": "reader@example.com",
                "preference": "all",
                "custom_journals": [
                    {"issn": "0025-1909", "name": "Management Science"},
                    {"issn": "1047-7039", "name": "Organization Science"},
                ],
                "unsub_token": "tok123",
            }
            pers_html = sb.personalize_html_for_subscriber(mail_html, sub_profile, edition, "https://worker.example")
            self.assertIn("为您特别追踪", pers_html)
            # Extract Mode A pin block portion and verify MS topic-matched paper is not duplicated in it
            mode_a_start = pers_html.index("为您特别追踪")
            mode_a_end = pers_html.index("<!-- 重点精读")
            mode_a_chunk = pers_html[mode_a_start:mode_a_end]
            self.assertNotIn("人机协同决策中的激励重塑与问责边界", mode_a_chunk)
            self.assertIn("多平台竞争中的供应链韧性契约设计", mode_a_chunk)

            # Backward compatibility without topics or socratic_questions
            legacy_edition = json.loads(json.dumps(edition))
            legacy_edition["stats"].pop("topic_matched", None)
            legacy_edition["stats"].pop("active_topics", None)
            for it in legacy_edition["leads"] + legacy_edition["briefs"]:
                it.pop("matched_topics", None)
                it.pop("relevance_note", None)
                it.pop("socratic_questions", None)
            out_html2 = os.path.join(tmpdir, "legacy.html")
            out_gmail2 = os.path.join(tmpdir, "legacy_gmail.html")
            out_txt2 = os.path.join(tmpdir, "legacy.txt")
            out_png2 = os.path.join(tmpdir, "legacy.png")
            h2 = ngen.build_html_edition(legacy_edition, out_html2, ROOT)
            ngen.build_gmail_html(legacy_edition, out_gmail2)
            ngen.build_email_text(legacy_edition, out_txt2)
            p2, _ = ngen.build_newspaper_png(legacy_edition, out_png2, ROOT, max_bytes=max(518_000 - h2, 180_000))
            self.assertLessEqual(p2 + h2, 520 * 1024)
            with open(out_gmail2, encoding="utf-8") as fh:
                g2 = fh.read()
            self.assertNotIn("定制选题直击", g2)
            self.assertNotIn("&#9670; 苏格拉底追问", g2)
            with open(out_html2, encoding="utf-8") as fh:
                o2 = fh.read()
            self.assertNotIn("定制选题（", o2)
            self.assertNotIn("<div class='socratic-box'>", o2)


class TestUniversityV25PromotionUpgrade(unittest.TestCase):
    """高校经管种子推广版 v2.5 自动化测试：契约校验、模式 A 多人聚合与隔离、Resend/Gmail 双通道。"""

    def test_roles_and_six_track_packs_contract_alignment(self):
        expected_roles = {"undergrad", "grad", "faculty"}
        expected_packs = {
            "all_econ_mgmt",
            "econ_macro_policy",
            "finance_asset",
            "mgmt_org_strategy",
            "accounting_gov",
            "marketing_ops_is",
            "econometrics_methods",
        }
        self.assertEqual(set(fas.VALID_ROLES), expected_roles)
        self.assertEqual(set(sb.ROLE_GUIDES.keys()), expected_roles)
        self.assertEqual(set(fas.TRACK_PACKS.keys()), expected_packs)
        self.assertEqual(set(sb.TRACK_PACKS.keys()), expected_packs)

        # Verify UTD24 ∪ FT50-2026 core ISSNs are in main pool,
        # and next-tier supplement ISSNs map cleanly into EXPANDED_WHITELIST_ISSNS
        for issn in (
            "0165-4101", "0021-8456", "0001-4826", "0823-9150", "1380-6653", "0361-3682",
            "0022-1090", "1572-3097", "0304-4076", "0735-0015", "1945-7782", "1945-7731",
        ):
            self.assertIn(issn, fas.ECON_FIN_ISSN_MAP)
        for issn in (
            "0022-2429", "0022-2437", "1047-7047", "0276-7783", "1059-1478", "1523-4614",
            "0047-2506", "0048-7333", "0170-8406", "0149-2063", "0272-6963", "0899-1499",
            "0742-1222", "1941-6520", "0003-1224", "0956-7976", "1532-8937", "0017-8012",
        ):
            self.assertIn(issn, fas.MGMT_ISSN_MAP)
        self.assertEqual(
            set(fas.TRACK_PACKS["accounting_gov"]["supplement_issns"]),
            {"0278-4254", "0278-0380"},
        )
        self.assertEqual(
            set(fas.TRACK_PACKS["marketing_ops_is"]["supplement_issns"]),
            {"0377-2217", "0022-4359", "0011-7315"},
        )
        for pk in ("econ_macro_policy", "finance_asset", "mgmt_org_strategy", "accounting_gov", "marketing_ops_is"):
            for issn in fas.TRACK_PACKS[pk]["supplement_issns"]:
                self.assertIn(issn, fas.EXPANDED_WHITELIST_ISSNS)

        # Verify OpenAlex batch sizes stay <= 10 ISSNs per batch and cover all 61 journals
        batch_issns = set()
        for _, bmap, _, _ in fas.ENGLISH_OPENALEX_BATCHES:
            self.assertLessEqual(len(bmap), 10)
            batch_issns.update(bmap.keys())
        self.assertEqual(len(batch_issns), 61)
        self.assertEqual(len(fas.CN_JOURNAL_FETCHERS), 9)

        # Verify worker.js and docs/index.html also contain all contract keys
        with open(os.path.join(ROOT, "backend", "cloudflare-worker", "worker.js"), encoding="utf-8") as fh:
            worker_src = fh.read()
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as fh:
            portal_src = fh.read()
        for r in expected_roles:
            self.assertIn(r, worker_src)
            self.assertIn(r, portal_src)
        for pk in expected_packs:
            self.assertIn(pk, worker_src)
            self.assertIn(pk, portal_src)
        self.assertIn("/api/topic-refine", worker_src)
        self.assertIn("refineTopicUrl", portal_src)

    def test_mode_a_remote_pool_aggregation_and_topic_cap(self):
        # 1) Track pack supplement ISSNs automatically merged when subscribers pick accounting_gov / marketing_ops_is
        subs = [
            {
                "email": "u1@pku.edu.cn",
                "role": "undergrad",
                "track_packs": ["accounting_gov"],
                "custom_journals": [],
                "custom_topics": [],
            },
            {
                "email": "u2@tsinghua.edu.cn",
                "role": "grad",
                "track_packs": ["marketing_ops_is"],
                "custom_journals": [{"name": "Nature", "issn": "0028-0836"}],
                "custom_topics": [],
            },
        ]
        sup_map = fas.collect_track_pack_supplement_issns(subs)
        self.assertIn("0278-4254", sup_map)  # JAPP (econ_fin next-tier accounting)
        self.assertEqual(sup_map["0278-4254"][2], "econ_fin")
        self.assertIn("0377-2217", sup_map)  # EJOR (mgmt next-tier ops/OR)
        self.assertEqual(sup_map["0377-2217"][2], "mgmt")

        # 2) Remote topic pool merges with local CUSTOM_TOPICS, deduplicates, and caps at 12
        base_cfg = _sample_topic_cfg(expand_whitelist=False)
        remote_topics = [
            {
                "id": "dup_ai",
                "topic_name": "AI辅助决策与组织问责",
                "include_terms": ["delegation"],
                "exclude_terms": ["blockchain"],
                "priority": "normal",
            }
        ] + [
            {
                "id": f"rt_{i}",
                "topic_name": f"云端选题_{i}",
                "include_terms": [f"term_{i}"],
                "exclude_terms": [],
                "priority": "normal",
            }
            for i in range(1, 20)
        ]
        merged = fas.merge_topic_configs(base_cfg, remote_topics, max_topics=12)
        self.assertEqual(len(merged["topics"]), 12)
        self.assertEqual(merged["topics"][0]["topic_name"], "AI辅助决策与组织问责")
        self.assertIn("delegation", merged["topics"][0]["include_terms"])
        self.assertIn("blockchain", merged["topics"][0]["exclude_terms"])
        self.assertEqual(merged["topics"][0]["priority"], "must")

        # 3) pull_remote_subscribers mock parses subscribers, journal pool (with track supplements), and topic pool
        fake_payload = {
            "ok": True,
            "subscribers": subs,
            "custom_journal_pool": [{"name": "Nature", "issn": "0028-0836"}],
            "custom_topic_pool": remote_topics[:3],
        }

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(fake_payload, ensure_ascii=False).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = os.path.join(tmpdir, "active_subscribers.json")
            with mock.patch.object(fas, "SUBSCRIBERS_CACHE_PATH", cache_file), \
                 mock.patch.dict(os.environ, {"SUBSCRIBER_API_URL": "https://worker.test", "SUBSCRIBER_API_TOKEN": "tok"}, clear=False), \
                 mock.patch.object(fas.urllib.request, "urlopen", return_value=_FakeResp()):
                out_subs, custom_map, out_topics = fas.pull_remote_subscribers()
            self.assertEqual(len(out_subs), 2)
            self.assertIn("0028-0836", custom_map)
            self.assertIn("0278-4254", custom_map)  # auto-added JAPP from accounting_gov
            self.assertIn("0377-2217", custom_map)  # auto-added EJOR from marketing_ops_is
            self.assertEqual(len(out_topics), 3)
            self.assertTrue(os.path.exists(cache_file))

    def test_working_paper_arxiv_quota_cap_and_econometrics_pack_match(self):
        # Verify arXiv items are capped at 3 and NBER up to 5 within working_papers cap=8
        wp_cands = []
        for i in range(1, 9):
            wp_cands.append(
                {
                    "category": "working_papers",
                    "journal": "arXiv Economics & Finance",
                    "journal_abbr": f"arXiv econ.{'EM' if i % 2 else 'GN'}",
                    "wp_source": "arxiv",
                    "source_label": f"arXiv econ.{'EM' if i % 2 else 'GN'}",
                    "title": f"Econometric Estimator Paper {i}",
                    "authors": f"Author {i}",
                    "abstract": "New causal inference estimator.",
                    "url": f"https://arxiv.org/abs/2612.0000{i}",
                    "doi": f"arXiv:2612.0000{i}",
                    "date": "2026-12-25",
                }
            )
        for i in range(1, 7):
            wp_cands.append(
                {
                    "category": "working_papers",
                    "journal": "NBER Working Papers",
                    "journal_abbr": "NBER",
                    "source_label": f"NBER w3900{i}",
                    "title": f"Macro Policy Working Paper {i}",
                    "authors": f"NBER Author {i}",
                    "abstract": "Empirical macroeconomic policy paper.",
                    "url": f"https://www.nber.org/papers/w3900{i}",
                    "doi": f"w3900{i}",
                    "date": "2026-12-24",
                }
            )
        ranked = fas.select_and_rank_candidates(wp_cands, sent_keys=[])
        arxiv_sel = [x for x in ranked if x.get("wp_source") == "arxiv"]
        nber_sel = [x for x in ranked if x.get("journal_abbr") == "NBER"]
        self.assertEqual(len(arxiv_sel), 3)
        self.assertEqual(len(nber_sel), 5)
        self.assertEqual(len(ranked), 8)

        # Verify JoE / JBES / arXiv econ.EM match econometrics_methods track pack
        self.assertTrue(
            sb._paper_matches_track_pack(
                {"issn": "0304-4076", "jname": "journal of econometrics", "source": "JoE 2026.12", "haystack": "panel"},
                "econometrics_methods",
            )
        )
        self.assertTrue(
            sb._paper_matches_track_pack(
                {"issn": "", "jname": "arxiv economics & finance", "source": "arXiv econ.EM", "haystack": "inference"},
                "econometrics_methods",
            )
        )

    def test_mode_a_per_subscriber_isolation_roles_packs_and_topics(self):
        edition = {
            "date_g": "2026年12月25日",
            "date_iso": "2026-12-25",
            "weekday": "星期五 · 丙午年仲冬",
            "issue": "第 021 期",
            "motto": "格物致知  ·  经世济民  ·  每日经管顶刊精粹",
            "stats": {
                "total": 4,
                "journals_updated": 4,
                "econ_fin": 2,
                "mgmt": 2,
                "cn_top": 0,
                "working_papers": 0,
                "topic_matched": 2,
                "active_topics": ["绿色金融与碳定价", "AI算法管理与组织问责"],
            },
            "headline": "绿色信贷、人机问责与审计治理",
            "headline_sub": "横跨资本市场、组织行为与会计审计的顶刊新证",
            "hero_img": "illustrations/finance_capital.jpg",
            "hero_caption": "图：资本配置与组织治理图景（复古铜版画）",
            "trend_title": "头版 · 跨刊趋势观察",
            "trend_paras": [
                {"title": "制度激励决定技术与政策落地", "body": "本期跨刊文献共同指向微观激励相容的重要性。"}
            ],
            "chart": {"title": "本期经管议题分布", "bars": [{"label": "金融与会计", "count": 2}, {"label": "管理与AI", "count": 2}]},
            "leads": [
                {
                    "category": "英文·金融",
                    "title_zh": "绿色资本监管与高碳企业转型信贷配置",
                    "title_en": "Green Capital Requirements and Carbon Transition Credit",
                    "authors": "Alice Green · Bob Eco",
                    "source": "Journal of Finance · 2026年12月",
                    "url": "https://doi.org/10.1111/jofi.2026.01",
                    "journal_issn": "0022-1082",
                    "journal_name": "Journal of Finance",
                    "question": "提高高碳企业风险权重会否挤出转型期清洁投资？",
                    "method": "利用银团信贷微观面板与政策外生冲击构建双重差分识别。",
                    "finding": "绿色资本监管增强了气候政策承诺，但对转型企业存在阶段性信贷挤压。",
                    "implication": "提示绿色金融政策需区分棕色退出与转型升级。",
                    "keywords": ["绿色金融", "碳定价", "双重差分"],
                    "matched_topics": ["绿色金融与碳定价"],
                    "relevance_note": "直接回应绿色信贷与碳转型的资本配置权衡。",
                    "socratic_questions": ["在银行主导的中国金融体系下，绿色信贷贴息能否抵消挤压效应？"],
                },
                {
                    "category": "英文·管理",
                    "title_zh": "人机协同决策中的算法管理与员工问责",
                    "title_en": "Algorithmic Management and Employee Accountability",
                    "authors": "Carol Org · Dave Mgmt",
                    "source": "Academy of Management Journal · 2026年12月",
                    "url": "https://doi.org/10.5465/amj.2026.02",
                    "journal_issn": "0001-4273",
                    "journal_name": "Academy of Management Journal",
                    "question": "算法评分介入团队考核后如何重塑员工责任承担？",
                    "method": "依托多门店随机田野实验追踪决策与复核行为。",
                    "finding": "算法介入提升了标准化效率，但在高不确定场景下诱发责任模糊。",
                    "implication": "为组织内人机分工与问责制度提供微观证据。",
                    "keywords": ["算法管理", "组织问责", "田野实验"],
                    "matched_topics": ["AI算法管理与组织问责"],
                    "relevance_note": "聚焦算法管理介入人类决策时的激励与问责机制。",
                    "socratic_questions": ["强科层制组织是否会放大算法责任转移现象？"],
                },
            ],
            "briefs": [
                {
                    "category": "econ_fin",
                    "title_zh": "审计委员会独立性与上市公司盈余质量",
                    "title_en": "Audit Committee Independence and Earnings Quality",
                    "authors": "Eve Acc · Frank Gov",
                    "source": "JAE 2026.12",
                    "tags": ["审计治理", "盈余质量"],
                    "takeaway": "独立审计专家比例上升显著降低重述概率并改善信息披露透明度。",
                    "url": "https://doi.org/10.1016/j.jacceco.2026.03",
                    "journal_issn": "0165-4101",
                    "journal_name": "Journal of Accounting and Economics",
                    "matched_topics": [],
                    "relevance_note": "",
                },
                {
                    "category": "mgmt",
                    "title_zh": "连续处理双重差分法的新估计量与识别边界",
                    "title_en": "Continuous Treatment Difference-in-Differences Estimators",
                    "authors": "Grace Metric",
                    "source": "Econometrica 2026.12",
                    "tags": ["双重差分", "因果识别"],
                    "takeaway": "系统证明连续处理剂量下传统 TWFE 的权重偏误并给出稳健识别条件。",
                    "url": "https://doi.org/10.3982/ecta.2026.04",
                    "journal_issn": "0012-9682",
                    "journal_name": "Econometrica",
                    "matched_topics": [],
                    "relevance_note": "",
                },
            ],
            "footer_cols": [{"title": "编者案头记", "body": "面向高校经管师生的每日学术晨读。"}],
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            out_gmail = os.path.join(tmpdir, "email_gmail.html")
            ngen.build_gmail_html(edition, out_gmail)
            with open(out_gmail, encoding="utf-8") as fh:
                base_html = fh.read()

        # 3 distinct university subscribers: undergrad, grad, faculty
        sub_undergrad = {
            "email": "ug@fudan.edu.cn",
            "role": "undergrad",
            "track_packs": ["finance_asset"],
            "preference": "econ_fin",
            "custom_journals": [],
            "custom_topics": [
                {
                    "id": "green",
                    "topic_name": "绿色金融与碳定价",
                    "include_terms": ["green capital", "绿色金融"],
                    "exclude_terms": ["photovoltaic"],
                    "priority": "must",
                }
            ],
            "unsub_token": "tok_ug",
        }
        sub_grad = {
            "email": "phd@pku.edu.cn",
            "role": "grad",
            "track_packs": ["mgmt_org_strategy", "econometrics_methods"],
            "preference": "all",
            "custom_journals": [],
            "custom_topics": [
                {
                    "id": "ai_org",
                    "topic_name": "AI算法管理与组织问责",
                    "include_terms": ["algorithmic management", "算法管理"],
                    "exclude_terms": ["pretraining"],
                    "priority": "must",
                }
            ],
            "unsub_token": "tok_phd",
        }
        sub_faculty = {
            "email": "prof@tsinghua.edu.cn",
            "role": "faculty",
            "track_packs": ["accounting_gov"],
            "preference": "econ_fin",
            "custom_journals": [{"name": "Journal of Accounting and Economics", "issn": "0165-4101"}],
            "custom_topics": [],
            "unsub_token": "tok_prof",
        }

        html_ug = sb.personalize_html_for_subscriber(base_html, sub_undergrad, edition, "https://worker.test")
        html_grad = sb.personalize_html_for_subscriber(base_html, sub_grad, edition, "https://worker.test")
        html_prof = sb.personalize_html_for_subscriber(base_html, sub_faculty, edition, "https://worker.test")

        # 1) Role guides match each persona strictly
        self.assertIn("本科生导读", html_ug)
        self.assertNotIn("硕博研究生导读", html_ug)
        self.assertIn("硕博研究生导读", html_grad)
        self.assertNotIn("本科生导读", html_grad)
        self.assertIn("高校教师 / 研究员导读", html_prof)

        # 2) Strict topic isolation: zero cross-subscriber leakage & zero global duplicate pin block
        self.assertNotIn("<!-- 定制选题直击 -->", html_ug)
        self.assertIn("选题·绿色金融与碳定价", html_ug)
        self.assertNotIn("AI算法管理与组织问责", html_ug)

        self.assertNotIn("<!-- 定制选题直击 -->", html_grad)
        self.assertIn("选题·AI算法管理与组织问责", html_grad)
        self.assertIn("方向·计量因果", html_grad)
        self.assertNotIn("绿色金融与碳定价", html_grad)

        self.assertNotIn("<!-- 定制选题直击 -->", html_prof)
        self.assertIn("审计委员会独立性与上市公司盈余质量", html_prof[html_prof.index("为您特别追踪"):html_prof.index("<!-- 重点精读")])
        self.assertNotIn("绿色金融与碳定价", html_prof)
        self.assertNotIn("AI算法管理与组织问责", html_prof)

        # 3) Distinct unsubscribe tokens per subscriber
        self.assertIn("token=tok_ug", html_ug)
        self.assertNotIn("token=tok_phd", html_ug)
        self.assertIn("token=tok_phd", html_grad)
        self.assertIn("token=tok_prof", html_prof)

    def test_dual_provider_routing_and_resend_payload_construction(self):
        # Provider routing
        self.assertEqual(sb.resolve_delivery_provider("auto", "", ""), "gmail")
        self.assertEqual(sb.resolve_delivery_provider("auto", "re_test_123", ""), "gmail")
        self.assertEqual(sb.resolve_delivery_provider("auto", "re_test_123", "brief@example.edu.cn"), "resend")
        self.assertEqual(sb.resolve_delivery_provider("gmail", "re_test_123", "brief@example.edu.cn"), "gmail")
        self.assertEqual(sb.resolve_delivery_provider("resend", "", ""), "resend")

        # Resend from formatting
        self.assertEqual(sb.format_resend_from("brief@example.com"), "学术快报 <brief@example.com>")
        self.assertEqual(sb.format_resend_from("学术快报 <brief@example.com>"), "学术快报 <brief@example.com>")

        # Payload construction with CID inline images + PNG/HTML attachments
        cid_blobs = [
            ("hero_illus", "hero_inline.jpg", "jpeg", b"\xff\xd8\xffFAKEJPG"),
            ("topic_chart", "chart_inline.png", "png", b"\x89PNGFAKECHART"),
        ]
        att_blobs = [
            ("newspaper_today.png", b"\x89PNGFAKEPAPER"),
            ("briefing_today.html", b"<html><body>Briefing</body></html>"),
        ]
        payload = sb.build_resend_payload(
            "brief@example.com",
            "student@pku.edu.cn",
            "【学术快报】2026-12-25",
            "Plain text edition",
            "<html><img src='cid:hero_illus'><img src='cid:topic_chart'></html>",
            cid_blobs,
            att_blobs,
        )
        self.assertEqual(payload["from"], "学术快报 <brief@example.com>")
        self.assertEqual(payload["to"], ["student@pku.edu.cn"])
        self.assertEqual(len(payload["attachments"]), 4)
        inline_atts = [a for a in payload["attachments"] if "content_id" in a]
        file_atts = [a for a in payload["attachments"] if "content_id" not in a]
        self.assertEqual(len(inline_atts), 2)
        self.assertEqual({a["content_id"] for a in inline_atts}, {"hero_illus", "topic_chart"})
        self.assertEqual(len(file_atts), 2)
        self.assertEqual(file_atts[0]["content_type"], "image/png")
        self.assertEqual(file_atts[1]["content_type"], "text/html")

        # Mocked HTTP send_via_resend (no real email sent)
        captured = {}

        class _FakeResendResp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"id":"email_mock_001"}'

        def _fake_urlopen(req, timeout=30):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["ua"] = req.get_header("User-agent")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResendResp()

        with mock.patch.object(sb.urllib.request, "urlopen", side_effect=_fake_urlopen):
            res = sb.send_via_resend("re_secret_mock", payload)
        self.assertEqual(res["id"], "email_mock_001")
        self.assertEqual(captured["url"], "https://api.resend.com/emails")
        self.assertEqual(captured["auth"], "Bearer re_secret_mock")
        self.assertEqual(captured["ua"], sb.USER_AGENT)
        self.assertEqual(captured["body"]["to"], ["student@pku.edu.cn"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
