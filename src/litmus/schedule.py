"""Recurring audit schedule plan builder (cron, systemd timer, Windows Task Scheduler)."""

from __future__ import annotations

import shlex
from typing import Any

FREQUENCIES = ("hourly", "daily", "weekly")
DEFAULT_TASK_NAME = "LitmusRecurringSweep"


def _parse_at(at: str) -> tuple[int, int]:
    parts = at.split(":")
    if len(parts) != 2:
        raise ValueError(
            f"Invalid --at time: {at!r}\n"
            "Why: schedule times must use 24-hour HH:MM format.\n"
            "Fix: pass --at 03:00."
        )
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError(
            f"Invalid --at time: {at!r}\n"
            "Why: schedule times must use 24-hour HH:MM format.\n"
            "Fix: pass --at 03:00."
        ) from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(
            f"Invalid --at time: {at!r}\n"
            "Why: hour must be 00-23 and minute 00-59.\n"
            "Fix: pass --at 03:00."
        )
    return hour, minute


def cron_expression(frequency: str, at: str = "03:00", weekday: int = 1) -> str:
    """Return a 5-field cron expression for hourly/daily/weekly schedules."""
    if frequency not in FREQUENCIES:
        raise ValueError(
            f"Invalid schedule frequency: {frequency!r}\n"
            "Why: supported frequencies are hourly, daily and weekly.\n"
            "Fix: pass --frequency daily (or hourly/weekly)."
        )
    hour, minute = _parse_at(at)
    if frequency == "hourly":
        return f"{minute} * * * *"
    if frequency == "weekly":
        if not 0 <= weekday <= 6:
            raise ValueError(
                f"Invalid --weekday: {weekday}\n"
                "Why: cron weekdays are 0 (Sunday) through 6 (Saturday).\n"
                "Fix: pass --weekday 1 for Monday."
            )
        return f"{minute} {hour} * * {weekday}"
    return f"{minute} {hour} * * *"


def build_schedule_plan(
    *,
    query: str,
    out_dir: str,
    history_path: str,
    source: str = "ncbi",
    limit: int = 10,
    workers: int = 4,
    frequency: str = "daily",
    at: str = "03:00",
    weekday: int = 1,
    baseline_path: str | None = None,
    task_name: str = DEFAULT_TASK_NAME,
    platform: str = "auto",
    extra_flags: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build a deterministic recurring-sweep plan with commands for common schedulers."""
    if platform not in ("auto", "cron", "systemd", "windows"):
        raise ValueError(
            f"Invalid platform: {platform!r}\n"
            "Why: platform must be auto, cron, systemd or windows.\n"
            "Fix: pass --platform windows (or cron/systemd/auto)."
        )
    expression = cron_expression(frequency, at=at, weekday=weekday)
    audit_argv = [
        "python",
        "-m",
        "litmus.cli",
        "sweep",
        "--query",
        query,
        "--source",
        source,
        "--limit",
        str(limit),
        "--workers",
        str(workers),
        "--out",
        out_dir,
        "--resume",
        "--progress",
        "--history",
        history_path,
    ]
    for flag in extra_flags:
        if not flag.startswith("--"):
            raise ValueError(
                f"Invalid extra flag: {flag!r}\n"
                "Why: extra flags must begin with '--'.\n"
                "Fix: pass flags such as --check-images."
            )
        audit_argv.append(flag)
    audit_command = " ".join(shlex.quote(part) for part in audit_argv)
    diff_command = None
    if baseline_path:
        diff_argv = [
            "python",
            "-m",
            "litmus.cli",
            "history",
            history_path,
            "--baseline",
            baseline_path,
        ]
        diff_command = " ".join(shlex.quote(part) for part in diff_argv)
    hour, minute = _parse_at(at)
    platform_name = platform
    if platform_name == "auto":
        platform_name = "windows"
    plan: dict[str, Any] = {
        "frequency": frequency,
        "at": f"{hour:02d}:{minute:02d}",
        "weekday": weekday if frequency == "weekly" else None,
        "cron": expression,
        "platform": platform_name,
        "audit_command": audit_command,
        "diff_command": diff_command,
        "history_path": history_path,
        "baseline_path": baseline_path,
        "task_name": task_name,
        "notes": (
            "Schedule audit_command to run repeatedly. Each run appends to history_path; "
            "run diff_command to see new or resolved findings against baseline_path."
            if diff_command
            else "Schedule audit_command to run repeatedly. Each run appends to history_path; "
            "pass --baseline to generate a diff command."
        ),
    }
    if platform_name == "cron":
        plan["cron_entry"] = f"{expression} cd <workspace> && {audit_command}"
    elif platform_name == "systemd":
        plan["systemd_service"] = (
            "[Service]\n"
            "Type=oneshot\n"
            f"WorkingDirectory=<workspace>\n"
            f"ExecStart=/bin/sh -c {shlex.quote(audit_command)}\n"
        )
        if frequency == "hourly":
            calendar = "*-*-* *:%02d:00" % minute
        elif frequency == "weekly":
            calendar = "Mon *-*-* %02d:%02d:00" % (hour, minute)
        else:
            calendar = "*-*-* %02d:%02d:00" % (hour, minute)
        plan["systemd_timer"] = (
            "[Timer]\n"
            f"OnCalendar={calendar}\n"
            "Persistent=true\n"
        )
    elif platform_name == "windows":
        if frequency == "hourly":
            sn = f"/SC HOURLY /MO 1 /ST {hour:02d}:{minute:02d}"
        elif frequency == "weekly":
            days = {
                0: "SUN",
                1: "MON",
                2: "TUE",
                3: "WED",
                4: "THU",
                5: "FRI",
                6: "SAT",
            }
            sn = f"/SC WEEKLY /D {days[weekday]} /ST {hour:02d}:{minute:02d}"
        else:
            sn = f"/SC DAILY /ST {hour:02d}:{minute:02d}"
        plan["windows_schtasks"] = (
            f'schtasks /Create /F /TN "{task_name}" {sn} '
            f'/TR "cmd /c cd /d <workspace> && {audit_command}"'
        )
    if diff_command:
        plan["windows_diff_schtasks"] = (
            f'schtasks /Create /F /TN "{task_name}_diff" '
            f'/SC ONCE /ST {hour:02d}:{minute:02d} '
            f'/TR "cmd /c cd /d <workspace> && {diff_command}"'
        )
    return plan
