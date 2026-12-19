"""Pairwise duplicate / copy-paste numeric block detector across table columns."""

from __future__ import annotations

import dataclasses
import math
import re
from decimal import Decimal

from litmus.models import ConfidenceTier, Finding, PaperTable, ParsedNumber
from litmus.parse import extract_numeric_column, is_auxiliary_header, is_summary_label

_TRIVIAL_VALUES = frozenset({Decimal("0"), Decimal("1"), Decimal("-1"), Decimal("100")})
WIDE_TABLE_REVIEW_COLUMNS = 32
CROSS_TABLE_COLLAPSE_THRESHOLD = 5
_INDEX_HEADER_RE = re.compile(
    r"^(?:#|id|index|rank|s\.?\s*no\.?|serial(?:\s*(?:no\.?|number))?|no\.)$",
    re.IGNORECASE,
)


def _is_index_header(name: str) -> bool:
    return bool(_INDEX_HEADER_RE.match(name.strip()))


def _is_sequential_index(series: tuple[ParsedNumber, ...]) -> bool:
    if len(series) < 3:
        return False
    ints: list[int] = []
    for item in series:
        if item.decimals != 0:
            return False
        ints.append(int(item.value))
    return ints[0] in (0, 1) and all(ints[i + 1] == ints[i] + 1 for i in range(len(ints) - 1))


def _is_constant(series: tuple[ParsedNumber, ...]) -> bool:
    return len({item.value for item in series}) <= 1


def _is_regular_grid(series: tuple[ParsedNumber, ...]) -> bool:
    """Return True for constant-step monotone sweep/axis values (energy, angle, time grids)."""
    if len(series) < 8:
        return False
    values = [item.value for item in series]
    first = values[1] - values[0]
    if first == 0:
        return False
    tol = Decimal("1e-9") * max(Decimal(1), abs(first))
    return all(abs((values[i + 1] - values[i]) - first) <= tol for i in range(1, len(values) - 1))


def _column_is_nontrivial(col: tuple[ParsedNumber, ...]) -> bool:
    distinct = {v.value for v in col}
    if len(distinct) < 3:
        return False
    return not distinct.issubset(_TRIVIAL_VALUES)


