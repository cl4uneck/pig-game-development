import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m3_saves import recount


HASH = "0123456789abcdef"
SCRIPT = Path(__file__).with_name("m3_saves.py").resolve()


def passing_summary():
    seeds = list(range(1000, 1200))
    return {
        "schema_version": 1,
        "expected_seeds": seeds,
        "round_trips": [
            {"body_type": body_type, "seed": seed, "before_hash": HASH, "after_hash": HASH}
            for body_type in ("large", "small")
            for seed in seeds
        ],
        "expected_migrations": [
            {"fixture": "run-v0", "from_version": 0},
            {"fixture": "host-v1", "from_version": 1},
        ],
        "migrations": [
            {"fixture": "run-v0", "from_version": 0, "to_version": 1, "succeeded": True},
            {"fixture": "host-v1", "from_version": 1, "to_version": 2, "succeeded": True},
        ],
        "expected_corrupt_saves": ["truncated", "bad-checksum", "content-version"],
        "corrupt_saves": [
            {"fixture": "truncated", "outcome": "handled_error"},
            {"fixture": "bad-checksum", "outcome": "handled_error"},
            {"fixture": "content-version", "outcome": "handled_recovery"},
        ],
    }


class RecountTests(unittest.TestCase):
    def setUp(self):
        self.summary = passing_summary()

    def test_full_pass(self):
        result = recount(self.summary)
        self.assertEqual(result["verdict"], "PASS")
        for body_type in ("large", "small"):
            group = result["round_trips"][body_type]
            self.assertEqual((group["passed"], group["expected"]), (200, 200))
        self.assertEqual(result["migrations"]["passed"], 2)
        self.assertEqual(result["corrupt_saves"]["passed"], 3)
        self.assertEqual(result["corrupt_saves"]["crashes"], 0)

    def test_one_hash_mismatch_fails_its_body_type(self):
        self.summary["round_trips"][-1]["after_hash"] = "f" * 16
        result = recount(self.summary)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["round_trips"]["large"]["passed"], 200)
        small = result["round_trips"]["small"]
        self.assertEqual(small["passed"], 199)
        self.assertEqual(small["failed"], [1199])

    def test_missing_hashes_never_match(self):
        row = self.summary["round_trips"][0]
        row.update(before_hash=None, after_hash=None)
        self.assertEqual(recount(self.summary)["round_trips"]["large"]["failed"], [1000])

    def test_duplicate_run_does_not_replace_missing_seed(self):
        self.summary["round_trips"][0]["seed"] = 1001
        result = recount(self.summary)
        self.assertEqual(result["verdict"], "FAIL")
        large = result["round_trips"]["large"]
        self.assertEqual(large["missing"], [1000])
        self.assertEqual(large["duplicates"], [1001])
        self.assertEqual(large["passed"], 198)

    def test_unexpected_seed_fails_even_with_full_coverage(self):
        extra = {**self.summary["round_trips"][0], "seed": 1200}
        self.summary["round_trips"].append(extra)
        result = recount(self.summary)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["round_trips"]["large"]["unexpected"], [1200])

    def test_missing_body_type_fails(self):
        self.summary["round_trips"] = self.summary["round_trips"][:200]
        result = recount(self.summary)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(len(result["round_trips"]["small"]["missing"]), 200)

    def test_migration_requires_success_and_exact_version_step(self):
        for changes in (
            {"from_version": 1, "to_version": 2},
            {"to_version": 0},
            {"to_version": 2},
            {"to_version": None},
            {"succeeded": False},
        ):
            with self.subTest(changes=changes):
                self.summary["migrations"][0] = {**passing_summary()["migrations"][0], **changes}
                self.assertEqual(recount(self.summary)["migrations"]["failed"], ["run-v0"])
                self.assertEqual(recount(self.summary)["verdict"], "FAIL")

    def test_incomplete_migrations(self):
        self.summary["migrations"].pop()
        result = recount(self.summary)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["migrations"]["missing"], ["host-v1"])

    def test_duplicate_fixture_outcomes_are_ambiguous(self):
        for section in ("migrations", "corrupt_saves"):
            with self.subTest(section=section):
                summary = passing_summary()
                first = summary[section][0]
                summary[section].append(first.copy())
                result = recount(summary)
                self.assertEqual(result["verdict"], "FAIL")
                self.assertEqual(result[section]["duplicates"], [first["fixture"]])

    def test_empty_fixture_manifests_fail(self):
        for section in ("migrations", "corrupt_saves"):
            with self.subTest(section=section):
                summary = passing_summary()
                summary[f"expected_{section}"] = summary[section] = []
                result = recount(summary)
                self.assertEqual(result["verdict"], "FAIL")
                self.assertEqual(result[section]["expected"], 0)

    def test_missing_corrupt_save_fails(self):
        self.summary["corrupt_saves"].pop(0)
        result = recount(self.summary)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["corrupt_saves"]["missing"], ["truncated"])

    def test_bad_corrupt_save_outcomes_fail(self):
        for outcome, crashes in (("crash", 1), ("timeout", 1), ("unexpected_load", 0)):
            with self.subTest(outcome=outcome):
                self.summary["corrupt_saves"][0]["outcome"] = outcome
                result = recount(self.summary)
                self.assertEqual(result["verdict"], "FAIL")
                self.assertEqual(result["corrupt_saves"]["failed"], ["truncated"])
                self.assertEqual(result["corrupt_saves"]["crashes"], crashes)

    def test_rejects_malformed_hashes(self):
        for value in ("", "0x12", "12ab\n", "AB", "é", "g", "0" * 65, 123):
            with self.subTest(value=value):
                self.summary["round_trips"][0]["before_hash"] = value
                with self.assertRaisesRegex(ValueError, "/round_trips/0/before_hash"):
                    recount(self.summary)

    def test_rejects_wrong_scalar_types_and_values(self):
        for section, field, value in (
            ("round_trips", "seed", True),
            ("round_trips", "seed", 1000.0),
            ("round_trips", "seed", -1),
            ("round_trips", "seed", 2**64),
            ("round_trips", "body_type", "medium"),
            ("expected_migrations", "from_version", False),
            ("migrations", "to_version", True),
            ("migrations", "succeeded", 1),
            ("corrupt_saves", "fixture", " "),
            ("corrupt_saves", "outcome", {}),
        ):
            with self.subTest(section=section, field=field, value=value):
                summary = passing_summary()
                summary[section][0][field] = value
                with self.assertRaisesRegex(ValueError, f"/{section}/0/{field}"):
                    recount(summary)

    def test_rejects_invalid_manifest_and_document_structure(self):
        for field, value in (
            ("schema_version", True),
            ("schema_version", 2),
            ("expected_seeds", list(range(199))),
            ("expected_seeds", [False, *range(1, 200)]),
            ("expected_seeds", [0, *range(199)]),
            ("expected_migrations", [{"fixture": "run-v0", "from_version": 0}] * 2),
            ("expected_corrupt_saves", ["truncated", "truncated"]),
            ("round_trips", {}),
            ("migrations", [{}]),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaisesRegex(ValueError, f"/{field}"):
                    recount({**self.summary, field: value})
        for document in ([], {}, {**self.summary, "verdict": "PASS"}):
            with self.assertRaises(ValueError):
                recount(document)


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "summary.json"

    def run_cli(self, content=None):
        if content is not None:
            self.path.write_bytes(content)
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.path)],
            capture_output=True, encoding="utf-8", check=False,
        )

    def test_pass_and_failure_emit_deterministic_json(self):
        summary = passing_summary()
        passed = self.run_cli(json.dumps(summary).encode())
        self.assertEqual((passed.returncode, passed.stderr), (0, ""))
        self.assertEqual(json.loads(passed.stdout)["verdict"], "PASS")

        summary["round_trips"][0]["after_hash"] = "f" * 16
        failed = self.run_cli(json.dumps(summary).encode())
        self.assertEqual((failed.returncode, failed.stderr), (1, ""))
        self.assertEqual(json.loads(failed.stdout)["verdict"], "FAIL")
        for value in summary.values():
            if isinstance(value, list):
                value.reverse()
        reordered = self.run_cli(json.dumps(summary, sort_keys=True).encode())
        self.assertEqual((reordered.returncode, reordered.stdout), (1, failed.stdout))

    def test_invalid_input_uses_exit_two_and_stderr(self):
        for content, diagnostic in (
            (None, "Invalid M3 save summary"),
            (b"\xff", "utf-8"),
            (b'{"schema_version":', "Expecting value"),
            (b"[]", "expected an object"),
            (b'{"schema_version": NaN}', "invalid constant"),
            (b'{"schema_version": 1, "schema_version": 1}', "duplicate key"),
            (b'{"migrations": [{"succeeded": false, "succeeded": true}]}', "duplicate key"),
        ):
            with self.subTest(content=content):
                invalid = self.run_cli(content)
                self.assertEqual((invalid.returncode, invalid.stdout), (2, ""))
                self.assertIn(diagnostic, invalid.stderr)
                self.assertNotIn("Traceback", invalid.stderr)


if __name__ == "__main__":
    unittest.main()
