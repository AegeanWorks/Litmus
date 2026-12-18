"""Offline tests for concurrent sweep workers, cache dedupe, batch runs, and CLI flags."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import build_parser, main as cli_main
from litmus.ingest import ContentCache
from litmus.sweep import run_batch, run_sweep

_MINIMAL_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <front>
    <journal-meta><journal-title-group><journal-title>Concurrent Journal</journal-title></journal-title-group></journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">10.1038/conc-{n}</article-id>
      <title-group><article-title>Concurrent Paper {n}</article-title></title-group>
      <pub-date><year>2026</year></pub-date>
    </article-meta>
  </front>
  <body><p>Short text.</p></body>
</article>
"""


class TestConcurrentSweep(unittest.TestCase):
    def test_sweep_workers_run_papers_concurrently_and_preserve_order(self) -> None:
        lock = threading.Lock()
        state = {"active": 0, "max_active": 0}
        overlap = threading.Event()

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if "esearch.fcgi" in url:
                return json.dumps(
                    {"esearchresult": {"idlist": ["9900003", "9900001", "9900002"]}}
                ).encode("utf-8")
            if "efetch.fcgi" in url:
                with lock:
                    state["active"] += 1
                    state["max_active"] = max(state["max_active"], state["active"])
                    if state["active"] >= 2:
                        overlap.set()
                try:
                    overlap.wait(timeout=1.0)
                    for pmcid, n in (("9900001", "1"), ("9900002", "2"), ("9900003", "3")):
                        if f"id={pmcid}" in url:
                            return _MINIMAL_JATS.format(n=n).encode("utf-8")
                    raise AssertionError(f"Unexpected URL: {url}")
                finally:
                    with lock:
                        state["active"] -= 1
            if "api.crossref.org/works/" in url:
                return json.dumps({"message": {"title": ["Concurrent Paper"]}}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            summary = run_sweep(
                "concurrent query",
                limit=3,
                cache_dir=tmp_path / "cache",
                out_dir=tmp_path / "out",
                source="ncbi",
                fetcher=fake_fetch,
                max_citations=0,
                workers=3,
            )
        pmcids = [paper["pmcid"] for paper in summary["papers"]]
        self.assertEqual(pmcids, ["PMC9900003", "PMC9900001", "PMC9900002"])
        self.assertEqual(summary["workers"], 3)
        self.assertEqual(summary["papers_audited"], 3)
        self.assertGreaterEqual(state["max_active"], 2)

    def test_invalid_worker_count_is_usage_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as ctx:
                run_sweep(
                    "query",
                    limit=1,
                    cache_dir=Path(tmp) / "cache",
                    out_dir=Path(tmp) / "out",
                    source="ncbi",
                    workers=0,
                )
        message = str(ctx.exception)
        self.assertIn("Why:", message)
        self.assertIn("Fix:", message)


class TestConcurrentContentCache(unittest.TestCase):
    def test_concurrent_same_url_fetches_once(self) -> None:
        calls = 0
        lock = threading.Lock()

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            nonlocal calls
            with lock:
                calls += 1
            time.sleep(0.08)
            return b'{"value": 42}'

        with tempfile.TemporaryDirectory() as tmp:
            cache = ContentCache(Path(tmp) / "cache", fetcher=fake_fetch)
            url = "https://example.org/shared.json"
            with ThreadPoolExecutor(max_workers=6) as pool:
                responses = list(pool.map(lambda _: cache.fetch(url), range(6)))

        self.assertEqual(calls, 1)
        self.assertEqual(len({item.sha256 for item in responses}), 1)
        self.assertTrue(all(item.body == b'{"value": 42}' for item in responses))
        self.assertEqual(sum(1 for item in responses if not item.from_cache), 1)


class TestBatchRun(unittest.TestCase):
    def test_batch_runs_jobs_concurrently_and_isolates_failures(self) -> None:
        lock = threading.Lock()
        state = {"active": 0, "max_active": 0}
        overlap = threading.Event()

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> bytes:
            if "esearch.fcgi" in url:
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("term", [""])[0]
                if "badjob" in query:
                    raise TimeoutError("simulated upstream timeout")
                pmcid = "8800001" if "alpha" in query else "8800002"
                return json.dumps({"esearchresult": {"idlist": [pmcid]}}).encode("utf-8")
            if "efetch.fcgi" in url:
                with lock:
                    state["active"] += 1
                    state["max_active"] = max(state["max_active"], state["active"])
                    if state["active"] >= 2:
                        overlap.set()
                try:
                    overlap.wait(timeout=1.0)
                    n = "1" if "id=8800001" in url else "2"
                    return _MINIMAL_JATS.format(n=n).encode("utf-8")
                finally:
                    with lock:
                        state["active"] -= 1
            if "api.crossref.org/works/" in url:
                return json.dumps({"message": {"title": ["Concurrent Paper"]}}).encode("utf-8")
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            result = run_batch(
                {
                    "jobs": [
                        {"id": "good-a", "query": "goodjob alpha", "limit": 1},
                        {"id": "bad", "query": "badjob", "limit": 1},
                        {"id": "good-b", "query": "goodjob beta", "limit": 1},
                    ]
                },
                cache_dir=tmp_path / "cache",
                out_dir=tmp_path / "out",
                workers=3,
                source="ncbi",
                max_citations=0,
                fetcher=fake_fetch,
            )
            self.assertEqual(result["jobs_total"], 3)
            self.assertEqual(result["jobs_ok"], 2)
            self.assertEqual(result["jobs_failed"], 1)
            self.assertEqual(
                [job["job_id"] for job in result["jobs"]],
                ["good-a", "bad", "good-b"],
            )
            self.assertEqual(result["jobs"][0]["status"], "ok")
            self.assertEqual(result["jobs"][1]["status"], "failed")
            self.assertIn("TimeoutError", result["jobs"][1]["error"])
            self.assertEqual(result["jobs"][2]["status"], "ok")
            self.assertGreaterEqual(state["max_active"], 2)
            for ok_index in (0, 2):
                job_out = Path(result["jobs"][ok_index]["out_dir"])
                self.assertTrue(job_out.exists())
                self.assertEqual(result["jobs"][ok_index]["summary"]["papers_audited"], 1)

    def test_invalid_batch_jobs_raise_usage_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as missing:
                run_batch(
                    {"jobs": [{"id": "nq"}]},
                    cache_dir=Path(tmp) / "cache",
                    out_dir=Path(tmp) / "out",
                )
            self.assertIn("Why:", str(missing.exception))
            with self.assertRaises(ValueError) as duplicate:
                run_batch(
                    {"jobs": [{"id": "x", "query": "q1"}, {"id": "x", "query": "q2"}]},
                    cache_dir=Path(tmp) / "cache",
                    out_dir=Path(tmp) / "out",
                )
            self.assertIn("Duplicate batch job id", str(duplicate.exception))
            with self.assertRaises(ValueError) as empty:
                run_batch({"jobs": []}, cache_dir=Path(tmp) / "cache", out_dir=Path(tmp) / "out")
            self.assertIn("no jobs list", str(empty.exception))


class TestConcurrencyCli(unittest.TestCase):
    def test_sweep_default_workers_and_override(self) -> None:
        parser = build_parser()
        self.assertEqual(parser.parse_args(["sweep"]).workers, 4)
        self.assertEqual(parser.parse_args(["sweep", "--workers", "8"]).workers, 8)
        batch_args = parser.parse_args(["batch", "jobs.json", "--workers", "3"])
        self.assertEqual(batch_args.workers, 3)
        self.assertEqual(batch_args.manifest, "jobs.json")

    def test_batch_cli_reports_manifest_errors_with_why_and_fix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            err = io.StringIO()
            with redirect_stderr(err):
                rc = cli_main(["batch", str(missing)])
            self.assertEqual(rc, 2)
            self.assertIn("Why:", err.getvalue())
            self.assertIn("Fix:", err.getvalue())

            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not-json", encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                rc = cli_main(["batch", str(bad_json)])
            self.assertEqual(rc, 2)
            self.assertIn("invalid JSON", err.getvalue())

            bad_manifest = Path(tmp) / "bad_manifest.json"
            bad_manifest.write_text(
                json.dumps({"jobs": [{"id": "no-query"}]}), encoding="utf-8"
            )
            err = io.StringIO()
            with redirect_stderr(err):
                rc = cli_main(["batch", str(bad_manifest)])
            self.assertEqual(rc, 2)
            self.assertIn("Why:", err.getvalue())
            self.assertIn("Fix:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
