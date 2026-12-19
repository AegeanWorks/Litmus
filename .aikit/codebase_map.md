# Codebase Map & Symbol Catalog 🗺️

> **AUTO-GENERATED & VERIFIED BY `aikit update-kb`**
> This document catalogues source modules, types, and exported functions. See Map Coverage for any stack it does not index.
<!-- codebase-map-format: 1 -->

---

## 📊 Codebase Metrics
- **Total Python Modules**: `61`
- **Total Classes**: `78`
- **Total Top-Level Functions**: `292`
- **Total Class Methods**: `218`
- **Total Source Lines**: `17645`

## 🧭 Map Coverage
- **Indexed**: python (`61` module(s))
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

**Size**: `17` lines

---

### [`src/litmus/__init__.py`](src/litmus/__init__.py)
> *Litmus: local-first scientific data forensics with reproducible proof bundles.*

**Size**: `3` lines

---

### [`src/litmus/cli.py`](src/litmus/cli.py)
> *Command-line interface for Litmus (lazy imports for fast --help).*

**Size**: `897` lines

**Functions:**
- `def _configure_stdio()`
- `def _cmd_audit_table(args)`
- `def _cmd_audit_image(args)`
- `def _cmd_history(args)`
- `def _cmd_schedule(args)`
- `def _cmd_thread_export(args)`
- `def _cmd_thread_queue(args)`
- `def _cmd_report(args)`
- `def _cmd_verify_all(args)`
- `def _cmd_verify(args)`
- `def _cmd_thread_approve(args)`
- `def _cmd_check_doi(args)`
- `def _progress_callback(enabled)`
- `def _cmd_sweep(args)`
- `def _cmd_batch(args)`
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

**Size**: `18` lines

---

### [`src/litmus/detectors/citations.py`](src/litmus/detectors/citations.py)
> *Citation integrity detector for retracted ('zombie') and unverifiable ('ghost') citations.*

**Size**: `210` lines

**Functions:**
- `def normalize_title(title)` - *NFKD-normalize, strip accents/punctuation, and collapse whitespace.*
- `def title_similarity(left, right)` - *Compute deterministic SequenceMatcher similarity on normalized titles.*
- `def is_metascience_retraction_context(paper_title, paper_journal, paper_abstract)` - *Classify whether the citing paper itself is a metascience/retraction study.*
- `def evaluate_citation(citation, *, crossref_payload, openalex_payload, location, paper_title, paper_journal, paper_abstract)` - *Evaluate one bibliography entry against cached Crossref/OpenAlex metadata.*

---

### [`src/litmus/detectors/duplicates.py`](src/litmus/detectors/duplicates.py)
> *Pairwise duplicate / copy-paste numeric block detector across table columns.*

**Size**: `355` lines

**Functions:**
- `def _is_index_header(name)`
- `def _is_sequential_index(series)`
- `def _is_constant(series)`
- `def _is_regular_grid(series)` - *Return True for constant-step monotone sweep/axis values (energy, angle, time grids).*
- `def _column_is_nontrivial(col)`
- `def _duplicate_proof(*, pattern, n, k_cells, total_pairs, log10_fp, a_vals, b_vals, extra)`
- `def _check_pair(col_a, col_b, *, loc_a, loc_b, total_pairs, force_review)`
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

### [`src/litmus/detectors/images.py`](src/litmus/detectors/images.py)
> *Conservative duplicate-image and duplicated-block forensics using Pillow.*

**Size**: `1237` lines

**Classes:**
- `class _NccEngine` - *Reusable normalized cross-correlation engine for one search grid.*
  - Method `.__init__(image)`
  - Method `.map(template)`

**Functions:**
- `def _decode_image(data)`
- `def _dhash(gray)`
- `def _dhash_distance(a_hex, b_hex)`
- `def _scan_block_fingerprints(gray)` - *Scan overlapping 32x32 grayscale blocks on a 16px stride and hash distinctive ones.*
- `def _duplicate_block_pairs(fingerprints)` - *Find identical block pairs at non-overlapping positions within one image.*
- `def _build_clone_grid(gray)` - *Downsample grayscale to a bounded grid used for shift-tolerant clone correlation.*
- `def _grid_array(image)`
- `def _ncc_map(image, template)` - *Return normalized cross-correlation of a template over every valid position.*
- `def _select_clone_tiles(grid, limit, *, cells)` - *Pick high-variance tiles spread across spatial cells plus the strongest global tiles.*
- `def _tiled_clone_tiles(grid, limit)` - *Non-overlapping 32px tiling covering the whole grid; guarantees full image coverage.*
- `def _resize_grid_patch(template, width, height)`
- `def _match_clone_tile(search_grid, template, *, source, source_size, engine)` - *Find best template match; optionally exclude positions overlapping the source tile.*
- `def _grid_patch_sha(grid, x, y, width, height)`
- `def _validate_clone_candidate(ncc, mae, margin)`
- `def _orientation_variants(tile)` - *Yield the seven non-identity dihedral orientations of a square tile.*
- `def _within_orientation_clone(image, grid)`
- `def _cross_orientation_clone(a, b, grid_a, grid_b)`
- `def _affine_variants(tile)` - *Yield small-angle rotations of the central crop of a square tile.*
- `def _within_affine_clone(image, grid)`
- `def _cross_affine_clone(a, b, grid_a, grid_b)`
- `def _rects_overlap(ax, ay, aw, ah, bx, by, bw, bh)`
- `def _within_rescaled_clone(image, grid)`
- `def _within_shifted_clone(image, grid)`
- `def _grid_spacing(image, grid)`
- `def _grids_scale_compatible(a, b, grid_a, grid_b)`
- `def _resample_grid_to_spacing(grid, image, spacing_x, spacing_y)`
- `def _cross_shifted_clone(a, b, grid_a, grid_b, *, scale_normalized, spacing_info)`
- `def _cross_block_pairs(a, b)` - *Find identical block fingerprints shared between two different images.*
- `def build_paper_image(*, image_id, source_file, source_sha256, data)` - *Decode image bytes into a deterministic fingerprint record.*
- `def _pair_finding(a, b, *, code, tier, summary, proof, reported, location_suffix)`
- `def detect_image_anomalies(images)` - *Flag byte/pixel-identical, perceptually near-duplicate, and block-duplicated images.*

---

### [`src/litmus/detectors/prng.py`](src/litmus/detectors/prng.py)
> *PRNG / seed forensics detector for undisclosed synthetic data tables.*

**Size**: `619` lines

**Classes:**
- `class PrngMatch` - *Internal representation of a matched PRNG stream window.*

