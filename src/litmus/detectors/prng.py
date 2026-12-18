"""PRNG / seed forensics detector for undisclosed synthetic data tables."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from litmus.context import assess_table_context
from litmus.io_utils import sha256_bytes
from litmus.models import ConfidenceTier, ContextStatus, Finding, PaperTable, ParsedNumber
from litmus.parse import (
    extract_numeric_column,
    is_auxiliary_header,
    is_summary_label,
)

_MAGIC_SEEDS: tuple[int, ...] = (
    0, 1, 2, 3, 7, 11, 13, 42, 69, 99, 100, 123, 321, 420, 555, 666, 777,
    999, 1001, 1111, 1234, 1337, 1717, 2020, 2021, 2022, 2023, 2024, 2025, 2026,
    3141, 5489, 31415, 27182, 11235, 12345, 54321, 123456, 1234567, 12345678,
    123456789, 987654321, 8675309,
)


def default_seed_bank(compact: bool = False, seed_max: int | None = None) -> tuple[int, ...]:
    """Return deterministic ordered seed bank, optionally capped at an explicit seed_max."""
    if seed_max is not None:
        if isinstance(seed_max, bool) or not isinstance(seed_max, int) or seed_max < 0:
            raise ValueError(
                f"Invalid seed_max: {seed_max!r}\n"
                "Why: seed_max must be a non-negative integer ceiling for seed scanning.\n"
                "Fix: pass seed_max=N with N >= 0."
            )
        return tuple(sorted(set(range(0, seed_max + 1)) | set(_MAGIC_SEEDS)))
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


_R_N = 624
_R_M = 397
_R_INV_2_32 = 2.3283064365386963e-10
_R_BIG = 134217728.0

_ACKLAM_A = (
    -3.969683028665376e01,
    2.209460984245205e02,
    -2.759285104469687e02,
    1.383577518672690e02,
    -3.066479806614716e01,
    2.506628277459239e00,
)
_ACKLAM_B = (
    -5.447609879822406e01,
    1.615858368580409e02,
    -1.556989798598866e02,
    6.680131188771972e01,
    -1.328068155288572e01,
)
_ACKLAM_C = (
    -7.784894002430293e-03,
    -3.223964580411365e-01,
    -2.400758277161838e00,
    -2.549732539343734e00,
    4.374664141464968e00,
    2.938163982698783e00,
)
_ACKLAM_D = (
    7.784695709041462e-03,
    3.224671290700398e-01,
    2.445134137142996e00,
    3.754408661907416e00,
)
_ACKLAM_PLOW = 0.02425


_R_UPPER = np.uint32(0x80000000)
_R_LOWER = np.uint32(0x7FFFFFFF)
_R_MATRIX_A = np.uint32(0x9908B0DF)
_R_ONE = np.uint32(1)
_R_ZERO = np.uint32(0)
_R_TEMPER_B = np.uint32(0x9D2C5680)
_R_TEMPER_C = np.uint32(0xEFC60000)


def _r_mt_uniform_stream(seed: int, length: int) -> np.ndarray:
    """Generate the exact R set.seed(seed) + runif(...) stream (R RNG_Init + MT19937)."""
    mask = 0xFFFFFFFF
    s = int(seed) & mask
    for _ in range(51):
        s = (69069 * s + 1) & mask
    state = np.empty(_R_N, dtype=np.uint32)
    for idx in range(_R_N):
        s = (69069 * s + 1) & mask
        state[idx] = s
    out = np.empty(length, dtype=np.float64)
    pos = 0
    while pos < length:
        y = (state[:227] & _R_UPPER) | (state[1:228] & _R_LOWER)
        state[:227] = state[397:624] ^ (y >> _R_ONE) ^ np.where((y & _R_ONE) != 0, _R_MATRIX_A, _R_ZERO)
        y = (state[227:454] & _R_UPPER) | (state[228:455] & _R_LOWER)
        state[227:454] = state[0:227] ^ (y >> _R_ONE) ^ np.where((y & _R_ONE) != 0, _R_MATRIX_A, _R_ZERO)
        y = (state[454:623] & _R_UPPER) | (state[455:624] & _R_LOWER)
        state[454:623] = state[227:396] ^ (y >> _R_ONE) ^ np.where((y & _R_ONE) != 0, _R_MATRIX_A, _R_ZERO)
        y_last = (int(state[623]) & 0x80000000) | (int(state[0]) & 0x7FFFFFFF)
        last = int(state[396]) ^ (y_last >> 1) ^ (0x9908B0DF if (y_last & 1) else 0)
        state[623] = np.uint32(last & mask)
        words = state.copy()
        words ^= words >> np.uint32(11)
        words ^= (words << np.uint32(7)) & _R_TEMPER_B
        words ^= (words << np.uint32(15)) & _R_TEMPER_C
        words ^= words >> np.uint32(18)
        take = min(_R_N, length - pos)
        out[pos : pos + take] = words[:take].astype(np.float64) * _R_INV_2_32
        pos += take
    return out


def _acklam_inv_norm_numpy(p: np.ndarray) -> np.ndarray:
    """Vectorized Acklam inverse normal CDF (matches scalar evaluation bit-for-bit)."""
    p = np.asarray(p, dtype=np.float64)
    out = np.empty_like(p)
    lo = p < _ACKLAM_PLOW
    hi = p > 1.0 - _ACKLAM_PLOW
    mid = ~(lo | hi)
    if np.any(lo):
        q = np.sqrt(-2.0 * np.log(p[lo]))
        out[lo] = (
            (((((_ACKLAM_C[0] * q + _ACKLAM_C[1]) * q + _ACKLAM_C[2]) * q + _ACKLAM_C[3]) * q + _ACKLAM_C[4]) * q + _ACKLAM_C[5])
            / ((((_ACKLAM_D[0] * q + _ACKLAM_D[1]) * q + _ACKLAM_D[2]) * q + _ACKLAM_D[3]) * q + 1.0)
        )
    if np.any(mid):
        q = p[mid] - 0.5
        r = q * q
        out[mid] = (
            (((((_ACKLAM_A[0] * r + _ACKLAM_A[1]) * r + _ACKLAM_A[2]) * r + _ACKLAM_A[3]) * r + _ACKLAM_A[4]) * r + _ACKLAM_A[5]) * q
            / (((((_ACKLAM_B[0] * r + _ACKLAM_B[1]) * r + _ACKLAM_B[2]) * r + _ACKLAM_B[3]) * r + _ACKLAM_B[4]) * r + 1.0)
        )
    if np.any(hi):
        q = np.sqrt(-2.0 * np.log(1.0 - p[hi]))
        out[hi] = -(
            (((((_ACKLAM_C[0] * q + _ACKLAM_C[1]) * q + _ACKLAM_C[2]) * q + _ACKLAM_C[3]) * q + _ACKLAM_C[4]) * q + _ACKLAM_C[5])
            / ((((_ACKLAM_D[0] * q + _ACKLAM_D[1]) * q + _ACKLAM_D[2]) * q + _ACKLAM_D[3]) * q + 1.0)
        )
    return out


def _generate_stream(family: str, distribution: str, seed: int, length: int) -> np.ndarray:
    """Generate a deterministic float64 PRNG stream for the given family and seed."""
    if family == "numpy_pcg64":
        rng = np.random.default_rng(seed)
        return rng.random(length) if distribution == "uniform" else rng.standard_normal(length)
    if family == "numpy_mt19937":
        rng = np.random.RandomState(seed)
        return rng.random_sample(length) if distribution == "uniform" else rng.standard_normal(length)
    if family == "python_random":
        rng = random.Random(seed)
        if distribution == "uniform":
            vals = [rng.random() for _ in range(length)]
        else:
            vals = [rng.gauss(0.0, 1.0) for _ in range(length)]
        return np.asarray(vals, dtype=np.float64)
    if family == "r_mt19937":
        if distribution == "uniform":
            return _r_mt_uniform_stream(seed, length)
        uniforms = _r_mt_uniform_stream(seed, 2 * length).reshape(length, 2)
        p = (np.floor(_R_BIG * uniforms[:, 0]) + uniforms[:, 1]) / _R_BIG
        return _acklam_inv_norm_numpy(p)
    raise ValueError(f"Unknown PRNG family: {family}")


_CHUNK_SIZE = 512
_DEFAULT_MAX_VALUES = 1536
_STREAM_CACHE_LEN = 2048
_MAX_SEED_OFFSET = 64


@lru_cache(maxsize=4096)
def _cached_stream(family: str, distribution: str, seed: int, length: int) -> np.ndarray:
    stream = _generate_stream(family, distribution, seed, length)
    stream.setflags(write=False)
    return stream


def _prepare_ordering_target(
    target_vec: list[int],
    scale: float,
) -> tuple[np.ndarray, float, np.ndarray, float]:
    """Precompute target array, mean, centered deviations, and sum of squares."""
    target_arr = np.asarray(target_vec, dtype=np.float64)
    x_arr = target_arr / scale
    mean_x = float(x_arr.mean())
    dx = x_arr - mean_x
    ss_x = float(np.dot(dx, dx))
    return target_arr, mean_x, dx, ss_x


def _check_grid_tolerance(diff: np.ndarray, rmode: str) -> tuple[bool, float]:
    """Return (matches, max_abs_error) for scaled residuals under nearest or floor."""
    if rmode == "nearest":
        max_err = float(np.abs(diff).max())
        return max_err <= (0.5 + 1e-6), max_err
    ok = bool(np.all((diff >= -1e-6) & (diff < 1.0 + 1e-6)))
    max_err = float(np.abs(diff).max()) if ok else float("inf")
    return ok, max_err


def _refine_minimax_affine(
    win: np.ndarray,
    target_arr: np.ndarray,
    scale: float,
    rmode: str,
) -> tuple[bool, float, float, float]:
    """Solve 2-variable L-infinity minimax fit when OLS is near-feasible."""
    from scipy.optimize import linprog

    n = win.shape[0]
    centers = target_arr if rmode == "nearest" else (target_arr + 0.5)
    a_ub = np.zeros((2 * n, 3), dtype=np.float64)
    a_ub[:n, 0] = scale * win
    a_ub[:n, 1] = scale
    a_ub[:n, 2] = -1.0
    a_ub[n:, 0] = -scale * win
    a_ub[n:, 1] = -scale
    a_ub[n:, 2] = -1.0
    b_ub = np.concatenate([centers, -centers])
    res = linprog(
        [0.0, 0.0, 1.0],
        A_ub=a_ub,
        b_ub=b_ub,
        bounds=[(None, None), (None, None), (0.0, None)],
        method="highs",
    )
    if not res.success or res.x is None:
        return False, 0.0, 0.0, float("inf")
    slope = float(res.x[0])
    intercept = float(res.x[1])
    if abs(slope) <= 1e-12:
        return False, 0.0, 0.0, float("inf")
    diff = scale * (slope * win + intercept) - target_arr
    ok, max_err = _check_grid_tolerance(diff, rmode)
    return ok, slope, intercept, max_err


def _find_window_matches_vectorized(
    stream: np.ndarray,
    target_arr: np.ndarray,
    mean_x: float,
    dx: np.ndarray,
    ss_x: float,
    scale: float,
    *,
    family: str,
    distribution: str,
    seed: int,
    ordering_name: str,
    max_offset: int,
    max_matches: int,
    base_offset: int = 0,
) -> list[PrngMatch]:
    """Vectorized sliding-window OLS + Pearson |r| > 0.999 pre-filter + exact grid check."""
    n = target_arr.shape[0]
    segment = stream[base_offset : base_offset + max_offset + n]
    total_len = segment.shape[0]
    windows = np.lib.stride_tricks.sliding_window_view(segment, n)
    if ordering_name == "sorted":
        windows = np.sort(windows, axis=1)
        mean_s = windows.mean(axis=1)
        ds = windows - mean_s[:, None]
        var_s = np.einsum("ij,ij->i", ds, ds)
        cov = ds @ dx
    else:
        prefix = np.empty(total_len + 1, dtype=np.float64)
        prefix[0] = 0.0
        np.cumsum(segment, out=prefix[1:])
        prefix2 = np.empty(total_len + 1, dtype=np.float64)
        prefix2[0] = 0.0
        np.cumsum(segment * segment, out=prefix2[1:])
        sum_w = prefix[n:] - prefix[:-n]
        sum_w2 = prefix2[n:] - prefix2[:-n]
        var_s = sum_w2 - (sum_w * sum_w) / n
        cov = np.correlate(segment, dx, mode="valid")

    valid_var = var_s > 1e-12
    slopes = np.zeros_like(cov)
    np.divide(cov, var_s, out=slopes, where=valid_var)
    denom_r = np.sqrt(np.maximum(var_s, 0.0) * ss_x)
    r_vals = np.zeros_like(cov)
    np.divide(cov, denom_r, out=r_vals, where=valid_var & (denom_r > 0.0))

    cand_mask = valid_var & (np.abs(slopes) > 1e-12) & (np.abs(r_vals) > 0.999)
    cand_indices = np.flatnonzero(cand_mask)
    if cand_indices.size == 0:
        return []

    cand_wins = windows[cand_indices]
    mean_cand = cand_wins.mean(axis=1)
    ds_cand = cand_wins - mean_cand[:, None]
    var_cand = np.einsum("ij,ij->i", ds_cand, ds_cand)
    good = var_cand > 1e-12
    if not np.all(good):
        cand_indices = cand_indices[good]
        cand_wins = cand_wins[good]
        ds_cand = ds_cand[good]
        var_cand = var_cand[good]
        if cand_indices.size == 0:
            return []
    cov_cand = ds_cand @ dx
    cand_slopes = cov_cand / var_cand
    cand_intercepts = mean_x - cand_slopes * mean_cand
    pred_scaled = scale * (cand_slopes[:, None] * cand_wins + cand_intercepts[:, None])
    diff = pred_scaled - target_arr[None, :]
    ols_refine_bound = 0.5 * math.sqrt(n) + 1.0

    found: list[PrngMatch] = []
    for idx_pos, offset_np in enumerate(cand_indices):
        offset = base_offset + int(offset_np)
        w_diff = diff[idx_pos]
        ols_max_abs = float(np.abs(w_diff).max())

        for rmode in ("nearest", "floor"):
            slope = float(cand_slopes[idx_pos])
            intercept = float(cand_intercepts[idx_pos])
            ok, max_err = _check_grid_tolerance(w_diff, rmode)
            if not ok and ols_max_abs <= ols_refine_bound:
                ok, slope, intercept, max_err = _refine_minimax_affine(
                    cand_wins[idx_pos], target_arr, scale, rmode
                )
            if ok:
                stream_hash = sha256_bytes(
                    ",".join(f"{x:.17g}" for x in stream[: offset + n].tolist()).encode("utf-8")
                )
                found.append(
                    PrngMatch(
                        family=family,
                        distribution=distribution,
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
                if len(found) >= max_matches:
                    return found
                break
    return found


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


def _iter_chunks(
    scaled: list[int],
    *,
    max_values: int,
) -> list[tuple[int, list[int]]]:
    """Split a long numeric series into overlapping-offset-free chunks for scanning."""
    total = len(scaled)
    limit = total if max_values <= 0 else min(total, max_values)
    if total <= _CHUNK_SIZE:
        return [(0, scaled[:limit])]
    chunks: list[tuple[int, list[int]]] = []
    start = 0
    while start < limit:
        segment = scaled[start : min(start + _CHUNK_SIZE, limit)]
        if len(segment) >= 10:
            chunks.append((start, segment))
        start += _CHUNK_SIZE
    return chunks


def _scan_chunk_matches(
    scaled: list[int],
    *,
    base_offset: int,
    scale_f: float,
    seed_list: tuple[int, ...],
    families: tuple[str, ...],
    distributions: tuple[str, ...],
    check_sorted: bool,
) -> list[PrngMatch]:
    n = len(scaled)
    max_offset = _MAX_SEED_OFFSET
    needed = base_offset + max_offset + n
    prepared_orderings: list[tuple[str, np.ndarray, float, np.ndarray, float]] = [
        ("ordered", *_prepare_ordering_target(scaled, scale_f)),
    ]
    if check_sorted:
        prepared_orderings.append(("sorted", *_prepare_ordering_target(sorted(scaled), scale_f)))

    matches: list[PrngMatch] = []
    for family in families:
        for dist in distributions:
            for seed in seed_list:
                if needed <= _STREAM_CACHE_LEN:
                    stream = _cached_stream(family, dist, seed, _STREAM_CACHE_LEN)
                else:
                    stream = _generate_stream(family, dist, seed, needed)
                for ordering_name, target_arr, mean_x, dx, ss_x in prepared_orderings:
                    hits = _find_window_matches_vectorized(
                        stream,
                        target_arr,
                        mean_x,
                        dx,
                        ss_x,
                        scale_f,
                        family=family,
                        distribution=dist,
                        seed=seed,
                        ordering_name=ordering_name,
                        max_offset=max_offset,
                        max_matches=2 - len(matches),
                        base_offset=base_offset,
                    )
                    matches.extend(hits)
                    if len(matches) >= 2:
                        break
                if len(matches) >= 2:
                    break
            if len(matches) >= 2:
                break
        if len(matches) >= 2:
            break
    return matches


def detect_prng_in_series(
    values: tuple[ParsedNumber, ...],
    *,
    seeds: tuple[int, ...] | None = None,
    stream_length: int = 256,
    families: tuple[str, ...] = ("numpy_pcg64", "numpy_mt19937", "python_random", "r_mt19937"),
    distributions: tuple[str, ...] = ("uniform", "normal"),
    check_sorted: bool = False,
    location: str = "",
    table_caption: str = "",
    surrounding_text: str = "",
    paper_text: str = "",
    max_values: int = _DEFAULT_MAX_VALUES,
) -> Finding | None:
    """Audit a numeric series for exact affine+rounded match to a seeded PRNG stream."""
    if len(values) < 10:
        return None
    max_decimals = max(v.decimals for v in values)
    if max_decimals == 0 or max_decimals > 8:
        return None

    scale = 10**max_decimals
    scaled_all = [int((v.value * scale).to_integral_value()) for v in values]
    if len(set(scaled_all)) < 3:
        return None

    ctx = assess_table_context(
        table_caption=table_caption,
        surrounding_text=surrounding_text,
        paper_text=paper_text,
    )
    if ctx.status in {ContextStatus.SIMULATION_DISCLOSED, ContextStatus.TOY_ILLUSTRATIVE}:
        return None

    seed_list = seeds if seeds is not None else default_seed_bank(compact=True)
    scale_f = float(scale)

    matches: list[PrngMatch] = []
    matched_base = 0
    matched_n = len(scaled_all)
    matched_k_cells = 0
    for base_offset, scaled in _iter_chunks(scaled_all, max_values=max_values):
        if len(scaled) < 10 or len(set(scaled)) < 3:
            continue
        k_cells = max(scaled) - min(scaled) + 1
        if k_cells < 100:
            continue
        chunk_matches = _scan_chunk_matches(
            scaled,
            base_offset=base_offset,
            scale_f=scale_f,
            seed_list=seed_list,
            families=families,
            distributions=distributions,
            check_sorted=check_sorted,
        )
        if chunk_matches:
            matches = chunk_matches
            matched_base = base_offset
            matched_n = len(scaled)
            matched_k_cells = k_cells
            break

    if not matches:
        return None

    hit = matches[0]
    if hit.seed in ctx.disclosed_seeds:
        return None

    n = matched_n
    log10_fp = _compute_log10_fp(n, matched_k_cells, ordering=hit.ordering)
    unique_match = len(matches) == 1
    min_conf = min(v.extraction_confidence for v in values)
    reported_raw = tuple(v.raw for v in values[matched_base : matched_base + 8])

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
        reported_values=reported_raw,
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
            "column_offset": matched_base,
            "decimals": max_decimals,
            "k_cells": matched_k_cells,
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
    max_values: int = _DEFAULT_MAX_VALUES,
) -> list[Finding]:
    """Scan numeric columns of a simple PaperTable for undisclosed PRNG streams."""
    if table.multi_block:
        return []
    findings: list[Finding] = []
    num_cols = max((len(r) for r in table.rows), default=0)
    for col_idx in range(num_cols):
        col_name = table.headers[col_idx] if col_idx < len(table.headers) else f"col_{col_idx}"
        if is_auxiliary_header(col_name) or is_summary_label(col_name):
            continue
        series = extract_numeric_column(table, col_idx)
        if len(series) < 10:
            continue
        finding = detect_prng_in_series(
            series,
            seeds=seeds,
            stream_length=stream_length,
            location=f"{table.table_id}:{col_name}",
            table_caption=table.caption,
            surrounding_text=table.surrounding_text,
            paper_text=paper_text,
            max_values=max_values,
        )
        if finding is not None:
            findings.append(finding)
    return findings
