"""Append-only audit verdict history ledger and summaries."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from litmus.evidence import compute_finding_id
from litmus.io_utils import write_atomic_text
from litmus.models import ConfidenceTier, Finding, PaperDocument

HISTORY_SCHEMA_VERSION = 1
DEFAULT_HISTORY_FILENAME = ".litmus_history.jsonl"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AuditHistory:
    """Append-only JSONL ledger of audited findings keyed by finding id."""

    def __init__(self, path: Path, *, create: bool = True) -> None:
        self.path = Path(path)
        if create:
            self._ensure_header()

    def _ensure_header(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and self.path.stat().st_size > 0:
            return
        header = {"type": "header", "schema_version": HISTORY_SCHEMA_VERSION}
        write_atomic_text(self.path, json.dumps(header, ensure_ascii=False) + "\n")

    def record_paper(
        self,
        paper: PaperDocument,
        findings: Sequence[Finding],
        *,
        packs: Sequence[str] = (),
        recorded_at: str | None = None,
    ) -> int:
        """Append one finding entry per finding durably; returns rows appended."""
        if not findings:
            return 0
        self._ensure_header()
        timestamp = recorded_at or _utc_now()
        lines: list[str] = []
        for idx, finding in enumerate(findings):
            finding_id = compute_finding_id(
                paper.doi, finding.detector, finding.location, finding.proof
            )
            pack_name = ""
            if idx < len(packs):
                pack_name = Path(str(packs[idx])).name
            entry = build_history_entry(
                finding_id=finding_id,
                doi=paper.doi,
                title=paper.title,
                journal=paper.journal,
                year=paper.year,
                detector=finding.detector,
                code=finding.code,
                tier=finding.tier.value,
                location=finding.location,
                summary=finding.summary,
                pack=pack_name,
                recorded_at=timestamp,
            )
            lines.append(json.dumps(entry, ensure_ascii=False))
        self.append_entries(lines)
        return len(lines)

    def append_entries(self, serialized: Sequence[str]) -> None:
        """Append pre-serialized finding entries durably (used by audit and sweep recording)."""
        if not serialized:
            return
        self._ensure_header()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(serialized) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def build_history_entry(
    *,
    finding_id: str,
    doi: str,
    title: str,
    journal: str,
    year: int | None,
    detector: str,
    code: str,
    tier: str,
    location: str,
    summary: str,
    pack: str = "",
    recorded_at: str | None = None,
) -> dict[str, Any]:
    """Build one finding entry dict with a UTC timestamp."""
    return {
        "type": "finding",
        "schema_version": HISTORY_SCHEMA_VERSION,
        "recorded_at": recorded_at or _utc_now(),
        "finding_id": finding_id,
        "doi": doi,
        "title": title,
        "journal": journal,
        "year": year,
        "detector": detector,
        "code": code,
        "tier": tier,
        "location": location,
        "summary": summary,
        "pack": pack,
    }


def load_history(path: Path) -> list[dict[str, Any]]:
    """Read finding entries from a history ledger, rejecting corrupt mid-file lines."""
    ledger_path = Path(path)
    if not ledger_path.exists():
        raise ValueError(
            f"History ledger not found: {ledger_path}\n"
            "Why: history requires a .litmus_history.jsonl produced by an audit command.\n"
            "Fix: run audit-table or audit-image with --history PATH (or pass an existing ledger)."
        )
    lines = ledger_path.read_text(encoding="utf-8").splitlines()
    last_non_empty = max(
        (idx for idx, raw in enumerate(lines, start=1) if raw.strip()),
        default=0,
    )
    entries: list[dict[str, Any]] = []
    header_seen = False
    for idx, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            if idx == last_non_empty:
                break
            raise ValueError(
                f"History line {idx} in {ledger_path} is corrupt: {exc}\n"
                "Why: the history ledger is malformed JSONL.\n"
                "Fix: repair or remove the corrupt ledger before retrying."
            ) from exc
        if not isinstance(entry, dict):
            raise ValueError(
                f"History line {idx} in {ledger_path} is not a JSON object\n"
                "Why: every ledger line must be a JSON object with a type field.\n"
                "Fix: repair or remove the corrupt ledger before retrying."
            )
        kind = entry.get("type")
        if kind == "header":
            header_seen = True
            continue
        if kind == "finding":
            entries.append(entry)
    if not header_seen:
        raise ValueError(
            f"History ledger {ledger_path} has no valid header line\n"
            "Why: the ledger must begin with a schema header line.\n"
            "Fix: pass a ledger written by litmus or remove the malformed file."
        )
    return entries


def resolve_history_paths(paths: Sequence[Path]) -> list[Path]:
    """Expand files and directories (per-job batch ledgers) into ordered ledger paths."""
    if not paths:
        raise ValueError(
            "No history ledger paths given\n"
            "Why: history requires at least one ledger file or directory.\n"
            "Fix: pass one or more .litmus_history.jsonl files or directories."
        )
    resolved: list[Path] = []
    for raw in paths:
        target = Path(raw)
        if target.is_dir():
            found = sorted(
                p
                for p in target.iterdir()
                if p.is_file()
                and (p.name == DEFAULT_HISTORY_FILENAME or p.name.endswith(".litmus_history.jsonl"))
            )
            if not found:
                raise ValueError(
                    f"No history ledgers found in directory: {target}\n"
                    "Why: history directories must contain .litmus_history.jsonl files.\n"
                    "Fix: point at a directory written by batch --history-dir or pass ledger files."
                )
            resolved.extend(found)
            continue
        if not target.exists():
            raise ValueError(
                f"History ledger not found: {target}\n"
                "Why: history requires a .litmus_history.jsonl produced by an audit command.\n"
                "Fix: run audit-table or audit-image with --history PATH (or pass an existing ledger)."
            )
        resolved.append(target)
    return resolved


def load_histories(paths: Sequence[Path]) -> tuple[list[dict[str, Any]], list[str]]:
    """Load and merge entries from one or more ledgers (files or directories)."""
    ledger_paths = resolve_history_paths(paths)
    entries: list[dict[str, Any]] = []
    sources: list[str] = []
    for ledger_path in ledger_paths:
        entries.extend(load_history(ledger_path))
        sources.append(str(ledger_path))
    return entries, sources


def diff_history(
    entries: Sequence[dict[str, Any]],
    baseline: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Compare current ledger entries against a baseline ledger by finding id."""
    current_ids: dict[str, dict[str, Any]] = {}
    for entry in entries:
        key = str(entry.get("finding_id") or "")
        if key and key not in current_ids:
            current_ids[key] = entry
    baseline_ids: dict[str, dict[str, Any]] = {}
    for entry in baseline:
        key = str(entry.get("finding_id") or "")
        if key and key not in baseline_ids:
            baseline_ids[key] = entry
    new_ids = sorted(set(current_ids) - set(baseline_ids))
    resolved_ids = sorted(set(baseline_ids) - set(current_ids))
    unchanged_ids = sorted(set(current_ids) & set(baseline_ids))
    return {
        "new_findings_count": len(new_ids),
        "resolved_findings_count": len(resolved_ids),
        "unchanged_findings_count": len(unchanged_ids),
        "new_finding_ids": new_ids,
        "resolved_finding_ids": resolved_ids,
        "new_findings": [
            {
                "finding_id": key,
                "doi": current_ids[key].get("doi"),
                "code": current_ids[key].get("code"),
                "tier": current_ids[key].get("tier"),
                "location": current_ids[key].get("location"),
                "recorded_at": current_ids[key].get("recorded_at"),
            }
            for key in new_ids
        ],
    }


