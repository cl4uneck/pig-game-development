"""Unit and CLI tests for tools/recount/coop_cost.py."""

import sys

sys.dont_write_bytecode = True

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.recount import coop_cost

SCRIPT_PATH = Path(__file__).resolve().with_name("coop_cost.py")


def _make_payload(
    tasks_coop=1,
    tasks_total=4,
    code_coop=1,
    code_total=4,
    window="M2 probe 2.1",
    tasks_units="tasks",
    code_units="significant_lines",
):
    payload = {
        "tasks": {"units": tasks_units, "coop": tasks_coop, "total": tasks_total},
        "code": {"units": code_units, "coop": code_coop, "total": code_total},
    }
    if window is not None:
        payload["window"] = window
    return payload


class CoopCostTests(unittest.TestCase):
    def _run_cli_text(self, raw_text):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "input.json"
            path.write_text(raw_text, encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-B", str(SCRIPT_PATH), str(path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )

    def _run_cli_json(self, payload):
        return self._run_cli_text(json.dumps(payload))

    def test_tasks_threshold_49_999_50_50_001(self):
        cases = [
            (49999, 100000, "PASS", 0, False),
            (50000, 100000, "PASS", 0, True),
            (5, 10, "PASS", 0, True),
            (50001, 100000, "FAIL", 1, False),
        ]
        for coop, total, expected_verdict, expected_code, expected_boundary in cases:
            with self.subTest(coop=coop, total=total):
                proc = self._run_cli_json(_make_payload(tasks_coop=coop, tasks_total=total, code_coop=1, code_total=10))
                self.assertEqual(proc.returncode, expected_code, proc.stderr)
                self.assertIn(f"tasks: {coop}/{total}", proc.stdout)
                self.assertIn(f"R20 VERDICT: {expected_verdict}", proc.stdout)
                if expected_boundary:
                    self.assertIn("exact 50% boundary", proc.stdout)

    def test_code_threshold_49_999_50_50_001(self):
        cases = [
            (49999, 100000, "PASS", 0, False),
            (50000, 100000, "PASS", 0, True),
            (1, 2, "PASS", 0, True),
            (50001, 100000, "FAIL", 1, False),
        ]
        for coop, total, expected_verdict, expected_code, expected_boundary in cases:
            with self.subTest(coop=coop, total=total):
                proc = self._run_cli_json(_make_payload(tasks_coop=1, tasks_total=10, code_coop=coop, code_total=total))
                self.assertEqual(proc.returncode, expected_code, proc.stderr)
                self.assertIn(f"code: {coop}/{total}", proc.stdout)
                self.assertIn(f"R20 VERDICT: {expected_verdict}", proc.stdout)
                if expected_boundary:
                    self.assertIn("exact 50% boundary", proc.stdout)

    def test_decimal_json_values_without_float_rounding(self):
        raw = json.dumps({
            "window": "M2 probe 2.1",
            "tasks": {"units": "story_points", "coop": 49.999, "total": 100},
            "code": {"units": "kloc", "coop": 50.0, "total": 100},
        })
        proc_pass = self._run_cli_text(raw)
        self.assertEqual(proc_pass.returncode, 0, proc_pass.stderr)
        self.assertIn("R20 VERDICT: PASS", proc_pass.stdout)

        raw_fail = json.dumps({
            "window": "M2 probe 2.1",
            "tasks": {"units": "story_points", "coop": 50.001, "total": 100},
            "code": {"units": "kloc", "coop": 50.0, "total": 100},
        })
        proc_fail = self._run_cli_text(raw_fail)
        self.assertEqual(proc_fail.returncode, 1, proc_fail.stderr)
        self.assertIn("R20 VERDICT: FAIL", proc_fail.stdout)

    def test_mixed_verdicts_trigger_fail(self):
        # tasks <= 50%, code > 50% -> FAIL (exit 1)
        proc_code_fail = self._run_cli_json(_make_payload(tasks_coop=5, tasks_total=10, code_coop=501, code_total=1000))
        self.assertEqual(proc_code_fail.returncode, 1, proc_code_fail.stderr)
        self.assertIn("R20 VERDICT: FAIL", proc_code_fail.stdout)

        # tasks > 50%, code <= 50% -> FAIL (exit 1)
        proc_tasks_fail = self._run_cli_json(_make_payload(tasks_coop=501, tasks_total=1000, code_coop=5, code_total=10))
        self.assertEqual(proc_tasks_fail.returncode, 1, proc_tasks_fail.stderr)
        self.assertIn("R20 VERDICT: FAIL", proc_tasks_fail.stdout)

    def test_zero_denominator_returns_exit_2(self):
        for payload in (
            _make_payload(tasks_coop=0, tasks_total=0),
            _make_payload(code_coop=0, code_total=0),
        ):
            proc = self._run_cli_json(payload)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("ERROR:", proc.stderr)

    def test_numerator_exceeds_denominator_returns_exit_2(self):
        for payload in (
            _make_payload(tasks_coop=11, tasks_total=10),
            _make_payload(code_coop=101, code_total=100),
        ):
            proc = self._run_cli_json(payload)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("ERROR:", proc.stderr)

    def test_negative_values_return_exit_2(self):
        for payload in (
            _make_payload(tasks_coop=-1, tasks_total=10),
            _make_payload(tasks_coop=1, tasks_total=-10),
            _make_payload(code_coop=-1, code_total=10),
            _make_payload(code_coop=1, code_total=-10),
        ):
            proc = self._run_cli_json(payload)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("ERROR:", proc.stderr)

    def test_missing_units_or_window_returns_exit_2(self):
        no_window = _make_payload(window=None)
        proc = self._run_cli_json(no_window)
        self.assertEqual(proc.returncode, 2)

        blank_window = _make_payload(window="   ")
        self.assertEqual(self._run_cli_json(blank_window).returncode, 2)

        no_tasks_units = _make_payload()
        del no_tasks_units["tasks"]["units"]
        self.assertEqual(self._run_cli_json(no_tasks_units).returncode, 2)

        blank_code_units = _make_payload(code_units="")
        self.assertEqual(self._run_cli_json(blank_code_units).returncode, 2)

    def test_section_level_windows_allowed_without_top_level_window(self):
        payload = _make_payload(window=None)
        payload["tasks"]["window"] = "M2 tasks"
        payload["code"]["window"] = "M2 code"
        proc = self._run_cli_json(payload)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_rejects_broken_json_bool_nan_inf_and_non_numeric(self):
        bad_raw_inputs = [
            "{not valid json",
            '{"window":"w","tasks":{"units":"t","coop":true,"total":2},"code":{"units":"c","coop":1,"total":2}}',
            '{"window":"w","tasks":{"units":"t","coop":1,"total":false},"code":{"units":"c","coop":1,"total":2}}',
            '{"window":"w","tasks":{"units":"t","coop":NaN,"total":2},"code":{"units":"c","coop":1,"total":2}}',
            '{"window":"w","tasks":{"units":"t","coop":1,"total":Infinity},"code":{"units":"c","coop":1,"total":2}}',
            '{"window":"w","tasks":{"units":"t","coop":"1","total":2},"code":{"units":"c","coop":1,"total":2}}',
            '{"window":"w","window":"w2","tasks":{"units":"t","coop":1,"total":2},"code":{"units":"c","coop":1,"total":2}}',
        ]
        for raw in bad_raw_inputs:
            with self.subTest(raw=raw):
                proc = self._run_cli_text(raw)
                self.assertEqual(proc.returncode, 2)

        with self.assertRaises(coop_cost.InputError):
            coop_cost.evaluate_report(_make_payload(tasks_coop=float("nan"), tasks_total=10))
        with self.assertRaises(coop_cost.InputError):
            coop_cost.evaluate_report(_make_payload(code_coop=1, code_total=float("inf")))


if __name__ == "__main__":
    unittest.main()
