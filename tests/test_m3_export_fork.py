"""B8 integration from synthetic session JSONL through the real M3 exporter."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    from tools.recount.m3_fork import recount
    from tools.recount.test_m3_fork import sample
finally:
    sys.path.pop(0)


RUN_FIELDS = (
    "seed", "layoutId", "profileId", "farmMemoryId", "contentVersion", "gameVersion",
    "branchId", "routeIds", "distanceMeters", "guardExposureSeconds", "outcome", "errors",
)


class ForkExportTests(unittest.TestCase):
    def setUp(self):
        # Keep the B8 plan, roster and recorded inputs independent of telemetry.
        self.manifest, self.report = sample()
        self.events = []
        for index, run in enumerate(self.report["runs"]):
            event = {key: run.pop(key) for key in RUN_FIELDS}
            event.update(
                event="fork_branch_chosen", testSessionId=f"s-{index}",
                testerSlot="tester-01", tUtc="2026-12-12T10:00:00.000Z",
                guardExposureSeconds=index + 0.125,
            )
            self.events.append(event)

    def export_and_recount(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "raw.jsonl"
            output = Path(directory) / "export.jsonl"
            labels = Path(directory) / "labels.txt"
            labels.write_text("synthetic-alias\n", encoding="utf-8")
            source.write_text("".join(json.dumps(e) + "\n" for e in self.events), encoding="utf-8")
            cli = subprocess.run(
                [sys.executable, "-B", str(ROOT / "tools/telemetry/export_session_log.py"),
                 source, "--labels", labels, "--out", output],
                capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertEqual(cli.returncode, 0, (cli.stdout, cli.stderr))
            exported = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]

        self.assertEqual(exported, self.events)
        for run, event in zip(self.report["runs"], exported):
            run.update({key: event[key] for key in RUN_FIELDS})
        return recount(self.manifest, self.report)

    def test_both_branches_in_every_context(self):
        result = self.export_and_recount()
        self.assertEqual(result["status"], "PASS", result["reasons"])
        self.assertEqual(result["contexts"], 12)
        self.assertEqual(
            [(m["branchId"], m["distanceMeters"], m["guardExposureSeconds"])
             for m in result["measurements"]],
            [(e["branchId"], e["distanceMeters"], e["guardExposureSeconds"])
             for e in self.events],
        )

    def test_one_failed_branch_survives_valid_export(self):
        self.events[1]["outcome"] = "fail"
        result = self.export_and_recount()
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(len(result["reasons"]), 1)
        self.assertIn("yard): outcome 'fail'", result["reasons"][0])

    def test_exported_branch_cannot_replace_missing_input(self):
        self.report["runs"][0]["playerEvidence"][0]["branchInput"] = None
        result = self.export_and_recount()
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("p0: gameplay input did not select service", result["reasons"][0])

    def test_fractional_distance_and_error_ids_survive_export(self):
        self.events[0].update(distanceMeters=30.25, errors=["err.a", "err.b"])
        result = self.export_and_recount()
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["measurements"][0]["distanceMeters"], 30.25)
        self.assertTrue(any("errors array is not empty" in r for r in result["reasons"]))
