"""Offline tests for GRIM granularity guards, scientific p-values, and XLSX layout detection."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import check_test_statistic
from litmus.detectors.duplicates import detect_duplicate_blocks
from litmus.ingest import ContentCache
from litmus.jats import extract_jats_stat_claims
from litmus.models import ConfidenceTier, PaperTable
from litmus.parse import load_xlsx_tables, normalize_p_value
from litmus.sweep import _audit_table_grim, audit_paper_from_epmc_record


def _audit_xml(xml: str, *, doi: str = "10.1038/precision-test-2026") -> dict:
    def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
        if "eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi" in url:
            return xml.encode("utf-8")
        if "api.crossref.org/works/" in url:
            return json.dumps({"message": {"title": ["Precision Test Paper"]}}).encode("utf-8")
        raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

    with tempfile.TemporaryDirectory() as tmp:
        cache = ContentCache(Path(tmp) / "cache", fetcher=fake_fetch)
        return audit_paper_from_epmc_record(
            {
                "doi": doi,
                "pmcid": "PMC9900011",
                "title": "Precision Test Paper",
                "journalTitle": "Test Journal",
                "pubYear": 2026,
                "inEPMC": "N",
                "hasSuppl": "N",
            },
            cache,
            Path(tmp) / "out",
        )


class TestGrimGranularityGuards(unittest.TestCase):
    def test_continuous_prose_means_are_not_grim_audited(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <body>
    <p>Cord blood insulin (uIU/mL) 2.98 ± 2.24 (n = 18),
       glucose (mg/dL) 3.08 ± 2.72 (n = 10),
       HOMA-IR 0.60 ± 0.56 (n = 18), and hepatic glucose uptake (fold) 0.56 ± 0.65 (n = 10).</p>
  </body>
</article>
"""
        claims = extract_jats_stat_claims(xml)
        self.assertEqual(len([c for c in claims if c["kind"] == "mean_sd"]), 4)
        result = _audit_xml(xml)
        self.assertEqual(result["findings_count"], 0)
        self.assertEqual(result["verified_count"], 0)

    def test_score_prose_means_still_grim_audited(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <body><p>Baseline score was 2.51 ± 1.52 (n = 21).</p></body>
</article>
"""
        result = _audit_xml(xml)
        codes = [f["code"] for f in result["findings"]]
        self.assertIn("GRIM_IMPOSSIBLE", codes)
        self.assertEqual(result["verified_count"], 1)

    def test_continuous_table_column_is_not_grim_verified(self) -> None:
        table = PaperTable(
            table_id="Table 1",
            source_file="PMC9900011.xml",
            source_sha256="a" * 64,
            headers=("Measure", "Control (n = 50)"),
            rows=(
                ("Age (years)", "34.13 ± 5.20"),
                ("BMI", "22.37 ± 3.10"),
                ("Glucose", "96.17 ± 12.10"),
                ("Cholesterol", "187.33 ± 20.10"),
            ),
            caption="Baseline characteristics by group",
        )
        self.assertEqual(_audit_table_grim((table,)), [])

    def test_integer_consistent_table_column_confirms_isolated_impossibility(self) -> None:
        table = PaperTable(
            table_id="Table 4",
            source_file="PMC9900011.xml",
            source_sha256="a" * 64,
            headers=("Time point", "Conventional group(N = 21)"),
            rows=(
                ("2 weeks", "1.33 ± 1.20"),
                ("2 months", "0.29 ± 0.64"),
                ("6 months", "1.33 ± 1.06"),
                ("12 months", "2.51 ± 1.52"),
            ),
            caption="Postoperative outcomes by group",
        )
        hits = _audit_table_grim((table,))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "GRIM_IMPOSSIBLE")
        self.assertIn(":row4", hits[0].location)


class TestScientificPValueNormalization(unittest.TestCase):
    def test_normalizes_scientific_notation_forms(self) -> None:
        self.assertEqual(normalize_p_value("5.8 × 10⁻⁴"), "0.00058")
        self.assertEqual(normalize_p_value("5.8 × 10^-4"), "0.00058")
        self.assertEqual(normalize_p_value("5.8e-4"), "0.00058")
        self.assertEqual(normalize_p_value("0.05"), "0.05")

    def test_scientific_p_value_is_not_flagged_as_impossible(self) -> None:
        hit = check_test_statistic("t", "4.92", "5.8 × 10⁻⁴", df1=8)
        self.assertIsNone(hit)
        self.assertIsNone(check_test_statistic("t", "4.92", "5.8e-4", df1=8))


class TestXlsxMultiBlockDetection(unittest.TestCase):
    def test_multi_block_sheet_splits_into_local_header_blocks(self) -> None:
        import openpyxl

        x_a = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        y_a = [101.2, 87.6, 143.9, 92.4, 118.7, 76.3, 154.1, 99.8, 131.5, 84.2]
        w_b = [3.14, 2.71, 1.41, 1.73, 2.23, 0.58, 4.19, 6.28, 5.55, 0.99]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "supp.xlsx"
            wb = openpyxl.Workbook()
            panels = wb.active
            panels.title = "Panels"
            panels.append(["Panel A", None, None, "Panel B", None])
            panels.append(["x", "y", None, "x", "w"])
            for a, b, w in zip(x_a, y_a, w_b):
                panels.append([a, b, None, a, w])
            clean_ws = wb.create_sheet("Clean")
            clean_ws.append(["x", "copy"])
            for i, v in enumerate(
                [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55], start=1
            ):
                clean_ws.append([v, v])
            wb.save(path)
            wb.close()

            tables = load_xlsx_tables(path)
            panel_tables = [t for t in tables if t.sheet_name == "Panels"]
            self.assertEqual(len(panel_tables), 2)
            self.assertTrue(all(not t.multi_block for t in panel_tables))
            self.assertEqual(
                panel_tables[0].headers, ("Panel A / x", "Panel A / y")
            )
            self.assertEqual(panel_tables[0].rows[0], ("12.34", "101.2"))
            self.assertEqual(panel_tables[1].headers, ("Panel B / x", "Panel B / w"))

            hits = detect_duplicate_blocks(tables)
            clean_hits = [h for h in hits if h.location == "supp:Clean:x <-> supp:Clean:copy"]
            self.assertEqual(len(clean_hits), 1)
            self.assertEqual(clean_hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)
            # Shared panel column is still visible, but capped at human review.
            panel_hits = [h for h in hits if "Panel" in h.location]
            self.assertTrue(any(h.tier == ConfidenceTier.NEEDS_HUMAN_REVIEW for h in panel_hits))
            self.assertTrue(all(not h.public_eligible for h in panel_hits))


if __name__ == "__main__":
    unittest.main()
