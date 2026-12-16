"""Boundary and input checks for the M3 bot recount."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.recount.m3_bots import recount


def fixture():
    seeds = list(range(1000, 1200))
    bodies = ["large", "small"]
    return {"seeds": seeds, "body_types": bodies,
            "runs": [{"body_type": body, "seed": seed, "outcome": "pass",
                      "stuck_seconds": 0, "active_goal": True, "scripted_wait": False}
                     for body in bodies for seed in seeds]}


class RecountTests(unittest.TestCase):
    def test_route_boundary_and_timeout(self):
        data = fixture()
        for run in data["runs"][:10]:
            run["outcome"] = "timeout"
        self.assertEqual(recount(data)["verdict"], "PASS")
        data["runs"][10]["outcome"] = "timeout"
        self.assertEqual(recount(data)["verdict"], "FAIL")

    def test_stuck_boundary_and_wait(self):
        data = fixture()
        run = data["runs"][0]
        run["stuck_seconds"] = 30.0
        self.assertEqual(recount(data)["verdict"], "PASS")
        run["stuck_seconds"] = 30.001
        self.assertEqual(recount(data)["verdict"], "FAIL")
        run.update(active_goal=False, scripted_wait=True, stuck_seconds=45)
        self.assertEqual(recount(data)["verdict"], "PASS")
        run["active_goal"] = True
        self.assertEqual(recount(data)["verdict"], "FAIL")

    def test_missing_duplicate_and_unknown(self):
        data = fixture()
        data["runs"].pop()
        with self.assertRaises(ValueError):
            recount(data)
        data = fixture()
        data["runs"][-1] = copy.deepcopy(data["runs"][-2])
        with self.assertRaises(ValueError):
            recount(data)
        data["runs"][-1]["seed"] = 999
        with self.assertRaises(ValueError):
            recount(data)

    def test_each_body_must_pass(self):
        data = fixture()
        data["runs"][0]["outcome"] = "fail"
        for run in data["runs"][200:211]:
            run["outcome"] = "fail"
        result = recount(data)
        self.assertEqual(result["body_types"]["large"]["passed"], 199)
        self.assertEqual(result["body_types"]["small"]["passed"], 189)
        self.assertEqual(result["verdict"], "FAIL")

    def test_invalid_duration(self):
        for value in (-1, float("nan"), float("inf"), True):
            with self.subTest(value=value):
                data = fixture()
                data["runs"][0]["stuck_seconds"] = value
                with self.assertRaises(ValueError):
                    recount(data)

    def test_cli_errors(self):
        script = Path(__file__).with_name("m3_bots.py")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            for content in ("", "{", json.dumps(fixture()).replace('"stuck_seconds": 0', '"stuck_seconds": NaN', 1)):
                path.write_text(content, encoding="utf-8")
                proc = subprocess.run([sys.executable, "-B", str(script), str(path)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(json.loads(proc.stdout)["verdict"], "ERROR")


if __name__ == "__main__":
    unittest.main()
