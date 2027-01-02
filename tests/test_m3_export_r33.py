"""Р33: сверка очищенного журнала с отдельным протоколом ведущего."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BUILD = "0123456789abcdef0123456789abcdef01234567"
SESSION = "s-1"
TESTER = "tester-03"


def event(kind, run, time, slot=TESTER, session=SESSION):
    return {
        "testSessionId": session, "testerSlot": slot, "gameVersion": BUILD,
        "event": kind, "runNumber": run, "tUtc": f"2026-12-12T{time}.000Z",
    }


def control_round():
    """Два зачёта, два отказа и участник, чьи события берём из экспорта."""
    roster = [f"tester-{i:02}" for i in range(1, 6)]
    observed = {
        "run1_completed": True, "run2_completed": True,
        "personal_initiative": True, "initiative_at": 5300,
        "run3_requested_by_tester": True, "run3_not_solicited": True,
        "run3_not_save_loaded": True, "run3_not_sibling": True,
        "ready_confirmed": True, "coop_independent": True,
        "requested_by_tester": True, "lead_declined_to_solicit": True,
    }
    credited = dict(observed, started_at=0, run3_started=True,
                    run3_control_granted=True, run3_control_at=5350)
    return {
        "build_sha": BUILD, "roster": roster,
        "frozen_before_start": True, "neutral_lead_script": True,
        "criteria_frozen_before_start": True, "decisions_recorded_before_count": True,
        "technical": {"recorded_before_count": True},
        "criteria": {
            "c1_valid_layouts": True, "c2_bot_routes": True, "c3_headless_speed": True,
            "c4_save_roundtrip": True,
            "c5_b5": {"designated_sessions": 12, "successful_sessions": 11},
            "c6_host_frame_ms": 16.7, "c7_no_hardcoded_strings": True,
            "c7_locale_en_ru_complete": True,
        },
        "slots": [
            dict(credited, slot=roster[0]), dict(credited, slot=roster[1]),
            dict(observed, slot=TESTER),
            {"slot": roster[3], "started_at": 0, "personal_initiative": False},
            {"slot": roster[4], "started_at": 0, "personal_initiative": False},
        ],
    }


class ExportR33Tests(unittest.TestCase):
    def recount(self, third_control):
        events = [
            event("run_started", 1, "10:00:00"),
            event("control_granted", 1, "10:00:20"),
            event("control_granted", 1, "10:00:30"),
            event("run_started", 3, "11:30:00"),
            third_control,
        ]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            raw, clean = folder / "raw.jsonl", folder / "export.jsonl"
            labels = folder / "labels.txt"
            labels.write_text("synthetic-alias\n", encoding="utf-8")
            raw.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
            export = subprocess.run(
                [sys.executable, "-B", ROOT / "tools/telemetry/export_session_log.py",
                 raw, "--labels", labels, "--out", clean],
                capture_output=True, text=True, encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(export.returncode, 0, export.stdout + export.stderr)
            rows = [json.loads(line) for line in clean.read_text("ascii").splitlines()]
            self.assertEqual(rows, events)

            # Время протокола задано в секундах от 10:00 UTC.
            origin = datetime.fromisoformat("2026-12-12T10:00:00+00:00")
            times = {}
            for row in rows:
                if row["testSessionId"] == SESSION and row["testerSlot"] == TESTER:
                    stamp = datetime.fromisoformat(row["tUtc"].replace("Z", "+00:00"))
                    seconds = int((stamp - origin).total_seconds())
                    times.setdefault((row["event"], row["runNumber"]), seconds)

            round_data = control_round()
            subject = next(s for s in round_data["slots"] if s["slot"] == TESTER)
            subject["started_at"] = times["control_granted", 1]
            subject["run3_started"] = ("run_started", 3) in times
            subject["run3_control_granted"] = ("control_granted", 3) in times
            if subject["run3_control_granted"]:
                subject["run3_control_at"] = times["control_granted", 3]

            protocol = folder / "protocol.json"
            protocol.write_text(json.dumps({"schema_version": 1, "rounds": [round_data]}),
                                encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-B", ROOT / "tools/recount/m3_r33.py", protocol, "--json"],
                capture_output=True, text=True, encoding="utf-8",
                timeout=60,
            )

    def test_control_window(self):
        for time, seconds, summary, verdict, code in (
            ("11:30:20", 5400, "3/5", "pass", None),
            ("11:30:21", 5401, "2/5", "fail", "window.exceeded"),
        ):
            with self.subTest(seconds=seconds):
                run = self.recount(event("control_granted", 3, time))
                self.assertEqual(run.returncode, 0, run.stderr)
                result = json.loads(run.stdout)["rounds"][0]
                self.assertEqual((result["summary"], result["verdict"]), (summary, verdict))
                row = next(r for r in result["rows"] if r["slot"] == TESTER)
                self.assertEqual(row["window_seconds"], seconds)
                self.assertEqual(row["credited"], code is None)
                self.assertEqual(row["code"], code)

    def test_foreign_control_cannot_fill_missing_time(self):
        for foreign in ({"slot": "tester-02"}, {"session": "s-2"}):
            with self.subTest(**foreign):
                run = self.recount(event("control_granted", 3, "11:30:20", **foreign))
                self.assertEqual(run.returncode, 1, run.stdout)
                self.assertIn("run3_control_at: required when the third run started", run.stderr)
