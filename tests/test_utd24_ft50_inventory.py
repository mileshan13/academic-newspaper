# -*- coding: utf-8 -*-
"""Stage 2 Inventory & Contract Tests: UTD24 ∪ FT50 (2026-04-29) + Retained Journals + Cross-Layer Sync."""
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import fetch_and_summarize as fas
import send_briefing as sb


class TestUTD24FT50InventoryAndSync(unittest.TestCase):
    def test_utd24_and_ft50_complete_deduplicated_union_enabled_by_default(self):
        # Provenance & exact list sizes
        self.assertEqual(len(fas.UTD24_ISSNS), 24)
        self.assertEqual(len(fas.FT50_ISSNS), 50)
        # UTD24 ∩ FT50-2026 = 23 (IJOC is UTD24-only); union = 51
        self.assertEqual(fas.UTD24_ISSNS - fas.FT50_ISSNS, frozenset({"0899-1499"}))
        union_51 = fas.UTD24_ISSNS | fas.FT50_ISSNS
        self.assertEqual(len(union_51), 51)

        # Default main pool covers 100% of UTD24 ∪ FT50-2026 + 10 retained existing journals = 61
        main_pool = {**fas.ECON_FIN_ISSN_MAP, **fas.MGMT_ISSN_MAP}
        self.assertEqual(len(main_pool), 61)
        self.assertEqual(len(fas.ECON_FIN_ISSN_MAP), 25)
        self.assertEqual(len(fas.MGMT_ISSN_MAP), 36)
        self.assertTrue(set(fas.ECON_FIN_ISSN_MAP).isdisjoint(set(fas.MGMT_ISSN_MAP)))
        self.assertTrue(fas.UTD24_ISSNS.issubset(main_pool.keys()))
        self.assertTrue(fas.FT50_ISSNS.issubset(main_pool.keys()))

        # Retained non-UTD24/FT50-2026 existing journals (10 total, including Organization Studies from 2016 FT50)
        retained = set(main_pool.keys()) - union_51
        expected_retained = {
            "0034-6535",  # REStat
            "1542-4766",  # JEEA
            "0304-3932",  # JME
            "0047-2727",  # JPubE
            "0734-306X",  # JOLE
            "0304-4076",  # JoE
            "0735-0015",  # JBES
            "1945-7782",  # AEJ:Applied
            "1945-7731",  # AEJ:Policy
            "0170-8406",  # Organization Studies (retained from existing pool / 2016 FT50)
        }
        self.assertEqual(retained, expected_retained)

        # Zero overlap between main pool and EXPANDED_WHITELIST_ISSNS
        self.assertTrue(set(main_pool.keys()).isdisjoint(set(fas.EXPANDED_WHITELIST_ISSNS.keys())))
        self.assertEqual(len(fas.EXPANDED_WHITELIST_ISSNS), 20)
        # 2016 FT50 removed titles (HR & JBE) preserved in next-tier whitelist
        self.assertIn("0018-7267", fas.EXPANDED_WHITELIST_ISSNS)
        self.assertIn("0167-4544", fas.EXPANDED_WHITELIST_ISSNS)

    def test_two_joms_and_ijoc_explicit_disambiguation(self):
        main_pool = {**fas.ECON_FIN_ISSN_MAP, **fas.MGMT_ISSN_MAP}
        # 1) Journal of Management (JOM) vs Journal of Operations Management (JOpM)
        self.assertEqual(main_pool["0149-2063"], ("Journal of Management", "JOM"))
        self.assertEqual(main_pool["0272-6963"], ("Journal of Operations Management", "JOpM"))
        self.assertNotIn("0149-2063", fas.UTD24_ISSNS)
        self.assertIn("0149-2063", fas.FT50_ISSNS)
        self.assertIn("0272-6963", fas.UTD24_ISSNS)
        self.assertIn("0272-6963", fas.FT50_ISSNS)

        # 2) INFORMS Journal on Computing (IJOC): UTD24-only, print ISSN 1091-9856 normalizes to OpenAlex issn_l 0899-1499
        self.assertEqual(main_pool["0899-1499"], ("INFORMS Journal on Computing", "IJOC"))
        self.assertEqual(fas.normalize_issn("1091-9856"), "0899-1499")
        self.assertEqual(fas.normalize_issn("1526-5528"), "0899-1499")
        self.assertEqual(sb._normalize_issn("1091-9856"), "0899-1499")

        # 3) Track-pack routing strictly separates JOM, JOpM, JMIS, and IJOC (zero cross-pack bleeding)
        jom_paper = {"issn": "0149-2063", "jname": "journal of management", "source": "JOM 2026.12", "haystack": "strategy"}
        jopm_paper = {"issn": "0272-6963", "jname": "journal of operations management", "source": "JOpM 2026.12", "haystack": "supply chain"}
        jmis_paper = {"issn": "0742-1222", "jname": "journal of management information systems", "source": "JMIS 2026.12", "haystack": "cybersecurity"}
        ijoc_paper_print_issn = {"issn": "1091-9856", "jname": "informs journal on computing", "source": "IJOC 2026.12", "haystack": "optimization"}

        self.assertTrue(sb._paper_matches_track_pack(jom_paper, "mgmt_org_strategy"))
        self.assertFalse(sb._paper_matches_track_pack(jom_paper, "marketing_ops_is"))

        self.assertTrue(sb._paper_matches_track_pack(jopm_paper, "marketing_ops_is"))
        self.assertFalse(sb._paper_matches_track_pack(jopm_paper, "mgmt_org_strategy"))

        self.assertTrue(sb._paper_matches_track_pack(jmis_paper, "marketing_ops_is"))
        self.assertFalse(sb._paper_matches_track_pack(jmis_paper, "mgmt_org_strategy"))

        self.assertTrue(sb._paper_matches_track_pack(ijoc_paper_print_issn, "marketing_ops_is"))
        self.assertTrue(sb._paper_matches_track_pack(ijoc_paper_print_issn, "econometrics_methods"))

    def test_openalex_batches_portal_worker_and_send_briefing_sync(self):
        main_issns = set(fas.ECON_FIN_ISSN_MAP) | set(fas.MGMT_ISSN_MAP)
        # Every OpenAlex batch <= 10 ISSNs, pairwise disjoint, union == main_issns
        seen = set()
        for name, bmap, _, _ in fas.ENGLISH_OPENALEX_BATCHES:
            self.assertLessEqual(len(bmap), 10, f"Batch {name} exceeds 10 ISSNs")
            self.assertTrue(seen.isdisjoint(bmap.keys()), f"Duplicate ISSN in batch {name}")
            seen.update(bmap.keys())
        self.assertEqual(seen, main_issns)

        # Portal ECON_MGMT_CALIBRATION_ISSNS must match 61 main-pool ISSNs 100%
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as fh:
            portal = fh.read()
        m = re.search(r"const ECON_MGMT_CALIBRATION_ISSNS\s*=\s*\[(.*?)\];", portal, re.S)
        self.assertIsNotNone(m)
        portal_issns = set(re.findall(r'"(\d{4}-\d{3}[\dXx])"', m.group(1)))
        self.assertEqual(portal_issns, main_issns)
        # Quick-pick chips must NOT contain main-pool ISSNs
        qp_section = portal[portal.index("j-quick-picks"):portal.index("selectedJournalTags")]
        qp_issns = set(re.findall(r'data-issn="(\d{4}-\d{3}[\dXx])"', qp_section))
        self.assertTrue(qp_issns.isdisjoint(main_issns))

        # Worker TRACK_PACK_SUPPLEMENT_JOURNALS must match fetch_and_summarize supplement_issns & be disjoint from main pool
        with open(os.path.join(ROOT, "backend", "cloudflare-worker", "worker.js"), encoding="utf-8") as fh:
            worker = fh.read()
        mw = re.search(r"const TRACK_PACK_SUPPLEMENT_JOURNALS\s*=\s*\{(.*?)\n\};", worker, re.S)
        self.assertIsNotNone(mw)
        worker_sup_issns = set(re.findall(r'issn:\s*"(\d{4}-\d{3}[\dXx])"', mw.group(1)))
        fas_sup_issns = {
            issn
            for pk, meta in fas.TRACK_PACKS.items()
            if pk != "all_econ_mgmt"
            for issn in meta["supplement_issns"]
        }
        self.assertEqual(worker_sup_issns, fas_sup_issns)
        self.assertTrue(worker_sup_issns.isdisjoint(main_issns))
        self.assertTrue(worker_sup_issns.issubset(set(fas.EXPANDED_WHITELIST_ISSNS.keys())))

        # send_briefing TRACK_PACKS core + supplement ISSNs must cover every pack's fetch_and_summarize ISSNs
        for pk, meta in fas.TRACK_PACKS.items():
            if pk == "all_econ_mgmt":
                continue
            expected_pack_issns = set(meta["core_issns"]) | set(meta["supplement_issns"])
            self.assertEqual(sb.TRACK_PACKS[pk]["issns"], expected_pack_issns, f"Track pack mismatch: {pk}")

    def test_hbr_atom_parser_filters_editorial_roundups_and_resolves_urls(self):
        sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <ns6:feed xmlns:ns6="http://www.w3.org/2005/Atom">
          <ns6:entry>
            <ns6:title>The 10 Most Popular HBR Articles of 2026</ns6:title>
            <ns6:updated>2026-12-24T10:00:00Z</ns6:updated>
            <ns6:link href="/2026/12/popular-2026" rel="alternate"/>
            <ns6:author><ns6:name>HBR Editors</ns6:name></ns6:author>
            <ns6:summary>Annual roundup.</ns6:summary>
          </ns6:entry>
          <ns6:entry>
            <ns6:title>When Hedging Makes Marketing Language More Persuasive</ns6:title>
            <ns6:updated>2026-12-24T12:00:00Z</ns6:updated>
            <ns6:link href="/2026/12/when-hedging-makes-marketing-language-more-persuasive" rel="alternate"/>
            <ns6:author><ns6:name>Avery Forman</ns6:name></ns6:author>
            <ns6:summary>&lt;p&gt;Based on 4.7 million Amazon reviews.&lt;/p&gt;</ns6:summary>
          </ns6:entry>
        </ns6:feed>"""
        with mock.patch.object(fas, "http_get_text", return_value=sample_xml):
            items = fas.fetch_hbr_atom(limit=4)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["journal"], "Harvard Business Review")
        self.assertEqual(items[0]["journal_abbr"], "HBR")
        self.assertEqual(items[0]["journal_issn"], "0017-8012")
        self.assertEqual(items[0]["url"], "https://hbr.org/2026/12/when-hedging-makes-marketing-language-more-persuasive")
        self.assertEqual(items[0]["authors"], "Avery Forman")

        # Verify INFORMS code repository stub filtering
        self.assertTrue(fas.SKIP_TITLE_PATTERNS.search("Code and Data Repository for On-the-fly Algorithm"))
        self.assertFalse(fas.SKIP_TITLE_PATTERNS.search("On-the-fly Optimization for Stochastic Routing"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
