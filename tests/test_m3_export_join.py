"""B5: пересчёт первого входа по клиентскому экспорту M3."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[1] / "tools"
EXPORT = TOOLS / "telemetry/export_session_log.py"
RECOUNT = TOOLS / "recount/m3_first_join.py"
SESSION = "fixture-session-ok"
SLOT = "tester-01"
ATTEMPT = "fixture-attempt-01"


def utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class ExportJoinTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def cli(self, expected, *args):
        run = subprocess.run(
            [sys.executable, "-B", *args], cwd=self.folder,
            capture_output=True, text=True, timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(run.returncode, expected, run.stdout + run.stderr)
        return run.stdout

    def check_join(self, started, expected_ms, *, confirmed, expected_code):
        common = {
            "testSessionId": SESSION, "testerSlot": SLOT, "attemptId": ATTEMPT,
            "gameVersion": "52dd55bc682d6ca60e72e1e5516149510f8e16e5",
            "joinMode": "direct", "joinMethod": "ip",
        }
        press = "2026-12-12T10:00:01.000Z"
        events = [
            dict(common, event="connect_attempt", tUtc=press, tPressUtc=press),
            dict(common, event="connect_attempt", tUtc="2026-12-12T10:00:11.000Z",
                 tPressUtc=press),
            dict(common, event="connect_result", tUtc="2026-12-12T10:00:21.000Z",
                 outcome="ok", reason="connected", connectMs=20_000),
            dict(common, event="net_play_started", tUtc=started, tick=1),
        ]
        source = self.folder / "raw.jsonl"
        labels = self.folder / "labels.txt"
        output = self.folder / "fixture-export.jsonl"
        source.write_text("".join(json.dumps(row) + "\n" for row in events), encoding="utf-8")
        labels.write_text("fixture-private-name\n", encoding="utf-8")
        self.cli(0, EXPORT, source, "--labels", labels, "--out", output)

        rows = [json.loads(line) for line in output.read_text("utf-8").splitlines()]
        self.assertEqual([row["event"] for row in rows], [
            "connect_attempt", "connect_attempt", "connect_result", "net_play_started",
        ])
        first, retry, result, play = rows
        key = {field: first[field] for field in ("testSessionId", "testerSlot", "attemptId")}
        for row in (retry, result, play):
            self.assertEqual({field: row[field] for field in key}, key)
        self.assertEqual(first["tPressUtc"], retry["tPressUtc"])
        self.assertLess(utc(first["tPressUtc"]), utc(retry["tUtc"]))
        elapsed = utc(play["tUtc"]) - utc(first["tPressUtc"])
        self.assertEqual(elapsed, timedelta(milliseconds=expected_ms))

        # Одно ручное нажатие. Расписание, помощь и сверка хоста — отдельные источники.
        host = {"testSessionId": SESSION, "testerSlot": SLOT, "attemptId": ATTEMPT}
        report = {
            "sessions": [{"testSessionId": SESSION, "testerSlots": [SLOT]}],
            "attempts": [dict(key, manualAttempt=1, assisted=False,
                              netPlayStartedMs=elapsed // timedelta(milliseconds=1))],
            "hostConfirmations": [host] if confirmed else [],
        }
        path = self.folder / "report.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        verdict = self.cli(expected_code, RECOUNT, path)
        self.assertTrue(verdict.startswith("PASS: 1/1 " if expected_code == 0 else "FAIL: 0/1 "), verdict)

    def test_retry_at_limit(self):
        self.check_join("2026-12-12T10:00:31.000Z", 30_000, confirmed=True, expected_code=0)

    def test_retry_does_not_restart_timer(self):
        self.check_join("2026-12-12T10:00:31.001Z", 30_001, confirmed=True, expected_code=1)

    def test_missing_host_confirmation_at_limit(self):
        self.check_join("2026-12-12T10:00:31.000Z", 30_000, confirmed=False, expected_code=1)
