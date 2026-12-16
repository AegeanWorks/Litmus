# Codebase Map & Symbol Catalog 🗺️

> **AUTO-GENERATED & VERIFIED BY `aikit update-kb`**
> This document catalogues source modules, types, and exported functions. See Map Coverage for any stack it does not index.

---

## 📊 Codebase Metrics
- **Total Python Modules**: `21`
- **Total Classes**: `14`
- **Total Top-Level Functions**: `61`
- **Total Class Methods**: `23`
- **Total Source Lines**: `2837`

## 🧭 Map Coverage
- **Indexed**: python (`21` module(s))
- **Not indexed by this map**: none (all source languages are indexed)

---

## 📦 Modules & Exported Symbols

### [`demo.py`](demo.py)
> *Headless scripted drive for Litmus: runs deterministic GRIM + PRNG audit and verifies pack.*

**Size**: `50` lines

**Functions:**
- `def _parse_seed(argv)`

---

### [`inventory.py`](inventory.py)
> *Project-owned UI inventory: one `kind|name|locator` line per control.*

**Size**: `8` lines

---

### [`src/litmus/__init__.py`](src/litmus/__init__.py)
> *Litmus: local-first scientific data forensics with reproducible proof bundles.*

**Size**: `3` lines

---

### [`src/litmus/cli.py`](src/litmus/cli.py)
> *Command-line interface for Litmus (lazy imports for fast --help).*

**Size**: `193` lines

**Functions:**
- `def _configure_stdio()`
- `def _cmd_audit_table(args)`
- `def _cmd_verify(args)`
- `def _cmd_thread_approve(args)`
- `def _cmd_check_doi(args)`
- `def build_parser()` - *Build top-level argparse CLI.*
- `def main(argv)` - *CLI entrypoint.*

---

### [`src/litmus/context.py`](src/litmus/context.py)
> *Mandatory text-context guard to exclude disclosed synthetic/simulated data.*

**Size**: `101` lines

**Functions:**
- `def _find_matches(text, patterns)`
- `def assess_table_context(*, table_caption, surrounding_text, paper_text)` - *Classify whether a table is disclosed as synthetic, allocation, toy, or measured.*

---

### [`src/litmus/detectors/__init__.py`](src/litmus/detectors/__init__.py)
> *Deterministic forensic detectors for Litmus.*

**Size**: `16` lines

---

### [`src/litmus/detectors/citations.py`](src/litmus/detectors/citations.py)
> *Citation integrity detector for retracted ('zombie') and unverifiable ('ghost') citations.*

**Size**: `125` lines

**Functions:**
- `def normalize_title(title)` - *NFKD-normalize, strip accents/punctuation, and collapse whitespace.*
- `def title_similarity(left, right)` - *Compute deterministic SequenceMatcher similarity on normalized titles.*
- `def evaluate_citation(citation, *, crossref_payload, openalex_payload, location)` - *Evaluate one bibliography entry against cached Crossref/OpenAlex metadata.*

---

### [`src/litmus/detectors/duplicates.py`](src/litmus/detectors/duplicates.py)
> *Pairwise duplicate / copy-paste numeric block detector across table columns.*

**Size**: `163` lines

**Functions:**
- `def _column_is_nontrivial(col)`
- `def _check_pair(col_a, col_b, *, loc_a, loc_b, total_pairs)`
- `def detect_duplicate_blocks(tables)` - *Compare all numeric columns within and across tables for copy-paste blocks.*

---

### [`src/litmus/detectors/grim.py`](src/litmus/detectors/grim.py)
> *Exact Fraction-arithmetic GRIM and GRIMMER consistency detectors.*

**Size**: `341` lines

**Functions:**
- `def _ceil_fraction(val)`
- `def _floor_fraction(val)`
- `def _grim_candidate_sums(mean_int, decimals, n, granularity)` - *Return (candidate_sums, is_boundary_only) using exact integer inequalities.*
- `def _grim_truncation_sums(mean_int, decimals, n, granularity)` - *Check floor/truncation convention: n*M <= Q*g*k < n*(M+1).*
- `def check_grim(mean_raw, n, *, granularity, location, n_explicit)` - *Run exact GRIM test on a reported mean string and integer sample size n.*
- `def check_grim_percentage(pct_raw, n, *, location, n_explicit)` - *Run exact GRIM test on a reported percentage of integer sample size n.*
- `def _grimmer_sum_feasible(candidate_sum, n, w_lo, w_hi)` - *Evaluate GRIMMER necessary conditions G1-G3 (and exact n=2 square check).*
- `def _sd_w_interval(sd_int, decimals, n)`
- `def check_grimmer(mean_raw, sd_raw, n, *, location, n_explicit)` - *Run exact GRIMMER SD-consistency test with SE and variance rescue checks.*

---

### [`src/litmus/detectors/prng.py`](src/litmus/detectors/prng.py)
> *PRNG / seed forensics detector for undisclosed synthetic data tables.*

