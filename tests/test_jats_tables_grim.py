"""Offline tests for JATS table-cell GRIM/GRIMMER extraction and audit integration.

Covers ``extract_table_grim_triples`` (mean ± SD triples from columns headed by an
explicit integer n, with percentage and range cells skipped) and the
``audit_paper_from_epmc_record`` wiring: table GRIM/GRIMMER impossibilities must
surface as VERIFIED_ANOMALY findings with Evidence Packs, and a retracted cited
DOI in a metascience/retraction-study paper must be capped at NEEDS_HUMAN_REVIEW.

Note on the GRIMMER cell value: the originally planned "3.47 ± 0.05" with n=25 is
itself GRIM-impossible (25 x 3.47 = 86.75 admits no integer item sum), so GRIMMER
is never reached for it; 3.48 (25 x 3.48 = 87) is GRIM-consistent and isolates the
GRIMMER G1 failure. ``test_grim_and_grimmer_gate_for_reported_cell_values`` pins
both facts.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import check_grim, check_grimmer
from litmus.evidence import verify_evidence_pack
from litmus.ingest import ContentCache
from litmus.jats import extract_jats_tables, extract_table_grim_triples
from litmus.models import ConfidenceTier, PaperTable
from litmus.sweep import audit_paper_from_epmc_record

_TABLE_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <front>
    <article-meta>
      <title-group>
        <article-title>Herbal Extract Dose Response Trial</article-title>
      </title-group>
    </article-meta>
  </front>
  <body>
    <sec id="s1">
      <title>Results</title>
      <table-wrap id="tbl1">
        <label>Table 1</label>
        <caption><title>Baseline and outcome scores by arm</title></caption>
        <table>
          <thead>
            <tr><th>Measure</th><th>Control (n = 30)</th><th>Treated (n=25)</th></tr>
          </thead>
          <tbody>
            <tr><td>Mean score</td><td>3.45 &#x00B1; 0.67</td><td>3.48 &#x00B1; 0.05</td></tr>
            <tr><td>Responder share</td><td>45.2% (12.1)</td><td>52.0% (10.5)</td></tr>
            <tr><td>Observed range</td><td>10.0 - 20.0</td><td>12.0 - 24.0</td></tr>
          </tbody>
        </table>
      </table-wrap>
    </sec>
  </body>
</article>
"""

_META_STUDY_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <front>
    <article-meta>
      <title-group>
        <article-title>An investigation into the unreliability of published RCTs</article-title>
      </title-group>
    </article-meta>
  </front>
  <body>
    <sec id="s1">
      <title>Background</title>
      <p>We re-examined the statistical reporting of previously published trial reports.</p>
    </sec>
  </body>
  <back>
    <ref-list>
      <ref id="ref1">
        <label>1</label>
        <mixed-citation publication-type="journal">
          <article-title>Ileal-lymphoid-nodular hyperplasia</article-title>.
          <source>Lancet</source>.
          <year>1998</year>;351:637-641.
          <pub-id pub-id-type="doi">10.1016/s0140-6736(97)11096-0</pub-id>
        </mixed-citation>
      </ref>
    </ref-list>
  </back>
