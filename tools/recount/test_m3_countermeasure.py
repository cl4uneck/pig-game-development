"""Synthetic B9 fixtures: fence_gap open->welded (M3-CONTENT-WELDED-GAP)."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m3_countermeasure import MEASURE_PATH, recount


MEASURE = json.loads(MEASURE_PATH.read_text(encoding="utf-8"))
BASE = MEASURE["target"]["variationId"]
WELDED = MEASURE["effect"]["replacementVariationId"]


def slots(gap):
    return [{"slotId": "fence_gap", "variationId": gap},
            {"slotId": "gate", "variationId": "gate_latch"}]


def desc(gap, conditions=()):
    return {"runSeed": 4242, "contentVersion": "m3.0", "stageId": "farm_yard",
            "slots": slots(gap), "conditions": list(conditions)}


def good():
    cond = {"id": "countermeasure.welded_gap_v1", "params": {"slotId": "fence_gap"}}
    return {"descriptors": [desc(BASE), desc(WELDED, [cond])],
            "memory": {"escape_tag": "tag.passage.narrow_gap", "runNumber": 2},
            "validators": {"l1": True, "l3_solo": True, "l3_coop": True},
            "controlRun": desc(BASE)}


def placed(gap, conditions=()):
    """Полное размещение: moduleId и variationId из действующих данных модулей."""
    layout = desc(gap, conditions)
    layout["slots"] = [{"slotId": "fence_gap", "moduleId": "module.fence_gap", "rotation": 0,
                        "variationId": gap},
                       {"slotId": "barn", "moduleId": "module.barn", "rotation": 0,
                        "variationId": "alt"}]
    return layout


def good_placed():
    cond = {"id": "countermeasure.welded_gap_v1", "params": {"slotId": "fence_gap"}}
    return {"descriptors": [placed(BASE), placed(WELDED, [cond])],
            "memory": {"escape_tag": "tag.passage.narrow_gap", "runNumber": 2},
            "validators": {"l1": True, "l3_solo": True, "l3_coop": True},
            "controlRun": placed(BASE)}


class CountermeasureTests(unittest.TestCase):
    def test_placed_alt_without_catalog_passes(self):
        self.assertEqual(recount(good_placed())["status"], "PASS")

    def test_unknown_module_outside_target_rejected(self):
        data = good_placed()
        for layout in [*data["descriptors"], data["controlRun"]]:
            layout["slots"][1]["moduleId"] = "module.nonexistent"
        with self.assertRaisesRegex(ValueError, "unknown moduleId 'module.nonexistent'"):
            recount(data)

    def test_placed_alt_on_fence_gap_rejected(self):
        for index in ("descriptors", "controlRun"):
            data = good_placed()
            target = data[index][0] if index == "descriptors" else data[index]
            target["slots"][0]["variationId"] = "alt"
            with self.subTest(index), self.assertRaisesRegex(ValueError, "alt.*module.fence_gap"):
                recount(data)

    def test_placed_unknown_variation_rejected(self):
        data = good_placed()
        data["descriptors"][0]["slots"][1]["variationId"] = "nope"
        with self.assertRaisesRegex(ValueError, "unknown variationId 'nope'"):
            recount(data)

    def test_placed_reserve_without_measure_fails(self):
        data = good_placed()
        data["descriptors"][1]["conditions"] = []
        result = recount(data)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("reserve" in r for r in result["reasons"]), result["reasons"])

    def test_explicit_catalog_keeps_flat_check(self):
        data = good_placed()
        data["catalog"] = [BASE, WELDED, "alt"]
        for layout in [*data["descriptors"], data["controlRun"]]:
            layout["slots"][1]["moduleId"] = "module.nonexistent"
        self.assertEqual(recount(data)["status"], "PASS")
        data["catalog"] = [BASE, WELDED]
        with self.assertRaises(ValueError):
            recount(data)

    def test_cli_placed(self):
        script = Path(__file__).with_name("m3_countermeasure.py")
        reserve = good_placed()
        reserve["descriptors"][1]["conditions"] = []
        bad = good_placed()
        bad["descriptors"][0]["slots"][0]["variationId"] = "alt"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            for data, code in ((good_placed(), 0), (reserve, 1), (bad, 2)):
                path.write_text(json.dumps(data), encoding="utf-8")
                run = subprocess.run([sys.executable, "-B", str(script), str(path)],
                                     capture_output=True, text=True)
                self.assertEqual(run.returncode, code, run.stdout + run.stderr)

    def test_reference_passes(self):
        result = recount(good())
        self.assertEqual((result["status"], result["differingSlots"]), ("PASS", ["fence_gap"]))

    def fails(self, mutate, fragment):
        data = good()
        mutate(data)
        result = recount(data)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any(fragment in r for r in result["reasons"]), result["reasons"])

    def test_descriptors_identical(self):
        def mutate(d):
            d["descriptors"][1]["slots"] = slots(BASE)
        self.fails(mutate, "do not differ")

    def test_other_slot_differs(self):
        def mutate(d):
            d["descriptors"][1]["slots"][1]["variationId"] = "plain_fence"
        self.fails(mutate, "not only target")

    def test_l1_red(self):
        self.fails(lambda d: d["validators"].update(l1=False), "L1")

    def test_l3_solo_red(self):
        self.fails(lambda d: d["validators"].update(l3_solo=False), "L3 solo")

    def test_l3_coop_red(self):
        self.fails(lambda d: d["validators"].update(l3_coop=False), "L3 coop")

    def test_control_closed_gap(self):
        def mutate(d):
            d["controlRun"]["slots"][0]["variationId"] = WELDED
        self.fails(mutate, "control run")

    def test_reserve_without_measure(self):
        def mutate(d):
            d["descriptors"][1]["conditions"] = []
        self.fails(mutate, "reserve")

    def test_rotation_must_stay_fixed(self):
        self.fails(lambda data: data["descriptors"][1]["slots"][0].update(rotation=1), "rotations")

    def test_wrong_module_with_same_base_variation(self):
        def mutate(data):
            for layout in [*data["descriptors"], data["controlRun"]]:
                layout["slots"][0]["moduleId"] = "module.other"
        self.fails(mutate, "wrong module")

    def test_wrong_tag(self):
        self.fails(lambda d: d["memory"].update(escape_tag="tag.passage.latch"), "escape_tag")

    def test_second_measure(self):
        def mutate(d):
            d["descriptors"][1]["conditions"].append(
                {"id": "countermeasure.other_v1", "params": {"slotId": "gate"}})
        self.fails(mutate, "other active conditions")

    def test_control_other_slot_changed(self):
        def mutate(d):
            d["controlRun"]["slots"][1]["variationId"] = "plain_fence"
        self.fails(mutate, "control run slots differ")

    def test_control_slot_removed(self):
        def mutate(d):
            d["controlRun"]["slots"].pop(1)
        self.fails(mutate, "control run slots differ")

    def test_missing_slot_in_run1_no_traceback(self):
        data = good()
        data["descriptors"][0]["slots"].pop(0)
        result = recount(data)
        self.assertEqual(result["status"], "FAIL")
        script = Path(__file__).with_name("m3_countermeasure.py")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            run = subprocess.run([sys.executable, "-B", str(script), str(path)],
                                 capture_output=True, text=True)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertNotIn("Traceback", run.stderr)
        self.assertEqual(json.loads(run.stdout)["status"], "FAIL")

    def test_bad_input(self):
        base = good()
        variants = [{}, [], None]
        for edit in (
            lambda d: d["descriptors"][0]["slots"][0].update(variationId="nope"),
            lambda d: d["memory"].update(runNumber=1),
            lambda d: d["memory"].update(runNumber=True),
            lambda d: d["memory"].update(escape_tag="narrow_gap"),
            lambda d: d["descriptors"].pop(),
            lambda d: d["validators"].update(l1="yes"),
            lambda d: d.pop("controlRun"),
            lambda d: d["descriptors"][1]["slots"].append({"slotId": "gate", "variationId": "gate_latch"}),
            lambda d: d["descriptors"][1]["conditions"][0]["params"].update(slotId="missing"),
        ):
            data = copy.deepcopy(base)
            edit(data)
            variants.append(data)
        for value in variants:
            with self.subTest(value=value), self.assertRaises(ValueError):
                recount(value)

    def test_cli(self):
        script = Path(__file__).with_name("m3_countermeasure.py")
        bad = good()
        bad["validators"]["l1"] = False
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            for content, code in (("", 2), ("{", 2), (json.dumps(good()), 0), (json.dumps(bad), 1),
                                  ('{"x": 1, "x": 2}', 2)):
                path.write_text(content, encoding="utf-8")
                result = subprocess.run([sys.executable, "-B", str(script), str(path)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertIn("status", json.loads(result.stdout))


if __name__ == "__main__":
    unittest.main()
