"""Exact-decimal numeric parsing and CSV/TSV/XLSX/XLS/DOCX/PDF table loaders."""

from __future__ import annotations

import contextlib
import csv
import logging
import math
import re
import struct
import threading
import xml.etree.ElementTree as ET
import zipfile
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
        "bias",
        "energy",
        "binding",
        "loss",
        "angle",
        "theta",
        "degree",
        "degrees",
        "shift",
        "mass",
        "mz",
        "retention",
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


def _is_grid_number(cell: str) -> bool:
    cleaned = cell.strip().replace(",", "")
    return bool(cleaned) and bool(_NUMBER_RE.match(cleaned))


def _propagate_merged_cells(row: list[str]) -> list[str]:
    """Carry the last non-empty label rightward, mimicking spreadsheet merged cells."""
    out: list[str] = []
    last = ""
    for cell in row:
        if cell:
            last = cell
        out.append(last)
    return out


def _split_sheet_blocks(
    raw_rows: list[tuple[str, ...]],
    *,
    stem: str,
    sheet_name: str,
    file_hash: str,
    source_file: str,
    caption: str,
    surrounding_text: str,
) -> tuple[PaperTable, ...]:
    """Split a messy worksheet into column/panel blocks with local headers."""
    if len(raw_rows) < 2:
        return ()
    width = max(len(row) for row in raw_rows)
    grid = [[row[col] if col < len(row) else "" for col in range(width)] for row in raw_rows]
    occupancy = [sum(1 for row in grid if row[col]) for col in range(width)]

    runs: list[tuple[int, int]] = []
    col = 0
    while col < width:
        if occupancy[col] >= 2:
            start = col
            while col < width and occupancy[col] >= 2:
                col += 1
            runs.append((start, col))
        else:
            col += 1

    blocks: list[PaperTable] = []
    used_labels: set[str] = set()
    for run_idx, (col_start, col_end) in enumerate(runs, start=1):
        active_cols = list(range(col_start, col_end))
        threshold = max(2, math.ceil(0.6 * len(active_cols)))
        data_start: int | None = None
        for row_idx in range(1, len(grid)):
            dense = sum(1 for c in active_cols if _is_grid_number(grid[row_idx][c])) >= threshold
            if not dense:
                continue
            next_dense = row_idx + 1 < len(grid) and (
                sum(1 for c in active_cols if _is_grid_number(grid[row_idx + 1][c])) >= threshold
            )
            if next_dense or row_idx == len(grid) - 1:
                data_start = row_idx
                break
        if data_start is None or data_start == 0:
            continue

        last_header_idx = data_start - 1
        propagated = [_propagate_merged_cells(grid[r]) for r in range(last_header_idx)]

        boundary_row_idx = -1
        best_count = 0
        for r_idx in range(last_header_idx):
            count = sum(1 for c in active_cols if grid[r_idx][c])
            if count > best_count:
                best_count = count
                boundary_row_idx = r_idx
        boundaries = [col_start]
        if best_count >= 2 and boundary_row_idx >= 0:
            for c in active_cols:
                if grid[boundary_row_idx][c] and c != col_start:
                    boundaries.append(c)
        if len(boundaries) == 1:
            seen_headers: dict[str, int] = {}
            repeated_cols: list[int] = []
            for c in active_cols:
                label_cell = grid[last_header_idx][c]
                if not label_cell:
                    continue
                if label_cell in seen_headers:
                    repeated_cols.append(c)
                    seen_headers = {label_cell: c}
                else:
                    seen_headers[label_cell] = c
            boundaries.extend(repeated_cols)
        boundaries = sorted(set(boundaries + [col_end]))

        for seg_idx, (seg_start, seg_end) in enumerate(zip(boundaries, boundaries[1:]), start=1):
            seg_cols = list(range(seg_start, seg_end))
            headers: list[str] = []
            for c in seg_cols:
                parts: list[str] = []
                for p_row in propagated:
                    val = p_row[c]
                    if val and (not parts or parts[-1] != val):
                        parts.append(val)
                last_val = grid[last_header_idx][c]
                if last_val and (not parts or parts[-1] != last_val):
                    parts.append(last_val)
                headers.append(" / ".join(parts))
            trimmed_headers = list(headers)
            while trimmed_headers and not trimmed_headers[-1]:
                trimmed_headers.pop()
            if not trimmed_headers:
                continue
            seg_width = len(trimmed_headers)

            block_rows: list[tuple[str, ...]] = []
            blank_streak = 0
            for row_idx in range(data_start, len(grid)):
                cells = tuple(grid[row_idx][seg_start : seg_start + seg_width])
                if any(cells):
                    blank_streak = 0
                    block_rows.append(cells)
                else:
                    blank_streak += 1
                    if blank_streak >= 2:
                        break
            if not block_rows:
                continue

            caption_parts: list[str] = []
            for p_row in propagated:
                for c in seg_cols:
                    val = p_row[c]
                    if val and val not in caption_parts:
                        caption_parts.append(val)
            block_caption = " | ".join(caption_parts)[:500] or caption
            label_parts: list[str] = []
            for p_row in propagated:
                val = p_row[seg_start]
                if val and (not label_parts or label_parts[-1] != val):
                    label_parts.append(val)
            label_source = "_".join(label_parts) or grid[last_header_idx][seg_start]
            sanitized = re.sub(r"[^A-Za-z0-9._-]+", "_", label_source)[:48].strip("_")
            if not sanitized:
                sanitized = f"block{run_idx}" if len(boundaries) == 2 else f"block{run_idx}_{seg_idx}"
            base_label = sanitized
            suffix_n = 2
            while sanitized in used_labels:
                sanitized = f"{base_label}_{suffix_n}"
                suffix_n += 1
            used_labels.add(sanitized)
            blocks.append(
                PaperTable(
                    table_id=f"{stem}:{sheet_name}:{sanitized}",
                    source_file=source_file,
                    source_sha256=file_hash,
                    headers=tuple(trimmed_headers),
                    rows=tuple(block_rows),
                    caption=block_caption,
                    surrounding_text=surrounding_text,
                    sheet_name=sheet_name,
                    multi_block=False,
                )
            )
    return tuple(blocks)


