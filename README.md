# Litmus

[![Built with AIKit](https://img.shields.io/badge/built%20with-AIKit-6f42c1)](https://github.com/AegeanWorks/AIKit)

Local-first scientific data forensics: audit peer-reviewed papers for PRNG-seeded tables, GRIM/GRIMMER impossibilities, duplicate blocks, and retracted citations with reproducible proof bundles.

## ⚡ 30-Second Cold-Start Quick Reference

- **Runtime Prerequisites**: Python 3.11+ (`numpy`, `scipy`, `Pillow`, `openpyxl` declared in `pyproject.toml`)
- **Canonical Regression Shield Gate**:
```bash
python -m unittest discover -s tests
```

### Quick CLI Usage
```bash
# Audit a supplementary CSV/TSV/XLSX/DOCX table and emit reproducible evidence packs + PNG card + X thread draft
PYTHONPATH=src python -m litmus.cli audit-table supp_s1.csv --doi 10.1038/example --title "Paper Title" --journal "Nature" --year 2026 --render-card

# Independently verify an evidence pack offline (checks pack provenance anchors and recomputes the finding)
PYTHONPATH=src python -m litmus.cli verify findings/<finding_id>

# Approve a drafted @AegeanWorks X thread after human review
PYTHONPATH=src python -m litmus.cli thread-approve findings/<finding_id> --reviewer <name>

# Check Crossref (Retraction Watch `updated-by`) + OpenAlex ($0 singleton) retraction status
PYTHONPATH=src python -m litmus.cli check-doi 10.1016/s0140-6736(97)11096-0

# Sweep recent open-access papers (Europe PMC / NCBI PMC / OpenAlex) and emit verified evidence packs + PNG cards
PYTHONPATH=src python -m litmus.cli sweep --source ncbi --limit 10 --workers 4 --max-citations 0 --render-card

# Run multiple independent queries concurrently from a JSON manifest (shared cache, isolated <out>/<id> dirs)
PYTHONPATH=src python -m litmus.cli batch jobs.json --workers 4
```

`litmus sweep` also fetches publisher-hosted supplementary tables directly from JATS hrefs for PLOS
(`journals.plos.org`, PLOS One plus Biology, Genetics, Computational Biology, Pathogens, Medicine,
NTDs, Digital Health, Water and Climate) and Springer Nature (`static-content.springer.com`,
including *Nature Communications* and *Scientific Reports*) when Europe PMC's supplementary ZIP
endpoint is unavailable. Direct `.csv`, `.tsv`, `.xlsx`, `.docx` and `.zip` (tabular members only)
supplements are parsed; multi-block worksheets are split into panel blocks with merged-cell header
resolution, and discovery uses a fixed 200-paper window so `--offline` replays work at any `--limit`.
Pass `--full-seeds` to scan the full PRNG seed bank (0–1000, 1990–2026, magic seeds) instead of the
compact seed bank, `--include-review` to also write packs for `NEEDS_HUMAN_REVIEW` findings (never
auto-posted), and `--max-citations 0` to focus quickly on data-table forensics (PRNG, GRIM/GRIMMER,
duplicates, statcheck) without bibliography verification.

### Concurrent analysis
- `sweep --workers N` audits up to N papers at once with a thread pool and preserves deterministic
  input order in the JSON summary (`workers` field reports the requested count; default 4 in the
  CLI, 1 in the library).
- `batch jobs.json --workers N` runs multiple sweep queries concurrently; each job gets its own
  `<out>/<id>` directory and supports per-job overrides for `limit`, `source`, `max_citations`,
  `render_card`, `check_suppl`, `include_review`, and `full_seeds`. A failing job is isolated in the
  JSON report (`jobs_failed`) while other jobs continue.
- The content-addressed SHA-256 cache is safe for concurrent threads and processes: atomic
  temp-file writes, per-URL in-flight deduplication inside one process, and a thread-safe per-host
  throttle (`eutils.ncbi.nlm.nih.gov` at 3 req/s without an API key) avoid duplicate downloads and
  429 storms. Evidence Pack files and PNG cards are written atomically.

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
├── .gitignore                <- transient AIKit state excluded
├── ASSETS.md                 <- Asset/data manifest: what the license covers
├── COMMERCIAL.md             <- Commercial licensing terms
├── LICENSE                   <- Aegean Science License 1.1 (ASL-1.1)
├── LICENSES/                 <- REUSE license texts
├── REUSE.toml                <- Machine-readable SPDX metadata
├── README.md                 <- Project overview and quick reference
├── assets/                   <- Brand logo and social preview SVGs
├── pyproject.toml            <- Package metadata and declared dependencies
├── src/                      <- Python package root
│   └── litmus/
│       ├── __init__.py       <- Package version
│       ├── models.py         <- Frozen DTOs (ParsedNumber, PaperTable, Finding, ConfidenceTier)
│       ├── io_utils.py       <- Atomic writes (temp+fsync+replace), SHA-256, canonical JSON
│       ├── parse.py          <- Exact-Decimal parser, summary/auxiliary guards & CSV/TSV/XLSX/DOCX loader (panel-splitting merged-cell blocks)
│       ├── context.py        <- Mandatory text-context disclosure/allocation/toy guard
│       ├── ingest.py         <- Thread-safe SHA-256 cache (in-flight dedupe + host throttle), Europe PMC, Crossref, OpenAlex, direct PLOS/Springer supplements
│       ├── jats.py           <- Namespace-safe JATS XML rowspan/colspan table, citation, and stat-claim extractor
│       ├── sweep.py          <- Fixed-window discovery -> retraction gate -> JATS/supplements -> concurrent worker-pool sweep & batch engine
│       ├── detectors/
│       │   ├── __init__.py   <- Detector exports
│       │   ├── prng.py       <- PRNG-seed forensics (PCG64, MT19937, stdlib), chunked 1536-value windows & full/compact seed banks
│       │   ├── grim.py       <- Exact Fraction GRIM, % GRIM, and GRIMMER with SE/variance rescues
│       │   ├── duplicates.py <- Copy-paste numeric block detector (IDENT/OFFSET/AFFINE) with index/error/axis/constant/grid/xlsx guards
│       │   ├── statcheck.py  <- Rounding-aware p-value recalculation, scientific notation & impossible domain values
│       │   └── citations.py  <- Retracted ("zombie") and unverifiable ("ghost") citation checks + metascience guard
│       ├── evidence.py       <- Reproducible Evidence Pack builder + fail-closed offline reproduce.py & provenance anchors
│       ├── render.py         <- Dark-theme atomic-write 1200x675 AegeanWorks PNG evidence card renderer
│       ├── xthreads.py       <- Weighted 280-char counter, neutral-phrasing tone linter, approval queue
│       └── cli.py            <- Fast lazy-import CLI (audit-table, verify, thread-approve, check-doi, sweep, batch)
├── tests/                    <- Offline unit & end-to-end tests
├── demo.py                   <- AI-compat scripted drive (WORLD-DELTA lines)
├── inventory.py              <- AI-compat control inventory
└── .aikit/                   <- Project memory: record, ledger, decisions
```

## 📜 License

Free for non-commercial research and teaching under the Aegean Science License 1.1 (ASL-1.1); see [LICENSE](LICENSE). It allows publication, reproducibility sharing, text/data mining and non-commercial ML training. Commercial or industry-sponsored use needs the Aegean Commercial License 1.0 (ACL-1.0); see [COMMERCIAL.md](COMMERCIAL.md).
