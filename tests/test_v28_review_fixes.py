"""Offline tests for v28: verifier and ledger hardening from review findings."""

from __future__ import annotations

import dataclasses
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import (
    check_test_statistic,
    detect_duplicate_blocks,
)
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.history import load_history
from litmus.models import ConfidenceTier, Finding, PaperDocument, PaperTable
from litmus.report import build_corpus_report

_VALS = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55, 17.03, 22.68]
_PAPER = PaperDocument(doi="10.1038/s41586-026-00040-x", title="Review Fixes")


def _table(headers, rows) -> PaperTable:
    return PaperTable(
        table_id="T1",
        source_file="t1.csv",
        source_sha256="a" * 64,
        headers=headers,
        rows=tuple(rows),
    )


def _verify(finding: Finding, proof: dict) -> bool:
    bogus = dataclasses.replace(finding, proof=proof)
    with tempfile.TemporaryDirectory() as tmp:
        pack = write_evidence_pack(Path(tmp), _PAPER, bogus)
        ok, _output = verify_evidence_pack(pack)
        return ok


class TestDuplicatePatternCodeBinding(unittest.TestCase):
    def test_duplicate_pattern_must_match_code(self) -> None:
        table = _table(("A", "B"), [(f"{v:.2f}", f"{v:.2f}") for v in _VALS])
        finding = detect_duplicate_blocks((table,))[0]
        self.assertEqual(finding.code, "DUP_IDENTICAL")
        self.assertTrue(_verify(finding, dict(finding.proof)))
        self.assertFalse(_verify(finding, {**finding.proof, "pattern": "OFFSET"}))


class TestCitationRetractionNotices(unittest.TestCase):
    def _finding(self, notices: list) -> Finding:
        return Finding(
            detector="CITATIONS",
            code="RETRACTED_CITED",
            tier=ConfidenceTier.VERIFIED_ANOMALY,
            summary="Cited retracted work.",
            location="ref:1",
            log10_fp=None,
            reported_values=("10.1000/ret",),
            proof={
                "cited_doi": "10.1000/ret",
                "cited_title": "Retracted Study",
                "crossref_notices": notices,
                "openalex_is_retracted": False,
            },
            public_eligible=True,
        )

    def test_empty_or_unrelated_notices_do_not_verify(self) -> None:
        self.assertFalse(_verify(self._finding([{}]), self._finding([{}]).proof))
        self.assertFalse(
            _verify(self._finding([{"type": "update"}]), self._finding([{"type": "update"}]).proof)
        )

    def test_retraction_notice_verifies(self) -> None:
        good = self._finding([{"type": "retraction", "field": "updated-by"}])
        self.assertTrue(_verify(good, good.proof))


class TestChi2DoubledCandidate(unittest.TestCase):
    def test_chi2_df1_one_doubled_p_candidate_roundtrips(self) -> None:
        finding = check_test_statistic("chi2", "14.0", "0.050", df1=1, location="Text:chi2#1")
        self.assertIsNotNone(finding)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _PAPER, finding)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)


class TestPrngHardening(unittest.TestCase):
    def _finding(self, reported: list[str], proof_patch: dict | None = None) -> Finding:
        proof = {
            "family": "python_random",
            "distribution": "uniform",
            "seed": 777,
            "offset": 0,
            "slope": 1.0,
            "intercept": 0.0,
            "rounding_mode": "nearest",
            "ordering": "sorted",
            "n": 24,
            "decimals": 4,
            "max_grid_error": 0.5,
            "log10_fp": -10.0,
        }
        if proof_patch:
            proof.update(proof_patch)
        return Finding(
            detector="PRNG_SEED",
            code="PRNG_STREAM_MATCH",
            tier=ConfidenceTier.VERIFIED_ANOMALY,
            summary="PRNG stream match.",
            location="Table 1:Col",
            log10_fp=-10.0,
            reported_values=tuple(reported),
            proof=proof,
            public_eligible=True,
        )

    def test_sorted_branch_requires_distinct_stream_values(self) -> None:
        rng = random.Random(777)
        values = sorted(f"{rng.random():.4f}" for _ in range(24))
        self.assertTrue(_verify(self._finding(values), self._finding(values).proof))
        duplicated = [values[0]] + values[:23]
        dup_finding = self._finding(duplicated)
        self.assertFalse(_verify(dup_finding, dup_finding.proof))

    def test_nan_slope_does_not_verify(self) -> None:
        rng = random.Random(777)
        values = [f"{rng.random():.4f}" for _ in range(24)]
        bad = self._finding(values, {"slope": float("nan"), "ordering": "ordered"})
        self.assertFalse(_verify(bad, bad.proof))


class TestCorruptPackAndLedgerHandling(unittest.TestCase):
    def test_corrupt_pack_files_return_failure_without_crashing(self) -> None:
        finding = detect_duplicate_blocks(
            (_table(("A", "B"), [(f"{v:.2f}", f"{v:.2f}") for v in _VALS]),)
        )[0]
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _PAPER, finding)
            (pack / "reproduce.py").write_bytes(b"\xff\xfe\x00bad")
            ok, output = verify_evidence_pack(pack)
            self.assertFalse(ok)
            self.assertIn("Unreadable", output)
            (pack / "reproduce.py").unlink()
            (pack / "reproduce.py").mkdir()
            ok, output = verify_evidence_pack(pack)
            self.assertFalse(ok)
            self.assertIn("Missing Evidence Pack file", output)

    def test_history_rejects_non_object_lines_and_zero_byte(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zero = root / "zero.jsonl"
            zero.write_text("", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_history(zero)
            non_object = root / "bad.jsonl"
            non_object.write_text('{"type": "header", "schema_version": 1}\n[]\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_history(non_object)
            truncated = root / "trunc.jsonl"
            truncated.write_text(
                '{"type": "header", "schema_version": 1}\n{"type": "finding", "finding_id": "x"}\n{"type": "find\n\n',
                encoding="utf-8",
            )
            entries = load_history(truncated)
            self.assertEqual(len(entries), 1)


class TestReportMalformedVerdicts(unittest.TestCase):
    def test_non_dict_paper_or_finding_counts_as_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "findings"
            for name, payload in (("a", {"paper": [], "finding": {}}), ("b", {"paper": {}, "finding": "x"})):
                pack = root / name
                pack.mkdir(parents=True)
                (pack / "verdict.json").write_text(json.dumps(payload), encoding="utf-8")
            report = build_corpus_report([root])
            self.assertEqual(report["packs_scanned"], 2)
            self.assertEqual(report["malformed_packs"], 2)
            self.assertEqual(report["findings_count"], 0)


if __name__ == "__main__":
    unittest.main()