def _tables_from_sheet_rows(
    raw_rows: list[tuple[str, ...]],
    *,
    stem: str,
    sheet_name: str,
    file_hash: str,
    source_file: str,
    caption: str,
    surrounding_text: str,
) -> tuple[PaperTable, ...]:
    """Convert non-empty sheet rows into simple or block-split PaperTables."""
    if not raw_rows:
        return ()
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
    multi_block = has_internal_gaps or single_banner or widening
    if multi_block:
        blocks = _split_sheet_blocks(
            raw_rows,
            stem=stem,
            sheet_name=sheet_name,
            file_hash=file_hash,
            source_file=source_file,
            caption=caption,
            surrounding_text=surrounding_text,
        )
        if blocks:
            return blocks
    return (
        PaperTable(
            table_id=f"{stem}:{sheet_name}",
            source_file=source_file,
            source_sha256=file_hash,
            headers=headers,
            rows=data_rows,
            caption=caption,
            surrounding_text=surrounding_text,
            sheet_name=sheet_name,
            multi_block=multi_block,
        ),
    )


def load_xlsx_tables(
    path: Path,
    *,
    caption: str = "",
    surrounding_text: str = "",
) -> tuple[PaperTable, ...]:
    """Load all non-empty worksheets from an Excel .xlsx file, splitting multi-block sheets."""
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
            tables.extend(
                _tables_from_sheet_rows(
                    raw_rows,
                    stem=path.stem,
                    sheet_name=sheet_name,
                    file_hash=file_hash,
                    source_file=path.name,
                    caption=caption,
                    surrounding_text=surrounding_text,
                )
            )
    finally:
        workbook.close()
    return tuple(tables)