**Functions:**
- `def default_seed_bank(compact, seed_max)` - *Return deterministic ordered seed bank, optionally capped at an explicit seed_max.*
- `def _r_mt_uniform_stream(seed, length)` - *Generate the exact R set.seed(seed) + runif(...) stream (R RNG_Init + MT19937).*
- `def _acklam_inv_norm_numpy(p)` - *Vectorized Acklam inverse normal CDF (matches scalar evaluation bit-for-bit).*
- `def _generate_stream(family, distribution, seed, length)` - *Generate a deterministic float64 PRNG stream for the given family and seed.*
- `def _cached_stream(family, distribution, seed, length)`
- `def _prepare_ordering_target(target_vec, scale)` - *Precompute target array, mean, centered deviations, and sum of squares.*
- `def _check_grid_tolerance(diff, rmode)` - *Return (matches, max_abs_error) for scaled residuals under nearest or floor.*
- `def _refine_minimax_affine(win, target_arr, scale, rmode)` - *Solve 2-variable L-infinity minimax fit when OLS is near-feasible.*
- `def _find_window_matches_vectorized(stream, target_arr, mean_x, dx, ss_x, scale, *, family, distribution, seed, ordering_name, max_offset, max_matches, base_offset)` - *Vectorized sliding-window OLS + Pearson |r| > 0.999 pre-filter + exact grid check.*
- `def _compute_log10_fp(n, k_cells, *, ordering, s_eff_floor)`
- `def _iter_chunks(scaled, *, max_values)` - *Split a long numeric series into overlapping-offset-free chunks for scanning.*
- `def _scan_chunk_matches(scaled, *, base_offset, scale_f, seed_list, families, distributions, check_sorted)`
- `def detect_prng_in_series(values, *, seeds, stream_length, families, distributions, check_sorted, location, table_caption, surrounding_text, paper_text, max_values)` - *Audit a numeric series for exact affine+rounded match to a seeded PRNG stream.*
- `def detect_prng_in_table(table, *, paper_text, seeds, stream_length, max_values)` - *Scan numeric columns of a simple PaperTable for undisclosed PRNG streams.*

---

### [`src/litmus/detectors/statcheck.py`](src/litmus/detectors/statcheck.py)
> *Rounding-aware p-value / test-statistic recalculation (statcheck) detector.*

**Size**: `171` lines

**Functions:**
- `def _recompute_p_values(stat_type, stat_val, df1, df2, one_tailed_allowed)`
- `def check_test_statistic(stat_type, stat_raw, p_raw, *, df1, df2, p_operator, one_tailed_allowed, location)` - *Check a reported test statistic and p-value for mathematical impossibility or gross mismatch.*

---

### [`src/litmus/evidence.py`](src/litmus/evidence.py)
> *Reproducible Evidence Pack builder and offline verifier.*

**Size**: `1246` lines

**Functions:**
- `def compute_finding_id(doi, detector, location, proof)` - *Compute a deterministic 32-hex finding ID.*
- `def _render_reproduce_script(*, finding_id, doi, finding, data_payload, data_sha256)` - *Generate a standalone, stdlib-only offline verification script.*
- `def write_evidence_pack(out_root, paper, finding)` - *Write a complete self-contained Evidence Pack for a single finding.*
- `def discover_evidence_packs(roots)` - *Find evidence-pack directories (those containing verdict.json) under roots.*
- `def verify_evidence_packs(roots, *, timeout)` - *Verify every evidence pack under the given roots and return a summary dict.*
- `def verify_evidence_pack(pack_dir, *, timeout)` - *Verify pack provenance anchors and execute reproduce.py offline.*

---

### [`src/litmus/history.py`](src/litmus/history.py)
> *Append-only audit verdict history ledger and summaries.*

**Size**: `319` lines

**Classes:**
- `class AuditHistory` - *Append-only JSONL ledger of audited findings keyed by finding id.*
  - Method `.__init__(path, *, create)`
  - Method `._ensure_header()`
  - Method `.record_paper(paper, findings, *, packs, recorded_at)` - *Append one finding entry per finding durably; returns rows appended.*
  - Method `.append_entries(serialized)` - *Append pre-serialized finding entries durably (used by audit and sweep recording).*

**Functions:**
- `def _utc_now()`
- `def build_history_entry(*, finding_id, doi, title, journal, year, detector, code, tier, location, summary, pack, recorded_at)` - *Build one finding entry dict with a UTC timestamp.*
- `def load_history(path)` - *Read finding entries from a history ledger, rejecting corrupt mid-file lines.*
- `def resolve_history_paths(paths)` - *Expand files and directories (per-job batch ledgers) into ordered ledger paths.*
- `def load_histories(paths)` - *Load and merge entries from one or more ledgers (files or directories).*
- `def diff_history(entries, baseline)` - *Compare current ledger entries against a baseline ledger by finding id.*
- `def summarize_history(entries, *, tier, sources, baseline)` - *Summarize ledger entries with unique/repeated finding tracking and code counts.*

---

### [`src/litmus/ingest.py`](src/litmus/ingest.py)
> *Zero-key open-access ingestion (Europe PMC, Crossref, OpenAlex) with SHA-256 disk cache.*

**Size**: `670` lines

**Classes:**
- `class CachedResponse` - *Content-addressed HTTP response artifact.*
- `class _HostThrottle` - *Thread-safe per-host request scheduler that spaces concurrent HTTP calls.*
  - Method `.__init__(intervals)`
  - Method `.wait(host)`
- `class ContentCache` - *SHA-256 content-addressed cache supporting concurrent and 100% offline re-runs.*
  - Method `.__init__(cache_dir, *, contact_email, offline, fetcher)`
  - Method `._headers()`
  - Method `._url_index_path(url)`
  - Method `._blob_path(digest)`
  - Method `._read_cached(url)`
  - Method `._acquire_inflight(url)`
  - Method `._release_inflight(url, lock)`
  - Method `.fetch(url, *, timeout)` - *Return cached bytes or fetch once per URL across concurrent threads, storing atomically.*
  - Method `.fetch_json(url, *, timeout)` - *Fetch and decode JSON, returning (parsed_dict, sha256).*

