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
from litmus.models import PaperTable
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
    def test_multi_block_sheet_is_flagged_and_skipped_for_duplicate_scan(self) -> None:
        import openpyxl

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "supp.xlsx"
            wb = openpyxl.Workbook()
            complex_ws = wb.active
            complex_ws.title = "Figure 4"
            complex_ws.append(["Figure 4a", None, None, "Figure 4b", None])
            complex_ws.append(["Size (nm)", "Avg (nm)", "SD (nm)", "Time (s)", "Signal"])
            for i in range(1, 11):
                complex_ws.append([i * 0.5, i * 0.5 + 10, 0.1, i * 0.5, i * 0.5 + 10])
            clean_ws = wb.create_sheet("Clean")
            clean_ws.append(["x", "copy"])
            for i in range(1, 11):
                clean_ws.append([12.34 + i * 1.37, 12.34 + i * 1.37])
            wb.save(path)
            wb.close()

            tables = load_xlsx_tables(path)
            by_sheet = {t.sheet_name: t for t in tables}
            self.assertTrue(by_sheet["Figure 4"].multi_block)
            self.assertFalse(by_sheet["Clean"].multi_block)
            # The complex sheet is skipped entirely; the clean in-sheet copy is still detected.
            hits = detect_duplicate_blocks(tables)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].code, "DUP_IDENTICAL")
            self.assertEqual(hits[0].location, "supp:Clean:x <-> supp:Clean:copy")


if __name__ == "__main__":
    unittest.main()