def _xls_cell_text(cell) -> str:
    import xlrd

    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return ""
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        value = float(cell.value)
        return str(int(value)) if value.is_integer() else repr(value)
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return "TRUE" if cell.value else "FALSE"
    return str(cell.value).strip()


def _load_delimited_xls_fallback(
    path: Path,
    *,
    caption: str,
    surrounding_text: str,
) -> tuple[PaperTable, ...]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"Unsupported table format: {path.name} is neither BIFF .xls nor UTF-8 text"
        ) from exc
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"Empty .xls supplement: {path.name}")
    delimiter = "\t" if "\t" in lines[0] else ","
    reader = csv.reader(lines, delimiter=delimiter)
    raw_rows = [tuple(cell.strip() for cell in row) for row in reader if any(c.strip() for c in row)]
    headers = raw_rows[0] if raw_rows else ()
    data_rows = tuple(raw_rows[1:]) if len(raw_rows) > 1 else ()
    return (
        PaperTable(
            table_id=path.stem,
            source_file=path.name,
            source_sha256=sha256_file(path),
            headers=headers,
            rows=data_rows,
            caption=caption,
            surrounding_text=surrounding_text,
        ),
    )


def load_xls_tables(
    path: Path,
    *,
    caption: str = "",
    surrounding_text: str = "",
) -> tuple[PaperTable, ...]:
    """Load legacy Excel .xls worksheets via xlrd, falling back to delimited UTF-8 text."""
    try:
        import xlrd
    except ImportError:
        return _load_delimited_xls_fallback(
            path, caption=caption, surrounding_text=surrounding_text
        )
    try:
        workbook = xlrd.open_workbook(path, on_demand=True)
    except (OSError, ValueError, struct.error, xlrd.biffh.XLRDError):
        return _load_delimited_xls_fallback(
            path, caption=caption, surrounding_text=surrounding_text
        )
    file_hash = sha256_file(path)
    tables: list[PaperTable] = []
    try:
        for sheet_name in workbook.sheet_names():
            sheet = workbook.sheet_by_name(sheet_name)
            raw_rows: list[tuple[str, ...]] = []
            for row_idx in range(sheet.nrows):
                cells = tuple(
                    _xls_cell_text(sheet.cell(row_idx, col_idx))
                    for col_idx in range(sheet.ncols)
                )
                if any(cells):
                    raw_rows.append(cells)
            tables.extend(
                _tables_from_sheet_rows(
                    raw_rows,
                    stem=path.stem,
                    sheet_name=sheet_name,
                    file_hash=file_hash,
                    source_file=path.name,
                    caption=caption,
                    surrounding_text=surrounding_text,
                )
            )
    finally:
        workbook.release_resources()
    return tuple(tables)


_DOCX_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _docx_cell_text(cell: ET.Element) -> str:
    parts: list[str] = []
    for node in cell.iter():
        local = node.tag.rsplit("}", 1)[-1]
        if local == "t" and node.text:
            parts.append(node.text)
        elif local == "tab":
            parts.append("\t")
    return " ".join("".join(parts).split())


def load_docx_tables(
    path: Path,
    *,
    caption: str = "",
    surrounding_text: str = "",
    max_xml_bytes: int = 20 * 1024 * 1024,
) -> tuple[PaperTable, ...]:
    """Extract tables from a Word .docx supplement using only the standard library."""
    file_hash = sha256_file(path)
    tables: list[PaperTable] = []
    with zipfile.ZipFile(path) as archive:
        try:
            info = archive.getinfo("word/document.xml")
        except KeyError as exc:
            raise ValueError(f"DOCX missing word/document.xml: {path.name}") from exc
        if info.file_size > max_xml_bytes:
            raise ValueError(f"DOCX document.xml exceeds size limit: {path.name}")
        xml_bytes = archive.read(info)
    root = ET.fromstring(xml_bytes)
    tag_tbl = f"{{{_DOCX_NS}}}tbl"
    tag_tr = f"{{{_DOCX_NS}}}tr"
    tag_tc = f"{{{_DOCX_NS}}}tc"
    for tbl_idx, tbl in enumerate(root.iter(tag_tbl), start=1):
        rows: list[tuple[str, ...]] = []
        for tr in tbl.iter(tag_tr):
            cells = [_docx_cell_text(tc) for tc in tr.iter(tag_tc)]
            if any(cells):
                rows.append(tuple(cells))
        if len(rows) < 2:
            continue
        tables.append(
            PaperTable(
                table_id=f"{path.stem}:table{tbl_idx}",
                source_file=path.name,
                source_sha256=file_hash,
                headers=rows[0],
                rows=tuple(rows[1:]),
                caption=caption,
                surrounding_text=surrounding_text,
                sheet_name=f"table{tbl_idx}",
            )
        )
    return tuple(tables)


