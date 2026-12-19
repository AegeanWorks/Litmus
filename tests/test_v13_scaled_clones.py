"""Offline tests for v13: rescaled within-image clones and canvas-normalized cross-image clones."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import detect_image_anomalies
from litmus.detectors.images import build_paper_image
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.models import ConfidenceTier, PaperDocument


def _png_bytes(arr: np.ndarray) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.fromarray(arr, mode="L").save(buffer, format="PNG")
    return buffer.getvalue()


def _make_texture(height: int, width: int, seed: int) -> np.ndarray:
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


def _paper() -> PaperDocument:
    return PaperDocument(
        doi="10.1038/s41586-026-00009-x",
        title="Scaled clone fixture",
        journal="Nature",
        year=2026,
    )


class TestRescaledCloneDetection(unittest.TestCase):
    def test_within_image_rescaled_clone_detected_and_pack_verifies(self) -> None:
        from PIL import Image

        base = _make_texture(256, 256, 61)
        region = base[20:100, 20:100]
        small = np.asarray(
            Image.fromarray(region, mode="L").resize((60, 60), Image.Resampling.BILINEAR),
            dtype=np.uint8,
        )
        arr = base.copy()
        arr[140:200, 160:220] = small
        image = build_paper_image(
            image_id="rescaled.png",
            source_file="rescaled.png",
            source_sha256="d" * 64,
            data=_png_bytes(arr),
        )
        findings = detect_image_anomalies((image,))
        rescaled = [f for f in findings if f.code == "IMAGE_RESCALED_CLONE"]
        self.assertEqual(len(rescaled), 1)
        hit = rescaled[0]
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertEqual(hit.location, "rescaled.png:rescaled")
        self.assertGreaterEqual(hit.proof["ncc"], 0.97)
        self.assertLessEqual(hit.proof["grid_mae"], 8.0)
        self.assertEqual(hit.proof["tile_size"], 32)
        self.assertEqual(hit.proof["match_size"], 24)
        self.assertAlmostEqual(hit.proof["scale"], 0.75, places=2)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_cross_image_different_canvas_scale_normalized_clone(self) -> None:
        a_arr = _make_texture(320, 480, 51)
        b_arr = _make_texture(160, 240, 52)
        b_arr[30:110, 40:120] = a_arr[40:120, 60:140]
        img_a = build_paper_image(
            image_id="big.png",
            source_file="big.png",
            source_sha256="e" * 64,
            data=_png_bytes(a_arr),
        )
        img_b = build_paper_image(
            image_id="small_canvas.png",
            source_file="small_canvas.png",
            source_sha256="f" * 64,
            data=_png_bytes(b_arr),
        )
        findings = detect_image_anomalies((img_a, img_b))
        normalized = [
            f
            for f in findings
            if f.code == "IMAGE_SHIFTED_CLONE" and f.proof.get("scale_normalized") is True
        ]
        self.assertEqual(len(normalized), 1)
        hit = normalized[0]
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertEqual(hit.location, "big.png <-> small_canvas.png:normalized")
        self.assertGreaterEqual(hit.proof["ncc"], 0.96)
        self.assertLessEqual(hit.proof["grid_mae"], 8.0)
        self.assertGreaterEqual(hit.proof["peak_margin"], 0.08)
        self.assertGreater(hit.proof["grid_spacing_a"], hit.proof["grid_spacing_b"])
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_unrelated_textured_images_have_no_scaled_clone_findings(self) -> None:
        images = tuple(
            build_paper_image(
                image_id=f"tex_{idx}.png",
                source_file=f"tex_{idx}.png",
                source_sha256=f"{idx}" * 64,
                data=_png_bytes(_make_texture(160, 160, idx + 200)),
            )
            for idx in range(1, 4)
        )
        self.assertEqual(detect_image_anomalies(images), [])


if __name__ == "__main__":
    unittest.main()
