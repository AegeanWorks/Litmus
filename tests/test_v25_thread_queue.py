"""Offline tests for v25: thread approval queue listing."""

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
from litmus.models import PaperDocument, PaperTable
from litmus.xthreads import approve_thread, draft_thread_for_pack, list_thread_queue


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
        doi="10.1038/s41586-026-00025-x",
        title="Thread queue fixture",
        journal="Nature",
        year=2026,
    )


class TestThreadQueue(unittest.TestCase):
    def _make_pack(self, root: Path, doi: str = "10.1038/s41586-026-00025-x") -> Path:
        finding = detect_duplicate_blocks((_table(),))[0]
        paper = _paper()
        if doi != paper.doi:
            paper = PaperDocument(
                doi=doi, title=paper.title, journal=paper.journal, year=paper.year
            )
        pack = write_evidence_pack(root, paper, finding)
        draft_thread_for_pack(pack)
        return pack

    def test_queue_lists_drafts_and_approved_with_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack_a = self._make_pack(root / "findings")
            pack_b = self._make_pack(root / "findings", "10.1038/s41586-026-00026-x")
            approve_thread(pack_b, reviewer="aegean-editor")
            summary = list_thread_queue([root / "findings"])
            self.assertEqual(summary["draft_count"], 1)
            self.assertEqual(summary["approved_count"], 1)
            self.assertEqual(summary["other_count"], 0)
            self.assertEqual(summary["items_count"], 2)
            by_name = {item["name"]: item for item in summary["items"]}
            self.assertEqual(by_name[pack_a.name]["status"], "draft")
            self.assertEqual(by_name[pack_b.name]["status"], "approved")
            self.assertEqual(by_name[pack_b.name]["reviewer"], "aegean-editor")
            self.assertIsNotNone(by_name[pack_b.name]["approved_at"])
            self.assertTrue(all(item["has_thread_md"] for item in summary["items"]))

            drafts = list_thread_queue([root / "findings"], status="draft")
            self.assertEqual(drafts["items_count"], 1)
            self.assertEqual(drafts["items"][0]["name"], pack_a.name)
            self.assertEqual(drafts["status_filter"], "draft")

    def test_queue_accepts_single_pack_and_rejects_bad_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack = self._make_pack(root / "findings")
            single = list_thread_queue([pack])
            self.assertEqual(single["items_count"], 1)
            with self.assertRaises(ValueError) as bad_status:
                list_thread_queue([pack], status="posted")
            self.assertIn("Why:", str(bad_status.exception))
            with self.assertRaises(ValueError) as missing:
                list_thread_queue([root / "nope"])
            self.assertIn("Why:", str(missing.exception))
            with self.assertRaises(ValueError):
                list_thread_queue([])
            with self.assertRaises(ValueError):
                list_thread_queue([pack / "thread.md"])

    def test_queue_ignores_dirs_without_thread_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "empty").mkdir()
            summary = list_thread_queue([root])
            self.assertEqual(summary["items_count"], 0)
            self.assertEqual(summary["draft_count"], 0)

    def test_cli_thread_queue_text_json_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packs = root / "findings"
            self._make_pack(packs)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["thread-queue", str(packs)])
            self.assertEqual(code, 0)
            self.assertIn("[draft]", buffer.getvalue())
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["thread-queue", str(packs), "--status", "draft", "--json"])
            self.assertEqual(code, 0)
            report = json.loads(buffer.getvalue())
            self.assertEqual(report["items_count"], 1)
            self.assertEqual(report["draft_count"], 1)
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = main(["thread-queue", str(root / "missing")])
            self.assertEqual(code, 2)
            self.assertIn("Why:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