**Functions:**
- `def default_http_fetch(url, headers, timeout, *, max_retries)` - *Fetch URL with stdlib urllib, explicit timeout, gzip support, and retryable error backoff.*
- `def extract_crossref_retractions(crossref_payload)` - *Extract retraction notices from Crossref `updated-by` (Retraction Watch) and `update-to`.*
- `def fetch_crossref_work(cache, doi)` - *Fetch Crossref metadata for a DOI (polite pool via mailto).*
- `def fetch_openalex_work(cache, doi)` - *Fetch OpenAlex singleton work by DOI ($0 keyless endpoint).*
- `def search_europe_pmc(cache, query, *, page_size)` - *Search Europe PMC for open-access papers with supplementary data.*
- `def _normalize_pmcid(raw_id)`
- `def search_ncbi_pmc(cache, term, *, retmax)` - *Search NCBI PMC E-utilities esearch and return normalized ['PMC...', ...] IDs.*
- `def ncbi_pmc_xml_url(pmcid)` - *Build the NCBI PMC efetch full-text JATS XML URL for a PMCID.*
- `def fetch_ncbi_pmc_xml(cache, pmcid)` - *Fetch full-text JATS XML from NCBI PMC efetch.*
- `def _normalize_openalex_work(item)`
- `def search_openalex_oa(cache, *, year, per_page, search_query)` - *Search OpenAlex open-access works and normalize into sweep record format.*
- `def extract_suppl_zip_bundle(zip_bytes, extract_dir, *, max_member_bytes, max_members, max_total_bytes, max_images)` - *Extract tabular, PDF, and optional image members from a supplementary ZIP.*
- `def extract_tables_from_suppl_zip(zip_bytes, extract_dir, *, max_member_bytes, max_members, max_total_bytes)` - *Safely extract tabular and PDF supplementary files from a ZIP.*
- `def direct_suppl_url(doi, href)` - *Map a JATS supplementary-material href to a PLOS or Springer Nature direct URL.*
- `def fetch_direct_suppl_bundle(cache, doi, hrefs, extract_dir, *, want_tables, want_images, max_images, max_file_bytes)` - *Fetch publisher-hosted supplementary tables, PDFs, images, and ZIPs from JATS hrefs.*
- `def fetch_direct_suppl_tables(cache, doi, hrefs, extract_dir, *, max_file_bytes)` - *Fetch publisher-hosted supplementary tables (including PDF/ZIP tables) from JATS hrefs.*
- `def fetch_direct_suppl_images(cache, doi, hrefs, extract_dir, *, max_images, max_file_bytes)` - *Fetch publisher-hosted supplementary images (including images inside ZIPs) from JATS hrefs.*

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

### [`src/litmus/jats.py`](src/litmus/jats.py)
> *JATS full-text XML parser for tables, bibliography citations, stat claims, and suppl links.*

**Size**: `783` lines

**Functions:**
- `def _local_name(tag)`
- `def _parse_xml_root(xml_bytes)`
- `def _iter_local(root, name)`
- `def _text_content(elem)`
- `def _normalize_num(raw)`
- `def _normalize_p_op(op)`
- `def _parse_span(raw, *, max_span)`
- `def _iter_cell_children(tr)`
- `def _extract_section_rows(tr_elements)` - *Build a row grid for <tr>, honoring rowspan/colspan and recording colspan ranges.*
- `def _numeric_span_groups(body_rows, body_spans, width)` - *Union columns merged by a colspan cell in rows that contain numeric data.*
- `def _extract_single_table(table_el, *, table_id, source_file, source_sha256, caption, surrounding_text)`
- `def extract_jats_tables(xml_bytes, source_file, source_sha256)` - *Extract structured PaperTable records from JATS <table-wrap> elements.*
- `def extract_table_grim_triples(table)` - *Extract explicit mean ± SD (or mean (SD)) triples from columns headed by an integer n.*
- `def _extract_ref_doi(ref_el)`
- `def _extract_ref_authors(ref_el)`
- `def extract_jats_citations(xml_bytes)` - *Extract bibliography entries from JATS <ref-list><ref> elements.*
- `def _walk_plain_text(elem, parts)`
- `def extract_jats_plain_text(xml_text)` - *Convert JATS XML (or fragment/plain text) to clean block-separated plain text.*
- `def _snippet_around(text, start, end, radius)`
- `def _extract_stat_claims_from_plain(plain, *, location_prefix)`
- `def extract_jats_stat_claims(xml_text)` - *Extract APA-style test statistics and mean ± SD (n = N) triples from JATS text.*
- `def extract_stat_claims_from_text(text, *, location_prefix)` - *Extract APA-style test statistics and mean ± SD (n = N) triples from plain text.*
- `def extract_suppl_hrefs(xml_bytes)` - *Extract xlink:href targets from supplementary-material and media tags.*
- `def _extract_first_text(elements)`
- `def extract_jats_metadata(xml_bytes)` - *Extract DOI, title, journal title, and publication year from JATS front matter.*

---

### [`src/litmus/models.py`](src/litmus/models.py)
> *Core immutable domain models for Litmus forensic audits.*

**Size**: `136` lines

**Classes:**
- `class ConfidenceTier` - *Strict confidence tiering for forensic findings.*
- `class ContextStatus` - *Mandatory text-context classification before tiering PRNG hits.*
- `class ParsedNumber` - *Exact representation of a reported numeric cell.*
  - Property `.scaled_int` - *Exact integer value scaled by 10**decimals.*
- `class PaperTable` - *A structured table extracted from a paper or supplementary dataset.*
- `class PaperImage` - *Perceptual and pixel fingerprints for one supplementary image.*
- `class CitationRecord` - *A bibliography entry extracted from a paper.*
- `class PaperDocument` - *Full audit input for one peer-reviewed paper.*
- `class ContextAssessment` - *Result of scanning paper and table context for synthetic disclosures.*
- `class Finding` - *A single deterministic forensic finding with proof transcript.*

---

### [`src/litmus/parse.py`](src/litmus/parse.py)
> *Exact-decimal numeric parsing and CSV/TSV/XLSX/XLS/DOCX/PDF table loaders.*

**Size**: `985` lines

