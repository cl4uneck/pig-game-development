from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

try:
    from tools.recount.m2_herd import evaluate_report, format_json, loads_json_strict, main
except ImportError:
    from m2_herd import evaluate_report, format_json, loads_json_strict, main


def _make_run(
    *,
    run_id: str = "run-1",
    scenario: str = "normal_movement",
    seed: int = 1,
    active_pigs: int = 100,
    sim_samples: list | None = None,
    frame_samples: list | None = None,
    stuck_intervals: list | None = None,
    warmup_end_ms: int = 0,
    phases: list | None = None,
    dropped_samples: int = 0,
    telemetry_complete: bool = True,
) -> dict:
    if phases is None:
        phases = [
            {
                "name": "warmup",
                "is_warmup": True,
                "sim_core_samples": [99.9, 88.8],
                "frame_samples": [99.9, 88.8],
            },
            {
                "name": "steady",
                "sim_core_samples": [0.5] * 19 + [1.0] if sim_samples is None else sim_samples,
                "frame_samples": [8.0] * 19 + [16.7] if frame_samples is None else frame_samples,
            },
        ]
    run: dict = {
        "run_id": run_id,
        "scenario": scenario,
        "seed": seed,
        "active_pigs": active_pigs,
        "warmup_end_ms": warmup_end_ms,
        "dropped_samples": dropped_samples,
        "telemetry_complete": telemetry_complete,
        "phases": phases,
        "stuck_intervals": [] if stuck_intervals is None else stuck_intervals,
    }
    return run


def _make_report(
    *,
    profile: str = "reference_pc",
    confirmed: bool = True,
    runs: list | None = None,
) -> dict:
    return {
        "schema_version": 1,
        "machine": {"profile": profile, "confirmed": confirmed},
        "runs": [_make_run()] if runs is None else runs,
    }


