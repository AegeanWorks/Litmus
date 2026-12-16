"""Fast unit tests for vectorized PRNG detection and full offline reproduce.py verification."""

from __future__ import annotations

import random
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import (
    check_grim,
    check_grim_percentage,
    check_grimmer,
    check_test_statistic,
)
from litmus.detectors.citations import evaluate_citation
from litmus.detectors.prng import detect_prng_in_series
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.models import CitationRecord, ConfidenceTier, Finding, PaperDocument
from litmus.parse import parse_exact_number


def _to_parsed_series(values: list[float], *, decimals: int = 4) -> tuple:
    fmt = f"{{:.{decimals}f}}"
    parsed = []
    for idx, val in enumerate(values):
        item = parse_exact_number(fmt.format(val), row=idx, col=0, table_id="T1")
        assert item is not None
        parsed.append(item)
    return tuple(parsed)


class TestVectorizedPrngAndVerifier(unittest.TestCase):
    def test_vectorized_prng_detects_all_families_with_offset_and_affine(self) -> None:
        offset = 17
        length = 24
        seed = 777
        slope = 15.25
        intercept = -4.5

        pcg_vals = (np.random.default_rng(seed).random(offset + length)[offset:] * slope + intercept).tolist()
        mt_vals = (np.random.RandomState(seed).random_sample(offset + length)[offset:] * slope + intercept).tolist()
        py_rng = random.Random(seed)
        py_raw = [py_rng.random() for _ in range(offset + length)][offset:]
        py_vals = [slope * x + intercept for x in py_raw]

        cases = [
            ("numpy_pcg64", pcg_vals),
            ("numpy_mt19937", mt_vals),
            ("python_random", py_vals),
        ]

        t0 = time.perf_counter()
        for expected_family, raw_vals in cases:
            series = _to_parsed_series(raw_vals, decimals=4)
            hit = detect_prng_in_series(
                series,
                seeds=None,
                stream_length=256,
                location=f"Table 1:{expected_family}",
                table_caption="Table 1: Measured clinical biomarker concentration.",
            )
            assert hit is not None, f"Expected match for {expected_family}"
            self.assertEqual(hit.detector, "PRNG_SEED")
            self.assertEqual(hit.code, "PRNG_STREAM_MATCH")
            self.assertEqual(hit.tier, ConfidenceTier.VERIFIED_ANOMALY)
            self.assertEqual(hit.proof["family"], expected_family)
            self.assertEqual(hit.proof["seed"], seed)
            self.assertEqual(hit.proof["offset"], offset)
            self.assertLessEqual(hit.proof["max_grid_error"], 0.5 + 1e-6)
            self.assertLessEqual(hit.proof["log10_fp"], -9.0)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 5.0)

    def test_vectorized_prng_respects_context_guard(self) -> None:
        raw_vals = (np.random.default_rng(123).random(40)[17:] * 10.0 + 1.0).tolist()
        series = _to_parsed_series(raw_vals, decimals=4)
        hit = detect_prng_in_series(
            series,
            location="Table S3:sim",
            table_caption="Table S3: Simulated synthetic control arm.",
        )
        self.assertIsNone(hit)

    def test_reproduce_verifies_all_detector_packs(self) -> None:
        paper = PaperDocument(
            doi="10.1038/s41586-026-12345-a",
            title="Offline Verification Suite",
            journal="Nature",
            year=2026,
        )

        # 1. PRNG_SEED (python_random with non-zero offset)
        py_rng = random.Random(42)
        py_vals = [12.5 * x + 3.0 for x in [py_rng.random() for _ in range(17 + 22)][17:]]
        prng_py_hit = detect_prng_in_series(
            _to_parsed_series(py_vals, decimals=4),
            seeds=(0, 1, 42),
            families=("python_random",),
            distributions=("uniform",),
            location="Table 1:py_col",
        )
        assert prng_py_hit is not None

        # 2. PRNG_SEED (numpy_mt19937 with non-zero offset)
        mt_vals = (np.random.RandomState(13).random_sample(17 + 22)[17:] * 8.0 - 2.0).tolist()
        prng_mt_hit = detect_prng_in_series(
            _to_parsed_series(mt_vals, decimals=4),
            seeds=(0, 13),
            families=("numpy_mt19937",),
            distributions=("uniform",),
            location="Table 1:mt_col",
        )
        assert prng_mt_hit is not None

        # 3. GRIM & GRIM_PCT
        grim_hit = check_grim("3.45", 30, location="Table 2:Mean")
        assert grim_hit is not None
        grim_pct_hit = check_grim_percentage("23.5%", 83, location="Table 2:Pct")
        assert grim_pct_hit is not None

        # 4. GRIMMER (G1 integrality)
        grimmer_hit = check_grimmer("3.47", "0.05", 30, location="Table 3:SD")
        assert grimmer_hit is not None

        # 5. STATCHECK (IMPOSSIBLE_VALUE)
        stat_hit = check_test_statistic("F", "-2.40", "0.012", df1=2, df2=40, location="Results")
        assert stat_hit is not None

        # 6. CITATIONS (RETRACTED_CITED)
        cit_hit = evaluate_citation(
            CitationRecord(
                raw_text="Retracted Study, 2020",
                doi="10.1000/retracted",
                title="Retracted Study",
            ),
            openalex_payload={"is_retracted": True},
            location="Ref 4",
        )
        assert cit_hit is not None

        findings = [
            prng_py_hit,
            prng_mt_hit,
            grim_hit,
            grim_pct_hit,
            grimmer_hit,
            stat_hit,
            cit_hit,
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for idx, finding in enumerate(findings):
                pack_dir = write_evidence_pack(tmp_path / f"pack_{idx}", paper, finding)
                ok, output = verify_evidence_pack(pack_dir)
                self.assertTrue(ok, msg=f"{finding.detector}/{finding.code} failed: {output}")
                self.assertIn("VERIFIED:", output)

    def test_reproduce_rejects_false_prng_claim(self) -> None:
        paper = PaperDocument(doi="10.1038/s41586-026-00002-y", title="Tamper Check")
        bogus_prng = Finding(
            detector="PRNG_SEED",
            code="PRNG_STREAM_MATCH",
            tier=ConfidenceTier.VERIFIED_ANOMALY,
            summary="Bogus claim",
            location="Table 1:Col 1",
            log10_fp=-10.0,
            reported_values=("1.0000", "2.0000", "3.0000", "4.0000"),
            proof={
                "family": "python_random",
                "distribution": "uniform",
                "seed": 42,
                "offset": 0,
                "slope": 1.0,
                "intercept": 0.0,
                "rounding_mode": "nearest",
                "ordering": "ordered",
                "n": 10,
                "decimals": 4,
            },
            public_eligible=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack_dir = write_evidence_pack(Path(tmp), paper, bogus_prng)
            ok, output = verify_evidence_pack(pack_dir)
            self.assertFalse(ok)
            self.assertIn("MISMATCH:", output)


if __name__ == "__main__":
    unittest.main()