**Functions:**
- `def normalize_p_value(raw)` - *Normalize plain or scientific-notation p-values (e.g. '5.8 × 10⁻⁴') to a decimal string.*
- `def is_summary_label(text)` - *Return True when a table cell label names a pooled/summary statistic.*
- `def is_summary_row(row)` - *Return True when any non-numeric cell in a row names a summary statistic.*
- `def is_auxiliary_header(name)` - *Return True for error/uncertainty or sweep-axis column names.*
- `def parse_exact_number(raw, *, row, col, table_id, extraction_confidence)` - *Parse a raw string into an exact Decimal preserving trailing zeros.*
- `def extract_numeric_column(table, col_index, *, extraction_confidence)` - *Extract all valid exact numbers from one column of a PaperTable.*
- `def load_delimited_table(path, *, table_id, caption, surrounding_text)` - *Load a CSV or TSV supplementary file into an immutable PaperTable.*
- `def _is_grid_number(cell)`
- `def _propagate_merged_cells(row)` - *Carry the last non-empty label rightward, mimicking spreadsheet merged cells.*
- `def _split_sheet_blocks(raw_rows, *, stem, sheet_name, file_hash, source_file, caption, surrounding_text)` - *Split a messy worksheet into column/panel blocks with local headers.*
- `def _tables_from_sheet_rows(raw_rows, *, stem, sheet_name, file_hash, source_file, caption, surrounding_text)` - *Convert non-empty sheet rows into simple or block-split PaperTables.*
- `def load_xlsx_tables(path, *, caption, surrounding_text)` - *Load all non-empty worksheets from an Excel .xlsx file, splitting multi-block sheets.*
- `def _xls_cell_text(cell)`
- `def _load_delimited_xls_fallback(path, *, caption, surrounding_text)`
- `def load_xls_tables(path, *, caption, surrounding_text)` - *Load legacy Excel .xls worksheets via xlrd, falling back to delimited UTF-8 text.*
- `def _docx_cell_text(cell)`
- `def load_docx_tables(path, *, caption, surrounding_text, max_xml_bytes)` - *Extract tables from a Word .docx supplement using only the standard library.*
- `def _quiet_pdf_logger()` - *Silence pypdf's internal warning logger while extracting text (keeps stderr JSON clean).*
- `def _read_pdf_pages(path, *, layout)`
- `def extract_pdf_pages(path)` - *Extract per-page plain text from a PDF supplement using pypdf.*
- `def extract_pdf_layout_pages(path)` - *Extract per-page layout-preserving text (coordinate-based column spacing) using pypdf.*
- `def _split_pdf_fields(line)`
- `def _is_pdf_numeric_field(cell)`
- `def _pdf_numeric_mask(fields)`
- `def _pdf_fields_with_positions(line)` - *Split a PDF line like `_split_pdf_fields`, keeping each field's start column.*
- `def _pdf_group_header_rows(lines, sub_index, width)` - *Return upper header rows (fewer fields than data) positioned above the sub-header row.*
- `def _pdf_stitch_group_headers(sub_cells, group_rows)` - *Prefix sub-header names with spanning upper group labels mapped by column position.*
- `def _pdf_header_for_run(lines, start, width, table_index)`
- `def _pdf_tables_from_page_lines(*, path, file_hash, page_num, page_text, caption, surrounding_text)`
- `def load_pdf_tables(path, *, pages, layout_pages, caption, surrounding_text)` - *Reconstruct numeric table runs from PDF pages, preferring coordinate-spaced layout text.*
- `def load_tables_from_path(path, *, caption, surrounding_text)` - *Dispatch table loading by file extension (.csv, .tsv, .xlsx, .xls, .docx, .pdf).*

---

### [`src/litmus/render.py`](src/litmus/render.py)
> *Dark-theme 1200x675 AegeanWorks PNG evidence card renderer (lazy Pillow import).*

**Size**: `138` lines

**Functions:**
- `def _load_font(size, mono)`
- `def render_evidence_card(pack_dir, *, output_path)` - *Render a crisp 1200x675 PNG evidence card from a pack's verdict.json.*

---

### [`src/litmus/report.py`](src/litmus/report.py)
> *Corpus report over existing Evidence Packs (verdict.json summaries).*

**Size**: `130` lines

**Functions:**
- `def build_corpus_report(roots, *, tier)` - *Summarize packs by paper, tier, detector and code.*
- `def render_corpus_report_text(report)` - *Render a compact human-readable corpus report.*

---

### [`src/litmus/schedule.py`](src/litmus/schedule.py)
> *Recurring audit schedule plan builder (cron, systemd timer, Windows Task Scheduler).*

**Size**: `193` lines

**Functions:**
- `def _parse_at(at)`
- `def cron_expression(frequency, at, weekday)` - *Return a 5-field cron expression for hourly/daily/weekly schedules.*
- `def build_schedule_plan(*, query, out_dir, history_path, source, limit, workers, frequency, at, weekday, baseline_path, task_name, platform, extra_flags)` - *Build a deterministic recurring-sweep plan with commands for common schedulers.*

---

### [`src/litmus/sweep.py`](src/litmus/sweep.py)
> *End-to-end Europe PMC open-access forensic sweep engine.*

**Size**: `1161` lines

**Functions:**
- `def _has_integer_scale_evidence(text)`
- `def _extract_journal_and_year(record)`
- `def _extract_authors(record)`
- `def _close_http_error(exc)`
- `def _check_retraction_gate(doi, cache, warnings)`
- `def _fetch_fulltext_with_fallback(pmcid, *, in_epmc, cache, warnings)`
- `def _already_retracted_result(*, doi, pmcid, title, retraction_notices, warnings)`
- `def _fetch_suppl_archive(pmcid, cache, warnings, *, want_images)`
- `def _audit_citations(citations, cache, max_citations, *, paper_title, paper_journal, paper_abstract)`
- `def _audit_stat_claims(stat_claims)`
- `def _table_row_context(table, row_idx)`
- `def _audit_table_grim(tables)`
- `def _anomaly_class(detector)`
- `def _apply_corroboration(findings, *, require_corroboration)` - *Downgrade verified findings to review unless >= 2 independent anomaly classes agree.*
- `def _corroboration_metadata(findings)` - *Attach independent anomaly-class corroboration metadata to each finding.*
- `def audit_paper_from_epmc_record(record, cache, out_dir, *, render_card, max_citations, check_suppl, include_review, full_seeds, check_images, require_corroboration, seed_max)` - *Audit a single Europe PMC record across JATS full text, suppl tables, images, and citations.*
- `def _looks_like_epmc_query(query)`
- `def _resolve_ncbi_term(query)`
- `def _ncbi_stub_record(pmcid)`
- `def _discover_ncbi_records(cache, query, limit)`
- `def _discover_records(cache, query, *, limit, source)`
- `def _process_audit_payload(payload)` - *Module-level picklable worker for ProcessPoolExecutor.*
- `def record_sweep_history(paper_results, history_path)` - *Append audited-paper findings to the verdict history ledger; returns entries written.*
- `def run_sweep(query, *, limit, cache_dir, out_dir, contact_email, offline, render_card, fetcher, max_citations, check_suppl, include_review, source, full_seeds, workers, cache, executor, check_images, require_corroboration, seed_max, resume, state_path, progress_cb, history_path)` - *Search open-access literature and audit matching papers with optional concurrency/resume.*
- `def _safe_job_id(raw_id, index)`
- `def _normalize_batch_jobs(jobs)`
- `def _job_int_option(job, key, default)`
- `def _job_seed_max_option(job, default)`
- `def run_batch(jobs, *, cache_dir, out_dir, workers, contact_email, offline, render_card, fetcher, max_citations, check_suppl, include_review, source, full_seeds, executor, check_images, require_corroboration, seed_max, resume, progress_cb, history_dir)` - *Run multiple independent sweep queries concurrently in isolated output subdirectories.*

---

### [`src/litmus/sweep_executor.py`](src/litmus/sweep_executor.py)
> *Thread/process execution of paper audits with resumable checkpoints and progress.*

**Size**: `214` lines

**Functions:**
- `def normalize_workers(workers)` - *Validate a requested worker count.*
- `def normalize_executor(executor)` - *Validate an executor name ('thread' or 'process').*
- `def normalize_seed_max(seed_max)` - *Validate an optional explicit PRNG seed ceiling.*
- `def _paper_event(index, key, result, *, resumed)`
- `def run_paper_audits(selected, audit_fn, *, query, source, out_dir, cache_dir, offline, contact_email, options, workers, executor, fetcher_provided, shared_cache, process_fn, resume, state_path, progress_cb)` - *Audit selected paper records with optional checkpoint resume and return ordered results.*

