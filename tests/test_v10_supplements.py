"""Offline tests for v10: PDF supplement parsing, ZIP images, and cross-sheet duplicate alerts."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import detect_duplicate_blocks, detect_image_anomalies
from litmus.detectors.prng import _generate_stream
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.ingest import (
    ContentCache,
    direct_suppl_url,
    extract_suppl_zip_bundle,
    fetch_direct_suppl_images,
)
from litmus.jats import extract_stat_claims_from_text
from litmus.models import ConfidenceTier, PaperDocument, PaperTable
from litmus.parse import extract_pdf_pages, load_pdf_tables, load_tables_from_path
from litmus.sweep import audit_paper_from_epmc_record


def _make_pdf(pages_lines: list[list[str]]) -> bytes:
    """Build a minimal valid PDF with Helvetica text lines on each page."""
    objs: list[str] = []
    page_obj_nums: list[int] = []
    font_obj_num = 3 + 2 * len(pages_lines)
    catalog = 1
    pages_root = 2
    objs.append("<< /Type /Catalog /Pages 2 0 R >>")
    objs.append("<< /Type /Pages /Kids [] /Count 0 >>")
    for page_lines in pages_lines:
        escaped = [
            line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            for line in page_lines
        ]
        ops = ["BT", "/F1 12 Tf", "72 720 Td"]
        for idx, line in enumerate(escaped):
            if idx:
                ops.append("0 -14 Td")
            ops.append(f"({line}) Tj")
        ops.append("ET")
        content = "\n".join(ops)
        page_obj_num = len(objs) + 1
        content_obj_num = page_obj_num + 1
        page_obj_nums.append(page_obj_num)
        objs.append(
            f"<< /Type /Page /Parent {pages_root} 0 R /MediaBox [0 0 612 792] "
            f"/Contents {content_obj_num} 0 R "
            f"/Resources << /Font << /F1 {font_obj_num} 0 R >> >> >>"
        )
        objs.append(
            f"<< /Length {len(content.encode('latin-1'))} >>\nstream\n{content}\nendstream"
        )
    objs.append(
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    kids = " ".join(f"{num} 0 R" for num in page_obj_nums)
    objs[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_obj_nums)} >>"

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
        f"trailer\n<< /Size {len(objs) + 1} /Root {catalog} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode("latin-1")
    return bytes(out)


def _png_bytes(image, fmt: str = "PNG") -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()


def _gradient_image(width: int = 64, height: int = 64):
    from PIL import Image

    img = Image.new("RGB", (width, height))
    pixels = img.load()
    for y in range(height):
        for x in range(width):
            pixels[x, y] = ((x * 7 + y * 3) % 256, (x * 5 + y * 11) % 256, (x * 13 + y * 17) % 256)
    return img


def _jats_with_href(href: str, doi: str = "10.1371/journal.pone.0364526") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0" xmlns:xlink="http://www.w3.org/1999/xlink">
  <front>
    <journal-meta><journal-title-group><journal-title>PLOS One</journal-title></journal-title-group></journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">{doi}</article-id>
      <title-group><article-title>Supplement PDF Study</article-title></title-group>
      <pub-date><year>2026</year></pub-date>
    </article-meta>
  </front>
  <body>
    <sec id="s1"><title>Results</title>
      <p>All measurements are provided in the supplementary PDF.</p>
      <supplementary-material id="sup1" xlink:href="{href}"/>
    </sec>
  </body>
</article>
"""


def _prng_csv_table_lines(count: int = 20) -> list[str]:
    raw = np.random.default_rng(42).random(count)
    lines = ["Sample  Intensity"]
    for idx, value in enumerate(raw.tolist(), start=1):
        lines.append(f"S{idx}  {10.0 + 25.0 * float(value):.4f}")
    return lines


