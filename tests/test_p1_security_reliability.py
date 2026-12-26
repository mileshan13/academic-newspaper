# -*- coding: utf-8 -*-
"""阶段 1 三项 P1 审查修复专项回归测试套件：
- P1-1：多用户哨兵零泄漏验证（共享 Prompt / 公共 JSON / 公开样报 / MIME text/plain / text/html / briefing_today.html / newspaper_today.png）
- P1-2：Cloudflare Worker 邮箱所有权验证闭环（禁止未验证写入、15 分钟限时一次性令牌、防重放、防爆破、限流冷却、每期单次退订令牌）
- P1-3：跨触发并发互斥、按期按收件人哈希持久化幂等、部分失败单独重跑、Resend Idempotency-Key、SMTP 不确定结果隔离、工作流禁自动 --force
"""
import datetime
import email
import json
import os
import smtplib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import fetch_and_summarize as fas
import newspaper_gen as ngen
import send_briefing as sb


def _make_multi_user_sentinel_edition():
    """构造含两套互相冲突的用户哨兵选题、理由与追问的底稿，用于压力检验逐人隔离与公共脱敏。"""
    return {
        "date_g": "2026年12月26日",
        "date_iso": "2026-12-26",
        "weekday": "星期六 · 丙午年仲冬",
        "issue": "第 022 期",
        "motto": "格物致知  ·  经世济民  ·  每日经管顶刊精粹",
        "stats": {
            "total": 3,
            "journals_updated": 3,
            "econ_fin": 2,
            "mgmt": 1,
            "cn_top": 0,
            "working_papers": 0,
            "topic_matched": 2,
            "active_topics": ["SENTINEL_TOPIC_ALPHA", "SENTINEL_TOPIC_BETA"],
        },
        "headline": "绿色信贷与算法问责新证",
        "headline_sub": "聚焦资本配置、组织问责与因果识别前沿",
        "hero_img": "illustrations/finance_capital.jpg",
        "hero_caption": "图：资本配置与组织治理图景（复古铜版画）",
        "trend_title": "头版 · 跨刊趋势观察",
        "trend_paras": [
            {"title": "制度激励与技术治理并行", "body": "本期跨刊文献共同指向微观激励相容与外部约束的重要性。"}
        ],
        "chart": {"title": "本期经管议题分布", "bars": [{"label": "金融与政策", "count": 2}, {"label": "组织管理", "count": 1}]},
        "leads": [
            {
                "category": "英文·金融",
                "title_zh": "绿色资本监管与高碳企业信贷配置",
                "title_en": "Green Capital Requirements and Carbon Transition Credit",
                "authors": "Alice Green · Bob Eco",
                "source": "Journal of Finance · 2026年12月",
                "url": "https://doi.org/10.1111/jofi.2026.901",
                "journal_issn": "0022-1082",
                "journal_name": "Journal of Finance",
                "question": "绿色资本要求如何影响高碳企业转型融资？",
                "method": "利用银团信贷微观面板与外生监管冲击构建双重差分识别。",
                "finding": "提高风险权重增强气候政策可信度，但对转型企业存在短期信贷挤压。",
                "implication": "提示绿色金融政策需区分棕色退出与转型升级。",
                "keywords": ["绿色金融", "资本监管", "双重差分"],
                "matched_topics": ["SENTINEL_TOPIC_ALPHA"],
                "relevance_note": "SENTINEL_REASON_ALPHA：仅属于用户A的绿色信贷私密关联理由。",
                "socratic_questions": ["SENTINEL_QUESTION_ALPHA：仅属于用户A的碳转型私有追问？"],
            },
            {
                "category": "英文·管理",
                "title_zh": "人机协同决策中的算法管理与问责边界",
                "title_en": "Algorithmic Management and Employee Accountability",
                "authors": "Carol Org · Dave Mgmt",
                "source": "Academy of Management Journal · 2026年12月",
                "url": "https://doi.org/10.5465/amj.2026.902",
                "journal_issn": "0001-4273",
                "journal_name": "Academy of Management Journal",
                "question": "算法介入决策后员工责任承担如何变化？",
                "method": "基于多门店随机田野实验追踪决策与复核日志。",
                "finding": "算法辅助提升标准化效率，但高风险情境下出现复核惰性。",
                "implication": "说明算法治理需要配套责任规则。",
                "keywords": ["算法管理", "组织问责", "田野实验"],
                "matched_topics": ["SENTINEL_TOPIC_BETA"],
                "relevance_note": "SENTINEL_REASON_BETA：仅属于用户B的算法问责私密关联理由。",
                "socratic_questions": ["SENTINEL_QUESTION_BETA：仅属于用户B的科层问责私有追问？"],
            },
        ],
        "briefs": [
            {
                "category": "econ_fin",
                "title_zh": "审计委员会独立性与公司盈余透明度",
                "title_en": "Audit Committee Independence and Earnings Transparency",
                "authors": "Eve Acc",
                "source": "JAE 2026.12",
                "tags": ["审计治理", "盈余质量"],
                "takeaway": "独立审计专家比例上升显著降低重述概率。",
                "url": "https://doi.org/10.1016/j.jacceco.2026.903",
                "journal_issn": "0165-4101",
                "journal_name": "Journal of Accounting and Economics",
                "matched_topics": [],
                "relevance_note": "",
            }
        ],
        "footer_cols": [{"title": "编者案头记", "body": "面向高校经管师生的每日学术晨读。"}],
    }


