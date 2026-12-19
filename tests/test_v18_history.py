"""Offline tests for v18: append-only audit verdict history ledger and CLI."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import main
from litmus.history import (
    AuditHistory,
    load_history,
    summarize_history,
)
from litmus.models import ConfidenceTier, Finding, PaperDocument


def _finding(location: str = "Table 1:col_A") -> Finding:
    return Finding(
        detector="DUPLICATE_BLOCK",
        code="DUP_IDENTICAL",
        tier=ConfidenceTier.VERIFIED_ANOMALY,
        summary="Example duplicate column.",
        location=location,
        log10_fp=-12.0,
        reported_values=("A=B",),
        proof={"values_a": ["1", "2"], "values_b": ["1", "2"], "pattern": "IDENT"},
        public_eligible=True,
    )


def _paper(doi: str = "10.1038/s41586-026-00013-x") -> PaperDocument:
    return PaperDocument(doi=doi, title="History fixture", journal="Nature", year=2026)


class TestAuditHistory(unittest.TestCase):
    def test_record_and_summarize_unique_and_repeated_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / ".litmus_history.jsonl"
            finding = _finding()
            AuditHistory(ledger).record_paper(
                _paper(), [finding], packs=["findings/abc"], recorded_at="2026-12-19T10:00:00Z"
            )
            AuditHistory(ledger).record_paper(
                _paper(), [finding], packs=["findings/abc"], recorded_at="2026-12-19T11:00:00Z"
            )
            AuditHistory(ledger).record_paper(
                _paper("10.1038/s41586-026-00014-x"),
                [_finding("Table 2:col_B")],
                recorded_at="2026-12-19T12:00:00Z",
            )
            entries = load_history(ledger)
            self.assertEqual(len(entries), 3)
            summary = summarize_history(entries)
            self.assertEqual(summary["entries_count"], 3)
            self.assertEqual(summary["unique_findings_count"], 2)
            self.assertEqual(summary["repeated_findings_count"], 1)
            self.assertEqual(summary["by_code"], {"DUP_IDENTICAL": 3})
            self.assertEqual(summary["by_tier"], {"VERIFIED_ANOMALY": 3})
            self.assertEqual(len(summary["verified_findings"]), 3)
            first = summary["repeated_finding_ids"][0]
            self.assertEqual(summary["first_seen"][first], "2026-12-19T10:00:00Z")
            self.assertEqual(summary["last_seen"][first], "2026-12-19T11:00:00Z")

    def test_tier_filter_narrows_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "history.jsonl"
            verified = _finding()
            review = Finding(
                detector="IMAGE_FORENSICS",
                code="IMAGE_NEAR_DUPLICATE",
                tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
                summary="Review only.",
                location="a.png <-> b.png",
                log10_fp=None,
                reported_values=("x",),
                proof={"dhash_a": "0" * 16, "dhash_b": "1" * 16},
                public_eligible=False,
            )
            AuditHistory(ledger).record_paper(_paper(), [verified, review])
            summary = summarize_history(load_history(ledger), tier="NEEDS_HUMAN_REVIEW")
            self.assertEqual(summary["entries_count"], 1)
            self.assertEqual(summary["by_tier"], {"NEEDS_HUMAN_REVIEW": 1})
            self.assertEqual(summary["verified_findings"], [])

    def test_load_rejects_missing_or_corrupt_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.jsonl"
            with self.assertRaises(ValueError):
                load_history(missing)
            corrupt = Path(tmp) / "corrupt.jsonl"
            corrupt.write_text('{"type": "header"}\nnot json\n{"bad": 1}\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_history(corrupt)
            no_header = Path(tmp) / "no_header.jsonl"
            no_header.write_text('{"type": "finding", "finding_id": "x"}\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_history(no_header)

    def test_cli_history_reads_ledger_and_missing_returns_usage_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "history.jsonl"
            AuditHistory(ledger).record_paper(
                _paper(), [_finding()], recorded_at="2026-12-19T10:00:00Z"
            )
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["history", str(ledger)])
            self.assertEqual(code, 0)
            summary = json.loads(buffer.getvalue())
            self.assertEqual(summary["entries_count"], 1)
            self.assertEqual(summary["unique_findings_count"], 1)
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = main(["history", str(Path(tmp) / "missing.jsonl")])
            self.assertEqual(code, 2)
            self.assertIn("Why:", err.getvalue())


class TestAuditImageHistoryIntegration(unittest.TestCase):
    def test_audit_image_records_findings_in_history(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rng = np.random.default_rng(71)
            base = rng.normal(0, 1, size=(32, 32))
            scaled = (base - base.min()) / (base.max() - base.min()) * 255.0
            arr = np.array(
                Image.fromarray(scaled.astype(np.uint8)).resize(
                    (256, 256), Image.Resampling.BICUBIC
                ),
                dtype=np.float32,
            )
            arr += rng.normal(0, 6, size=(256, 256)).astype(np.float32)
            arr = np.clip(arr, 0, 255).astype(np.uint8)
            arr[140:220, 150:230] = np.rot90(arr[20:100, 20:100], 1)
            image_path = root / "tilted.png"
            Image.fromarray(arr, mode="L").save(image_path, format="PNG")
            ledger = root / "history.jsonl"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "audit-image",
                        str(image_path),
                        "--doi",
                        "10.1038/s41586-026-00013-x",
                        "--title",
                        "History image fixture",
                        "--out",
                        str(root / "findings"),
                        "--history",
                        str(ledger),
                    ]
                )
            self.assertEqual(code, 0)
            summary = json.loads(buffer.getvalue())
            self.assertEqual(summary["findings_count"], 1)
            entries = load_history(ledger)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["doi"], "10.1038/s41586-026-00013-x")
            self.assertEqual(entries[0]["pack"], Path(summary["packs"][0]).name)
            self.assertEqual(summarize_history(entries)["entries_count"], 1)


if __name__ == "__main__":
    unittest.main()
