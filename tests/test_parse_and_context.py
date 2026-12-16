"""Unit tests for exact numeric parsing, table loading, and context guards."""

from __future__ import annotations

import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.context import assess_table_context
from litmus.models import ContextStatus
from litmus.parse import extract_numeric_column, load_delimited_table, parse_exact_number


class TestParseAndContext(unittest.TestCase):
    def test_parse_preserves_trailing_zero_precision(self) -> None:
        a = parse_exact_number("2.50")
        b = parse_exact_number("2.5")
        assert a is not None and b is not None
        self.assertEqual(a.decimals, 2)
        self.assertEqual(a.scaled_int, 250)
        self.assertEqual(b.decimals, 1)
        self.assertEqual(b.scaled_int, 25)
        self.assertEqual(a.value, Decimal("2.50"))

    def test_parse_rejects_non_numeric_and_nan(self) -> None:
        self.assertIsNone(parse_exact_number("NaN"))
        self.assertIsNone(parse_exact_number("N/A"))
        self.assertIsNone(parse_exact_number("1e-4"))

    def test_load_csv_and_extract_column(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "supp.csv"
            csv_path.write_text("id,val\n1,0.3745\n2,0.9507\n", encoding="utf-8")
            table = load_delimited_table(csv_path)
            col = extract_numeric_column(table, 1)
            self.assertEqual(len(col), 2)
            self.assertEqual(col[0].scaled_int, 3745)
            self.assertEqual(len(table.source_sha256), 64)

    def test_context_guard_excludes_disclosed_simulation(self) -> None:
        res = assess_table_context(
            table_caption="Table 2: Simulated Monte Carlo runs (seed=42)",
            surrounding_text="Values were generated synthetically.",
        )
        self.assertEqual(res.status, ContextStatus.SIMULATION_DISCLOSED)
        self.assertIn(42, res.disclosed_seeds)

    def test_context_guard_allows_measured_data(self) -> None:
        res = assess_table_context(
            table_caption="Table 1: Electron microscopy particle diameter measurements (nm)",
            surrounding_text="Samples were collected from 48 biological replicates.",
        )
        self.assertEqual(res.status, ContextStatus.MEASURED_CLAIMED)
        self.assertEqual(res.disclosed_seeds, ())


if __name__ == "__main__":
    unittest.main()
