"""Rounding-aware p-value / test-statistic recalculation (statcheck) detector."""

from __future__ import annotations

import math

from litmus.models import ConfidenceTier, Finding
from litmus.parse import normalize_p_value, parse_exact_number


def _recompute_p_values(
    stat_type: str,
    stat_val: float,
    df1: float,
    df2: float | None = None,
    one_tailed_allowed: bool = False,
) -> list[float]:
    from scipy import stats

    results: list[float] = []
    st = stat_type.lower()
    if st == "t":
        p_two = float(2.0 * stats.t.sf(abs(stat_val), df1))
        results.append(p_two)
        if one_tailed_allowed:
            results.append(p_two / 2.0)
    elif st == "f":
        assert df2 is not None
        results.append(float(stats.f.sf(stat_val, df1, df2)))
    elif st == "chi2":
        p_up = float(stats.chi2.sf(stat_val, df1))
        results.append(p_up)
        if abs(df1 - 1.0) < 1e-9:
            results.append(min(1.0, 2.0 * p_up))
    elif st == "r":
        if abs(stat_val) < 1.0:
            t_val = stat_val * math.sqrt(df1 / (1.0 - stat_val * stat_val))
            p_two = float(2.0 * stats.t.sf(abs(t_val), df1))
            results.append(p_two)
            if one_tailed_allowed:
                results.append(p_two / 2.0)
    elif st == "z":
        p_two = float(2.0 * stats.norm.sf(abs(stat_val)))
        results.append(p_two)
        if one_tailed_allowed:
            results.append(p_two / 2.0)
    return results


def check_test_statistic(
    stat_type: str,
    stat_raw: str,
    p_raw: str,
    *,
    df1: float = 0.0,
    df2: float | None = None,
    p_operator: str = "=",
    one_tailed_allowed: bool = False,
    location: str = "",
) -> Finding | None:
    """Check a reported test statistic and p-value for mathematical impossibility or gross mismatch."""
    st = stat_type.lower()
    stat_p = parse_exact_number(stat_raw)
    p_parsed = parse_exact_number(normalize_p_value(p_raw))
    if stat_p is None or p_parsed is None:
        return None

    stat_val = float(stat_p.value)
    p_val = float(p_parsed.value)

    # 1. Impossible domain values
    impossible_reason = ""
    if p_val < 0.0 or p_val > 1.0:
        impossible_reason = f"p={p_raw} outside [0, 1]"
    elif st == "f" and (stat_val < 0.0 or df1 <= 0 or df2 is None or df2 <= 0):
        impossible_reason = f"invalid F-test domain (F={stat_raw}, df1={df1}, df2={df2})"
    elif st == "chi2" and (stat_val < 0.0 or df1 <= 0):
        impossible_reason = f"invalid chi2 domain (chi2={stat_raw}, df={df1})"
    elif st == "r" and (abs(stat_val) > 1.0 or df1 <= 0):
        impossible_reason = f"invalid correlation domain (r={stat_raw}, df={df1})"
    elif st == "t" and df1 <= 0:
        impossible_reason = f"invalid t-test df={df1}"

    if impossible_reason:
        return Finding(
            detector="STATCHECK",
            code="IMPOSSIBLE_VALUE",
            tier=ConfidenceTier.VERIFIED_ANOMALY,
            summary=f"Reported test statistic is mathematically impossible: {impossible_reason}.",
            location=location,
            log10_fp=float("-inf"),
            reported_values=(f"{st}={stat_raw}", f"p{p_operator}{p_raw}"),
            proof={
                "stat_type": st,
                "stat": stat_raw,
                "df1": df1,
                "df2": df2,
                "p": p_raw,
                "p_normalized": format(p_parsed.value, "f"),
                "p_operator": p_operator,
                "one_tailed_allowed": one_tailed_allowed,
                "reason": impossible_reason,
            },
            public_eligible=True,
        )

    # 2. Rounding-consistency battery across statistic rounding interval
    half_stat = 0.5 * (10.0 ** (-stat_p.decimals))
    stat_grid = [stat_val - half_stat, stat_val, stat_val + half_stat]
    candidate_ps: list[float] = []
    for s_cand in stat_grid:
        if st in {"f", "chi2"} and s_cand < 0.0:
            continue
        if st == "r" and abs(s_cand) >= 1.0:
            continue
        candidate_ps.extend(_recompute_p_values(st, s_cand, df1, df2, one_tailed_allowed))

    if not candidate_ps:
        return None

    half_p = 0.5 * (10.0 ** (-p_parsed.decimals))
    if p_operator == "<":
        if any(p_c < p_val + 1e-12 for p_c in candidate_ps):
            return None
    elif p_operator == ">":
        if any(p_c > p_val - 1e-12 for p_c in candidate_ps):
            return None
    else:
        for p_c in candidate_ps:
            if abs(p_c - p_val) <= half_p + 1e-9:
                return None

    p_best = min(candidate_ps, key=lambda x: abs(x - p_val))
    p_rep_clamped = max(1e-300, min(1.0, p_val))
    p_best_clamped = max(1e-300, min(1.0, p_best))
    gap = abs(math.log10(p_rep_clamped) - math.log10(p_best_clamped))

    if gap > 2.0:
        tier = ConfidenceTier.VERIFIED_ANOMALY
    elif gap > 0.5 or ((p_val < 0.05) != (p_best < 0.05)):
        tier = ConfidenceTier.NEEDS_HUMAN_REVIEW
    else:
        return None
    if tier == ConfidenceTier.VERIFIED_ANOMALY and p_val <= 0.001 and p_best < p_val:
        tier = ConfidenceTier.NEEDS_HUMAN_REVIEW

    return Finding(
        detector="STATCHECK",
        code="STATCHECK_P_MISMATCH",
        tier=tier,
        summary=(
            f"Reported {st}={stat_raw} (df={df1}) yields p={p_best:.4g}, inconsistent with "
            f"reported p{p_operator}{p_raw} (log10 gap={gap:.2f})."
        ),
        location=location,
        log10_fp=float("-inf") if tier == ConfidenceTier.VERIFIED_ANOMALY else None,
        reported_values=(f"{st}={stat_raw}", f"p{p_operator}{p_raw}"),
        proof={
            "stat_type": st,
            "stat": stat_raw,
            "df1": df1,
            "df2": df2,
            "p_reported": p_raw,
            "p_normalized": format(p_parsed.value, "f"),
            "p_operator": p_operator,
            "one_tailed_allowed": one_tailed_allowed,
            "p_recomputed": p_best,
            "log10_gap": round(gap, 3),
        },
        public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
    )
