"""B9: carry memory and the G2 substitution through the real M3 CLIs."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT / "tools/telemetry/export_session_log.py"
RECOUNT = ROOT / "tools/recount/m3_countermeasure.py"


def baseline():
    """Independent synthetic G1 and no-tag control, never copied from G2."""
    return {
        "runSeed": 4242, "contentVersion": "m3.0", "stageId": "stage.farm_1",
        "slots": [
            {"slotId": "fence_gap", "variationId": "greybox"},
            {"slotId": "gate", "variationId": "gate_latch"},
        ],
        "conditions": [],
    }


class ExportMemoryTests(unittest.TestCase):
    def run_cli(self, script, *args, expected=0):
        run = subprocess.run(
            [sys.executable, "-B", str(script), *args],
            capture_output=True, text=True, timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(run.returncode, expected, (run.stdout, run.stderr))
        return json.loads(run.stdout)

    def export_and_recount(self, slot_id, expected):
        common = {
            "testSessionId": "fixture-memory", "testerSlot": "host",
            "gameVersion": "52dd55bc682d6ca60e72e1e5516149510f8e16e5",
        }
        memory = {
            **common, "event": "memory_observed", "tUtc": "2026-12-12T10:00:00.000Z",
            "escape_tag": "tag.passage.narrow_gap", "runNumber": 2,
        }
        applied = {
            **common, "event": "countermeasure_applied", "tUtc": "2026-12-12T10:00:01.000Z",
            "runSeed": 4242, "contentVersion": "m3.0", "stageId": "stage.farm_1",
            "slots": [
                {"slotId": "fence_gap", "variationId": "welded_gap"},
                {"slotId": "gate", "variationId": "gate_latch"},
            ],
            "conditions": [
                {"id": "countermeasure.welded_gap_v1", "params": {"slotId": slot_id}},
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = root / "raw.jsonl"
            labels = root / "labels.txt"
            output = root / "fixture-export.jsonl"
            report = root / "recount.json"
            labels.write_text("fixture-private-name\n", encoding="utf-8")
            raw.write_text("".join(json.dumps(event) + "\n" for event in (memory, applied)),
                           encoding="utf-8")
            self.run_cli(EXPORT, raw, "--labels", labels, "--out", output)
            events = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(events, [memory, applied])

            observed, g2 = events
            # The session log carries neither the control nor the validator results.
            data = {
                "memory": {key: observed[key] for key in ("escape_tag", "runNumber")},
                "descriptors": [baseline(), {key: g2[key] for key in (
                    "runSeed", "contentVersion", "stageId", "slots", "conditions"
                )}],
                "controlRun": baseline(),
                "validators": {"l1": True, "l3_solo": True, "l3_coop": True},
            }
            report.write_text(json.dumps(data), encoding="utf-8")
            return self.run_cli(RECOUNT, report, expected=expected)

    def test_welded_gap_passes(self):
        result = self.export_and_recount("fence_gap", expected=0)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["targetSlot"], "fence_gap")
        self.assertEqual(result["differingSlots"], ["fence_gap"])
        self.assertEqual(result["reasons"], [])

    def test_existing_but_unchanged_slot_fails_only_at_recount(self):
        result = self.export_and_recount("gate", expected=1)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["targetSlot"], "gate")
        self.assertEqual(result["differingSlots"], ["fence_gap"])
        self.assertTrue(any("not only target 'gate'" in reason for reason in result["reasons"]),
                        result["reasons"])
