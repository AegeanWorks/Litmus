"""Offline tests for fail-closed evidence verification and direct ZIP supplements."""

from __future__ import annotations

import dataclasses
import io
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import build_parser
from litmus.detectors import check_test_statistic, detect_duplicate_blocks, detect_prng_in_table
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.ingest import ContentCache, direct_suppl_url, fetch_direct_suppl_tables
from litmus.models import ConfidenceTier, Finding, PaperDocument, PaperTable

_VALS = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55, 17.03, 22.68]
_PAPER = PaperDocument(doi="10.1038/s41586-026-00003-z", title="Verifier Integrity")


def _table(headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> PaperTable:
    return PaperTable(
        table_id="T1",
        source_file="t1.csv",
        source_sha256="a" * 64,
        headers=headers,
        rows=tuple(rows),
    )


class TestDuplicatePackVerification(unittest.TestCase):
    def test_ident_offset_and_affine_packs_verify_offline(self) -> None:
        ident = _table(
            ("A", "B"),
            [(f"{v:.2f}", f"{v:.2f}") for v in _VALS],
        )
        offset = _table(
            ("A", "B"),
            [(f"{v:.2f}", f"{v + 5:.2f}") for v in _VALS],
        )
        affine = _table(
            ("A", "B"),
            [(f"{v:.2f}", f"{2 * v + 1:.2f}") for v in _VALS],
        )
        expected = [
            (ident, "DUP_IDENTICAL"),
            (offset, "DUP_OFFSET"),
            (affine, "DUP_AFFINE"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx, (table, code) in enumerate(expected):
                findings = detect_duplicate_blocks((table,))
                self.assertEqual(len(findings), 1, msg=code)
                finding = findings[0]
                self.assertEqual(finding.code, code)
                self.assertIn("values_a", finding.proof)
                self.assertIn("values_b", finding.proof)
                self.assertEqual(len(finding.proof["values_a"]), len(_VALS))
                pack = write_evidence_pack(root / f"pack_{idx}", _PAPER, finding)
                ok, output = verify_evidence_pack(pack)
                self.assertTrue(ok, msg=f"{code}: {output}")
                self.assertIn("VERIFIED:", output)

    def test_tampered_duplicate_series_fails_mismatch(self) -> None:
        table = _table(("A", "B"), [(f"{v:.2f}", f"{v:.2f}") for v in _VALS])
        finding = detect_duplicate_blocks((table,))[0]
        tampered_series = list(finding.proof["values_b"])
        tampered_series[0] = "999.99"
        bogus = dataclasses.replace(
            finding,
            proof={**finding.proof, "values_b": tampered_series},
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _PAPER, bogus)
            ok, output = verify_evidence_pack(pack)
            self.assertFalse(ok)
            self.assertIn("MISMATCH:", output)


class TestStatcheckPackVerification(unittest.TestCase):
    def test_statcheck_mismatch_packs_verify_offline(self) -> None:
        cases = [
            check_test_statistic("chi2", "0.100", "0.001", df1=4, location="Text:chi2#1"),
            check_test_statistic("r", "0.060", "0.001", df1=300, location="Text:r#1"),
            check_test_statistic("chi2", "0.100", "0.0001", df1=4, p_operator="<", location="Text:chi2#2"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for idx, finding in enumerate(cases):
                assert finding is not None
                self.assertEqual(finding.code, "STATCHECK_P_MISMATCH")
                self.assertEqual(finding.tier, ConfidenceTier.VERIFIED_ANOMALY)
                pack = write_evidence_pack(Path(tmp) / f"pack_{idx}", _PAPER, finding)
                ok, output = verify_evidence_pack(pack)
                self.assertTrue(ok, msg=f"case {idx}: {output}")
                self.assertIn("VERIFIED:", output)

    def test_tampered_statcheck_recompute_fails_mismatch(self) -> None:
        finding = check_test_statistic("chi2", "0.100", "0.001", df1=4, location="Text:chi2#1")
        assert finding is not None
        bogus = dataclasses.replace(
            finding,
            proof={**finding.proof, "p_recomputed": 0.5},
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _PAPER, bogus)
            ok, output = verify_evidence_pack(pack)
            self.assertFalse(ok)
            self.assertIn("MISMATCH:", output)


class TestFailClosedAndPackAnchors(unittest.TestCase):
    def test_unsupported_detector_fails_closed(self) -> None:
        finding = Finding(
            detector="UNKNOWN",
            code="MYSTERY",
            tier=ConfidenceTier.VERIFIED_ANOMALY,
            summary="Unsupported detector claim",
            location="Table 1:col",
            log10_fp=-10.0,
            reported_values=("1",),
            proof={"note": "not implemented"},
            public_eligible=False,
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _PAPER, finding)
            ok, output = verify_evidence_pack(pack)
            self.assertFalse(ok)
            self.assertIn("UNSUPPORTED:", output)

    def test_verifier_rejects_tampered_pack_anchors(self) -> None:
        table = _table(("A", "B"), [(f"{v:.2f}", f"{v:.2f}") for v in _VALS])
        finding = detect_duplicate_blocks((table,))[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack = write_evidence_pack(root / "orig", _PAPER, finding)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

            # 1) Tamper with data/input.json value -> canonical data hash mismatch
            data_pack = root / "tamper_data"
            shutil.copytree(pack, data_pack)
            data_path = data_pack / "data" / "input.json"
            payload = json.loads(data_path.read_text(encoding="utf-8"))
            payload["proof"]["n"] = 999
            data_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            ok, output = verify_evidence_pack(data_pack)
            self.assertFalse(ok)
            self.assertIn("data/input.json", output)

            # 2) Tamper with verdict.json summary -> bundle_id mismatch
            verdict_pack = root / "tamper_verdict"
            shutil.copytree(pack, verdict_pack)
            verdict_path = verdict_pack / "verdict.json"
            verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
            verdict["finding"]["summary"] = "silently edited summary"
            verdict_path.write_text(json.dumps(verdict, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            ok, output = verify_evidence_pack(verdict_pack)
            self.assertFalse(ok)
            self.assertIn("bundle_id", output)

            # 3) Tamper with reproduce.py -> SHA-256 mismatch
            code_pack = root / "tamper_code"
            shutil.copytree(pack, code_pack)
            code_path = code_pack / "reproduce.py"
            code_path.write_text(code_path.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
            ok, output = verify_evidence_pack(code_pack)
            self.assertFalse(ok)
            self.assertIn("reproduce.py SHA-256 mismatch", output)


class TestDirectZipAndCliReview(unittest.TestCase):
    def test_direct_plos_zip_supplement_extracts_tables(self) -> None:
        self.assertEqual(
            direct_suppl_url("", "pone.0364526.s001.zip"),
            "https://journals.plos.org/plosone/article/file?type=supplementary"
            "&id=info:doi/10.1371/journal.pone.0364526.s001",
        )
        self.assertEqual(
            direct_suppl_url(
                "10.1038/s41586-026-00004-x",
                "41586_2026_00004_MOESM2_ESM.zip",
            ),
            "https://static-content.springer.com/esm/"
            "art%3A10.1038%2Fs41586-026-00004-x/"
            "MediaObjects/41586_2026_00004_MOESM2_ESM.zip",
        )
        raw = np.random.default_rng(42).random(24)
        csv_lines = ["id,signal"] + [f"{i},{v:.4f}" for i, v in enumerate(raw)]
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("readme.txt", "ignored")
            archive.writestr("table.csv", "\n".join(csv_lines) + "\n")
        zip_bytes = buffer.getvalue()

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            self.assertIn("journals.plos.org/plosone/article/file", url)
            self.assertIn("10.1371/journal.pone.0364526.s001", url)
            return zip_bytes

        with tempfile.TemporaryDirectory() as tmp:
            cache = ContentCache(Path(tmp) / "cache", fetcher=fake_fetch)
            tables, urls, warnings = fetch_direct_suppl_tables(
                cache,
                "",
                ("pone.0364526.s001.zip",),
                Path(tmp) / "extract",
            )
            self.assertEqual(warnings, [])
            self.assertEqual(len(urls), 1)
            self.assertEqual(len(tables), 1)
            hits = detect_prng_in_table(tables[0], seeds=(42,))
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].proof["seed"], 42)

    def test_cli_sweep_exposes_include_review_flag(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["sweep", "--include-review"])
        self.assertTrue(args.include_review)
        default_args = parser.parse_args(["sweep"])
        self.assertFalse(default_args.include_review)


if __name__ == "__main__":
    unittest.main()
