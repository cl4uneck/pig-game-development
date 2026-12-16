"""Synthetic M3 scoring fixtures and CLI error handling."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m3_layout import recount


def sample(seed_count=1000, rejected=0):
    candidates = [{"id": f"issued-{i}", "seed": i, "status": "issued",
                   "validators": {"layout": True, "routes": True},
                   "routes": {"A": [1, 2], "B": [2, 3]}}
                  for i in range(seed_count)]
    candidates.extend({"id": f"rejected-{i}", "seed": i % seed_count,
                       "status": "rejected"} for i in range(rejected))
    return {"expected_seed_count": seed_count, "expected_seeds": list(range(seed_count)),
            "candidates": candidates}


class RecountTests(unittest.TestCase):
    def test_boundary_and_retries(self):
        result = recount(sample(rejected=250))
        self.assertEqual((result["status"], result["rejected_candidates"], result["total_candidates"], result["rejection_fraction"]),
                         ("PASS", 250, 1250, "1/5"))
        self.assertEqual(recount(sample(rejected=251))["status"], "FAIL")
        result = recount(sample(1, 1))
        self.assertEqual((result["total_candidates"], result["rejection_fraction"]), (2, "1/2"))

    def test_fixture_series_without_replacements_is_incomplete(self):
        for rejected in (200, 201):
            data = sample()
            for candidate in data["candidates"][:rejected]:
                candidate["status"] = "rejected"
            with self.subTest(rejected=rejected), self.assertRaisesRegex(ValueError, "missing issued"):
                recount(data)
        # Preserve the fixture attempt counts while supplying complete issued seeds.
        for issued, rejected, expected in ((800, 200, "PASS"), (799, 201, "FAIL")):
            result = recount(sample(issued, rejected))
            self.assertEqual((result["status"], result["total_candidates"]), (expected, 1000))

    def test_route_and_validity_fixtures(self):
        cases = [([1, 2], [2, 3], True, "PASS"),
                 ([1, 2], [2, 3], False, "FAIL"),
                 ([1, 2, 3], [1, 2], True, "FAIL"),
                 ([1], [2, 3], True, "FAIL"),
                 ([1, 2], [1, 2], True, "FAIL"),
                 ([1, 1], [2, 3], True, "FAIL")]
        for a, b, valid, expected in cases:
            with self.subTest(a=a, b=b, valid=valid):
                data = sample(1)
                data["candidates"][0]["routes"] = {"A": a, "B": b}
                data["candidates"][0]["validators"]["layout"] = valid
                self.assertEqual(recount(data)["status"], expected)
        data = sample(1)
        data["candidates"][0]["validators"]["routes"] = False
        self.assertEqual(recount(data)["status"], "FAIL")

    def test_bad_input(self):
        data = sample(2)
        variants = []
        duplicate = copy.deepcopy(data)
        duplicate["candidates"][1]["id"] = duplicate["candidates"][0]["id"]
        variants.append(duplicate)
        duplicate_layout = copy.deepcopy(data)
        duplicate_layout["candidates"].append(dict(duplicate_layout["candidates"][0], id="another"))
        variants.append(duplicate_layout)
        unknown = copy.deepcopy(data)
        unknown["candidates"][0]["seed"] = 99
        variants.append(unknown)
        missing = copy.deepcopy(data)
        missing["candidates"].pop()
        variants.append(missing)
        no_evidence = copy.deepcopy(data)
        del no_evidence["candidates"][0]["validators"]["routes"]
        variants.extend([no_evidence, {}, {"expected_seeds": [], "candidates": []}, sample(1) | {"expected_seed_count": 1000}])
        for value in variants:
            with self.subTest(value=value), self.assertRaises(ValueError):
                recount(value)

    def test_cli(self):
        script = Path(__file__).with_name("m3_layout.py")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            for content, code in (("", 2), ("{", 2), (json.dumps(sample(1)), 0),
                                  (json.dumps(sample(1, 1)), 1),
                                  ('{"x": 1, "x": 2}', 2)):
                path.write_text(content, encoding="utf-8")
                result = subprocess.run([sys.executable, "-B", str(script), str(path)], capture_output=True, text=True)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertIn("status", json.loads(result.stdout))


if __name__ == "__main__":
    unittest.main()