class TestPdfSupplementParsing(unittest.TestCase):
    def test_extract_pdf_pages_and_numeric_tables(self) -> None:
        lines = ["Table S1: Measured fluorescence intensities"] + _prng_csv_table_lines(20)
        pdf = _make_pdf([lines])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "supp_s1.pdf"
            path.write_bytes(pdf)
            pages = extract_pdf_pages(path)
            self.assertEqual(len(pages), 1)
            self.assertIn("Measured fluorescence intensities", pages[0])
            tables = load_pdf_tables(path, pages=pages)
            self.assertEqual(len(tables), 1)
            table = tables[0]
            self.assertEqual(table.table_id, "supp_s1:p1:t1")
            self.assertEqual(table.headers, ("Sample", "Intensity"))
            self.assertEqual(len(table.rows), 20)
            self.assertIn("Measured fluorescence intensities", table.caption)
            # load_tables_from_path dispatches .pdf
            via_dispatch = load_tables_from_path(path)
            self.assertEqual(len(via_dispatch), 1)
            self.assertEqual(len(via_dispatch[0].rows), 20)

    def test_pdf_numeric_tables_are_scanned_for_prng(self) -> None:
        lines = ["Table S2: Measured signal"] + _prng_csv_table_lines(20)
        pdf = _make_pdf([lines])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "supp_s2.pdf"
            path.write_bytes(pdf)
            tables = load_tables_from_path(path)
        from litmus.detectors import detect_prng_in_table

        hits = detect_prng_in_table(tables[0], seeds=(42,))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "PRNG_STREAM_MATCH")
        self.assertEqual(hits[0].proof["seed"], 42)
        self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)
        self.assertTrue(hits[0].location.endswith(":Intensity"))

    def test_pdf_text_claims_extract_statcheck_and_grim(self) -> None:
        text = (
            "Results: t(8) = 4.92, p = 0.50 for the primary outcome.\n"
            "VAS score was 2.51 +/- 1.52 (n = 21) after treatment.\n"
        )
        claims = extract_stat_claims_from_text(text, location_prefix="PDF supp.pdf:p1:")
        stats = [c for c in claims if c["kind"] == "stat"]
        means = [c for c in claims if c["kind"] == "mean_sd"]
        self.assertEqual(len(stats), 1)
        self.assertEqual(stats[0]["stat_type"], "t")
        self.assertTrue(stats[0]["location"].startswith("PDF supp.pdf:p1:Text:t(8)#1"))
        self.assertEqual(len(means), 1)
        self.assertEqual(means[0]["mean_raw"], "2.51")
        self.assertEqual(means[0]["sd_raw"], "1.52")
        self.assertEqual(means[0]["n"], 21)
        self.assertIn("VAS score", means[0]["snippet"])
        self.assertTrue(means[0]["location"].startswith("PDF supp.pdf:p1:Text:M=2.51(n=21)#1"))

    def test_direct_pdf_supplement_url_and_audit(self) -> None:
        self.assertEqual(
            direct_suppl_url("", "pone.0364526.s001.pdf"),
            "https://journals.plos.org/plosone/article/file?type=supplementary"
            "&id=info:doi/10.1371/journal.pone.0364526.s001",
        )
        self.assertEqual(
            direct_suppl_url(
                "10.1038/s41586-026-00005-x",
                "41586_2026_00005_MOESM2_ESM.pdf",
            ),
            "https://static-content.springer.com/esm/"
            "art%3A10.1038%2Fs41586-026-00005-x/"
            "MediaObjects/41586_2026_00005_MOESM2_ESM.pdf",
        )
        pdf_bytes = _make_pdf(
            [
                [
                    "VAS score was 2.51 +/- 1.52 (n = 21) after treatment.",
                    "t(8) = 4.92, p = 0.50 for the primary outcome.",
                ]
                + _prng_csv_table_lines(20)
            ]
        )
        jats = _jats_with_href("pone.0364526.s001.pdf")

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if "efetch.fcgi" in url:
                return jats.encode("utf-8")
            if "journals.plos.org/plosone/article/file" in url:
                return pdf_bytes
            if "api.crossref.org/works/" in url:
                return json.dumps({"message": {"title": ["Supplement PDF Study"]}}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        record = {
            "doi": "",
            "pmcid": "PMC9900301",
            "title": "",
            "journalTitle": "",
            "pubYear": None,
            "inEPMC": "N",
            "hasSuppl": "N",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = ContentCache(root / "cache", fetcher=fake_fetch)
            result = audit_paper_from_epmc_record(record, cache, root / "out", max_citations=0)
            self.assertEqual(result["status"], "audited")
            self.assertEqual(result["doi"], "10.1371/journal.pone.0364526")
            self.assertGreaterEqual(result["tables_count"], 1)
            self.assertTrue(all(w == "" or "skipped" not in w for w in result["warnings"]))
            verified = [f for f in result["findings"] if f["tier"] == "VERIFIED_ANOMALY"]
            codes = sorted(f["code"] for f in verified)
            self.assertIn("GRIM_IMPOSSIBLE", codes)
            self.assertIn("STATCHECK_P_MISMATCH", codes)
            self.assertIn("PRNG_STREAM_MATCH", codes)
            grim_hit = next(f for f in verified if f["code"] == "GRIM_IMPOSSIBLE")
            self.assertTrue(grim_hit["location"].startswith("PDF pone.0364526.s001.pdf:"))
            self.assertEqual(len(result["packs"]), len(verified))
            for pack in result["packs"]:
                ok, output = verify_evidence_pack(Path(pack))
                self.assertTrue(ok, msg=output)


class TestZipImagesAndBundles(unittest.TestCase):
    def test_epmc_suppl_zip_extracts_images_and_detects_duplicates(self) -> None:
        image_bytes = _png_bytes(_gradient_image(64, 64), "PNG")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("fig_s1.png", image_bytes)
            archive.writestr("fig_s1_duplicate.png", image_bytes)
            archive.writestr("fig_s2.png", _png_bytes(_gradient_image(72, 72), "PNG"))
        zip_bytes = buffer.getvalue()
        jats = _jats_with_href("supp_missing.pdf")

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if "efetch.fcgi" in url:
                return jats.encode("utf-8")
            if "supplementaryFiles?includeInlineImage=n" in url:
                return zip_bytes
            if "api.crossref.org/works/" in url:
                return json.dumps({"message": {"title": ["Supplement PDF Study"]}}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        record = {
            "doi": "",
            "pmcid": "PMC9900302",
            "title": "",
            "journalTitle": "",
            "pubYear": None,
            "inEPMC": "N",
            "hasSuppl": "Y",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = ContentCache(root / "cache", fetcher=fake_fetch)
            result = audit_paper_from_epmc_record(
                record, cache, root / "out", max_citations=0, check_images=True
            )
            self.assertEqual(result["images_count"], 3)
            self.assertTrue(all("skipped" not in w for w in result["warnings"]))
            img_findings = [f for f in result["findings"] if f["detector"] == "IMAGE_FORENSICS"]
            self.assertTrue(any(f["code"] == "IMAGE_IDENTICAL_BYTES" for f in img_findings))
            verified_img = [
                f for f in img_findings if f["tier"] == "VERIFIED_ANOMALY"
            ]
            self.assertTrue(verified_img)
            for pack in result["packs"]:
                ok, output = verify_evidence_pack(Path(pack))
                self.assertTrue(ok, msg=output)

    def test_direct_zip_images_are_extracted_and_images_only_fetch(self) -> None:
        image_bytes = _png_bytes(_gradient_image(64, 64), "PNG")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("panel.png", image_bytes)
            archive.writestr("panel_copy.png", image_bytes)
            archive.writestr("notes.txt", "ignored")
        zip_bytes = buffer.getvalue()
        seen: list[str] = []

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            seen.append(url)
            return zip_bytes

        with tempfile.TemporaryDirectory() as tmp:
            cache = ContentCache(Path(tmp) / "cache", fetcher=fake_fetch)
            images, urls, warnings = fetch_direct_suppl_images(
                cache,
                "",
                ("pone.0364526.s001.zip", "pone.0364526.s002.csv"),
                Path(tmp) / "extract",
            )
        self.assertEqual(warnings, [])
        self.assertEqual(len(urls), 1)
        self.assertIn("10.1371/journal.pone.0364526.s001", urls[0])
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(images), 2)
        findings = detect_image_anomalies(images)
        self.assertTrue(any(f.code == "IMAGE_IDENTICAL_BYTES" for f in findings))

    def test_zip_bundle_extracts_pdf_texts_and_tables(self) -> None:
        pdf_bytes = _make_pdf(
            [
                [
                    "VAS score was 2.51 +/- 1.52 (n = 21) after treatment.",
                ]
                + _prng_csv_table_lines(20)
            ]
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("supp_table.pdf", pdf_bytes)
        with tempfile.TemporaryDirectory() as tmp:
            tables, pdf_texts, images = extract_suppl_zip_bundle(buffer.getvalue(), Path(tmp))
        self.assertEqual(len(tables), 1)
        self.assertEqual(len(pdf_texts), 1)
        self.assertEqual(pdf_texts[0][0], "supp_table.pdf")
        self.assertIn("VAS score", pdf_texts[0][1][0])
        self.assertEqual(images, ())


class TestCrossSheetDuplicates(unittest.TestCase):
    def test_identical_cross_sheet_copies_are_deduplicated(self) -> None:
        vals = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        tables = tuple(
            PaperTable(
                table_id=f"workbook:{sheet}",
                source_file="supp.xlsx",
                source_sha256="a" * 64,
                headers=("24hr",),
                rows=tuple((f"{v:.2f}",) for v in vals),
            )
            for sheet in ("raw", "correlation", "summary")
        )
        hits = detect_duplicate_blocks(tables)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_IDENTICAL")
        self.assertEqual(hits[0].tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(hits[0].public_eligible)


if __name__ == "__main__":
    unittest.main()
