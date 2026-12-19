"""Reproducible Evidence Pack builder and offline verifier."""

from __future__ import annotations

import json
import platform
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from litmus import __version__
from litmus.io_utils import canonical_json_dumps, sha256_bytes, write_atomic_text
from litmus.models import Finding, PaperDocument

_NAMESPACE_LITMUS = uuid.uuid5(uuid.NAMESPACE_DNS, "litmus.aegeanworks.studio")


def compute_finding_id(doi: str, detector: str, location: str, proof: dict[str, Any]) -> str:
    """Compute a deterministic 32-hex finding ID."""
    seed_str = f"{doi}|{detector}|{location}|{canonical_json_dumps(proof)}"
    return uuid.uuid5(_NAMESPACE_LITMUS, seed_str).hex


def _render_reproduce_script(
    *,
    finding_id: str,
    doi: str,
    finding: Finding,
    data_payload: dict[str, Any],
    data_sha256: str,
) -> str:
    """Generate a standalone, stdlib-only offline verification script."""
    normalized_payload = json.loads(canonical_json_dumps(data_payload))
    payload_literal = json.dumps(normalized_payload, sort_keys=True, indent=2, ensure_ascii=False)
    return f'''#!/usr/bin/env python3
"""Independent offline verifier for Litmus finding {finding_id}.

DOI: {doi}
Detector: {finding.detector} ({finding.code})
Run offline: python reproduce.py
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
import sys
from decimal import Decimal
from fractions import Fraction

FINDING_ID = {finding_id!r}
DOI = {doi!r}
DETECTOR = {finding.detector!r}
CODE = {finding.code!r}
DATA_SHA256 = {data_sha256!r}
DATA = json.loads({payload_literal!r})


def _ceil_frac(val: Fraction) -> int:
    return -(-val.numerator // val.denominator)


def _floor_frac(val: Fraction) -> int:
    return val.numerator // val.denominator


def _decimal_places(raw: str) -> int:
    return len(raw.split(".", 1)[1]) if "." in raw else 0


def _grim_nearest_sums(mean_int: int, decimals: int, n: int, g: int = 1) -> list[int]:
    q = 10**decimals
    denom = 2 * q * g
    lo = Fraction(2 * n * mean_int - n, denom)
    hi = Fraction(2 * n * mean_int + n, denom)
    return [g * k for k in range(_ceil_frac(lo), _floor_frac(hi) + 1)]


def _verify_grim(proof: dict) -> bool:
    mean_str = str(proof["mean"])
    decimals = int(proof["decimals"])
    n = int(proof["n"])
    g = int(proof.get("granularity", 1))
    if n <= 0 or g <= 0:
        return False
    q = 10**decimals
    m_int = int((Decimal(mean_str) * q).to_integral_value())
    if _grim_nearest_sums(m_int, decimals, n, g):
        return False
    t_denom = q * g
    t_lo = Fraction(n * m_int, t_denom)
    t_hi = Fraction(n * (m_int + 1), t_denom)
    trunc_sums = [
        g * k
        for k in range(_ceil_frac(t_lo), _floor_frac(t_hi) + 1)
        if Fraction(k) < t_hi
    ]
    return len(trunc_sums) == 0


def _verify_grim_pct(proof: dict) -> bool:
    pct_str = str(proof["percentage"]).rstrip("%").strip()
    decimals = int(proof["decimals"])
    n = int(proof["n"])
    if n <= 0:
        return False
    q = 10**decimals
    p_int = int((Decimal(pct_str) * q).to_integral_value())
    denom = 200 * q
    lo = Fraction(2 * n * p_int - n, denom)
    hi = Fraction(2 * n * p_int + n, denom)
    candidates = [k for k in range(_ceil_frac(lo), _floor_frac(hi) + 1) if 0 <= k <= n]
    return len(candidates) == 0


def _grimmer_sum_feasible(cand_sum: int, n: int, w_lo: Fraction, w_hi: Fraction) -> tuple[bool, str]:
    r = cand_sum % n
    r_sq_over_n = Fraction(r * r, n)
    if n == 2:
        lo2 = _ceil_frac(2 * w_lo)
        hi2 = _floor_frac(2 * w_hi)
        for val in range(max(0, lo2), hi2 + 1):
            root = math.isqrt(val)
            if root * root == val and (root % 2 == r % 2):
                return True, "PASS"
        return False, "GRIMMER_N2_NOT_SQUARE"
    m_lo = _ceil_frac(w_lo + r_sq_over_n)
    m_hi = _floor_frac(w_hi + r_sq_over_n)
    if m_lo > m_hi:
        return False, "GRIMMER_G1_INTEGRALITY"
    min_w = Fraction(r * (n - r), n)
    failed_g2 = False
    failed_g3 = False
    for m in range(m_lo, m_hi + 1):
        w_m = Fraction(m) - r_sq_over_n
        if w_m < min_w:
            failed_g2 = True
            continue
        if (m % 2) != (r % 2):
            failed_g3 = True
            continue
        return True, "PASS"
    if failed_g2 and not failed_g3:
        return False, "GRIMMER_G2_MIN_DISPERSION"
    return False, "GRIMMER_G3_PARITY"


def _verify_grimmer(code: str, proof: dict) -> bool:
    mean_str = str(proof["mean"]).strip()
    sd_str = str(proof["sd"]).strip()
    n = int(proof["n"])
    if n <= 0:
        return False
    sd_dec = Decimal(sd_str)
    if code == "IMPOSSIBLE_NEGATIVE_SD":
        return sd_dec < 0
    if code == "GRIMMER_N1_POSITIVE_SD":
        return n == 1 and sd_dec > 0
    if n < 2 or sd_dec < 0:
        return False

    mean_dec = Decimal(mean_str)
    mean_decimals = _decimal_places(mean_str)
    sd_decimals = _decimal_places(sd_str)
    mean_int = int((mean_dec * (10**mean_decimals)).to_integral_value())
    sd_int = int((sd_dec * (10**sd_decimals)).to_integral_value())
    candidates = _grim_nearest_sums(mean_int, mean_decimals, n, 1)
    if not candidates:
        return False

    q_sd = 10**sd_decimals
    sd_lo = max(Fraction(0), Fraction(2 * sd_int - 1, 2 * q_sd))
    sd_hi = Fraction(2 * sd_int + 1, 2 * q_sd)
    w_lo = Fraction(n - 1) * sd_lo * sd_lo
    w_hi = Fraction(n - 1) * sd_hi * sd_hi

    failure_codes: list[str] = []
    for cand_sum in candidates:
        ok, fcode = _grimmer_sum_feasible(cand_sum, n, w_lo, w_hi)
        if ok:
            return False
        failure_codes.append(fcode)

    if code == "GRIMMER_SE_MISLABEL_RESCUE":
        w_se_lo = Fraction(n * (n - 1)) * sd_lo * sd_lo
        w_se_hi = Fraction(n * (n - 1)) * sd_hi * sd_hi
        return any(_grimmer_sum_feasible(s, n, w_se_lo, w_se_hi)[0] for s in candidates)
    if code == "GRIMMER_VAR_MISLABEL_RESCUE":
        return any(_grimmer_sum_feasible(s, n, Fraction(n - 1) * sd_lo, Fraction(n - 1) * sd_hi)[0] for s in candidates)
    return failure_codes[0] == code


def _r_mt_uniform_stream(seed: int, length: int) -> list[float]:
    mask = 0xFFFFFFFF
    s = int(seed) & mask
    for _ in range(51):
        s = (69069 * s + 1) & mask
    mt = [0] * 624
    for idx in range(624):
        s = (69069 * s + 1) & mask
        mt[idx] = s
    out = [0.0] * length
    pos = 0
    while pos < length:
        for kk in range(227):
            y = (mt[kk] & 0x80000000) | (mt[kk + 1] & 0x7FFFFFFF)
            mt[kk] = mt[kk + 397] ^ (y >> 1) ^ (0x9908B0DF if (y & 1) else 0)
        for kk in range(227, 623):
            y = (mt[kk] & 0x80000000) | (mt[kk + 1] & 0x7FFFFFFF)
            mt[kk] = mt[kk - 227] ^ (y >> 1) ^ (0x9908B0DF if (y & 1) else 0)
        y = (mt[623] & 0x80000000) | (mt[0] & 0x7FFFFFFF)
        mt[623] = mt[396] ^ (y >> 1) ^ (0x9908B0DF if (y & 1) else 0)
        take = min(624, length - pos)
        for idx in range(take):
            y = mt[idx]
            y ^= y >> 11
            y ^= (y << 7) & 0x9D2C5680
            y ^= (y << 15) & 0xEFC60000
            y ^= y >> 18
            out[pos + idx] = (y & mask) * 2.3283064365386963e-10
        pos += take
    return out


def _acklam_inv_norm(p: float) -> float:
    a = (-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00)
    b = (-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01, -1.328068155288572e01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00)
    plow = 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    if p <= 1.0 - plow:
        q = p - 0.5
        r = q * q
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)


def _regenerate_prng_stream(family: str, distribution: str, seed: int, length: int) -> list[float] | None:
    if family == "python_random":
        rng = random.Random(seed)
        if distribution == "uniform":
            return [rng.random() for _ in range(length)]
        return [rng.gauss(0.0, 1.0) for _ in range(length)]
    if family in ("numpy_pcg64", "numpy_mt19937"):
        try:
            import numpy as np
        except ImportError:
            print(f"PRNG VERIFY SKIPPED: numpy not installed for {{family}}")
            return None
        if family == "numpy_pcg64":
            rng_np = np.random.default_rng(seed)
            arr = rng_np.random(length) if distribution == "uniform" else rng_np.standard_normal(length)
            return arr.tolist()
        rng_rs = np.random.RandomState(seed)
        arr = rng_rs.random_sample(length) if distribution == "uniform" else rng_rs.standard_normal(length)
        return arr.tolist()
    if family == "r_mt19937":
        if distribution == "uniform":
            return _r_mt_uniform_stream(seed, length)
        uniforms = _r_mt_uniform_stream(seed, 2 * length)
        out = []
        big = 134217728
        for i in range(length):
            p = (int(big * uniforms[2 * i]) + uniforms[2 * i + 1]) / big
            out.append(_acklam_inv_norm(p))
        return out
    return None


def _verify_prng(proof: dict, reported_values: list) -> bool:
    if not reported_values:
        return False
    family = str(proof["family"])
    distribution = str(proof["distribution"])
    seed = int(proof["seed"])
    offset = int(proof["offset"])
    slope = float(proof["slope"])
    intercept = float(proof["intercept"])
    if not (math.isfinite(slope) and math.isfinite(intercept)):
        return False
    rounding_mode = str(proof.get("rounding_mode", "nearest"))
    ordering = str(proof.get("ordering", "ordered"))
    n = int(proof["n"])
    decimals = int(proof["decimals"])
    if offset < 0 or n <= 0:
        return False

    stream = _regenerate_prng_stream(family, distribution, seed, offset + n)
    if stream is None:
        return False

    expected_sha = proof.get("stream_sha256")
    if expected_sha:
        actual_sha = hashlib.sha256(
            ",".join(f"{{x:.17g}}" for x in stream[: offset + n]).encode("utf-8")
        ).hexdigest()
        if actual_sha != expected_sha:
            return False

    win = stream[offset : offset + n]
    if len(win) < len(reported_values):
        return False
    scale = 10**decimals

    if ordering == "sorted":
        win_sorted = sorted(win)
        used_index = [False] * len(win_sorted)
        for raw in reported_values:
            scaled_val = int((Decimal(str(raw)) * scale).to_integral_value())
            matched_index = -1
            for idx, s in enumerate(win_sorted):
                if used_index[idx]:
                    continue
                diff = scale * (slope * s + intercept) - scaled_val
                if rounding_mode == "nearest" and abs(diff) <= 0.5 + 1e-6:
                    matched_index = idx
                    break
                if rounding_mode == "floor" and -1e-6 <= diff < 1.0 + 1e-6:
                    matched_index = idx
                    break
            if matched_index < 0:
                return False
            used_index[matched_index] = True
        return True

    max_err = 0.0
    for i, raw in enumerate(reported_values):
        scaled_val = int((Decimal(str(raw)) * scale).to_integral_value())
        diff = scale * (slope * win[i] + intercept) - scaled_val
        if rounding_mode == "nearest":
            err = abs(diff)
            if err > 0.5 + 1e-6:
                return False
            if err > max_err:
                max_err = err
        elif rounding_mode == "floor":
            if diff < -1e-6 or diff >= 1.0 + 1e-6:
                return False
            if abs(diff) > max_err:
                max_err = abs(diff)
        else:
            return False
    if rounding_mode == "nearest" and max_err > 0.5 + 1e-6:
        return False
    return True


def _verify_duplicate(proof: dict, code: str = "") -> bool:
    pattern = str(proof.get("pattern", ""))
    expected_pattern = {{
        "DUP_IDENTICAL": "IDENT",
        "DUP_OFFSET": "OFFSET",
        "DUP_AFFINE": "AFFINE",
    }}.get(code)
    if expected_pattern is not None and pattern != expected_pattern:
        return False
    a_raw = proof.get("values_a")
    b_raw = proof.get("values_b")
    if not isinstance(a_raw, list) or not isinstance(b_raw, list):
        return False
    if len(a_raw) != len(b_raw) or len(a_raw) < 8:
        return False
    n = len(a_raw)
    if n != int(proof.get("n", -1)):
        return False
    a_strings = [str(x).strip() for x in a_raw]
    b_strings = [str(x).strip() for x in b_raw]
    try:
        a_rows = [Decimal(x) for x in a_strings]
        b_rows = [Decimal(x) for x in b_strings]
    except Exception:
        return False
    trivial = {{Decimal("0"), Decimal("1"), Decimal("-1"), Decimal("100")}}
    a_set = set(a_rows)
    b_set = set(b_rows)
    if len(a_set) < 3 or len(b_set) < 3 or a_set <= trivial or b_set <= trivial:
        return False
    max_d = max(
        max(_decimal_places(x) for x in a_strings),
        max(_decimal_places(x) for x in b_strings),
    )
    scale = 10**max_d
    xa = [int((v * scale).to_integral_value()) for v in a_rows]
    xb = [int((v * scale).to_integral_value()) for v in b_rows]
    k_cells = max(max(xa) - min(xa) + 1, max(xb) - min(xb) + 1)
    if k_cells < 10 or k_cells != int(proof.get("k_cells", -1)):
        return False
    total_pairs = int(proof.get("total_pairs", 0))
    if total_pairs < 1:
        return False
    if pattern == "IDENT":
        if xa != xb:
            return False
        factor = n
    elif pattern == "OFFSET":
        offset_scaled = xb[0] - xa[0]
        if offset_scaled == 0 or any(xb[i] - xa[i] != offset_scaled for i in range(1, n)):
            return False
        if Decimal(str(proof.get("offset"))) != Decimal(offset_scaled) / Decimal(scale):
            return False
        factor = n - 1
    elif pattern == "AFFINE":
        if n < 12 or len(a_set) < 4:
            return False
        slope = float(proof["slope"])
        intercept = float(proof["intercept_scaled"])
        if abs(slope) <= 1e-9:
            return False
        if any(abs(slope * xa[i] + intercept - xb[i]) > 0.5 + 1e-6 for i in range(n)):
            return False
        factor = n - 2
    else:
        return False
    log10_fp = math.log10(max(1, total_pairs)) - factor * math.log10(k_cells)
    return abs(log10_fp - float(proof["log10_fp"])) <= 0.01


def _betacf(a: float, b: float, x: float) -> float:
    maxit = 300
    eps = 3e-14
    fpmin = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, maxit + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _gammp_series(a: float, x: float) -> float:
    ap = a
    summ = 1.0 / a
    delta = summ
    for _ in range(1, 500):
        ap += 1.0
        delta *= x / ap
        summ += delta
        if abs(delta) < abs(summ) * 3e-14:
            break
    return summ * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gammq_cf(a: float, x: float) -> float:
    fpmin = 1e-300
    b = x + 1.0 - a
    c = 1.0 / fpmin
    d = 1.0 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < fpmin:
            d = fpmin
        c = b + an / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def _gammq(a: float, x: float) -> float:
    if x <= 0.0:
        return 1.0
    if x < a + 1.0:
        return 1.0 - _gammp_series(a, x)
    return _gammq_cf(a, x)


def _recompute_p_candidates(
    st: str,
    stat_val: float,
    df1: float,
    df2: float | None,
    one_tailed: bool,
) -> list[float]:
    if st == "t":
        p_two = _betai(df1 / 2.0, 0.5, df1 / (df1 + stat_val * stat_val))
        return [p_two, p_two / 2.0] if one_tailed else [p_two]
    if st == "f":
        if df2 is None:
            return []
        return [_betai(df2 / 2.0, df1 / 2.0, df2 / (df2 + df1 * stat_val))]
    if st == "chi2":
        p_up = _gammq(df1 / 2.0, stat_val / 2.0)
        if abs(df1 - 1.0) < 1e-9:
            return [p_up, min(1.0, 2.0 * p_up)]
        return [p_up]
    if st == "r":
        if abs(stat_val) >= 1.0:
            return []
        t_val = stat_val * math.sqrt(df1 / (1.0 - stat_val * stat_val))
        p_two = _betai(df1 / 2.0, 0.5, df1 / (df1 + t_val * t_val))
        return [p_two, p_two / 2.0] if one_tailed else [p_two]
    if st == "z":
        p_two = math.erfc(abs(stat_val) / math.sqrt(2.0))
        return [p_two, p_two / 2.0] if one_tailed else [p_two]
    return []


def _verify_statcheck_mismatch(proof: dict) -> bool:
    st = str(proof.get("stat_type", "")).lower()
    stat_str = str(proof.get("stat", "")).strip()
    p_norm = str(proof.get("p_normalized") or proof.get("p_reported") or "").strip()
    try:
        stat_p = Decimal(stat_str)
        p_dec = Decimal(p_norm)
    except Exception:
        return False
    stat_val = float(stat_p)
    p_val = float(p_dec)
    df2 = float(proof["df2"]) if proof.get("df2") is not None else None
    df1 = float(proof["df1"])
    p_op = str(proof.get("p_operator") or "=")
    one_tailed = bool(proof.get("one_tailed_allowed", False))
    half_stat = 0.5 * (10.0 ** (-_decimal_places(stat_str)))
    candidates: list[float] = []
    for s_cand in (stat_val - half_stat, stat_val, stat_val + half_stat):
        if st in ("f", "chi2") and s_cand < 0.0:
            continue
        if st == "r" and abs(s_cand) >= 1.0:
            continue
        candidates.extend(_recompute_p_candidates(st, s_cand, df1, df2, one_tailed))
    if not candidates:
        return False
    if p_op == "<":
        if any(p_c < p_val + 1e-12 for p_c in candidates):
            return False
    elif p_op == ">":
        if any(p_c > p_val - 1e-12 for p_c in candidates):
            return False
    else:
        half_p = 0.5 * (10.0 ** (-_decimal_places(p_norm)))
        if any(abs(p_c - p_val) <= half_p + 1e-9 for p_c in candidates):
            return False
    p_best = min(candidates, key=lambda x: abs(x - p_val))
    p_rep_clamped = max(1e-300, min(1.0, p_val))
    p_best_clamped = max(1e-300, min(1.0, p_best))
    gap = abs(math.log10(p_rep_clamped) - math.log10(p_best_clamped))
    if gap <= 2.0:
        return False
    if p_val <= 0.001 and p_best < p_val:
        return False
    if abs(gap - float(proof["log10_gap"])) > 0.01:
        return False
    proof_p = proof.get("p_recomputed")
    if proof_p is None:
        return False
    proof_p_val = float(proof_p)
    return abs(p_best - proof_p_val) <= 1e-6 * max(1.0, abs(p_best))


def _verify_statcheck_impossible(proof: dict) -> bool:
    st = str(proof.get("stat_type", "")).lower()
    stat_val = Decimal(str(proof["stat"]).strip().replace(",", ""))
    p_raw_value = proof.get("p_normalized", proof.get("p"))
    p_val = Decimal(str(p_raw_value).strip().replace(",", ""))
    if p_val < 0 or p_val > 1:
        return True
    if st in ("f", "chi2") and stat_val < 0:
        return True
    if st == "r" and abs(stat_val) > 1:
        return True
    reason = str(proof.get("reason", ""))
    df1_val = proof.get("df1")
    if df1_val is None:
        m1 = re.search(r"\\bdf1?=([-+]?\\d+(?:\\.\\d+)?)", reason)
        if m1:
            df1_val = float(m1.group(1))
    df2_val = proof.get("df2")
    df2_missing = "df2=None" in reason
    if df2_val is None and not df2_missing:
        m2 = re.search(r"\\bdf2=([-+]?\\d+(?:\\.\\d+)?)", reason)
        if m2:
            df2_val = float(m2.group(1))
    if st == "f" and ((df1_val is not None and float(df1_val) <= 0) or df2_missing or (df2_val is not None and float(df2_val) <= 0)):
        return True
    if st in ("chi2", "r", "t") and df1_val is not None and float(df1_val) <= 0:
        return True
    return False


def _verify_citations_retracted(proof: dict) -> bool:
    notices = proof.get("crossref_notices")
    retraction_types = {"retraction", "retraction-and-replacement"}
    has_crossref = isinstance(notices, list) and any(
        isinstance(notice, dict)
        and str(notice.get("type", "")).lower() in retraction_types
        for notice in notices
    )
    return has_crossref or (proof.get("openalex_is_retracted") is True)


def _hamming_hex(a_hex: str, b_hex: str) -> int | None:
    try:
        return (int(a_hex, 16) ^ int(b_hex, 16)).bit_count()
    except (ValueError, AttributeError):
        return None


def _verify_image(code: str, proof: dict) -> bool:
    if code == "IMAGE_IDENTICAL_BYTES":
        a = str(proof.get("image_a_sha256", ""))
        b = str(proof.get("image_b_sha256", ""))
        if len(a) != 64 or len(b) != 64 or a != b:
            return False
        name_a = str(proof.get("image_a_name", ""))
        name_b = str(proof.get("image_b_name", ""))
        return bool(name_a) and bool(name_b) and name_a != name_b
    if code == "IMAGE_IDENTICAL_PIXELS":
        pa = str(proof.get("image_a_sha256", ""))
        pb = str(proof.get("image_b_sha256", ""))
        pix = str(proof.get("pixel_sha256", ""))
        if len(pa) != 64 or len(pb) != 64 or len(pix) != 64 or pa == pb:
            return False
        width = int(proof.get("width", 0))
        height = int(proof.get("height", 0))
        return width > 0 and height > 0
    if code == "IMAGE_NEAR_DUPLICATE":
        distance = _hamming_hex(str(proof.get("dhash_a", "")), str(proof.get("dhash_b", "")))
        if distance is None or distance != int(proof.get("hamming_distance", -1)):
            return False
        return distance <= int(proof.get("max_distance", 2))
    if code == "IMAGE_BLOCK_DUPLICATE":
        pairs = proof.get("block_pairs")
        if not isinstance(pairs, list) or len(pairs) < 2:
            return False
        block = int(proof.get("block_size", 0))
        if block <= 0:
            return False
        seen = []
        for pair in pairs:
            if not isinstance(pair, list) or len(pair) != 4:
                return False
            x1, y1, x2, y2 = (int(v) for v in pair)
            if min(x1, y1, x2, y2) < 0:
                return False
            if (x1, y1) == (x2, y2):
                return False
            if abs(x1 - x2) < block and abs(y1 - y2) < block:
                return False
            item = (x1, y1, x2, y2)
            if item not in seen:
                seen.append(item)
        return len(seen) >= 2
    if code == "IMAGE_SHIFTED_CLONE":
        a_w = int(proof.get("grid_a_width", proof.get("grid_width", 0)))
        a_h = int(proof.get("grid_a_height", proof.get("grid_height", 0)))
        b_w = int(proof.get("grid_b_width", proof.get("grid_width", 0)))
        b_h = int(proof.get("grid_b_height", proof.get("grid_height", 0)))
        tile = int(proof.get("tile_size", 0))
        if tile < 8 or a_w < tile or a_h < tile or b_w < tile or b_h < tile:
            return False
        try:
            tx = int(proof["tile_x"])
            ty = int(proof["tile_y"])
            mx = int(proof["match_x"])
            my = int(proof["match_y"])
            ncc = float(proof["ncc"])
            mae = float(proof["grid_mae"])
            margin = float(proof["peak_margin"])
        except (KeyError, TypeError, ValueError):
            return False
        if proof.get("scale_normalized") is True:
            if ncc < 0.96 or mae > 8.0 or margin < 0.08:
                return False
            for key in ("grid_spacing_a", "grid_spacing_b", "grid_spacing_target"):
                try:
                    if float(proof[key]) <= 0.0:
                        return False
                except (KeyError, TypeError, ValueError):
                    return False
        else:
            if not (0.95 <= ncc <= 1.0001) or mae < 0.0 or mae > 5.0 or margin < 0.01:
                return False
        for key in ("tile_a_sha256", "tile_b_sha256"):
            value = str(proof.get(key, ""))
            if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value.lower()):
                return False
        name_a = str(proof.get("image_a_name", ""))
        name_b = str(proof.get("image_b_name", ""))
        if name_a and name_b:
            sha_a = str(proof.get("image_a_sha256", ""))
            sha_b = str(proof.get("image_b_sha256", ""))
            if len(sha_a) != 64 or len(sha_b) != 64 or sha_a == sha_b or name_a == name_b:
                return False
            side = str(proof.get("tile_side", ""))
            if side == "a":
                tw, th, sw, sh = a_w, a_h, b_w, b_h
            elif side == "b":
                tw, th, sw, sh = b_w, b_h, a_w, a_h
            else:
                return False
            return (
                0 <= tx <= tw - tile
                and 0 <= ty <= th - tile
                and 0 <= mx <= sw - tile
                and 0 <= my <= sh - tile
            )
        if not (0 <= tx <= a_w - tile and 0 <= ty <= a_h - tile):
            return False
        if not (0 <= mx <= a_w - tile and 0 <= my <= a_h - tile):
            return False
        sha = str(proof.get("image_sha256", ""))
        pixel = str(proof.get("pixel_sha256", ""))
        if len(sha) != 64 or len(pixel) != 64:
            return False
        return abs(mx - tx) >= tile or abs(my - ty) >= tile
    if code == "IMAGE_RESCALED_CLONE":
        grid_w = int(proof.get("grid_width", 0))
        grid_h = int(proof.get("grid_height", 0))
        tile = int(proof.get("tile_size", 0))
        match_side = int(proof.get("match_size", 0))
        if tile < 8 or match_side < 8 or grid_w < tile or grid_h < tile:
            return False
        if grid_w < match_side or grid_h < match_side:
            return False
        try:
            tx = int(proof["tile_x"])
            ty = int(proof["tile_y"])
            mx = int(proof["match_x"])
            my = int(proof["match_y"])
            ncc = float(proof["ncc"])
            mae = float(proof["grid_mae"])
            margin = float(proof["peak_margin"])
            scale = float(proof["scale"])
        except (KeyError, TypeError, ValueError):
            return False
        if not (0 <= tx <= grid_w - tile and 0 <= ty <= grid_h - tile):
            return False
        if not (0 <= mx <= grid_w - match_side and 0 <= my <= grid_h - match_side):
            return False
        if not (0.3 <= scale <= 3.0):
            return False
        if not (0.95 <= ncc <= 1.0001) or mae < 0.0 or mae > 8.0 or margin < 0.05:
            return False
        if not (
            tx + tile <= mx
            or mx + match_side <= tx
            or ty + tile <= my
            or my + match_side <= ty
        ):
            return False
        for key in ("tile_a_sha256", "tile_b_sha256"):
            value = str(proof.get(key, ""))
            if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value.lower()):
                return False
        sha = str(proof.get("image_sha256", ""))
        pixel = str(proof.get("pixel_sha256", ""))
        return len(sha) == 64 and len(pixel) == 64
    if code == "IMAGE_ORIENTATION_CLONE":
        a_w = int(proof.get("grid_a_width", proof.get("grid_width", 0)))
        a_h = int(proof.get("grid_a_height", proof.get("grid_height", 0)))
        b_w = int(proof.get("grid_b_width", proof.get("grid_width", 0)))
        b_h = int(proof.get("grid_b_height", proof.get("grid_height", 0)))
        tile = int(proof.get("tile_size", 0))
        if tile < 8 or a_w < tile or a_h < tile or b_w < tile or b_h < tile:
            return False
        try:
            tx = int(proof["tile_x"])
            ty = int(proof["tile_y"])
            mx = int(proof["match_x"])
            my = int(proof["match_y"])
            ncc = float(proof["ncc"])
            mae = float(proof["grid_mae"])
            margin = float(proof["peak_margin"])
        except (KeyError, TypeError, ValueError):
            return False
        transform = str(proof.get("transform", ""))
        if transform not in {
            "fliplr",
            "flipud",
            "rot90",
            "rot180",
            "rot270",
            "transpose",
            "antitranspose",
        }:
            return False
        if not (0.95 <= ncc <= 1.0001) or mae < 0.0 or mae > 8.0 or margin < 0.01:
            return False
        for key in ("tile_a_sha256", "tile_b_sha256"):
            value = str(proof.get(key, ""))
            if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value.lower()):
                return False
        name_a = str(proof.get("image_a_name", ""))
        name_b = str(proof.get("image_b_name", ""))
        if name_a and name_b:
            sha_a = str(proof.get("image_a_sha256", ""))
            sha_b = str(proof.get("image_b_sha256", ""))
            if len(sha_a) != 64 or len(sha_b) != 64 or sha_a == sha_b or name_a == name_b:
                return False
            return (
                0 <= tx <= a_w - tile
                and 0 <= ty <= a_h - tile
                and 0 <= mx <= b_w - tile
                and 0 <= my <= b_h - tile
            )
        if not (0 <= tx <= a_w - tile and 0 <= ty <= a_h - tile):
            return False
        if not (0 <= mx <= a_w - tile and 0 <= my <= a_h - tile):
            return False
        sha = str(proof.get("image_sha256", ""))
        pixel = str(proof.get("pixel_sha256", ""))
        if len(sha) != 64 or len(pixel) != 64:
            return False
        return (
            tx + tile <= mx
            or mx + tile <= tx
            or ty + tile <= my
            or my + tile <= ty
        )
    if code == "IMAGE_AFFINE_CLONE":
        a_w = int(proof.get("grid_a_width", proof.get("grid_width", 0)))
        a_h = int(proof.get("grid_a_height", proof.get("grid_height", 0)))
        b_w = int(proof.get("grid_b_width", proof.get("grid_width", 0)))
        b_h = int(proof.get("grid_b_height", proof.get("grid_height", 0)))
        tile = int(proof.get("tile_size", 0))
        template = int(proof.get("template_size", 0))
        if (
            tile < 8
            or template < 8
            or template > tile
            or a_w < tile
            or a_h < tile
            or b_w < template
            or b_h < template
        ):
            return False
        try:
            tx = int(proof["tile_x"])
            ty = int(proof["tile_y"])
            mx = int(proof["match_x"])
            my = int(proof["match_y"])
            ncc = float(proof["ncc"])
            mae = float(proof["grid_mae"])
            margin = float(proof["peak_margin"])
        except (KeyError, TypeError, ValueError):
            return False
        transform = str(proof.get("transform", ""))
        if transform not in {
            "rot+5deg",
            "rot-5deg",
            "rot+10deg",
            "rot-10deg",
        }:
            return False
        if not (0.95 <= ncc <= 1.0001) or mae < 0.0 or mae > 8.0 or margin < 0.05:
            return False
        for key in ("tile_a_sha256", "tile_b_sha256"):
            value = str(proof.get(key, ""))
            if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value.lower()):
                return False
        name_a = str(proof.get("image_a_name", ""))
        name_b = str(proof.get("image_b_name", ""))
        if name_a and name_b:
            sha_a = str(proof.get("image_a_sha256", ""))
            sha_b = str(proof.get("image_b_sha256", ""))
            if len(sha_a) != 64 or len(sha_b) != 64 or sha_a == sha_b or name_a == name_b:
                return False
            return (
                0 <= tx <= a_w - tile
                and 0 <= ty <= a_h - tile
                and 0 <= mx <= b_w - template
                and 0 <= my <= b_h - template
            )
        if not (0 <= tx <= a_w - tile and 0 <= ty <= a_h - tile):
            return False
        if not (0 <= mx <= a_w - template and 0 <= my <= a_h - template):
            return False
        sha = str(proof.get("image_sha256", ""))
        pixel = str(proof.get("pixel_sha256", ""))
        if len(sha) != 64 or len(pixel) != 64:
            return False
        return (
            tx + tile <= mx
            or mx + template <= tx
            or ty + tile <= my
            or my + template <= ty
        )
    if code == "IMAGE_CROSS_BLOCK_DUPLICATE":
        pa = str(proof.get("image_a_sha256", ""))
        pb = str(proof.get("image_b_sha256", ""))
        name_a = str(proof.get("image_a_name", ""))
        name_b = str(proof.get("image_b_name", ""))
        if (
            len(pa) != 64
            or len(pb) != 64
            or pa == pb
            or not name_a
            or not name_b
            or name_a == name_b
        ):
            return False
        pairs = proof.get("block_pairs")
        if not isinstance(pairs, list) or len(pairs) < 3:
            return False
        block = int(proof.get("block_size", 0))
        if block <= 0:
            return False
        seen_cross = []
        for pair in pairs:
            if not isinstance(pair, list) or len(pair) != 4:
                return False
            coords = tuple(int(v) for v in pair)
            if any(coord < 0 for coord in coords):
                return False
            if coords not in seen_cross:
                seen_cross.append(coords)
        return len(seen_cross) >= 3
    return False


def main() -> int:
    canonical = json.dumps(DATA, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    actual_sha = hashlib.sha256(canonical).hexdigest()
    if actual_sha != DATA_SHA256:
        print(f"PROVENANCE FAILED: expected {{DATA_SHA256}} got {{actual_sha}}")
        return 2
    proof = DATA["proof"]
    verified = False
    supported = True
    if DETECTOR == "GRIM" and CODE == "GRIM_IMPOSSIBLE":
        verified = _verify_grim(proof)
    elif DETECTOR == "GRIM_PCT" and CODE == "GRIM_PCT_IMPOSSIBLE":
        verified = _verify_grim_pct(proof)
    elif DETECTOR == "GRIMMER":
        verified = _verify_grimmer(CODE, proof)
    elif DETECTOR == "PRNG_SEED" and CODE == "PRNG_STREAM_MATCH":
        verified = _verify_prng(proof, DATA.get("reported_values", []))
    elif DETECTOR == "STATCHECK" and CODE == "IMPOSSIBLE_VALUE":
        verified = _verify_statcheck_impossible(proof)
    elif DETECTOR == "STATCHECK" and CODE == "STATCHECK_P_MISMATCH":
        verified = _verify_statcheck_mismatch(proof)
    elif DETECTOR == "DUPLICATE_BLOCK" and CODE in ("DUP_IDENTICAL", "DUP_OFFSET", "DUP_AFFINE"):
        verified = _verify_duplicate(proof, CODE)
    elif DETECTOR == "IMAGE_FORENSICS" and CODE in (
        "IMAGE_IDENTICAL_BYTES",
        "IMAGE_IDENTICAL_PIXELS",
        "IMAGE_NEAR_DUPLICATE",
        "IMAGE_BLOCK_DUPLICATE",
        "IMAGE_CROSS_BLOCK_DUPLICATE",
        "IMAGE_SHIFTED_CLONE",
        "IMAGE_RESCALED_CLONE",
        "IMAGE_ORIENTATION_CLONE",
        "IMAGE_AFFINE_CLONE",
    ):
        verified = _verify_image(CODE, proof)
    elif DETECTOR == "CITATIONS" and CODE in ("RETRACTED_CITED", "RETRACTED_CITED_IN_META_STUDY"):
        verified = _verify_citations_retracted(proof)
    else:
        supported = False
    if not supported:
        print(f"UNSUPPORTED: {{DETECTOR}}/{{CODE}} finding={{FINDING_ID[:12]}} doi={{DOI}}")
        print(f"PROVENANCE OK: sha256={{actual_sha[:16]}}...")
        return 1
    status = "VERIFIED" if verified else "MISMATCH"
    print(f"{{status}}: {{DETECTOR}}/{{CODE}} finding={{FINDING_ID[:12]}} doi={{DOI}}")
    print(f"PROVENANCE OK: sha256={{actual_sha[:16]}}...")
    return 0 if verified else 1


if __name__ == "__main__":
    sys.exit(main())
'''


