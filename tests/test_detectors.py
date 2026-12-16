"""Unit tests for deterministic forensic detectors (GRIM, GRIMMER, PRNG, duplicates, statcheck)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import (
    check_grim,
    check_grim_percentage,
    check_grimmer,
    check_test_statistic,
    detect_duplicate_blocks,
    detect_prng_in_table,
)
from litmus.models import ConfidenceTier, PaperTable


class TestDetectors(unittest.TestCase):
    def test_grim_impossible_and_attainable(self) -> None:
        # 103/30 = 3.433..., 104/30 = 3.466... -> 3.45 fails both nearest and truncation
        hit = check_grim("3.45", 30, location="Table 1:Row 2")
        assert hit is not None
        self.assertEqual(hit.tier, ConfidenceTier.VERIFIED_ANOMALY)
        self.assertTrue(hit.public_eligible)

        # 3.46 fails nearest rounding but is rescued by floor truncation (104/30 = 3.466...)
        rescued = check_grim("3.46", 30, location="Table 1:Row 3")
        assert rescued is not None
        self.assertEqual(rescued.code, "GRIM_TRUNCATION_RESCUE")
        self.assertEqual(rescued.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)

        self.assertIsNone(check_grim("3.47", 30))

    def test_grim_percentage_impossible(self) -> None:
        hit = check_grim_percentage("23.5%", 83, location="Table 1:Pct")
        assert hit is not None
        self.assertEqual(hit.tier, ConfidenceTier.VERIFIED_ANOMALY)

    def test_grimmer_min_dispersion_and_n1(self) -> None:
        # sd=0.05 with mean=3.47, n=30 fails GRIMMER G1 integrality and both SE/variance rescues
        hit = check_grimmer("3.47", "0.05", 30, location="Table 2:Group A")
        assert hit is not None
        self.assertEqual(hit.code, "GRIMMER_G1_INTEGRALITY")
        self.assertEqual(hit.tier, ConfidenceTier.VERIFIED_ANOMALY)

        # sd=0.35 fails as SD but is consistent if mislabelled as SE (0.35*sqrt(30)=1.917)
        rescued = check_grimmer("3.47", "0.35", 30, location="Table 2:Group B")
        assert rescued is not None
        self.assertEqual(rescued.code, "GRIMMER_SE_MISLABEL_RESCUE")
        self.assertEqual(rescued.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)

        n1_hit = check_grimmer("5.00", "0.25", 1)
        assert n1_hit is not None
        self.assertEqual(n1_hit.code, "GRIMMER_N1_POSITIVE_SD")

    def test_prng_detects_undisclosed_seed_42_and_skips_disclosed(self) -> None:
        import numpy as np

        raw = np.random.default_rng(42).random(25)
        rows = tuple((str(i), f"{(10.0 * val + 5.0):.4f}") for i, val in enumerate(raw))
        measured_table = PaperTable(
            table_id="Table_S1",
            source_file="s1.csv",
            source_sha256="0" * 64,
            headers=("sample", "fluorescence"),
            rows=rows,
            caption="Table S1: Measured fluorescence intensity across 25 cells.",
        )
        hits = detect_prng_in_table(measured_table, seeds=(0, 1, 42, 123), stream_length=64)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)
        self.assertEqual(hits[0].proof["seed"], 42)
        self.assertEqual(hits[0].proof["family"], "numpy_pcg64")

        disclosed_table = PaperTable(
            table_id="Table_S2",
            source_file="s2.csv",
            source_sha256="0" * 64,
            headers=("sample", "fluorescence"),
            rows=rows,
            caption="Table S2: Simulated Monte Carlo synthetic benchmark.",
        )
        self.assertEqual(
            detect_prng_in_table(disclosed_table, seeds=(0, 1, 42, 123), stream_length=64),
            [],
        )

    def test_duplicate_block_offset_and_trivial_exclusion(self) -> None:
        base = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        rows = tuple((f"{v:.2f}", f"{(v + 2.5):.2f}", str(i % 2)) for i, v in enumerate(base))
        table = PaperTable(
            table_id="Table_3",
            source_file="t3.csv",
            source_sha256="1" * 64,
            headers=("ctrl", "treated", "flag"),
            rows=rows,
        )
        hits = detect_duplicate_blocks((table,))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_OFFSET")
        self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)

    def test_statcheck_impossible_and_gross_mismatch(self) -> None:
        imp = check_test_statistic("F", "-2.40", "0.012", df1=2, df2=40)
        assert imp is not None
        self.assertEqual(imp.code, "IMPOSSIBLE_VALUE")
        self.assertEqual(imp.tier, ConfidenceTier.VERIFIED_ANOMALY)

        gross = check_test_statistic("t", "0.50", "0.0001", df1=28)
        assert gross is not None
        self.assertEqual(gross.code, "STATCHECK_P_MISMATCH")
        self.assertEqual(gross.tier, ConfidenceTier.VERIFIED_ANOMALY)

        self.assertIsNone(check_test_statistic("t", "2.05", "0.050", df1=28))


if __name__ == "__main__":
    unittest.main()
