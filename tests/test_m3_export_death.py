"""R34 death records across M3 export and verification."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "tools/telemetry/export_session_log.py"
FIELDS = ("testSessionId", "testerSlot", "runNumber", "deathReason", "stage", "deathScore")
DEATHS = [
    ("s-2", "tester-01", 1, "fall", 1, 0),
    ("s-2", "host", 1, "hunger", 3, 12.5),
    ("s-2", "tester-01", 2, "caught", 4, 17),
    ("s-1", "host", 1, "fall", 2, 3.25),
]


class DeathExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "raw.jsonl"
        self.output = self.root / "export.jsonl"
        self.labels = self.root / "labels.txt"
        self.labels.write_text("fixture-private-session\n", encoding="utf-8")

    def write_deaths(self, rows):
        with self.source.open("w", encoding="utf-8") as stream:
            for index, row in enumerate(rows):
                event = dict(zip(FIELDS, row))
                event.update(event="pig_died", gameVersion="1.0.0",
                             tUtc=f"2026-12-12T10:00:0{index}.000Z",
                             sessionId="fixture-private-session")
                print(json.dumps(event), file=stream)

    def cli(self, *args, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", str(CLI), *args, "--labels", self.labels],
            cwd=self.root, capture_output=True, text=True, timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def assert_deaths(self):
        rows = []
        for line in self.output.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            self.assertEqual(event["event"], "pig_died")
            self.assertNotIn("sessionId", event)
            rows.append(tuple(event[key] for key in FIELDS))
        self.assertEqual(rows, DEATHS)

    def test_order_and_scores_survive_export_and_check(self):
        self.write_deaths(DEATHS)
        self.cli(self.source, "--out", self.output)
        self.assert_deaths()
        self.cli(self.output, "--check")
        self.assert_deaths()

    def test_negative_score_blocks_entire_batch(self):
        rows = DEATHS.copy()
        rows[1] = (*rows[1][:-1], -0.25)
        self.write_deaths(rows)
        report = self.cli(self.source, "--out", self.output, expected=1)
        self.assertEqual(report, {"invalid_value": 1})
        self.assertEqual(set(self.root.iterdir()), {self.source, self.labels})
