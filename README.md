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
# Audit a supplementary CSV/TSV/XLSX table and emit reproducible evidence packs + PNG card + X thread draft
PYTHONPATH=src python -m litmus.cli audit-table supp_s1.csv --doi 10.1038/example --title "Paper Title" --journal "Nature" --year 2026 --render-card

# Independently verify an evidence pack offline
PYTHONPATH=src python -m litmus.cli verify findings/<finding_id>

# Approve a drafted @AegeanWorks X thread after human review
PYTHONPATH=src python -m litmus.cli thread-approve findings/<finding_id> --reviewer <name>

# Check Crossref (Retraction Watch `updated-by`) + OpenAlex ($0 singleton) retraction status
PYTHONPATH=src python -m litmus.cli check-doi 10.1016/s0140-6736(97)11096-0

# Sweep recent open-access Europe PMC papers and emit verified evidence packs + PNG cards
PYTHONPATH=src python -m litmus.cli sweep --limit 10 --render-card
```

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
│       ├── parse.py          <- Exact-Decimal parser (trailing-zero precision) & CSV/TSV/XLSX loader
│       ├── context.py        <- Mandatory text-context disclosure/allocation/toy guard
│       ├── ingest.py         <- SHA-256 cache + Europe PMC, Crossref (`updated-by`), OpenAlex ($0)
│       ├── jats.py           <- Namespace-safe JATS XML table, citation, and stat-claim extractor
│       ├── sweep.py          <- End-to-end Europe PMC -> Crossref -> OpenAlex -> detector sweep engine
│       ├── detectors/
│       │   ├── __init__.py   <- Detector exports
│       │   ├── prng.py       <- PRNG-seed forensics (PCG64, MT19937, stdlib) with log10_fp <= -9 bound
│       │   ├── grim.py       <- Exact Fraction GRIM, % GRIM, and GRIMMER with SE/variance rescues
│       │   ├── duplicates.py <- Copy-paste numeric block detector (IDENT/OFFSET/AFFINE)
│       │   ├── statcheck.py  <- Rounding-aware p-value recalculation & impossible domain values
│       │   └── citations.py  <- Retracted ("zombie") and unverifiable ("ghost") citation checks
│       ├── evidence.py       <- Reproducible Evidence Pack builder + standalone offline reproduce.py
│       ├── render.py         <- Dark-theme 1200x675 AegeanWorks PNG evidence card renderer
│       ├── xthreads.py       <- Weighted 280-char counter, neutral-phrasing tone linter, approval queue
│       └── cli.py            <- Fast lazy-import CLI (audit-table, verify, thread-approve, check-doi)
├── tests/                    <- Offline unit & end-to-end tests
├── demo.py                   <- AI-compat scripted drive (WORLD-DELTA lines)
├── inventory.py              <- AI-compat control inventory
└── .aikit/                   <- Project memory: record, ledger, decisions
```

## 📜 License

Free for non-commercial research and teaching under the Aegean Science License 1.1 (ASL-1.1); see [LICENSE](LICENSE). It allows publication, reproducibility sharing, text/data mining and non-commercial ML training. Commercial or industry-sponsored use needs the Aegean Commercial License 1.0 (ACL-1.0); see [COMMERCIAL.md](COMMERCIAL.md).
