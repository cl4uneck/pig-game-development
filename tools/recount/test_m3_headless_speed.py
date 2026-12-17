"""Unit and CLI tests for tools/recount/m3_headless_speed.py (stdlib only)."""

from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import m3_headless_speed as m3  # noqa: E402


SCRIPT_PATH = Path(__file__).resolve().parent / "m3_headless_speed.py"


def _make_record(
    seed: int,
    *,
    load_s: float | str = 0.05,
    gen_s: float | str = 0.10,
    sim_s: float | str = 0.75,
    simulated_s: float | str = 4.5,
) -> dict[str, object]:
    return {
        "seed": seed,
        "load_s": load_s,
        "gen_s": gen_s,
        "sim_s": sim_s,
        "simulated_s": simulated_s,
    }


def _make_json_records(records: list[dict[str, object]]) -> str:
    return json.dumps(records)


class M3HeadlessSpeedUnitTests(unittest.TestCase):
    def test_pass_200_of_200_exact_boundary_5x(self) -> None:
        raw_json = _make_json_records([_make_record(seed) for seed in range(200)])
        payload = m3.parse_json_text(raw_json)
        report = m3.evaluate_headless_speed(payload)

        self.assertTrue(report["passed"])
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["expected_seed_count"], 200)
        self.assertEqual(report["observed_record_count"], 200)
        self.assertEqual(report["unique_seed_count"], 200)
        self.assertEqual(report["totals"]["load_s"], 10.0)
        self.assertEqual(report["totals"]["gen_s"], 20.0)
        self.assertEqual(report["totals"]["sim_s"], 150.0)
        self.assertEqual(report["totals"]["wall_s"], 180.0)
        self.assertEqual(report["totals"]["simulated_s"], 900.0)
        self.assertEqual(report["totals"]["speedup"], 5.0)
        self.assertEqual(report["totals"]["speedup_exact"], "5/1")
        self.assertEqual(report["failing_seeds"], [])
        self.assertEqual(report["failure_reasons"], [])

    def test_fail_just_below_5x_without_rounding(self) -> None:
        records = [_make_record(seed) for seed in range(200)]
        records[199] = _make_record(199, sim_s=0.750000000001)
        payload = m3.parse_json_text(_make_json_records(records))
        report = m3.evaluate_headless_speed(payload)

        self.assertFalse(report["passed"])
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(len(report["failing_seeds"]), 1)
        self.assertEqual(report["failing_seeds"][0]["seed"], 199)
        self.assertIn("aggregate_speedup_below_threshold", report["failure_reasons"])
        self.assertIn("per_seed_speedup_below_threshold:1", report["failure_reasons"])

    def test_fail_single_seed_199_exceeds_budget_while_aggregate_above_5x(self) -> None:
        records = [_make_record(seed, sim_s=0.65) for seed in range(199)]
        records.append(_make_record(199, sim_s=1.85))
        payload = m3.parse_json_text(_make_json_records(records))
        report = m3.evaluate_headless_speed(payload)

        self.assertFalse(report["passed"])
        self.assertEqual(report["status"], "FAIL")
        self.assertAlmostEqual(report["totals"]["sim_s"], 131.2, places=12)
        self.assertAlmostEqual(report["totals"]["wall_s"], 161.2, places=12)
        self.assertGreater(report["totals"]["speedup"], 5.0)
        self.assertEqual(len(report["failing_seeds"]), 1)
        self.assertEqual(report["failing_seeds"][0]["seed"], 199)
        self.assertEqual(report["failing_seeds"][0]["speedup_exact"], "9/4")
        self.assertEqual(report["failure_reasons"], ["per_seed_speedup_below_threshold:1"])

    def test_fail_missing_seed_137(self) -> None:
        records = [_make_record(seed) for seed in range(200) if seed != 137]
        payload = m3.parse_json_text(_make_json_records(records))
        report = m3.evaluate_headless_speed(payload)

        self.assertFalse(report["passed"])
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["observed_record_count"], 199)
        self.assertEqual(report["seed_coverage"]["missing_seeds"], [137])
        self.assertEqual(report["seed_coverage"]["duplicate_seeds"], {})
        self.assertEqual(report["failure_reasons"], ["missing_seeds:1"])

    def test_fail_duplicate_seed_198_with_count_200(self) -> None:
        records = [_make_record(seed) for seed in range(199)]
        records.append(_make_record(198))
        payload = m3.parse_json_text(_make_json_records(records))
        report = m3.evaluate_headless_speed(payload)

        self.assertFalse(report["passed"])
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["observed_record_count"], 200)
        self.assertEqual(report["unique_seed_count"], 199)
        self.assertEqual(report["seed_coverage"]["missing_seeds"], [199])
        self.assertEqual(report["seed_coverage"]["duplicate_seeds"], {"198": 2})
        self.assertEqual(report["failure_reasons"], ["missing_seeds:1", "duplicate_seeds:1"])

    def test_fail_unexpected_seed(self) -> None:
        records = [_make_record(seed) for seed in range(200)]
        records.append(_make_record(200))
        report = m3.evaluate_headless_speed({"records": records})

        self.assertFalse(report["passed"])
        self.assertEqual(report["seed_coverage"]["unexpected_seeds"], [200])
        self.assertEqual(report["failure_reasons"], ["unexpected_seeds:1"])

    def test_rejects_duplicate_json_keys(self) -> None:
        bad_json = '[{"seed": 0, "seed": 1, "load_s": 0.05, "gen_s": 0.1, "sim_s": 0.75, "simulated_s": 4.5}]'
        with self.assertRaisesRegex(m3.InputValidationError, "duplicate JSON key"):
            m3.parse_json_text(bad_json)

    def test_rejects_nan_and_infinity(self) -> None:
        for constant in ("NaN", "Infinity", "-Infinity"):
            bad_json = f'[{{"seed": 0, "load_s": {constant}, "gen_s": 0.1, "sim_s": 0.75, "simulated_s": 4.5}}]'
            with self.subTest(constant=constant):
                with self.assertRaisesRegex(m3.InputValidationError, "non-finite"):
                    m3.parse_json_text(bad_json)

    def test_rejects_bool_as_int_or_number(self) -> None:
        with self.assertRaisesRegex(m3.InputValidationError, "integer"):
            m3.evaluate_headless_speed(
                [_make_record(True)],  # type: ignore[arg-type]
                expected_seeds=[1],
            )
        with self.assertRaisesRegex(m3.InputValidationError, "bool"):
            m3.evaluate_headless_speed(
                [_make_record(0, load_s=False)],  # type: ignore[arg-type]
                expected_seeds=[0],
            )

    def test_rejects_negative_zero_and_inconsistent_durations(self) -> None:
        with self.assertRaisesRegex(m3.InputValidationError, "non-negative"):
            m3.evaluate_headless_speed([_make_record(0, sim_s=-0.1)], expected_seeds=[0])
        with self.assertRaisesRegex(m3.InputValidationError, "positive"):
            m3.evaluate_headless_speed(
                [_make_record(0, load_s=0, gen_s=0, sim_s=0)],
                expected_seeds=[0],
            )
        with self.assertRaisesRegex(m3.InputValidationError, "positive"):
            m3.evaluate_headless_speed(
                [_make_record(0, simulated_s=0)],
                expected_seeds=[0],
            )
        rec = _make_record(0)
        rec["wall_s"] = 1.0
        with self.assertRaisesRegex(m3.InputValidationError, "wall_s"):
            m3.evaluate_headless_speed([rec], expected_seeds=[0])

    def test_max_wall_s_threshold(self) -> None:
        records = [_make_record(seed, sim_s=0.75, simulated_s=5.0) for seed in range(200)]
        report = m3.evaluate_headless_speed(
            records,
            max_wall_s=Fraction(179, 1),
        )
        self.assertFalse(report["passed"])
        self.assertEqual(report["failure_reasons"], ["total_wall_s_above_max"])


