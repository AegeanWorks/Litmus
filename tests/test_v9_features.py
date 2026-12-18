"""Offline tests for v9: R PRNG, seed ceilings, legacy .xls, image forensics, process/resume/corroboration."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import build_parser
from litmus.detectors import detect_duplicate_blocks, detect_image_anomalies
from litmus.detectors.images import build_paper_image
from litmus.detectors.prng import (
    _generate_stream,
    default_seed_bank,
    detect_prng_in_series,
)
from litmus.evidence import verify_evidence_pack, write_evidence_pack
from litmus.ingest import ContentCache, fetch_direct_suppl_images
from litmus.models import ConfidenceTier, Finding, PaperDocument
from litmus.parse import load_tables_from_path, load_xls_tables, parse_exact_number
from litmus.sweep import (
    _apply_corroboration,
    _corroboration_metadata,
    audit_paper_from_epmc_record,
    run_sweep,
)
from litmus.sweep_state import SweepCheckpoint

_MINIMAL_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <front>
    <journal-meta><journal-title-group><journal-title>Resume Journal</journal-title></journal-title-group></journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">10.1038/s41586-026-9900{n}</article-id>
      <title-group><article-title>Resume Paper {n}</article-title></title-group>
      <pub-date><year>2026</year></pub-date>
    </article-meta>
  </front>
  <body><p>Short text.</p></body>
</article>
"""

_PCG_STREAM = _generate_stream("numpy_pcg64", "uniform", 42, 20)
_PCG_ROWS = "".join(
    f"<tr><td>S{i + 1}</td><td>{10.0 + 25.0 * float(v):.4f}</td></tr>"
    for i, v in enumerate(_PCG_STREAM.tolist())
)


def _grim_table_xml() -> str:
    return """
    <table-wrap id="tbl1"><label>Table 1</label>
      <caption><title>Postoperative VAS scores by time</title></caption>
      <table><thead><tr><th>Time point</th><th>Conventional (N = 21)</th></tr></thead>
      <tbody>
        <tr><td>2 weeks</td><td>1.33 \u00b1 1.20</td></tr>
        <tr><td>2 months</td><td>0.29 \u00b1 0.64</td></tr>
        <tr><td>6 months</td><td>1.57 \u00b1 1.06</td></tr>
        <tr><td>12 months</td><td>2.51 \u00b1 1.52</td></tr>
      </tbody></table>
    </table-wrap>"""


def _prng_table_xml() -> str:
    return f"""
    <table-wrap id="tbl2"><label>Table 2</label>
      <caption><title>Measured fluorescence intensities</title></caption>
      <table><thead><tr><th>Sample</th><th>Intensity</th></tr></thead>
      <tbody>{_PCG_ROWS}</tbody></table>
    </table-wrap>"""


def _jats_document(tables_xml: str, n: str = "3") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <front><article-meta>
    <article-id pub-id-type="doi">10.1038/s41586-026-0000{n}-x</article-id>
    <title-group><article-title>Forensic Fixture {n}</article-title></title-group>
    <pub-date><year>2026</year></pub-date>
  </article-meta></front>
  <body><sec id="s1"><title>Results</title>{tables_xml}</sec></body>
