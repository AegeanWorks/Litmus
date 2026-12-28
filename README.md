# Litmus

<!-- aegean:media:start -->
<p align="center"><img src="assets/social-preview.svg" alt="Litmus social preview" width="100%"></p>
<p align="center"><a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2f9e44" alt="License"></a> <a href="https://github.com/AegeanWorks/AIKit"><img src="https://img.shields.io/badge/AIKit-integrated-6f42c1" alt="AIKit Integrated"></a></p>
<!-- aegean:media:end -->


Local-first scientific data forensics: audit peer-reviewed papers for PRNG-seeded tables, GRIM/GRIMMER impossibilities, duplicate blocks, and retracted citations with reproducible proof bundles.

## ⚡ 30-Second Cold-Start Quick Reference

- **Runtime Prerequisites**: Python 3.11+ (`numpy`, `scipy`, `Pillow`, `openpyxl`, `xlrd`, `pypdf` declared in `pyproject.toml`)
- **Canonical Regression Shield Gate**:
```bash
python -m unittest discover -s tests
```

### Quick CLI Usage
```bash
# Audit a supplementary CSV/TSV/XLSX/XLS/DOCX/PDF table and emit reproducible evidence packs + PNG card + X thread draft
PYTHONPATH=src python -m litmus.cli audit-table supp_s1.csv --doi 10.1038/example --title "Paper Title" --journal "Nature" --year 2026 --render-card

# Audit one or more supplementary images for duplicated or cloned regions and emit verifiable packs
PYTHONPATH=src python -m litmus.cli audit-image supp_fig1.png supp_fig2.png --doi 10.1038/example --title "Paper Title" --journal "Nature" --year 2026 --render-card

# Append audit findings to a persistent verdict history ledger and summarize it later
PYTHONPATH=src python -m litmus.cli audit-table supp_s1.csv --doi 10.1038/example --title "Paper Title" --history .litmus_history.jsonl
PYTHONPATH=src python -m litmus.cli history .litmus_history.jsonl --tier VERIFIED_ANOMALY

# Combine multiple ledgers or a batch --history-dir directory into one summary
PYTHONPATH=src python -m litmus.cli history history/ .litmus_history.jsonl

# Compare a fresh audit ledger against a previous baseline for recurring audits
PYTHONPATH=src python -m litmus.cli history new.jsonl --baseline old.jsonl

# Generate a recurring schedule plan (cron / systemd timer / Windows Task Scheduler)
PYTHONPATH=src python -m litmus.cli schedule --query "PLoS One[journal]" --history history/litmus.jsonl --baseline history/baseline.jsonl --frequency daily --at 03:00 --platform windows --out-plan schedule-plan.json

# Independently verify an evidence pack offline (checks pack provenance anchors and recomputes the finding)
PYTHONPATH=src python -m litmus.cli verify findings/<finding_id>

# Recursively verify every Evidence Pack under findings directories
PYTHONPATH=src python -m litmus.cli verify-all findings/

# Summarize existing Evidence Packs by paper, tier, detector and code
PYTHONPATH=src python -m litmus.cli report findings/ --tier VERIFIED_ANOMALY

# List drafted and approved @AegeanWorks X threads awaiting human review
PYTHONPATH=src python -m litmus.cli thread-queue findings/ --status draft

# Approve a drafted @AegeanWorks X thread after human review
PYTHONPATH=src python -m litmus.cli thread-approve findings/<finding_id> --reviewer <name>

# Export approved (or draft) threads into one Markdown bundle for manual posting
PYTHONPATH=src python -m litmus.cli thread-export findings/ --status approved --out approved-threads.md

# Check Crossref (Retraction Watch `updated-by`) + OpenAlex ($0 singleton) retraction status
PYTHONPATH=src python -m litmus.cli check-doi 10.1016/s0140-6736(97)11096-0

# Sweep recent open-access papers (Europe PMC / NCBI PMC / OpenAlex) and emit verified evidence packs + PNG cards
PYTHONPATH=src python -m litmus.cli sweep --source ncbi --limit 10 --workers 4 --max-citations 0 --render-card

# Resumable, observable, CPU-capable sweep: process workers + checkpoints + JSON progress + R PRNG/seeds + images
PYTHONPATH=src python -m litmus.cli sweep --source ncbi --limit 10 --workers 4 --executor process --resume --progress --seed-max 200 --check-images --require-corroboration

# Run multiple independent queries concurrently from a JSON manifest (shared cache, isolated <out>/<id> dirs)
PYTHONPATH=src python -m litmus.cli batch jobs.json --workers 4 --executor thread --resume --progress --history-dir history
```

