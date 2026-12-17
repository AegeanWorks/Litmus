"""Exact-decimal numeric parsing and CSV/TSV/XLSX table loaders."""

from __future__ import annotations

import csv
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from litmus.io_utils import sha256_file
from litmus.models import PaperTable, ParsedNumber

_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_SUP_TRANSLATION = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
_SCI_P_RE = re.compile(
    r"^([+-]?(?:\d+(?:\.\d+)?|\.\d+))(?:[eE]([+-]?\d+)|(?:×|x|\*)\s*10(?:\s*(?:\^|\*\*)\s*|\s*)(.+))$",
    re.IGNORECASE,
)


def normalize_p_value(raw: str) -> str:
    """Normalize plain or scientific-notation p-values (e.g. '5.8 × 10⁻⁴') to a decimal string."""
    text = raw.strip().replace("\u2212", "-").replace("\u2013", "-")
    compact = text.replace(" ", "")
    match = _SCI_P_RE.match(compact)
    if not match:
        return text
    mantissa = match.group(1)
    exponent_raw = match.group(2) if match.group(2) is not None else match.group(3)
    exponent = exponent_raw.translate(_SUP_TRANSLATION).lstrip("^").lstrip("*").lstrip("+")
    try:
        value = Decimal(mantissa) * (Decimal(10) ** int(exponent))
    except (InvalidOperation, ValueError):
        return text
    if not value.is_finite():
        return text
    return format(value, "f")
_SUMMARY_ROW_LABELS = frozenset(
    {
        "sem",
        "se",
        "sd",
        "se m",
        "s.e.m",
        "s.e.m.",
        "s.e.",
        "s.e",
        "s.d.",
        "s.d",
        "pooled sem",
        "pooled se",
        "pooled sd",
        "mean",
        "means",
        "average",
        "avg",
        "overall mean",
        "overall means",
        "mean ± sd",
        "mean±sd",
        "mean (sd)",
        "mean(sd)",
        "total",
        "sum",
        "p-value",
        "p value",
        "pvalues",
        "p-values",
        "sig",
        "significance",
        "cv",
        "rmse",
        "rse",
    }
)
_SUMMARY_ROW_RE = re.compile(
    r"^(?:pooled\s+)?(?:s\.?e\.?m\.?|s\.?e\.?|s\.?d\.?)$"
    r"|^(?:overall\s+)?means?(?:\s*(?:±|\+/-)\s*s\.?d\.?)?$",
    re.IGNORECASE,
)


def is_summary_label(text: str) -> bool:
    """Return True when a table cell label names a pooled/summary statistic."""
    cleaned = " ".join(text.strip().lower().split())
    if not cleaned or len(cleaned) > 40:
        return False
    return cleaned in _SUMMARY_ROW_LABELS or bool(_SUMMARY_ROW_RE.match(cleaned))


def is_summary_row(row: tuple[str, ...] | list[str]) -> bool:
    """Return True when any non-numeric cell in a row names a summary statistic."""
    return any(is_summary_label(cell) for cell in row if cell and not _NUMBER_RE.match(cell.strip()))


_AUXILIARY_HEADER_TOKENS = frozenset(
    {
        "err",
        "error",
        "errors",
        "se",
        "sem",
        "sd",
        "std",
        "stdev",
        "stddev",
        "stderr",
        "uncert",
        "uncertainty",
        "uncertainties",
        "ci",
        "cv",
        "rmse",
        "rse",
        "time",
        "field",
        "wavelength",
        "wavenumber",
        "frequency",
        "voltage",
        "temp",
        "temperature",
        "pressure",
        "epoch",
        "frame",
        "cycle",
        "dose",
        "concentration",
    }
)


def is_auxiliary_header(name: str) -> bool:
    """Return True for error/uncertainty or sweep-axis column names."""
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", name.lower()) if tok]
    return any(tok in _AUXILIARY_HEADER_TOKENS for tok in tokens)


