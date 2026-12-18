"""Resumable JSONL checkpointing and progress helpers for sweeps."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable

from litmus.io_utils import write_atomic_text

STATE_SCHEMA_VERSION = 1
DEFAULT_STATE_FILENAME = ".litmus_state.jsonl"
ProgressCallback = Callable[[dict[str, Any]], None]


def record_key(record: dict[str, Any], index: int) -> str:
    """Return a stable key for a paper record across resumed sweeps."""
    pmcid = str(record.get("pmcid") or "").strip().upper()
    if pmcid:
        return pmcid
    doi = str(record.get("doi") or "").strip().lower()
    if doi:
        return f"doi:{doi}"
    return f"index:{index}"


class SweepCheckpoint:
    """Append-only JSONL checkpoint keyed by query/source and paper key."""

    def __init__(self, path: Path, *, query: str, source: str, load_existing: bool) -> None:
        self.path = Path(path)
        self.query = query
        self.source = source
        self._results: dict[str, dict[str, Any]] = {}
        if load_existing and self.path.exists() and self.path.stat().st_size > 0:
            self._load()
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            header = {
                "type": "header",
                "schema_version": STATE_SCHEMA_VERSION,
                "query": query,
                "source": source,
            }
            write_atomic_text(self.path, json.dumps(header, ensure_ascii=False) + "\n")

    def _load(self) -> None:
        header: dict[str, Any] | None = None
        lines = self.path.read_text(encoding="utf-8").splitlines()
        for idx, raw in enumerate(lines, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                if idx == len(lines):
                    break
                raise ValueError(
                    f"Checkpoint line {idx} in {self.path} is corrupt: {exc}\n"
                    "Why: the resume state file is malformed JSONL.\n"
                    "Fix: delete the state file or pass a fresh --state-file."
                ) from exc
            if header is None:
                if not isinstance(entry, dict) or entry.get("type") != "header":
                    raise ValueError(
                        f"Checkpoint {self.path} has no valid header line\n"
                        "Why: resumable sweep state must start with a schema/query header.\n"
                        "Fix: delete the state file or pass a fresh --state-file."
                    )
                header = entry
                if header.get("query") != self.query or header.get("source") != self.source:
                    raise ValueError(
                        "Checkpoint belongs to a different sweep query/source\n"
                        "Why: resuming requires the same query and discovery source.\n"
                        "Fix: use the original query/source or delete the checkpoint/--state-file."
                    )
            elif isinstance(entry, dict) and entry.get("type") == "result":
                key = str(entry.get("key") or "")
                result = entry.get("result")
                if key and isinstance(result, dict):
                    self._results[key] = result
        if header is None:
            raise ValueError(
                f"Checkpoint {self.path} is empty\n"
                "Why: resumable sweep state must contain a header line.\n"
                "Fix: delete the state file or pass a fresh --state-file."
            )

    def get(self, key: str) -> dict[str, Any] | None:
        """Return a previously recorded paper result, if present."""
        return self._results.get(key)

    def record(self, key: str, result: dict[str, Any]) -> None:
        """Append one completed paper result durably to the checkpoint."""
        self._results[key] = result
        line = json.dumps({"type": "result", "key": key, "result": result}, ensure_ascii=False)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    @property
    def count(self) -> int:
        """Number of recorded paper results."""
        return len(self._results)


def emit_progress(callback: ProgressCallback | None, event: dict[str, Any]) -> None:
    """Deliver a progress event when a callback is registered."""
    if callback is not None:
        callback(event)