`litmus sweep` also fetches publisher-hosted supplementary tables directly from JATS hrefs for PLOS
(`journals.plos.org`, PLOS One plus Biology, Genetics, Computational Biology, Pathogens, Medicine,
NTDs, Digital Health, Water and Climate) and Springer Nature (`static-content.springer.com`,
including *Nature Communications* and *Scientific Reports*) when Europe PMC's supplementary ZIP
endpoint is unavailable. Direct `.csv`, `.tsv`, `.xlsx`, `.xls`, `.docx`, `.pdf` and `.zip`
(tabular/PDF/image members) supplements are parsed; multi-block worksheets are split into panel
blocks with merged-cell header resolution, and discovery uses a fixed 200-paper window so `--offline`
replays work at any `--limit`.
Pass `--full-seeds` to scan the full PRNG seed bank (0–1000, 1990–2026, magic seeds) instead of the
compact seed bank, `--include-review` to also write packs for `NEEDS_HUMAN_REVIEW` findings (never
auto-posted), and `--max-citations 0` to focus quickly on data-table forensics (PRNG, GRIM/GRIMMER,
duplicates, statcheck) without bibliography verification.

### Concurrent analysis
- `sweep --workers N` audits up to N papers at once with a thread pool and preserves deterministic
  input order in the JSON summary (`workers` field reports the requested count; default 4 in the
  CLI, 1 in the library).
- `sweep --executor process` switches the worker pool to spawned processes for CPU-bound offline
  corpora (numpy/Pillow work releases the GIL poorly); `process` cannot combine with a custom Python
  fetcher callable or an in-memory shared `ContentCache`.
- `batch jobs.json --workers N` runs multiple sweep queries concurrently; each job gets its own
  `<out>/<id>` directory and supports per-job overrides for `limit`, `source`, `max_citations`,
  `render_card`, `check_suppl`, `include_review`, `full_seeds`, `check_images`,
  `require_corroboration`, `seed_max`, `executor`, `workers`, and `resume`. A failing job is isolated
  in the JSON report (`jobs_failed`) while other jobs continue.
- The content-addressed SHA-256 cache is safe for concurrent threads and processes: atomic
  temp-file writes, per-URL in-flight deduplication inside one process, and a thread-safe per-host
  throttle (`eutils.ncbi.nlm.nih.gov` at 3 req/s without an API key) avoid duplicate downloads and
  429 storms. Evidence Pack files and PNG cards are written atomically.

### Resumable sweeps and progress
- `sweep --resume` (or `--state-file PATH`) keeps an append-only JSONL checkpoint of completed
  paper results (`<out>/.litmus_state.jsonl` by default). Re-running the same query/source resumes:
  completed papers are loaded from the checkpoint (`resumed_papers` in the summary) and only the
  remaining papers are fetched/audited. Newly finished papers are appended and fsynced immediately,
  so an interrupted run loses at most the in-flight papers. A checkpoint from a different
  query/source is refused with `Why:`/`Fix:` guidance.
- `--progress` prints one JSON event per line to stderr: `sweep_start`, `paper_done` (or
  `paper_resumed`), and `sweep_done`. Library callers can pass `progress_cb=` to `run_sweep` /
  `run_batch`.
