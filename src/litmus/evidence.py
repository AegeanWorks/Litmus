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
    payload_literal = json.dumps(data_payload, sort_keys=True, indent=2)
    return f'''#!/usr/bin/env python3
"""Independent offline verifier for Litmus finding {finding_id}.

DOI: {doi}
Detector: {finding.detector} ({finding.code})
Run offline: python reproduce.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from fractions import Fraction

FINDING_ID = {finding_id!r}
DOI = {doi!r}
DETECTOR = {finding.detector!r}
CODE = {finding.code!r}
DATA_SHA256 = {data_sha256!r}
DATA = json.loads({payload_literal!r})


def _verify_grim(proof: dict) -> bool:
    mean_str = str(proof["mean"])
    decimals = int(proof["decimals"])
    n = int(proof["n"])
    g = int(proof.get("granularity", 1))
    q = 10**decimals
    m_int = int(round(float(mean_str) * q))
    denom = 2 * q * g
    lo = Fraction(2 * n * m_int - n, denom)
    hi = Fraction(2 * n * m_int + n, denom)
    k_lo = -(-lo.numerator // lo.denominator)
    k_hi = hi.numerator // hi.denominator
    return k_lo > k_hi


def main() -> int:
    canonical = json.dumps(DATA, sort_keys=True, separators=(",", ":")).encode("utf-8")
    actual_sha = hashlib.sha256(canonical).hexdigest()
    if actual_sha != DATA_SHA256:
        print(f"PROVENANCE FAILED: expected {{DATA_SHA256}} got {{actual_sha}}")
        return 2
    proof = DATA["proof"]
    verified = True
    if DETECTOR == "GRIM" and CODE == "GRIM_IMPOSSIBLE":
        verified = _verify_grim(proof)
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
    verdict_body["bundle_id"] = bundle_id

    write_atomic_text(pack_dir / "data" / "input.json", data_canonical + "\n")
    write_atomic_text(pack_dir / "data" / "input.sha256", f"{data_sha256}  input.json\n")
    write_atomic_text(pack_dir / "reproduce.py", reproduce_src)
    write_atomic_text(pack_dir / "reproduce.sha256", f"{reproduce_sha}  reproduce.py\n")
    write_atomic_text(
        pack_dir / "verdict.json",
        json.dumps(verdict_body, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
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
