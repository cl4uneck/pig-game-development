"""Целостность JSON-отчёта CLI модели цикла (2.15.7)."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

MODEL = Path(__file__).resolve().parents[1] / "tools" / "cycle_model.py"


def summary_digest(summary):
    canonical = json.dumps(summary, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class CycleReportDigestTests(unittest.TestCase):
    def run_report(self, *options):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "nested" / "reports" / "cycle.json"
            result = subprocess.run(
                [
                    sys.executable, str(MODEL),
                    "--seeds", "3", "--base-seed", "41",
                    "--policies", "P1_early_stage1", "--breeds", "pot_bellied",
                    "--format", "json", "--json-out", str(output), *options,
                ],
                capture_output=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report, json.loads(result.stdout))
            self.assertEqual(report["result_hash"], summary_digest(report["summary"]))
            return report

    def test_include_runs_preserves_summary_and_digest(self):
        compact = self.run_report()
        detailed = self.run_report("--include-runs")
        self.assertNotIn("runs", compact)
        self.assertCountEqual([run["seed"] for run in detailed["runs"]], [41, 42, 43])
        self.assertEqual(compact["summary"], detailed["summary"])
        self.assertEqual(compact["result_hash"], detailed["result_hash"])

    def test_changed_summary_number_invalidates_digest(self):
        report = self.run_report()
        changed = deepcopy(report["summary"])
        changed[0]["runs"] += 1
        self.assertNotEqual(summary_digest(changed), report["result_hash"])