---

### [`src/litmus/sweep_state.py`](src/litmus/sweep_state.py)
> *Resumable JSONL checkpointing and progress helpers for sweeps.*

**Size**: `113` lines

**Classes:**
- `class SweepCheckpoint` - *Append-only JSONL checkpoint keyed by query/source and paper key.*
  - Method `.__init__(path, *, query, source, load_existing)`
  - Method `._load()`
  - Method `.get(key)` - *Return a previously recorded paper result, if present.*
  - Method `.record(key, result)` - *Append one completed paper result durably to the checkpoint.*
  - Property `.count` - *Number of recorded paper results.*

**Functions:**
- `def record_key(record, index)` - *Return a stable key for a paper record across resumed sweeps.*
- `def emit_progress(callback, event)` - *Deliver a progress event when a callback is registered.*

---

### [`src/litmus/xthreads.py`](src/litmus/xthreads.py)
> *@AegeanWorks X thread builder, weighted char counter, tone linter, and approval queue.*

**Size**: `337` lines

**Functions:**
- `def weighted_x_length(text)` - *Compute X weighted character length (URLs = 23, CJK/non-BMP = 2, ASCII = 1).*
- `def lint_thread_posts(posts, *, doi, author_surnames)` - *Return list of blocking editorial/policy violations (empty = pass).*
- `def _shorten(text, limit)`
- `def build_thread_posts(verdict)` - *Build a neutral, deterministic 4-post @AegeanWorks X thread from verdict.json.*
- `def draft_thread_for_pack(pack_dir, *, author_surnames)` - *Generate thread.md and thread.status.json in `draft` state after linting.*
- `def list_thread_queue(roots, *, status)` - *List packs with drafted/approved thread status under roots (recursive, sorted).*
- `def export_threads(roots, *, status)` - *Collect thread posts for packs in approval state `status` and verify hashes.*
- `def render_threads_markdown(export)` - *Render an exported thread bundle as Markdown.*
- `def approve_thread(pack_dir, *, reviewer)` - *Transition a drafted thread to `approved` after re-validating lint rules.*

---

### [`tests/test_citation_guard.py`](tests/test_citation_guard.py)
> *Guard tests for the citation detector's retraction-in-metascience-context cap.*

**Size**: `124` lines

**Classes:**
- `class TestCitationGuard`
  - Method `.test_retracted_citation_in_research_integrity_paper_is_capped()`
  - Method `.test_retracted_citation_in_normal_clinical_paper_stays_verified()`
  - Method `.test_openalex_retraction_also_capped_in_meta_context()`
  - Method `.test_metascience_context_helper_is_pure_and_word_bounded()`

---

### [`tests/test_concurrency.py`](tests/test_concurrency.py)
> *Offline tests for concurrent sweep workers, cache dedupe, batch runs, and CLI flags.*

**Size**: `252` lines

**Classes:**
- `class TestConcurrentSweep`
  - Method `.test_sweep_workers_run_papers_concurrently_and_preserve_order()`
  - Method `.test_invalid_worker_count_is_usage_error()`
- `class TestConcurrentContentCache`
  - Method `.test_concurrent_same_url_fetches_once()`
- `class TestBatchRun`
  - Method `.test_batch_runs_jobs_concurrently_and_isolates_failures()`
  - Method `.test_invalid_batch_jobs_raise_usage_errors()`
- `class TestConcurrencyCli`
  - Method `.test_sweep_default_workers_and_override()`
  - Method `.test_batch_cli_reports_manifest_errors_with_why_and_fix()`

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

### [`tests/test_direct_suppl.py`](tests/test_direct_suppl.py)
> *Offline tests for direct PLOS / Springer Nature supplementary-table fetching.*

**Size**: `118` lines

**Classes:**
- `class TestDirectSupplementFetching`
  - Method `.test_direct_suppl_url_maps_plos_and_springer_nature()`
  - Method `.test_ncbi_stub_audit_fetches_direct_plos_supplement_and_detects_prng()`

**Functions:**
- `def _prng_csv_bytes()`

---

### [`tests/test_false_positive_guards.py`](tests/test_false_positive_guards.py)
> *Offline regression tests for false-positive guards in duplicate and statcheck detectors.*

**Size**: `207` lines

**Classes:**
- `class TestDuplicateFalsePositiveGuards`
  - Method `.test_sequential_index_columns_are_skipped()`
  - Method `.test_dotted_index_header_is_skipped()`
  - Method `.test_cross_table_identical_headers_downgrade_to_review()`
  - Method `.test_within_table_identical_columns_still_verified()`
  - Method `.test_cross_table_different_headers_also_downgrade_to_review()`
  - Method `.test_xlsx_cross_sheet_copies_surface_at_review_tier()`
  - Method `.test_error_and_axis_columns_are_skipped()`
- `class TestThreadLengthGuard`
  - Method `.test_long_location_is_shortened_to_fit_280_chars()`
- `class TestStatcheckFloorGuard`
  - Method `.test_tiny_p_reported_as_001_floor_downgrades_to_review()`
  - Method `.test_false_significant_conclusion_is_still_verified()`

---

### [`tests/test_jats_rowspan_sem.py`](tests/test_jats_rowspan_sem.py)
> *Offline tests for JATS rowspan/colspan alignment and pooled summary-row filtering.*

**Size**: `274` lines

**Classes:**
- `class TestJatsRowspanAndSummaryRows`
  - Method `.test_headers_and_rows_align_across_rowspan_and_colspan()`
  - Method `.test_pooled_sem_and_mean_rows_are_filtered_from_duplicate_scan()`
  - Method `.test_is_summary_label_and_row_detection()`
  - Method `.test_grim_triple_extraction_skips_summary_rows()`

---

### [`tests/test_jats_tables_grim.py`](tests/test_jats_tables_grim.py)
> *Offline tests for JATS table-cell GRIM/GRIMMER extraction and audit integration.*

**Size**: `315` lines

**Classes:**
- `class TestJatsTableGrimExtraction`
  - Method `.test_extracts_mean_sd_triples_from_explicit_n_headers()`
  - Method `.test_no_triples_without_explicit_integer_n()`
  - Method `.test_grim_and_grimmer_gate_for_reported_cell_values()`
- `class TestAuditTableGrimAndMetascienceCap`
  - Method `.test_audit_detects_table_grim_grimmer_as_verified_anomaly()`
  - Method `.test_audit_caps_retracted_citation_in_metascience_paper()`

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

### [`tests/test_precision_guards.py`](tests/test_precision_guards.py)
> *Offline tests for GRIM granularity guards, scientific p-values, and XLSX layout detection.*

**Size**: `172` lines

**Classes:**
- `class TestGrimGranularityGuards`
  - Method `.test_continuous_prose_means_are_not_grim_audited()`
  - Method `.test_score_prose_means_still_grim_audited()`
  - Method `.test_continuous_table_column_is_not_grim_verified()`
  - Method `.test_integer_consistent_table_column_confirms_isolated_impossibility()`
