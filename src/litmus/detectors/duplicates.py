"""Pairwise duplicate / copy-paste numeric block detector across table columns."""

from __future__ import annotations

import math
from decimal import Decimal

from litmus.models import ConfidenceTier, Finding, PaperTable, ParsedNumber
from litmus.parse import extract_numeric_column

_TRIVIAL_VALUES = frozenset({Decimal("0"), Decimal("1"), Decimal("-1"), Decimal("100")})


def _column_is_nontrivial(col: tuple[ParsedNumber, ...]) -> bool:
    distinct = {v.value for v in col}
    if len(distinct) < 3:
        return False
    return not distinct.issubset(_TRIVIAL_VALUES)


def _check_pair(
    col_a: tuple[ParsedNumber, ...],
    col_b: tuple[ParsedNumber, ...],
    *,
    loc_a: str,
    loc_b: str,
    total_pairs: int,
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
            if log10_fp <= -9.0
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
            proof={"pattern": "IDENT", "n": n, "k_cells": k_cells, "log10_fp": round(log10_fp, 3)},
            public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
        )

    # 2. Constant additive offset: xb[i] - xa[i] == const != 0
    diffs = {xb[i] - xa[i] for i in range(n)}
    if len(diffs) == 1:
        offset_scaled = next(iter(diffs))
        log10_fp = math.log10(max(1, total_pairs)) - (n - 1) * math.log10(k_cells)
        tier = (
            ConfidenceTier.VERIFIED_ANOMALY
            if log10_fp <= -9.0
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
            proof={
                "pattern": "OFFSET",
                "offset": str(offset_val),
                "n": n,
                "k_cells": k_cells,
                "log10_fp": round(log10_fp, 3),
            },
            public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
        )

    # 3. Exact affine transform (requires n >= 12 and >= 4 distinct values)
    if n >= 12 and len(set(xa)) >= 4:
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
                    if log10_fp <= -9.0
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
                    proof={
                        "pattern": "AFFINE",
                        "slope": slope,
                        "intercept_scaled": intercept,
                        "n": n,
                        "k_cells": k_cells,
                        "log10_fp": round(log10_fp, 3),
                    },
                    public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
                )
    return None


def detect_duplicate_blocks(tables: tuple[PaperTable, ...]) -> list[Finding]:
    """Compare all numeric columns within and across tables for copy-paste blocks."""
    columns: list[tuple[str, tuple[ParsedNumber, ...]]] = []
    for table in tables:
        num_cols = max((len(r) for r in table.rows), default=0)
        for col_idx in range(num_cols):
            series = extract_numeric_column(table, col_idx)
            if len(series) >= 8:
                col_name = table.headers[col_idx] if col_idx < len(table.headers) else f"col_{col_idx}"
                columns.append((f"{table.table_id}:{col_name}", series))

    total_pairs = len(columns) * (len(columns) - 1) // 2
    findings: list[Finding] = []
    for i in range(len(columns)):
        for j in range(i + 1, len(columns)):
            hit = _check_pair(
                columns[i][1],
                columns[j][1],
                loc_a=columns[i][0],
                loc_b=columns[j][0],
                total_pairs=max(1, total_pairs),
            )
            if hit is not None:
                findings.append(hit)
    return findings
