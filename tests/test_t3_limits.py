import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "t3_limits.py"
SPLIT = ("--weekly-threshold", "5")


def window(window_id, kind, remaining):
    return {"id": window_id, "kind": kind, "usedPercent": 100 - remaining}


class TestT3Limits(unittest.TestCase):
    def check_limits(self, windows, args=SPLIT, *, stale=False):
        now = datetime.now(timezone.utc)
        checked_at = now - timedelta(hours=1) if stale else now
        cache = {"usageLimits": {"checkedAt": checked_at.isoformat(), "windows": windows}}
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "provider.json").write_text(json.dumps(cache), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(SCRIPT), "--cache-dir", directory, "--json", *args],
                capture_output=True, text=True, encoding="utf-8",
            )
        self.assertEqual(result.stderr, "")
        return result.returncode, json.loads(result.stdout)

    def test_split_threshold_boundaries(self):
        for session, weekly, code, stop_id in (
            (21, 6, 0, None), (60, 19, 0, None), (60, 20, 0, None),
            (21, 5, 10, "seven_day"), (20, 100, 10, "five_hour"),
            (20, 19, 10, "five_hour"), (50, 100, 0, None), (51, 100, 0, None),
        ):
            with self.subTest(session=session, weekly=weekly):
                exit_code, result = self.check_limits([
                    window("five_hour", "session", session), window("seven_day", "weekly", weekly),
                ])
                self.assertEqual(exit_code, code)
                self.assertEqual(result["decision"], "stop" if code else "continue")
                finish_only = code == 0 and 5 < weekly < 20
                self.assertEqual(result["finish_only"], finish_only)
                self.assertEqual(result["economy"], code == 0 and not finish_only and min(session, weekly) <= 50)
                self.assertEqual(result["lowest_remaining_pct"], min(session, weekly))
                self.assertEqual(result["lowest_session_remaining_pct"], session)
                self.assertEqual(result["lowest_weekly_remaining_pct"], weekly)
                self.assertEqual(result["session_threshold_remaining_pct"], 20)
                self.assertEqual(result["weekly_threshold_remaining_pct"], 5)
                self.assertEqual([reason["id"] for reason in result["stop_reasons"]], [stop_id] if stop_id else [])

    def test_model_and_shared_weekly_windows(self):
        windows = [
            window("five_hour", "session", 70), window("seven_day", "weekly", 70),
            window("seven_day_sonnet", "weekly", 5), window("seven_day_opus", "weekly", 3),
        ]
        code, result = self.check_limits(windows, (*SPLIT, "--model", "anthropic/claude-sonnet-5-5"))
        self.assertEqual(code, 10)
        self.assertEqual(result["lowest_weekly_remaining_pct"], 5)
        self.assertEqual([r["id"] for r in result["stop_reasons"]], ["seven_day_sonnet"])
        code, result = self.check_limits(windows[:2] + windows[3:], (*SPLIT, "--model", "claude-sonnet"))
        self.assertEqual(code, 0)
        self.assertEqual(result["lowest_remaining_pct"], 70)
        self.assertFalse(result["economy"])
        code, result = self.check_limits(windows[:1] + [window("seven_day", "weekly", 5)],
                                         (*SPLIT, "--model", "claude-sonnet"))
        self.assertEqual(code, 10)
        self.assertEqual(result["stop_reasons"][0]["id"], "seven_day")

    def test_unknown_model_window_remains_applicable(self):
        windows = [
            window("five_hour", "session", 70), window("seven_day", "weekly", 70),
            window("seven_day_unmapped_shared", "weekly", 3),
        ]
        code, result = self.check_limits(windows, (*SPLIT, "--model", "claude-sonnet"))
        self.assertEqual(code, 10)
        self.assertEqual(result["lowest_weekly_remaining_pct"], 3)
        self.assertEqual([r["id"] for r in result["stop_reasons"]], ["seven_day_unmapped_shared"])

    def test_all_planned_models_are_applicable(self):
        windows = [
            window("five_hour", "session", 70), window("seven_day", "weekly", 70),
            window("seven_day_fable", "weekly", 5), window("seven_day_sonnet", "weekly", 19),
            window("seven_day_opus", "weekly", 2),
        ]
        code, result = self.check_limits(windows, (*SPLIT, "--model", "claude-sonnet"))
        self.assertEqual(code, 0)
        self.assertTrue(result["finish_only"])
        code, result = self.check_limits(windows, (
            *SPLIT, "--model", "claude-sonnet", "--model", "anthropic/claude-fable",
        ))
        self.assertEqual(code, 10)
        self.assertEqual(result["lowest_weekly_remaining_pct"], 5)
        self.assertEqual([r["id"] for r in result["stop_reasons"]], ["seven_day_fable"])

    def test_provider_weekly_pools(self):
        windows = [window("gemini-weekly", "weekly", 3), window("3p-weekly", "weekly", 6)]
        for model, code, remaining in (("gemini-4-hydrogen", 10, 3), ("claude-sonnet-5-5", 0, 6)):
            with self.subTest(model=model):
                exit_code, result = self.check_limits(windows, (*SPLIT, "--model", model))
                self.assertEqual(exit_code, code)
                self.assertEqual(result["lowest_weekly_remaining_pct"], remaining)

    def test_single_fresh_window_is_enough(self):
        for window_id, kind, remaining, code in (
            ("seven_day", "weekly", 6, 0), ("seven_day", "weekly", 5, 10),
            ("five_hour", "session", 21, 0), ("five_hour", "session", 20, 10),
        ):
            with self.subTest(kind=kind, remaining=remaining):
                exit_code, result = self.check_limits([window(window_id, kind, remaining)])
                self.assertEqual(exit_code, code)
                other = "session" if kind == "weekly" else "weekly"
                self.assertIsNone(result[f"lowest_{other}_remaining_pct"])

    def test_no_fresh_applicable_windows(self):
        for windows, stale in (
            ([], False), ([window("five_hour", "session", 5)], True),
            ([window("seven_day_opus", "weekly", 3)], False),
        ):
            with self.subTest(windows=windows, stale=stale):
                code, result = self.check_limits(windows, (*SPLIT, "--model", "claude-sonnet"), stale=stale)
                self.assertEqual(code, 20)
                self.assertEqual(result["decision"], "unknown")
                self.assertIsNone(result["lowest_remaining_pct"])
                self.assertEqual(result["stop_reasons"], [])
                self.assertFalse(result["economy"])

    def test_missing_or_unrecognized_kind_keeps_session_threshold(self):
        for kind in (None, "", "unsupported"):
            with self.subTest(kind=kind):
                code, result = self.check_limits([window("seven_day", kind, 6)])
                self.assertEqual(code, 10)
                self.assertEqual(result["lowest_session_remaining_pct"], 6)
                self.assertIsNone(result["lowest_weekly_remaining_pct"])
                self.assertEqual(result["stop_reasons"][0]["kind"], "unknown")
                self.assertEqual(result["stop_reasons"][0]["threshold_remaining_pct"], 20)

    def test_finish_only_threshold_can_only_be_raised(self):
        for threshold, remaining, expected in ((10, 19, True), (25, 24, True), (25, 25, False)):
            with self.subTest(threshold=threshold, remaining=remaining):
                code, result = self.check_limits(
                    [window("seven_day", "weekly", remaining)],
                    (*SPLIT, "--weekly-finish-only-threshold", str(threshold)),
                )
                self.assertEqual(code, 0)
                self.assertEqual(result["finish_only"], expected)

    def test_unknown_kind_uses_custom_session_threshold(self):
        code, result = self.check_limits([window("other", "other", 25)], ("--session-threshold", "25"))
        self.assertEqual(code, 10)
        self.assertEqual(result["stop_reasons"][0]["kind"], "unknown")
        self.assertEqual(result["stop_reasons"][0]["threshold_remaining_pct"], 25)

    def test_legacy_threshold_uses_all_windows(self):
        windows = [window("five_hour", "session", 21), window("seven_day_opus", "weekly", 6)]
        for args, code in ((("--threshold", "6"), 10), (("--threshold", "5"), 0), ((), 0)):
            with self.subTest(args=args):
                exit_code, result = self.check_limits(windows, args)
                self.assertEqual(exit_code, code)
                self.assertEqual(result["lowest_remaining_pct"], 6)
                self.assertEqual(result["threshold_remaining_pct"], float(args[1]) if args else None)
                self.assertNotIn("stop_reasons", result)