class M2HerdRecountTests(unittest.TestCase):
    def test_flat_samples_keep_both_independent_streams_and_cli_verdict(self):
        for frames in ([{"duration_ms": 10, "phase": "steady"}], [10, 11, 12]):
            run = _make_run()
            del run["phases"]
            run["sim_core_samples"] = [1, 5, 5]
            run["frame_samples"] = frames
            report = _make_report(runs=[run])
            with tempfile.TemporaryDirectory() as tmpdir:
                path = Path(tmpdir) / "report.json"
                path.write_text(json.dumps(report), encoding="utf-8")
                output = io.StringIO()
                with redirect_stdout(output):
                    code = main([str(path)])
                result = json.loads(output.getvalue())
            self.assertEqual((code, result["verdict"]), (1, "FAIL"))
            phase = result["runs"][0]["phases"][0]
            for metric, count, value in (("sim_core", 3, 5), ("frame", len(frames), 10 if len(frames) == 1 else 12)):
                self.assertEqual(tuple(phase[metric][key] for key in ("count", "p95_ms", "p99_ms", "max_ms")),
                                 (count, value, value, value))

    def test_flat_phase_boundaries_warmup_and_unassigned(self):
        run = _make_run(phases=[
            {"name": "warmup", "start_ms": 0, "end_ms": 10},
            {"name": "steady", "start_ms": 10, "end_ms": 20},
        ])
        run["sim_core_samples"] = [{"timestamp_ms": 9, "duration_ms": 9}, {"timestamp_ms": 10, "duration_ms": 1}]
        run["frame_samples"] = [{"timestamp_ms": 9, "duration_ms": 99}, {"timestamp_ms": 19, "duration_ms": 10}]
        result = evaluate_report(_make_report(runs=[run]))
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["runs"][0]["warmup_excluded"]["sim_core_samples"], 1)
        self.assertEqual(result["runs"][0]["warmup_excluded"]["frame_samples"], 1)
        run["sim_core_samples"].append({"timestamp_ms": 20, "duration_ms": 5})
        with self.assertRaisesRegex(ValueError, "cannot be assigned"):
            evaluate_report(_make_report(runs=[run]))

    def test_pass_reference_pc_exact_boundaries_and_warmup_excluded(self):
        # 20 samples: ceil(0.95 * 20) = 19th element -> 2.0 ms; 20th (p99/max) -> 5.0 ms (diagnostic spike)
        report = _make_report(
            profile="reference_pc",
            runs=[
                _make_run(
                    sim_samples=[1.0] * 18 + [2.0, 5.0],
                    frame_samples=[10.0] * 18 + [16.7, 25.0],
                    stuck_intervals=[
                        {"pig_id": 1, "duration_s": 10.0, "active_reachable_goal": True},
                        {"pig_id": 2, "duration_s": 42.0, "excluded_pause": True},
                        {"pig_id": 3, "duration_s": 30.0, "active_reachable_goal": False},
                    ],
                )
            ],
        )
        result = evaluate_report(report)
        self.assertEqual(result["verdict"], "PASS")
        self.assertFalse(result["machine"]["preliminary_mac"])
        run_res = result["runs"][0]
        self.assertEqual(run_res["warmup_excluded"]["phases"], ["warmup"])
        self.assertEqual(run_res["warmup_excluded"]["sim_core_samples"], 2)
        self.assertEqual(run_res["warmup_excluded"]["frame_samples"], 2)
        phase = run_res["phases"][0]
        self.assertEqual(phase["phase"], "steady")
        self.assertEqual(phase["sim_core"]["p95_ms"], 2)
        self.assertEqual(phase["sim_core"]["p99_ms"], 5)
        self.assertEqual(phase["sim_core"]["max_ms"], 5)
        self.assertEqual(phase["sim_core"]["over_budget_count"], 1)
        self.assertEqual(phase["frame"]["p95_ms"], 16.7)
        self.assertEqual(phase["frame"]["p99_ms"], 25)
        self.assertEqual(run_res["stuck"]["verdict"], "PASS")
        self.assertEqual(run_res["stuck"]["excluded_pauses"], 1)
        self.assertEqual(run_res["stuck"]["inactive_goal_intervals"], 1)
        self.assertEqual(run_res["stuck"]["max_active_duration_s"], 10)

    def test_mac_1_0_pass_vs_1_01_fail_and_reference_pc_2_0_pass(self):
        # 1.0 ms on Mac -> PASS (preliminary_mac=True)
        mac_pass = evaluate_report(_make_report(profile="mac", runs=[_make_run(sim_samples=[1.0] * 20)]))
        self.assertEqual(mac_pass["verdict"], "PASS")
        self.assertTrue(mac_pass["machine"]["preliminary_mac"])
        self.assertEqual(mac_pass["machine"]["sim_core_threshold_ms"], 1)

        # 1.01 ms on Mac -> FAIL (even though <= 2.0 ms for reference PC)
        mac_fail = evaluate_report(_make_report(profile="mac", runs=[_make_run(sim_samples=[1.01] * 20)]))
        self.assertEqual(mac_fail["verdict"], "FAIL")

        # 1.01 ms on reference PC -> PASS
        pc_pass = evaluate_report(_make_report(profile="reference_pc", runs=[_make_run(sim_samples=[1.01] * 20)]))
        self.assertEqual(pc_pass["verdict"], "PASS")

    def test_frame_16_71_fail_without_rounding(self):
        report = _make_report(runs=[_make_run(frame_samples=[16.0] * 18 + [16.71, 18.0])])
        result = evaluate_report(report)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["runs"][0]["phases"][0]["frame"]["verdict"], "FAIL")

    def test_stuck_10_01_fail_vs_10_0_pass(self):
        fail_res = evaluate_report(
            _make_report(runs=[_make_run(stuck_intervals=[{"pig_id": "p7", "duration_s": 10.01}])])
        )
        self.assertEqual(fail_res["verdict"], "FAIL")
        self.assertEqual(fail_res["runs"][0]["stuck"]["violations"][0]["pig_id"], "p7")

        pass_res = evaluate_report(
            _make_report(runs=[_make_run(stuck_intervals=[{"pig_id": "p7", "start_ms": 1000, "end_ms": 11000}])])
        )
        self.assertEqual(pass_res["verdict"], "PASS")

    def test_separates_phases_and_runs_and_excludes_warmup_by_timestamp(self):
        run = {
            "run_id": "stress-1",
            "active_pigs": 100,
            "warmup_end_ms": 60000,
            "phases": [
                {"name": "stress", "start_ms": 60000, "end_ms": 70000},
                {"name": "recovery", "start_ms": 70000, "end_ms": 130000},
            ],
            "sim_core_samples": [
                {"timestamp_ms": 10000, "duration_ms": 9.9},  # warmup -> excluded
                {"timestamp_ms": 60000, "duration_ms": 1.5},
                {"timestamp_ms": 65000, "duration_ms": 2.5},  # stress p95 > 2.0 -> FAIL
                {"timestamp_ms": 70000, "duration_ms": 0.8},
                {"timestamp_ms": 80000, "duration_ms": 0.9},
            ],
            "frame_samples": [
                {"timestamp_ms": 10000, "duration_ms": 50.0},  # warmup -> excluded
                {"timestamp_ms": 60000, "duration_ms": 12.0},
                {"timestamp_ms": 70000, "duration_ms": 12.0},
            ],
            "stuck_intervals": [],
        }
        result = evaluate_report(_make_report(runs=[run]))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["runs"][0]["warmup_excluded"]["sim_core_samples"], 1)
        self.assertEqual(result["runs"][0]["warmup_excluded"]["frame_samples"], 1)
        phases = {p["phase"]: p for p in result["runs"][0]["phases"]}
        self.assertEqual(phases["stress"]["sim_core"]["verdict"], "FAIL")
        self.assertEqual(phases["recovery"]["sim_core"]["verdict"], "PASS")

    def test_unconfirmed_on_dropped_samples_incomplete_telemetry_or_unknown_machine(self):
        dropped = evaluate_report(_make_report(runs=[_make_run(dropped_samples=1)]))
        self.assertEqual(dropped["verdict"], "UNCONFIRMED")

        low_pigs = evaluate_report(_make_report(runs=[_make_run(active_pigs=99)]))
        self.assertEqual(low_pigs["verdict"], "UNCONFIRMED")

        unknown_machine = evaluate_report(_make_report(profile="laptop", confirmed=False))
        self.assertEqual(unknown_machine["verdict"], "UNCONFIRMED")

        ambiguous_stuck = evaluate_report(
            _make_report(runs=[_make_run(stuck_intervals=[{"duration_s": 5.0, "active_reachable_goal": "ambiguous"}])])
        )
        self.assertEqual(ambiguous_stuck["verdict"], "UNCONFIRMED")

        no_frame = evaluate_report(_make_report(runs=[_make_run(frame_samples=[])]))
        self.assertEqual(no_frame["verdict"], "UNCONFIRMED")

    def test_rejects_duplicate_json_keys_non_finite_and_bool_as_number(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            loads_json_strict('{"a": 1, "a": 2}')

        with self.assertRaisesRegex(ValueError, "non-finite"):
            loads_json_strict('{"a": NaN}')

        with self.assertRaisesRegex(ValueError, "expected integer"):
            evaluate_report(_make_report(runs=[_make_run(active_pigs=True)]))

        with self.assertRaisesRegex(ValueError, "boolean is not a number"):
            evaluate_report(_make_report(runs=[_make_run(sim_samples=[True])]))

    def test_rejects_non_monotonic_timestamps(self):
        run = _make_run(
            phases=[
                {
                    "name": "steady",
                    "sim_core_samples": [
                        {"timestamp_ms": 200, "duration_ms": 1.0},
                        {"timestamp_ms": 100, "duration_ms": 1.0},
                    ],
                    "frame_samples": [10.0],
                }
            ]
        )
        with self.assertRaisesRegex(ValueError, "monotonic"):
            evaluate_report(_make_report(runs=[run]))

    def test_deterministic_json_output_and_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            pass_file = tmp / "pass.json"
            fail_file = tmp / "fail.json"
            unconfirmed_file = tmp / "unconfirmed.json"
            dup_file = tmp / "dup.json"

            pass_file.write_text(json.dumps(_make_report()), encoding="utf-8")
            fail_file.write_text(
                json.dumps(_make_report(runs=[_make_run(frame_samples=[16.71] * 20)])),
                encoding="utf-8",
            )
            unconfirmed_file.write_text(
                json.dumps(_make_report(runs=[_make_run(dropped_samples=2)])),
                encoding="utf-8",
            )
            dup_file.write_text('{"schema_version": 1, "schema_version": 1}', encoding="utf-8")

            out1 = format_json(evaluate_report(_make_report()))
            out2 = format_json(evaluate_report(_make_report()))
            self.assertEqual(out1, out2)

            buf_out = io.StringIO()
            buf_err = io.StringIO()
            with redirect_stdout(buf_out), redirect_stderr(buf_err):
                self.assertEqual(main([str(pass_file)]), 0)
                self.assertEqual(main([str(fail_file)]), 1)
                self.assertEqual(main([str(unconfirmed_file)]), 1)
                self.assertEqual(main([str(dup_file)]), 2)
                self.assertEqual(main([str(tmp / "missing.json")]), 2)

            # Verify standalone CLI works under python -S (stdlib only, no site-packages)
            proc = subprocess.run(
                [sys.executable, "-S", str(Path(__file__).resolve().with_name("m2_herd.py")), str(pass_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0)
            parsed = json.loads(proc.stdout)
            self.assertEqual(parsed["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main()
