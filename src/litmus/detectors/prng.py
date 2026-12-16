"""PRNG / seed forensics detector for undisclosed synthetic data tables."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from litmus.context import assess_table_context
from litmus.io_utils import sha256_bytes
from litmus.models import ConfidenceTier, ContextStatus, Finding, PaperTable, ParsedNumber
from litmus.parse import extract_numeric_column

_MAGIC_SEEDS: tuple[int, ...] = (
    0, 1, 2, 3, 7, 11, 13, 42, 69, 99, 100, 123, 321, 420, 555, 666, 777,
    999, 1001, 1111, 1234, 1337, 1717, 2020, 2021, 2022, 2023, 2024, 2025, 2026,
    3141, 31415, 27182, 11235, 12345, 54321, 123456, 1234567, 12345678, 123456789,
    987654321, 8675309,
)


def default_seed_bank(compact: bool = False) -> tuple[int, ...]:
    """Return deterministic ordered seed bank."""
    if compact:
        return tuple(sorted(set(range(0, 101)) | set(_MAGIC_SEEDS)))
    return tuple(sorted(set(range(0, 1001)) | set(range(1990, 2027)) | set(_MAGIC_SEEDS)))


@dataclass(frozen=True)
class PrngMatch:
    """Internal representation of a matched PRNG stream window."""

    family: str
    distribution: str
    seed: int
    offset: int
    slope: float
    intercept: float
    max_grid_error: float
    rounding_mode: str
    ordering: str
    stream_sha256: str


def _generate_stream(family: str, distribution: str, seed: int, length: int) -> list[float]:
    import numpy as np

    if family == "numpy_pcg64":
        rng = np.random.default_rng(seed)
        arr = rng.random(length) if distribution == "uniform" else rng.standard_normal(length)
        return arr.tolist()
    if family == "numpy_mt19937":
        rng = np.random.RandomState(seed)
        arr = rng.random_sample(length) if distribution == "uniform" else rng.standard_normal(length)
        return arr.tolist()
    if family == "python_random":
        rng = random.Random(seed)
        if distribution == "uniform":
            return [rng.random() for _ in range(length)]
        return [rng.gauss(0.0, 1.0) for _ in range(length)]
    raise ValueError(f"Unknown PRNG family: {family}")


def _fit_and_check_window(
    scaled_target: list[int],
    scale: float,
    window: list[float],
    rounding_mode: str,
) -> tuple[bool, float, float, float]:
    """Fit x ≈ a*s + b via OLS and check exact scaled-grid tolerance."""
    n = len(scaled_target)
    mean_s = sum(window) / n
    mean_x = sum(scaled_target) / (n * scale)
    var_s = sum((s - mean_s) ** 2 for s in window)
    if var_s <= 1e-18:
        return False, 0.0, 0.0, float("inf")
    cov = sum((window[i] - mean_s) * (scaled_target[i] / scale - mean_x) for i in range(n))
    slope = cov / var_s
    if abs(slope) <= 1e-12:
        return False, 0.0, 0.0, float("inf")
    intercept = mean_x - slope * mean_s

    max_err = 0.0
    for i in range(n):
        pred_scaled = scale * (slope * window[i] + intercept)
        diff = pred_scaled - scaled_target[i]
        if rounding_mode == "nearest":
            err = abs(diff)
            if err > 0.5 + 1e-6:
                return False, slope, intercept, err
            if err > max_err:
                max_err = err
        else:
            if diff < -1e-6 or diff >= 1.0 + 1e-6:
                return False, slope, intercept, abs(diff)
            if abs(diff) > max_err:
                max_err = abs(diff)
    return True, slope, intercept, max_err


def _compute_log10_fp(
    n: int,
    k_cells: int,
    *,
    ordering: str,
    s_eff_floor: float = 1e12,
) -> float:
    if k_cells <= 1 or n <= 4:
        return 0.0
    base = math.log10(s_eff_floor) - (n - 4) * math.log10(k_cells)
    if ordering == "sorted":
        base += math.lgamma(n + 1) / math.log(10.0)
    return base


def detect_prng_in_series(
    values: tuple[ParsedNumber, ...],
    *,
    seeds: tuple[int, ...] | None = None,
    stream_length: int = 256,
    families: tuple[str, ...] = ("numpy_pcg64", "numpy_mt19937", "python_random"),
    distributions: tuple[str, ...] = ("uniform", "normal"),
    check_sorted: bool = False,
    location: str = "",
    table_caption: str = "",
    surrounding_text: str = "",
    paper_text: str = "",
) -> Finding | None:
    """Audit a numeric series for exact affine+rounded match to a seeded PRNG stream."""
    if len(values) < 10:
        return None
    max_decimals = max(v.decimals for v in values)
    if max_decimals == 0 or max_decimals > 8:
        return None

    scale = 10**max_decimals
    scaled = [int((v.value * scale).to_integral_value()) for v in values]
    if len(set(scaled)) < 3:
        return None

    k_cells = max(scaled) - min(scaled) + 1
    if k_cells < 100:
        return None

    ctx = assess_table_context(
        table_caption=table_caption,
        surrounding_text=surrounding_text,
        paper_text=paper_text,
    )
    if ctx.status in {ContextStatus.SIMULATION_DISCLOSED, ContextStatus.TOY_ILLUSTRATIVE}:
        return None

    seed_list = seeds if seeds is not None else default_seed_bank(compact=True)
    n = len(scaled)
    eff_len = max(stream_length, n)
    orderings: list[tuple[str, list[int]]] = [("ordered", scaled)]
    if check_sorted:
        orderings.append(("sorted", sorted(scaled)))

    matches: list[PrngMatch] = []
    for family in families:
        for dist in distributions:
            for seed in seed_list:
                stream = _generate_stream(family, dist, seed, eff_len)
                max_offset = min(eff_len - n, 64)
                for ordering_name, target_vec in orderings:
                    for offset in range(max_offset + 1):
                        win = stream[offset : offset + n]
                        if ordering_name == "sorted":
                            win = sorted(win)
                        for rmode in ("nearest", "floor"):
                            ok, slope, intercept, max_err = _fit_and_check_window(
                                target_vec, float(scale), win, rmode
                            )
                            if ok:
                                stream_hash = sha256_bytes(
                                    ",".join(f"{x:.17g}" for x in stream[: offset + n]).encode(
                                        "utf-8"
                                    )
                                )
                                matches.append(
                                    PrngMatch(
                                        family=family,
                                        distribution=dist,
                                        seed=seed,
                                        offset=offset,
                                        slope=slope,
                                        intercept=intercept,
                                        max_grid_error=max_err,
                                        rounding_mode=rmode,
                                        ordering=ordering_name,
                                        stream_sha256=stream_hash,
                                    )
                                )
                                if len(matches) >= 2:
                                    break
                        if len(matches) >= 2:
                            break
                    if len(matches) >= 2:
                        break
                if len(matches) >= 2:
                    break
            if len(matches) >= 2:
                break
        if len(matches) >= 2:
            break

    if not matches:
        return None

    hit = matches[0]
    if hit.seed in ctx.disclosed_seeds:
        return None

    log10_fp = _compute_log10_fp(n, k_cells, ordering=hit.ordering)
    unique_match = len(matches) == 1
    min_conf = min(v.extraction_confidence for v in values)

    if (
        log10_fp <= -9.0
        and unique_match
        and min_conf >= 0.90
        and ctx.status == ContextStatus.MEASURED_CLAIMED
    ):
        tier = ConfidenceTier.VERIFIED_ANOMALY
    elif log10_fp <= -6.0:
        tier = ConfidenceTier.NEEDS_HUMAN_REVIEW
    else:
        tier = ConfidenceTier.INCONCLUSIVE

    return Finding(
        detector="PRNG_SEED",
        code="PRNG_STREAM_MATCH",
        tier=tier,
        summary=(
            f"Series of {n} reported values matches {hit.family}.{hit.distribution}"
            f"(seed={hit.seed}, offset={hit.offset}) under affine transform "
            f"(a={hit.slope:.6g}, b={hit.intercept:.6g}, max grid err={hit.max_grid_error:.3g}, "
            f"log10_fp={log10_fp:.1f})."
        ),
        location=location,
        log10_fp=round(log10_fp, 3),
        reported_values=tuple(v.raw for v in values[:8]),
        proof={
            "family": hit.family,
            "distribution": hit.distribution,
            "seed": hit.seed,
            "offset": hit.offset,
            "slope": hit.slope,
            "intercept": hit.intercept,
            "rounding_mode": hit.rounding_mode,
            "ordering": hit.ordering,
            "max_grid_error": hit.max_grid_error,
            "n": n,
            "decimals": max_decimals,
            "k_cells": k_cells,
            "log10_fp": round(log10_fp, 3),
            "unique_match": unique_match,
            "context_status": ctx.status.value,
            "stream_sha256": hit.stream_sha256,
        },
        public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
    )


def detect_prng_in_table(
    table: PaperTable,
    *,
    paper_text: str = "",
    seeds: tuple[int, ...] | None = None,
    stream_length: int = 256,
) -> list[Finding]:
    """Scan all numeric columns of a PaperTable for undisclosed PRNG streams."""
    findings: list[Finding] = []
    num_cols = max((len(r) for r in table.rows), default=0)
    for col_idx in range(num_cols):
        series = extract_numeric_column(table, col_idx)
        if len(series) < 10:
            continue
        col_name = table.headers[col_idx] if col_idx < len(table.headers) else f"col_{col_idx}"
        finding = detect_prng_in_series(
            series,
            seeds=seeds,
            stream_length=stream_length,
            location=f"{table.table_id}:{col_name}",
            table_caption=table.caption,
            surrounding_text=table.surrounding_text,
            paper_text=paper_text,
        )
        if finding is not None:
            findings.append(finding)
    return findings
