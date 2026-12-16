"""Synthetic B10 evidence and CLI tests."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m3_paint_exclusion import recount


CATEGORIES = ("actions", "route_conditions", "capture_consequences")
ZERO_COUNTS = dict.fromkeys(CATEGORIES, 0)


def sample():
    manifest = {
        "B1": list(range(1000)),
        "B2": {"small": list(range(200)), "large": list(range(1, 201))},
    }
    runs = [dict(series="B1", seed=seed) for seed in manifest["B1"]]
    for body_type, seeds in manifest["B2"].items():
        runs.extend(dict(series="B2", body_type=body_type, seed=seed) for seed in seeds)
    for run in runs:
        run.update((category, []) for category in CATEGORIES)
    return {"manifest": manifest, "runs": runs}


def add_evidence(run, category, entry_id, depends_on_paint=True):
    run[category].append({"id": entry_id, "depends_on_paint": depends_on_paint})


class RecountTests(unittest.TestCase):
    def test_complete_zero_counts_with_cosmetic_colour(self):
        data = sample()
        data["status"] = "FAIL"
        for category in CATEGORIES:
            add_evidence(data["runs"][0], category, "decorative-red-paint", False)
        self.assertEqual(recount(data), {
            "status": "PASS", "runs_checked": 1400, "counts": ZERO_COUNTS, "violations": [],
        })

    def assert_violation(self, category, entry_id, run_index=0):
        data = sample()
        data["status"] = "PASS"
        run = data["runs"][run_index]
        add_evidence(run, category, entry_id)
        result = recount(data)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["runs_checked"], 1400)
        self.assertEqual(result["counts"], ZERO_COUNTS | {category: 1})
        location = {key: run[key] for key in ("series", "seed", "body_type") if key in run}
        self.assertEqual(result["violations"], [location | {"category": category, "id": entry_id}])

    def test_apply_or_erase_paint(self):
        for entry_id in ("apply-paint", "erase-paint"):
            with self.subTest(entry_id=entry_id):
                self.assert_violation("actions", entry_id)

    def test_route_requires_paint(self):
        self.assert_violation("route_conditions", "paint-gated-passage")

    def test_capture_changes_with_paint(self):
        self.assert_violation("capture_consequences", "extra-inspection")

    def test_single_violation_in_final_b2_run(self):
        self.assert_violation("capture_consequences", "last-run-inspection", run_index=-1)

    def test_counters_accumulate_across_categories_and_runs(self):
        data = sample()
        add_evidence(data["runs"][0], "actions", "apply-paint")
        add_evidence(data["runs"][-1], "actions", "apply-paint")
        add_evidence(data["runs"][-1], "route_conditions", "paint-gated-passage")
        add_evidence(data["runs"][-1], "capture_consequences", "extra-inspection")
        result = recount(data)
        self.assertEqual(result["counts"], {"actions": 2, "route_conditions": 1, "capture_consequences": 1})
        self.assertEqual(len(result["violations"]), 4)

    def test_incomplete_or_substituted_run_coverage(self):
        data = sample()
        data["runs"].pop()
        with self.assertRaisesRegex(ValueError, "missing.*B2.*large.*200"):
            recount(data)

        for replacement, reason in (
            ({"seed": 201}, "unexpected run"),
            ({"series": "B3"}, "series"),
            ({"body_type": "medium"}, "unexpected run"),
            ({"body_type": "small", "seed": 199}, "duplicate run"),
            ({"series": "B1", "body_type": None}, "duplicate run"),
        ):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError, reason):
                data = sample()
                data["runs"][-1].update(replacement)
                recount(data)

    def test_manifest_sizes_and_unique_seeds(self):
        for series, body_type in (("B1", None), ("B2", "small"), ("B2", "large")):
            for operation in ("remove", "duplicate", "bool", "string", "float"):
                with self.subTest(series=series, body_type=body_type, operation=operation):
                    data = sample()
                    seeds = data["manifest"][series]
                    if body_type is not None:
                        seeds = seeds[body_type]
                    if operation == "remove":
                        seeds.pop()
                    else:
                        seeds[-1] = {"duplicate": seeds[0], "bool": True, "string": "1", "float": 1.0}[operation]
                    with self.assertRaisesRegex(ValueError, f"manifest.{series}"):
                        recount(data)

        for bodies in ({}, {"small": list(range(200))}, {"": list(range(200)), "large": list(range(200))}):
            data = sample()
            data["manifest"]["B2"] = bodies
            with self.subTest(bodies=list(bodies)), self.assertRaisesRegex(ValueError, "manifest.B2"):
                recount(data)

    def test_bad_run_identity(self):
        for index, field, value in ((0, "seed", False), (0, "seed", "0"), (0, "seed", 0.0),
                                    (0, "body_type", "small"), (-1, "body_type", None),
                                    (-1, "body_type", []), (-1, "series", {})):
            with self.subTest(index=index, field=field, value=value), self.assertRaisesRegex(ValueError, field):
                data = sample()
                data["runs"][index][field] = value
                recount(data)

    def test_all_categories_require_explicit_evidence(self):
        for category in CATEGORIES:
            data = sample()
            del data["runs"][-1][category]
            with self.subTest(category=category), self.assertRaisesRegex(ValueError, category):
                recount(data)
            for bad in (None, {}, [None], [{}], [{"id": "x", "depends_on_paint": 0}],
                        [{"id": " ", "depends_on_paint": False}]):
                data["runs"][-1][category] = bad
                with self.subTest(category=category, evidence=bad), self.assertRaisesRegex(ValueError, category):
                    recount(data)

    def test_cli_codes_and_strict_json(self):
        script = Path(__file__).with_name("m3_paint_exclusion.py")
        data = sample()
        clean = json.dumps(data)
        add_evidence(data["runs"][-1], "capture_consequences", "last-run-inspection")
        cases = (
            (clean, 0, "PASS"),
            (json.dumps(data), 1, "last-run-inspection"),
            ("", 2, "Expecting value"),
            ("{}", 2, "manifest"),
            (json.dumps({"manifest": data["manifest"], "runs": []}), 2, "runs"),
            (clean.replace('"seed": 0', '"seed": 0, "seed": 1', 1), 2, "duplicate JSON key"),
            (clean.replace('"seed": 0', '"seed": false', 1), 2, "seed"),
            (clean.replace('"seed": 0', '"seed": "0"', 1), 2, "seed"),
            *[(clean[:-1] + f', "extra": {token}}}', 2, "non-finite")
              for token in ("NaN", "Infinity", "-Infinity", "1e400")],
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            for content, code, message in cases:
                with self.subTest(code=code, message=message):
                    path.write_text(content, encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-B", str(script), str(path)], capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(json.loads(result.stdout)["status"], ("PASS", "FAIL", "ERROR")[code])
                    self.assertIn(message, result.stdout)


if __name__ == "__main__":
    unittest.main()