class M3HeadlessSpeedCliTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_cli_exit_0_and_deterministic_output(self) -> None:
        forward = [_make_record(seed) for seed in range(200)]
        reversed_records = list(reversed(forward))
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "pass_forward.json"
            p2 = Path(tmp) / "pass_reversed.json"
            p1.write_text(json.dumps(forward), encoding="utf-8")
            p2.write_text(json.dumps(reversed_records), encoding="utf-8")

            r1 = self._run_cli(str(p1))
            r2 = self._run_cli(str(p2))

            self.assertEqual(r1.returncode, 0, msg=r1.stderr)
            self.assertEqual(r2.returncode, 0, msg=r2.stderr)
            self.assertEqual(r1.stdout, r2.stdout)
            parsed = json.loads(r1.stdout)
            self.assertEqual(parsed["status"], "PASS")
            self.assertEqual(parsed["totals"]["wall_s"], 180.0)

    def test_cli_exit_1_on_criterion_failure(self) -> None:
        records = [_make_record(seed, sim_s=0.65) for seed in range(199)]
        records.append(_make_record(199, sim_s=1.85))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "fail_seed_199.json"
            p.write_text(json.dumps(records), encoding="utf-8")

            res = self._run_cli(str(p))
            self.assertEqual(res.returncode, 1, msg=res.stderr)
            parsed = json.loads(res.stdout)
            self.assertEqual(parsed["status"], "FAIL")
            self.assertEqual(parsed["failing_seeds"][0]["seed"], 199)

    def test_cli_exit_2_on_invalid_input_and_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text('{"records": [{"seed": true, "load_s": 0.05, "gen_s": 0.1, "sim_s": 0.75, "simulated_s": 4.5}]}', encoding="utf-8")
            r_bad = self._run_cli(str(bad))
            self.assertEqual(r_bad.returncode, 2)
            self.assertEqual(r_bad.stdout, "")
            self.assertIn("ERROR", r_bad.stderr)

            missing = Path(tmp) / "does_not_exist.json"
            r_missing = self._run_cli(str(missing))
            self.assertEqual(r_missing.returncode, 2)
            self.assertIn("ERROR", r_missing.stderr)


if __name__ == "__main__":
    unittest.main()