**Size**: `292` lines

**Classes:**
- `class PrngMatch` - *Internal representation of a matched PRNG stream window.*

**Functions:**
- `def default_seed_bank(compact)` - *Return deterministic ordered seed bank.*
- `def _generate_stream(family, distribution, seed, length)`
- `def _fit_and_check_window(scaled_target, scale, window, rounding_mode)` - *Fit x ≈ a*s + b via OLS and check exact scaled-grid tolerance.*
- `def _compute_log10_fp(n, k_cells, *, ordering, s_eff_floor)`
- `def detect_prng_in_series(values, *, seeds, stream_length, families, distributions, check_sorted, location, table_caption, surrounding_text, paper_text)` - *Audit a numeric series for exact affine+rounded match to a seeded PRNG stream.*
- `def detect_prng_in_table(table, *, paper_text, seeds, stream_length)` - *Scan all numeric columns of a PaperTable for undisclosed PRNG streams.*

---

### [`src/litmus/detectors/statcheck.py`](src/litmus/detectors/statcheck.py)
> *Rounding-aware p-value / test-statistic recalculation (statcheck) detector.*

**Size**: `156` lines

**Functions:**
- `def _recompute_p_values(stat_type, stat_val, df1, df2, one_tailed_allowed)`
- `def check_test_statistic(stat_type, stat_raw, p_raw, *, df1, df2, p_operator, one_tailed_allowed, location)` - *Check a reported test statistic and p-value for mathematical impossibility or gross mismatch.*

---

### [`src/litmus/evidence.py`](src/litmus/evidence.py)
> *Reproducible Evidence Pack builder and offline verifier.*

**Size**: `192` lines

**Functions:**
- `def compute_finding_id(doi, detector, location, proof)` - *Compute a deterministic 32-hex finding ID.*
- `def _render_reproduce_script(*, finding_id, doi, finding, data_payload, data_sha256)` - *Generate a standalone, stdlib-only offline verification script.*
- `def write_evidence_pack(out_root, paper, finding)` - *Write a complete self-contained Evidence Pack for a single finding.*
- `def verify_evidence_pack(pack_dir, *, timeout)` - *Verify hashes and execute reproduce.py inside an Evidence Pack.*

---

### [`src/litmus/ingest.py`](src/litmus/ingest.py)
> *Zero-key open-access ingestion (Europe PMC, Crossref, OpenAlex) with SHA-256 disk cache.*

**Size**: `198` lines

**Classes:**
- `class CachedResponse` - *Content-addressed HTTP response artifact.*
- `class ContentCache` - *SHA-256 content-addressed cache supporting 100% offline re-runs.*
  - Method `.__init__(cache_dir, *, contact_email, offline, fetcher)`
  - Method `._headers()`
  - Method `._url_index_path(url)`
  - Method `._blob_path(digest)`
  - Method `.fetch(url, *, timeout)` - *Return cached bytes or fetch, verify, and store atomically.*
  - Method `.fetch_json(url, *, timeout)` - *Fetch and decode JSON, returning (parsed_dict, sha256).*

**Functions:**
- `def default_http_fetch(url, headers, timeout)` - *Fetch URL with stdlib urllib, explicit timeout, and gzip support.*
- `def extract_crossref_retractions(crossref_payload)` - *Extract retraction notices from Crossref `updated-by` (Retraction Watch) and `update-to`.*
- `def fetch_crossref_work(cache, doi)` - *Fetch Crossref metadata for a DOI (polite pool via mailto).*
- `def fetch_openalex_work(cache, doi)` - *Fetch OpenAlex singleton work by DOI ($0 keyless endpoint).*
- `def search_europe_pmc(cache, query, *, page_size)` - *Search Europe PMC for open-access papers with supplementary data.*
- `def extract_tables_from_suppl_zip(zip_bytes, extract_dir, *, max_member_bytes)` - *Safely extract tabular supplementary files (.csv, .tsv, .xlsx) from a ZIP archive.*

---

### [`src/litmus/io_utils.py`](src/litmus/io_utils.py)
> *Atomic file I/O, SHA-256 provenance, and canonical JSON helpers.*

**Size**: `89` lines

**Functions:**
- `def sha256_bytes(data)` - *Return lowercase hex SHA-256 digest of bytes.*
- `def sha256_file(path)` - *Stream-hash a file with SHA-256 without loading it all into memory.*
- `def _normalize_json_value(value)` - *Convert exact numeric types into canonical JSON primitives.*
- `def canonical_json_dumps(payload)` - *Serialize payload into deterministic sorted-key canonical JSON.*
- `def write_atomic(path, data)` - *Write bytes durably via temp file + fsync + os.replace with retries.*
- `def write_atomic_text(path, text)` - *Write UTF-8 text atomically.*

---

### [`src/litmus/models.py`](src/litmus/models.py)
> *Core immutable domain models for Litmus forensic audits.*

**Size**: `115` lines

