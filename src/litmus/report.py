"""Corpus report over existing Evidence Packs (verdict.json summaries)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from litmus.evidence import discover_evidence_packs


def build_corpus_report(
    roots: Sequence[Path],
    *,
    tier: str | None = None,
) -> dict[str, Any]:
    """Summarize packs by paper, tier, detector and code."""
    allowed = {"VERIFIED_ANOMALY", "NEEDS_HUMAN_REVIEW"}
    if tier is not None and tier not in allowed:
        raise ValueError(
            f"Invalid report tier filter: {tier!r}\n"
            "Why: tier must be VERIFIED_ANOMALY or NEEDS_HUMAN_REVIEW.\n"
            "Fix: pass --tier VERIFIED_ANOMALY, --tier NEEDS_HUMAN_REVIEW, or omit --tier."
        )
    packs = discover_evidence_packs(roots)
    papers: dict[str, dict[str, Any]] = {}
    by_tier: dict[str, int] = {}
    by_detector: dict[str, int] = {}
    by_code: dict[str, int] = {}
    findings: list[dict[str, Any]] = []
    malformed = 0
    for pack_dir in packs:
        try:
            verdict = json.loads((pack_dir / "verdict.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            malformed += 1
            continue
        if not isinstance(verdict, dict):
            malformed += 1
            continue
        paper = verdict.get("paper")
        finding = verdict.get("finding")
        if not isinstance(paper, dict) or not isinstance(finding, dict):
            malformed += 1
            continue
        doi = str(paper.get("doi") or "")
        entry_tier = str(finding.get("tier") or "")
        if tier is not None and entry_tier != tier:
            continue
        if doi:
            key = doi.lower()
            info = papers.setdefault(
                key,
                {
                    "doi": doi,
                    "title": paper.get("title"),
                    "journal": paper.get("journal"),
                    "year": paper.get("year"),
                    "findings_count": 0,
                    "verified_count": 0,
                    "review_count": 0,
                },
            )
            info["findings_count"] += 1
            if entry_tier == "VERIFIED_ANOMALY":
                info["verified_count"] += 1
            elif entry_tier == "NEEDS_HUMAN_REVIEW":
                info["review_count"] += 1
        detector = str(finding.get("detector") or "")
        code = str(finding.get("code") or "")
        by_tier[entry_tier] = by_tier.get(entry_tier, 0) + 1
        by_detector[detector] = by_detector.get(detector, 0) + 1
        by_code[code] = by_code.get(code, 0) + 1
        findings.append(
            {
                "pack": str(pack_dir),
                "name": pack_dir.name,
                "finding_id": verdict.get("finding_id"),
                "doi": doi,
                "title": paper.get("title"),
                "detector": detector,
                "code": code,
                "tier": entry_tier,
                "location": finding.get("location"),
                "public_eligible": bool(finding.get("public_eligible")),
                "summary": finding.get("summary"),
            }
        )
    verified = [item for item in findings if item["tier"] == "VERIFIED_ANOMALY"]
    return {
        "roots_count": len(roots),
        "packs_scanned": len(packs),
        "malformed_packs": malformed,
        "papers_count": len(papers),
        "findings_count": len(findings),
        "verified_count": len(verified),
        "review_count": sum(1 for item in findings if item["tier"] == "NEEDS_HUMAN_REVIEW"),
        "by_tier": dict(sorted(by_tier.items())),
        "by_detector": dict(sorted(by_detector.items())),
        "by_code": dict(sorted(by_code.items())),
        "papers": [papers[key] for key in sorted(papers)],
        "verified_findings": verified,
        "findings": findings,
    }


def render_corpus_report_text(report: dict[str, Any]) -> str:
    """Render a compact human-readable corpus report."""
    lines = [
        f"Packs scanned: {report['packs_scanned']} (malformed: {report['malformed_packs']})",
        f"Papers: {report['papers_count']}",
        f"Findings: {report['findings_count']} "
        f"(verified: {report['verified_count']}, review: {report['review_count']})",
        "",
        "Papers:",
    ]
    for paper in report["papers"]:
        lines.append(
            f"  {paper['doi']}  findings={paper['findings_count']} "
            f"verified={paper['verified_count']} review={paper['review_count']}  "
            f"{paper.get('title') or ''}".rstrip()
        )
    if report["verified_findings"]:
        lines.append("")
        lines.append("Verified findings:")
        for item in report["verified_findings"]:
            lines.append(
                f"  [{item['code']}] {item['doi']} @ {item.get('location')}  {item.get('summary')}"
            )
    return "\n".join(lines)
