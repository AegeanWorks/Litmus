"""Offline tests for v21: combined multi-ledger history summaries."""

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
from litmus.history import (
    AuditHistory,
    load_histories,
    resolve_history_paths,
    summarize_history,
)
from litmus.models import ConfidenceTier, Finding, PaperDocument


def _finding(location: str, code: str = "DUP_IDENTICAL") -> Finding:
    return Finding(
        detector="DUPLICATE_BLOCK",
        code=code,
        tier=ConfidenceTier.VERIFIED_ANOMALY,
        summary="Example duplicate column.",
        location=location,
        log10_fp=-12.0,
        reported_values=("A=B",),
        proof={"values_a": ["1", "2"], "values_b": ["1", "2"], "pattern": "IDENT"},
        public_eligible=True,
    )


def _paper(doi: str = "10.1038/s41586-026-00020-x") -> PaperDocument:
    return PaperDocument(doi=doi, title="Combined history fixture", journal="Nature", year=2026)


class TestCombinedHistory(unittest.TestCase):
    def test_directory_expands_per_job_batch_ledgers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger_a = root / "alpha.litmus_history.jsonl"
            ledger_b = root / "beta.litmus_history.jsonl"
            AuditHistory(ledger_a).record_paper(
                _paper(), [_finding("Table 1:col_A")], recorded_at="2026-12-19T10:00:00Z"
            )
            AuditHistory(ledger_b).record_paper(
                _paper("10.1038/s41586-026-00021-x"),
                [_finding("Table 1:col_A"), _finding("Table 2:col_B")],
                recorded_at="2026-12-19T11:00:00Z",
            )
            (root / "notes.txt").write_text("ignored", encoding="utf-8")
            resolved = resolve_history_paths([root])
            self.assertEqual(resolved, [ledger_a, ledger_b])
            entries, sources = load_histories([root])
            self.assertEqual(len(entries), 3)
            self.assertEqual(len(sources), 2)
            summary = summarize_history(entries, sources=sources)
            self.assertEqual(summary["sources_count"], 2)
            self.assertEqual(summary["entries_count"], 3)
            self.assertEqual(summary["unique_findings_count"], 3)
            self.assertEqual(summary["repeated_findings_count"], 0)

    def test_multiple_paths_merge_and_detect_repeated_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            one = root / "one.jsonl"
            two = root / "two.jsonl"
            finding = _finding("Table 1:col_A")
            AuditHistory(one).record_paper(_paper(), [finding])
            AuditHistory(two).record_paper(_paper(), [finding])
            entries, sources = load_histories([one, two])
            summary = summarize_history(entries, sources=sources)
            self.assertEqual(summary["entries_count"], 2)
            self.assertEqual(summary["unique_findings_count"], 1)
            self.assertEqual(summary["repeated_findings_count"], 1)
            self.assertEqual(summary["sources_count"], 2)

    def test_empty_or_missing_inputs_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError) as empty:
                resolve_history_paths([root])
            self.assertIn("Why:", str(empty.exception))
            self.assertIn("Fix:", str(empty.exception))
            with self.assertRaises(ValueError):
                resolve_history_paths([root / "missing.jsonl"])
            with self.assertRaises(ValueError):
                resolve_history_paths([])

    def test_cli_history_merges_multiple_ledgers_and_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            one = root / "one.jsonl"
            AuditHistory(one).record_paper(
                _paper(), [_finding("Table 1:col_A")], recorded_at="2026-12-19T10:00:00Z"
            )
            folder = root / "batch"
            folder.mkdir()
            two = folder / "job.litmus_history.jsonl"
            AuditHistory(two).record_paper(
                _paper("10.1038/s41586-026-00022-x"),
                [_finding("Table 2:col_B", code="DUP_OFFSET")],
                recorded_at="2026-12-19T11:00:00Z",
            )
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["history", str(one), str(folder)])
            self.assertEqual(code, 0)
            summary = json.loads(buffer.getvalue())
            self.assertEqual(summary["sources_count"], 2)
            self.assertEqual(summary["entries_count"], 2)
            self.assertEqual(summary["by_code"], {"DUP_IDENTICAL": 1, "DUP_OFFSET": 1})
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = main(["history", str(root / "empty-dir")])
            self.assertEqual(code, 2)
            self.assertIn("Why:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