def summarize_history(
    entries: Sequence[dict[str, Any]],
    *,
    tier: str | None = None,
    sources: Sequence[str] | None = None,
    baseline: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Summarize ledger entries with unique/repeated finding tracking and code counts."""
    filtered = [e for e in entries if tier is None or str(e.get("tier")) == tier]
    counts: dict[str, int] = {}
    first_seen: dict[str, str] = {}
    last_seen: dict[str, str] = {}
    by_code: dict[str, int] = {}
    by_tier: dict[str, int] = {}
    verified_entries: list[dict[str, Any]] = []
    for entry in filtered:
        key = str(entry.get("finding_id") or "")
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
        stamp = str(entry.get("recorded_at") or "")
        if key not in first_seen or stamp < first_seen[key]:
            first_seen[key] = stamp
        if key not in last_seen or stamp > last_seen[key]:
            last_seen[key] = stamp
        code = str(entry.get("code") or "")
        by_code[code] = by_code.get(code, 0) + 1
        entry_tier = str(entry.get("tier") or "")
        by_tier[entry_tier] = by_tier.get(entry_tier, 0) + 1
        if entry_tier == ConfidenceTier.VERIFIED_ANOMALY.value:
            verified_entries.append(
                {
                    "finding_id": key,
                    "doi": entry.get("doi"),
                    "code": code,
                    "location": entry.get("location"),
                    "recorded_at": entry.get("recorded_at"),
                }
            )
    repeated = sorted(
        key for key, count in counts.items() if count > 1
    )
    summary = {
        "entries_count": len(filtered),
        "unique_findings_count": len(counts),
        "repeated_findings_count": len(repeated),
        "repeated_finding_ids": repeated,
        "by_code": dict(sorted(by_code.items())),
        "by_tier": dict(sorted(by_tier.items())),
        "verified_findings": verified_entries,
        "first_seen": dict(sorted(first_seen.items())),
        "last_seen": dict(sorted(last_seen.items())),
    }
    if sources is not None:
        summary["sources_count"] = len(sources)
        summary["sources"] = list(sources)
    if baseline is not None:
        baseline_filtered = [
            e for e in baseline if tier is None or str(e.get("tier")) == tier
        ]
        summary["baseline"] = diff_history(filtered, baseline_filtered)
    return summary
