"""Offline tests for v27: corpus report over existing Evidence Packs."""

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
from litmus.detectors import detect_duplicate_blocks
from litmus.evidence import write_evidence_pack
from litmus.models import ConfidenceTier, Finding, PaperDocument, PaperTable
from litmus.report import build_corpus_report, render_corpus_report_text


def _table() -> PaperTable:
    values = [f"{10.0 + ((row * 3) % 17) * 0.31:.4f}" for row in range(12)]
    return PaperTable(
        table_id="supp.csv:sheet1",
        source_file="supp.csv",
        source_sha256="a" * 64,
        headers=("A", "B"),
        rows=tuple((v, v) for v in values),
    )


def _make_pack(root: Path, doi: str, tier: str = "verified") -> Path:
    if tier == "verified":
        finding = detect_duplicate_blocks((_table(),))[0]
    else:
        finding = Finding(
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
    paper = PaperDocument(doi=doi, title="Report fixture", journal="Nature", year=2026)
    return write_evidence_pack(root, paper, finding)


class TestCorpusReport(unittest.TestCase):
    def test_report_aggregates_papers_tiers_and_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "findings"
            _make_pack(root, "10.1038/s41586-026-00031-x")
            _make_pack(root, "10.1038/s41586-026-00031-x", tier="review")
            _make_pack(root / "job-a", "10.1038/s41586-026-00032-x")
            report = build_corpus_report([root])
            self.assertEqual(report["packs_scanned"], 3)
            self.assertEqual(report["malformed_packs"], 0)
            self.assertEqual(report["papers_count"], 2)
            self.assertEqual(report["findings_count"], 3)
            self.assertEqual(report["verified_count"], 2)
            self.assertEqual(report["review_count"], 1)
            self.assertEqual(report["by_tier"], {"NEEDS_HUMAN_REVIEW": 1, "VERIFIED_ANOMALY": 2})
            self.assertEqual(report["by_detector"]["DUPLICATE_BLOCK"], 2)
            self.assertEqual(report["by_code"]["DUP_IDENTICAL"], 2)
            self.assertEqual(report["by_code"]["IMAGE_NEAR_DUPLICATE"], 1)
            first = [p for p in report["papers"] if p["doi"].endswith("00031-x")][0]
            self.assertEqual(first["findings_count"], 2)
            self.assertEqual(first["verified_count"], 1)
            self.assertEqual(first["review_count"], 1)
            text = render_corpus_report_text(report)
            self.assertIn("Packs scanned: 3", text)
            self.assertIn("Verified findings:", text)
            self.assertIn("10.1038/s41586-026-00031-x", text)

    def test_tier_filter_narrows_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "findings"
            _make_pack(root, "10.1038/s41586-026-00033-x")
            _make_pack(root, "10.1038/s41586-026-00034-x", tier="review")
            verified = build_corpus_report([root], tier="VERIFIED_ANOMALY")
            self.assertEqual(verified["findings_count"], 1)
            self.assertEqual(verified["papers_count"], 1)
            self.assertEqual(verified["review_count"], 0)
            review = build_corpus_report([root], tier="NEEDS_HUMAN_REVIEW")
            self.assertEqual(review["findings_count"], 1)
            self.assertEqual(review["verified_count"], 0)

    def test_tampered_verdict_counts_as_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "findings"
            pack = _make_pack(root, "10.1038/s41586-026-00035-x")
            pack2 = _make_pack(root, "10.1038/s41586-026-00036-x")
            (pack2 / "verdict.json").write_text("not json", encoding="utf-8")
            report = build_corpus_report([root])
            self.assertEqual(report["packs_scanned"], 2)
            self.assertEqual(report["malformed_packs"], 1)
            self.assertEqual(report["findings_count"], 1)
            self.assertTrue((pack / "verdict.json").exists())

    def test_invalid_tier_and_missing_root_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as bad_tier:
                build_corpus_report([Path(tmp)], tier="MAYBE")
            self.assertIn("Why:", str(bad_tier.exception))
            with self.assertRaises(ValueError):
                build_corpus_report([Path(tmp) / "missing"])

    def test_cli_report_text_json_out_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            findings = root / "findings"
            _make_pack(findings, "10.1038/s41586-026-00037-x")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["report", str(findings)])
            self.assertEqual(code, 0)
            self.assertIn("Packs scanned: 1", buffer.getvalue())
            out = root / "report.json"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["report", str(findings), "--json", "--out", str(out)])
            self.assertEqual(code, 0)
            report = json.loads(buffer.getvalue())
            self.assertEqual(json.loads(out.read_text(encoding="utf-8")), report)
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = main(["report", str(root / "missing")])
            self.assertEqual(code, 2)
            self.assertIn("Why:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