- `--history PATH` records every finding from audited papers into the append-only verdict history
  ledger (the summary's `history_entries` reports how many rows were appended); summarize it with
  `litmus history PATH`. In `batch`, `--history-dir DIR` gives each job its own ledger at
  `<DIR>/<job_id>.litmus_history.jsonl`, and a manifest job can set `"history": "path"` to override it.
- `litmus history PATH...` accepts one or more ledger files and directories (a directory expands
  its `.litmus_history.jsonl` files in sorted order) and merges them into one summary that reports
  `sources_count` and `sources`. Pass `--baseline PATH` (repeatable, files or directories) to add a
  `baseline` block with new/resolved/unchanged finding counts, the new finding ids, and their
  DOI/code/tier/location, so a recurring audit run can see exactly what changed.

### Corroboration scoring
Every finding carries `evidence_class` (`numeric_impossibility`, `synthetic_sequence`,
`duplicated_data`, `image_duplication`, `citation_integrity`), `supported_classes`,
`corroboration_count`, and `corroborated`. The paper result includes a `corroboration` block. By
default this metadata is advisory; pass `--require-corroboration` (or
`require_corroboration=True`) to downgrade any `VERIFIED_ANOMALY` to `NEEDS_HUMAN_REVIEW` unless
at least two distinct independent anomaly classes agree in the same paper (e.g. GRIM + PRNG;
GRIM + GRIMMER count as one class).

### Additional coverage
- **PRNG families:** NumPy PCG64, NumPy MT19937 (also compatible with MATLAB `rng(seed,'twister')`
  for non-zero seeds, with 5489 included for default twister streams), Python stdlib `random`, and a
  verified implementation of R `set.seed(seed)` + `runif` (`r_mt19937` uniform) and `rnorm`
  (`r_mt19937` normal via R's two-uniform inversion + Acklam qnorm). `--seed-max N` scans seeds
  `0..N` plus magic seeds on top of `--full-seeds`.
- **Legacy Excel:** `.xls` supplements are parsed with `xlrd` (legacy BIFF workbooks) and fall back
  to tab/comma UTF-8 text when a `.xls` file is actually a text export.
- **PDF supplements:** publisher-hosted `.pdf` supplements (and PDFs inside supplementary ZIPs) are
  read with `pypdf`. Per-page plain text is scanned for APA test statistics and `mean ± SD (n = ...)`
  claims with `PDF <file>:p<page>:` locations. Consistent numeric line runs (>=10 rows) are
  reconstructed into `PaperTable`s for PRNG and duplicate scans, preferring coordinate-derived
  layout text (`extraction_mode="layout"`) so multi-word header cells such as `Concentration (mg/mL)`
  stay aligned, with plain-text fallback when layout extraction fails or finds no table; multi-row
  group headers above a matching header row are stitched into names like `Control / Mean` by
  mapping each group label to its nearest column anchor; captions keep up to three preceding
  context lines. PDF tables with explicit `N =` headers are also GRIM/GRIMMER-checked. pypdf's
  internal warning logger is silenced during extraction so `--progress` stderr remains valid JSONL.
- **Image forensics (`--check-images`):** direct supplementary images (`.png`, `.jpg`, `.tif`,
  `.bmp`, `.gif`) from PLOS/Springer JATS hrefs and images embedded inside supplementary ZIPs
  (Europe PMC and direct `.zip` downloads) are fingerprinted with Pillow. Byte-identical
  (`IMAGE_IDENTICAL_BYTES`) and pixel-identical (`IMAGE_IDENTICAL_PIXELS`) images are
  `VERIFIED_ANOMALY`; near-duplicate dHash matches are `NEEDS_HUMAN_REVIEW`. Within-image clone
  detection scans overlapping 32x32 grayscale blocks on a 16px stride (up to 16MP/60k fingerprints),
  so shifted duplicate regions become `IMAGE_BLOCK_DUPLICATE` review findings, and two non-identical
  images sharing >=3 identical block fingerprints become `IMAGE_CROSS_BLOCK_DUPLICATE` review
  findings. Offset-shifted clones at non-stride pixel offsets are caught separately: a bounded
  <=256px grayscale grid is searched with a reusable FFT normalized cross-correlation engine over
  spatially spread high-variance tiles (threshold NCC >= 0.985, grid MAE <= 5.0, peak margin >=
  0.01), producing `IMAGE_SHIFTED_CLONE` review findings within an image. Cross-image pairs are
  compared directly when their grid pixel scales agree; otherwise both analysis grids are resampled
  to a common spacing and matched at relaxed review thresholds (NCC >= 0.96, grid MAE <= 8.0, peak
  margin >= 0.08, tagged `scale_normalized` with `:normalized` locations). Within-image rescaled
  copies are searched over a non-overlapping full-grid 32px tiling at scales 0.67-1.5 with strict
  thresholds (NCC >= 0.97, grid MAE <= 8.0, peak margin >= 0.05), producing `IMAGE_RESCALED_CLONE`
  review findings. Flipped or rotated copies are searched over the seven non-identity dihedral
  transforms of each high-variance tile: within-image matches require NCC >= 0.985, grid MAE <= 5.0
  and peak margin >= 0.02 (disjoint source/match), while cross-image matches use NCC >= 0.96,
  grid MAE <= 8.0 and peak margin >= 0.05; both emit `IMAGE_ORIENTATION_CLONE` review findings.
  Small-angle in-plane rotations (+-5, +-10 degrees) are searched by rotating a 26x26 central crop
  of each of the full-grid 32px tiles; within-image matches also skip overlapping rectangles, and
  both within- and cross-image matches require NCC >= 0.95, grid MAE <= 8.0 and peak margin >= 0.05,
  emitting `IMAGE_AFFINE_CLONE` review findings with `:affine` locations and offline verification.
  Default off to avoid downloading large figure files.
- **Duplicate precision guards:** identical/offset/affine numeric columns across different worksheets
  of the same `.xlsx` workbook surface as `NEEDS_HUMAN_REVIEW` (never auto-verified), deduplicated so
  one shared series reported on many sheets produces one finding instead of every pairwise
  combination. JATS tables record body `colspan` span groups so columns filled by one merged cell are
  not compared as independent duplicate columns. Wide tables with more than 32 numeric columns treat
  all duplicate findings as `NEEDS_HUMAN_REVIEW` because feature matrices (e.g. k-mer/vector tables)
  can contain redundant computed columns. When more than 5 duplicate column pairs occur between the
  same two tables (for example a supplementary workbook uploaded twice), they collapse into one
  review finding recording `collapsed_column_pairs`, `collapsed_sample_locations`, and a verifiable
  representative pair instead of emitting hundreds of individual findings. Cross-table comparisons
  involving PDF tables that still have generic `col_*` headers are skipped because shared
  correlation-matrix prefixes cannot be column-aligned across documents; same-table comparisons and
  PDF tables with recovered headers still compare normally.

Example `jobs.json`:
```json
{
  "jobs": [
    {"id": "plos-2026", "query": "\"PLoS One\"[journal] AND 2025:2026[pdat] AND open access[filter]", "limit": 25, "source": "ncbi"},
    {"id": "scirep-2026", "query": "\"Scientific Reports\"[journal] AND 2025:2026[pdat] AND open access[filter]", "limit": 25, "source": "ncbi"}
  ]
}
```

Evidence Pack verification is fail-closed: `evidence.py` checks `verdict.json`'s `bundle_id` and
provenance hashes against `data/input.json`, `reproduce.sha256`, and the embedded data hash in
`reproduce.py`, then recomputes the finding offline with stdlib math (GRIM, % GRIM, GRIMMER, PRNG
with optional NumPy, statcheck p-values, duplicate series patterns, and citation notices). Unknown
detector/code pairs print `UNSUPPORTED:` and exit non-zero instead of passing.

### 🛠️ AIKit Commands (run from the AIKit folder)
| Role | Command |
|---|---|
| Status, task and gates | `aikit status litmus` |
| Phase 4: every gate | `aikit check litmus` |
| Repair memory and map, then check | `aikit fix litmus` |
| Resume an interrupted task | `aikit resume litmus` |

## 📦 What's Inside

```text
litmus/
├── .gitattributes            <- LF line endings on every platform
├── .github/                  <- CI workflow and Dependabot configuration
├── .gitignore                <- transient AIKit state excluded
├── ASSETS.md                 <- Asset/data manifest: what the license covers
├── COMMERCIAL.md             <- Licensing note: MIT, no separate commercial license
├── LICENSE                   <- MIT License
├── LICENSES/                 <- REUSE license texts
├── REUSE.toml                <- Machine-readable SPDX metadata
├── README.md                 <- Project overview and quick reference
├── assets/                   <- Brand logo and social preview SVGs
├── pyproject.toml            <- Package metadata and declared dependencies
├── src/                      <- Python package root
│   └── litmus/
│       ├── __init__.py       <- Package version
│       ├── models.py         <- Frozen DTOs (ParsedNumber, PaperTable, PaperImage, Finding, ConfidenceTier)
│       ├── io_utils.py       <- Atomic writes (temp+fsync+replace), SHA-256, canonical JSON
│       ├── parse.py          <- Exact-Decimal parser, summary/auxiliary guards & CSV/TSV/XLSX/XLS/DOCX/PDF loader (panel-splitting, layout PDF runs + grouped headers)
│       ├── context.py        <- Mandatory text-context disclosure/allocation/toy guard
│       ├── ingest.py         <- Thread-safe SHA-256 cache (in-flight dedupe + host throttle), Europe PMC, Crossref, OpenAlex, direct PLOS/Springer tables/PDFs/images
│       ├── jats.py           <- Namespace-safe JATS XML rowspan/colspan table (with span groups), citation, and stat-claim extractor
│       ├── sweep_state.py    <- Append-only JSONL sweep checkpoint (query/source keyed) and progress event helpers
│       ├── sweep_executor.py <- Thread/process worker execution with checkpoint resume, deterministic order, progress events
│       ├── history.py        <- Append-only audit verdict history ledger (JSONL) with unique/repeated finding summaries and baseline diffs
│       ├── report.py         <- Corpus report over existing Evidence Packs (papers, tiers, detectors, codes, verified findings)
│       ├── schedule.py       <- Recurring audit plan builder (cron, systemd timer, Windows schtasks commands)
│       ├── sweep.py          <- Fixed-window discovery -> retraction gate -> JATS/supplements/images -> corroboration -> packs & batch engine
│       ├── detectors/
│       │   ├── __init__.py   <- Detector exports
│       │   ├── prng.py       <- PRNG-seed forensics (PCG64, MT19937, stdlib, R MT19937), chunked 1536-value windows & seed ceilings
│       │   ├── grim.py       <- Exact Fraction GRIM, % GRIM, and GRIMMER with SE/variance rescues
│       │   ├── duplicates.py <- Copy-paste numeric block detector (IDENT/OFFSET/AFFINE) with index/error/axis/constant/grid/xlsx/PDF guards
│       │   ├── statcheck.py  <- Rounding-aware p-value recalculation, scientific notation & impossible domain values
│       │   ├── citations.py  <- Retracted ("zombie") and unverifiable ("ghost") citation checks + metascience guard
│       │   └── images.py     <- Duplicate image bytes/pixels, dHash near-duplicates, overlapping block, NCC offset-shifted, rescaled, orientation & small-angle rotated clones
│       ├── evidence.py       <- Reproducible Evidence Pack builder + fail-closed offline reproduce.py & provenance anchors (incl. R PRNG & image rules)
│       ├── render.py         <- Dark-theme atomic-write 1200x675 AegeanWorks PNG evidence card renderer
│       ├── xthreads.py       <- Weighted 280-char counter, neutral-phrasing tone linter, approval queue
│       └── cli.py            <- Fast lazy-import CLI (audit-table, audit-image, history, report, schedule, verify, verify-all, thread-queue, thread-export, thread-approve, check-doi, sweep, batch)
├── tests/                    <- Offline unit & end-to-end tests
├── demo.py                   <- AI-compat scripted drive (WORLD-DELTA lines)
├── inventory.py              <- AI-compat control inventory
└── .aikit/                   <- Project memory: record, ledger, decisions
```

<!-- aegean:brand-assets:start -->
## 🎨 Brand Assets

> **AIKit-Generated Brand Artwork.** The banner and logo are **generated by AIKit** from procedural artwork. They are illustrative and may not literally depict every feature or the full project scope.
<!-- aegean:brand-assets:end -->

## 📜 License

Litmus is released under the [MIT License](LICENSE). Personal, academic and commercial use are identical and free; [COMMERCIAL.md](COMMERCIAL.md) records that no separate commercial license exists. The license grants permission, not a truth claim: review-tier findings and drafts are not accusations.
