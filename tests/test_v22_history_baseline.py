"""Offline tests for v22: diffing history summaries against a baseline ledger."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import main
from litmus.history import AuditHistory, diff_history, summarize_history
from litmus.models import ConfidenceTier, Finding, PaperDocument


def _finding(location: str, tier: ConfidenceTier = ConfidenceTier.VERIFIED_ANOMALY) -> Finding:
    return Finding(
        detector="DUPLICATE_BLOCK",
        code="DUP_IDENTICAL",
        tier=tier,
        summary="Example duplicate column.",
        location=location,
        log10_fp=-12.0,
        reported_values=("A=B",),
        proof={"values_a": ["1", "2"], "values_b": ["1", "2"], "pattern": "IDENT"},
        public_eligible=tier == ConfidenceTier.VERIFIED_ANOMALY,
    )


def _paper(doi: str = "10.1038/s41586-026-00023-x") -> PaperDocument:
    return PaperDocument(doi=doi, title="Baseline fixture", journal="Nature", year=2026)


class TestHistoryBaselineDiff(unittest.TestCase):
    def test_diff_reports_new_resolved_and_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = root / "baseline.jsonl"
            current = root / "current.jsonl"
            kept = _finding("Table 1:col_A")
            gone = _finding("Table 1:col_B")
            added = _finding("Table 2:col_C")
            AuditHistory(baseline).record_paper(_paper(), [kept, gone])
            AuditHistory(current).record_paper(_paper(), [kept, added])
            entries, _ = _load(current)
            base_entries, _ = _load(baseline)
            diff = diff_history(entries, base_entries)
            self.assertEqual(diff["new_findings_count"], 1)
            self.assertEqual(diff["resolved_findings_count"], 1)
            self.assertEqual(diff["unchanged_findings_count"], 1)
            self.assertEqual(diff["new_findings"][0]["location"], "Table 2:col_C")
            self.assertEqual(diff["new_findings"][0]["code"], "DUP_IDENTICAL")
            self.assertEqual(diff["new_findings"][0]["doi"], "10.1038/s41586-026-00023-x")

    def test_identical_ledgers_have_no_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.jsonl"
            AuditHistory(ledger).record_paper(_paper(), [_finding("Table 1:col_A")])
            entries, _ = _load(ledger)
            diff = diff_history(entries, entries)
            self.assertEqual(diff["new_findings_count"], 0)
            self.assertEqual(diff["resolved_findings_count"], 0)
            self.assertEqual(diff["unchanged_findings_count"], 1)
            self.assertEqual(diff["new_findings"], [])

    def test_baseline_diff_respects_tier_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = root / "baseline.jsonl"
            current = root / "current.jsonl"
            AuditHistory(baseline).record_paper(
                _paper(),
                [_finding("Table 1:col_A", ConfidenceTier.NEEDS_HUMAN_REVIEW)],
            )
            AuditHistory(current).record_paper(
                _paper(),
                [
                    _finding("Table 1:col_A", ConfidenceTier.NEEDS_HUMAN_REVIEW),
                    _finding("Table 1:col_B", ConfidenceTier.VERIFIED_ANOMALY),
                ],
            )
            entries, _ = _load(current)
            base_entries, _ = _load(baseline)
            summary = summarize_history(
                entries, tier="VERIFIED_ANOMALY", baseline=base_entries
            )
            self.assertEqual(summary["baseline"]["new_findings_count"], 1)
            self.assertEqual(summary["baseline"]["resolved_findings_count"], 0)

    def test_cli_history_baseline_merges_and_reports_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline_dir = root / "baseline"
            baseline_dir.mkdir()
            base = baseline_dir / "job.litmus_history.jsonl"
            current = root / "current.jsonl"
            AuditHistory(base).record_paper(_paper(), [_finding("Table 1:col_A")])
            AuditHistory(current).record_paper(
                _paper(), [_finding("Table 1:col_A"), _finding("Table 1:col_B")]
            )
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    ["history", str(current), "--baseline", str(baseline_dir)]
                )
            self.assertEqual(code, 0)
            summary = json.loads(buffer.getvalue())
            self.assertEqual(summary["baseline"]["new_findings_count"], 1)
            self.assertEqual(summary["baseline"]["unchanged_findings_count"], 1)
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = main(
                    ["history", str(current), "--baseline", str(root / "nope.jsonl")]
                )
            self.assertEqual(code, 2)
            self.assertIn("Why:", err.getvalue())


def _load(path: Path):
    from litmus.history import load_history

    return load_history(path), [str(path)]


if __name__ == "__main__":
    unittest.main()
