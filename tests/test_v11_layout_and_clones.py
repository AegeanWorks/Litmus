"""Offline tests for v11: coordinate-spaced PDF table headers and overlapping/cross-image block clones."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import detect_duplicate_blocks, detect_image_anomalies
from litmus.detectors.images import (
    BLOCK_SCAN_STRIDE,
    CROSS_BLOCK_MIN_PAIRS,
    build_paper_image,
)
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.models import ConfidenceTier, PaperDocument, PaperTable
from litmus.parse import (
    extract_pdf_layout_pages,
    extract_pdf_pages,
    load_pdf_tables,
)


def _make_positioned_pdf(rows: list[list[tuple[float, str]]]) -> bytes:
    """Build a PDF where each cell is placed by an absolute text matrix (Tm)."""
    parts = ["BT", "/F1 10 Tf"]
    for row_idx, cells in enumerate(rows):
        y = 740.0 - row_idx * 14.0
        for x, text in cells:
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


def _positioned_table_pdf() -> bytes:
    rows: list[list[tuple[float, str]]] = [
        [(72.0, "Table S1: Measured fluorescence intensities")],
        [
            (72.0, "Sample"),
            (200.0, "Concentration (mg/mL)"),
            (360.0, "Intensity"),
        ],
    ]
    for idx in range(1, 13):
        rows.append(
            [
                (72.0, f"S{idx}"),
                (200.0, f"{idx * 1.5:.2f}"),
                (360.0, f"{10.0 + idx * 0.1234:.4f}"),
            ]
        )
    return _make_positioned_pdf(rows)


def _png_bytes(arr: np.ndarray) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.fromarray(arr, mode="L").save(buffer, format="PNG")
    return buffer.getvalue()


def _paper() -> PaperDocument:
    return PaperDocument(
        doi="10.1038/s41586-026-00007-x",
        title="Image clone fixture",
        journal="Nature",
        year=2026,
    )


class TestPdfLayoutCoordinateTables(unittest.TestCase):
    def test_layout_text_recovers_multi_word_header_columns(self) -> None:
        pdf_bytes = _positioned_table_pdf()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "supp_layout.pdf"
            path.write_bytes(pdf_bytes)
            plain = extract_pdf_pages(path)
            layout = extract_pdf_layout_pages(path)
            self.assertEqual(len(layout), 1)
            self.assertIn("Concentration (mg/mL)", layout[0])
            self.assertEqual(
                [line for line in plain[0].splitlines() if "Concentration" in line],
                ["Sample Concentration (mg/mL) Intensity"],
            )
            tables = load_pdf_tables(path)
            self.assertEqual(len(tables), 1)
            table = tables[0]
            self.assertEqual(
                table.headers, ("Sample", "Concentration (mg/mL)", "Intensity")
            )
            self.assertEqual(len(table.rows), 12)
            self.assertEqual(table.rows[0], ("S1", "1.50", "10.1234"))
            self.assertEqual(table.rows[-1], ("S12", "18.00", "11.4808"))
            self.assertEqual(table.table_id, "supp_layout:p1:t1")
            self.assertIn("Measured fluorescence intensities", table.caption)

    def test_layout_extraction_failure_falls_back_to_plain_text(self) -> None:
        pdf_bytes = _positioned_table_pdf()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "supp_fallback.pdf"
            path.write_bytes(pdf_bytes)
            with mock.patch(
                "litmus.parse.extract_pdf_layout_pages",
                side_effect=ValueError("simulated layout failure"),
            ):
                tables = load_pdf_tables(path)
        self.assertEqual(len(tables), 1)
        self.assertEqual(len(tables[0].rows), 12)
        # Plain text keeps the data rows even though the merged header row is wider.
        self.assertTrue(all(len(row) == 3 for row in tables[0].rows))
        self.assertEqual(tables[0].rows[0], ("S1", "1.50", "10.1234"))


class TestGenericPdfDuplicateGuard(unittest.TestCase):
    def test_generic_pdf_headers_skip_cross_table_but_keep_real_headers(self) -> None:
        vals = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        generic_a = PaperTable(
            table_id="corr:p1:t1",
            source_file="corr.pdf",
            source_sha256="a" * 64,
            headers=("Sample", "col_2"),
            rows=tuple((f"S{i}", f"{v:.2f}") for i, v in enumerate(vals, 1)),
        )
        generic_b = PaperTable(
            table_id="corr:p2:t1",
            source_file="corr.pdf",
            source_sha256="a" * 64,
            headers=("Sample", "col_2"),
            rows=tuple((f"S{i}", f"{v:.2f}") for i, v in enumerate(vals, 1)),
        )
        self.assertEqual(detect_duplicate_blocks((generic_a, generic_b)), [])

        named_a = PaperTable(
            table_id="named:p1:t1",
            source_file="named.pdf",
            source_sha256="b" * 64,
            headers=("Sample", "Intensity"),
            rows=tuple((f"S{i}", f"{v:.2f}") for i, v in enumerate(vals, 1)),
        )
        named_b = PaperTable(
            table_id="named:p2:t1",
            source_file="named.pdf",
            source_sha256="b" * 64,
            headers=("Sample", "Intensity"),
            rows=tuple((f"S{i}", f"{v:.2f}") for i, v in enumerate(vals, 1)),
        )
        hits = detect_duplicate_blocks((named_a, named_b))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)


class TestImageCloneDetection(unittest.TestCase):
    def test_overlapping_window_detects_shifted_clone(self) -> None:
        rng = np.random.default_rng(11)
        arr = rng.integers(0, 256, size=(144, 192), dtype=np.uint8)
        arr[16:80, 48:112] = arr[0:64, 0:64]
        image = build_paper_image(
            image_id="shifted.png",
            source_file="shifted.png",
            source_sha256="e" * 64,
            data=_png_bytes(arr),
        )
        self.assertGreaterEqual(len(image.identical_block_pairs), 2)
        # Stride-16 scan catches the clone shifted off the old 32px grid.
        self.assertIn((0, 0, 48, 16), image.identical_block_pairs)
        findings = detect_image_anomalies((image,))
        block_hits = [f for f in findings if f.code == "IMAGE_BLOCK_DUPLICATE"]
        self.assertEqual(len(block_hits), 1)
        hit = block_hits[0]
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertEqual(hit.proof["scan_stride"], BLOCK_SCAN_STRIDE)
        self.assertFalse(hit.public_eligible)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_cross_image_shared_region_detected_and_verified(self) -> None:
        rng = np.random.default_rng(123)
        a_arr = rng.integers(0, 256, size=(128, 128), dtype=np.uint8)
        b_arr = rng.integers(0, 256, size=(144, 144), dtype=np.uint8)
        b_arr[32:96, 64:128] = a_arr[16:80, 16:80]
        c_arr = rng.integers(0, 256, size=(128, 128), dtype=np.uint8)
        a = build_paper_image(
            image_id="fig_a.png",
            source_file="fig_a.png",
            source_sha256="a" * 64,
            data=_png_bytes(a_arr),
        )
        b = build_paper_image(
            image_id="fig_b.png",
            source_file="fig_b.png",
            source_sha256="b" * 64,
            data=_png_bytes(b_arr),
        )
        c = build_paper_image(
            image_id="fig_c.png",
            source_file="fig_c.png",
            source_sha256="c" * 64,
            data=_png_bytes(c_arr),
        )
        findings = detect_image_anomalies((a, b, c))
        cross_hits = [
            f for f in findings if f.code == "IMAGE_CROSS_BLOCK_DUPLICATE"
        ]
        self.assertEqual(len(cross_hits), 1)
        hit = cross_hits[0]
        self.assertEqual(hit.location, "fig_a.png <-> fig_b.png:blocks")
        self.assertEqual(hit.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hit.public_eligible)
        self.assertGreaterEqual(len(hit.proof["block_pairs"]), CROSS_BLOCK_MIN_PAIRS)
        self.assertEqual(hit.proof["block_size"], 32)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), _paper(), hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_unrelated_noise_images_produce_no_image_clone_findings(self) -> None:
        rng = np.random.default_rng(7)
        images = tuple(
            build_paper_image(
                image_id=f"noise_{idx}.png",
                source_file=f"noise_{idx}.png",
                source_sha256=f"{idx}" * 64,
                data=_png_bytes(rng.integers(0, 256, size=(128, 128), dtype=np.uint8)),
            )
            for idx in range(1, 4)
        )
        self.assertEqual(detect_image_anomalies(images), [])


if __name__ == "__main__":
    unittest.main()
