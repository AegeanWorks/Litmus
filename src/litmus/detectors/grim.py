"""Exact Fraction-arithmetic GRIM and GRIMMER consistency detectors."""

from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction

from litmus.models import ConfidenceTier, Finding
from litmus.parse import parse_exact_number


def _ceil_fraction(val: Fraction) -> int:
    return -(-val.numerator // val.denominator)


def _floor_fraction(val: Fraction) -> int:
    return val.numerator // val.denominator


def _grim_candidate_sums(mean_int: int, decimals: int, n: int, granularity: int = 1) -> tuple[list[int], bool]:
    """Return (candidate_sums, is_boundary_only) using exact integer inequalities.

    Consistency: |Q*g*k - n*M| <= n/2  <=>  (2*n*M - n)/(2*Q*g) <= k <= (2*n*M + n)/(2*Q*g).
    """
    q = 10**decimals
    denom = 2 * q * granularity
    lo = Fraction(2 * n * mean_int - n, denom)
    hi = Fraction(2 * n * mean_int + n, denom)
    k_lo = _ceil_fraction(lo)
    k_hi = _floor_fraction(hi)
    candidates = [granularity * k for k in range(k_lo, k_hi + 1)]
    boundary_only = (
        len(candidates) == 1
        and abs(2 * q * candidates[0] - 2 * n * mean_int) == n
    )
    return candidates, boundary_only


def _grim_truncation_sums(mean_int: int, decimals: int, n: int, granularity: int = 1) -> list[int]:
    """Check floor/truncation convention: n*M <= Q*g*k < n*(M+1)."""
    q = 10**decimals
    denom = q * granularity
    lo = Fraction(n * mean_int, denom)
    hi = Fraction(n * (mean_int + 1), denom)
    k_lo = _ceil_fraction(lo)
    k_hi = _floor_fraction(hi)
    return [granularity * k for k in range(k_lo, k_hi + 1) if Fraction(k) < hi]


def check_grim(
    mean_raw: str,
    n: int,
    *,
    granularity: int = 1,
    location: str = "",
    n_explicit: bool = True,
) -> Finding | None:
    """Run exact GRIM test on a reported mean string and integer sample size n."""
    if n <= 0 or granularity <= 0:
        return None
    parsed = parse_exact_number(mean_raw)
    if parsed is None or parsed.decimals > 5:
        return None

    candidates, boundary_only = _grim_candidate_sums(
        parsed.scaled_int, parsed.decimals, n, granularity
    )
    if boundary_only:
        return Finding(
            detector="GRIM",
            code="GRIM_EDGE",
            tier=ConfidenceTier.INCONCLUSIVE,
            summary=f"Mean {parsed.raw} (n={n}) lies on a rounding-halfway tie.",
            location=location,
            log10_fp=None,
            reported_values=(parsed.raw, f"n={n}"),
            proof={"mean": parsed.raw, "n": n, "granularity": granularity, "candidates": candidates},
            public_eligible=False,
        )
    if candidates:
        return None

    trunc_candidates = _grim_truncation_sums(parsed.scaled_int, parsed.decimals, n, granularity)
    if trunc_candidates:
        return Finding(
            detector="GRIM",
            code="GRIM_TRUNCATION_RESCUE",
            tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
            summary=(
                f"Mean {parsed.raw} (n={n}) is not attainable under nearest rounding, "
                "but is attainable under floor truncation."
            ),
            location=location,
            log10_fp=None,
            reported_values=(parsed.raw, f"n={n}"),
            proof={
                "mean": parsed.raw,
                "n": n,
                "granularity": granularity,
                "truncation_sums": trunc_candidates,
            },
            public_eligible=False,
        )

    tier = ConfidenceTier.VERIFIED_ANOMALY if n_explicit else ConfidenceTier.NEEDS_HUMAN_REVIEW
    return Finding(
        detector="GRIM",
        code="GRIM_IMPOSSIBLE",
        tier=tier,
        summary=(
            f"Reported mean {parsed.raw} is not attainable for integer sample size "
            f"n={n} (granularity={granularity})."
        ),
        location=location,
        log10_fp=float("-inf"),
        reported_values=(parsed.raw, f"n={n}"),
        proof={
            "mean": parsed.raw,
            "decimals": parsed.decimals,
            "n": n,
            "granularity": granularity,
            "nearest_sums": [],
            "truncation_sums": [],
        },
        public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
    )


def check_grim_percentage(
    pct_raw: str,
    n: int,
    *,
    location: str = "",
    n_explicit: bool = True,
) -> Finding | None:
    """Run exact GRIM test on a reported percentage of integer sample size n."""
    if n <= 0:
        return None
    parsed = parse_exact_number(pct_raw.rstrip("%").strip())
    if parsed is None or parsed.decimals > 5:
        return None

    q = 10**parsed.decimals
    denom = 200 * q
    lo = Fraction(2 * n * parsed.scaled_int - n, denom)
    hi = Fraction(2 * n * parsed.scaled_int + n, denom)
    k_lo = _ceil_fraction(lo)
    k_hi = _floor_fraction(hi)
    candidates = [k for k in range(k_lo, k_hi + 1) if 0 <= k <= n]
    if candidates:
        return None

    tier = ConfidenceTier.VERIFIED_ANOMALY if n_explicit else ConfidenceTier.NEEDS_HUMAN_REVIEW
    return Finding(
        detector="GRIM_PCT",
        code="GRIM_PCT_IMPOSSIBLE",
        tier=tier,
        summary=f"Reported percentage {parsed.raw}% is not attainable for integer denominator n={n}.",
        location=location,
        log10_fp=float("-inf"),
        reported_values=(f"{parsed.raw}%", f"n={n}"),
        proof={"percentage": parsed.raw, "decimals": parsed.decimals, "n": n, "candidates": []},
        public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
    )


def _grimmer_sum_feasible(
    candidate_sum: int,
    n: int,
    w_lo: Fraction,
    w_hi: Fraction,
) -> tuple[bool, str, dict[str, object]]:
    """Evaluate GRIMMER necessary conditions G1-G3 (and exact n=2 square check)."""
    r = candidate_sum % n
    r_sq_over_n = Fraction(r * r, n)

    if n == 2:
        lo2 = _ceil_fraction(2 * w_lo)
        hi2 = _floor_fraction(2 * w_hi)
        for val in range(max(0, lo2), hi2 + 1):
            root = math.isqrt(val)
            if root * root == val and (root % 2 == r % 2):
                return True, "PASS", {"two_w": val}
        return False, "GRIMMER_N2_NOT_SQUARE", {"w_lo": w_lo, "w_hi": w_hi}

    m_lo = _ceil_fraction(w_lo + r_sq_over_n)
    m_hi = _floor_fraction(w_hi + r_sq_over_n)
    if m_lo > m_hi:
        return False, "GRIMMER_G1_INTEGRALITY", {"w_lo": w_lo, "w_hi": w_hi, "r": r}

    min_w = Fraction(r * (n - r), n)
    valid_m: list[int] = []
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
        valid_m.append(m)

    if valid_m:
        return True, "PASS", {"valid_m": valid_m[:10]}
    if failed_g2 and not failed_g3:
        return False, "GRIMMER_G2_MIN_DISPERSION", {"min_w": min_w, "w_hi": w_hi, "r": r}
    return False, "GRIMMER_G3_PARITY", {"m_range": [m_lo, m_hi], "r": r}


def _sd_w_interval(sd_int: int, decimals: int, n: int) -> tuple[Fraction, Fraction]:
    q = 10**decimals
    sd_lo = max(Fraction(0), Fraction(2 * sd_int - 1, 2 * q))
    sd_hi = Fraction(2 * sd_int + 1, 2 * q)
    return Fraction(n - 1) * sd_lo * sd_lo, Fraction(n - 1) * sd_hi * sd_hi


def check_grimmer(
    mean_raw: str,
    sd_raw: str,
    n: int,
    *,
    location: str = "",
    n_explicit: bool = True,
) -> Finding | None:
    """Run exact GRIMMER SD-consistency test with SE and variance rescue checks."""
    if n <= 0:
        return None
    mean_p = parse_exact_number(mean_raw)
    sd_p = parse_exact_number(sd_raw)
    if mean_p is None or sd_p is None or mean_p.decimals > 5 or sd_p.decimals > 5:
        return None
    if sd_p.value < 0:
        return Finding(
            detector="GRIMMER",
            code="IMPOSSIBLE_NEGATIVE_SD",
            tier=ConfidenceTier.VERIFIED_ANOMALY,
            summary=f"Reported SD {sd_p.raw} is negative, which is mathematically impossible.",
            location=location,
            log10_fp=float("-inf"),
            reported_values=(mean_p.raw, sd_p.raw, f"n={n}"),
            proof={"mean": mean_p.raw, "sd": sd_p.raw, "n": n},
            public_eligible=True,
        )
    if n == 1 and sd_p.value > 0:
        return Finding(
            detector="GRIMMER",
            code="GRIMMER_N1_POSITIVE_SD",
            tier=ConfidenceTier.VERIFIED_ANOMALY,
            summary=f"Reported positive SD {sd_p.raw} with n=1 is mathematically undefined.",
            location=location,
            log10_fp=float("-inf"),
            reported_values=(mean_p.raw, sd_p.raw, "n=1"),
            proof={"mean": mean_p.raw, "sd": sd_p.raw, "n": 1},
            public_eligible=True,
        )
    if n == 1:
        return None

    candidates, boundary_only = _grim_candidate_sums(mean_p.scaled_int, mean_p.decimals, n, 1)
    if not candidates or boundary_only:
        return None

    w_lo, w_hi = _sd_w_interval(sd_p.scaled_int, sd_p.decimals, n)
    failure_codes: list[str] = []
    failure_details: list[dict[str, object]] = []
    for cand_sum in candidates:
        ok, code, detail = _grimmer_sum_feasible(cand_sum, n, w_lo, w_hi)
        if ok:
            return None
        failure_codes.append(code)
        failure_details.append({"sum": cand_sum, "code": code, **detail})

    # Rescue 1: SE mislabelled as SD (SD = SE * sqrt(n))
    se_as_sd = sd_p.value * Decimal(str(math.sqrt(n)))
    se_q = 10**sd_p.decimals
    se_lo_sd = max(Fraction(0), Fraction(2 * sd_p.scaled_int - 1, 2 * se_q))
    se_hi_sd = Fraction(2 * sd_p.scaled_int + 1, 2 * se_q)
    w_se_lo = Fraction(n * (n - 1)) * se_lo_sd * se_lo_sd
    w_se_hi = Fraction(n * (n - 1)) * se_hi_sd * se_hi_sd
    if any(_grimmer_sum_feasible(s, n, w_se_lo, w_se_hi)[0] for s in candidates):
        return Finding(
            detector="GRIMMER",
            code="GRIMMER_SE_MISLABEL_RESCUE",
            tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
            summary=(
                f"Reported SD {sd_p.raw} (mean={mean_p.raw}, n={n}) fails GRIMMER as SD "
                f"but is consistent if mislabelled as SE (implied SD≈{se_as_sd:.3f})."
            ),
            location=location,
            log10_fp=None,
            reported_values=(mean_p.raw, sd_p.raw, f"n={n}"),
            proof={"mean": mean_p.raw, "sd": sd_p.raw, "n": n, "failures": failure_details},
            public_eligible=False,
        )

    # Rescue 2: Variance mislabelled as SD (W = (n-1) * var)
    var_lo = max(Fraction(0), Fraction(2 * sd_p.scaled_int - 1, 2 * se_q))
    var_hi = Fraction(2 * sd_p.scaled_int + 1, 2 * se_q)
    if any(
        _grimmer_sum_feasible(s, n, Fraction(n - 1) * var_lo, Fraction(n - 1) * var_hi)[0]
        for s in candidates
    ):
        return Finding(
            detector="GRIMMER",
            code="GRIMMER_VAR_MISLABEL_RESCUE",
            tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
            summary=(
                f"Reported SD {sd_p.raw} (mean={mean_p.raw}, n={n}) fails GRIMMER as SD "
                "but is consistent if mislabelled as variance."
            ),
            location=location,
            log10_fp=None,
            reported_values=(mean_p.raw, sd_p.raw, f"n={n}"),
            proof={"mean": mean_p.raw, "sd": sd_p.raw, "n": n, "failures": failure_details},
            public_eligible=False,
        )

    tier = ConfidenceTier.VERIFIED_ANOMALY if n_explicit else ConfidenceTier.NEEDS_HUMAN_REVIEW
    return Finding(
        detector="GRIMMER",
        code=failure_codes[0],
        tier=tier,
        summary=(
            f"Reported SD {sd_p.raw} is mathematically inconsistent with mean {mean_p.raw} "
            f"for integer data of size n={n} ({failure_codes[0]})."
        ),
        location=location,
        log10_fp=float("-inf"),
        reported_values=(mean_p.raw, sd_p.raw, f"n={n}"),
        proof={
            "mean": mean_p.raw,
            "sd": sd_p.raw,
            "n": n,
            "candidate_sums": candidates,
            "failures": failure_details,
        },
        public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
    )
