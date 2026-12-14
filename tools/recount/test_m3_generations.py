"""Synthetic B12 generation-log fixtures and CLI exit codes."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m3_generations import recount


def rec(breed, generation, cm, time, noise, ability, source):
    return {"seed": 7, "breed": breed, "generation": generation, "discovery": f"{breed}:r1",
            "traitSource": source, "ability": ability,
            "weightBefore": 100, "weightAfter": 99.5 if ability else 100,
            "staminaBefore": 100, "staminaAfter": 80 if ability else 100,
            "countermeasure": cm, "routeId": "route-latch", "timeSeconds": time, "noise": noise}


def sample(chance_runs=1000, applied=300):
    records = [
        rec("large_white", 1, None, 12, 20, None, "neutral"),
        rec("large_white", 2, None, 8, 31.25, "lever", "boar"),
        rec("large_white", 2, "splint", 20, 31.25, "lever", "boar"),
        rec("pot_bellied", 1, None, 12, 20, None, "neutral"),
        rec("pot_bellied", 2, None, 8, 10, "squeeze", "boar"),
        rec("pot_bellied", 2, "grate", 20, 10, "squeeze", "boar"),
    ]
    runs = [{"seed": i, "ancestorTraitApplied": i < applied} for i in range(chance_runs)]
    return {"records": records, "chanceRuns": runs, "expectedChance": 0.3, "tolerance": 0.02}


class GenerationTests(unittest.TestCase):
    def test_pass(self):
        result = recount(sample())
        self.assertEqual((result["status"], result["observed_chance"], result["reasons"]), ("PASS", "3/10", []))
        self.assertEqual(result["times"]["large_white"]["G2"], "8")

    def test_product_instead_of_minimum_fails(self):
        data = sample()
        data["records"][1]["timeSeconds"] = 6.4  # 12 * 0.8 * 8/12
        result = recount(data)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("not the minimum" in r for r in result["reasons"]))

    def test_countermeasure_without_extra_12s_fails(self):
        for index in (2, 5):
            for time in (8, 19, 21):
                data = sample()
                data["records"][index]["timeSeconds"] = time
                result = recount(data)
                with self.subTest(index=index, time=time):
                    self.assertEqual(result["status"], "FAIL")
                    self.assertTrue(any("preparation/detour" in r for r in result["reasons"]))

    def test_unknown_countermeasure_fails(self):
        data = sample()
        data["records"][2]["countermeasure"] = "other"
        result = recount(data)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("unknown countermeasure" in r for r in result["reasons"]))

    def test_g2_slower_than_g1_fails(self):
        data = sample()
        data["records"][4]["timeSeconds"] = 13
        self.assertEqual(recount(data)["status"], "FAIL")

    def test_noise_cost_dropped_fails(self):
        data = sample()
        data["records"][1]["noise"] = 25
        self.assertTrue(any("noise_mult" in r for r in recount(data)["reasons"]))

    def test_missing_variant_fails(self):
        data = sample()
        del data["records"][2]
        result = recount(data)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("missing records" in r for r in result["reasons"]))

    def test_missing_breed_fails(self):
        data = sample()
        data["records"] = data["records"][:3]
        self.assertEqual(recount(data)["status"], "FAIL")

    def test_route_mismatch_fails(self):
        data = sample()
        data["records"][2]["routeId"] = "other"
        self.assertEqual(recount(data)["status"], "FAIL")

    def test_resource_delta_fails(self):
        data = sample()
        data["records"][1]["staminaAfter"] = 85
        self.assertEqual(recount(data)["status"], "FAIL")

    def test_invalid_inputs(self):
        for mutate in (
            lambda d: d.update(records=[]),
            lambda d: d["records"][0].pop("noise"),
            lambda d: d["records"].append(copy.deepcopy(d["records"][0])),
            lambda d: d["records"][0].update(breed="unknown"),
            lambda d: d.update(chanceRuns=[]),
            lambda d: d["chanceRuns"].pop(),
            lambda d: d.pop("tolerance"),
            lambda d: d["chanceRuns"][1].update(seed=0),
        ):
            data = sample()
            mutate(data)
            with self.subTest(), self.assertRaises(ValueError):
                recount(data)

    def test_chance_exact_and_no_softening(self):
        self.assertEqual(recount(sample(applied=320))["status"], "PASS")
        result = recount(sample(applied=321))
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["observed_chance"], "321/1000")
        data = sample()
        data["expectedChance"], data["tolerance"] = 0.5, 0.3
        data["chanceRuns"] = [{"seed": i, "ancestorTraitApplied": i < 500} for i in range(1000)]
        self.assertTrue(any("tunable" in r for r in recount(data)["reasons"]))

    def test_cli_exit_codes(self):
        root = Path(__file__).resolve().parents[2]
        bad = sample()
        bad["records"][1]["timeSeconds"] = 6.4
        cases = ((sample(), 0), (bad, 1), ({"records": []}, 2))
        for data, code in cases:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "b12.json"
                path.write_text(json.dumps(data), encoding="utf-8")
                run = subprocess.run([sys.executable, "-B", "-m", "tools.recount.m3_generations", str(path)],
                                     cwd=root, capture_output=True, text=True)
                self.assertEqual(run.returncode, code, run.stdout)


if __name__ == "__main__":
    unittest.main()
