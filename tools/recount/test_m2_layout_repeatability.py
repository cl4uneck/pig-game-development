"""Synthetic evidence for the B4 recount, not a measurement of the game."""

import copy
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m2_layout_repeatability import recount


def sample():
    shared = dict(schemaVersion=1, generatorVersion="levelgen_v1", stageId="stage.one",
                  contentVersion="a" * 64, generationContextHash="b" * 64)
    manifest = dict(shared, build="fixture", runtime=".NET 8", jobs=8,
                    context={"players": 1, "farmMemory": []})
    records = bytearray()
    rows = []
    for seed in range(1, 1001):
        slots = [dict(slotId=s, moduleId="module.gate", variationId="base", rotation=seed % 4)
                 for s in ("a", "b")]
        conditions = [{"id": "countermeasure.welded_gap_v1", "params": {"slotId": "a"}},
                      {"id": "weather.rain", "params": {"intensity": 2}}]
        desc = dict(shared, runSeed=str(seed), slots=slots, conditions=conditions)
        payload = json.dumps(desc, separators=(",", ":"), sort_keys=True).encode()
        digest = hashlib.sha256(payload).digest()
        records.extend(struct.pack(">I32s", seed, digest))
        rows.append(dict(seed=seed, generation="ok", l1=True, descriptor=desc, sha256=digest.hex()))
    return {"runs": [dict(id=str(i), manifest=copy.deepcopy(manifest), exit_code=0,
                          wall_ns=i * 6_000_000_000, results=copy.deepcopy(rows),
                          set_sha256=hashlib.sha256(records).hexdigest()) for i in range(1, 11)]}


class Repeatability(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = sample()

    def setUp(self):
        self.run10 = copy.deepcopy(self.data["runs"][-1])
        self.report = {"runs": self.data["runs"][:-1] + [self.run10]}
        self.rows = self.run10["results"]

    def fails(self, message):
        result = recount(self.report)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn(message, result["reasons"][0])
        self.assertEqual(len(result["times"]), len(self.report["runs"]))

    def test_order_and_limit(self):
        self.rows.reverse()
        desc = self.rows[0]["descriptor"]
        desc["slots"].reverse()
        desc["conditions"].reverse()
        result = recount(self.report)
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["times"][-1], {"id": "10", "wall_ns": 60_000_000_000})

    def test_stale_claim(self):
        self.rows[41]["descriptor"]["slots"][1]["rotation"] = 0
        self.fails("run 10 seed 42: descriptor differs at byte ")

    def test_consistent_but_wrong_claims(self):
        # Even ten identical claims must be checked against the actual bytes.
        self.rows[0]["sha256"] = "0" * 64
        self.run10["set_sha256"] = "f" * 64
        runs = [dict(self.run10, id=str(i)) for i in range(10)]
        reasons = recount({"runs": runs})["reasons"]
        self.assertIn("seed 1: sha256 differs", reasons[0])
        self.assertIn("set_sha256 mismatch", reasons[1])

    def test_run_failures(self):
        for key, value, message in [
            ("id", "1", "duplicate run"), ("wall_ns", 60_000_000_001, "exceeds"),
            ("exit_code", 1, "exit_code"), ("set_sha256", "0" * 64, "set_sha256 mismatch"),
        ]:
            with self.subTest(key=key):
                self.report["runs"][-1] = dict(self.run10, **{key: value})
                self.fails(message)
        self.report["runs"].pop()
        self.fails("expected 10 runs, got 9")

    def test_manifest(self):
        original = self.run10["manifest"]
        for key, value in [("context", {"players": True, "farmMemory": []}), ("jobs", 7),
                           ("build", "other"), ("runtime", ".NET 9"), ("generatorVersion", "new")]:
            with self.subTest(key=key):
                self.run10["manifest"] = dict(original, **{key: value})
                self.fails("expected jobs=8" if key == "jobs" else "manifest differs")

    def test_seed_failures(self):
        original = self.rows[-1]
        for key, value, message in [
            ("seed", 0, "missing [1000], unexpected [0]"), ("seed", 999, "duplicate seed"),
            ("generation", "error", "generation error"), ("generation", "timeout", "timeout"),
            ("l1", False, "L1 failed"), ("sha256", "0" * 64, "seed 1000: sha256 differs"),
            ("descriptor", self.rows[0]["descriptor"], "seed 1000: descriptor.runSeed"),
        ]:
            with self.subTest(key=key, message=message):
                self.rows[-1] = dict(original, **{key: value})
                self.fails(message)
        self.rows.pop()
        self.fails("missing [1000]")

    def test_bad_structure(self):
        first = self.run10
        row = self.rows[0]
        desc = row["descriptor"]
        for obj, key, bad in [
            (first, "results", []), (first, "wall_ns", True), (first, "wall_ns", "60"),
            (first, "exit_code", False), (first["manifest"], "jobs", 8.0),
            (row, "seed", True), (row, "l1", 1), (desc, "schemaVersion", True),
            (desc, "slots", []), (desc, "slots", desc["slots"] * 2),
            (desc["slots"][0], "rotation", False), (desc, "conditions", desc["conditions"] * 2),
        ]:
            with self.subTest(key=key):
                old = obj[key]
                obj[key] = bad
                with self.assertRaises(ValueError):
                    recount({"runs": [first]})
                obj[key] = old

    def test_cli(self):
        script = Path(__file__).with_name("m2_layout_repeatability.py")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            for raw, code, reason in [
                (json.dumps(self.report), 0, ""),
                (json.dumps({"runs": self.report["runs"][:9]}), 1, "expected 10 runs"),
                ('{"runs":[]}', 2, "runs"), ("{", 2, "Expecting"),
                ('{"runs":[{"id":1,"id":2}]}', 2, "duplicate JSON key"),
                *[(f'{{"x":{n}}}', 2, "expected integer") for n in ("NaN", "Infinity", "-Infinity", "1e500")],
            ]:
                with self.subTest(reason=reason, code=code):
                    path.write_text(raw, encoding="utf-8")
                    proc = subprocess.run([sys.executable, "-B", str(script), str(path)],
                                          capture_output=True, text=True)
                    self.assertEqual(proc.returncode, code, proc.stderr)
                    result = json.loads(proc.stdout)
                    self.assertEqual(result["status"], ("PASS", "FAIL", "ERROR")[code])
                    self.assertIn(reason, str(result["reasons"]))


if __name__ == "__main__":
    unittest.main()
