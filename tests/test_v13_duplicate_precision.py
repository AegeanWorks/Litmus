"""Offline tests for v13 duplicate precision guards: JATS colspan spans and wide tables."""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import detect_duplicate_blocks
from litmus.jats import extract_jats_tables
from litmus.models import ConfidenceTier, PaperTable

_SPANNED_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <body>
    <table-wrap id="tbl3">
      <label>Table 3</label>
      <caption><title>Morphology measurements</title></caption>
      <table>
        <thead>
          <tr>
            <th>Species</th>
            <th colspan="2">insertions cr</th>
            <th colspan="2">insertions cl</th>
          </tr>
        </thead>
        <tbody>
          <tr><td>S1</td><td colspan="2">7</td><td colspan="2">13</td></tr>
          <tr><td>S2</td><td colspan="2">12</td><td colspan="2">4</td></tr>
          <tr><td>S3</td><td colspan="2">3</td><td colspan="2">21</td></tr>
          <tr><td>S4</td><td colspan="2">18</td><td colspan="2">9</td></tr>
          <tr><td>S5</td><td colspan="2">25</td><td colspan="2">14</td></tr>
          <tr><td>S6</td><td colspan="2">9</td><td colspan="2">6</td></tr>
          <tr><td>S7</td><td colspan="2">14</td><td colspan="2">19</td></tr>
          <tr><td>S8</td><td colspan="2">21</td><td colspan="2">11</td></tr>
          <tr><td>S9</td><td colspan="2">6</td><td colspan="2">27</td></tr>
          <tr><td>S10</td><td colspan="2">11</td><td colspan="2">8</td></tr>
          <tr><td>S11</td><td colspan="2">30</td><td colspan="2">16</td></tr>
          <tr><td>S12</td><td colspan="2">4</td><td colspan="2">23</td></tr>
        </tbody>
      </table>
    </table-wrap>
  </body>
</article>
"""


class TestJatsSpanGroupGuard(unittest.TestCase):
    def test_body_colspan_groups_are_not_treated_as_duplicate_columns(self) -> None:
        tables = extract_jats_tables(_SPANNED_JATS.encode("utf-8"), "PMC1.xml", "a" * 64)
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertEqual(table.span_groups, ((1, 2), (3, 4)))
        self.assertEqual(detect_duplicate_blocks((table,)), [])

    def test_duplicate_columns_outside_a_colspan_group_still_detected(self) -> None:
        base = [7, 12, 3, 18, 25, 9, 14, 21, 6, 11]
        table = PaperTable(
            table_id="Table 1",
            source_file="PMC1.xml",
            source_sha256="a" * 64,
            headers=("ID", "Arm A", "Arm B"),
            rows=tuple(
                (f"S{i}", f"{value}", f"{value}")
                for i, value in enumerate(base, start=1)
            ),
            span_groups=((2, 3),),
        )
        # Columns 1 and 2 are not in the same span group and are identical.
        hits = detect_duplicate_blocks((table,))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_IDENTICAL")
        self.assertEqual(hits[0].location, "Table 1:Arm A <-> Table 1:Arm B")
        self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)


class TestWideTableReviewGuard(unittest.TestCase):
    def test_wide_table_identical_columns_are_review_only(self) -> None:
        rng = random.Random(2026)
        column_count = 33
        columns: list[list[str]] = []
        for _ in range(column_count):
            columns.append([f"{rng.uniform(1.0, 900.0):.4f}" for _ in range(10)])
        columns[1] = list(columns[0])
        table = PaperTable(
            table_id="Feature Table",
            source_file="supp.xlsx",
            source_sha256="b" * 64,
            headers=tuple(f"feature_{idx}" for idx in range(column_count)),
            rows=tuple(
                tuple(columns[col][row] for col in range(column_count))
                for row in range(10)
            ),
        )
        hits = detect_duplicate_blocks((table,))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_IDENTICAL")
        self.assertEqual(hits[0].tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hits[0].public_eligible)

    def test_narrow_table_identical_columns_stay_verified(self) -> None:
        rng = random.Random(2027)
        vals = [f"{rng.uniform(1.0, 900.0):.4f}" for _ in range(10)]
        table = PaperTable(
            table_id="Table 1",
            source_file="t1.csv",
            source_sha256="c" * 64,
            headers=("Arm A", "Arm B", "Other"),
            rows=tuple(
                (value, value, f"{rng.uniform(1.0, 900.0):.4f}")
                for value in vals
            ),
        )
        hits = detect_duplicate_blocks((table,))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)


if __name__ == "__main__":
    unittest.main()
