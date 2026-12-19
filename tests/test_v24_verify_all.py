"""Offline tests for v24: recursive verify-all over evidence packs."""

from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import main
from litmus.detectors import detect_duplicate_blocks
from litmus.evidence import (
    discover_evidence_packs,
    verify_evidence_packs,
    write_evidence_pack,
)
from litmus.models import PaperDocument, PaperTable


def _table() -> PaperTable:
    values = [f"{10.0 + ((row * 3) % 17) * 0.31:.4f}" for row in range(12)]
    return PaperTable(
        table_id="supp.csv:sheet1",
        source_file="supp.csv",
        source_sha256="a" * 64,
        headers=("A", "B"),
        rows=tuple((v, v) for v in values),
    )


def _paper() -> PaperDocument:
    return PaperDocument(
        doi="10.1038/s41586-026-00024-x",
        title="Verify-all fixture",
        journal="Nature",
        year=2026,
    )


class TestVerifyAll(unittest.TestCase):
    def test_discovers_nested_packs_and_verifies_all(self) -> None:
        finding = detect_duplicate_blocks((_table(),))[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            findings_root = root / "findings"
            pack_a = write_evidence_pack(findings_root, _paper(), finding)
            nested = findings_root / "job-a"
            pack_b = write_evidence_pack(nested, _paper(), finding)
            found = discover_evidence_packs([findings_root])
            self.assertEqual(sorted(p.name for p in found), sorted([pack_a.name, pack_b.name]))
            summary = verify_evidence_packs([findings_root])
            self.assertEqual(summary["packs_found"], 2)
            self.assertEqual(summary["verified_count"], 2)
            self.assertEqual(summary["failed_count"], 0)
            self.assertTrue(summary["all_verified"])

    def test_tampered_pack_is_reported_as_failed(self) -> None:
        finding = detect_duplicate_blocks((_table(),))[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack = write_evidence_pack(root / "findings", _paper(), finding)
            tampered = root / "findings" / "tampered"
            shutil.copytree(pack, tampered)
            code_path = tampered / "reproduce.py"
            code_path.write_text(code_path.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
            summary = verify_evidence_packs([root / "findings"])
            self.assertEqual(summary["packs_found"], 2)
            self.assertEqual(summary["verified_count"], 1)
            self.assertEqual(summary["failed_count"], 1)
            self.assertFalse(summary["all_verified"])
            failed = [item for item in summary["results"] if not item["ok"]]
            self.assertEqual(failed[0]["name"], "tampered")
            self.assertEqual(failed[0]["status"], "FAILED")

    def test_single_pack_directory_and_missing_roots(self) -> None:
        finding = detect_duplicate_blocks((_table(),))[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack = write_evidence_pack(root / "findings", _paper(), finding)
            self.assertEqual(discover_evidence_packs([pack]), [pack])
            with self.assertRaises(ValueError) as missing:
                discover_evidence_packs([root / "nope"])
            self.assertIn("Why:", str(missing.exception))
            with self.assertRaises(ValueError):
                discover_evidence_packs([pack / "verdict.json"])

    def test_cli_verify_all_exit_codes_and_json(self) -> None:
        finding = detect_duplicate_blocks((_table(),))[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            findings_root = root / "findings"
            write_evidence_pack(findings_root, _paper(), finding)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["verify-all", str(findings_root)])
            self.assertEqual(code, 0)
            self.assertIn("[OK]", buffer.getvalue())
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["verify-all", str(findings_root), "--json"])
            self.assertEqual(code, 0)
            report = json.loads(buffer.getvalue())
            self.assertEqual(report["packs_found"], 1)
            self.assertTrue(report["all_verified"])
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = main(["verify-all", str(root / "missing")])
            self.assertEqual(code, 2)
            self.assertIn("Why:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
