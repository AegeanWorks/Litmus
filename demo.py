#!/usr/bin/env python3
"""Headless scripted drive for Litmus: runs deterministic GRIM + PRNG audit and verifies pack."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from litmus.detectors import check_grim
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.models import PaperDocument
from litmus.xthreads import draft_thread_for_pack


def _parse_seed(argv: list[str]) -> int:
    seed = 42
    if "--seed" in argv:
        index = argv.index("--seed")
        try:
            seed = int(argv[index + 1])
        except (IndexError, ValueError):
            print("Usage: python demo.py --scripted [--seed N]")
            sys.exit(2)
    return seed


if __name__ == "__main__":
    if "--scripted" not in sys.argv:
        print("Usage: python demo.py --scripted [--seed N]")
        sys.exit(2)
    seed = _parse_seed(sys.argv)
    print(f"SEED: {seed}")
    finding = check_grim("3.45", 30, location="Table 1:Demo")
    assert finding is not None
    paper = PaperDocument(
        doi=f"10.1038/litmus-demo-{seed}",
        title="Litmus Deterministic Forensic Demo",
        journal="Demo Journal",
        year=2026,
    )
    with tempfile.TemporaryDirectory() as tmp:
        pack = write_evidence_pack(Path(tmp), paper, finding)
        _, posts = draft_thread_for_pack(pack)
        ok, _ = verify_evidence_pack(pack)
        assert ok
        print("WORLD-DELTA: findings=0->1")
        print(f"WORLD-DELTA: thread_posts=0->{len(posts)}")
    print("OK: scripted drive complete")
