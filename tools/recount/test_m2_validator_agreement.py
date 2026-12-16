"""Synthetic probe 2.4 evidence only. No Unity or network run is implied."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m2_validator_agreement import recount


def sample(counts=(190, 8, 1, 1), sizes=("A",)):
    manifest, pairs = [], []
    directions = ("pass/pass", "fail/fail", "pass/fail", "fail/pass")
    results = [d for d, n in zip(directions, counts, strict=True) for _ in range(n)]
    for seed, direction in enumerate(results):
        layout = f"layout-{seed}"
        contexts = [{"sizeClass": size, "generationContextHash": f"context-{size}"}
                    for size in sizes]
        manifest.append({"runSeed": seed, "layoutHash": layout, "contexts": contexts})
        for context in contexts:
            common = {"runSeed": seed, "layoutHash": layout, **context}
            pair = {"input": common}
            for name, verdict in zip(("L1", "L2"), direction.split("/"), strict=True):
                pair[name] = {"input": common.copy(), "executionStatus": "completed",
                              "exitCode": 0, "checksComplete": True, "verdict": verdict}
            pairs.append(pair)
    transfers = [{"transferId": str(i), "deliveryStatus": "completed",
                  "hostLayoutHash": f"h{i}", "guestLayoutHash": f"h{i}"} for i in range(20)]
    return {"manifest": manifest, "pairs": pairs, "transfers": transfers}


def cli(raw):
    with tempfile.TemporaryDirectory() as directory:
        report = Path(directory) / "report.json"
        report.write_text(raw, encoding="utf-8")
        script = Path(__file__).with_name("m2_validator_agreement.py")
        proc = subprocess.run([sys.executable, "-B", str(script), str(report)],
                              capture_output=True, text=True)
        return proc.returncode, json.loads(proc.stdout)


class AgreementTests(unittest.TestCase):
    def test_threshold(self):
        for counts, agreed, status, code in [((190, 8, 1, 1), 198, "PASS", 0),
                                             ((190, 7, 2, 1), 197, "FAIL", 1),
                                             ((197, 0, 0, 0), 197, "INCOMPLETE", 1)]:
            with self.subTest(counts=counts):
                actual, result = cli(json.dumps(sample(counts)))
                self.assertEqual((actual, result["status"]), (code, status))
                self.assertEqual(result["network"]["status"], "PASS")
                v = result["validators"]
                self.assertEqual(v["counts"], {"pass/pass": counts[0], "fail/fail": counts[1],
                                               "pass/fail": counts[2], "fail/pass": counts[3]})
                self.assertEqual((v["agreedSeeds"], v["requiredSeeds"]), (agreed, 200))
                self.assertEqual(v["disagreedSeeds"], sum(counts[2:]))

    def test_each_actual_input_must_match_common_and_manifest(self):
        for name in ("L1", "L2", "both", "all"):
            for field in ("runSeed", "layoutHash", "sizeClass", "generationContextHash"):
                with self.subTest(name=name, field=field):
                    data = sample()
                    pair = data["pairs"][0]
                    for side in ("L1", "L2"):
                        if name in (side, "both", "all"):
                            pair[side]["input"][field] = 300 if field == "runSeed" else "other"
                    if name == "all":
                        pair["input"] = pair["L1"]["input"].copy()
                    result = recount(data)
                    self.assertEqual(result["status"], "INCOMPLETE")
                    self.assertIn("input_mismatch", str(result["validators"]["not_comparable"]))
                    self.assertEqual(result["validators"]["counts"]["pass/pass"], 189)

    def test_zero_exit_is_insufficient_even_for_matching_failures(self):
        for name in ("L1", "L2"):
            for patch in ({"executionStatus": "missing_report"}, {"executionStatus": "run_error"},
                          {"executionStatus": "skipped"}, {"checksComplete": False},
                          {"verdict": None}, {"input": None}, {}):
                with self.subTest(name=name, patch=patch):
                    data = sample()
                    side = data["pairs"][190][name]
                    side.update(patch)
                    if not patch:
                        del side["verdict"]
                    result = recount(data)
                    self.assertEqual(result["status"], "INCOMPLETE")
                    self.assertEqual(result["validators"]["counts"]["fail/fail"], 7)
                    self.assertIn(name, result["validators"]["not_comparable"][0]["reason"])

    def test_all_contexts_per_seed(self):
        data = sample(sizes=("A", "B"))
        v = recount(data)["validators"]
        self.assertEqual((v["agreedSeeds"], v["disagreedSeeds"], v["expectedPairs"]), (198, 2, 400))
        self.assertEqual((v["counts"]["fail/pass"], v["counts"]["pass/fail"]), (2, 2))
        data["pairs"][1]["L1"]["verdict"] = "fail"
        v = recount(data)["validators"]
        self.assertEqual((v["agreedSeeds"], v["status"]), (197, "FAIL"))
        data["pairs"][1] = data["pairs"][0]
        v = recount(data)["validators"]
        self.assertEqual(v["status"], "INCOMPLETE")
        self.assertEqual({p["reason"] for p in v["not_comparable"]}, {"duplicate_pair", "missing_pair"})

    def test_missing_seed_or_duplicate_manifest(self):
        data = sample()
        data["pairs"].pop()
        self.assertEqual(recount(data)["status"], "INCOMPLETE")
        data["manifest"][-1] = data["manifest"][0]
        with self.assertRaises(ValueError):
            recount(data)

    def test_network_is_independent(self):
        baseline = recount(sample())["validators"]
        for change in ("mismatch", "missing", "lost", "duplicate", "no_hash"):
            with self.subTest(change=change):
                data = sample()
                transfers = data["transfers"]
                if change == "mismatch":
                    transfers[0]["guestLayoutHash"] = "different"
                elif change == "missing":
                    transfers.pop()
                elif change == "lost":
                    transfers[0]["deliveryStatus"] = "lost"
                elif change == "duplicate":
                    transfers[-1] = transfers[0]
                else:
                    del transfers[0]["guestLayoutHash"]
                result = recount(data)
                self.assertEqual(result["validators"], baseline)
                net = result["network"]
                self.assertEqual(net["matched"], 18 if change == "duplicate" else 19)
                self.assertEqual(result["status"], net["status"])
                if change == "mismatch":
                    self.assertEqual(net["status"], "FAIL")
                    self.assertEqual(net["reasons"], ["host_guest_hash_mismatch"])
                else:
                    self.assertEqual(net["status"], "INCOMPLETE")

    def test_duplicate_transfer_preserves_mismatch_in_either_order(self):
        _, baseline = cli(json.dumps(sample()))
        for mismatch_first in (False, True):
            with self.subTest(mismatch_first=mismatch_first):
                data = sample()
                transfers = data["transfers"]
                duplicate = dict(transfers[0], guestLayoutHash="different")
                transfers.insert(0 if mismatch_first else len(transfers), duplicate)
                code, result = cli(json.dumps(data))
                self.assertEqual((code, result["status"]), (1, "INCOMPLETE"))
                self.assertEqual(result["validators"], baseline["validators"])
                self.assertEqual(result["network"], {
                    "status": "INCOMPLETE", "required": 20, "matched": 19,
                    "mismatches": ["0"], "incomplete": ["0"],
                    "reasons": ["incomplete_transfers", "host_guest_hash_mismatch"],
                })

    def test_strict_cli(self):
        raw = json.dumps(sample())
        for bad in ("", "{}", "null", '{"manifest": 1}',
                    raw.replace('"exitCode": 0', '"exitCode": 1, "exitCode": 0', 1),
                    raw.replace('"runSeed": 0', '"runSeed": false', 1),
                    raw.replace('"exitCode": 0', '"exitCode": "0"', 1),
                    raw.replace('"exitCode": 0', '"exitCode": true', 1),
                    raw.replace('"exitCode": 0', '"exitCode": NaN', 1),
                    raw.replace('"exitCode": 0', '"exitCode": 1e400', 1)):
            code, result = cli(bad)
            self.assertEqual((code, result["status"]), (2, "ERROR"))
        empty = {"manifest": [], "pairs": [], "transfers": []}
        self.assertEqual(recount(empty)["status"], "INCOMPLETE")


if __name__ == "__main__":
    unittest.main()
