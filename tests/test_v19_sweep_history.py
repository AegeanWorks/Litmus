"""Offline tests for v19: sweep findings recorded into the verdict history ledger."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import build_parser
from litmus.history import load_history, summarize_history
from litmus.sweep import record_sweep_history


def _paper_result(status: str = "audited", findings: list | None = None) -> dict:
    return {
        "doi": "10.1038/s41586-026-00015-x",
        "pmcid": "PMC1",
        "title": "Sweep history fixture",
        "journal": "Nature",
        "year": 2026,
        "status": status,
        "findings": findings or [],
        "packs": [],
    }


class TestSweepHistory(unittest.TestCase):
    def test_record_sweep_history_writes_audited_findings_and_unique_summary(self) -> None:
        findings = [
            {
                "finding_id": "a" * 64,
                "detector": "GRIM",
                "code": "GRIM_IMPOSSIBLE",
                "tier": "VERIFIED_ANOMALY",
                "location": "Table 1:col_A",
                "summary": "Impossible mean.",
                "pack": "pack_a",
            },
            {
                "finding_id": "b" * 64,
                "detector": "IMAGE_FORENSICS",
                "code": "IMAGE_SHIFTED_CLONE",
                "tier": "NEEDS_HUMAN_REVIEW",
                "location": "fig1.png:shifted",
                "summary": "Shifted clone.",
                "pack": "",
            },
        ]
        results = [
            _paper_result(findings=findings),
            {
                **_paper_result(findings=findings),
                "doi": "10.1038/s41586-026-00016-x",
            },
            _paper_result(status="already_retracted", findings=findings),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / ".litmus_history.jsonl"
            written = record_sweep_history(results, ledger)
            self.assertEqual(written, 4)
            entries = load_history(ledger)
            self.assertEqual(len(entries), 4)
            summary = summarize_history(entries)
            self.assertEqual(summary["entries_count"], 4)
            self.assertEqual(summary["unique_findings_count"], 2)
            self.assertEqual(summary["repeated_findings_count"], 2)
            self.assertEqual(summary["by_code"]["GRIM_IMPOSSIBLE"], 2)
            self.assertEqual(summary["by_tier"]["VERIFIED_ANOMALY"], 2)
            self.assertEqual(len(summary["verified_findings"]), 2)
            self.assertEqual(entries[0]["title"], "Sweep history fixture")
            self.assertEqual(entries[0]["journal"], "Nature")
            self.assertEqual(entries[0]["year"], 2026)
            self.assertEqual(entries[0]["pack"], "pack_a")

    def test_record_sweep_history_no_findings_still_creates_valid_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "history.jsonl"
            written = record_sweep_history([_paper_result()], ledger)
            self.assertEqual(written, 0)
            self.assertEqual(load_history(ledger), [])

    def test_cli_sweep_exposes_history_flag(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["sweep", "--history", ".litmus_history.jsonl"])
        self.assertEqual(args.history, ".litmus_history.jsonl")


if __name__ == "__main__":
    unittest.main()