- `class TestScientificPValueNormalization`
  - Method `.test_normalizes_scientific_notation_forms()`
  - Method `.test_scientific_p_value_is_not_flagged_as_impossible()`
- `class TestXlsxMultiBlockDetection`
  - Method `.test_multi_block_sheet_splits_into_local_header_blocks()`

**Functions:**
- `def _audit_xml(xml, *, doi)`

---

### [`tests/test_prng_fast.py`](tests/test_prng_fast.py)
> *Fast unit tests for vectorized PRNG detection and full offline reproduce.py verification.*

**Size**: `197` lines

**Classes:**
- `class TestVectorizedPrngAndVerifier`
  - Method `.test_vectorized_prng_detects_all_families_with_offset_and_affine()`
  - Method `.test_vectorized_prng_respects_context_guard()`
  - Method `.test_reproduce_verifies_all_detector_packs()`
  - Method `.test_reproduce_rejects_false_prng_claim()`

**Functions:**
- `def _to_parsed_series(values, *, decimals)`

---

### [`tests/test_sweep.py`](tests/test_sweep.py)
> *Offline unit and end-to-end tests for JATS parsing and the EPMC sweep engine.*

**Size**: `720` lines

**Classes:**
- `class TestJatsAndSweep`
  - Method `.test_jats_extractors_namespace_safe()`
  - Method `.test_run_sweep_end_to_end_offline()`
  - Method `.test_corrupt_or_404_suppl_zip_gracefully_handled()`
  - Method `.test_include_review_and_max_citations()`
  - Method `.test_run_sweep_source_ncbi_offline()`
  - Method `.test_run_sweep_source_openalex_offline()`
  - Method `.test_run_sweep_auto_fallback_on_epmc_timeout_and_503()`
  - Method `.test_epmc_fulltext_fallback_to_ncbi_pmc()`
  - Method `.test_default_http_fetch_retries_transient_timeout_and_urlerror()`
  - Method `.test_cli_sweep_source_option_and_timeout_error_handling()`

**Functions:**
- `def _make_prng_zip_bytes()`

---

### [`tests/test_v10_supplements.py`](tests/test_v10_supplements.py)
> *Offline tests for v10: PDF supplement parsing, ZIP images, and cross-sheet duplicate alerts.*

**Size**: `373` lines

**Classes:**
- `class TestPdfSupplementParsing`
  - Method `.test_extract_pdf_pages_and_numeric_tables()`
  - Method `.test_pdf_numeric_tables_are_scanned_for_prng()`
  - Method `.test_pdf_text_claims_extract_statcheck_and_grim()`
  - Method `.test_direct_pdf_supplement_url_and_audit()`
- `class TestZipImagesAndBundles`
  - Method `.test_epmc_suppl_zip_extracts_images_and_detects_duplicates()`
  - Method `.test_direct_zip_images_are_extracted_and_images_only_fetch()`
  - Method `.test_zip_bundle_extracts_pdf_texts_and_tables()`
- `class TestCrossSheetDuplicates`
  - Method `.test_identical_cross_sheet_copies_are_deduplicated()`

**Functions:**
- `def _make_pdf(pages_lines)` - *Build a minimal valid PDF with Helvetica text lines on each page.*
- `def _png_bytes(image, fmt)`
- `def _gradient_image(width, height)`
- `def _jats_with_href(href, doi)`
- `def _prng_csv_table_lines(count)`

---

### [`tests/test_v11_layout_and_clones.py`](tests/test_v11_layout_and_clones.py)
> *Offline tests for v11: coordinate-spaced PDF table headers and overlapping/cross-image block clones.*

**Size**: `263` lines

**Classes:**
- `class TestPdfLayoutCoordinateTables`
  - Method `.test_layout_text_recovers_multi_word_header_columns()`
  - Method `.test_layout_extraction_failure_falls_back_to_plain_text()`
- `class TestGenericPdfDuplicateGuard`
  - Method `.test_generic_pdf_headers_skip_cross_table_but_keep_real_headers()`
- `class TestImageCloneDetection`
  - Method `.test_overlapping_window_detects_shifted_clone()`
  - Method `.test_cross_image_shared_region_detected_and_verified()`
  - Method `.test_unrelated_noise_images_produce_no_image_clone_findings()`

**Functions:**
- `def _make_positioned_pdf(rows)` - *Build a PDF where each cell is placed by an absolute text matrix (Tm).*
- `def _positioned_table_pdf()`
- `def _png_bytes(arr)`
- `def _paper()`

---

### [`tests/test_v12_headers_and_shifted.py`](tests/test_v12_headers_and_shifted.py)
> *Offline tests for v12: grouped PDF headers and offset-shifted image clone detection.*

**Size**: `227` lines

**Classes:**
- `class TestPdfGroupedHeaders`
  - Method `.test_multi_row_group_headers_are_stitched()`
- `class TestShiftedCloneDetection`
  - Method `.test_within_image_offset_clone_outside_stride_and_pack_verifies()`
  - Method `.test_cross_image_offset_clone_detected_and_pack_verifies()`
  - Method `.test_unrelated_texture_images_do_not_trigger_shifted_clones()`

**Functions:**
- `def _make_positioned_pdf(rows)`
- `def _grouped_table_pdf()`
- `def _png_bytes(arr)`
- `def _make_texture(height, width, seed)`
- `def _paper()`

---

### [`tests/test_v13_duplicate_precision.py`](tests/test_v13_duplicate_precision.py)
> *Offline tests for v13 duplicate precision guards: JATS colspan spans and wide tables.*

**Size**: `123` lines

**Classes:**
- `class TestJatsSpanGroupGuard`
  - Method `.test_body_colspan_groups_are_not_treated_as_duplicate_columns()`
  - Method `.test_duplicate_columns_outside_a_colspan_group_still_detected()`
- `class TestWideTableReviewGuard`
  - Method `.test_wide_table_identical_columns_are_review_only()`
  - Method `.test_narrow_table_identical_columns_stay_verified()`

---

### [`tests/test_v13_scaled_clones.py`](tests/test_v13_scaled_clones.py)
> *Offline tests for v13: rescaled within-image clones and canvas-normalized cross-image clones.*

**Size**: `139` lines

**Classes:**
- `class TestRescaledCloneDetection`
  - Method `.test_within_image_rescaled_clone_detected_and_pack_verifies()`
  - Method `.test_cross_image_different_canvas_scale_normalized_clone()`
  - Method `.test_unrelated_textured_images_have_no_scaled_clone_findings()`

**Functions:**
- `def _png_bytes(arr)`
- `def _make_texture(height, width, seed)`
- `def _paper()`

---

### [`tests/test_v14_duplicate_collapse.py`](tests/test_v14_duplicate_collapse.py)
> *Offline tests for v14: collapse floods of cross-table duplicate column pairs.*

