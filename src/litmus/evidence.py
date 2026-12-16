"""Reproducible Evidence Pack builder and offline verifier."""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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
        for raw in reported_values:
            scaled_val = int((Decimal(str(raw)) * scale).to_integral_value())
            matched = False
            for s in win_sorted:
                diff = scale * (slope * s + intercept) - scaled_val
                if rounding_mode == "nearest" and abs(diff) <= 0.5 + 1e-6:
                    matched = True
                    break
                if rounding_mode == "floor" and -1e-6 <= diff < 1.0 + 1e-6:
                    matched = True
                    break
            if not matched:
                return False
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


def _verify_statcheck_impossible(proof: dict) -> bool:
    st = str(proof.get("stat_type", "")).lower()
    stat_val = Decimal(str(proof["stat"]).strip().replace(",", ""))
    p_val = Decimal(str(proof["p"]).strip().replace(",", ""))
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
    has_crossref = isinstance(notices, list) and len(notices) > 0
    return has_crossref or (proof.get("openalex_is_retracted") is True)


def main() -> int:
    canonical = json.dumps(DATA, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    actual_sha = hashlib.sha256(canonical).hexdigest()
    if actual_sha != DATA_SHA256:
        print(f"PROVENANCE FAILED: expected {{DATA_SHA256}} got {{actual_sha}}")
        return 2
    proof = DATA["proof"]
    verified = True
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
    elif DETECTOR == "CITATIONS" and CODE == "RETRACTED_CITED":
        verified = _verify_citations_retracted(proof)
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


def verify_evidence_pack(pack_dir: Path, *, timeout: float = 30.0) -> tuple[bool, str]:
    """Verify hashes and execute reproduce.py inside an Evidence Pack."""
    reproduce_path = pack_dir / "reproduce.py"
    sha_path = pack_dir / "reproduce.sha256"
    if not reproduce_path.exists() or not sha_path.exists():
        return False, "Missing reproduce.py or reproduce.sha256"
    expected_sha = sha_path.read_text(encoding="utf-8").strip().split()[0]
    actual_sha = sha256_bytes(reproduce_path.read_bytes())
    if actual_sha != expected_sha:
        return False, f"reproduce.py SHA-256 mismatch: expected {expected_sha}, got {actual_sha}"

    proc = subprocess.run(
        [sys.executable, str(reproduce_path)],
        cwd=str(pack_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    output = (proc.stdout + proc.stderr).strip()
    return proc.returncode == 0, output
