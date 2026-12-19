"""Offline tests for v26: thread export bundle."""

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
from litmus.xthreads import (
    approve_thread,
    draft_thread_for_pack,
    export_threads,
    render_threads_markdown,
)


def _table() -> PaperTable:
    values = [f"{10.0 + ((row * 3) % 17) * 0.31:.4f}" for row in range(12)]
    return PaperTable(
        table_id="supp.csv:sheet1",
        source_file="supp.csv",
        source_sha256="a" * 64,
        headers=("A", "B"),
        rows=tuple((v, v) for v in values),
    )


def _make_pack(root: Path, doi: str) -> Path:
    finding = detect_duplicate_blocks((_table(),))[0]
    paper = PaperDocument(
        doi=doi, title="Thread export fixture", journal="Nature", year=2026
    )
    pack = write_evidence_pack(root, paper, finding)
    draft_thread_for_pack(pack)
    return pack


class TestThreadExport(unittest.TestCase):
    def test_exports_only_requested_status_and_renders_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packs = root / "findings"
            approved_pack = _make_pack(packs, "10.1038/s41586-026-00027-x")
            draft_pack = _make_pack(packs, "10.1038/s41586-026-00028-x")
            approve_thread(approved_pack, reviewer="aegean-editor")

            export = export_threads([packs], status="approved")
            self.assertEqual(export["threads_count"], 1)
            item = export["threads"][0]
            self.assertEqual(item["name"], approved_pack.name)
            self.assertEqual(item["doi"], "10.1038/s41586-026-00027-x")
            self.assertEqual(item["reviewer"], "aegean-editor")
            self.assertEqual(len(item["posts"]), 4)
            self.assertTrue(all(weight <= 280 for weight in item["post_weights"]))
            self.assertEqual(len(item["post_hashes"]), 4)

            draft_export = export_threads([packs], status="draft")
            self.assertEqual(draft_export["threads_count"], 1)
            self.assertEqual(draft_export["threads"][0]["name"], draft_pack.name)

            markdown = render_threads_markdown(export)
            self.assertIn("threads: 1", markdown)
            self.assertIn("aegean-editor", markdown)
            self.assertIn("### Post 1", markdown)
            self.assertIn(export["threads"][0]["posts"][0], markdown)

    def test_skips_packs_whose_post_hashes_were_tampered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack = _make_pack(root / "findings", "10.1038/s41586-026-00029-x")
            approve_thread(pack, reviewer="aegean-editor")
            status_path = pack / "thread.status.json"
            status = json.loads(status_path.read_text(encoding="utf-8"))
            status["post_hashes"][0] = "0" * 64
            status_path.write_text(json.dumps(status), encoding="utf-8")
            export = export_threads([root / "findings"], status="approved")
            self.assertEqual(export["threads_count"], 0)

    def test_export_missing_root_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as missing:
                export_threads([Path(tmp) / "missing"], status="approved")
            self.assertIn("Why:", str(missing.exception))

    def test_cli_thread_export_writes_bundle_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packs = root / "findings"
            pack = _make_pack(packs, "10.1038/s41586-026-00030-x")
            approve_thread(pack, reviewer="aegean-editor")
            out = root / "approved.md"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["thread-export", str(packs), "--out", str(out)])
            self.assertEqual(code, 0)
            summary = json.loads(buffer.getvalue())
            self.assertEqual(summary["threads_count"], 1)
            self.assertEqual(summary["status_filter"], "approved")
            text = out.read_text(encoding="utf-8")
            self.assertIn("aegean-editor", text)
            self.assertIn("10.1038/s41586-026-00030-x", text)

            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["thread-export", str(packs), "--status", "draft"])
            self.assertEqual(code, 0)
            self.assertIn("threads: 0", buffer.getvalue())

            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = main(["thread-export", str(root / "missing")])
            self.assertEqual(code, 2)
            self.assertIn("Why:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