**Size**: `110` lines

**Classes:**
- `class TestCrossTableFloodCollapse`
  - Method `.test_many_identical_columns_between_two_tables_collapse_to_one()`
  - Method `.test_small_cross_table_overlap_stays_as_individual_findings()`
  - Method `.test_same_table_duplicates_are_unaffected()`

**Functions:**
- `def _columns(count)`

---

### [`tests/test_v15_orientation_clones.py`](tests/test_v15_orientation_clones.py)
> *Offline tests for v15: flipped/rotated clone detection and pack verification.*

**Size**: `159` lines

**Classes:**
- `class TestOrientationCloneDetection`
  - Method `.test_within_image_rotated_clone_detected_and_pack_verifies()`
  - Method `.test_cross_image_flipped_clone_detected_and_pack_verifies()`
  - Method `.test_unrelated_textured_images_have_no_orientation_findings()`
  - Method `.test_verifier_rejects_tampered_transform_and_overlap()`

**Functions:**
- `def _png_bytes(arr)`
- `def _make_texture(height, width, seed)`
- `def _paper()`

---

### [`tests/test_v16_affine_clones.py`](tests/test_v16_affine_clones.py)
> *Offline tests for v16: small-angle rotated clone detection and pack verification.*

**Size**: `164` lines

**Classes:**
- `class TestAffineCloneDetection`
  - Method `.test_within_image_rotated_clone_detected_and_pack_verifies()`
  - Method `.test_cross_image_rotated_clone_detected_and_pack_verifies()`
  - Method `.test_unrelated_textured_images_have_no_affine_findings()`
  - Method `.test_verifier_rejects_tampered_angle_and_overlap()`

**Functions:**
- `def _png_bytes(arr)`
- `def _make_texture(height, width, seed)`
- `def _rotate_region(region, angle)`
- `def _paper()`

---

### [`tests/test_v17_audit_image.py`](tests/test_v17_audit_image.py)
> *Offline tests for v17: standalone audit-image CLI command.*

**Size**: `126` lines

**Classes:**
- `class TestAuditImageCli`
  - Method `.test_audit_image_detects_clone_and_pack_verifies()`
  - Method `.test_audit_image_missing_file_returns_usage_error()`
  - Method `.test_audit_image_unrelated_images_have_no_findings()`

**Functions:**
- `def _texture(height, width, seed)`
- `def _write_png(path, arr)`

---

### [`tests/test_v18_history.py`](tests/test_v18_history.py)
> *Offline tests for v18: append-only audit verdict history ledger and CLI.*

**Size**: `176` lines

**Classes:**
- `class TestAuditHistory`
  - Method `.test_record_and_summarize_unique_and_repeated_findings()`
  - Method `.test_tier_filter_narrows_summary()`
  - Method `.test_load_rejects_missing_or_corrupt_ledger()`
  - Method `.test_cli_history_reads_ledger_and_missing_returns_usage_error()`
- `class TestAuditImageHistoryIntegration`
  - Method `.test_audit_image_records_findings_in_history()`

**Functions:**
- `def _finding(location)`
- `def _paper(doi)`

---

### [`tests/test_v19_sweep_history.py`](tests/test_v19_sweep_history.py)
> *Offline tests for v19: sweep findings recorded into the verdict history ledger.*

**Size**: `92` lines

**Classes:**
- `class TestSweepHistory`
  - Method `.test_record_sweep_history_writes_audited_findings_and_unique_summary()`
  - Method `.test_record_sweep_history_no_findings_still_creates_valid_ledger()`
  - Method `.test_cli_sweep_exposes_history_flag()`

**Functions:**
- `def _paper_result(status, findings)`

---

### [`tests/test_v20_batch_history.py`](tests/test_v20_batch_history.py)
> *Offline tests for v20: per-job history ledgers in batch runs.*

**Size**: `131` lines

**Classes:**
- `class TestBatchHistory`
  - Method `.test_batch_history_dir_writes_per_job_ledgers()`
  - Method `.test_job_level_history_path_overrides_history_dir()`
  - Method `.test_invalid_job_history_fails_job_with_guidance()`
  - Method `.test_cli_batch_exposes_history_dir_flag()`

**Functions:**
- `def _fake_fetch(url, headers, timeout)`

---

### [`tests/test_v21_combined_history.py`](tests/test_v21_combined_history.py)
> *Offline tests for v21: combined multi-ledger history summaries.*

**Size**: `127` lines

**Classes:**
- `class TestCombinedHistory`
  - Method `.test_directory_expands_per_job_batch_ledgers()`
  - Method `.test_multiple_paths_merge_and_detect_repeated_findings()`
  - Method `.test_empty_or_missing_inputs_fail_closed()`
  - Method `.test_cli_history_merges_multiple_ledgers_and_directory()`

**Functions:**
- `def _finding(location, code)`
- `def _paper(doi)`

---

### [`tests/test_v22_history_baseline.py`](tests/test_v22_history_baseline.py)
> *Offline tests for v22: diffing history summaries against a baseline ledger.*

**Size**: `131` lines

**Classes:**
- `class TestHistoryBaselineDiff`
  - Method `.test_diff_reports_new_resolved_and_unchanged()`
  - Method `.test_identical_ledgers_have_no_diff()`
  - Method `.test_baseline_diff_respects_tier_filter()`
  - Method `.test_cli_history_baseline_merges_and_reports_diff()`

**Functions:**
- `def _finding(location, tier)`
- `def _paper(doi)`
- `def _load(path)`

---

### [`tests/test_v23_schedule.py`](tests/test_v23_schedule.py)
> *Offline tests for v23: recurring schedule plan generation.*

**Size**: `155` lines

**Classes:**
- `class TestSchedulePlan`
  - Method `.test_cron_expressions_for_frequencies()`
  - Method `.test_windows_plan_contains_audit_diff_and_schtasks()`
  - Method `.test_cron_and_systemd_plan_formats()`
  - Method `.test_invalid_platform_and_extra_flag_raise_usage_errors()`
  - Method `.test_cli_schedule_prints_json_and_writes_plan_file()`

---

### [`tests/test_v24_verify_all.py`](tests/test_v24_verify_all.py)
> *Offline tests for v24: recursive verify-all over evidence packs.*

**Size**: `119` lines

**Classes:**
- `class TestVerifyAll`
  - Method `.test_discovers_nested_packs_and_verifies_all()`
  - Method `.test_tampered_pack_is_reported_as_failed()`
  - Method `.test_single_pack_directory_and_missing_roots()`
  - Method `.test_cli_verify_all_exit_codes_and_json()`

**Functions:**
- `def _table()`
- `def _paper()`

---

### [`tests/test_v25_thread_queue.py`](tests/test_v25_thread_queue.py)
> *Offline tests for v25: thread approval queue listing.*

**Size**: `127` lines

