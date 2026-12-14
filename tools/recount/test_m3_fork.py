"""Synthetic fixture coverage for the M3 B8 recount and its CLI."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m3_fork import recount


def sample(profiles=(("breed.a", "small"), ("breed.a", "large"), ("breed.b", "large"))):
    manifest = {"fixtureId": "fork.m3.feed_yard", "contexts": []}
    report = {"fixtureId": "fork.m3.feed_yard", "runs": []}
    for breed, size in profiles:
        for count in range(1, 5):
            players = [
                {"playerId": f"p{i}", "breedId": breed, "sizeId": size}
                for i in range(count)
            ]
            context = {
                "contextId": f"{breed}/{size}/{count}", "seed": 42,
                "layoutId": "layout.clean", "profileId": "profile.clean",
                "farmMemoryId": "memory.clean", "contentVersion": "content.1",
                "gameVersion": "game.1", "players": players,
            }
            manifest["contexts"].append(context)
            for branch, distance, exposure in (("service", 30, 200), ("yard", 18, 0)):
                report["runs"].append({
                    **copy.deepcopy(context),
                    "branchId": branch, "routeIds": [f"route.{branch}"],
                    "distanceMeters": distance, "guardExposureSeconds": exposure,
                    "outcome": "pass", "errors": [],
                    "playerEvidence": [
                        {"playerId": player["playerId"], "exitTick": 120 + i,
                         "branchInput": {"branchId": branch, "source": "gameplay", "tick": 30}}
                        for i, player in enumerate(players)
                    ],
                })
    return manifest, report


class RecountTests(unittest.TestCase):
    def assert_failed(self, manifest, report, reason):
        result = recount(manifest, report)
        self.assertEqual(result["status"], "FAIL", result)
        self.assertTrue(any(reason in message for message in result["reasons"]), result)

    def test_all_contexts_pass_and_report_actual_exposure(self):
        manifest, report = sample()
        report["runs"].reverse()
        for run in report["runs"]:
            run["players"].reverse()
            run["playerEvidence"].reverse()
        result = recount(manifest, report)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["contexts"], 12)
        self.assertEqual(len(result["measurements"]), 24)
        self.assertEqual(
            {row["branchId"]: row["guardExposureSeconds"] for row in result["measurements"]},
            {"service": 200, "yard": 0},
        )

    def test_each_breed_and_size_needs_all_four_group_sizes(self):
        manifest, report = sample()
        manifest["contexts"].pop(3)
        del report["runs"][6:8]
        self.assert_failed(manifest, report, "breed.a/small missing player counts [4]")

    def test_missing_branch_duplicate_and_missing_context(self):
        manifest, report = sample()
        report["runs"].pop(1)
        self.assert_failed(manifest, report, "missing branch yard")
        report["runs"].insert(1, copy.deepcopy(report["runs"][0]))
        self.assert_failed(manifest, report, "duplicate branch service")
        del report["runs"][:2]
        self.assert_failed(manifest, report, "missing branch service")

    def test_wrong_routes_and_distances(self):
        for updates, reason in (
            ({"routeIds": ["route.yard"]}, "routeIds"),
            ({"routeIds": ["route.service", "route.service"]}, "routeIds"),
            ({"routeIds": ["route.yard"], "distanceMeters": 18}, "distanceMeters"),
            ({"distanceMeters": 31}, "distanceMeters"),
        ):
            with self.subTest(updates=updates):
                manifest, report = sample()
                report["runs"][0].update(updates)
                self.assert_failed(manifest, report, reason)

    def test_twelve_meter_delta_alone_is_insufficient(self):
        manifest, report = sample()
        report["runs"][0]["distanceMeters"] = 31
        report["runs"][1]["distanceMeters"] = 19
        self.assert_failed(manifest, report, "distanceMeters")

    def test_each_run_must_match_independent_context(self):
        for key, changed in (
            ("seed", 7), ("layoutId", "layout.other"), ("profileId", "profile.other"),
            ("farmMemoryId", "memory.other"), ("contentVersion", "content.2"),
            ("gameVersion", "game.2"),
            ("players", [{"playerId": "p0", "breedId": "breed.b", "sizeId": "small"}]),
            ("players", [{"playerId": "p0", "breedId": "breed.a", "sizeId": "large"}]),
            ("players", [{"playerId": "other", "breedId": "breed.a", "sizeId": "small"}]),
        ):
            with self.subTest(key=key, changed=changed):
                manifest, report = sample()
                # Both runs agree with each other after substitution.
                for run in report["runs"][:2]:
                    run[key] = changed
                self.assert_failed(manifest, report, f"context mismatch in {key}")
        manifest, report = sample()
        report["runs"][0]["contextId"] = "unlisted-context"
        self.assert_failed(manifest, report, "unexpected context")

    def test_evidence_for_every_player(self):
        for updates, reason in (
            ({"exitTick": None}, "p3: exit"),
            ({"exitTick": 29}, "p3: exit"),
            ({"branchInput": None}, "p3: gameplay input"),
            ({"branchInput": {"branchId": "yard", "source": "gameplay", "tick": 30}},
             "p3: gameplay input"),
            ({"branchInput": {"branchId": "service", "source": "test_hook", "tick": 30}},
             "p3: gameplay input"),
            ({"playerId": "extra"}, "p3: missing player evidence"),
            ({"playerId": "p0"}, "duplicate player evidence"),
        ):
            with self.subTest(updates=updates):
                manifest, report = sample()
                report["runs"][6]["playerEvidence"][3].update(updates)
                self.assert_failed(manifest, report, reason)

    def test_failed_outcome_or_logged_error_fails(self):
        for updates, reason in (({"outcome": "fail"}, "outcome"),
                                ({"errors": ["stuck"]}, "errors")):
            with self.subTest(updates=updates):
                manifest, report = sample()
                report["runs"][0].update(updates)
                self.assert_failed(manifest, report, reason)

    def test_fixture_and_branch_identity(self):
        manifest, report = sample()
        report["fixtureId"] = "fork.m4.feed_yard"
        self.assert_failed(manifest, report, "fixtureId")
        report["fixtureId"] = manifest["fixtureId"]
        report["runs"][0]["branchId"] = "unknown"
        self.assert_failed(manifest, report, "unexpected branch")

    def test_bad_field_types_and_missing_fields(self):
        for key, changed in (
            ("seed", True), ("seed", "42"), ("seed", 42.0),
            ("distanceMeters", False), ("distanceMeters", "30"),
            ("distanceMeters", float("nan")), ("distanceMeters", -1),
            ("guardExposureSeconds", float("inf")), ("guardExposureSeconds", "0"),
            ("guardExposureSeconds", False), ("guardExposureSeconds", -1),
            ("contentVersion", ""), ("gameVersion", None), ("branchId", {}),
            ("routeIds", [None]), ("outcome", []), ("errors", ""), ("players", []),
            ("playerEvidence", {}),
        ):
            with self.subTest(key=key, changed=changed):
                manifest, report = sample()
                report["runs"][0][key] = changed
                with self.assertRaisesRegex(ValueError, key):
                    recount(manifest, report)
        manifest, report = sample()
        del report["runs"][0]["playerEvidence"][0]["exitTick"]
        with self.assertRaisesRegex(ValueError, "exitTick"):
            recount(manifest, report)
        for key in ("exitTick", "tick"):
            with self.subTest(key=key):
                manifest, report = sample()
                evidence = report["runs"][0]["playerEvidence"][0]
                target = evidence if key == "exitTick" else evidence["branchInput"]
                target[key] = True
                with self.assertRaisesRegex(ValueError, key):
                    recount(manifest, report)

    def test_malformed_manifest_or_empty_report(self):
        manifest, report = sample()
        for invalid in ({}, {"fixtureId": manifest["fixtureId"], "contexts": []}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                recount(invalid, report)
        manifest["contexts"].append(manifest["contexts"][0])
        with self.assertRaisesRegex(ValueError, "duplicate contextId"):
            recount(manifest, report)
        manifest, report = sample()
        report["runs"].clear()
        with self.assertRaisesRegex(ValueError, "runs"):
            recount(manifest, report)

    def test_cli_status_codes_and_strict_json(self):
        script = Path(__file__).with_name("m3_fork.py")
        manifest, report = sample()
        manifest_json = json.dumps(manifest)
        valid = json.dumps(report)
        report["runs"][0]["playerEvidence"][0]["exitTick"] = None
        cases = [
            (manifest_json, valid, 0, "PASS"),
            (manifest_json, json.dumps(report), 1, "p0: exit"),
            (manifest_json, "", 2, "Expecting value"),
            (manifest_json, "{}", 2, "fixtureId"),
            (manifest_json, valid.replace('"seed": 42', '"seed": 42, "seed": 1', 1),
             2, "duplicate JSON key: seed"),
            (manifest_json.replace('"seed": 42', '"seed": 42, "seed": 1', 1), valid,
             2, "duplicate JSON key: seed"),
        ]
        for number in ("NaN", "Infinity", "-Infinity", "1e999"):
            cases.append((manifest_json, valid.replace('"distanceMeters": 30',
                                                       f'"distanceMeters": {number}', 1),
                          2, "non-finite"))

        with tempfile.TemporaryDirectory() as directory:
            manifest_file = Path(directory) / "manifest.json"
            report_file = Path(directory) / "report.json"
            for manifest_text, report_text, code, message in cases:
                with self.subTest(code=code, message=message):
                    manifest_file.write_text(manifest_text, encoding="utf-8")
                    report_file.write_text(report_text, encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-B", str(script), str(manifest_file), str(report_file)],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(json.loads(result.stdout)["status"], ("PASS", "FAIL", "ERROR")[code])
                    self.assertIn(message, result.stdout)


if __name__ == "__main__":
    unittest.main()
