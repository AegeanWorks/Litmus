"""Offline tests for v17: standalone audit-image CLI command."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import main
from litmus.evidence import verify_evidence_pack


def _texture(height: int, width: int, seed: int) -> np.ndarray:
    from PIL import Image

    rng = np.random.default_rng(seed)
    base = rng.normal(0, 1, size=(max(2, height // 8), max(2, width // 8)))
    scaled = (base - base.min()) / (base.max() - base.min()) * 255.0
    resized = np.array(
        Image.fromarray(scaled.astype(np.uint8)).resize(
            (width, height), Image.Resampling.BICUBIC
        ),
        dtype=np.float32,
    )
    resized += rng.normal(0, 6, size=(height, width)).astype(np.float32)
    return np.clip(resized, 0, 255).astype(np.uint8)


def _write_png(path: Path, arr: np.ndarray) -> None:
    from PIL import Image

    Image.fromarray(arr, mode="L").save(path, format="PNG")


class TestAuditImageCli(unittest.TestCase):
    def test_audit_image_detects_clone_and_pack_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = _texture(256, 256, 71)
            arr = base.copy()
            arr[140:220, 150:230] = np.rot90(base[20:100, 20:100], 1)
            image_path = root / "tilted.png"
            _write_png(image_path, arr)
            out_root = root / "findings"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "audit-image",
                        str(image_path),
                        "--doi",
                        "10.1038/s41586-026-00012-x",
                        "--title",
                        "Audit image fixture",
                        "--journal",
                        "Nature",
                        "--year",
                        "2026",
                        "--out",
                        str(out_root),
                    ]
                )
            self.assertEqual(code, 0)
            summary = json.loads(buffer.getvalue())
            self.assertEqual(summary["images_count"], 1)
            self.assertEqual(summary["findings_count"], 1)
            self.assertEqual(len(summary["packs"]), 1)
            ok, output = verify_evidence_pack(Path(summary["packs"][0]))
            self.assertTrue(ok, msg=output)
            self.assertIn("VERIFIED:", output)

    def test_audit_image_missing_file_returns_usage_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "audit-image",
                        str(Path(tmp) / "missing.png"),
                        "--doi",
                        "10.1038/s41586-026-00012-x",
                        "--title",
                        "Missing image",
                    ]
                )
            self.assertEqual(code, 2)

    def test_audit_image_unrelated_images_have_no_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = []
            for idx in range(1, 3):
                path = root / f"tex_{idx}.png"
                _write_png(path, _texture(160, 160, idx + 400))
                paths.append(str(path))
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "audit-image",
                        *paths,
                        "--doi",
                        "10.1038/s41586-026-00012-x",
                        "--title",
                        "Unrelated images",
                        "--out",
                        str(root / "findings"),
                    ]
                )
            self.assertEqual(code, 0)
            summary = json.loads(buffer.getvalue())
            self.assertEqual(summary["images_count"], 2)
            self.assertEqual(summary["findings_count"], 0)
            self.assertEqual(summary["packs"], [])


if __name__ == "__main__":
    unittest.main()
