"""Integration coverage for nested §9 identifiers at the M3 publication boundary."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[1] / "tools" / "telemetry"
EXPORT = TOOLS / "export_session_log.py"
VALIDATE = TOOLS / "validate_session_log.py"
STEAM_ID = "76561197960265728"


def mixed_events():
    common = {
        "testSessionId": "s-1", "testerSlot": "tester-01", "gameVersion": "a" * 40,
        "tUtc": "2026-12-12T10:00:00.000Z", "contentVersion": "c1",
    }
    return [
        {
            **common, "event": "fork_branch_chosen", "seed": 7, "layoutId": "layout-a",
            "profileId": "profile-a", "farmMemoryId": "mem-0", "branchId": "yard",
            "routeIds": ["route-z", "route-a"], "distanceMeters": 18.5,
            "guardExposureSeconds": 0, "outcome": "pass", "errors": [],
        },
        {
            **common, "event": "countermeasure_applied", "runSeed": 7, "stageId": "stage1",
            "slots": [
                {"slotId": "slot-2", "variationId": "welded_gap"},
                {"slotId": "slot-1", "variationId": "locked_gate"},
            ],
            "conditions": [
                {"id": "welded_gap", "params": {"slotId": "slot-2"}},
                {"id": "locked_gate", "params": {"slotId": "slot-1"}},
            ],
        },
    ]


class NestedPrivacyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "synthetic-raw.jsonl"
        self.output = self.root / "fixture-export.jsonl"
        self.labels = self.root / "labels.txt"
        self.labels.write_text("synthetic-alias\n", encoding="utf-8")

    def write_events(self, events):
        self.source.write_text("".join(json.dumps(row) + "\n" for row in events), encoding="utf-8")

    def run_cli(self, expected, *args):
        result = subprocess.run([sys.executable, "-B", *args], capture_output=True, timeout=60)
        for stream in (result.stdout, result.stderr):
            self.assertFalse(STEAM_ID.encode() in stream, "CLI disclosed the synthetic identifier")
        self.assertEqual(result.returncode, expected)
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def test_mixed_export_preserves_nested_order_and_values(self):
        events = mixed_events()
        self.write_events(events)
        self.run_cli(0, EXPORT, self.source, "--labels", self.labels, "--out", self.output)
        exported = [json.loads(line) for line in self.output.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(exported, events)
        self.run_cli(0, EXPORT, self.output, "--labels", self.labels, "--check")

    def test_schema_accepts_but_export_blocks_nested_steam_id(self):
        for field in ("routeIds", "conditions.params.slotId"):
            with self.subTest(field=field):
                events = mixed_events()
                if field == "routeIds":
                    events[0]["routeIds"][1] = STEAM_ID
                else:
                    events[1]["conditions"][1]["params"]["slotId"] = STEAM_ID
                self.write_events(events)
                validation = self.run_cli(0, VALIDATE, self.source)
                self.assertEqual(validation["errors"], 0)
                self.assertEqual(validation["files"][0]["lines"], 2)
                report = self.run_cli(1, EXPORT, self.source, "--labels", self.labels, "--out", self.output)
                self.assertEqual(report, {"steam_id": 1})
                self.assertEqual(set(self.root.iterdir()), {self.source, self.labels})
