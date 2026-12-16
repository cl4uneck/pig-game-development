"""B11: recount exported score tags against a separate plan and settings snapshot."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT / "tools/telemetry/export_session_log.py"
RECOUNT = ROOT / "tools/recount/m3_score_tag.py"

SETTINGS = {
    "base_escape_score": 140,
    "stage_mult": {"stage1": 1},
    "death_score_factor": 0.45,
    "breed_mult": {"breed.alpha": 1, "breed.beta": 1.2},
    "generation_mult": 1,
    "trait_mult": 1,
}
MANIFEST = [
    {"seed": seed, "breed": breed, "outcome": outcome, "stage": 1}
    for breed in ("breed.alpha", "breed.beta")
    for seed, outcome in ((101, "escape"), (102, "death"))
]


def score_event(seed, breed, outcome, multiplier, factor, score):
    return {
        "event": "run_score_tag",
        "testSessionId": "fixture-b11",
        "testerSlot": "tester-01",
        "gameVersion": "fd88f4fea2a31d683cd9f30d288212f0a4add9cc",
        "tUtc": "2026-12-12T10:00:00.000Z",
        "seed": seed,
        "breed": breed,
        "stage": 1,
        "outcome": outcome,
        "raw_score": score,
        "tag": {
            "stage": 1,
            "outcome": outcome,
            "base_escape_score": 140,
            "stage_mult": 1,
            "outcome_factor": factor,
            "breed_mult": multiplier,
            "generation_mult": 1,
            "trait_mult": 1,
            "total_player_mult": multiplier,
            "stage_clear_bonus": 0,
            "full_path_bonus": 0,
            "raw_score": score,
        },
    }


class ExportScoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.events = [
            score_event(101, "breed.alpha", "escape", 1, 1, 140),
            score_event(102, "breed.alpha", "death", 1, 0.45, 63),
            score_event(101, "breed.beta", "escape", 1.2, 1, 168),
            score_event(102, "breed.beta", "death", 1.2, 0.45, 75.6),
        ]

    def cli(self, script, *args, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", script, *args], cwd=self.directory,
            capture_output=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def export_runs(self):
        source = self.directory / "synthetic-raw.jsonl"
        output = self.directory / "fixture-export.jsonl"
        labels = self.directory / "labels.txt"
        labels.write_text("fixture-private-name\n", encoding="utf-8")
        source.write_text("".join(json.dumps(e) + "\n" for e in self.events), encoding="utf-8")
        self.cli(EXPORT, source, "--labels", labels, "--out", output)
        self.cli(EXPORT, output, "--labels", labels, "--check")
        runs = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["event"] for row in runs], ["run_score_tag"] * 4)
        return runs

    def recount(self, runs, expected):
        report = self.directory / "report.json"
        settings = self.directory / "settings.json"
        report.write_text(json.dumps({"manifest": MANIFEST, "runs": runs}), encoding="utf-8")
        settings.write_text(json.dumps(SETTINGS), encoding="utf-8")
        return self.cli(RECOUNT, report, settings, expected=expected)

    def test_both_breeds_and_outcomes_preserve_unrounded_scores(self):
        runs = self.export_runs()
        tag = runs[3]["tag"]
        self.assertEqual(tag["breed_mult"], 1.2)
        self.assertEqual(tag["total_player_mult"], 1.2)
        self.assertEqual(tag["outcome_factor"], 0.45)
        self.assertEqual(runs[3]["raw_score"], 75.6)
        self.assertEqual(tag["raw_score"], 75.6)
        result = self.recount(runs, expected=0)
        self.assertEqual(result, {"status": "PASS", "checked_runs": 4, "reasons": []})

    def test_rounded_tag_passes_export_but_fails_recount(self):
        self.events[3]["tag"]["raw_score"] = 76
        runs = self.export_runs()
        self.assertEqual(runs[3]["raw_score"], 75.6)
        self.assertEqual(runs[3]["tag"]["raw_score"], 76)
        result = self.recount(runs, expected=1)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["checked_runs"], 4)
        self.assertEqual(len(result["reasons"]), 1)
        self.assertIn("runs[3].tag.raw_score", result["reasons"][0])
