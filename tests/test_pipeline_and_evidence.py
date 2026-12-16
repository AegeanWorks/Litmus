"""End-to-end tests for ingestion cache, citations, evidence packs, PNG cards, and X threads."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import main as cli_main
from litmus.detectors import check_grim
from litmus.detectors.citations import evaluate_citation
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.ingest import ContentCache, extract_crossref_retractions
from litmus.models import CitationRecord, ConfidenceTier, PaperDocument
from litmus.render import render_evidence_card
from litmus.xthreads import (
    approve_thread,
    draft_thread_for_pack,
    lint_thread_posts,
    weighted_x_length,
)


class TestPipelineAndEvidence(unittest.TestCase):
    def test_content_cache_roundtrip_and_offline_miss(self) -> None:
        calls = 0

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            nonlocal calls
            calls += 1
            return json.dumps({"ok": True, "url": url}).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            cache = ContentCache(Path(tmp), fetcher=fake_fetch)
            r1 = cache.fetch("https://api.crossref.org/works/10.1000/test")
            r2 = cache.fetch("https://api.crossref.org/works/10.1000/test")
            self.assertFalse(r1.from_cache)
            self.assertTrue(r2.from_cache)
            self.assertEqual(calls, 1)

            offline_cache = ContentCache(Path(tmp), offline=True, fetcher=fake_fetch)
            with self.assertRaises(FileNotFoundError):
                offline_cache.fetch("https://api.crossref.org/works/10.1000/missing")

    def test_crossref_updated_by_retraction_and_ghost_policy(self) -> None:
        cr_retracted = {
            "message": {
                "title": ["Ileal-lymphoid-nodular hyperplasia"],
                "updated-by": [
                    {
                        "DOI": "10.1016/s0140-6736(10)60175-4",
                        "type": "retraction",
                        "source": "retraction-watch",
                        "updated": {"date-parts": [[2010, 2, 6]]},
                    }
                ],
            }
        }
        notices = extract_crossref_retractions(cr_retracted)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["date"], "2010-2-6")

        cit = CitationRecord(
            raw_text="Wakefield et al., 1998",
            doi="10.1016/s0140-6736(97)11096-0",
            title="Ileal-lymphoid-nodular hyperplasia",
        )
        zombie = evaluate_citation(cit, crossref_payload=cr_retracted, location="Ref 12")
        assert zombie is not None
        self.assertEqual(zombie.code, "RETRACTED_CITED")
        self.assertEqual(zombie.tier, ConfidenceTier.VERIFIED_ANOMALY)

        ghost = evaluate_citation(
            CitationRecord(raw_text="Nonexistent Study 2025", title="Nonexistent Study 2025"),
            crossref_payload=None,
            openalex_payload=None,
            location="Ref 99",
        )
        assert ghost is not None
        self.assertEqual(ghost.code, "GHOST_UNVERIFIABLE")
        self.assertEqual(ghost.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(ghost.public_eligible)

    def test_evidence_pack_reproduce_card_and_xthread_workflow(self) -> None:
        finding = check_grim("3.45", 30, location="Table 1:Row 2")
        assert finding is not None
        paper = PaperDocument(
            doi="10.1038/s41586-026-00001-x",
            title="Example Peer-Reviewed Dataset Audit",
            journal="Nature",
            year=2026,
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack_dir = write_evidence_pack(Path(tmp), paper, finding)
            ok, output = verify_evidence_pack(pack_dir)
            self.assertTrue(ok, msg=output)
            self.assertIn("VERIFIED", output)

            card_path = render_evidence_card(pack_dir)
            self.assertTrue(card_path.exists())
            from PIL import Image

            with Image.open(card_path) as img:
                self.assertEqual(img.size, (1200, 675))

            thread_md, posts = draft_thread_for_pack(pack_dir, author_surnames=("Smith",))
            self.assertTrue(thread_md.exists())
            self.assertEqual(len(posts), 4)
            self.assertTrue(all(weighted_x_length(p) <= 280 for p in posts))

            approved = approve_thread(pack_dir, reviewer="aegean-editor")
            self.assertEqual(approved["status"], "approved")

    def test_tone_linter_blocks_accusations_and_author_names(self) -> None:
        bad = [
            "10.1038/example: Smith fabricated fraudulent data in Table 1.",
            "Caveat: does not by itself establish intent.",
        ]
        errs = lint_thread_posts(bad, doi="10.1038/example", author_surnames=("Smith",))
        self.assertTrue(any("prohibited accusatory" in e for e in errs))
        self.assertTrue(any("names an author" in e for e in errs))

    def test_cli_audit_table_and_verify_end_to_end(self) -> None:
        import numpy as np

        raw = np.random.default_rng(42).random(24)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_path = tmp_path / "supp_s1.csv"
            lines = ["id,intensity"] + [f"{i},{v:.4f}" for i, v in enumerate(raw)]
            csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            out_dir = tmp_path / "findings"
            rc = cli_main(
                [
                    "audit-table",
                    str(csv_path),
                    "--doi",
                    "10.1038/s41586-026-99999-z",
                    "--title",
                    "Protein Cage Fluorescence Measurements",
                    "--journal",
                    "Nature",
                    "--year",
                    "2026",
                    "--out",
                    str(out_dir),
                ]
            )
            self.assertEqual(rc, 0)
            packs = [p for p in out_dir.iterdir() if p.is_dir()]
            self.assertEqual(len(packs), 1)
            rc_ver = cli_main(["verify", str(packs[0])])
            self.assertEqual(rc_ver, 0)


if __name__ == "__main__":
    unittest.main()