**Classes:**
- `class TestThreadQueue`
  - Method `._make_pack(root, doi)`
  - Method `.test_queue_lists_drafts_and_approved_with_counts()`
  - Method `.test_queue_accepts_single_pack_and_rejects_bad_inputs()`
  - Method `.test_queue_ignores_dirs_without_thread_status()`
  - Method `.test_cli_thread_queue_text_json_and_errors()`

**Functions:**
- `def _table()`
- `def _paper()`

---

### [`tests/test_v26_thread_export.py`](tests/test_v26_thread_export.py)
> *Offline tests for v26: thread export bundle.*

**Size**: `127` lines

**Classes:**
- `class TestThreadExport`
  - Method `.test_exports_only_requested_status_and_renders_markdown()`
  - Method `.test_skips_packs_whose_post_hashes_were_tampered()`
  - Method `.test_export_missing_root_fails_closed()`
  - Method `.test_cli_thread_export_writes_bundle_and_errors()`

**Functions:**
- `def _table()`
- `def _make_pack(root, doi)`

---

### [`tests/test_v27_corpus_report.py`](tests/test_v27_corpus_report.py)
> *Offline tests for v27: corpus report over existing Evidence Packs.*

**Size**: `137` lines

**Classes:**
- `class TestCorpusReport`
  - Method `.test_report_aggregates_papers_tiers_and_codes()`
  - Method `.test_tier_filter_narrows_report()`
  - Method `.test_tampered_verdict_counts_as_malformed()`
  - Method `.test_invalid_tier_and_missing_root_fail_closed()`
  - Method `.test_cli_report_text_json_out_and_errors()`

**Functions:**
- `def _table()`
- `def _make_pack(root, doi, tier)`

---

### [`tests/test_v28_review_fixes.py`](tests/test_v28_review_fixes.py)
> *Offline tests for v28: verifier and ledger hardening from review findings.*

**Size**: `192` lines

**Classes:**
- `class TestDuplicatePatternCodeBinding`
  - Method `.test_duplicate_pattern_must_match_code()`
- `class TestCitationRetractionNotices`
  - Method `._finding(notices)`
  - Method `.test_empty_or_unrelated_notices_do_not_verify()`
  - Method `.test_retraction_notice_verifies()`
- `class TestChi2DoubledCandidate`
  - Method `.test_chi2_df1_one_doubled_p_candidate_roundtrips()`
- `class TestPrngHardening`
  - Method `._finding(reported, proof_patch)`
  - Method `.test_sorted_branch_requires_distinct_stream_values()`
  - Method `.test_nan_slope_does_not_verify()`
- `class TestCorruptPackAndLedgerHandling`
  - Method `.test_corrupt_pack_files_return_failure_without_crashing()`
  - Method `.test_history_rejects_non_object_lines_and_zero_byte()`
- `class TestReportMalformedVerdicts`
  - Method `.test_non_dict_paper_or_finding_counts_as_malformed()`

**Functions:**
- `def _table(headers, rows)`
- `def _verify(finding, proof)`

---

### [`tests/test_v6_expansion.py`](tests/test_v6_expansion.py)
> *Offline tests for v6 expansion: block-split PRNG, chunked PRNG, full seeds, DOCX, PLOS, discovery cache.*

**Size**: `287` lines

**Classes:**
- `class TestV6Expansion`
  - Method `.test_split_block_prng_is_detected()`
  - Method `.test_long_series_chunk_scan_and_offline_verifier()`
  - Method `.test_full_seed_bank_reaches_seed_beyond_compact()`
  - Method `.test_panel_split_by_repeated_header_and_shared_axis_review_only()`
  - Method `.test_constant_and_regular_grid_columns_skipped()`
  - Method `.test_plos_multi_journal_and_docx_supplements()`
  - Method `.test_discovery_window_allows_offline_replay_with_smaller_limit()`

**Functions:**
- `def _parsed(values, decimals)`
- `def _docx_cell(text)`

---

### [`tests/test_v9_features.py`](tests/test_v9_features.py)
> *Offline tests for v9: R PRNG, seed ceilings, legacy .xls, image forensics, process/resume/corroboration.*

**Size**: `670` lines

**Classes:**
- `class TestRPrngAndSeedMax`
  - Method `.test_r_mersenne_twister_matches_known_r_outputs()`
  - Method `.test_r_uniform_and_normal_detection_verify_offline()`
  - Method `.test_default_families_include_r_stream()`
  - Method `.test_seed_max_bank_and_validation()`
- `class TestLegacyXls`
  - Method `.test_text_tsv_with_xls_suffix_falls_back_to_delimited()`
  - Method `.test_xlrd_workbook_path_is_parsed()`
- `class TestImageForensics`
  - Method `._gradient_image(width, height)`
  - Method `.test_identical_bytes_pixels_and_near_duplicate()`
  - Method `.test_duplicated_blocks_inside_one_image()`
  - Method `.test_direct_image_fetch_ignores_non_image_hrefs()`
- `class TestProcessExecutorAndResume`
  - Method `.test_process_executor_matches_thread_results()`
  - Method `.test_process_executor_rejects_custom_fetcher()`
  - Method `.test_checkpoint_resume_skips_completed_papers()`
  - Method `.test_checkpoint_query_mismatch_and_progress_events()`
  - Method `.test_cli_exposes_v9_flags()`
- `class TestCorroborationScoring`
  - Method `.test_grim_only_paper_metadata_and_require_downgrade()`
  - Method `.test_grim_plus_prng_is_corroborated_and_survives_require()`
  - Method `.test_same_class_findings_do_not_count_as_corroboration()`

**Functions:**
- `def _grim_table_xml()`
- `def _prng_table_xml()`
- `def _jats_document(tables_xml, n)`
- `def _audit_xml(xml, *, tmp, **kwargs)`
- `def _parsed(values, decimals)`
- `def _make_fetcher(order, *, fail_on, calls, fail_on_efetch)`
- `def _png_bytes(image, fmt)`

---

### [`tests/test_verifier_integrity.py`](tests/test_verifier_integrity.py)
> *Offline tests for fail-closed evidence verification and direct ZIP supplements.*

**Size**: `233` lines

**Classes:**
- `class TestDuplicatePackVerification`
  - Method `.test_ident_offset_and_affine_packs_verify_offline()`
  - Method `.test_tampered_duplicate_series_fails_mismatch()`
- `class TestStatcheckPackVerification`
  - Method `.test_statcheck_mismatch_packs_verify_offline()`
  - Method `.test_tampered_statcheck_recompute_fails_mismatch()`
- `class TestFailClosedAndPackAnchors`
  - Method `.test_unsupported_detector_fails_closed()`
  - Method `.test_verifier_rejects_tampered_pack_anchors()`
- `class TestDirectZipAndCliReview`
  - Method `.test_direct_plos_zip_supplement_extracts_tables()`
  - Method `.test_cli_sweep_exposes_include_review_flag()`

**Functions:**
- `def _table(headers, rows)`

---
