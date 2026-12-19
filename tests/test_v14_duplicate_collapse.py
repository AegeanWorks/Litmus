"""Offline tests for v14: collapse floods of cross-table duplicate column pairs."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import detect_duplicate_blocks
from litmus.detectors.duplicates import CROSS_TABLE_COLLAPSE_THRESHOLD
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.models import ConfidenceTier, PaperDocument, PaperTable


def _columns(count: int) -> list[list[str]]:
    # Deterministic, non-arithmetic numeric series per column.
    out: list[list[str]] = []
    for col_idx in range(count):
        base = 10.0 + col_idx * 7.13
        out.append([f"{base + ((row * (col_idx + 3)) % 17) * 0.37 + row * 0.013:.4f}" for row in range(10)])
    return out


class TestCrossTableFloodCollapse(unittest.TestCase):
    def test_many_identical_columns_between_two_tables_collapse_to_one(self) -> None:
        cols_a = _columns(10)
        cols_b = [list(col) for col in cols_a]
        headers = tuple(f"feature_{idx}" for idx in range(10))
        rows_a = tuple(tuple(cols_a[c][r] for c in range(10)) for r in range(10))
        rows_b = tuple(tuple(cols_b[c][r] for c in range(10)) for r in range(10))
        table_a = PaperTable(
            table_id="file_a:sheet1",
            source_file="file_a.xlsx",
            source_sha256="a" * 64,
            headers=headers,
            rows=rows_a,
        )
        table_b = PaperTable(
            table_id="file_b:sheet1",
            source_file="file_b.xlsx",
            source_sha256="b" * 64,
            headers=headers,
            rows=rows_b,
        )
        hits = detect_duplicate_blocks((table_a, table_b))
        self.assertEqual(len(hits), 1)
        hit = hits[0]
        self.assertEqual(hit.code, "DUP_IDENTICAL")
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertEqual(hit.proof["collapsed_column_pairs"], 10)
        self.assertEqual(len(hit.proof["collapsed_sample_locations"]), 5)
        self.assertIn("10 duplicate numeric column pairs", hit.summary)
        self.assertIn("+9 more matching column pairs", hit.location)
        paper = PaperDocument(
            doi="10.1371/journal.pone.0306608",
            title="Collapsed duplicate columns",
            journal="PLOS One",
            year=2024,
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), paper, hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_small_cross_table_overlap_stays_as_individual_findings(self) -> None:
        cols_a = _columns(CROSS_TABLE_COLLAPSE_THRESHOLD)
        cols_b = [list(col) for col in cols_a]
        headers = tuple(f"feature_{idx}" for idx in range(CROSS_TABLE_COLLAPSE_THRESHOLD))
        rows_a = tuple(tuple(cols_a[c][r] for c in range(len(headers))) for r in range(10))
        rows_b = tuple(tuple(cols_b[c][r] for c in range(len(headers))) for r in range(10))
        table_a = PaperTable(
            table_id="file_a:sheet1",
            source_file="file_a.xlsx",
            source_sha256="a" * 64,
            headers=headers,
            rows=rows_a,
        )
        table_b = PaperTable(
            table_id="file_b:sheet1",
            source_file="file_b.xlsx",
            source_sha256="b" * 64,
            headers=headers,
            rows=rows_b,
        )
        hits = detect_duplicate_blocks((table_a, table_b))
        self.assertEqual(len(hits), CROSS_TABLE_COLLAPSE_THRESHOLD)
        self.assertTrue(all(h.tier == ConfidenceTier.NEEDS_HUMAN_REVIEW for h in hits))
        self.assertTrue(all(h.proof.get("collapsed_column_pairs") is None for h in hits))

    def test_same_table_duplicates_are_unaffected(self) -> None:
        series = _columns(1)[0]
        table = PaperTable(
            table_id="Table 1",
            source_file="t1.csv",
            source_sha256="c" * 64,
            headers=("Arm A", "Arm B"),
            rows=tuple((value, value) for value in series),
        )
        hits = detect_duplicate_blocks((table,))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)
        self.assertIsNone(hits[0].proof.get("collapsed_column_pairs"))


if __name__ == "__main__":
    unittest.main()