def _duplicate_proof(
    *,
    pattern: str,
    n: int,
    k_cells: int,
    total_pairs: int,
    log10_fp: float,
    a_vals: tuple[ParsedNumber, ...],
    b_vals: tuple[ParsedNumber, ...],
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    proof: dict[str, object] = {
        "pattern": pattern,
        "n": n,
        "k_cells": k_cells,
        "total_pairs": total_pairs,
        "log10_fp": round(log10_fp, 3),
        "values_a": [v.raw for v in a_vals],
        "values_b": [v.raw for v in b_vals],
    }
    if extra:
        proof.update(extra)
    return proof


def _check_pair(
    col_a: tuple[ParsedNumber, ...],
    col_b: tuple[ParsedNumber, ...],
    *,
    loc_a: str,
    loc_b: str,
    total_pairs: int,
    force_review: bool = False,
) -> Finding | None:
    n = min(len(col_a), len(col_b))
    if n < 8:
        return None
    a_vals = col_a[:n]
    b_vals = col_b[:n]
    if not (_column_is_nontrivial(a_vals) and _column_is_nontrivial(b_vals)):
        return None

    max_d = max(max(v.decimals for v in a_vals), max(v.decimals for v in b_vals))
    scale = 10**max_d
    xa = [int((v.value * scale).to_integral_value()) for v in a_vals]
    xb = [int((v.value * scale).to_integral_value()) for v in b_vals]
    k_cells = max(max(xa) - min(xa) + 1, max(xb) - min(xb) + 1)
    if k_cells < 10:
        return None

    # 1. Exact identical copy
    if xa == xb:
        log10_fp = math.log10(max(1, total_pairs)) - n * math.log10(k_cells)
        tier = (
            ConfidenceTier.VERIFIED_ANOMALY
            if log10_fp <= -9.0 and not force_review
            else ConfidenceTier.NEEDS_HUMAN_REVIEW
        )
        return Finding(
            detector="DUPLICATE_BLOCK",
            code="DUP_IDENTICAL",
            tier=tier,
            summary=(
                f"Columns {loc_a} and {loc_b} contain {n} identical numeric values "
                f"(log10_fp={log10_fp:.1f})."
            ),
            location=f"{loc_a} <-> {loc_b}",
            log10_fp=round(log10_fp, 3),
            reported_values=tuple(v.raw for v in a_vals[:6]),
            proof=_duplicate_proof(
                pattern="IDENT",
                n=n,
                k_cells=k_cells,
                total_pairs=total_pairs,
                log10_fp=log10_fp,
                a_vals=a_vals,
                b_vals=b_vals,
            ),
            public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
        )

    # 2. Constant additive offset: xb[i] - xa[i] == const != 0
    offset_scaled = xb[0] - xa[0]
    if offset_scaled != 0 and all(xb[i] - xa[i] == offset_scaled for i in range(1, n)):
        log10_fp = math.log10(max(1, total_pairs)) - (n - 1) * math.log10(k_cells)
        tier = (
            ConfidenceTier.VERIFIED_ANOMALY
            if log10_fp <= -9.0 and not force_review
            else ConfidenceTier.NEEDS_HUMAN_REVIEW
        )
        offset_val = Decimal(offset_scaled) / Decimal(scale)
        return Finding(
            detector="DUPLICATE_BLOCK",
            code="DUP_OFFSET",
            tier=tier,
            summary=(
                f"Column {loc_b} equals {loc_a} + {offset_val} across {n} values "
                f"(log10_fp={log10_fp:.1f})."
            ),
            location=f"{loc_a} <-> {loc_b}",
            log10_fp=round(log10_fp, 3),
            reported_values=tuple(v.raw for v in b_vals[:6]),
            proof=_duplicate_proof(
                pattern="OFFSET",
                n=n,
                k_cells=k_cells,
                total_pairs=total_pairs,
                log10_fp=log10_fp,
                a_vals=a_vals,
                b_vals=b_vals,
                extra={"offset": str(offset_val)},
            ),
            public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
        )

    # 3. Exact affine transform (requires n >= 12 and >= 4 distinct values)
    if n >= 12 and len(set(xa)) >= 4:
        first_diff = next((i for i in range(1, n) if xa[i] != xa[0]), None)
        if first_diff is not None:
            quick_slope = (xb[first_diff] - xb[0]) / (xa[first_diff] - xa[0])
            quick_intercept = xb[0] - quick_slope * xa[0]
            quick_ok = abs(quick_slope) > 1e-9
            if quick_ok:
                checked = 0
                for i in range(n):
                    if xa[i] == xa[0]:
                        continue
                    if abs(quick_slope * xa[i] + quick_intercept - xb[i]) > 1.0:
                        quick_ok = False
                        break
                    checked += 1
                    if checked >= 6:
                        break
            if quick_ok:
                mean_a = sum(xa) / n
                mean_b = sum(xb) / n
                var_a = sum((v - mean_a) ** 2 for v in xa)
                if var_a > 0:
                    slope = sum((xa[i] - mean_a) * (xb[i] - mean_b) for i in range(n)) / var_a
                    intercept = mean_b - slope * mean_a
                    if abs(slope) > 1e-9 and all(abs(slope * xa[i] + intercept - xb[i]) <= 0.5 + 1e-6 for i in range(n)):
                        log10_fp = math.log10(max(1, total_pairs)) - (n - 2) * math.log10(k_cells)
                        tier = (
                            ConfidenceTier.VERIFIED_ANOMALY
                            if log10_fp <= -9.0 and not force_review
                            else ConfidenceTier.NEEDS_HUMAN_REVIEW
                        )
                        return Finding(
                            detector="DUPLICATE_BLOCK",
                            code="DUP_AFFINE",
                            tier=tier,
                            summary=(
                                f"Column {loc_b} is an exact affine transform of {loc_a} "
                                f"(a={slope:.6g}) across {n} values (log10_fp={log10_fp:.1f})."
                            ),
                            location=f"{loc_a} <-> {loc_b}",
                            log10_fp=round(log10_fp, 3),
                            reported_values=tuple(v.raw for v in b_vals[:6]),
                            proof=_duplicate_proof(
                                pattern="AFFINE",
                                n=n,
                                k_cells=k_cells,
                                total_pairs=total_pairs,
                                log10_fp=log10_fp,
                                a_vals=a_vals,
                                b_vals=b_vals,
                                extra={
                                    "slope": slope,
                                    "intercept_scaled": intercept,
                                },
                            ),
                            public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
                        )
    return None


def detect_duplicate_blocks(tables: tuple[PaperTable, ...]) -> list[Finding]:
    """Compare all numeric columns within and across tables for copy-paste blocks."""
    columns: list[
        tuple[str, int, str, str, tuple[ParsedNumber, ...], bool, tuple[int, ...] | None]
    ] = []
    numeric_counts: dict[int, int] = {}
    for table_index, table in enumerate(tables):
        if table.multi_block:
            continue
        span_group_by_col: dict[int, tuple[int, ...]] = {}
        for group in table.span_groups:
            for col_idx in group:
                span_group_by_col[col_idx] = group
        is_pdf = table.source_file.lower().endswith(".pdf")
        num_cols = max((len(r) for r in table.rows), default=0)
        for col_idx in range(num_cols):
            col_name = table.headers[col_idx] if col_idx < len(table.headers) else f"col_{col_idx}"
            generic_pdf_column = is_pdf and col_name.strip().lower().startswith("col_")
            if (
                is_summary_label(col_name)
                or _is_index_header(col_name)
                or is_auxiliary_header(col_name)
            ):
                continue
            series = extract_numeric_column(table, col_idx)
            if (
                len(series) < 8
                or _is_sequential_index(series)
                or _is_constant(series)
                or _is_regular_grid(series)
            ):
                continue
            columns.append(
                (
                    f"{table.table_id}:{col_name}",
                    table_index,
                    table.source_file.lower(),
                    table.sheet_name,
                    series,
                    generic_pdf_column,
                    span_group_by_col.get(col_idx),
                )
            )
            numeric_counts[table_index] = numeric_counts.get(table_index, 0) + 1

    total_pairs = len(columns) * (len(columns) - 1) // 2
    findings: list[Finding] = []
    cross_groups: dict[tuple[int, int, str], list[Finding]] = {}
    seen_cross: set[tuple[str, tuple[str, ...], tuple[str, ...]]] = set()
    for i in range(len(columns)):
        for j in range(i + 1, len(columns)):
            loc_a, table_a, _file_a, _sheet_a, series_a, generic_pdf_a, span_a = columns[i]
            loc_b, table_b, _file_b, _sheet_b, series_b, generic_pdf_b, span_b = columns[j]
            if table_a == table_b and span_a is not None and span_a == span_b:
                # Both columns were filled by the same colspan cell; not independent data.
                continue
            if table_a != table_b and (generic_pdf_a or generic_pdf_b):
                # PDF columns without recovered headers (col_1, col_2, ...) cannot be aligned
                # across tables; shared prefixes are common in correlation matrices.
                continue
            wide_table = (
                table_a == table_b
                and numeric_counts.get(table_a, 0) > WIDE_TABLE_REVIEW_COLUMNS
            )
            hit = _check_pair(
                series_a,
                series_b,
                loc_a=loc_a,
                loc_b=loc_b,
                total_pairs=max(1, total_pairs),
                # Cross-table/sheet/panel copies may be shared inputs or derived analysis
                # views; wide feature matrices can contain redundant computed columns.
                # Only narrow same-table exact duplicates are auto-verified.
                force_review=(table_a != table_b) or wide_table,
            )
            if hit is None:
                continue
            if table_a != table_b:
                pair = sorted(
                    (
                        tuple(str(v) for v in hit.proof.get("values_a", [])),
                        tuple(str(v) for v in hit.proof.get("values_b", [])),
                    )
                )
                key = (hit.code, pair[0], pair[1])
                if key in seen_cross:
                    continue
                seen_cross.add(key)
                group_key = (min(table_a, table_b), max(table_a, table_b), hit.code)
                cross_groups.setdefault(group_key, []).append(hit)
            else:
                findings.append(hit)

    for (table_a, table_b, code), group in cross_groups.items():
        if len(group) <= CROSS_TABLE_COLLAPSE_THRESHOLD:
            findings.extend(group)
            continue
        rep = group[0]
        label_a = tables[table_a].table_id
        label_b = tables[table_b].table_id
        findings.append(
            dataclasses.replace(
                rep,
                location=(
                    f"{rep.location} (+{len(group) - 1} more matching column pairs "
                    f"between {label_a} and {label_b})"
                ),
                summary=(
                    f"{len(group)} duplicate numeric column pairs between {label_a} and "
                    f"{label_b} ({code}); representative: {rep.summary}"
                ),
                proof={
                    **rep.proof,
                    "collapsed_column_pairs": len(group),
                    "collapsed_code": code,
                    "collapsed_sample_locations": [item.location for item in group[:5]],
                },
            )
        )
    return findings