def parse_exact_number(
    raw: str,
    *,
    row: int = 0,
    col: int = 0,
    table_id: str = "",
    extraction_confidence: float = 1.0,
) -> ParsedNumber | None:
    """Parse a raw string into an exact Decimal preserving trailing zeros."""
    cleaned = raw.strip().replace(",", "")
    if not cleaned or not _NUMBER_RE.match(cleaned):
        return None
    try:
        dec = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not dec.is_finite():
        return None
    if "." in cleaned:
        decimals = len(cleaned.split(".", 1)[1])
    else:
        decimals = 0
    return ParsedNumber(
        raw=cleaned,
        value=dec,
        decimals=decimals,
        row=row,
        col=col,
        table_id=table_id,
        extraction_confidence=extraction_confidence,
    )


def extract_numeric_column(
    table: PaperTable,
    col_index: int,
    *,
    extraction_confidence: float = 1.0,
) -> tuple[ParsedNumber, ...]:
    """Extract all valid exact numbers from one column of a PaperTable."""
    values: list[ParsedNumber] = []
    for row_idx, row in enumerate(table.rows):
        if is_summary_row(row):
            continue
        if col_index >= len(row):
            continue
        parsed = parse_exact_number(
            row[col_index],
            row=row_idx,
            col=col_index,
            table_id=table.table_id,
            extraction_confidence=extraction_confidence,
        )
        if parsed is not None:
            values.append(parsed)
    return tuple(values)


def load_delimited_table(
    path: Path,
    *,
    table_id: str | None = None,
    caption: str = "",
    surrounding_text: str = "",
) -> PaperTable:
    """Load a CSV or TSV supplementary file into an immutable PaperTable."""
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    file_hash = sha256_file(path)
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        raw_rows = [tuple(cell.strip() for cell in r) for r in reader if any(c.strip() for c in r)]
    headers = raw_rows[0] if raw_rows else ()
    data_rows = tuple(raw_rows[1:]) if len(raw_rows) > 1 else ()
    return PaperTable(
        table_id=table_id or path.stem,
        source_file=path.name,
        source_sha256=file_hash,
        headers=headers,
        rows=data_rows,
        caption=caption,
        surrounding_text=surrounding_text,
    )


def load_xlsx_tables(
    path: Path,
    *,
    caption: str = "",
    surrounding_text: str = "",
) -> tuple[PaperTable, ...]:
    """Load all non-empty worksheets from an Excel .xlsx file."""
    import openpyxl

    file_hash = sha256_file(path)
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    tables: list[PaperTable] = []
    try:
        for sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
            raw_rows: list[tuple[str, ...]] = []
            for row in sheet.iter_rows(values_only=True):
                cells = tuple("" if cell is None else str(cell).strip() for cell in row)
                if any(cells):
                    raw_rows.append(cells)
            if not raw_rows:
                continue
            headers = raw_rows[0]
            data_rows = tuple(raw_rows[1:]) if len(raw_rows) > 1 else ()
            trimmed = list(headers)
            while trimmed and not trimmed[-1]:
                trimmed.pop()
            while trimmed and not trimmed[0]:
                trimmed.pop(0)
            has_internal_gaps = any(not cell for cell in trimmed)
            single_banner = (
                len(trimmed) == 1
                and any(
                    len([cell for cell in row if cell]) > 1 for row in raw_rows[1:]
                )
            )
            top_counts = [len([cell for cell in row if cell]) for row in raw_rows[:3]]
            widening = bool(top_counts) and max(top_counts[1:] or [0]) > top_counts[0]
            tables.append(
                PaperTable(
                    table_id=f"{path.stem}:{sheet_name}",
                    source_file=path.name,
                    source_sha256=file_hash,
                    headers=headers,
                    rows=data_rows,
                    caption=caption,
                    surrounding_text=surrounding_text,
                    sheet_name=sheet_name,
                    multi_block=has_internal_gaps or single_banner or widening,
                )
            )
    finally:
        workbook.close()
    return tuple(tables)


def load_tables_from_path(
    path: Path,
    *,
    caption: str = "",
    surrounding_text: str = "",
) -> tuple[PaperTable, ...]:
    """Dispatch table loading by file extension (.csv, .tsv, .xlsx)."""
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        return (
            load_delimited_table(
                path,
                caption=caption,
                surrounding_text=surrounding_text,
            ),
        )
    if suffix == ".xlsx":
        return load_xlsx_tables(
            path,
            caption=caption,
            surrounding_text=surrounding_text,
        )
    raise ValueError(f"Unsupported table format: {path.suffix!r} (expected .csv, .tsv, or .xlsx)")