**Classes:**
- `class ConfidenceTier` - *Strict confidence tiering for forensic findings.*
- `class ContextStatus` - *Mandatory text-context classification before tiering PRNG hits.*
- `class ParsedNumber` - *Exact representation of a reported numeric cell.*
  - Property `.scaled_int` - *Exact integer value scaled by 10**decimals.*
- `class PaperTable` - *A structured table extracted from a paper or supplementary dataset.*
- `class CitationRecord` - *A bibliography entry extracted from a paper.*
- `class PaperDocument` - *Full audit input for one peer-reviewed paper.*
- `class ContextAssessment` - *Result of scanning paper and table context for synthetic disclosures.*
- `class Finding` - *A single deterministic forensic finding with proof transcript.*

---

### [`src/litmus/parse.py`](src/litmus/parse.py)
> *Exact-decimal numeric parsing and CSV/TSV/XLSX table loaders.*

**Size**: `161` lines

**Functions:**
- `def parse_exact_number(raw, *, row, col, table_id, extraction_confidence)` - *Parse a raw string into an exact Decimal preserving trailing zeros.*
- `def extract_numeric_column(table, col_index, *, extraction_confidence)` - *Extract all valid exact numbers from one column of a PaperTable.*
- `def load_delimited_table(path, *, table_id, caption, surrounding_text)` - *Load a CSV or TSV supplementary file into an immutable PaperTable.*
- `def load_xlsx_tables(path, *, caption, surrounding_text)` - *Load all non-empty worksheets from an Excel .xlsx file.*
- `def load_tables_from_path(path, *, caption, surrounding_text)` - *Dispatch table loading by file extension (.csv, .tsv, .xlsx).*

---

### [`src/litmus/render.py`](src/litmus/render.py)
> *Dark-theme 1200x675 AegeanWorks PNG evidence card renderer (lazy Pillow import).*

**Size**: `134` lines

**Functions:**
- `def _load_font(size, mono)`
- `def render_evidence_card(pack_dir, *, output_path)` - *Render a crisp 1200x675 PNG evidence card from a pack's verdict.json.*

---

### [`src/litmus/xthreads.py`](src/litmus/xthreads.py)
> *@AegeanWorks X thread builder, weighted char counter, tone linter, and approval queue.*

**Size**: `155` lines

**Functions:**
- `def weighted_x_length(text)` - *Compute X weighted character length (URLs = 23, CJK/non-BMP = 2, ASCII = 1).*
- `def lint_thread_posts(posts, *, doi, author_surnames)` - *Return list of blocking editorial/policy violations (empty = pass).*
- `def build_thread_posts(verdict)` - *Build a neutral, deterministic 4-post @AegeanWorks X thread from verdict.json.*
- `def draft_thread_for_pack(pack_dir, *, author_surnames)` - *Generate thread.md and thread.status.json in `draft` state after linting.*
- `def approve_thread(pack_dir, *, reviewer)` - *Transition a drafted thread to `approved` after re-validating lint rules.*

---

### [`tests/test_detectors.py`](tests/test_detectors.py)
> *Unit tests for deterministic forensic detectors (GRIM, GRIMMER, PRNG, duplicates, statcheck).*

**Size**: `122` lines

**Classes:**
- `class TestDetectors`
  - Method `.test_grim_impossible_and_attainable()`
  - Method `.test_grim_percentage_impossible()`
  - Method `.test_grimmer_min_dispersion_and_n1()`
  - Method `.test_prng_detects_undisclosed_seed_42_and_skips_disclosed()`
  - Method `.test_duplicate_block_offset_and_trivial_exclusion()`
  - Method `.test_statcheck_impossible_and_gross_mismatch()`

---

### [`tests/test_parse_and_context.py`](tests/test_parse_and_context.py)
> *Unit tests for exact numeric parsing, table loading, and context guards.*

**Size**: `62` lines

**Classes:**
- `class TestParseAndContext`
  - Method `.test_parse_preserves_trailing_zero_precision()`
  - Method `.test_parse_rejects_non_numeric_and_nan()`
  - Method `.test_load_csv_and_extract_column()`
  - Method `.test_context_guard_excludes_disclosed_simulation()`
  - Method `.test_context_guard_allows_measured_data()`

---

### [`tests/test_pipeline_and_evidence.py`](tests/test_pipeline_and_evidence.py)
> *End-to-end tests for ingestion cache, citations, evidence packs, PNG cards, and X threads.*

**Size**: `161` lines

**Classes:**
- `class TestPipelineAndEvidence`
  - Method `.test_content_cache_roundtrip_and_offline_miss()`
  - Method `.test_crossref_updated_by_retraction_and_ghost_policy()`
  - Method `.test_evidence_pack_reproduce_card_and_xthread_workflow()`
  - Method `.test_tone_linter_blocks_accusations_and_author_names()`
  - Method `.test_cli_audit_table_and_verify_end_to_end()`

---
