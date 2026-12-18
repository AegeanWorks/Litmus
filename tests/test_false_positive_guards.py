"""Offline regression tests for false-positive guards in duplicate and statcheck detectors."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import (
    check_test_statistic,
    detect_duplicate_blocks,
)
from litmus.models import ConfidenceTier, PaperTable
from litmus.xthreads import build_thread_posts, lint_thread_posts, weighted_x_length


class TestDuplicateFalsePositiveGuards(unittest.TestCase):
    def test_sequential_index_columns_are_skipped(self) -> None:
        vals_a = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        vals_b = [4.01, 9.73, 2.56, 7.14, 6.09, 3.42, 8.85, 5.37, 1.98, 7.66]
        table1 = PaperTable(
            table_id="Table 1",
            source_file="PMC1.xml",
            source_sha256="a" * 64,
            headers=("NO", "Metabolite", "MW"),
            rows=tuple((str(i), f"M{i}", f"{v:.2f}") for i, v in enumerate(vals_a, 1)),
        )
        table2 = PaperTable(
            table_id="Table 2",
            source_file="PMC1.xml",
            source_sha256="a" * 64,
            headers=("NO", "Metabolite", "hERG"),
            rows=tuple((str(i), f"M{i}", f"{v:.2f}") for i, v in enumerate(vals_b, 1)),
        )
        self.assertEqual(detect_duplicate_blocks((table1, table2)), [])

    def test_dotted_index_header_is_skipped(self) -> None:
        vals_a = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        vals_b = [4.01, 9.73, 2.56, 7.14, 6.09, 3.42, 8.85, 5.37, 1.98, 7.66]
        table = PaperTable(
            table_id="Table 1",
            source_file="t1.csv",
            source_sha256="a" * 64,
            headers=("No.", "No.", "Val A", "Val B"),
            rows=tuple(
                (str(i), str(i + 1), f"{a:.2f}", f"{b:.2f}")
                for i, (a, b) in enumerate(zip(vals_a, vals_b), 1)
            ),
        )
        self.assertEqual(detect_duplicate_blocks((table,)), [])

    def test_cross_table_identical_headers_downgrade_to_review(self) -> None:
        pop = [3.47, 29.59, 0.14, 286.82, 0.08, 5.15, 31.94, 6.19]
        table1 = PaperTable(
            table_id="Table 1",
            source_file="PMC1.xml",
            source_sha256="a" * 64,
            headers=("Country", "Population aged 50 + , millions", "GDP"),
            rows=tuple(
                (f"C{i}", f"{v:.2f}", f"{2_000 + i * 1000:,}") for i, v in enumerate(pop)
            ),
        )
        table2 = PaperTable(
            table_id="Table 2",
            source_file="PMC1.xml",
            source_sha256="a" * 64,
            headers=("Country", "Population aged 50 + , millions", "Prevalence"),
            rows=tuple(
                (f"C{i}", f"{v:.2f}", f"{1.0 + i * 0.1:.2f}") for i, v in enumerate(pop)
            ),
        )
        hits = detect_duplicate_blocks((table1, table2))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_IDENTICAL")
        self.assertEqual(hits[0].tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hits[0].public_eligible)

    def test_within_table_identical_columns_still_verified(self) -> None:
        base = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        table = PaperTable(
            table_id="Table 1",
            source_file="t1.csv",
            source_sha256="a" * 64,
            headers=("Experiment A", "Experiment B"),
            rows=tuple((f"{v:.2f}", f"{v:.2f}") for v in base),
        )
        hits = detect_duplicate_blocks((table,))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_IDENTICAL")
        self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)

    def test_cross_table_different_headers_also_downgrade_to_review(self) -> None:
        vals = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        table1 = PaperTable(
            table_id="raw",
            source_file="raw.csv",
            source_sha256="a" * 64,
            headers=("24hr",),
            rows=tuple((f"{v:.2f}",) for v in vals),
        )
        table2 = PaperTable(
            table_id="correlation",
            source_file="corr.csv",
            source_sha256="a" * 64,
            headers=("24hr GP",),
            rows=tuple((f"{v:.2f}",) for v in vals),
        )
        hits = detect_duplicate_blocks((table1, table2))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hits[0].public_eligible)

    def test_xlsx_cross_sheet_copies_surface_at_review_tier(self) -> None:
        vals = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        table1 = PaperTable(
            table_id="workbook:raw",
            source_file="supp.xlsx",
            source_sha256="a" * 64,
            headers=("24hr",),
            rows=tuple((f"{v:.2f}",) for v in vals),
        )
        table2 = PaperTable(
            table_id="workbook:correlation",
            source_file="supp.xlsx",
            source_sha256="a" * 64,
            headers=("24hr GP",),
            rows=tuple((f"{v:.2f}",) for v in vals),
        )
        hits = detect_duplicate_blocks((table1, table2))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_IDENTICAL")
        self.assertEqual(hits[0].tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hits[0].public_eligible)

    def test_error_and_axis_columns_are_skipped(self) -> None:
        errs = [0.000515481, 0.000720542, 0.000470933, 0.00053033, 5.44472e-05,
                0.000138688, 0.00014155, 0.000260215, 0.000323855, 9.47523e-05]
        time_vals = [0.3 * i for i in range(1, 11)]
        table = PaperTable(
            table_id="Fig. 3b",
            source_file="supp.xlsx",
            source_sha256="a" * 64,
            headers=("time/s", "YF_err", "HA_err", "Field/mT"),
            rows=tuple(
                (
                    f"{t:.1f}",
                    f"{e:.9f}",
                    f"{e:.9f}",
                    f"{(t * 0.325839 + 289.902248):.6f}",
                )
                for t, e in zip(time_vals, errs)
            ),
        )
        self.assertEqual(detect_duplicate_blocks((table,)), [])


class TestThreadLengthGuard(unittest.TestCase):
    def test_long_location_is_shortened_to_fit_280_chars(self) -> None:
        verdict = {
            "finding_id": "a" * 32,
            "paper": {
                "doi": "10.1371/journal.pone.0364457",
                "journal": "Journal of Very Long Peer Reviewed Supplementary Analyses",
                "year": 2026,
            },
            "finding": {
                "detector": "DUPLICATE_BLOCK",
                "code": "DUP_IDENTICAL",
                "tier": "VERIFIED_ANOMALY",
                "location": (
                    "pone.0364457.s003:gas and CH4 :24hr <-> "
                    "pone.0364457.s005:correlation:A Very Long Column Header"
                ),
                "summary": "Columns contain identical numeric values across many rows (log10_fp=-33.2).",
            },
            "provenance": {"data_sha256": "b" * 64, "reproduce_sha256": "c" * 64},
        }
        posts = build_thread_posts(verdict)
        self.assertEqual(len(posts), 4)
        self.assertTrue(all(weighted_x_length(p) <= 280 for p in posts), msg=posts)
        self.assertEqual(
            lint_thread_posts(posts, doi="10.1371/journal.pone.0364457"),
            [],
        )


class TestStatcheckFloorGuard(unittest.TestCase):
    def test_tiny_p_reported_as_001_floor_downgrades_to_review(self) -> None:
        hit = check_test_statistic("chi2", "33.756", "0.001", df1=4)
        assert hit is not None
        self.assertEqual(hit.code, "STATCHECK_P_MISMATCH")
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)

    def test_false_significant_conclusion_is_still_verified(self) -> None:
        # chi2=0.1 with df=4 gives p~0.998; reporting p=0.001 falsely claims significance.
        hit = check_test_statistic("chi2", "0.100", "0.001", df1=4)
        assert hit is not None
        self.assertEqual(hit.code, "STATCHECK_P_MISMATCH")
        self.assertEqual(hit.tier, ConfidenceTier.VERIFIED_ANOMALY)
        self.assertTrue(hit.public_eligible)


if __name__ == "__main__":
    unittest.main()