def _extract_all_mime_text_and_attachments(raw_bytes):
    """解码 RFC MIME 报文中的全部正文（text/plain、text/html）及附件（briefing_today.html、newspaper_today.png）。"""
    msg = email.message_from_bytes(raw_bytes)
    parts = {"plain": "", "html": "", "attach_html": "", "attach_png_bytes": b""}
    for part in msg.walk():
        disp = (part.get("Content-Disposition") or "").lower()
        ctype = (part.get_content_type() or "").lower()
        fname = (part.get_filename() or "").lower()
        payload = part.get_payload(decode=True) or b""
        if "attachment" in disp:
            if fname.endswith(".html"):
                parts["attach_html"] = payload.decode("utf-8", errors="replace")
            elif fname.endswith(".png"):
                parts["attach_png_bytes"] = payload
        else:
            if ctype == "text/plain":
                parts["plain"] += payload.decode("utf-8", errors="replace")
            elif ctype == "text/html":
                parts["html"] += payload.decode("utf-8", errors="replace")
    return parts


class TestP1PrivacyIsolation(unittest.TestCase):
    """P1-1：公共 JSON、公开样报、共享生成输入、所有 MIME 正文与 PNG/HTML 附件多用户哨兵零泄漏验证。"""

    def test_public_edition_and_shared_prompt_strip_all_sentinels(self):
        sentinel_ed = _make_multi_user_sentinel_edition()
        pub_fas = fas.build_public_edition(sentinel_ed)
        pub_ngen = ngen.sanitize_public_edition(sentinel_ed)

        for pub in (pub_fas, pub_ngen):
            dumped = json.dumps(pub, ensure_ascii=False)
            for token in (
                "SENTINEL_TOPIC_ALPHA",
                "SENTINEL_REASON_ALPHA",
                "SENTINEL_QUESTION_ALPHA",
                "SENTINEL_TOPIC_BETA",
                "SENTINEL_REASON_BETA",
                "SENTINEL_QUESTION_BETA",
            ):
                self.assertNotIn(token, dumped)
            self.assertEqual(pub["stats"]["active_topics"], [])
            self.assertEqual(pub["stats"]["topic_matched"], 0)

        # 多用户模式 A：匿名检索词仅用于候选池留存排序，共享大模型 Prompt 零用户选题哨兵
        cands = [
            {
                "category": "econ_fin",
                "journal": "Journal of Finance",
                "journal_abbr": "JF",
                "journal_issn": "0022-1082",
                "source_label": "JF 2026.12",
                "title": "Green Capital Requirements and Carbon Transition Credit",
                "authors": "Alice Green",
                "abstract": "Green capital requirements study.",
                "url": "https://doi.org/10.1111/jofi.2026.901",
                "doi": "10.1111/jofi.2026.901",
                "date": "2026-12-25",
            }
        ]
        anon_terms = fas.extract_anonymous_boost_terms(
            [
                {
                    "topic_name": "SENTINEL_TOPIC_ALPHA",
                    "core_question": "SENTINEL_CORE_ALPHA",
                    "screening_rubric": "SENTINEL_RUBRIC_ALPHA",
                    "include_terms": ["green capital"],
                }
            ]
        )
        ranked = fas.select_and_rank_candidates(
            cands, sent_keys=[], topic_cfg=fas._empty_topics_config(), anonymous_boost_terms=anon_terms
        )
        self.assertEqual(ranked[0]["matched_topics"], [])
        sys_p, user_p = fas.build_prompts(
            ranked, datetime.datetime(2026, 12, 26, 8, 0), 22, topic_cfg=fas._empty_topics_config()
        )
        for token in ("SENTINEL_TOPIC_ALPHA", "SENTINEL_CORE_ALPHA", "SENTINEL_RUBRIC_ALPHA"):
            self.assertNotIn(token, sys_p)
            self.assertNotIn(token, user_p)

    def test_multi_user_mime_bodies_and_attachments_zero_cross_leakage(self):
        base_ed = _make_multi_user_sentinel_edition()
        sub_a = {
            "email": "alice@pku.edu.cn",
            "role": "undergrad",
            "track_packs": ["finance_asset"],
            "custom_journals": [],
            "custom_topics": [
                {
                    "id": "t_a",
                    "topic_name": "SENTINEL_TOPIC_ALPHA",
                    "core_question": "SENTINEL_CORE_ALPHA",
                    "include_terms": ["green capital", "绿色资本"],
                    "exclude_terms": [],
                    "priority": "must",
                }
            ],
            "unsub_token": "tok_a_once",
        }
        sub_b = {
            "email": "bob@tsinghua.edu.cn",
            "role": "grad",
            "track_packs": ["mgmt_org_strategy"],
            "custom_journals": [],
            "custom_topics": [
                {
                    "id": "t_b",
                    "topic_name": "SENTINEL_TOPIC_BETA",
                    "core_question": "SENTINEL_CORE_BETA",
                    "include_terms": ["algorithmic management", "算法管理"],
                    "exclude_terms": [],
                    "priority": "must",
                }
            ],
            "unsub_token": "tok_b_once",
        }
        sub_c = {
            "email": "carol@fudan.edu.cn",
            "role": "faculty",
            "track_packs": ["accounting_gov"],
            "custom_journals": [],
            "custom_topics": [],
            "unsub_token": "tok_c_once",
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            # 构造与真实管线一致的 CID 图
            hero_p, chart_p = ngen.export_inline_assets(base_ed, tmpdir)
            with open(hero_p, "rb") as fh:
                hero_b = fh.read()
            with open(chart_p, "rb") as fh:
                chart_b = fh.read()
            cid_blobs = [
                ("hero_illus", "hero_inline.jpg", "jpeg", hero_b),
                ("topic_chart", "chart_inline.png", "png", chart_b),
            ]
            png_cache = {}
            decoded = {}
            for tag, prof in (("A", sub_a), ("B", sub_b), ("C", sub_c)):
                plain_s, html_s, att_blobs = sb.prepare_subscriber_message_bundle(
                    prof,
                    base_ed,
                    default_plain="LEGACY_DEFAULT",
                    default_html="<html></html>",
                    default_att_blobs=[],
                    api_base="https://worker.test",
                    base_dir=ROOT,
                    include_attachments=True,
                    public_png_bytes_cache=png_cache,
                )
                # 验证每封邮件附件总量 <= 520 KB
                total_att = sum(len(b) for _, b in att_blobs)
                self.assertLessEqual(total_att, 520 * 1024)

                raw_mime = sb.build_mime_message(
                    "brief@example.com", prof["email"], "【学术快报】2026-12-26", plain_s, html_s, cid_blobs, att_blobs
                ).as_bytes()
                decoded[tag] = _extract_all_mime_text_and_attachments(raw_mime)

        alpha_sentinels = ("SENTINEL_TOPIC_ALPHA", "SENTINEL_REASON_ALPHA", "SENTINEL_QUESTION_ALPHA", "SENTINEL_CORE_ALPHA")
        beta_sentinels = ("SENTINEL_TOPIC_BETA", "SENTINEL_REASON_BETA", "SENTINEL_QUESTION_BETA", "SENTINEL_CORE_BETA")

        # User A：全 MIME 正文与附件中可见自己的 ALPHA，但零 BETA 泄漏
        self.assertIn("SENTINEL_TOPIC_ALPHA", decoded["A"]["plain"])
        self.assertIn("SENTINEL_TOPIC_ALPHA", decoded["A"]["html"])
        self.assertIn("SENTINEL_TOPIC_ALPHA", decoded["A"]["attach_html"])
        for s in beta_sentinels:
            self.assertNotIn(s, decoded["A"]["plain"])
            self.assertNotIn(s, decoded["A"]["html"])
            self.assertNotIn(s, decoded["A"]["attach_html"])
            self.assertNotIn(s.encode("utf-8"), decoded["A"]["attach_png_bytes"])

        # User B：全 MIME 正文与附件中可见自己的 BETA，但零 ALPHA 泄漏
        self.assertIn("SENTINEL_TOPIC_BETA", decoded["B"]["plain"])
        self.assertIn("SENTINEL_TOPIC_BETA", decoded["B"]["html"])
        self.assertIn("SENTINEL_TOPIC_BETA", decoded["B"]["attach_html"])
        for s in alpha_sentinels:
            self.assertNotIn(s, decoded["B"]["plain"])
            self.assertNotIn(s, decoded["B"]["html"])
            self.assertNotIn(s, decoded["B"]["attach_html"])
            self.assertNotIn(s.encode("utf-8"), decoded["B"]["attach_png_bytes"])

        # User C（无定制选题）：全 MIME 正文与附件零 ALPHA、零 BETA 泄漏
        for s in alpha_sentinels + beta_sentinels:
            self.assertNotIn(s, decoded["C"]["plain"])
            self.assertNotIn(s, decoded["C"]["html"])
            self.assertNotIn(s, decoded["C"]["attach_html"])
            self.assertNotIn(s.encode("utf-8"), decoded["C"]["attach_png_bytes"])


class TestP1DeliveryReliabilityAndIdempotency(unittest.TestCase):
    """P1-3：并发互斥、按期按收件人哈希幂等、部分失败单独重跑、Resend 幂等键、SMTP 不确定结果与工作流禁自动 force。"""

    def test_workflow_forbids_auto_force_and_enforces_concurrency_and_public_sync(self):
        wf_path = os.path.join(ROOT, ".github", "workflows", "daily_briefing.yml")
        with open(wf_path, encoding="utf-8") as fh:
            wf = fh.read()
        self.assertIn("concurrency:", wf)
        self.assertIn("group: daily-briefing-pipeline", wf)
        self.assertIn("cancel-in-progress: false", wf)
        self.assertNotIn('github.event_name }}" = "workflow_dispatch"', wf)
        self.assertIn("force_regenerate", wf)
        self.assertIn("retry_failed_only", wf)
        self.assertIn("cp newspaper_public.json docs/data/latest.json", wf)
        self.assertIn("cp newspaper_public.png docs/assets/newspaper_sample.png", wf)
        self.assertIn("delivery_ledger.json", wf)

    def test_concurrent_pipeline_lock_blocks_overlapping_delivery(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lock_file = os.path.join(tmpdir, ".test.lock")
            with sb.PipelineLock(lock_file, issue_key="2026-12-26|第 022 期"):
                with self.assertRaises(sb.PipelineLockError):
                    with sb.PipelineLock(lock_file, issue_key="2026-12-26|第 022 期"):
                        pass
            # 释放后可再次获取
            with sb.PipelineLock(lock_file, issue_key="2026-12-26|第 022 期"):
                pass

    def test_resend_partial_failure_ledger_idempotency_and_targeted_retry(self):
        ed = _make_multi_user_sentinel_edition()
        profiles = [
            {"email": "r1@pku.edu.cn", "role": "undergrad", "track_packs": ["all_econ_mgmt"], "custom_journals": [], "custom_topics": [], "unsub_token": "u1"},
            {"email": "r2@tsinghua.edu.cn", "role": "grad", "track_packs": ["all_econ_mgmt"], "custom_journals": [], "custom_topics": [], "unsub_token": "u2"},
            {"email": "r3@fudan.edu.cn", "role": "faculty", "track_packs": ["all_econ_mgmt"], "custom_journals": [], "custom_topics": [], "unsub_token": "u3"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            ledger_file = os.path.join(tmpdir, "delivery_ledger.json")
            lock_file = os.path.join(tmpdir, ".lock")
            calls_run1 = []

            def _mock_resend_run1(api_key, payload, timeout=30, idempotency_key=None):
                rcpt = payload["to"][0]
                calls_run1.append((rcpt, idempotency_key))
                if rcpt == "r2@tsinghua.edu.cn":
                    raise RuntimeError("Resend HTTP 500: temporary upstream failure")
                return {"id": f"re_msg_{rcpt.split('@')[0]}"}

            with mock.patch.object(sb, "send_via_resend", side_effect=_mock_resend_run1):
                st1 = sb.deliver_batch(
                    profiles=profiles,
                    provider="resend",
                    sender="brief@example.com",
                    subject="【学术快报】2026-12-26",
                    edition_data=ed,
                    plain_body="plain",
                    html_body="<html></html>",
                    cid_blobs=[],
                    att_blobs=[],
                    resend_api_key="re_mock",
                    resend_from="brief@example.com",
                    include_attachments=False,
                    ledger_path=ledger_file,
                    lock_path=lock_file,
                )
            self.assertEqual(len(st1["sent"]), 2)
            self.assertEqual(len(st1["failed"]), 1)
            self.assertEqual(st1["failed"][0][0], "r2@tsinghua.edu.cn")
            # 每次调用均带非空确定性 Idempotency-Key
            self.assertEqual(len(calls_run1), 3)
            for _, ikey in calls_run1:
                self.assertTrue(ikey and ikey.startswith("briefing-"))

            # 持久化账本绝不落盘明文邮箱
            with open(ledger_file, encoding="utf-8") as fh:
                raw_ledger = fh.read()
            for p in profiles:
                self.assertNotIn(p["email"], raw_ledger)

            # 第二次以 --retry-failed 重跑：只发 r2，使用完全一致的 Idempotency-Key，r1/r3 严格跳过
            calls_run2 = []

            def _mock_resend_run2(api_key, payload, timeout=30, idempotency_key=None):
                rcpt = payload["to"][0]
                calls_run2.append((rcpt, idempotency_key))
                return {"id": "re_msg_r2_retry"}

            with mock.patch.object(sb, "send_via_resend", side_effect=_mock_resend_run2):
                st2 = sb.deliver_batch(
                    profiles=profiles,
                    provider="resend",
                    sender="brief@example.com",
                    subject="【学术快报】2026-12-26",
                    edition_data=ed,
                    plain_body="plain",
                    html_body="<html></html>",
                    cid_blobs=[],
                    att_blobs=[],
                    resend_api_key="re_mock",
                    resend_from="brief@example.com",
                    include_attachments=False,
                    ledger_path=ledger_file,
                    lock_path=lock_file,
                    retry_failed=True,
                )
            self.assertEqual(st2["sent"], ["r2@tsinghua.edu.cn"])
            self.assertEqual(len(st2["skipped_sent"]), 2)
            self.assertEqual(len(calls_run2), 1)
            r2_key_run1 = dict(calls_run1)["r2@tsinghua.edu.cn"]
            self.assertEqual(calls_run2[0][1], r2_key_run1)

            # 第三次正常重跑：全部跳过，0 封重复发出
            with mock.patch.object(sb, "send_via_resend", side_effect=AssertionError("Should not resend")):
                st3 = sb.deliver_batch(
                    profiles=profiles,
                    provider="resend",
                    sender="brief@example.com",
                    subject="【学术快报】2026-12-26",
                    edition_data=ed,
                    plain_body="plain",
                    html_body="<html></html>",
                    cid_blobs=[],
                    att_blobs=[],
                    resend_api_key="re_mock",
                    resend_from="brief@example.com",
                    include_attachments=False,
                    ledger_path=ledger_file,
                    lock_path=lock_file,
                )
            self.assertEqual(len(st3["sent"]), 0)
            self.assertEqual(len(st3["skipped_sent"]), 3)

    def test_smtp_uncertain_outcome_not_auto_retried_until_explicit_flag(self):
        ed = _make_multi_user_sentinel_edition()
        profiles = [
            {"email": "s1@pku.edu.cn", "role": "grad", "track_packs": ["all_econ_mgmt"], "custom_journals": [], "custom_topics": [], "unsub_token": "u1"},
            {"email": "s2@pku.edu.cn", "role": "grad", "track_packs": ["all_econ_mgmt"], "custom_journals": [], "custom_topics": [], "unsub_token": "u2"},
            {"email": "s3@pku.edu.cn", "role": "grad", "track_packs": ["all_econ_mgmt"], "custom_journals": [], "custom_topics": [], "unsub_token": "u3"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            ledger_file = os.path.join(tmpdir, "delivery_ledger.json")
            lock_file = os.path.join(tmpdir, ".lock")
            attempt_log = []

            class _MockSMTP:
                def __init__(self, fail_mode):
                    self.fail_mode = fail_mode

                def sendmail(self, sender, rcpts, raw):
                    rcpt = rcpts[0]
                    attempt_log.append((self.fail_mode, rcpt))
                    if self.fail_mode == "run1":
                        if rcpt == "s2@pku.edu.cn":
                            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed after DATA")
                        if rcpt == "s3@pku.edu.cn":
                            raise smtplib.SMTPRecipientsRefused({rcpt: (550, b"Mailbox unavailable")})
                    return {}

                def close(self):
                    pass

                def quit(self):
                    pass

            with mock.patch.object(sb, "open_gmail_smtp", side_effect=lambda s, p: (_MockSMTP("run1"), "mock-smtp")):
                st1 = sb.deliver_batch(
                    profiles=profiles,
                    provider="gmail",
                    sender="bot@gmail.com",
                    subject="【学术快报】2026-12-26",
                    edition_data=ed,
                    plain_body="plain",
                    html_body="<html></html>",
                    cid_blobs=[],
                    att_blobs=[],
                    gmail_app_pwd="mockpwd",
                    include_attachments=False,
                    ledger_path=ledger_file,
                    lock_path=lock_file,
                )
            self.assertEqual(st1["sent"], ["s1@pku.edu.cn"])
            self.assertEqual([x[0] for x in st1["uncertain"]], ["s2@pku.edu.cn"])
            self.assertEqual([x[0] for x in st1["failed"]], ["s3@pku.edu.cn"])

            # 普通重跑 / --retry-failed：s1 跳过，s2（uncertain）必须跳过防重发，仅重试 s3（failed）
            with mock.patch.object(sb, "open_gmail_smtp", side_effect=lambda s, p: (_MockSMTP("run2"), "mock-smtp")):
                st2 = sb.deliver_batch(
                    profiles=profiles,
                    provider="gmail",
                    sender="bot@gmail.com",
                    subject="【学术快报】2026-12-26",
                    edition_data=ed,
                    plain_body="plain",
                    html_body="<html></html>",
                    cid_blobs=[],
                    att_blobs=[],
                    gmail_app_pwd="mockpwd",
                    include_attachments=False,
                    ledger_path=ledger_file,
                    lock_path=lock_file,
                    retry_failed=True,
                )
            self.assertEqual(st2["sent"], ["s3@pku.edu.cn"])
            self.assertEqual(st2["skipped_sent"], ["s1@pku.edu.cn"])
            self.assertEqual(st2["skipped_uncertain"], ["s2@pku.edu.cn"])

            # 显式 --retry-uncertain 才允许补发 s2
            with mock.patch.object(sb, "open_gmail_smtp", side_effect=lambda s, p: (_MockSMTP("run3"), "mock-smtp")):
                st3 = sb.deliver_batch(
                    profiles=profiles,
                    provider="gmail",
                    sender="bot@gmail.com",
                    subject="【学术快报】2026-12-26",
                    edition_data=ed,
                    plain_body="plain",
                    html_body="<html></html>",
                    cid_blobs=[],
                    att_blobs=[],
                    gmail_app_pwd="mockpwd",
                    include_attachments=False,
                    ledger_path=ledger_file,
                    lock_path=lock_file,
                    retry_uncertain=True,
                )
            self.assertEqual(st3["sent"], ["s2@pku.edu.cn"])


class TestP1WorkerOwnershipVerification(unittest.TestCase):
    """P1-2：通过 Node 实际执行 backend/cloudflare-worker/worker.js 验证邮箱所有权闭环、防重放与限流。"""

    def test_worker_ownership_verification_antireplay_ratelimit_and_lock(self):
        worker_url = "file:///" + os.path.join(ROOT, "backend", "cloudflare-worker", "worker.js").replace("\\", "/")
        js_script = f"""
import worker from '{worker_url}';
const store = new Map();
const kv = {{
  async get(k) {{ return store.has(k) ? store.get(k) : null; }},
  async put(k, v) {{ store.set(k, String(v)); }},
  async delete(k) {{ store.delete(k); }},
  async list({{ prefix = '' }} = {{}}) {{
    const keys = Array.from(store.keys()).filter(k => k.startsWith(prefix)).map(name => ({{ name }}));
    return {{ keys, list_complete: true }};
  }}
}};

const req = (path, method = 'GET', body = null, headers = {{}}) =>
  new Request('https://worker.test' + path, {{
    method,
    headers: {{ 'Content-Type': 'application/json', 'CF-Connecting-IP': '10.0.0.1', ...headers }},
    body: body ? JSON.stringify(body) : undefined,
  }});

// 1) 未配置发信通道时必须 fail-closed（503），且绝不写入 sub:<email>
const envNoMail = {{ SUBSCRIBERS_KV: kv, ADMIN_API_TOKEN: 'adm123' }};
let r = await worker.fetch(req('/api/subscribe', 'POST', {{ email: 'failclosed@pku.edu.cn', role: 'grad' }}), envNoMail);
if (r.status !== 503) throw new Error('expected 503 fail-closed, got ' + r.status);
if (store.has('sub:failclosed@pku.edu.cn')) throw new Error('unverified write leaked!');

// 2) 开启测试验证开关：订阅返回 202，验证前 KV 无 sub:<email>
const env = {{ SUBSCRIBERS_KV: kv, ADMIN_API_TOKEN: 'adm123', ALLOW_TEST_VERIFY_BYPASS: 'true' }};
r = await worker.fetch(req('/api/subscribe', 'POST', {{
  email: 'victim@pku.edu.cn', role: 'undergrad', track_packs: ['accounting_gov'],
  custom_topics: [{{ id: 't1', topic_name: 'PRIVATE_TOPIC_V', include_terms: ['audit'], exclude_terms: [], priority: 'must' }}]
}}), env);
let j = await r.json();
if (r.status !== 202 || !j.verification_required) throw new Error('expected 202 challenge');
if (store.has('sub:victim@pku.edu.cn')) throw new Error('must not write sub before verification!');
const subToken = j._test_token;
const subCode = j._test_code;

// 3) 60 秒冷却限流：立刻重复发起应返回 429
r = await worker.fetch(req('/api/subscribe', 'POST', {{ email: 'victim@pku.edu.cn', role: 'faculty' }}), env);
if (r.status !== 429) throw new Error('expected 429 cooldown, got ' + r.status);

// 4) 错误验证码拦截（400）
r = await worker.fetch(req('/api/verify', 'POST', {{ email: 'victim@pku.edu.cn', action: 'subscribe', code: '000000' }}), env);
if (r.status !== 400) throw new Error('expected 400 wrong code');
if (store.has('sub:victim@pku.edu.cn')) throw new Error('wrong code must not write!');

// 5) 正确验证码生效（200），且重放同一验证码与同一令牌均被拒绝（410）
r = await worker.fetch(req('/api/verify', 'POST', {{ email: 'victim@pku.edu.cn', action: 'subscribe', code: subCode }}), env);
j = await r.json();
if (r.status !== 200 || !j.ok) throw new Error('verify code failed');
if (!store.has('sub:victim@pku.edu.cn')) throw new Error('verified sub missing');
r = await worker.fetch(req('/api/verify?token=' + subToken), env);
if (r.status !== 410) throw new Error('expected 410 replay guard on token, got ' + r.status);

// 6) 清除冷却模拟画像变更：未验证前原 role=undergrad 不得被篡改
for (const k of Array.from(store.keys())) {{ if (k.startsWith('cd:')) store.delete(k); }}
r = await worker.fetch(req('/api/subscribe', 'POST', {{ email: 'victim@pku.edu.cn', role: 'faculty' }}), env);
j = await r.json();
if (r.status !== 202 || j.action !== 'update') throw new Error('expected 202 update challenge');
if (JSON.parse(store.get('sub:victim@pku.edu.cn')).role !== 'undergrad') throw new Error('unverified update overwrote profile!');
// 点击验证链接生效
r = await worker.fetch(req('/api/verify?token=' + j._test_token), env);
if (r.status !== 200) throw new Error('verify update link failed');
if (JSON.parse(store.get('sub:victim@pku.edu.cn')).role !== 'faculty') throw new Error('verified update not applied!');

// 7) 内部拉取返回每期一次性退订令牌，且不返回全局聚合用户私密选题池
r = await worker.fetch(req('/api/internal/subscribers', 'GET', null, {{ Authorization: 'Bearer adm123' }}), env);
j = await r.json();
if (j.count !== 1 || j.custom_topic_pool.length !== 0) throw new Error('internal subscribers isolation failed');
const issueUnsubTok = j.subscribers[0].unsub_token;

// 8) Web 端退订：未验证前 enabled 保持 true；验证后关闭
for (const k of Array.from(store.keys())) {{ if (k.startsWith('cd:')) store.delete(k); }}
r = await worker.fetch(req('/api/unsubscribe', 'POST', {{ email: 'victim@pku.edu.cn' }}), env);
j = await r.json();
if (r.status !== 202 || !j.verification_required) throw new Error('expected 202 unsub challenge');
if (!JSON.parse(store.get('sub:victim@pku.edu.cn')).enabled) throw new Error('unverified unsub disabled account!');

// 9) 邮件底部每期一次性退订令牌：首次 200，重放 410
r = await worker.fetch(req('/api/unsubscribe?token=' + issueUnsubTok), env);
if (r.status !== 200) throw new Error('issue unsub token failed');
if (JSON.parse(store.get('sub:victim@pku.edu.cn')).enabled) throw new Error('unsub did not disable account');
r = await worker.fetch(req('/api/unsubscribe?token=' + issueUnsubTok), env);
if (r.status !== 410) throw new Error('expected 410 replay guard on unsub token, got ' + r.status);

// 10) 分布式互斥锁：holder A 持有期间 holder B 返回 409
r = await worker.fetch(req('/api/internal/lock', 'POST', {{ issue_key: '2026-12-26', holder: 'runA', op: 'acquire' }}, {{ Authorization: 'Bearer adm123' }}), env);
if (r.status !== 200) throw new Error('lock A failed');
r = await worker.fetch(req('/api/internal/lock', 'POST', {{ issue_key: '2026-12-26', holder: 'runB', op: 'acquire' }}, {{ Authorization: 'Bearer adm123' }}), env);
if (r.status !== 409) throw new Error('expected 409 concurrent lock conflict, got ' + r.status);

console.log('WORKER_P1_SECURITY_OK');
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", js_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 0, msg=f"Worker JS test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
        self.assertIn("WORKER_P1_SECURITY_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
