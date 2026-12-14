import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.check_shard_coverage import MAX_SEED, compare_coverage, read_seeds


SCRIPT = Path(__file__).with_name("check_shard_coverage.py").resolve()
FULL_SHARDS = ([10, 10, 11, 11, 12, 12], [13, 13, 14, 14], [15, 15, 16, 16])


class ShardCoverageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def write_shards(self, *shards):
        paths = []
        for index, seeds in enumerate(shards):
            path = self.directory / f"shard {index}.json"
            report = {
                "schema_version": 1,
                "run": {"seeds": [99], "repeat": 99, "runs": [{"seed": seed} for seed in seeds]},
            }
            path.write_text(json.dumps(report), encoding="utf-8")
            paths.append(path)
        return paths

    def run_cli(self, *paths, seeds="10..16", repeat="2"):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--seeds", seeds, "--repeat", repeat, *paths],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )

    def test_extracts_raw_runs_preserving_duplicates_and_uint64_bounds(self):
        path, = self.write_shards([MAX_SEED, 0, MAX_SEED])
        self.assertEqual(read_seeds(path), [MAX_SEED, 0, MAX_SEED])

    def test_counts_unexpected_seeds_as_excess_and_sorts_numerically(self):
        report = compare_coverage({100: 2, 10: 3, 9: 2, 2: 1, 11: 1}, 9, 12, 2)
        self.assertFalse(report["ok"])
        self.assertEqual(report["missing"], [{"seed": 11, "count": 1}, {"seed": 12, "count": 2}])
        self.assertEqual(report["excess"], [
            {"seed": 2, "count": 1}, {"seed": 10, "count": 1}, {"seed": 100, "count": 2},
        ])
        self.assertEqual(report["unexpected"], [{"seed": 2, "count": 1}, {"seed": 100, "count": 2}])
        self.assertEqual(report["missing_runs"], 3)
        self.assertEqual(report["excess_runs"], 4)

    def test_cli_accepts_seven_seeds_and_is_independent_of_shard_order(self):
        paths = self.write_shards(*FULL_SHARDS)
        result = self.run_cli(*paths)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, self.run_cli(*reversed(paths)).stdout)
        self.assertEqual(json.loads(result.stdout), {
            "ok": True, "first_seed": 10, "last_seed": 16, "repeat": 2,
            "expected_runs": 14, "observed_runs": 14, "missing_runs": 0, "excess_runs": 0,
            "missing": [], "excess": [], "unexpected": [],
        })

    def test_cli_rejects_boundary_gap_and_duplicates_even_at_equal_total(self):
        first, second, third = FULL_SHARDS
        cases = [
            ("gap", first[:-1], second, 13, [{"seed": 12, "count": 1}], []),
            ("cross-shard duplicate", first, [12] + second, 15, [], [{"seed": 12, "count": 1}]),
            ("within-shard duplicate", first, [13] + second, 15, [], [{"seed": 13, "count": 1}]),
            ("gap and duplicate at equal total", first, [12] + second[1:], 14,
             [{"seed": 13, "count": 1}], [{"seed": 12, "count": 1}]),
        ]
        for name, left, middle, total, missing, excess in cases:
            with self.subTest(name=name):
                paths = self.write_shards(left, middle, third)
                result = self.run_cli(*paths)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, self.run_cli(*reversed(paths)).stdout)
                report = json.loads(result.stdout)
                self.assertEqual(report["observed_runs"], total)
                self.assertEqual(report["missing"], missing)
                self.assertEqual(report["excess"], excess)

    def test_cli_rejects_out_of_range_seeds_with_their_counts(self):
        paths = self.write_shards(*FULL_SHARDS, [17, 9, 17])
        result = self.run_cli(*paths)
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["unexpected"], [{"seed": 9, "count": 1}, {"seed": 17, "count": 2}])
        self.assertEqual(report["excess"], report["unexpected"])

    def test_cli_accepts_inclusive_single_seed_ranges_at_both_uint64_bounds(self):
        for seed in (0, MAX_SEED):
            with self.subTest(seed=seed):
                result = self.run_cli(*self.write_shards([seed]), seeds=f"{seed}..{seed}", repeat="1")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_invalid_json_and_coverage_schema(self):
        path = self.directory / "bad.json"
        cases = [
            ("{", "Expecting"),
            ("[]", "report object"),
            ('{"schema_version":true}', "/schema_version"),
            ('{"schema_version":2}', "/schema_version"),
            ('{"schema_version":1}', "/run:"),
            ('{"schema_version":1,"run":{"runs":{}}}', "/run/runs:"),
            ('{"schema_version":1,"run":{"runs":[]}}', "/run/runs:"),
            ('{"schema_version":1,"run":{"runs":[null]}}', "/run/runs/0:"),
            ('{"schema_version":1,"run":{"runs":[{}]}}', "/run/runs/0/seed:"),
        ]
        for value in ("true", "false", "10.0", '"10"', "null", "-1", str(MAX_SEED + 1)):
            cases.append((
                '{"schema_version":1,"run":{"runs":[{"seed":' + value + '}]}}',
                "/run/runs/0/seed:",
            ))
        cases.extend([
            ('{"schema_version":1,"run":{"runs":[{"seed":10,"seed":11}]}}', "duplicate JSON key"),
            ('{"schema_version":1,"run":{"runs":[{"seed":10,"metric":NaN}]}}', "invalid JSON constant"),
        ])
        for raw, message in cases:
            with self.subTest(raw=raw):
                path.write_text(raw, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, message):
                    read_seeds(path)

    def test_cli_returns_input_error_for_empty_unreadable_or_invalid_reports(self):
        malformed = self.directory / "malformed.json"
        malformed.write_text("{", encoding="utf-8")
        wrong_schema = self.directory / "wrong_schema.json"
        wrong_schema.write_text("{}", encoding="utf-8")
        bad_encoding = self.directory / "bad_encoding.json"
        bad_encoding.write_bytes(b"\xff")
        empty, = self.write_shards([])
        for paths in ((), (self.directory / "missing.json",), (malformed,),
                      (wrong_schema,), (empty,), (bad_encoding,)):
            with self.subTest(paths=paths):
                result = self.run_cli(*paths)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn(paths[0].name if paths else "required", result.stderr)

    def test_cli_returns_usage_error_for_invalid_range_or_repeat(self):
        path, = self.write_shards([10])
        for seeds, repeat in (("16..10", "2"), ("-1..10", "2"), ("10", "2"),
                              (f"10..{MAX_SEED + 1}", "2"), ("10..16", "0"), ("10..16", "true")):
            with self.subTest(seeds=seeds, repeat=repeat):
                result = self.run_cli(path, seeds=seeds, repeat=repeat)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("error:", result.stderr)


if __name__ == "__main__":
    unittest.main()