_PDF_NUMERIC_TOKEN_RE = re.compile(
    r"^[+\-\u2212]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+\-]?\d+)?$"
)
_PDF_FIELD_SPLIT_RE = re.compile(r"\s{2,}|\t+")
_PDF_MIN_TABLE_ROWS = 10
_PDF_MAX_TABLE_ROWS = 500
_PDF_HEADER_LOOKBACK = 3
_PDF_GROUP_LOOKBACK = 2


_PDF_LOG_LOCK = threading.Lock()


@contextlib.contextmanager
def _quiet_pdf_logger():
    """Silence pypdf's internal warning logger while extracting text (keeps stderr JSON clean)."""
    logger = logging.getLogger("pypdf")
    with _PDF_LOG_LOCK:
        previous_level = logger.level
        logger.setLevel(logging.ERROR)
        try:
            yield
        finally:
            logger.setLevel(previous_level)


def _read_pdf_pages(path: Path, *, layout: bool) -> list[str]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        with _quiet_pdf_logger():
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                raise ValueError(f"Encrypted PDF supplement is not supported: {path.name}")
            pages: list[str] = []
            for page in reader.pages:
                if layout:
                    pages.append(page.extract_text(extraction_mode="layout") or "")
                else:
                    pages.append(page.extract_text() or "")
    except (OSError, ValueError, KeyError, TypeError, PdfReadError) as exc:
        raise ValueError(f"Unsupported PDF supplement {path.name}: {exc}") from exc
    return pages


def extract_pdf_pages(path: Path) -> list[str]:
    """Extract per-page plain text from a PDF supplement using pypdf."""
    return _read_pdf_pages(path, layout=False)


def extract_pdf_layout_pages(path: Path) -> list[str]:
    """Extract per-page layout-preserving text (coordinate-based column spacing) using pypdf."""
    return _read_pdf_pages(path, layout=True)


