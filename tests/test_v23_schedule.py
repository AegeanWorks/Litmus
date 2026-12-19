"""Offline tests for v23: recurring schedule plan generation."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.cli import build_parser, main
from litmus.schedule import build_schedule_plan, cron_expression


class TestSchedulePlan(unittest.TestCase):
    def test_cron_expressions_for_frequencies(self) -> None:
        self.assertEqual(cron_expression("hourly", at="07:30"), "30 * * * *")
        self.assertEqual(cron_expression("daily", at="03:15"), "15 3 * * *")
        self.assertEqual(cron_expression("weekly", at="04:05", weekday=1), "5 4 * * 1")
        with self.assertRaises(ValueError) as invalid:
            cron_expression("monthly")
        self.assertIn("Why:", str(invalid.exception))
        with self.assertRaises(ValueError):
            cron_expression("daily", at="24:00")

    def test_windows_plan_contains_audit_diff_and_schtasks(self) -> None:
        plan = build_schedule_plan(
            query="open access",
            out_dir="findings",
            history_path="history/run.jsonl",
            baseline_path="history/baseline.jsonl",
            frequency="weekly",
            at="04:30",
            weekday=2,
            platform="windows",
            extra_flags=("--check-images",),
        )
        self.assertEqual(plan["cron"], "30 4 * * 2")
        self.assertIn("litmus.cli sweep", plan["audit_command"])
        self.assertIn("--history history/run.jsonl", plan["audit_command"])
        self.assertIn("--check-images", plan["audit_command"])
        self.assertIn("--resume", plan["audit_command"])
        self.assertIn("litmus.cli history history/run.jsonl --baseline history/baseline.jsonl", plan["diff_command"])
        self.assertIn("/SC WEEKLY /D TUE /ST 04:30", plan["windows_schtasks"])
        self.assertIn("LitmusRecurringSweep", plan["windows_schtasks"])
        self.assertIn("LitmusRecurringSweep_diff", plan["windows_diff_schtasks"])

    def test_cron_and_systemd_plan_formats(self) -> None:
        cron_plan = build_schedule_plan(
            query="q",
            out_dir="out",
            history_path="h.jsonl",
            frequency="daily",
            at="02:10",
            platform="cron",
        )
        self.assertIn("10 2 * * *", cron_plan["cron_entry"])
        self.assertIn("litmus.cli sweep", cron_plan["cron_entry"])
        self.assertIsNone(cron_plan["diff_command"])
        systemd_plan = build_schedule_plan(
            query="q",
            out_dir="out",
            history_path="h.jsonl",
            frequency="weekly",
            at="06:00",
            weekday=1,
            platform="systemd",
        )
        self.assertIn("ExecStart=", systemd_plan["systemd_service"])
        self.assertIn("OnCalendar=Mon *-*-* 06:00:00", systemd_plan["systemd_timer"])
        self.assertIn("Persistent=true", systemd_plan["systemd_timer"])

    def test_invalid_platform_and_extra_flag_raise_usage_errors(self) -> None:
        with self.assertRaises(ValueError):
            build_schedule_plan(
                query="q",
                out_dir="out",
                history_path="h.jsonl",
                platform="cron2",
            )
        with self.assertRaises(ValueError) as bad_flag:
            build_schedule_plan(
                query="q",
                out_dir="out",
                history_path="h.jsonl",
                extra_flags=("check-images",),
            )
        self.assertIn("Why:", str(bad_flag.exception))

    def test_cli_schedule_prints_json_and_writes_plan_file(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "schedule",
                "--query",
                "PLoS One",
                "--history",
                "h.jsonl",
                "--platform",
                "cron",
                "--frequency",
                "daily",
                "--at",
                "01:05",
            ]
        )
        self.assertEqual(args.frequency, "daily")
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "plan.json"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "schedule",
                        "--query",
                        "PLoS One",
                        "--history",
                        "h.jsonl",
                        "--platform",
                        "cron",
                        "--frequency",
                        "daily",
                        "--at",
                        "01:05",
                        "--out-plan",
                        str(plan_path),
                    ]
                )
            self.assertEqual(code, 0)
            plan = json.loads(buffer.getvalue())
            self.assertEqual(plan["cron"], "5 1 * * *")
            self.assertEqual(json.loads(plan_path.read_text(encoding="utf-8")), plan)
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = main(
                    [
                        "schedule",
                        "--query",
                        "q",
                        "--history",
                        "h.jsonl",
                        "--at",
                        "25:00",
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("Why:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