</article>
"""

_RETRACTED_CROSSREF = {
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
}


class TestJatsTableGrimExtraction(unittest.TestCase):
    def test_extracts_mean_sd_triples_from_explicit_n_headers(self) -> None:
        tables = extract_jats_tables(_TABLE_JATS.encode("utf-8"), "PMC6660001.xml", "a" * 64)
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertEqual(table.table_id, "Table 1")
        self.assertEqual(table.headers, ("Measure", "Control (n = 30)", "Treated (n=25)"))
        self.assertEqual(
            table.rows,
            (
                ("Mean score", "3.45 ± 0.67", "3.48 ± 0.05"),
                ("Responder share", "45.2% (12.1)", "52.0% (10.5)"),
                ("Observed range", "10.0 - 20.0", "12.0 - 24.0"),
            ),
        )

        triples = extract_table_grim_triples(table)
        self.assertEqual(
            triples,
            [
                {
                    "mean": "3.45",
                    "sd": "0.67",
                    "n": 30,
                    "location": "Table 1:Control (n = 30):row1",
                },
                {
                    "mean": "3.48",
                    "sd": "0.05",
                    "n": 25,
                    "location": "Table 1:Treated (n=25):row1",
                },
            ],
        )
        # The percentage row ("45.2% (12.1)") and the range row ("10.0 - 20.0")
        # must be skipped: only the first data row may contribute triples.
        self.assertFalse(
            any("row2" in t["location"] or "row3" in t["location"] for t in triples)
        )

    def test_no_triples_without_explicit_integer_n(self) -> None:
        table = PaperTable(
            table_id="Table 2",
            source_file="PMC6660001.xml",
            source_sha256="b" * 64,
            headers=("Cohort", "Follow-up (%)"),
            rows=(("Group A", "3.45 ± 0.67"), ("Group B", "4.10 ± 0.20")),
        )
        # n is never guessed: headers without an explicit integer sample size
        # (and percentage columns) contribute no triples.
        self.assertEqual(extract_table_grim_triples(table), [])

    def test_grim_and_grimmer_gate_for_reported_cell_values(self) -> None:
        # Control cell: 30 x 3.45 = 103.5 admits no integer item sum -> GRIM.
        grim_control = check_grim("3.45", 30, location="loc", n_explicit=True)
        assert grim_control is not None
        self.assertEqual(grim_control.code, "GRIM_IMPOSSIBLE")
        self.assertEqual(grim_control.tier, ConfidenceTier.VERIFIED_ANOMALY)
        self.assertIsNone(
            check_grimmer("3.45", "0.67", 30, location="loc", n_explicit=True)
        )

        # The literal "3.47 ± 0.05" (n=25) is GRIM-impossible too, so GRIMMER is
        # never evaluated for it; that is why the audit table uses 3.48.
        grim_347 = check_grim("3.47", 25, location="loc", n_explicit=True)
        assert grim_347 is not None
        self.assertEqual(grim_347.code, "GRIM_IMPOSSIBLE")
        self.assertIsNone(check_grimmer("3.47", "0.05", 25, location="loc", n_explicit=True))

        # Treated cell: 25 x 3.48 = 87 is GRIM-consistent, isolating the GRIMMER
        # G1 failure for the tiny SD 0.05.
        self.assertIsNone(check_grim("3.48", 25, location="loc", n_explicit=True))
        grimmer_treated = check_grimmer("3.48", "0.05", 25, location="loc", n_explicit=True)
        assert grimmer_treated is not None
        self.assertEqual(grimmer_treated.code, "GRIMMER_G1_INTEGRALITY")
        self.assertEqual(grimmer_treated.tier, ConfidenceTier.VERIFIED_ANOMALY)


class TestAuditTableGrimAndMetascienceCap(unittest.TestCase):
    def test_audit_detects_table_grim_grimmer_as_verified_anomaly(self) -> None:
        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if url.endswith("/PMC6660001/fullTextXML"):
                return _TABLE_JATS.encode("utf-8")
            if "api.crossref.org/works/10.1038%2Ftable-grim-2026" in url:
                return json.dumps(
                    {"message": {"title": ["Herbal Extract Dose Response Trial"]}}
                ).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache = ContentCache(tmp_path / "cache", fetcher=fake_fetch)
            result = audit_paper_from_epmc_record(
                {
                    "doi": "10.1038/table-grim-2026",
                    "pmcid": "PMC6660001",
                    "title": "Herbal Extract Dose Response Trial",
                    "journalTitle": "Phytotherapy Research",
                    "pubYear": "2026",
                    "inEPMC": "Y",
                    "hasSuppl": "N",
                },
                cache,
                tmp_path / "out",
            )
            self.assertEqual(result["status"], "audited")
            self.assertEqual(result["verified_count"], 2)
            self.assertEqual(result["review_count"], 0)
            codes = {f["code"] for f in result["findings"]}
            self.assertEqual(codes, {"GRIM_IMPOSSIBLE", "GRIMMER_G1_INTEGRALITY"})
            self.assertTrue(
                all(
                    f["tier"] == ConfidenceTier.VERIFIED_ANOMALY.value
                    for f in result["findings"]
                )
            )
            self.assertTrue(all(f["public_eligible"] for f in result["findings"]))

            # Each verified anomaly must produce a complete Evidence Pack whose
            # verdict records the table-derived sample size (n from the header).
            pack_ns: set[int] = set()
            self.assertEqual(len(result["packs"]), 2)
            for pack_str in result["packs"]:
                pack_path = Path(pack_str)
                verdict = json.loads((pack_path / "verdict.json").read_text(encoding="utf-8"))
                self.assertIn(verdict["finding"]["code"], codes)
                self.assertEqual(
                    verdict["finding"]["tier"], ConfidenceTier.VERIFIED_ANOMALY.value
                )
                pack_ns.add(int(verdict["finding"]["proof"]["n"]))
                ok, output = verify_evidence_pack(pack_path)
                self.assertTrue(ok, msg=output)
            self.assertEqual(pack_ns, {30, 25})

    def test_audit_caps_retracted_citation_in_metascience_paper(self) -> None:
        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if url.endswith("/PMC6660002/fullTextXML"):
                return _META_STUDY_JATS.encode("utf-8")
            if "api.crossref.org/works/10.1038%2Fmeta-study-2026" in url:
                return json.dumps(
                    {
                        "message": {
                            "title": [
                                "An investigation into the unreliability of published RCTs"
                            ]
                        }
                    }
                ).encode("utf-8")
            if "api.crossref.org/works/" in url and "s0140-6736" in url:
                return json.dumps(_RETRACTED_CROSSREF).encode("utf-8")
            if "api.openalex.org/works/" in url:
                return json.dumps({"is_retracted": False}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        record = {
            "doi": "10.1038/meta-study-2026",
            "pmcid": "PMC6660002",
            "title": "An investigation into the unreliability of published RCTs",
            "journalTitle": "Research Integrity and Peer Review",
            "pubYear": "2026",
            "inEPMC": "Y",
            "hasSuppl": "N",
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache = ContentCache(tmp_path / "cache", fetcher=fake_fetch)

            capped = audit_paper_from_epmc_record(record, cache, tmp_path / "out_capped")
            self.assertEqual(capped["status"], "audited")
            self.assertEqual(capped["verified_count"], 0)
            self.assertEqual(capped["review_count"], 1)
            self.assertEqual(len(capped["findings"]), 1)
            finding = capped["findings"][0]
            self.assertEqual(finding["code"], "RETRACTED_CITED_IN_META_STUDY")
            self.assertEqual(finding["tier"], ConfidenceTier.NEEDS_HUMAN_REVIEW.value)
            self.assertFalse(finding["public_eligible"])
            # Review-tier findings are not packed unless include_review is set.
            self.assertEqual(capped["packs"], [])

            packed = audit_paper_from_epmc_record(
                record,
                cache,
                tmp_path / "out_packed",
                include_review=True,
            )
            self.assertEqual(packed["verified_count"], 0)
            self.assertEqual(packed["review_count"], 1)
            self.assertEqual(len(packed["packs"]), 1)
            pack_path = Path(packed["packs"][0])
            verdict = json.loads((pack_path / "verdict.json").read_text(encoding="utf-8"))
            self.assertEqual(verdict["finding"]["code"], "RETRACTED_CITED_IN_META_STUDY")
            self.assertEqual(
                verdict["finding"]["tier"], ConfidenceTier.NEEDS_HUMAN_REVIEW.value
            )
            self.assertFalse(verdict["finding"]["public_eligible"])
            self.assertIn("research integrity", verdict["finding"]["proof"]["meta_study_terms"])
            self.assertIn("unreliability", verdict["finding"]["proof"]["meta_study_terms"])
            ok, output = verify_evidence_pack(pack_path)
            self.assertTrue(ok, msg=output)


if __name__ == "__main__":
    unittest.main()
