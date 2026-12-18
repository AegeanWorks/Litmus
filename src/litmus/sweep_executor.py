"""Thread/process execution of paper audits with resumable checkpoints and progress."""

from __future__ import annotations

import multiprocessing
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from litmus.ingest import ContentCache
from litmus.sweep_state import (
    DEFAULT_STATE_FILENAME,
    ProgressCallback,
    SweepCheckpoint,
    emit_progress,
    record_key,
)

VALID_EXECUTORS = frozenset({"thread", "process"})


def normalize_workers(workers: int) -> int:
    """Validate a requested worker count."""
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise ValueError(
            f"Invalid worker count: {workers!r}\n"
            "Why: concurrent analysis needs at least one worker.\n"
            "Fix: pass workers=N with N >= 1 (for example --workers 4)."
        )
    return workers


def normalize_executor(executor: str) -> str:
    """Validate an executor name ('thread' or 'process')."""
    normalized = str(executor or "").strip().lower()
    if normalized not in VALID_EXECUTORS:
        raise ValueError(
            f"Unsupported executor: {executor!r}\n"
            "Why: executor must be 'thread' or 'process'.\n"
            "Fix: pass --executor thread or --executor process."
        )
    return normalized


def normalize_seed_max(seed_max: int | None) -> int | None:
    """Validate an optional explicit PRNG seed ceiling."""
    if seed_max is None:
        return None
    if isinstance(seed_max, bool) or not isinstance(seed_max, int) or seed_max < 0:
        raise ValueError(
            f"Invalid seed_max: {seed_max!r}\n"
            "Why: seed_max must be a non-negative integer ceiling for seed scanning.\n"
            "Fix: pass --seed-max N with N >= 0."
        )
    return seed_max


def _paper_event(
    index: int,
    key: str,
    result: dict[str, Any],
    *,
    resumed: bool = False,
) -> dict[str, Any]:
    return {
        "event": "paper_resumed" if resumed else "paper_done",
        "index": index,
        "key": key,
        "pmcid": result.get("pmcid", ""),
        "doi": result.get("doi", ""),
        "status": result.get("status", ""),
        "findings_count": result.get("findings_count", 0),
        "verified_count": result.get("verified_count", 0),
        "review_count": result.get("review_count", 0),
        "packs_count": len(result.get("packs") or []),
    }


def run_paper_audits(
    selected: list[dict[str, Any]],
    audit_fn: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    query: str,
    source: str,
    out_dir: Path,
    cache_dir: Path,
    offline: bool,
    contact_email: str,
    options: dict[str, Any],
    workers: int = 1,
    executor: str = "thread",
    fetcher_provided: bool = False,
    shared_cache: ContentCache | None = None,
    process_fn: Callable[[tuple[dict[str, Any], str, str, bool, str, dict[str, Any]]], dict[str, Any]] | None = None,
    resume: bool = False,
    state_path: Path | None = None,
    progress_cb: ProgressCallback | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Audit selected paper records with optional checkpoint resume and return ordered results."""
    worker_count = normalize_workers(workers)
    executor_name = normalize_executor(executor)
    if executor_name == "process" and fetcher_provided:
        raise ValueError(
            "Process executor cannot use a custom fetcher callable\n"
            "Why: custom fetcher functions cannot cross process boundaries.\n"
            "Fix: omit the custom fetcher with executor='process', or use executor='thread'."
        )
    if executor_name == "process" and shared_cache is not None:
        raise ValueError(
            "Process executor cannot share an in-memory ContentCache instance\n"
            "Why: ContentCache objects cannot cross process boundaries.\n"
            "Fix: run each process job sequentially or use executor='thread' with a shared cache."
        )

    checkpoint: SweepCheckpoint | None = None
    if state_path is not None or resume:
        resolved_state = (
            Path(state_path)
            if state_path is not None
            else Path(out_dir) / DEFAULT_STATE_FILENAME
        )
        checkpoint = SweepCheckpoint(
            resolved_state,
            query=query,
            source=source,
            load_existing=resume,
        )

    total = len(selected)
    results_by_index: dict[int, dict[str, Any]] = {}
    pending: list[tuple[int, str, dict[str, Any]]] = []
    resumed_count = 0
    for index, record in enumerate(selected):
        key = record_key(record, index)
        cached = checkpoint.get(key) if checkpoint is not None else None
        if cached is not None:
            results_by_index[index] = cached
            resumed_count += 1
            emit_progress(progress_cb, _paper_event(index, key, cached, resumed=True))
        else:
            pending.append((index, key, record))

    started = time.monotonic()
    emit_progress(
        progress_cb,
        {
            "event": "sweep_start",
            "total": total,
            "pending": len(pending),
            "resumed": resumed_count,
            "workers": worker_count,
            "executor": executor_name,
        },
    )

    def _store(index: int, key: str, result: dict[str, Any]) -> None:
        results_by_index[index] = result
        if checkpoint is not None:
            checkpoint.record(key, result)
        emit_progress(progress_cb, _paper_event(index, key, result))

    if pending:
        if worker_count <= 1 or len(pending) == 1:
            for index, key, record in pending:
                _store(index, key, audit_fn(record))
        elif executor_name == "process":
            if process_fn is None:
                raise ValueError(
                    "Process executor requires a picklable process worker function\n"
                    "Why: worker callables must be importable at module level to cross processes.\n"
                    "Fix: pass a module-level process_fn (run_sweep wires _process_audit_payload)."
                )
            ctx = multiprocessing.get_context("spawn")
            payloads = [
                (record, str(out_dir), str(cache_dir), offline, contact_email, dict(options))
                for _, _, record in pending
            ]
            with ProcessPoolExecutor(
                max_workers=min(worker_count, len(pending)),
                mp_context=ctx,
            ) as pool:
                futures = {
                    pool.submit(process_fn, payload): (index, key)
                    for (index, key, _), payload in zip(pending, payloads)
                }
                for future in as_completed(futures):
                    index, key = futures[future]
                    _store(index, key, future.result())
        else:
            with ThreadPoolExecutor(
                max_workers=min(worker_count, len(pending)),
                thread_name_prefix="litmus",
            ) as pool:
                futures = {
                    pool.submit(audit_fn, record): (index, key)
                    for index, key, record in pending
                }
                for future in as_completed(futures):
                    index, key = futures[future]
                    _store(index, key, future.result())

    ordered = [results_by_index[i] for i in range(total)]
    emit_progress(
        progress_cb,
        {
            "event": "sweep_done",
            "total": total,
            "audited_new": len(pending),
            "resumed": resumed_count,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        },
    )
    return ordered, resumed_count
