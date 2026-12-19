"""Offline tests for v16: small-angle rotated clone detection and pack verification."""

from __future__ import annotations

import dataclasses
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


def _rotate_region(region: np.ndarray, angle: float) -> np.ndarray:
    from PIL import Image

    img = Image.fromarray(region, mode="L").rotate(
        angle, resample=Image.Resampling.BICUBIC, expand=False
    )
    return np.asarray(img, dtype=np.uint8)


def _paper() -> PaperDocument:
    return PaperDocument(
        doi="10.1038/s41586-026-00011-x",
        title="Affine clone fixture",
        journal="Nature",
        year=2026,
    )


class TestAffineCloneDetection(unittest.TestCase):
    def test_within_image_rotated_clone_detected_and_pack_verifies(self) -> None:
        base = _make_texture(256, 256, 71)
        arr = base.copy()
        arr[140:220, 150:230] = _rotate_region(base[20:100, 20:100], 8.0)
        image = build_paper_image(
            image_id="tilted.png",
            source_file="tilted.png",
            source_sha256="a" * 64,
            data=_png_bytes(arr),
        )
        findings = detect_image_anomalies((image,))
        affine = [f for f in findings if f.code == "IMAGE_AFFINE_CLONE"]
        self.assertEqual(len(affine), 1)
        hit = affine[0]
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertEqual(hit.location, "tilted.png:affine")
        self.assertIn(hit.proof["transform"], {"rot+5deg", "rot-5deg", "rot+10deg", "rot-10deg"})
        self.assertGreaterEqual(hit.proof["ncc"], 0.95)
        self.assertLessEqual(hit.proof["grid_mae"], 8.0)
        self.assertGreaterEqual(hit.proof["peak_margin"], 0.05)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_cross_image_rotated_clone_detected_and_pack_verifies(self) -> None:
        a_arr = _make_texture(320, 320, 81)
        b_arr = _make_texture(320, 320, 82)
        b_arr[60:140, 100:180] = _rotate_region(a_arr[40:120, 60:140], -10.0)
        img_a = build_paper_image(
            image_id="fa.png",
            source_file="fa.png",
            source_sha256="b" * 64,
            data=_png_bytes(a_arr),
        )
        img_b = build_paper_image(
            image_id="fb.png",
            source_file="fb.png",
            source_sha256="c" * 64,
            data=_png_bytes(b_arr),
        )
        findings = detect_image_anomalies((img_a, img_b))
        affine = [f for f in findings if f.code == "IMAGE_AFFINE_CLONE"]
        self.assertEqual(len(affine), 1)
        hit = affine[0]
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertEqual(hit.location, "fa.png <-> fb.png:affine")
        self.assertIn(hit.proof["transform"], {"rot+5deg", "rot-5deg", "rot+10deg", "rot-10deg"})
        self.assertGreaterEqual(hit.proof["ncc"], 0.95)
        self.assertLessEqual(hit.proof["grid_mae"], 8.0)
        self.assertGreaterEqual(hit.proof["peak_margin"], 0.05)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_unrelated_textured_images_have_no_affine_findings(self) -> None:
        images = tuple(
            build_paper_image(
                image_id=f"tex_{idx}.png",
                source_file=f"tex_{idx}.png",
                source_sha256=f"{idx}" * 64,
                data=_png_bytes(_make_texture(192, 192, idx + 300)),
            )
            for idx in range(1, 4)
        )
        findings = detect_image_anomalies(images)
        self.assertEqual([f for f in findings if f.code == "IMAGE_AFFINE_CLONE"], [])

    def test_verifier_rejects_tampered_angle_and_overlap(self) -> None:
        base = _make_texture(256, 256, 71)
        arr = base.copy()
        arr[140:220, 150:230] = _rotate_region(base[20:100, 20:100], 8.0)
        image = build_paper_image(
            image_id="bad.png",
            source_file="bad.png",
            source_sha256="d" * 64,
            data=_png_bytes(arr),
        )
        finding = [
            f
            for f in detect_image_anomalies((image,))
            if f.code == "IMAGE_AFFINE_CLONE"
        ][0]
        for patch in (
            {"transform": "rot+45deg"},
            {"tile_x": finding.proof["match_x"], "tile_y": finding.proof["match_y"]},
        ):
            bogus = dataclasses.replace(finding, proof={**finding.proof, **patch})
            with tempfile.TemporaryDirectory() as tmp:
                pack = write_evidence_pack(Path(tmp), _paper(), bogus)
                ok, output = verify_evidence_pack(pack)
                self.assertFalse(ok)
                self.assertIn("MISMATCH:", output)


if __name__ == "__main__":
    unittest.main()
