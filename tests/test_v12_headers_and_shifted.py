"""Offline tests for v12: grouped PDF headers and offset-shifted image clone detection."""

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
from litmus.parse import load_pdf_tables


def _make_positioned_pdf(rows: list[list[tuple[float, float, str]]]) -> bytes:
    parts = ["BT", "/F1 10 Tf"]
    for cells in rows:
        for x, y, text in cells:
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            parts.append(f"1 0 0 1 {x:.2f} {y:.2f} Tm ({escaped}) Tj")
    parts.append("ET")
    content = "\n".join(parts)
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content.encode('latin-1'))} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for idx, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{idx} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1")
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode("latin-1")
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode("latin-1")
    return bytes(out)


def _grouped_table_pdf() -> bytes:
    rows: list[list[tuple[float, float, str]]] = [
        [(72.0, 740.0, "Table S1: Grouped outcome scores by treatment arm")],
        [(150.0, 722.0, "Control"), (330.0, 722.0, "Treatment")],
        [
            (72.0, 706.0, "Sample"),
            (150.0, 706.0, "N"),
            (220.0, 706.0, "Mean"),
            (290.0, 706.0, "SD"),
            (330.0, 706.0, "N"),
            (400.0, 706.0, "Mean"),
            (470.0, 706.0, "SD"),
        ],
    ]
    for idx in range(1, 13):
        y = 706.0 - idx * 14.0
        rows.append(
            [
                (72.0, y, f"S{idx}"),
                (150.0, y, f"{20 + idx}"),
                (220.0, y, f"{idx * 1.23:.2f}"),
                (290.0, y, f"{0.1 * idx:.2f}"),
                (330.0, y, f"{21 + idx}"),
                (400.0, y, f"{idx * 1.31:.2f}"),
                (470.0, y, f"{0.12 * idx:.2f}"),
            ]
        )
    return _make_positioned_pdf(rows)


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
        doi="10.1038/s41586-026-00008-x",
        title="Shifted clone fixture",
        journal="Nature",
        year=2026,
    )


class TestPdfGroupedHeaders(unittest.TestCase):
    def test_multi_row_group_headers_are_stitched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "grouped.pdf"
            path.write_bytes(_grouped_table_pdf())
            tables = load_pdf_tables(path)
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertEqual(
            table.headers,
            (
                "Sample",
                "Control / N",
                "Control / Mean",
                "Control / SD",
                "Treatment / N",
                "Treatment / Mean",
                "Treatment / SD",
            ),
        )
        self.assertEqual(len(table.rows), 12)
        self.assertEqual(
            table.rows[0],
            ("S1", "21", "1.23", "0.10", "22", "1.31", "0.12"),
        )
        self.assertEqual(
            table.rows[-1],
            ("S12", "32", "14.76", "1.20", "33", "15.72", "1.44"),
        )
        self.assertEqual(table.table_id, "grouped:p1:t1")
        self.assertIn("Grouped outcome scores by treatment arm", table.caption)


class TestShiftedCloneDetection(unittest.TestCase):
    def test_within_image_offset_clone_outside_stride_and_pack_verifies(self) -> None:
        base = _make_texture(192, 192, 21)
        arr = base.copy()
        src = (20, 20, 84, 84)
        dst = (90, 24, 154, 88)
        arr[dst[1] : dst[3], dst[0] : dst[2]] = arr[src[1] : src[3], src[0] : src[2]]
        image = build_paper_image(
            image_id="within.png",
            source_file="within.png",
            source_sha256="a" * 64,
            data=_png_bytes(arr),
        )
        # The old 16px-stride exact block scanner sees no identical block pair at this offset.
        self.assertEqual(image.identical_block_pairs, ())
        self.assertGreater(image.grid_width, 0)
        self.assertEqual(image.grid_width * image.grid_height, len(image.gray_grid))
        findings = detect_image_anomalies((image,))
        codes = [f.code for f in findings]
        self.assertNotIn("IMAGE_BLOCK_DUPLICATE", codes)
        shifted = [f for f in findings if f.code == "IMAGE_SHIFTED_CLONE"]
        self.assertEqual(len(shifted), 1)
        hit = shifted[0]
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertEqual(hit.location, "within.png:shifted")
        self.assertGreaterEqual(hit.proof["ncc"], 0.985)
        self.assertLessEqual(hit.proof["grid_mae"], 5.0)
        self.assertGreaterEqual(hit.proof["peak_margin"], 0.01)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_cross_image_offset_clone_detected_and_pack_verifies(self) -> None:
        a_arr = _make_texture(192, 192, 31)
        b_arr = _make_texture(192, 192, 32)
        b_arr[24:88, 90:154] = a_arr[20:84, 20:84]
        img_a = build_paper_image(
            image_id="a.png",
            source_file="a.png",
            source_sha256="b" * 64,
            data=_png_bytes(a_arr),
        )
        img_b = build_paper_image(
            image_id="b.png",
            source_file="b.png",
            source_sha256="c" * 64,
            data=_png_bytes(b_arr),
        )
        findings = detect_image_anomalies((img_a, img_b))
        shifted = [f for f in findings if f.code == "IMAGE_SHIFTED_CLONE"]
        self.assertEqual(len(shifted), 1)
        hit = shifted[0]
        self.assertEqual(hit.location, "a.png <-> b.png:shifted")
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertEqual(hit.proof["tile_side"], "a")
        self.assertGreaterEqual(hit.proof["ncc"], 0.985)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_unrelated_texture_images_do_not_trigger_shifted_clones(self) -> None:
        images = tuple(
            build_paper_image(
                image_id=f"tex_{idx}.png",
                source_file=f"tex_{idx}.png",
                source_sha256=f"{idx}" * 64,
                data=_png_bytes(_make_texture(160, 160, idx + 100)),
            )
            for idx in range(1, 4)
        )
        self.assertEqual(detect_image_anomalies(images), [])


if __name__ == "__main__":
    unittest.main()