</article>"""


def _audit_xml(xml: str, *, tmp: Path, **kwargs) -> dict:
    def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
        if "efetch.fcgi" in url:
            return xml.encode("utf-8")
        if "api.crossref.org/works/" in url:
            return json.dumps({"message": {"title": ["Forensic Fixture"]}}).encode("utf-8")
        raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

    cache = ContentCache(tmp / "cache", fetcher=fake_fetch)
    record = {
        "doi": "",
        "pmcid": "PMC9900201",
        "title": "",
        "journalTitle": "Test Journal",
        "pubYear": 2026,
        "inEPMC": "N",
        "hasSuppl": "N",
    }
    return audit_paper_from_epmc_record(record, cache, tmp / "out", max_citations=0, **kwargs)


def _parsed(values: list[float], decimals: int = 4) -> tuple:
    fmt = f"{{:.{decimals}f}}"
    out = []
    for idx, value in enumerate(values):
        item = parse_exact_number(fmt.format(value), row=idx, col=0, table_id="T1")
        assert item is not None
        out.append(item)
    return tuple(out)


def _make_fetcher(
    order: list[str],
    *,
    fail_on: str | None = None,
    calls: list[str] | None = None,
    fail_on_efetch: str | None = None,
) -> object:
    def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
        if calls is not None:
            calls.append(url)
        if "esearch.fcgi" in url:
            return json.dumps({"esearchresult": {"idlist": list(order)}}).encode("utf-8")
        if "efetch.fcgi" in url:
            if fail_on_efetch and f"id={fail_on_efetch}" in url:
                raise AssertionError(f"Resumed paper was unexpectedly audited: {url}")
            if fail_on and f"id={fail_on}" in url:
                raise RuntimeError("simulated crash")
            for idx, pid in enumerate(order, start=1):
                if f"id={pid}" in url:
                    return _MINIMAL_JATS.format(n=idx).encode("utf-8")
            raise AssertionError(f"Unexpected efetch URL: {url}")
        if "api.crossref.org/works/" in url:
            return json.dumps({"message": {"title": ["Resume Paper"]}}).encode("utf-8")
        raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

    return fake_fetch


def _png_bytes(image, fmt: str = "PNG") -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()


class TestRPrngAndSeedMax(unittest.TestCase):
    def test_r_mersenne_twister_matches_known_r_outputs(self) -> None:
        uniform = _generate_stream("r_mt19937", "uniform", 42, 3)
        normal = _generate_stream("r_mt19937", "normal", 42, 3)
        self.assertEqual(
            [round(x, 7) for x in uniform.tolist()],
            [0.914806, 0.9370754, 0.2861395],
        )
        self.assertEqual(
            [round(x, 7) for x in normal.tolist()],
            [1.3709584, -0.5646982, 0.3631284],
        )
        # Seed 1 known R runif(3) values.
        seed1 = _generate_stream("r_mt19937", "uniform", 1, 3)
        self.assertEqual(
            [round(x, 7) for x in seed1.tolist()],
            [0.2655087, 0.3721239, 0.5728534],
        )

    def test_r_uniform_and_normal_detection_verify_offline(self) -> None:
        paper = PaperDocument(
            doi="10.1038/s41586-026-00001-x",
            title="R stream test",
            journal="Nature",
            year=2026,
        )
        for distribution, scale in (("uniform", 47.0), ("normal", 10.0)):
            stream = _generate_stream("r_mt19937", distribution, 42, 30)
            series = _parsed([12.5 + scale * float(x) for x in stream.tolist()])
            hit = detect_prng_in_series(
                series,
                seeds=(42,),
                families=("r_mt19937",),
                distributions=(distribution,),
                location=f"Table 1:{distribution}_col",
                table_caption="Measured fluorescence intensities.",
            )
            assert hit is not None
            self.assertEqual(hit.tier, ConfidenceTier.VERIFIED_ANOMALY)
            self.assertEqual(hit.proof["family"], "r_mt19937")
            self.assertEqual(hit.proof["distribution"], distribution)
            with tempfile.TemporaryDirectory() as tmp:
                pack = write_evidence_pack(Path(tmp), paper, hit)
                ok, output = verify_evidence_pack(pack)
                self.assertTrue(ok, msg=f"{distribution}: {output}")
                self.assertIn("VERIFIED:", output)

    def test_default_families_include_r_stream(self) -> None:
        stream = _generate_stream("r_mt19937", "uniform", 42, 24)
        series = _parsed([5.0 + 90.0 * float(x) for x in stream.tolist()])
        hit = detect_prng_in_series(
            series,
            seeds=(42,),
            location="Table 1:r",
            table_caption="Measured fluorescence intensities.",
        )
        assert hit is not None
        self.assertEqual(hit.proof["family"], "r_mt19937")
        self.assertEqual(hit.tier, ConfidenceTier.VERIFIED_ANOMALY)

    def test_seed_max_bank_and_validation(self) -> None:
        bank = default_seed_bank(seed_max=150)
        self.assertIn(0, bank)
        self.assertIn(150, bank)
        self.assertIn(5489, bank)
        self.assertNotIn(151, bank)
        self.assertIn(5489, default_seed_bank(compact=True))
        with self.assertRaises(ValueError) as ctx:
            default_seed_bank(seed_max=-1)
        self.assertIn("Why:", str(ctx.exception))
        self.assertIn("Fix:", str(ctx.exception))

        values = _generate_stream("numpy_pcg64", "uniform", 150, 24).tolist()
        series = _parsed([20.0 + 60.0 * v for v in values])
        hit = detect_prng_in_series(
            series,
            seeds=default_seed_bank(seed_max=150),
            families=("numpy_pcg64",),
            distributions=("uniform",),
            location="Table 1:seed150",
            table_caption="Measured intensities.",
        )
        assert hit is not None
        self.assertEqual(hit.proof["seed"], 150)
        self.assertEqual(hit.tier, ConfidenceTier.VERIFIED_ANOMALY)


class TestLegacyXls(unittest.TestCase):
    def test_text_tsv_with_xls_suffix_falls_back_to_delimited(self) -> None:
        vals = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]
        lines = ["ID\tControl\tCopy"] + [f"{i}\t{v:.2f}\t{v:.2f}" for i, v in enumerate(vals, 1)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fake_supp.xls"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tables = load_tables_from_path(path)
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].headers, ("ID", "Control", "Copy"))
        self.assertEqual(tables[0].rows[0], ("1", "12.34", "12.34"))
        hits = detect_duplicate_blocks(tables)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_IDENTICAL")
        self.assertEqual(hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)

    def test_xlrd_workbook_path_is_parsed(self) -> None:
        import xlrd

        vals = [12.34, 15.67, 18.91, 21.05, 14.22, 19.88, 23.41, 16.79, 20.11, 13.55]

        def text_cell(value: str):
            return type("Cell", (), {"ctype": xlrd.XL_CELL_TEXT, "value": value})()

        def num_cell(value: float):
            return type("Cell", (), {"ctype": xlrd.XL_CELL_NUMBER, "value": value})()

        rows = [[text_cell("ID"), text_cell("Control"), text_cell("Copy")]]
        for idx, value in enumerate(vals, start=1):
            rows.append([num_cell(float(idx)), num_cell(value), num_cell(value)])

        class FakeSheet:
            def __init__(self, sheet_rows):
                self._rows = sheet_rows
                self.nrows = len(sheet_rows)
                self.ncols = len(sheet_rows[0])

            def cell(self, r, c):
                return self._rows[r][c]

        class FakeWorkbook:
            def __init__(self, sheets):
                self._sheets = sheets

            def sheet_names(self):
                return list(self._sheets)

            def sheet_by_name(self, name):
                return self._sheets[name]

            def release_resources(self):
                self._sheets = {}

        workbook = FakeWorkbook({"Data": FakeSheet(rows)})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "realish.xls"
            path.write_bytes(b"\xd0\xcf\x11\xe0fake")
            with mock.patch.object(xlrd, "open_workbook", return_value=workbook):
                tables = load_xls_tables(path)
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].table_id, "realish:Data")
        self.assertEqual(tables[0].headers, ("ID", "Control", "Copy"))
        self.assertEqual(tables[0].rows[0], ("1", "12.34", "12.34"))
        hits = detect_duplicate_blocks(tables)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].code, "DUP_IDENTICAL")


class TestImageForensics(unittest.TestCase):
    @staticmethod
    def _gradient_image(width: int = 64, height: int = 64):
        from PIL import Image

        img = Image.new("RGB", (width, height))
        pixels = img.load()
        for y in range(height):
            for x in range(width):
                pixels[x, y] = ((x * 7 + y * 3) % 256, (x * 5 + y * 11) % 256, (x * 13 + y * 17) % 256)
        return img

    def test_identical_bytes_pixels_and_near_duplicate(self) -> None:
        img = self._gradient_image()
        data_png = _png_bytes(img, "PNG")
        data_bmp = _png_bytes(img, "BMP")
        near = img.copy()
        near.putpixel((10, 10), (0, 0, 0))
        data_near = _png_bytes(near, "PNG")

        a = build_paper_image(image_id="fig1.png", source_file="fig1.png", source_sha256="a" * 64, data=data_png)
        b = build_paper_image(image_id="fig1_copy.png", source_file="fig1_copy.png", source_sha256="a" * 64, data=data_png)
        c = build_paper_image(image_id="fig1.bmp", source_file="fig1.bmp", source_sha256="b" * 64, data=data_bmp)
        d = build_paper_image(image_id="fig1_near.png", source_file="fig1_near.png", source_sha256="c" * 64, data=data_near)
        findings = detect_image_anomalies((a, b, c, d))
        codes = {f.code for f in findings}
        self.assertIn("IMAGE_IDENTICAL_BYTES", codes)
        self.assertIn("IMAGE_IDENTICAL_PIXELS", codes)
        near_hits = [f for f in findings if f.code == "IMAGE_NEAR_DUPLICATE"]
        self.assertTrue(near_hits)
        self.assertTrue(all(f.tier == ConfidenceTier.NEEDS_HUMAN_REVIEW for f in near_hits))
        byte_hits = [f for f in findings if f.code == "IMAGE_IDENTICAL_BYTES"]
        self.assertEqual(len(byte_hits), 1)
        self.assertEqual(byte_hits[0].tier, ConfidenceTier.VERIFIED_ANOMALY)

        paper = PaperDocument(doi="10.1038/s41586-026-00002-x", title="Image test", journal="Nature", year=2026)
        with tempfile.TemporaryDirectory() as tmp:
            verified = [f for f in findings if f.tier == ConfidenceTier.VERIFIED_ANOMALY]
            for idx, finding in enumerate(verified):
                pack = write_evidence_pack(Path(tmp) / str(idx), paper, finding)
                ok, output = verify_evidence_pack(pack)
                self.assertTrue(ok, msg=f"{finding.code}: {output}")
            if near_hits:
                pack = write_evidence_pack(Path(tmp) / "near", paper, near_hits[0])
                ok, output = verify_evidence_pack(pack)
                self.assertTrue(ok, msg=output)

    def test_duplicated_blocks_inside_one_image(self) -> None:
        import random

        from PIL import Image

        img = Image.new("L", (128, 64))
        pixels = img.load()

        def fill(x0: int, y0: int, seed: int) -> None:
            rng = random.Random(seed)
            for dy in range(32):
                for dx in range(32):
                    pixels[x0 + dx, y0 + dy] = rng.randrange(0, 256)

        fill(0, 0, 11)
        fill(32, 0, 11)
        fill(64, 0, 11)
        fill(96, 0, 12)
        fill(0, 32, 13)
        fill(32, 32, 14)
        fill(64, 32, 15)
        fill(96, 32, 16)
        data = _png_bytes(img, "PNG")
        image = build_paper_image(image_id="panel.png", source_file="panel.png", source_sha256="d" * 64, data=data)
        self.assertGreaterEqual(len(image.identical_block_pairs), 2)
        findings = detect_image_anomalies((image,))
        block_hits = [f for f in findings if f.code == "IMAGE_BLOCK_DUPLICATE"]
        self.assertEqual(len(block_hits), 1)
        self.assertEqual(block_hits[0].tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        paper = PaperDocument(doi="10.1038/s41586-026-00002-x", title="Image test", journal="Nature", year=2026)
        with tempfile.TemporaryDirectory() as tmp:
            pack = write_evidence_pack(Path(tmp), paper, block_hits[0])
            ok, output = verify_evidence_pack(pack)
            self.assertTrue(ok, msg=output)

    def test_direct_image_fetch_ignores_non_image_hrefs(self) -> None:
        data = _png_bytes(self._gradient_image(64, 64), "PNG")
        seen: list[str] = []

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            seen.append(url)
            return data

        with tempfile.TemporaryDirectory() as tmp:
            cache = ContentCache(Path(tmp) / "cache", fetcher=fake_fetch)
            images, urls, warnings = fetch_direct_suppl_images(
                cache,
                "",
                ("pone.0364526.s001.png", "pone.0364526.s002.csv"),
                Path(tmp) / "extract",
            )
        self.assertEqual(warnings, [])
        self.assertEqual(len(images), 1)
        self.assertEqual(len(urls), 1)
        self.assertEqual(len(seen), 1)
        self.assertIn("pone.0364526.s001", seen[0])
        self.assertEqual(images[0].image_id, "pone.0364526.s001.png")
        self.assertEqual((images[0].width, images[0].height), (64, 64))


class TestProcessExecutorAndResume(unittest.TestCase):
    def test_process_executor_matches_thread_results(self) -> None:
        order = ["9910002", "9910001"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = run_sweep(
                "process test query",
                limit=2,
                cache_dir=root / "cache",
                out_dir=root / "thread_out",
                source="ncbi",
                fetcher=_make_fetcher(order),
                max_citations=0,
                workers=2,
            )
            second = run_sweep(
                "process test query",
                limit=2,
                cache_dir=root / "cache",
                out_dir=root / "process_out",
                source="ncbi",
                offline=True,
                max_citations=0,
                workers=2,
                executor="process",
            )
        self.assertEqual([p["pmcid"] for p in first["papers"]], ["PMC9910002", "PMC9910001"])
        self.assertEqual([p["pmcid"] for p in second["papers"]], ["PMC9910002", "PMC9910001"])
        self.assertEqual(second["executor"], "process")
        self.assertEqual(second["workers"], 2)
        self.assertEqual(second["papers_audited"], 2)
        self.assertEqual(second["papers_audited"], first["papers_audited"])

    def test_process_executor_rejects_custom_fetcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fetcher = _make_fetcher(["9910001"])
            with self.assertRaises(ValueError) as ctx:
                run_sweep(
                    "process fetcher query",
                    limit=1,
                    cache_dir=root / "cache",
                    out_dir=root / "out",
                    source="ncbi",
                    fetcher=fetcher,
                    max_citations=0,
                    executor="process",
                )
        self.assertIn("Process executor cannot use a custom fetcher", str(ctx.exception))
        self.assertIn("Fix:", str(ctx.exception))

    def test_checkpoint_resume_skips_completed_papers(self) -> None:
        order = ["9910001", "9910002"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state.jsonl"
            with self.assertRaises(RuntimeError):
                run_sweep(
                    "resume query",
                    limit=2,
                    cache_dir=root / "cache1",
                    out_dir=root / "out1",
                    source="ncbi",
                    fetcher=_make_fetcher(order, fail_on="9910002"),
                    max_citations=0,
                    workers=1,
                    state_path=state,
                )
            lines = [ln for ln in state.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 2)
            header = json.loads(lines[0])
            self.assertEqual(header["type"], "header")
            self.assertEqual(header["query"], "resume query")
            first_result = json.loads(lines[1])
            self.assertEqual(first_result["key"], "PMC9910001")
            self.assertEqual(first_result["result"]["pmcid"], "PMC9910001")

            calls: list[str] = []
            second = run_sweep(
                "resume query",
                limit=2,
                cache_dir=root / "cache2",
                out_dir=root / "out2",
                source="ncbi",
                fetcher=_make_fetcher(order, calls=calls, fail_on_efetch="9910001"),
                max_citations=0,
                workers=1,
                resume=True,
                state_path=state,
            )
            self.assertEqual(second["resumed_papers"], 1)
            self.assertEqual([p["pmcid"] for p in second["papers"]], ["PMC9910001", "PMC9910002"])
            self.assertEqual(second["papers_audited"], 2)
            self.assertTrue(any("id=9910002" in url for url in calls))
            self.assertFalse(any("id=9910001" in url for url in calls))

            # Third run: everything completed, offline, failing fetcher must never be called.
            def boom(url: str, headers: dict[str, str], timeout: float) -> bytes:
                raise AssertionError(f"Unexpected network call: {url}")

            third = run_sweep(
                "resume query",
                limit=2,
                cache_dir=root / "cache2",
                out_dir=root / "out2",
                source="ncbi",
                offline=True,
                fetcher=boom,
                max_citations=0,
                workers=1,
                resume=True,
                state_path=state,
            )
            self.assertEqual(third["resumed_papers"], 2)
            self.assertEqual(third["papers_audited"], 2)

    def test_checkpoint_query_mismatch_and_progress_events(self) -> None:
        order = ["9910001"]
        events: list[dict] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state.jsonl"
            summary = run_sweep(
                "progress query",
                limit=1,
                cache_dir=root / "cache",
                out_dir=root / "out",
                source="ncbi",
                fetcher=_make_fetcher(order),
                max_citations=0,
                workers=1,
                state_path=state,
                progress_cb=events.append,
            )
            self.assertEqual(summary["papers_audited"], 1)
            self.assertEqual(events[0]["event"], "sweep_start")
            self.assertEqual(events[0]["total"], 1)
            self.assertEqual(events[1]["event"], "paper_done")
            self.assertEqual(events[1]["pmcid"], "PMC9910001")
            self.assertEqual(events[-1]["event"], "sweep_done")
            self.assertEqual(events[-1]["audited_new"], 1)
            with self.assertRaises(ValueError) as ctx:
                SweepCheckpoint(state, query="different query", source="ncbi", load_existing=True)
        message = str(ctx.exception)
        self.assertIn("different sweep query/source", message)
        self.assertIn("Why:", message)

    def test_cli_exposes_v9_flags(self) -> None:
        parser = build_parser()
        sweep_args = parser.parse_args(
            [
                "sweep",
                "--executor",
                "process",
                "--resume",
                "--state-file",
                "state.jsonl",
                "--progress",
                "--require-corroboration",
                "--seed-max",
                "75",
                "--check-images",
            ]
        )
        self.assertEqual(sweep_args.executor, "process")
        self.assertTrue(sweep_args.resume)
        self.assertEqual(sweep_args.state_file, "state.jsonl")
        self.assertTrue(sweep_args.progress)
        self.assertTrue(sweep_args.require_corroboration)
        self.assertEqual(sweep_args.seed_max, 75)
        self.assertTrue(sweep_args.check_images)
        batch_args = parser.parse_args(["batch", "jobs.json", "--executor", "process", "--resume"])
        self.assertEqual(batch_args.executor, "process")
        self.assertTrue(batch_args.resume)


class TestCorroborationScoring(unittest.TestCase):
    def test_grim_only_paper_metadata_and_require_downgrade(self) -> None:
        xml = _jats_document(_grim_table_xml(), n="4")
        with tempfile.TemporaryDirectory() as tmp:
            result = _audit_xml(xml, tmp=Path(tmp))
            self.assertEqual(result["verified_count"], 1)
            grim_hits = [f for f in result["findings"] if f["code"] == "GRIM_IMPOSSIBLE"]
            self.assertEqual(len(grim_hits), 1)
            self.assertEqual(grim_hits[0]["evidence_class"], "numeric_impossibility")
            self.assertEqual(grim_hits[0]["corroboration_count"], 1)
            self.assertFalse(grim_hits[0]["corroborated"])
            self.assertFalse(result["corroboration"]["corroborated"])

            strict = _audit_xml(xml, tmp=Path(tmp) / "strict", require_corroboration=True)
            self.assertEqual(strict["verified_count"], 0)
            self.assertEqual(strict["review_count"], result["review_count"] + 1)
            strict_grim = [f for f in strict["findings"] if f["code"] == "GRIM_IMPOSSIBLE"]
            self.assertEqual(strict_grim[0]["tier"], "NEEDS_HUMAN_REVIEW")
            self.assertFalse(strict_grim[0]["public_eligible"])
            self.assertEqual(strict["packs"], [])

    def test_grim_plus_prng_is_corroborated_and_survives_require(self) -> None:
        xml = _jats_document(_grim_table_xml() + _prng_table_xml(), n="5")
        with tempfile.TemporaryDirectory() as tmp:
            result = _audit_xml(xml, tmp=Path(tmp))
            self.assertEqual(result["verified_count"], 2)
            classes = sorted(result["corroboration"]["verified_classes"])
            self.assertEqual(classes, ["numeric_impossibility", "synthetic_sequence"])
            self.assertEqual(result["corroboration"]["independent_classes_count"], 2)
            self.assertTrue(result["corroboration"]["corroborated"])
            verified = [f for f in result["findings"] if f["tier"] == "VERIFIED_ANOMALY"]
            for finding in verified:
                self.assertEqual(finding["corroboration_count"], 2)
                self.assertTrue(finding["corroborated"])
                self.assertEqual(
                    finding["supported_classes"],
                    ["numeric_impossibility", "synthetic_sequence"],
                )
            strict = _audit_xml(xml, tmp=Path(tmp) / "strict", require_corroboration=True)
            self.assertEqual(strict["verified_count"], 2)
            self.assertTrue(strict["corroboration"]["corroborated"])

    def test_same_class_findings_do_not_count_as_corroboration(self) -> None:
        findings = [
            Finding(
                detector="GRIM",
                code="GRIM_IMPOSSIBLE",
                tier=ConfidenceTier.VERIFIED_ANOMALY,
                summary="a",
                location="loc1",
                log10_fp=-9.0,
                reported_values=("1",),
                public_eligible=True,
            ),
            Finding(
                detector="GRIMMER",
                code="GRIMMER_G1_IMPOSSIBLE",
                tier=ConfidenceTier.VERIFIED_ANOMALY,
                summary="b",
                location="loc2",
                log10_fp=-9.0,
                reported_values=("1",),
                public_eligible=True,
            ),
        ]
        meta = _corroboration_metadata(findings)
        self.assertTrue(all(m["corroboration_count"] == 1 for m in meta))
        self.assertTrue(all(not m["corroborated"] for m in meta))
        downgraded = _apply_corroboration(findings, require_corroboration=True)
        self.assertTrue(
            all(f.tier == ConfidenceTier.NEEDS_HUMAN_REVIEW for f in downgraded)
        )


if __name__ == "__main__":
    unittest.main()
