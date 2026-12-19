"""Offline tests for v15: flipped/rotated clone detection and pack verification."""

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
        doi="10.1038/s41586-026-00010-x",
        title="Orientation clone fixture",
        journal="Nature",
        year=2026,
    )


class TestOrientationCloneDetection(unittest.TestCase):
    def test_within_image_rotated_clone_detected_and_pack_verifies(self) -> None:
        base = _make_texture(256, 256, 71)
        region = base[20:100, 20:100]
        arr = base.copy()
        arr[140:220, 150:230] = np.rot90(region, 1)
        image = build_paper_image(
            image_id="oriented.png",
            source_file="oriented.png",
            source_sha256="a" * 64,
            data=_png_bytes(arr),
        )
        findings = detect_image_anomalies((image,))
        oriented = [f for f in findings if f.code == "IMAGE_ORIENTATION_CLONE"]
        self.assertEqual(len(oriented), 1)
        hit = oriented[0]
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertEqual(hit.location, "oriented.png:oriented")
        self.assertEqual(hit.proof["transform"], "rot90")
        self.assertGreaterEqual(hit.proof["ncc"], 0.985)
        self.assertLessEqual(hit.proof["grid_mae"], 5.0)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_cross_image_flipped_clone_detected_and_pack_verifies(self) -> None:
        a_arr = _make_texture(320, 320, 81)
        b_arr = _make_texture(320, 320, 82)
        b_arr[60:140, 100:180] = np.fliplr(a_arr[40:120, 60:140])
        img_a = build_paper_image(
            image_id="oa.png",
            source_file="oa.png",
            source_sha256="b" * 64,
            data=_png_bytes(a_arr),
        )
        img_b = build_paper_image(
            image_id="ob.png",
            source_file="ob.png",
            source_sha256="c" * 64,
            data=_png_bytes(b_arr),
        )
        findings = detect_image_anomalies((img_a, img_b))
        oriented = [f for f in findings if f.code == "IMAGE_ORIENTATION_CLONE"]
        self.assertEqual(len(oriented), 1)
        hit = oriented[0]
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertEqual(hit.location, "oa.png <-> ob.png:oriented")
        self.assertEqual(hit.proof["transform"], "fliplr")
        self.assertGreaterEqual(hit.proof["ncc"], 0.96)
        self.assertLessEqual(hit.proof["grid_mae"], 8.0)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_unrelated_textured_images_have_no_orientation_findings(self) -> None:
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
        self.assertEqual(
            [f for f in findings if f.code == "IMAGE_ORIENTATION_CLONE"], []
        )

    def test_verifier_rejects_tampered_transform_and_overlap(self) -> None:
        import dataclasses

        base = _make_texture(256, 256, 91)
        arr = base.copy()
        arr[140:220, 150:230] = np.fliplr(base[20:100, 20:100])
        image = build_paper_image(
            image_id="bad.png",
            source_file="bad.png",
            source_sha256="d" * 64,
            data=_png_bytes(arr),
        )
        finding = [
            f
            for f in detect_image_anomalies((image,))
            if f.code == "IMAGE_ORIENTATION_CLONE"
        ][0]
        for patch in (
            {"transform": "shear"},
            {"tile_x": finding.proof["match_x"], "tile_y": finding.proof["match_y"]},
        ):
            bogus = dataclasses.replace(
                finding, proof={**finding.proof, **patch}
            )
            with tempfile.TemporaryDirectory() as tmp:
                pack = write_evidence_pack(Path(tmp), _paper(), bogus)
                ok, output = verify_evidence_pack(pack)
                self.assertFalse(ok)
                self.assertIn("MISMATCH:", output)


if __name__ == "__main__":
    unittest.main()
