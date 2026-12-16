"""Offline unit and end-to-end tests for JATS parsing and the EPMC sweep engine."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import zipfile
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import build_parser, main as cli_main
from litmus.evidence import verify_evidence_pack
from litmus.ingest import ContentCache, default_http_fetch, search_openalex_oa
from litmus.jats import (
    extract_jats_citations,
    extract_jats_metadata,
    extract_jats_stat_claims,
    extract_jats_tables,
    extract_suppl_hrefs,
)
from litmus.sweep import audit_paper_from_epmc_record, run_sweep

_SAMPLE_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0" xmlns:xlink="http://www.w3.org/1999/xlink">
  <front>
    <article-meta>
      <title-group>
        <article-title>Measured Protein Fluorescence Study</article-title>
      </title-group>
    </article-meta>
  </front>
  <body>
    <sec id="s1">
      <title>Results</title>
      <p>
        Across cohorts, the ANOVA yielded <italic>F</italic>(1, 20) = -1.5, <italic>p</italic> = 0.23.
        Secondary checks reported <italic>t</italic>(28) = 2.05, <italic>p</italic> = 0.050,
        chi2(1) = 3.84, p = 0.050, and r(28) = 0.35, p = 0.060.
      </p>
      <p>
        Baseline score was 3.45 &#x00B1; 0.67 (<italic>n</italic> = 30), while a non-integer
        annotation 2.50 &#x00B1; 0.10 (n = 12.5) should not be treated as an integer sample size.
      </p>
      <table-wrap id="tbl1">
        <label>Table 1</label>
        <caption><title>Summary Cohort Counts</title></caption>
        <table>
          <thead>
            <tr><th>Group</th><th>Count</th><th>Score</th></tr>
          </thead>
          <tbody>
            <tr><td>Control</td><td>30</td><td>4.10</td></tr>
            <tr><td>Treated</td><td>30</td><td>4.20</td></tr>
          </tbody>
        </table>
        <table-wrap-foot><p>Values measured at baseline.</p></table-wrap-foot>
      </table-wrap>
      <supplementary-material id="sup1" xlink:href="supp_s1.csv"/>
      <inline-supplementary-material xlink:href="supp_extra.xlsx"/>
      <media xlink:href="supp_s1.csv"/>
    </sec>
  </body>
  <back>
    <ref-list>
      <ref id="ref1">
        <label>1</label>
        <mixed-citation publication-type="journal">
          <person-group person-group-type="author">
            <name><surname>Wakefield</surname><given-names>AJ</given-names></name>
          </person-group>.
          <article-title>Ileal-lymphoid-nodular hyperplasia</article-title>.
          <source>Lancet</source>.
          <year>1998</year>;351:637-641.
          <pub-id pub-id-type="doi">10.1016/s0140-6736(97)11096-0</pub-id>
        </mixed-citation>
      </ref>
      <ref id="ref2">
        <label>2</label>
        <mixed-citation publication-type="journal">
          <article-title>Valid Reference Study</article-title>.
          <source>Nature</source>.
          <year>2022</year>.
          <pub-id pub-id-type="doi">10.1038/valid-ref-2022</pub-id>
        </mixed-citation>
      </ref>
    </ref-list>
  </back>
</article>
"""


def _make_prng_zip_bytes() -> bytes:
    import numpy as np

    raw = np.random.default_rng(42).random(24)
    csv_lines = ["id,intensity"] + [f"{i},{val:.4f}" for i, val in enumerate(raw)]
    csv_bytes = ("\n".join(csv_lines) + "\n").encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("supp_s1.csv", csv_bytes)
    return buf.getvalue()