def _split_pdf_fields(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped:
        return []
    parts = [part.strip() for part in _PDF_FIELD_SPLIT_RE.split(stripped) if part.strip()]
    if len(parts) >= 2:
        return parts
    return stripped.split()


def _is_pdf_numeric_field(cell: str) -> bool:
    cleaned = cell.replace(",", "").strip()
    return bool(cleaned) and bool(_PDF_NUMERIC_TOKEN_RE.match(cleaned))


def _pdf_numeric_mask(fields: list[str]) -> tuple[bool, ...]:
    return tuple(_is_pdf_numeric_field(cell) for cell in fields)


def _pdf_fields_with_positions(line: str) -> list[tuple[str, int]]:
    """Split a PDF line like `_split_pdf_fields`, keeping each field's start column."""
    fields: list[tuple[str, int]] = []
    prev = 0
    for match in _PDF_FIELD_SPLIT_RE.finditer(line):
        segment = line[prev : match.start()]
        stripped = segment.strip()
        if stripped:
            lead = len(segment) - len(segment.lstrip())
            fields.append((stripped, prev + lead))
        prev = match.end()
    segment = line[prev:]
    stripped = segment.strip()
    if stripped:
        lead = len(segment) - len(segment.lstrip())
        fields.append((stripped, prev + lead))
    if len(fields) >= 2:
        return fields
    return [(match.group(0), match.start()) for match in re.finditer(r"\S+", line)]


def _pdf_group_header_rows(lines: list[str], sub_index: int, width: int) -> list[list[tuple[str, int]]]:
    """Return upper header rows (fewer fields than data) positioned above the sub-header row."""
    rows: list[list[tuple[str, int]]] = []
    for back in range(sub_index - 1, max(-1, sub_index - 1 - _PDF_GROUP_LOOKBACK), -1):
        cells = _pdf_fields_with_positions(lines[back])
        if len(cells) < 2 or len(cells) >= width:
            continue
        if any(_is_pdf_numeric_field(text) for text, _ in cells):
            continue
        if len({pos for _, pos in cells}) != len(cells):
            continue
        rows.append(cells)
    return rows


def _pdf_stitch_group_headers(
    sub_cells: list[tuple[str, int]],
    group_rows: list[list[tuple[str, int]]],
) -> list[str]:
    """Prefix sub-header names with spanning upper group labels mapped by column position."""
    headers = [text for text, _ in sub_cells]
    col_positions = [pos for _, pos in sub_cells]
    if not col_positions:
        return headers
    for cells in reversed(group_rows):
        anchors: list[tuple[int, str]] = []
        for group_text, group_pos in sorted(cells, key=lambda item: item[1]):
            best_idx = 0
            best_dist = abs(col_positions[0] - group_pos)
            for idx in range(1, len(col_positions)):
                dist = abs(col_positions[idx] - group_pos)
                if dist < best_dist:
                    best_dist = dist
                    best_idx = idx
            anchors.append((best_idx, group_text))
        anchors.sort(key=lambda item: item[0])
        indices = [idx for idx, _ in anchors]
        if len(set(indices)) != len(indices):
            continue
        assigned = [""] * len(sub_cells)
        assigned_any = False
        for anchor_pos, (start_idx, label) in enumerate(anchors):
            end_idx = anchors[anchor_pos + 1][0] if anchor_pos + 1 < len(anchors) else len(sub_cells)
            for idx in range(start_idx, end_idx):
                assigned[idx] = label
                assigned_any = True
        if not assigned_any:
            continue
        merged: list[str] = []
        for label, name in zip(assigned, headers):
            if label and label.lower() != name.strip().lower() and not name.lower().startswith(
                label.lower() + " / "
            ):
                merged.append(f"{label} / {name}")
            else:
                merged.append(name)
        headers = merged
    return headers


def _pdf_header_for_run(lines: list[str], start: int, width: int, table_index: int) -> tuple[str, ...]:
    sub_index: int | None = None
    for back in range(start - 1, max(-1, start - 1 - _PDF_HEADER_LOOKBACK), -1):
        fields = _split_pdf_fields(lines[back])
        if len(fields) != width:
            continue
        if all(_is_pdf_numeric_field(cell) for cell in fields):
            continue
        sub_index = back
        break
    if sub_index is None:
        return tuple(f"col_{idx}" for idx in range(1, width + 1))

    sub_fields = _split_pdf_fields(lines[sub_index])
    sub_cells = _pdf_fields_with_positions(lines[sub_index])
    if len(sub_cells) != width:
        sub_cells = [(text, idx) for idx, text in enumerate(sub_fields)]
    headers = _pdf_stitch_group_headers(
        sub_cells, _pdf_group_header_rows(lines, sub_index, width)
    )
    deduped: list[str] = []
    seen: dict[str, int] = {}
    for idx, raw_name in enumerate(headers, start=1):
        name = raw_name.strip() or f"col_{idx}"
        count = seen.get(name, 0) + 1
        seen[name] = count
        deduped.append(name if count == 1 else f"{name}_{count}")
    return tuple(deduped)


def _pdf_tables_from_page_lines(
    *,
    path: Path,
    file_hash: str,
    page_num: int,
    page_text: str,
    caption: str,
    surrounding_text: str,
) -> list[PaperTable]:
    lines = [line for line in page_text.splitlines() if line.strip()]
    tables: list[PaperTable] = []
    pos = 0
    table_idx = 0
    while pos < len(lines):
        fields = _split_pdf_fields(lines[pos])
        mask = _pdf_numeric_mask(fields)
        if len(fields) < 2 or len(mask) != len(fields) or sum(mask) < 1:
            pos += 1
            continue
        run: list[list[str]] = [fields]
        cursor = pos + 1
        while cursor < len(lines) and len(run) < _PDF_MAX_TABLE_ROWS:
            next_fields = _split_pdf_fields(lines[cursor])
            if len(next_fields) != len(fields):
                break
            if _pdf_numeric_mask(next_fields) != mask:
                break
            run.append(next_fields)
            cursor += 1
        if len(run) < _PDF_MIN_TABLE_ROWS:
            pos += 1
            continue
        table_idx += 1
        headers = _pdf_header_for_run(lines, pos, len(fields), table_idx)
        table_caption = f"PDF {path.name} page {page_num}"
        if pos > 0:
            context_parts: list[str] = []
            for context_line in lines[max(0, pos - 3) : pos]:
                cleaned = " ".join(context_line.split())[:160]
                if cleaned and cleaned not in context_parts:
                    context_parts.append(cleaned)
            if context_parts:
                table_caption = f"{table_caption} | {' | '.join(context_parts)}"
        if caption:
            table_caption = f"{caption} | {table_caption}"
        tables.append(
            PaperTable(
                table_id=f"{path.stem}:p{page_num}:t{table_idx}",
                source_file=path.name,
                source_sha256=file_hash,
                headers=headers,
                rows=tuple(tuple(row) for row in run),
                caption=table_caption,
                surrounding_text=surrounding_text,
                sheet_name=f"p{page_num}",
            )
        )
        pos = cursor
    return tables


def load_pdf_tables(
    path: Path,
    *,
    pages: list[str] | None = None,
    layout_pages: list[str] | None = None,
    caption: str = "",
    surrounding_text: str = "",
) -> tuple[PaperTable, ...]:
    """Reconstruct numeric table runs from PDF pages, preferring coordinate-spaced layout text."""
    file_hash = sha256_file(path)
    page_texts = pages if pages is not None else extract_pdf_pages(path)
    if layout_pages is None:
        try:
            layout_pages = extract_pdf_layout_pages(path)
        except ValueError:
            layout_pages = []
    tables: list[PaperTable] = []
    for page_idx, page_text in enumerate(page_texts):
        page_num = page_idx + 1
        page_tables: list[PaperTable] = []
        if page_idx < len(layout_pages) and layout_pages[page_idx].strip():
            page_tables = _pdf_tables_from_page_lines(
                path=path,
                file_hash=file_hash,
                page_num=page_num,
                page_text=layout_pages[page_idx],
                caption=caption,
                surrounding_text=surrounding_text,
            )
        if not page_tables:
            page_tables = _pdf_tables_from_page_lines(
                path=path,
                file_hash=file_hash,
                page_num=page_num,
                page_text=page_text,
                caption=caption,
                surrounding_text=surrounding_text,
            )
        tables.extend(page_tables)
    return tuple(tables)


def load_tables_from_path(
    path: Path,
    *,
    caption: str = "",
    surrounding_text: str = "",
) -> tuple[PaperTable, ...]:
    """Dispatch table loading by file extension (.csv, .tsv, .xlsx, .xls, .docx, .pdf)."""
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
    if suffix == ".xls":
        return load_xls_tables(
            path,
            caption=caption,
            surrounding_text=surrounding_text,
        )
    if suffix == ".docx":
        return load_docx_tables(
            path,
            caption=caption,
            surrounding_text=surrounding_text,
        )
    if suffix == ".pdf":
        return load_pdf_tables(
            path,
            caption=caption,
            surrounding_text=surrounding_text,
        )
    raise ValueError(
        "Unsupported table format: "
        f"{path.suffix!r} (expected .csv, .tsv, .xlsx, .xls, .docx, or .pdf)"
    )