def write_evidence_pack(
    out_root: Path,
    paper: PaperDocument,
    finding: Finding,
) -> Path:
    """Write a complete self-contained Evidence Pack for a single finding."""
    finding_id = compute_finding_id(paper.doi, finding.detector, finding.location, finding.proof)
    pack_dir = out_root / finding_id
    pack_dir.mkdir(parents=True, exist_ok=True)

    data_payload: dict[str, Any] = {
        "doi": paper.doi,
        "detector": finding.detector,
        "code": finding.code,
        "location": finding.location,
        "reported_values": list(finding.reported_values),
        "proof": finding.proof,
    }
    data_canonical = canonical_json_dumps(data_payload)
    data_sha256 = sha256_bytes(data_canonical.encode("utf-8"))

    reproduce_src = _render_reproduce_script(
        finding_id=finding_id,
        doi=paper.doi,
        finding=finding,
        data_payload=data_payload,
        data_sha256=data_sha256,
    )
    reproduce_sha = sha256_bytes(reproduce_src.encode("utf-8"))

    verdict_body: dict[str, Any] = {
        "schema_version": "1.0",
        "finding_id": finding_id,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tool": {
            "litmus": __version__,
            "python": platform.python_version(),
            "platform": f"{platform.system()}/{platform.machine()}",
        },
        "paper": {
            "doi": paper.doi,
            "title": paper.title,
            "journal": paper.journal,
            "year": paper.year,
        },
        "finding": {
            "detector": finding.detector,
            "code": finding.code,
            "tier": finding.tier.value,
            "public_eligible": finding.public_eligible,
            "location": finding.location,
            "summary": finding.summary,
            "log10_fp": finding.log10_fp,
            "reported_values": list(finding.reported_values),
            "caveat": finding.caveat,
            "proof": finding.proof,
        },
        "provenance": {
            "data_sha256": data_sha256,
            "reproduce_sha256": reproduce_sha,
        },
    }
    bundle_id = sha256_bytes(canonical_json_dumps(verdict_body).encode("utf-8"))
    verdict_serializable = json.loads(canonical_json_dumps(verdict_body))
    verdict_serializable["bundle_id"] = bundle_id

    write_atomic_text(pack_dir / "data" / "input.json", data_canonical + "\n")
    write_atomic_text(pack_dir / "data" / "input.sha256", f"{data_sha256}  input.json\n")
    write_atomic_text(pack_dir / "reproduce.py", reproduce_src)
    write_atomic_text(pack_dir / "reproduce.sha256", f"{reproduce_sha}  reproduce.py\n")
    write_atomic_text(
        pack_dir / "verdict.json",
        json.dumps(verdict_serializable, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
    )
    return pack_dir


def discover_evidence_packs(roots: Sequence[Path]) -> list[Path]:
    """Find evidence-pack directories (those containing verdict.json) under roots."""
    packs: list[Path] = []
    seen: set[Path] = set()
    for raw in roots:
        root = Path(raw)
        if not root.exists():
            raise ValueError(
                f"Path not found: {root}\n"
                "Why: verify-all needs existing pack directories or roots containing packs.\n"
                "Fix: pass a findings directory or an evidence-pack directory."
            )
        if root.is_file():
            raise ValueError(
                f"Not a directory: {root}\n"
                "Why: evidence packs are directories containing verdict.json.\n"
                "Fix: pass the pack directory or a parent findings directory."
            )
        if (root / "verdict.json").is_file():
            resolved = root.resolve()
            if resolved not in seen:
                seen.add(resolved)
                packs.append(root)
            continue
        for verdict_path in sorted(root.rglob("verdict.json")):
            pack_dir = verdict_path.parent
            resolved = pack_dir.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            packs.append(pack_dir)
    return packs


def verify_evidence_packs(roots: Sequence[Path], *, timeout: float = 30.0) -> dict[str, Any]:
    """Verify every evidence pack under the given roots and return a summary dict."""
    packs = discover_evidence_packs(roots)
    results: list[dict[str, Any]] = []
    verified = 0
    for pack_dir in packs:
        ok, output = verify_evidence_pack(pack_dir, timeout=timeout)
        if ok:
            verified += 1
        status = "VERIFIED" if ok else ("UNSUPPORTED" if output.startswith("UNSUPPORTED:") else "FAILED")
        results.append(
            {
                "pack": str(pack_dir),
                "name": pack_dir.name,
                "ok": ok,
                "status": status,
                "output": output,
            }
        )
    return {
        "packs_found": len(packs),
        "verified_count": verified,
        "failed_count": len(packs) - verified,
        "all_verified": len(packs) == verified,
        "results": results,
    }


def verify_evidence_pack(pack_dir: Path, *, timeout: float = 30.0) -> tuple[bool, str]:
    """Verify pack provenance anchors and execute reproduce.py offline."""
    reproduce_path = pack_dir / "reproduce.py"
    sha_path = pack_dir / "reproduce.sha256"
    verdict_path = pack_dir / "verdict.json"
    data_path = pack_dir / "data" / "input.json"
    missing = [
        path.relative_to(pack_dir).as_posix()
        for path in (reproduce_path, sha_path, verdict_path, data_path)
        if not path.is_file()
    ]
    if missing:
        return False, f"Missing Evidence Pack file(s): {', '.join(missing)}"

    try:
        verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f"Invalid verdict.json: {exc}"
    if not isinstance(verdict, dict) or not isinstance(verdict.get("provenance"), dict):
        return False, "verdict.json missing provenance block"
    provenance = verdict["provenance"]
    expected_data_sha = str(provenance.get("data_sha256", ""))
    expected_repro_sha = str(provenance.get("reproduce_sha256", ""))
    if len(expected_data_sha) != 64 or len(expected_repro_sha) != 64:
        return False, "verdict.json provenance hashes are malformed"

    try:
        reproduce_text = reproduce_path.read_text(encoding="utf-8")
        actual_repro_sha = sha256_bytes(reproduce_path.read_bytes())
        sha_file_entry = sha_path.read_text(encoding="utf-8").strip().split()
        data_file_text = data_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return False, f"Unreadable Evidence Pack file: {exc}"
    if actual_repro_sha != expected_repro_sha:
        return (
            False,
            f"reproduce.py SHA-256 mismatch: expected {expected_repro_sha}, got {actual_repro_sha}",
        )
    if not sha_file_entry or sha_file_entry[0] != expected_repro_sha:
        return False, "reproduce.sha256 does not match verdict.json provenance"

    try:
        data_payload = json.loads(data_file_text)
    except json.JSONDecodeError as exc:
        return False, f"Invalid data/input.json: {exc}"
    canonical_data_sha = sha256_bytes(canonical_json_dumps(data_payload).encode("utf-8"))
    if canonical_data_sha != expected_data_sha:
        return (
            False,
            f"data/input.json SHA-256 mismatch: expected {expected_data_sha}, got {canonical_data_sha}",
        )
    embedded_match = re.search(
        r"^DATA_SHA256 = '([0-9a-f]{64})'$",
        reproduce_text,
        re.MULTILINE,
    )
    if embedded_match is None or embedded_match.group(1) != expected_data_sha:
        return False, "reproduce.py embedded DATA_SHA256 does not match verdict.json provenance"

    bundle_id = verdict.get("bundle_id")
    if not isinstance(bundle_id, str) or len(bundle_id) != 64:
        return False, "verdict.json missing bundle_id"
    verdict_body = dict(verdict)
    verdict_body.pop("bundle_id", None)
    recomputed_bundle = sha256_bytes(canonical_json_dumps(verdict_body).encode("utf-8"))
    if recomputed_bundle != bundle_id:
        return False, f"verdict.json bundle_id mismatch: expected {bundle_id}, got {recomputed_bundle}"

    try:
        proc = subprocess.run(
            [sys.executable, str(reproduce_path)],
            cwd=str(pack_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, f"reproduce.py failed to run: {exc}"
    output = (proc.stdout + proc.stderr).strip()
    return proc.returncode == 0, output
