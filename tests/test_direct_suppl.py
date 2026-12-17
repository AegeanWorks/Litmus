"""Offline tests for direct PLOS / Springer Nature supplementary-table fetching."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.ingest import ContentCache, direct_suppl_url
from litmus.models import ConfidenceTier
from litmus.sweep import audit_paper_from_epmc_record

_NCBI_SUPPL_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0" xmlns:xlink="http://www.w3.org/1999/xlink">
  <front>
    <journal-meta>
      <journal-title-group><journal-title>PLOS One</journal-title></journal-title-group>
    </journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">10.1371/journal.pone.0363560</article-id>
      <title-group><article-title>Direct Supplement Study</article-title></title-group>
      <pub-date><year>2026</year></pub-date>
    </article-meta>
  </front>
  <body>
    <sec id="s1">
      <title>Results</title>
      <p>Measured values are listed in S1 Data.</p>
      <supplementary-material id="sup1" xlink:href="pone.0363560.s001.csv"/>
    </sec>
  </body>
</article>
"""


def _prng_csv_bytes() -> bytes:
    import numpy as np

    raw = np.random.default_rng(42).random(24)
    lines = ["id,intensity"] + [f"{i},{val:.4f}" for i, val in enumerate(raw)]
    return ("\n".join(lines) + "\n").encode("utf-8")


class TestDirectSupplementFetching(unittest.TestCase):
    def test_direct_suppl_url_maps_plos_and_springer_nature(self) -> None:
        self.assertEqual(
            direct_suppl_url("", "pone.0363560.s001.csv"),
            "https://journals.plos.org/plosone/article/file?type=supplementary"
            "&id=info:doi/10.1371/journal.pone.0363560.s001",
        )
        self.assertEqual(
            direct_suppl_url(
                "10.1038/s41467-026-80231-2",
                "41467_2026_80231_MOESM4_ESM.xlsx",
            ),
            "https://static-content.springer.com/esm/"
            "art%3A10.1038%2Fs41467-026-80231-2/"
            "MediaObjects/41467_2026_80231_MOESM4_ESM.xlsx",
        )
        self.assertIsNone(direct_suppl_url("10.1038/s41467-026-80231-2", "table.pdf"))
        self.assertIsNone(direct_suppl_url("10.1371/journal.pone.0363560", "other.csv"))

    def test_ncbi_stub_audit_fetches_direct_plos_supplement_and_detects_prng(self) -> None:
        seen_urls: list[str] = []
        csv_bytes = _prng_csv_bytes()

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            seen_urls.append(url)
            if "eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi" in url:
                self.assertIn("id=13877116", url)
                return _NCBI_SUPPL_JATS.encode("utf-8")
            if "journals.plos.org/plosone/article/file" in url:
                self.assertIn("id=info:doi/10.1371/journal.pone.0363560.s001", url)
                return csv_bytes
            if "api.crossref.org/works/10.1371%2Fjournal.pone.0363560" in url:
                return json.dumps(
                    {"message": {"title": ["Direct Supplement Study"]}}
                ).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache = ContentCache(tmp_path / "cache", fetcher=fake_fetch)
            # Mirrors an NCBI-discovered stub (inEPMC=N, hasSuppl=N): direct href fetch must run.
            result = audit_paper_from_epmc_record(
                {
                    "doi": "",
                    "pmcid": "PMC13877116",
                    "title": "",
                    "journalTitle": "",
                    "pubYear": None,
                    "inEPMC": "N",
                    "hasSuppl": "N",
                },
                cache,
                tmp_path / "out",
            )
            self.assertEqual(result["status"], "audited")
            self.assertEqual(result["doi"], "10.1371/journal.pone.0363560")
            self.assertGreaterEqual(result["tables_count"], 1)
            self.assertEqual(result["verified_count"], 1)
            self.assertEqual(result["findings"][0]["detector"], "PRNG_SEED")
            self.assertEqual(result["findings"][0]["code"], "PRNG_STREAM_MATCH")
            self.assertEqual(result["findings"][0]["tier"], ConfidenceTier.VERIFIED_ANOMALY.value)
            self.assertTrue(
                any("journals.plos.org/plosone/article/file" in url for url in seen_urls)
            )
            self.assertEqual(len(result["packs"]), 1)


if __name__ == "__main__":
    unittest.main()
