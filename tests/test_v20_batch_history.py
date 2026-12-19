"""Offline tests for v20: per-job history ledgers in batch runs."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import build_parser
from litmus.history import load_history, summarize_history
from litmus.sweep import run_batch

_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <front>
    <journal-meta><journal-title-group><journal-title>Batch History Journal</journal-title></journal-title-group></journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">10.1038/batch-{n}</article-id>
      <title-group><article-title>Batch History Paper {n}</article-title></title-group>
      <pub-date><year>2026</year></pub-date>
    </article-meta>
  </front>
  <body><p>The ANOVA yielded <italic>F</italic>(1, 20) = -1.5, <italic>p</italic> = 0.23.</p></body>
</article>
"""


def _fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
    if "esearch.fcgi" in url:
        pmcid = "7700001" if "alpha" in url else "7700002"
        return json.dumps({"esearchresult": {"idlist": [pmcid]}}).encode("utf-8")
    if "efetch.fcgi" in url:
        n = "1" if "id=7700001" in url else "2"
        return _JATS.format(n=n).encode("utf-8")
    if "api.crossref.org/works/" in url:
        return json.dumps({"message": {"title": ["Batch History Paper"]}}).encode("utf-8")
    raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())


class TestBatchHistory(unittest.TestCase):
    def test_batch_history_dir_writes_per_job_ledgers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history_dir = root / "history"
            result = run_batch(
                {
                    "jobs": [
                        {"id": "alpha", "query": "alpha job", "limit": 1, "workers": 1},
                        {"id": "beta", "query": "beta job", "limit": 1, "workers": 1},
                    ]
                },
                cache_dir=root / "cache",
                out_dir=root / "out",
                source="ncbi",
                fetcher=_fake_fetch,
                max_citations=0,
                workers=2,
                history_dir=history_dir,
            )
            self.assertEqual(result["jobs_failed"], 0)
            for item in result["jobs"]:
                expected = history_dir / f"{item['job_id']}.litmus_history.jsonl"
                self.assertEqual(item["history_path"], str(expected))
                entries = load_history(expected)
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0]["detector"], "STATCHECK")
                self.assertEqual(entries[0]["code"], "IMPOSSIBLE_VALUE")
                self.assertEqual(entries[0]["tier"], "VERIFIED_ANOMALY")
                self.assertEqual(summarize_history(entries)["unique_findings_count"], 1)

    def test_job_level_history_path_overrides_history_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom = root / "custom" / "job.jsonl"
            result = run_batch(
                {
                    "jobs": [
                        {
                            "id": "alpha",
                            "query": "alpha job",
                            "limit": 1,
                            "workers": 1,
                            "history": str(custom),
                        }
                    ]
                },
                cache_dir=root / "cache",
                out_dir=root / "out",
                source="ncbi",
                fetcher=_fake_fetch,
                max_citations=0,
                workers=1,
                history_dir=root / "history",
            )
            self.assertEqual(result["jobs_failed"], 0)
            self.assertEqual(result["jobs"][0]["history_path"], str(custom))
            self.assertTrue(custom.exists())
            self.assertEqual(len(load_history(custom)), 1)

    def test_invalid_job_history_fails_job_with_guidance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_batch(
                {"jobs": [{"id": "badhist", "query": "alpha job", "history": 123}]},
                cache_dir=root / "cache",
                out_dir=root / "out",
                source="ncbi",
                fetcher=_fake_fetch,
                max_citations=0,
                workers=1,
            )
            self.assertEqual(result["jobs_failed"], 1)
            error = result["jobs"][0]["error"]
            self.assertIn("invalid history", error)
            self.assertIn("Why:", error)
            self.assertIn("Fix:", error)

    def test_cli_batch_exposes_history_dir_flag(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["batch", "jobs.json", "--history-dir", "hist"])
        self.assertEqual(args.history_dir, "hist")


if __name__ == "__main__":
    unittest.main()