class TestJatsAndSweep(unittest.TestCase):
    def test_jats_extractors_namespace_safe(self) -> None:
        xml_bytes = _SAMPLE_JATS.encode("utf-8")

        tables = extract_jats_tables(xml_bytes, "PMC1.xml", "a" * 64)
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].table_id, "Table 1")
        self.assertEqual(tables[0].headers, ("Group", "Count", "Score"))
        self.assertEqual(tables[0].rows, (("Control", "30", "4.10"), ("Treated", "30", "4.20")))
        self.assertIn("Summary Cohort Counts", tables[0].caption)
        self.assertIn("Values measured at baseline", tables[0].surrounding_text)

        citations = extract_jats_citations(xml_bytes)
        self.assertEqual(len(citations), 2)
        self.assertEqual(citations[0].doi, "10.1016/s0140-6736(97)11096-0")
        self.assertEqual(citations[0].title, "Ileal-lymphoid-nodular hyperplasia")
        self.assertEqual(citations[0].year, 1998)
        self.assertEqual(citations[1].doi, "10.1038/valid-ref-2022")

        hrefs = extract_suppl_hrefs(xml_bytes)
        self.assertEqual(hrefs, ("supp_s1.csv", "supp_extra.xlsx"))

        claims = extract_jats_stat_claims(_SAMPLE_JATS)
        stat_claims = [c for c in claims if c["kind"] == "stat"]
        mean_claims = [c for c in claims if c["kind"] == "mean_sd"]
        self.assertEqual({c["stat_type"] for c in stat_claims}, {"f", "t", "chi2", "r"})
        f_claim = next(c for c in stat_claims if c["stat_type"] == "f")
        self.assertEqual(f_claim["stat_raw"], "-1.5")
        self.assertEqual(f_claim["df1"], 1.0)
        self.assertEqual(f_claim["df2"], 20.0)
        self.assertEqual(f_claim["p_raw"], "0.23")
        self.assertEqual(len(mean_claims), 1)
        self.assertEqual(mean_claims[0]["mean_raw"], "3.45")
        self.assertEqual(mean_claims[0]["sd_raw"], "0.67")
        self.assertEqual(mean_claims[0]["n"], 30)

    def test_run_sweep_end_to_end_offline(self) -> None:
        suppl_zip = _make_prng_zip_bytes()
        epmc_search = {
            "resultList": {
                "result": [
                    {
                        "doi": "10.1038/s41586-026-00001-x",
                        "pmcid": "PMC9990001",
                        "title": "Measured Protein Fluorescence Study",
                        "journalTitle": "Nature",
                        "pubYear": "2026",
                        "inEPMC": "Y",
                        "hasSuppl": "Y",
                    },
                    {
                        "doi": "10.1038/already-retracted",
                        "pmcid": "PMC9990002",
                        "title": "Previously Retracted Paper",
                        "journalTitle": "Nature",
                        "pubYear": "2024",
                        "inEPMC": "Y",
                        "hasSuppl": "N",
                    },
                ]
            }
        }
        crossref_responses = {
            "10.1038%2Fs41586-026-00001-x": {
                "message": {"title": ["Measured Protein Fluorescence Study"]}
            },
            "10.1038%2Falready-retracted": {
                "message": {
                    "title": ["Previously Retracted Paper"],
                    "updated-by": [
                        {
                            "DOI": "10.1038/retraction-notice-1",
                            "type": "retraction",
                            "source": "retraction-watch",
                            "updated": {"date-parts": [[2025, 1, 15]]},
                        }
                    ],
                }
            },
            "10.1016%2Fs0140-6736%2897%2911096-0": {
                "message": {
                    "title": ["Ileal-lymphoid-nodular hyperplasia"],
                    "updated-by": [
                        {
                            "DOI": "10.1016/s0140-6736(10)60175-4",
                            "type": "retraction",
                            "source": "retraction-watch",
                            "updated": {"date-parts": [[2010, 2, 6]]},
                        }
                    ],
                }
            },
            "10.1038%2Fvalid-ref-2022": {
                "message": {"title": ["Valid Reference Study"]}
            },
        }

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            self.assertGreater(timeout, 0)
            if "europepmc/webservices/rest/search" in url:
                return json.dumps(epmc_search).encode("utf-8")
            if url.endswith("/PMC9990001/fullTextXML"):
                return _SAMPLE_JATS.encode("utf-8")
            if "/PMC9990001/supplementaryFiles" in url:
                return suppl_zip
            if url.endswith("/PMC9990002/fullTextXML"):
                raise AssertionError("Already retracted paper must not fetch fullTextXML")
            if "api.crossref.org/works/" in url:
                for key, payload in crossref_responses.items():
                    if f"/works/{key}" in url:
                        return json.dumps(payload).encode("utf-8")
            if "api.openalex.org/works/" in url:
                return json.dumps({"is_retracted": False}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache_dir = tmp_path / "cache"
            out_dir = tmp_path / "out"

            summary = run_sweep(
                "protein fluorescence",
                limit=5,
                cache_dir=cache_dir,
                out_dir=out_dir,
                render_card=True,
                fetcher=fake_fetch,
            )
            # Must be cleanly JSON-serializable
            encoded = json.dumps(summary)
            self.assertIn("PMC9990001", encoded)

            self.assertEqual(summary["papers_queried"], 2)
            self.assertEqual(summary["papers_audited"], 1)
            self.assertEqual(summary["papers_already_retracted"], 1)
            self.assertEqual(summary["verified_findings_count"], 4)

            codes = {f["code"] for f in summary["verified_findings"]}
            self.assertEqual(
                codes,
                {"IMPOSSIBLE_VALUE", "GRIM_IMPOSSIBLE", "RETRACTED_CITED", "PRNG_STREAM_MATCH"},
            )
            self.assertEqual(len(summary["packs"]), 4)

            for pack_str in summary["packs"]:
                pack_path = Path(pack_str)
                self.assertTrue((pack_path / "verdict.json").exists())
                self.assertTrue((pack_path / "thread.md").exists())
                self.assertTrue((pack_path / "thread.status.json").exists())
                self.assertTrue((pack_path / "evidence_card.png").exists())
                ok, output = verify_evidence_pack(pack_path)
                self.assertTrue(ok, msg=output)

            # Re-run 100% offline from populated cache
            def failing_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
                raise AssertionError(f"Network fetch attempted in offline mode: {url}")

            offline_summary = run_sweep(
                "protein fluorescence",
                limit=5,
                cache_dir=cache_dir,
                out_dir=tmp_path / "out_offline",
                offline=True,
                fetcher=failing_fetch,
            )
            self.assertEqual(offline_summary["verified_findings_count"], 4)

    def test_corrupt_or_404_suppl_zip_gracefully_handled(self) -> None:
        def corrupt_suppl_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if url.endswith("/PMC8880001/fullTextXML"):
                return _SAMPLE_JATS.encode("utf-8")
            if "/PMC8880001/supplementaryFiles" in url:
                return b"not-a-valid-zip-archive"
            if "/PMC8880002/fullTextXML" in url:
                return _SAMPLE_JATS.encode("utf-8")
            if "/PMC8880002/supplementaryFiles" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())
            if "api.crossref.org/works/" in url:
                if "s0140-6736" in url:
                    return json.dumps(
                        {
                            "message": {
                                "title": ["Ileal-lymphoid-nodular hyperplasia"],
                                "updated-by": [
                                    {"DOI": "10.1016/ret", "type": "retraction"}
                                ],
                            }
                        }
                    ).encode("utf-8")
                return json.dumps({"message": {"title": ["Study"]}}).encode("utf-8")
            return json.dumps({"is_retracted": False}).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache = ContentCache(tmp_path / "cache", fetcher=corrupt_suppl_fetch)
            for pmcid in ("PMC8880001", "PMC8880002"):
                res = audit_paper_from_epmc_record(
                    {
                        "doi": "10.1038/test-corrupt-suppl",
                        "pmcid": pmcid,
                        "title": "Test Paper",
                        "journalTitle": "Nature",
                        "pubYear": "2026",
                        "inEPMC": "Y",
                        "hasSuppl": "Y",
                    },
                    cache,
                    tmp_path / f"out_{pmcid}",
                )
                self.assertEqual(res["status"], "audited")
                self.assertTrue(any("Supplementary ZIP skipped" in w for w in res["warnings"]))
                # JATS statcheck, GRIM, and citation detectors still ran cleanly
                self.assertEqual(res["verified_count"], 3)

    def test_include_review_and_max_citations(self) -> None:
        xml_review = """<?xml version="1.0" encoding="UTF-8"?>
<article>
  <body>
    <p>Score was 3.46 ± 0.12 (n = 30).</p>
  </body>
  <back>
    <ref-list>
      <ref id="r1">
        <mixed-citation>
          <article-title>Ghost One</article-title>
          <pub-id pub-id-type="doi">10.1000/ghost-1</pub-id>
        </mixed-citation>
      </ref>
      <ref id="r2">
        <mixed-citation>
          <article-title>Ghost Two</article-title>
          <pub-id pub-id-type="doi">10.1000/ghost-2</pub-id>
        </mixed-citation>
      </ref>
    </ref-list>
  </back>
</article>
"""

        def review_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if url.endswith("/PMC7770001/fullTextXML"):
                return xml_review.encode("utf-8")
            if "10.1038%2Freview-paper" in url:
                return json.dumps({"message": {"title": ["Review Paper"]}}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache = ContentCache(tmp_path / "cache", fetcher=review_fetch)
            record = {
                "doi": "10.1038/review-paper",
                "pmcid": "PMC7770001",
                "title": "Review Paper",
                "journalTitle": "Nature",
                "pubYear": "2026",
                "inEPMC": "Y",
                "hasSuppl": "N",
            }
            excluded = audit_paper_from_epmc_record(
                record,
                cache,
                tmp_path / "out_no_review",
                max_citations=1,
                include_review=False,
            )
            self.assertEqual(excluded["review_count"], 2)
            self.assertEqual(excluded["packs"], [])

            included = audit_paper_from_epmc_record(
                record,
                cache,
                tmp_path / "out_with_review",
                max_citations=1,
                include_review=True,
            )
            self.assertEqual(included["review_count"], 2)
            self.assertEqual(len(included["packs"]), 2)

    def test_run_sweep_source_ncbi_offline(self) -> None:
        jats_with_meta = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <front>
    <journal-meta>
      <journal-title-group>
        <journal-title>Journal of Forensic Checks</journal-title>
      </journal-title-group>
    </journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">10.1038/ncbi-meta-2026-1</article-id>
      <title-group>
        <article-title>NCBI Discovered Study</article-title>
      </title-group>
      <pub-date pub-type="epub">
        <year>2026</year>
      </pub-date>
    </article-meta>
  </front>
  <body>
    <p>ANOVA showed <italic>F</italic>(1, 20) = -1.5, <italic>p</italic> = 0.23.</p>
    <p>Score was 3.45 &#x00B1; 0.67 (<italic>n</italic> = 30).</p>
  </body>
  <back>
    <ref-list>
      <ref id="ref1">
        <mixed-citation>
          <article-title>Retracted Ref Title</article-title>
          <year>1998</year>
          <pub-id pub-id-type="doi">10.1016/s0140-6736(97)11096-0</pub-id>
        </mixed-citation>
      </ref>
    </ref-list>
  </back>
</article>
"""
        meta = extract_jats_metadata(jats_with_meta.encode("utf-8"))
        self.assertEqual(meta["doi"], "10.1038/ncbi-meta-2026-1")
        self.assertEqual(meta["title"], "NCBI Discovered Study")
        self.assertEqual(meta["journal"], "Journal of Forensic Checks")
        self.assertEqual(meta["year"], 2026)

        seen_esearch_urls: list[str] = []

        def ncbi_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if "eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi" in url:
                seen_esearch_urls.append(url)
                return json.dumps({"esearchresult": {"idlist": ["9990011"]}}).encode("utf-8")
            if "eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi" in url:
                self.assertIn("db=pmc", url)
                self.assertIn("id=9990011", url)
                self.assertIn("retmode=xml", url)
                return jats_with_meta.encode("utf-8")
            if "api.crossref.org/works/10.1038%2Fncbi-meta-2026-1" in url:
                return json.dumps({"message": {"title": ["NCBI Discovered Study"]}}).encode("utf-8")
            if "api.crossref.org/works/10.1016%2Fs0140-6736%2897%2911096-0" in url:
                return json.dumps(
                    {
                        "message": {
                            "title": ["Retracted Ref Title"],
                            "updated-by": [{"DOI": "10.1016/ret", "type": "retraction"}],
                        }
                    }
                ).encode("utf-8")
            if "api.openalex.org/works/" in url:
                return json.dumps({"is_retracted": False}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            summary = run_sweep(
                '(HAS_SUPPL:"Y" AND HAS_FT:"Y" AND SRC:PMC AND PUB_YEAR:[2025 TO 2026])',
                limit=3,
                cache_dir=tmp_path / "cache",
                out_dir=tmp_path / "out",
                source="ncbi",
                fetcher=ncbi_fetch,
            )
            self.assertEqual(summary["source"], "ncbi")
            self.assertEqual(summary["papers_queried"], 1)
            self.assertEqual(summary["papers_audited"], 1)
            self.assertEqual(summary["verified_findings_count"], 3)
            paper = summary["papers"][0]
            self.assertEqual(paper["pmcid"], "PMC9990011")
            self.assertEqual(paper["doi"], "10.1038/ncbi-meta-2026-1")
            self.assertEqual(paper["title"], "NCBI Discovered Study")

            parsed_qs = urllib.parse.parse_qs(urllib.parse.urlparse(seen_esearch_urls[0]).query)
            self.assertEqual(parsed_qs["term"], ["open access[filter] AND 2025:2026[pdat]"])

            for pack_str in summary["packs"]:
                pack_path = Path(pack_str)
                verdict = json.loads((pack_path / "verdict.json").read_text(encoding="utf-8"))
                self.assertEqual(verdict["paper"]["journal"], "Journal of Forensic Checks")
                self.assertEqual(verdict["paper"]["year"], 2026)
                ok, output = verify_evidence_pack(pack_path)
                self.assertTrue(ok, msg=output)

            # Custom non-EPMC query is forwarded directly to NCBI esearch
            run_sweep(
                "fluorescence assay",
                limit=1,
                cache_dir=tmp_path / "cache2",
                out_dir=tmp_path / "out2",
                source="ncbi",
                fetcher=ncbi_fetch,
            )
            parsed_custom = urllib.parse.parse_qs(urllib.parse.urlparse(seen_esearch_urls[-1]).query)
            self.assertEqual(parsed_custom["term"], ["fluorescence assay"])

    def test_run_sweep_source_openalex_offline(self) -> None:
        oa_payload = {
            "results": [
                {
                    "doi": "https://doi.org/10.1038/oa-paper-1",
                    "title": "OpenAlex OA Study With PMC",
                    "publication_year": 2026,
                    "ids": {"pmcid": "https://pmc.ncbi.nlm.nih.gov/articles/PMC9990022/"},
                    "primary_location": {"source": {"display_name": "Open Journal"}},
                },
                {
                    "doi": "https://doi.org/10.1038/oa-paper-2",
                    "title": "OpenAlex OA Study DOI Only",
                    "publication_year": 2026,
                    "ids": {},
                    "primary_location": {"source": {"display_name": "DOI Journal"}},
                },
                {
                    "doi": None,
                    "title": "Missing Identifiers",
                    "publication_year": 2026,
                    "ids": {},
                    "primary_location": None,
                },
            ]
        }
        seen_oa_urls: list[str] = []

        def oa_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if "api.openalex.org/works?" in url:
                seen_oa_urls.append(url)
                return json.dumps(oa_payload).encode("utf-8")
            if "eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi" in url:
                self.assertIn("id=9990022", url)
                return _SAMPLE_JATS.encode("utf-8")
            if "api.crossref.org/works/10.1016%2Fs0140-6736%2897%2911096-0" in url:
                return json.dumps(
                    {
                        "message": {
                            "title": ["Ileal-lymphoid-nodular hyperplasia"],
                            "updated-by": [{"DOI": "10.1016/ret", "type": "retraction"}],
                        }
                    }
                ).encode("utf-8")
            if "api.crossref.org/works/" in url:
                return json.dumps({"message": {"title": ["Study"]}}).encode("utf-8")
            if "api.openalex.org/works/doi:" in url:
                return json.dumps({"is_retracted": False}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache = ContentCache(tmp_path / "cache_unit", fetcher=oa_fetch)
            norm_records, _ = search_openalex_oa(cache, year=2026, per_page=10, search_query="")
            self.assertEqual(len(norm_records), 3)
            self.assertEqual(norm_records[0]["doi"], "10.1038/oa-paper-1")
            self.assertEqual(norm_records[0]["pmcid"], "PMC9990022")
            self.assertEqual(norm_records[0]["journalTitle"], "Open Journal")
            self.assertEqual(norm_records[0]["pubYear"], "2026")
            self.assertNotIn("search=", seen_oa_urls[0])

            summary = run_sweep(
                "protein fluorescence",
                limit=5,
                cache_dir=tmp_path / "cache",
                out_dir=tmp_path / "out",
                source="openalex",
                fetcher=oa_fetch,
            )
            self.assertEqual(summary["source"], "openalex")
            # Third record had neither doi nor pmcid and must be filtered out
            self.assertEqual(summary["papers_queried"], 2)
            self.assertEqual(summary["papers_audited"], 2)
            self.assertEqual(summary["verified_findings_count"], 3)
            self.assertIn("search=protein+fluorescence", seen_oa_urls[-1])

    def test_run_sweep_auto_fallback_on_epmc_timeout_and_503(self) -> None:
        for mode in ("timeout", "503"):
            with self.subTest(mode=mode):
                def fallback_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
                    if "europepmc/webservices/rest/search" in url:
                        if mode == "timeout":
                            raise TimeoutError("EPMC timed out")
                        raise urllib.error.HTTPError(
                            url, 503, "Service Unavailable", hdrs=None, fp=io.BytesIO()
                        )
                    if "eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi" in url:
                        return json.dumps({"esearchresult": {"idlist": ["PMC9990033"]}}).encode(
                            "utf-8"
                        )
                    if "eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi" in url:
                        self.assertIn("id=9990033", url)
                        return _SAMPLE_JATS.encode("utf-8")
                    if "api.crossref.org/works/10.1016%2Fs0140-6736%2897%2911096-0" in url:
                        return json.dumps(
                            {
                                "message": {
                                    "title": ["Ileal-lymphoid-nodular hyperplasia"],
                                    "updated-by": [{"DOI": "10.1016/ret", "type": "retraction"}],
                                }
                            }
                        ).encode("utf-8")
                    if "api.crossref.org/works/" in url:
                        return json.dumps({"message": {"title": ["Study"]}}).encode("utf-8")
                    if "api.openalex.org/works/doi:" in url:
                        return json.dumps({"is_retracted": False}).encode("utf-8")
                    raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

                with tempfile.TemporaryDirectory() as tmp:
                    tmp_path = Path(tmp)
                    summary = run_sweep(
                        "protein fluorescence",
                        limit=3,
                        cache_dir=tmp_path / "cache",
                        out_dir=tmp_path / "out",
                        source="auto",
                        fetcher=fallback_fetch,
                    )
                    self.assertEqual(summary["source"], "ncbi")
                    self.assertEqual(summary["papers_queried"], 1)
                    self.assertEqual(summary["verified_findings_count"], 3)

    def test_epmc_fulltext_fallback_to_ncbi_pmc(self) -> None:
        def fulltext_fallback_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if url.endswith("/PMC9990044/fullTextXML"):
                raise TimeoutError("fullTextXML timed out")
            if "eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi" in url:
                self.assertIn("id=9990044", url)
                return _SAMPLE_JATS.encode("utf-8")
            if "api.crossref.org/works/10.1016%2Fs0140-6736%2897%2911096-0" in url:
                return json.dumps(
                    {
                        "message": {
                            "title": ["Ileal-lymphoid-nodular hyperplasia"],
                            "updated-by": [{"DOI": "10.1016/ret", "type": "retraction"}],
                        }
                    }
                ).encode("utf-8")
            if "api.crossref.org/works/" in url:
                return json.dumps({"message": {"title": ["Study"]}}).encode("utf-8")
            if "api.openalex.org/works/doi:" in url:
                return json.dumps({"is_retracted": False}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache = ContentCache(tmp_path / "cache", fetcher=fulltext_fallback_fetch)
            res = audit_paper_from_epmc_record(
                {
                    "doi": "10.1038/epmc-ft-fallback",
                    "pmcid": "PMC9990044",
                    "title": "Fallback Study",
                    "journalTitle": "Nature",
                    "pubYear": "2026",
                    "inEPMC": "Y",
                    "hasSuppl": "N",
                },
                cache,
                tmp_path / "out",
            )
            self.assertEqual(res["status"], "audited")
            self.assertEqual(res["verified_count"], 3)
            self.assertTrue(any("falling back to NCBI PMC" in w for w in res["warnings"]))

    def test_default_http_fetch_retries_transient_timeout_and_urlerror(self) -> None:
        class _FakeResp:
            headers: dict[str, str] = {}

            def __init__(self, body: bytes) -> None:
                self._body = body

            def read(self) -> bytes:
                return self._body

            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

        attempts = 0

        def fake_urlopen(req: object, timeout: float = 0.0) -> _FakeResp:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise TimeoutError("transient timeout")
            if attempts == 2:
                raise urllib.error.URLError("transient dns glitch")
            return _FakeResp(b'{"ok": true}')

        with mock.patch("litmus.ingest.urllib.request.urlopen", side_effect=fake_urlopen):
            with mock.patch("litmus.ingest.time.sleep") as sleep_mock:
                body = default_http_fetch(
                    "https://example.org/data.json",
                    {"User-Agent": "litmus-test"},
                    timeout=5.0,
                    max_retries=2,
                )
        self.assertEqual(body, b'{"ok": true}')
        self.assertEqual(attempts, 3)
        self.assertEqual(sleep_mock.call_count, 2)

    def test_cli_sweep_source_option_and_timeout_error_handling(self) -> None:
        parser = build_parser()
        parsed = parser.parse_args(["sweep", "--source", "openalex", "--limit", "2"])
        self.assertEqual(parsed.source, "openalex")

        stderr_buf = io.StringIO()
        with mock.patch("litmus.sweep.run_sweep", side_effect=TimeoutError("read timed out")):
            with redirect_stderr(stderr_buf):
                rc = cli_main(["sweep", "--source", "ncbi", "--limit", "1"])
        self.assertEqual(rc, 1)
        err_text = stderr_buf.getvalue()
        self.assertIn("Why:", err_text)
        self.assertIn("Fix:", err_text)


if __name__ == "__main__":
    unittest.main()
