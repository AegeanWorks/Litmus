"""Command-line interface for Litmus (lazy imports for fast --help)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from litmus import __version__


def _configure_stdio() -> None:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except OSError:
        pass


def _cmd_audit_table(args: argparse.Namespace) -> int:
    from litmus.detectors import detect_duplicate_blocks, detect_prng_in_table
    from litmus.evidence import write_evidence_pack
    from litmus.history import AuditHistory
    from litmus.models import PaperDocument
    from litmus.parse import load_tables_from_path
    from litmus.render import render_evidence_card
    from litmus.xthreads import draft_thread_for_pack

    table_path = Path(args.path)
    if not table_path.exists():
        print(
            f"Error: file not found: {table_path}\n"
            "Why: audit-table requires an existing .csv, .tsv, .xlsx, .xls, or .docx file.\n"
            "Fix: Pass a valid path to a supplementary table.",
            file=sys.stderr,
        )
        return 2

    tables = load_tables_from_path(table_path, caption=args.caption or "")
    paper = PaperDocument(
        doi=args.doi,
        title=args.title,
        journal=args.journal or "",
        year=args.year,
        tables=tables,
    )
    findings = []
    for table in tables:
        findings.extend(detect_prng_in_table(table))
    findings.extend(detect_duplicate_blocks(tables))

    out_root = Path(args.out)
    packs: list[str] = []
    for finding in findings:
        pack_dir = write_evidence_pack(out_root, paper, finding)
        draft_thread_for_pack(pack_dir)
        if args.render_card:
            render_evidence_card(pack_dir)
        packs.append(str(pack_dir))
    if args.history:
        AuditHistory(Path(args.history)).record_paper(paper, findings, packs=packs)

    print(
        json.dumps(
            {"doi": paper.doi, "findings_count": len(findings), "packs": packs},
            indent=2,
        )
    )
    return 0


def _cmd_audit_image(args: argparse.Namespace) -> int:
    import hashlib

    from litmus.detectors.images import build_paper_image, detect_image_anomalies
    from litmus.evidence import write_evidence_pack
    from litmus.history import AuditHistory
    from litmus.models import PaperDocument
    from litmus.render import render_evidence_card
    from litmus.xthreads import draft_thread_for_pack

    images = []
    for raw_path in args.paths:
        image_path = Path(raw_path)
        if not image_path.exists():
            print(
                f"Error: file not found: {image_path}\n"
                "Why: audit-image requires existing image files (.png, .jpg, .tif, .bmp, .gif).\n"
                "Fix: Pass valid paths to supplementary image files.",
                file=sys.stderr,
            )
            return 2
        data = image_path.read_bytes()
        try:
            images.append(
                build_paper_image(
                    image_id=image_path.name,
                    source_file=str(image_path),
                    source_sha256=hashlib.sha256(data).hexdigest(),
                    data=data,
                )
            )
        except ValueError as exc:
            print(
                f"Error: unsupported image {image_path}: {exc}\n"
                "Why: the file could not be decoded as a supported image.\n"
                "Fix: Convert the file to PNG, JPEG, TIFF, BMP or GIF and retry.",
                file=sys.stderr,
            )
            return 2

    paper = PaperDocument(
        doi=args.doi,
        title=args.title,
        journal=args.journal or "",
        year=args.year,
    )
    findings = detect_image_anomalies(tuple(images))

    out_root = Path(args.out)
    packs: list[str] = []
    for finding in findings:
        pack_dir = write_evidence_pack(out_root, paper, finding)
        draft_thread_for_pack(pack_dir)
        if args.render_card:
            render_evidence_card(pack_dir)
        packs.append(str(pack_dir))
    if args.history:
        AuditHistory(Path(args.history)).record_paper(paper, findings, packs=packs)

    print(
        json.dumps(
            {
                "doi": paper.doi,
                "images_count": len(images),
                "findings_count": len(findings),
                "packs": packs,
            },
            indent=2,
        )
    )
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    from litmus.history import load_histories, summarize_history

    try:
        entries, sources = load_histories([Path(p) for p in args.paths])
        baseline_entries = None
        if args.baseline:
            baseline_entries, _baseline_sources = load_histories(
                [Path(p) for p in args.baseline]
            )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    summary = summarize_history(
        entries, tier=args.tier, sources=sources, baseline=baseline_entries
    )
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_schedule(args: argparse.Namespace) -> int:
    from litmus.io_utils import write_atomic_text
    from litmus.schedule import build_schedule_plan

    try:
        plan = build_schedule_plan(
            query=args.query,
            out_dir=args.out,
            history_path=args.history,
            source=args.source,
            limit=args.limit,
            workers=args.workers,
            frequency=args.frequency,
            at=args.at,
            weekday=args.weekday,
            baseline_path=args.baseline,
            task_name=args.task_name,
            platform=args.platform,
            extra_flags=tuple(args.extra_flag or ()),
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(plan, indent=2)
    if args.out_plan:
        write_atomic_text(Path(args.out_plan), rendered + "\n")
    print(rendered)
    return 0


def _cmd_thread_export(args: argparse.Namespace) -> int:
    from litmus.io_utils import write_atomic_text
    from litmus.xthreads import export_threads, render_threads_markdown

    try:
        export = export_threads(
            [Path(p) for p in args.roots], status=args.status
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    markdown = render_threads_markdown(export)
    if args.out:
        out_path = Path(args.out)
        write_atomic_text(out_path, markdown)
        print(
            json.dumps(
                {
                    "status_filter": export["status_filter"],
                    "threads_count": export["threads_count"],
                    "out": str(out_path),
                },
                indent=2,
            )
        )
        return 0
    print(markdown)
    return 0


def _cmd_thread_queue(args: argparse.Namespace) -> int:
    from litmus.xthreads import list_thread_queue

    try:
        summary = list_thread_queue(
            [Path(p) for p in args.roots], status=args.status
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if not args.json:
        for item in summary["items"]:
            reviewer = f" reviewer={item['reviewer']}" if item["reviewer"] else ""
            print(f"[{item['status']}] {item['pack']}{reviewer}")
        print(
            json.dumps(
                {
                    "status_filter": summary["status_filter"],
                    "items_count": summary["items_count"],
                    "draft_count": summary["draft_count"],
                    "approved_count": summary["approved_count"],
                    "other_count": summary["other_count"],
                },
                indent=2,
            )
        )
    else:
        print(json.dumps(summary, indent=2))
    return 0 if summary["other_count"] == 0 else 1


def _cmd_report(args: argparse.Namespace) -> int:
    from litmus.io_utils import write_atomic_text
    from litmus.report import build_corpus_report, render_corpus_report_text

    try:
        report = build_corpus_report(
            [Path(p) for p in args.roots], tier=args.tier
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if args.out:
        write_atomic_text(Path(args.out), json.dumps(report, indent=2) + "\n")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(render_corpus_report_text(report))
    return 0 if report["malformed_packs"] == 0 else 1


def _cmd_verify_all(args: argparse.Namespace) -> int:
    from litmus.evidence import verify_evidence_packs

    try:
        summary = verify_evidence_packs([Path(p) for p in args.roots])
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if not args.json:
        for item in summary["results"]:
            marker = "OK" if item["ok"] else "FAIL"
            print(f"[{marker}] {item['pack']} ({item['status']})")
    print(
        json.dumps(
            {
                "packs_found": summary["packs_found"],
                "verified_count": summary["verified_count"],
                "failed_count": summary["failed_count"],
                "all_verified": summary["all_verified"],
            },
            indent=2,
        )
        if not args.json
        else json.dumps(summary, indent=2)
    )
    return 0 if summary["all_verified"] else 1


def _cmd_verify(args: argparse.Namespace) -> int:
    from litmus.evidence import verify_evidence_pack

    pack_dir = Path(args.pack_dir)
    if not pack_dir.exists():
        print(
            f"Error: pack directory not found: {pack_dir}\n"
            "Why: verify expects a directory containing verdict.json and reproduce.py.\n"
            "Fix: Pass the path emitted by `litmus audit-table`.",
            file=sys.stderr,
        )
        return 2
    ok, output = verify_evidence_pack(pack_dir)
    print(output)
    return 0 if ok else 1


def _cmd_thread_approve(args: argparse.Namespace) -> int:
    from litmus.xthreads import approve_thread

    pack_dir = Path(args.pack_dir)
    try:
        status = approve_thread(pack_dir, reviewer=args.reviewer)
    except (OSError, ValueError) as exc:
        print(
            f"Error: {exc}\n"
            "Why: thread approval requires an existing drafted pack and a reviewer name.\n"
            "Fix: Verify the pack path and pass --reviewer <name>.",
            file=sys.stderr,
        )
        return 2
    print(json.dumps(status, indent=2))
    return 0


def _cmd_check_doi(args: argparse.Namespace) -> int:
    from litmus.ingest import (
        ContentCache,
        extract_crossref_retractions,
        fetch_crossref_work,
        fetch_openalex_work,
    )

    cache = ContentCache(
        Path(args.cache_dir),
        contact_email=args.contact_email,
        offline=args.offline,
    )
    try:
        cr_data, cr_sha = fetch_crossref_work(cache, args.doi)
        oa_data, oa_sha = fetch_openalex_work(cache, args.doi)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3

    retractions = extract_crossref_retractions(cr_data)
    result = {
        "doi": args.doi,
        "crossref_sha256": cr_sha,
        "openalex_sha256": oa_sha,
        "crossref_retractions": retractions,
        "openalex_is_retracted": bool(oa_data.get("is_retracted", False)),
        "open_access": oa_data.get("open_access", {}),
    }
    print(json.dumps(result, indent=2))
    return 0


def _progress_callback(enabled: bool):
    if not enabled:
        return None

    def _emit(event: dict) -> None:
        print(json.dumps(event, separators=(",", ":"), ensure_ascii=False), file=sys.stderr)

    return _emit


def _cmd_sweep(args: argparse.Namespace) -> int:
    import urllib.error

    from litmus.sweep import run_sweep

    try:
        summary = run_sweep(
            args.query,
            limit=args.limit,
            cache_dir=Path(args.cache_dir),
            out_dir=Path(args.out),
            contact_email=args.contact_email,
            offline=args.offline,
            render_card=args.render_card,
            max_citations=args.max_citations,
            source=args.source,
            full_seeds=args.full_seeds,
            include_review=args.include_review,
            workers=args.workers,
            executor=args.executor,
            check_images=args.check_images,
            require_corroboration=args.require_corroboration,
            seed_max=args.seed_max,
            resume=args.resume,
            state_path=Path(args.state_file) if args.state_file else None,
            progress_cb=_progress_callback(args.progress),
            history_path=Path(args.history) if args.history else None,
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (urllib.error.URLError, TimeoutError) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()
        print(
            f"Error: upstream API unavailable ({exc})\n"
            "Why: Europe PMC / NCBI / OpenAlex / Crossref returned a network, timeout, or HTTP error after retries.\n"
            "Fix: Retry shortly, try --source ncbi or --source openalex, or pass --offline to audit cached papers.",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_batch(args: argparse.Namespace) -> int:
    import urllib.error

    from litmus.sweep import run_batch

    manifest_path = Path(args.manifest)
    try:
        raw = manifest_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        print(
            f"Error: manifest not found: {manifest_path}\n"
            "Why: batch requires a JSON manifest file with a 'jobs' array.\n"
            "Fix: pass a valid path, for example litmus batch jobs.json --workers 4.",
            file=sys.stderr,
        )
        return 2
    except OSError as exc:
        print(
            f"Error: cannot read manifest {manifest_path}: {exc}\n"
            "Why: the manifest file must be readable UTF-8 JSON.\n"
            "Fix: check file permissions and encoding, then retry.",
            file=sys.stderr,
        )
        return 2
    try:
        manifest = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(
            f"Error: invalid JSON in {manifest_path}: {exc}\n"
            "Why: batch manifest must be valid JSON.\n"
            'Fix: validate the file, e.g. {"jobs": [{"id": "plos", "query": "..."}]}.',
            file=sys.stderr,
        )
        return 2
    try:
        summary = run_batch(
            manifest,
            cache_dir=Path(args.cache_dir),
            out_dir=Path(args.out),
            workers=args.workers,
            contact_email=args.contact_email,
            offline=args.offline,
            render_card=args.render_card,
            max_citations=args.max_citations,
            source=args.source,
            full_seeds=args.full_seeds,
            include_review=args.include_review,
            executor=args.executor,
            check_images=args.check_images,
            require_corroboration=args.require_corroboration,
            seed_max=args.seed_max,
            resume=args.resume,
            progress_cb=_progress_callback(args.progress),
            history_dir=Path(args.history_dir) if args.history_dir else None,
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (urllib.error.URLError, TimeoutError) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()
        print(
            f"Error: upstream API unavailable ({exc})\n"
            "Why: at least one batch job could not reach its upstream API.\n"
            "Fix: retry shortly, use --source ncbi or --source openalex, or pass --offline.",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(summary, indent=2))
    return 0 if summary["jobs_failed"] == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    """Build top-level argparse CLI."""
    parser = argparse.ArgumentParser(
        prog="litmus",
        description="Local-first scientific data forensics with reproducible proof bundles.",
    )
    parser.add_argument("--version", action="version", version=f"litmus {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser(
        "audit-table", help="Audit a supplementary CSV/TSV/XLSX/XLS/DOCX table."
    )
    p_audit.add_argument("path", help="Path to .csv, .tsv, .xlsx, .xls, or .docx table")
    p_audit.add_argument("--doi", required=True, help="Paper DOI")
    p_audit.add_argument("--title", required=True, help="Paper title")
    p_audit.add_argument("--journal", default="", help="Journal name")
    p_audit.add_argument("--year", type=int, default=None, help="Publication year")
    p_audit.add_argument("--caption", default="", help="Table caption for disclosure guard")
    p_audit.add_argument("--out", default="findings", help="Output directory for evidence packs")
    p_audit.add_argument(
        "--render-card", action="store_true", help="Render 1200x675 PNG evidence card"
    )
    p_audit.add_argument(
        "--history", default=None, help="Append findings to an audit verdict history ledger"
    )
    p_audit.set_defaults(func=_cmd_audit_table)

    p_image = sub.add_parser(
        "audit-image",
        help="Audit one or more supplementary images for duplicate/cloned regions.",
    )
    p_image.add_argument("paths", nargs="+", help="Paths to image files to compare")
    p_image.add_argument("--doi", required=True, help="Paper DOI")
    p_image.add_argument("--title", required=True, help="Paper title")
    p_image.add_argument("--journal", default="", help="Journal name")
    p_image.add_argument("--year", type=int, default=None, help="Publication year")
    p_image.add_argument("--out", default="findings", help="Output directory for evidence packs")
    p_image.add_argument(
        "--render-card", action="store_true", help="Render 1200x675 PNG evidence card"
    )
    p_image.add_argument(
        "--history", default=None, help="Append findings to an audit verdict history ledger"
    )
    p_image.set_defaults(func=_cmd_audit_image)

    p_history = sub.add_parser(
        "history",
        help="Summarize one or more append-only audit verdict history ledgers.",
    )
    p_history.add_argument(
        "paths",
        nargs="+",
        help="One or more .litmus_history.jsonl files or directories containing them",
    )
    p_history.add_argument(
        "--tier",
        choices=("VERIFIED_ANOMALY", "NEEDS_HUMAN_REVIEW"),
        default=None,
        help="Only summarize entries at this confidence tier",
    )
    p_history.add_argument(
        "--baseline",
        action="append",
        default=None,
        help="Baseline ledger file or directory to diff against (repeatable; reports new/resolved findings)",
    )
    p_history.set_defaults(func=_cmd_history)

    p_schedule = sub.add_parser(
        "schedule",
        help="Generate a recurring audit schedule plan (cron, systemd timer, Windows schtasks).",
    )
    p_schedule.add_argument("--query", required=True, help="Sweep search query")
    p_schedule.add_argument("--out", default="findings", help="Output directory for packs")
    p_schedule.add_argument(
        "--history", required=True, help="History ledger path for recurring runs"
    )
    p_schedule.add_argument(
        "--baseline", default=None, help="Baseline ledger path for diff commands"
    )
    p_schedule.add_argument(
        "--source",
        choices=("auto", "ncbi", "openalex", "epmc"),
        default="ncbi",
        help="Paper discovery source (default: ncbi)",
    )
    p_schedule.add_argument("--limit", type=int, default=10, help="Max papers per run")
    p_schedule.add_argument("--workers", type=int, default=4, help="Sweep worker count")
    p_schedule.add_argument(
        "--frequency",
        choices=("hourly", "daily", "weekly"),
        default="daily",
        help="Schedule frequency (default: daily)",
    )
    p_schedule.add_argument("--at", default="03:00", help="24-hour HH:MM start time")
    p_schedule.add_argument(
        "--weekday",
        type=int,
        default=1,
        help="Cron weekday 0-6 for --frequency weekly (default: 1 Monday)",
    )
    p_schedule.add_argument(
        "--platform",
        choices=("auto", "cron", "systemd", "windows"),
        default="auto",
        help="Target scheduler format (default: auto -> windows)",
    )
    p_schedule.add_argument(
        "--task-name", default="LitmusRecurringSweep", help="Windows scheduled task name"
    )
    p_schedule.add_argument(
        "--extra-flag",
        action="append",
        default=None,
        help="Additional sweep flag (repeatable), e.g. --extra-flag --check-images",
    )
    p_schedule.add_argument(
        "--out-plan", default=None, help="Write the JSON plan to this path"
    )
    p_schedule.set_defaults(func=_cmd_schedule)

    p_report = sub.add_parser(
        "report",
        help="Summarize existing Evidence Packs under one or more roots by paper, tier and code.",
    )
    p_report.add_argument(
        "roots", nargs="+", help="Pack directories or parent directories containing packs"
    )
    p_report.add_argument(
        "--tier",
        choices=("VERIFIED_ANOMALY", "NEEDS_HUMAN_REVIEW"),
        default=None,
        help="Only include packs at this confidence tier",
    )
    p_report.add_argument(
        "--json", action="store_true", help="Emit the full JSON corpus report"
    )
    p_report.add_argument(
        "--out", default=None, help="Write the full JSON report atomically to this path"
    )
    p_report.set_defaults(func=_cmd_report)

    p_verify = sub.add_parser("verify", help="Verify an evidence pack offline via reproduce.py.")
    p_verify.add_argument("pack_dir", help="Path to an evidence pack directory")
    p_verify.set_defaults(func=_cmd_verify)

    p_verify_all = sub.add_parser(
        "verify-all",
        help="Recursively verify every Evidence Pack under one or more roots.",
    )
    p_verify_all.add_argument(
        "roots", nargs="+", help="Pack directories or parent directories containing packs"
    )
    p_verify_all.add_argument(
        "--json", action="store_true", help="Emit the full JSON report including per-pack output"
    )
    p_verify_all.set_defaults(func=_cmd_verify_all)

    p_queue = sub.add_parser(
        "thread-queue",
        help="List drafted and approved X thread packs under one or more roots.",
    )
    p_queue.add_argument(
        "roots", nargs="+", help="Pack directories or parent directories containing packs"
    )
    p_queue.add_argument(
        "--status",
        choices=("draft", "approved"),
        default=None,
        help="Only list threads in this approval state",
    )
    p_queue.add_argument(
        "--json", action="store_true", help="Emit the full JSON queue report"
    )
    p_queue.set_defaults(func=_cmd_thread_queue)

    p_export = sub.add_parser(
        "thread-export",
        help="Export drafted or approved X threads as one Markdown bundle.",
    )
    p_export.add_argument(
        "roots", nargs="+", help="Pack directories or parent directories containing packs"
    )
    p_export.add_argument(
        "--status",
        choices=("draft", "approved"),
        default="approved",
        help="Export threads in this approval state (default: approved)",
    )
    p_export.add_argument(
        "--out", default=None, help="Write the Markdown bundle atomically to this path"
    )
    p_export.set_defaults(func=_cmd_thread_export)

    p_approve = sub.add_parser("thread-approve", help="Approve a drafted X thread for a pack.")
    p_approve.add_argument("pack_dir", help="Path to an evidence pack directory")
    p_approve.add_argument("--reviewer", required=True, help="Human reviewer identifier")
    p_approve.set_defaults(func=_cmd_thread_approve)

    p_doi = sub.add_parser("check-doi", help="Check Crossref & OpenAlex retraction status.")
    p_doi.add_argument("doi", help="DOI to query")
    p_doi.add_argument("--cache-dir", default=".litmus_cache", help="Local SHA-256 cache dir")
    p_doi.add_argument(
        "--contact-email", default="research@aegeanworks.studio", help="Polite pool contact email"
    )
    p_doi.add_argument("--offline", action="store_true", help="Read local cache only")
    p_doi.set_defaults(func=_cmd_check_doi)

    p_sweep = sub.add_parser(
        "sweep", help="Sweep open-access Europe PMC papers and emit verified evidence packs."
    )
    p_sweep.add_argument(
        "--query",
        default='(HAS_SUPPL:"Y" AND HAS_FT:"Y" AND SRC:PMC AND PUB_YEAR:[2025 TO 2026])',
        help="Europe PMC search query",
    )
    p_sweep.add_argument("--limit", type=int, default=10, help="Max papers to audit")
    p_sweep.add_argument(
        "--max-citations",
        type=int,
        default=25,
        help="Max bibliography DOIs to verify per paper (0 skips citation checks)",
    )
    p_sweep.add_argument("--cache-dir", default=".litmus_cache", help="Local SHA-256 cache dir")
    p_sweep.add_argument("--out", default="findings", help="Output directory for evidence packs")
    p_sweep.add_argument(
        "--contact-email", default="research@aegeanworks.studio", help="Polite pool contact email"
    )
    p_sweep.add_argument("--offline", action="store_true", help="Read local cache only")
    p_sweep.add_argument(
        "--render-card", action="store_true", help="Render 1200x675 PNG evidence card"
    )
    p_sweep.add_argument(
        "--source",
        choices=("auto", "ncbi", "openalex", "epmc"),
        default="auto",
        help="Paper discovery source (default: auto, tries Europe PMC then NCBI PMC)",
    )
    p_sweep.add_argument(
        "--full-seeds",
        action="store_true",
        help="Scan the full PRNG seed bank (0-1000, 1990-2026, magic seeds) instead of compact seeds",
    )
    p_sweep.add_argument(
        "--include-review",
        action="store_true",
        help="Also write Evidence Packs for NEEDS_HUMAN_REVIEW findings (never auto-posted)",
    )
    p_sweep.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Concurrent paper audits within one sweep (default: 4; deterministic output order)",
    )
    p_sweep.add_argument(
        "--executor",
        choices=("thread", "process"),
        default="thread",
        help="Worker executor: thread for I/O-heavy live sweeps, process for CPU-bound offline corpora",
    )
    p_sweep.add_argument(
        "--resume",
        action="store_true",
        help="Reuse completed papers from <out>/.litmus_state.jsonl and save progress for later resumes",
    )
    p_sweep.add_argument(
        "--state-file",
        default=None,
        help="Explicit JSONL checkpoint path (saves each completed paper; combine with --resume)",
    )
    p_sweep.add_argument(
        "--progress",
        action="store_true",
        help="Print one JSON progress event per line to stderr",
    )
    p_sweep.add_argument(
        "--require-corroboration",
        action="store_true",
        help="Require >= 2 independent anomaly classes before a finding stays VERIFIED_ANOMALY",
    )
    p_sweep.add_argument(
        "--seed-max",
        type=int,
        default=None,
        help="Scan PRNG seeds 0..N (plus magic seeds); overrides --full-seeds ceiling",
    )
    p_sweep.add_argument(
        "--check-images",
        action="store_true",
        help="Fetch direct supplementary images and run conservative duplicate-image forensics",
    )
    p_sweep.add_argument(
        "--history", default=None, help="Append audited findings to a verdict history ledger"
    )
    p_sweep.set_defaults(func=_cmd_sweep)

    p_batch = sub.add_parser(
        "batch", help="Run multiple sweep queries concurrently from a JSON manifest."
    )
    p_batch.add_argument("manifest", help="JSON manifest with a non-empty 'jobs' array")
    p_batch.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Max concurrent batch jobs (each job audits its papers sequentially; default: 4)",
    )
    p_batch.add_argument("--cache-dir", default=".litmus_cache", help="Shared local SHA-256 cache dir")
    p_batch.add_argument("--out", default="findings", help="Root output dir; each job gets <out>/<id>")
    p_batch.add_argument(
        "--contact-email", default="research@aegeanworks.studio", help="Polite pool contact email"
    )
    p_batch.add_argument("--offline", action="store_true", help="Read local cache only")
    p_batch.add_argument(
        "--render-card", action="store_true", help="Render 1200x675 PNG evidence cards"
    )
    p_batch.add_argument(
        "--max-citations",
        type=int,
        default=25,
        help="Default per-job max bibliography DOIs to verify (0 skips citation checks)",
    )
    p_batch.add_argument(
        "--source",
        choices=("auto", "ncbi", "openalex", "epmc"),
        default="auto",
        help="Default paper discovery source for jobs without a source override",
    )
    p_batch.add_argument(
        "--full-seeds",
        action="store_true",
        help="Default jobs to the full PRNG seed bank instead of compact seeds",
    )
    p_batch.add_argument(
        "--include-review",
        action="store_true",
        help="Default jobs to also writing Evidence Packs for NEEDS_HUMAN_REVIEW findings",
    )
    p_batch.add_argument(
        "--executor",
        choices=("thread", "process"),
        default="thread",
        help="Default per-job worker executor (jobs can override with 'executor' in the manifest)",
    )
    p_batch.add_argument(
        "--check-images",
        action="store_true",
        help="Default jobs to fetch direct supplementary images and run image forensics",
    )
    p_batch.add_argument(
        "--require-corroboration",
        action="store_true",
        help="Default jobs to require >= 2 independent anomaly classes before VERIFIED_ANOMALY",
    )
    p_batch.add_argument(
        "--seed-max",
        type=int,
        default=None,
        help="Default PRNG seed ceiling (0..N plus magic seeds) for jobs without a seed_max override",
    )
    p_batch.add_argument(
        "--resume",
        action="store_true",
        help="Default jobs to resume from <out>/<id>/.litmus_state.jsonl when present",
    )
    p_batch.add_argument(
        "--progress",
        action="store_true",
        help="Print one JSON progress event per line to stderr (includes job_id)",
    )
    p_batch.add_argument(
        "--history-dir",
        default=None,
        help="Write per-job verdict history ledgers to <dir>/<job_id>.litmus_history.jsonl",
    )
    p_batch.set_defaults(func=_cmd_batch)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
