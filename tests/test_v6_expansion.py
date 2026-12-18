"""Offline tests for v6 expansion: block-split PRNG, chunked PRNG, full seeds, DOCX, PLOS, discovery cache."""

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

from litmus.detectors import detect_duplicate_blocks, detect_prng_in_table
from litmus.detectors.prng import default_seed_bank, detect_prng_in_series
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.ingest import direct_suppl_url
from litmus.models import ConfidenceTier, PaperDocument
from litmus.parse import load_tables_from_path, load_xlsx_tables, parse_exact_number
from litmus.sweep import run_sweep

_DOCX_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_MINIMAL_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <front>
    <journal-meta><journal-title-group><journal-title>Test Journal</journal-title></journal-title-group></journal-meta>
    <article-meta>
      <title-group><article-title>Minimal Paper {n}</article-title></title-group>
      <pub-date><year>2026</year></pub-date>
    </article-meta>
  </front>
  <body><p>Short text.</p></body>
</article>
"""


def _parsed(values: list[float], decimals: int = 4) -> tuple:
    fmt = f"{{:.{decimals}f}}"
    out = []
    for idx, value in enumerate(values):
        item = parse_exact_number(fmt.format(value), row=idx, col=0, table_id="T1")
        assert item is not None
        out.append(item)
    return tuple(out)


def _docx_cell(text: str) -> str:
    return f"<w:tc><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"


class TestV6Expansion(unittest.TestCase):
    def test_split_block_prng_is_detected(self) -> None:
        import openpyxl

        raw = np.random.default_rng(42).random(24)
        signal = [float(f"{v:.4f}") for v in raw]
        other = [round(10.11 + (i * 0.37) ** 1.07, 4) for i in range(24)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "panel_supp.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Figure S1"
            ws.append(["Panel A", None, None, None, "Panel B"])
            ws.append(["signal", "other", None, "x", "y"])
            for sig, oth, idx in zip(signal, other, range(24)):
                ws.append([sig, oth, None, round(0.11 * idx + 0.07, 4), round(0.29 * idx + 0.13, 4)])
            wb.save(path)
            wb.close()

            tables = load_xlsx_tables(path)
            self.assertEqual(len(tables), 2)
            self.assertTrue(all(not t.multi_block for t in tables))
            hits = []
            for table in tables:
                hits.extend(detect_prng_in_table(table, seeds=(42,)))
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].detector, "PRNG_SEED")
            self.assertEqual(hits[0].proof["seed"], 42)
            self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)
            self.assertIn("Panel A / signal", hits[0].location)

    def test_long_series_chunk_scan_and_offline_verifier(self) -> None:
        stream = np.random.default_rng(42).random(1024)
        noise = [0.5 + i * 0.000137 for i in range(512)]
        values = noise + stream[512:1024].tolist()
        series = _parsed(values)
        hit = detect_prng_in_series(
            series,
            seeds=(42,),
            families=("numpy_pcg64",),
            distributions=("uniform",),
            location="Table 1:long_col",
            table_caption="Table 1: Measured fluorescence intensities.",
            max_values=1536,
        )
        assert hit is not None
        self.assertEqual(hit.proof["seed"], 42)
        self.assertEqual(hit.proof["offset"], 512)
        self.assertEqual(hit.proof["column_offset"], 512)
        self.assertEqual(hit.proof["n"], 512)
        self.assertEqual(hit.tier, ConfidenceTier.VERIFIED_ANOMALY)

        paper = PaperDocument(
            doi="10.1038/s41586-026-77777-x",
            title="Chunked PRNG Verification",
            journal="Nature",
            year=2026,
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), paper, hit)
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_full_seed_bank_reaches_seed_beyond_compact(self) -> None:
        seed = 150
        values = np.random.default_rng(seed).random(24).tolist()
        series = _parsed(values)
        compact_hit = detect_prng_in_series(
            series,
            families=("numpy_pcg64",),
            distributions=("uniform",),
            location="Table 1:c",
        )
        self.assertIsNone(compact_hit)
        full_hit = detect_prng_in_series(
            series,
            seeds=default_seed_bank(compact=False),
            families=("numpy_pcg64",),
            distributions=("uniform",),
            location="Table 1:c",
        )
        assert full_hit is not None
        self.assertEqual(full_hit.proof["seed"], seed)
        self.assertIn(seed, default_seed_bank(compact=False))
        self.assertNotIn(seed, default_seed_bank(compact=True))

    def test_panel_split_by_repeated_header_and_shared_axis_review_only(self) -> None:
        import openpyxl

        shared_tip = [
            -11.0, -10.913, -10.802, -10.641, -10.512,
            -10.377, -10.211, -10.098, -9.94, -9.811,
        ]
        phase = [26.41, -21.81, 14.92, 8.13, -7.44, 19.02, -3.31, 11.77, -15.62, 4.05]
        amp = [150.67, 205.16, 98.44, 171.29, 133.55, 88.91, 142.03, 116.48, 164.72, 127.36]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "panels.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Fig. 5"
            ws.append(["Fig. 5c", None, None, None])
            ws.append(["Level", "Phase", "Level", "Amplitude"])
            for tip, ph, am in zip(shared_tip, phase, amp):
                ws.append([tip, ph, tip, am])
            wb.save(path)
            wb.close()

            tables = load_xlsx_tables(path)
            self.assertEqual(len(tables), 2)
            self.assertEqual(
                tables[0].headers, ("Fig. 5c / Level", "Fig. 5c / Phase")
            )
            self.assertEqual(
                tables[1].headers, ("Fig. 5c / Level", "Fig. 5c / Amplitude")
            )
            hits = detect_duplicate_blocks(tables)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
            self.assertFalse(hits[0].public_eligible)

    def test_constant_and_regular_grid_columns_skipped(self) -> None:
        from litmus.models import PaperTable

        vals_a = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        sweep = [10.0 + 0.5 * i for i in range(10)]
        table = PaperTable(
            table_id="T1",
            source_file="t1.csv",
            source_sha256="a" * 64,
            headers=("Sweep", "Sweep copy", "Fixed A", "Fixed B", "Data A", "Data B"),
            rows=tuple(
                (
                    f"{sweep[i]:.1f}",
                    f"{sweep[i]:.1f}",
                    "5.5",
                    "5.5",
                    f"{vals_a[i]:.2f}",
                    f"{vals_a[i]:.2f}",
                )
                for i in range(10)
            ),
        )
        hits = detect_duplicate_blocks((table,))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_IDENTICAL")
        self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)
        self.assertIn("Data A", hits[0].location)

    def test_plos_multi_journal_and_docx_supplements(self) -> None:
        self.assertEqual(
            direct_suppl_url("", "pbio.3001234.s001.xlsx"),
            "https://journals.plos.org/plosbiology/article/file?type=supplementary"
            "&id=info:doi/10.1371/journal.pbio.3001234.s001",
        )
        self.assertEqual(
            direct_suppl_url("", "pgen.1010001.s002.docx"),
            "https://journals.plos.org/plosgenetics/article/file?type=supplementary"
            "&id=info:doi/10.1371/journal.pgen.1010001.s002",
        )
        self.assertIsNone(direct_suppl_url("", "pzzz.1000001.s001.xlsx"))

        vals = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        rows = [
            ("ID", "Control", "Copy"),
            *((str(i), f"{v:.2f}", f"{v:.2f}") for i, v in enumerate(vals, start=1)),
        ]
        tr_xml = "".join(
            "<w:tr>" + "".join(_docx_cell(cell) for cell in row) + "</w:tr>" for row in rows
        )
        doc_xml = (
            f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{_DOCX_NS}">'
            f"<w:body><w:tbl>{tr_xml}</w:tbl></w:body></w:document>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pone.0363560.s001.docx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", doc_xml)
            tables = load_tables_from_path(path)
            self.assertEqual(len(tables), 1)
            self.assertEqual(tables[0].headers, ("ID", "Control", "Copy"))
            self.assertEqual(len(tables[0].rows), 10)
            hits = detect_duplicate_blocks(tables)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].code, "DUP_IDENTICAL")
            self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)

    def test_discovery_window_allows_offline_replay_with_smaller_limit(self) -> None:
        seen_esearch: list[str] = []

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if "esearch.fcgi" in url:
                seen_esearch.append(url)
                return json.dumps(
                    {"esearchresult": {"idlist": ["9990001", "9990002", "9990003"]}}
                ).encode("utf-8")
            if "efetch.fcgi" in url:
                n = "1" if "9990001" in url else "2"
                return _MINIMAL_JATS.format(n=n).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache_dir = tmp_path / "cache"
            first = run_sweep(
                "open access[filter]",
                limit=3,
                cache_dir=cache_dir,
                out_dir=tmp_path / "out1",
                source="ncbi",
                fetcher=fake_fetch,
                max_citations=0,
            )
            self.assertEqual(first["papers_queried"], 3)
            self.assertIn("retmax=200", seen_esearch[0])

            def failing_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
                raise AssertionError(f"Unexpected network fetch in offline replay: {url}")

            replay = run_sweep(
                "open access[filter]",
                limit=1,
                cache_dir=cache_dir,
                out_dir=tmp_path / "out2",
                source="ncbi",
                offline=True,
                fetcher=failing_fetch,
                max_citations=0,
            )
            self.assertEqual(replay["papers_queried"], 1)


if __name__ == "__main__":
    unittest.main()
