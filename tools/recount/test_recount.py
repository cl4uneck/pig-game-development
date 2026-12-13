import unittest

from recount import validate_report


class RecountTests(unittest.TestCase):
    def setUp(self):
        def run(seed, samples, elapsed, p50, p95, rate):
            return {
                "seed": seed, "repeat_index": 1, "ticks": len(samples),
                "outcome": "completed", "route": [], "errors": [],
                "state_hashes": [{"tick": len(samples), "hash": "0123456789abcdef"}],
                "tick_clock_ticks": samples,
                "elapsed_clock_ticks": elapsed,
                "performance": self.performance(p50, p95, rate),
            }

        self.report = {
            "schema_version": 1,
            "run": {
                "mode": "bench", "contentVersion": "a" * 64, "gameVersion": "test",
                "seeds": [1, 2], "jobs": 2, "repeat": 1, "tick_hz": 30,
                "pig_count": 100, "clock_frequency_hz": 1000,
                "runs": [run(1, [1] * 19 + [9], 40, 1, 1, 500), run(2, [10], 20, 10, 10, 50)],
                "performance": self.performance(1, 9, 350),
            },
            "network": {"port": 0, "lobby_key": None, "metrics": None},
        }

    @staticmethod
    def performance(p50, p95, rate):
        return {"p50_ms": p50, "p95_ms": p95, "ticks_per_sec": rate, "realtime_factor": rate / 30}

    def test_pools_nearest_rank_samples_and_uses_elapsed_run_time(self):
        self.assertEqual(validate_report(self.report), self.performance(1, 9, 350))

    def test_rejects_tampered_metrics(self):
        for field in ("p50_ms", "p95_ms", "ticks_per_sec", "realtime_factor"):
            with self.subTest(field=field):
                metrics = self.report["run"]["performance"]
                original = metrics[field]
                metrics[field] *= 2
                with self.assertRaisesRegex(ValueError, field):
                    validate_report(self.report)
                metrics[field] = original

    def test_rejects_schema_violation(self):
        self.report["network"]["port"] = 65536
        with self.assertRaisesRegex(ValueError, "/network/port"):
            validate_report(self.report)

    def test_rejects_missing_run_and_missing_tick_sample(self):
        runs = self.report["run"]["runs"]
        second_run = runs.pop()
        with self.assertRaisesRegex(ValueError, "run count"):
            validate_report(self.report)
        runs.append(second_run)
        runs[0]["tick_clock_ticks"].pop()
        with self.assertRaisesRegex(ValueError, "sample count"):
            validate_report(self.report)

    def test_rejects_elapsed_shorter_than_its_samples(self):
        self.report["run"]["runs"][0]["elapsed_clock_ticks"] = 27
        with self.assertRaisesRegex(ValueError, "shorter"):
            validate_report(self.report)

    def test_accepts_network_failure_before_first_tick(self):
        batch = self.report["run"]
        batch["mode"] = "game"
        batch["seeds"] = [1]
        batch["runs"] = batch["runs"][:1]
        batch["runs"][0].update(ticks=0, tick_clock_ticks=[], elapsed_clock_ticks=0,
                                performance=None, state_hashes=[], outcome="connect_failed")
        batch["performance"] = None
        self.assertIsNone(validate_report(self.report))
