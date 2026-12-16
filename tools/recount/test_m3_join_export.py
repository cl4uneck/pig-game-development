import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m3_join_export import main

SCRIPT = Path(__file__).with_name("m3_join_export.py")
FIRST_JOIN = Path(__file__).with_name("m3_first_join.py")
BASE = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc)
VERSION = "52dd55bc682d6ca60e72e1e5516149510f8e16e5"


def stamp(ms):
    value = BASE + timedelta(milliseconds=ms)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


def row(event, session, slot, ms, **fields):
    common = {"event": event, "testSessionId": session, "testerSlot": slot,
              "gameVersion": VERSION, "tUtc": stamp(ms)}
    if event != "session_created" and event != "players_joined":
        common.update(joinMode="direct", joinMethod="ip")
    return {**common, **fields}


def attempt(session, slot, attempt_id, press, *, retries=(), started=None, outcome="ok"):
    """События одной попытки; started — миллисекунды от нажатия, None — старта нет."""
    rows = [row("connect_attempt", session, slot, press, attemptId=attempt_id, tPressUtc=stamp(press))]
    for later in retries:
        rows.append(row("connect_attempt", session, slot, press + later,
                        attemptId=attempt_id, tPressUtc=stamp(press)))
    reason = "connected" if outcome == "ok" else "transport_timeout"
    rows.append(row("connect_result", session, slot, press + 500, attemptId=attempt_id,
                    outcome=outcome, reason=reason, connectMs=500))
    if started is not None:
        rows.append(row("net_play_started", session, slot, press + started, attemptId=attempt_id, tick=1))
    return rows


def key(session, slot, attempt_id):
    return {"testSessionId": session, "testerSlot": slot, "attemptId": attempt_id}


def host_noise(session):
    # Хост пишет собственный attemptId: он не сопоставляется с клиентским.
    return [
        row("session_created", session, "host", 0, joinMode="direct", joinMethod="ip"),
        row("players_joined", session, "host", 900, joinMode="direct", joinMethod="ip", playerCount=2),
        row("net_play_started", session, "host", 1_000, attemptId="a-01", tick=1),
    ]


# Независимый ручной расчёт: (сессия, слот) -> [(attemptId, нажатие, старт или None)].
PLAN = {
    "s1": {"tester-01": [("a-01", 1_000, 12_000, (10_000, 20_000))],
           "tester-02": [("a-01", 3_000, 30_000, ())]},
    "s2": {"tester-01": [("a-01", 1_000, None, ()), ("a-02", 60_000, 8_000, ())]},
    "s3": {"tester-01": [("a-01", 1_000, 10_000, ())]},
    "s5": {"tester-01": [("a-01", 1_000, 5_000, ())]},
}
ASSIGNED = {"s1": ["tester-01", "tester-02"], "s2": ["tester-01"], "s3": ["tester-01"],
            "s4": ["tester-01"], "s5": ["tester-01"]}
ASSISTED = {("s5", "tester-01", "a-01")}
CONFIRMED = {("s1", "tester-01", "a-01"), ("s1", "tester-02", "a-01"),
             ("s2", "tester-01", "a-02"), ("s5", "tester-01", "a-01")}


class JoinExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def events(self):
        rows = []
        for session, slots in PLAN.items():
            rows += host_noise(session)
            for slot, attempts in slots.items():
                for attempt_id, press, started, retries in attempts:
                    outcome = "ok" if started is not None else "timeout"
                    rows += attempt(session, slot, attempt_id, press, started=started,
                                    retries=retries, outcome=outcome)
        # Клиент вне назначенного состава.
        rows += attempt("s1", "tester-09", "a-01", 2_000, started=1_000)
        return rows

    def labels(self):
        every = [(s, c, a) for s, slots in PLAN.items() for c, atts in slots.items() for a, *_ in atts]
        every.append(("s1", "tester-09", "a-01"))
        return {
            "assistance": [dict(key(*item), assisted=item in ASSISTED) for item in every],
            "hostConfirmations": [key(*item) for item in sorted(CONFIRMED)],
        }

    def write(self, name, value, lines=False):
        path = self.folder / name
        if lines:
            path.write_text("".join(json.dumps(item) + "\n" for item in value), encoding="utf-8")
        else:
            path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def run_cli(self, events=None, labels=None, sessions=None, split=1):
        events = self.events() if events is None else events
        labels = self.labels() if labels is None else labels
        sessions = [{"testSessionId": s, "testerSlots": slots} for s, slots in ASSIGNED.items()] \
            if sessions is None else sessions
        logs = [self.write(f"log{i}.jsonl", events[i::split], lines=True) for i in range(split)]
        args = ["--sessions", str(self.write("sessions.json", {"sessions": sessions})),
                "--labels", str(self.write("labels.json", labels)),
                "--out", str(self.folder / "report.json"), *map(str, logs)]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(args)
        return code, out.getvalue(), err.getvalue()

    def report(self):
        return json.loads((self.folder / "report.json").read_text(encoding="utf-8"))

    def by_key(self, report):
        return {(r["testSessionId"], r["testerSlot"], r["attemptId"]): r for r in report["attempts"]}

    def first_join(self):
        return subprocess.run([sys.executable, "-B", str(FIRST_JOIN), str(self.folder / "report.json")],
                              capture_output=True, text=True, timeout=30)

    def test_cohort_matches_independent_recount(self):
        code, out, err = self.run_cli()
        self.assertEqual((code, err), (0, ""), err)
        report = self.report()
        expected = {(s, c, a): (number, started)
                    for s, slots in PLAN.items() for c, atts in slots.items()
                    for number, (a, _, started, _) in enumerate(atts, 1)}
        rows = self.by_key(report)
        self.assertEqual(len(report["attempts"]), len(expected))
        self.assertEqual({k: (r["manualAttempt"], r["netPlayStartedMs"]) for k, r in rows.items()}, expected)
        self.assertEqual(report["sessions"],
                         [{"testSessionId": s, "testerSlots": slots} for s, slots in ASSIGNED.items()])
        self.assertEqual(len(report["sessions"]), 5)
        # Одна успешная сессия из пяти: s1. s2 — успех только со второго нажатия, s3 без
        # подтверждения, s4 без журналов, s5 с помощью.
        self.assertIn("6 attempts, 5 assigned sessions, 1 succeeded", out)
        self.assertIn("1 unassigned attempts excluded", out)
        run = self.first_join()
        self.assertEqual((run.returncode, run.stdout.strip()),
                         (1, "FAIL: 1/5 assigned sessions succeeded (threshold: 90%)"), run.stderr)

    def test_shuffled_and_split_logs_give_same_report(self):
        self.assertEqual(self.run_cli()[0], 0)
        baseline = self.report()
        events = self.events()
        random.Random(7).shuffle(events)
        self.assertEqual(self.run_cli(events=events, split=3)[0], 0)
        self.assertEqual(self.report(), baseline)

    def test_same_attempt_id_for_different_clients_stays_separate(self):
        self.assertEqual(self.run_cli()[0], 0)
        rows = self.by_key(self.report())
        self.assertEqual(rows[("s1", "tester-01", "a-01")]["netPlayStartedMs"], 12_000)
        self.assertEqual(rows[("s1", "tester-02", "a-01")]["netPlayStartedMs"], 30_000)

    def test_auto_retry_counts_once_and_keeps_first_press(self):
        self.assertEqual(self.run_cli()[0], 0)
        rows = self.by_key(self.report())
        self.assertEqual(rows[("s1", "tester-01", "a-01")]["manualAttempt"], 1)
        self.assertEqual(rows[("s1", "tester-01", "a-01")]["netPlayStartedMs"], 12_000)
        self.assertEqual(sum(r["testSessionId"] == "s1" and r["testerSlot"] == "tester-01"
                             for r in self.report()["attempts"]), 1)

    def test_new_press_is_a_separate_numbered_attempt(self):
        self.assertEqual(self.run_cli()[0], 0)
        rows = self.by_key(self.report())
        self.assertEqual(rows[("s2", "tester-01", "a-01")]["manualAttempt"], 1)
        self.assertIsNone(rows[("s2", "tester-01", "a-01")]["netPlayStartedMs"])
        self.assertEqual(rows[("s2", "tester-01", "a-02")]["manualAttempt"], 2)
        self.assertEqual(rows[("s2", "tester-01", "a-02")]["netPlayStartedMs"], 8_000)

    def test_attempt_order_follows_press_time_not_attempt_id_or_file_order(self):
        events = (attempt("s1", "tester-01", "z-late", 90_000, started=2_000)
                  + attempt("s1", "tester-01", "a-early", 1_000, started=None, outcome="fail"))
        sessions = [{"testSessionId": "s1", "testerSlots": ["tester-01"]}]
        labels = {"assistance": [dict(key("s1", "tester-01", a), assisted=False) for a in ("z-late", "a-early")],
                  "hostConfirmations": [key("s1", "tester-01", "z-late")]}
        self.assertEqual(self.run_cli(events=events, labels=labels, sessions=sessions)[0], 0)
        rows = self.by_key(self.report())
        self.assertEqual(rows[("s1", "tester-01", "a-early")]["manualAttempt"], 1)
        self.assertEqual(rows[("s1", "tester-01", "z-late")]["manualAttempt"], 2)
        self.assertEqual(self.first_join().returncode, 1)

    def test_time_is_from_press_not_connect_ms_and_boundary_passes(self):
        events = attempt("s1", "tester-01", "a-01", 1_000, retries=(15_000,), started=30_000)
        sessions = [{"testSessionId": "s1", "testerSlots": ["tester-01"]}]
        labels = {"assistance": [dict(key("s1", "tester-01", "a-01"), assisted=False)],
                  "hostConfirmations": [key("s1", "tester-01", "a-01")]}
        self.assertEqual(self.run_cli(events=events, labels=labels, sessions=sessions)[0], 0)
        self.assertEqual(self.report()["attempts"][0]["netPlayStartedMs"], 30_000)
        run = self.first_join()
        self.assertEqual((run.returncode, run.stdout.strip()),
                         (0, "PASS: 1/1 assigned sessions succeeded (threshold: 90%)"))

    def test_one_millisecond_over_limit_fails_in_real_recount(self):
        events = attempt("s1", "tester-01", "a-01", 1_000, started=30_001)
        sessions = [{"testSessionId": "s1", "testerSlots": ["tester-01"]}]
        labels = {"assistance": [dict(key("s1", "tester-01", "a-01"), assisted=False)],
                  "hostConfirmations": [key("s1", "tester-01", "a-01")]}
        self.assertEqual(self.run_cli(events=events, labels=labels, sessions=sessions)[0], 0)
        self.assertEqual(self.first_join().returncode, 1)

    def test_host_attempt_id_never_confirms_or_assists(self):
        # attemptId хоста совпадает с клиентским a-01, но подтверждений в разметке нет.
        labels = self.labels()
        labels["hostConfirmations"] = []
        self.assertEqual(self.run_cli(labels=labels)[0], 0)
        report = self.report()
        self.assertEqual(report["hostConfirmations"], [])
        self.assertIn("0 succeeded", self.run_cli(labels=labels)[1])
        self.assertTrue(any(r["assisted"] for r in report["attempts"]))
        self.assertEqual([r["assisted"] for r in report["attempts"]
                          if (r["testSessionId"], r["testerSlot"], r["attemptId"]) in ASSISTED], [True])

    def test_missing_assistance_label_is_an_error_not_false(self):
        labels = self.labels()
        labels["assistance"].pop(0)
        code, out, err = self.run_cli(labels=labels)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no assistance label", err)
        self.assertFalse((self.folder / "report.json").exists())

    def test_session_without_logs_stays_in_denominator(self):
        events = attempt("s1", "tester-01", "a-01", 1_000, started=5_000)
        sessions = [{"testSessionId": "s1", "testerSlots": ["tester-01"]},
                    {"testSessionId": "s2", "testerSlots": ["tester-01", "tester-02"]}]
        labels = {"assistance": [dict(key("s1", "tester-01", "a-01"), assisted=False)],
                  "hostConfirmations": [key("s1", "tester-01", "a-01")]}
        self.assertEqual(self.run_cli(events=events, labels=labels, sessions=sessions)[0], 0)
        self.assertEqual(self.report()["sessions"], sessions)
        run = self.first_join()
        self.assertEqual((run.returncode, run.stdout.strip()),
                         (1, "FAIL: 1/2 assigned sessions succeeded (threshold: 90%)"))

    def test_every_assigned_client_must_succeed(self):
        events = (attempt("s1", "tester-01", "a-01", 1_000, started=5_000)
                  + attempt("s1", "tester-02", "a-01", 1_000, started=None, outcome="timeout"))
        sessions = [{"testSessionId": "s1", "testerSlots": ["tester-01", "tester-02"]}]
        labels = {"assistance": [dict(key("s1", c, "a-01"), assisted=False) for c in ("tester-01", "tester-02")],
                  "hostConfirmations": [key("s1", c, "a-01") for c in ("tester-01", "tester-02")]}
        self.assertEqual(self.run_cli(events=events, labels=labels, sessions=sessions)[0], 0)
        self.assertEqual(self.first_join().returncode, 1)

    def test_unmatched_confirmation_is_counted_and_dropped(self):
        labels = self.labels()
        labels["hostConfirmations"].append(key("s4", "tester-01", "a-01"))
        code, out, _ = self.run_cli(labels=labels)
        self.assertEqual(code, 0)
        self.assertIn("1 unmatched confirmations", out)
        self.assertNotIn(key("s4", "tester-01", "a-01"), self.report()["hostConfirmations"])

    def test_validator_errors_block_export_without_values(self):
        events = self.events()
        events.append(dict(events[3], attemptId="secret-attempt-value", unexpected="raw-private-value"))
        code, out, err = self.run_cli(events=events)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("validator errors", err)
        for leaked in ("secret-attempt-value", "raw-private-value"):
            self.assertNotIn(leaked, err)
        self.assertFalse((self.folder / "report.json").exists())

    def test_new_press_under_old_attempt_id_is_rejected_by_validator(self):
        events = self.events() + [row("connect_attempt", "s3", "tester-01", 70_000, attemptId="a-01",
                                      tPressUtc=stamp(70_000))]
        code, _, err = self.run_cli(events=events)
        self.assertEqual(code, 2)
        self.assertIn("duplicate_attempt", err)

    def test_start_before_press_is_rejected_without_values(self):
        events = (attempt("s1", "tester-01", "a-01", 5_000, started=None)
                  + [row("net_play_started", "s1", "tester-01", 4_000, attemptId="a-01", tick=1)])
        sessions = [{"testSessionId": "s1", "testerSlots": ["tester-01"]}]
        labels = {"assistance": [dict(key("s1", "tester-01", "a-01"), assisted=False)], "hostConfirmations": []}
        code, _, err = self.run_cli(events=events, labels=labels, sessions=sessions)
        self.assertEqual(code, 2)
        self.assertIn("precedes", err)
        self.assertNotIn("s1", err)

    def test_labels_shape_errors(self):
        for labels in ({"assistance": []}, {"assistance": {}, "hostConfirmations": []},
                       {"assistance": [dict(key("s1", "tester-01", "a-01"), assisted="no")],
                        "hostConfirmations": []},
                       {"assistance": [dict(key("s1", "tester-01", "a-01"), assisted=False)] * 2,
                        "hostConfirmations": []}):
            with self.subTest(labels=labels):
                code, _, err = self.run_cli(labels=labels)
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith("ERROR: labels") or err.startswith("ERROR: assistance"), err)

    def test_bad_session_assignment_is_rejected_by_real_validator(self):
        sessions = [{"testSessionId": "s1", "testerSlots": ["tester-01", "tester-01"]}]
        events = attempt("s1", "tester-01", "a-01", 1_000, started=5_000)
        labels = {"assistance": [dict(key("s1", "tester-01", "a-01"), assisted=False)], "hostConfirmations": []}
        code, _, err = self.run_cli(events=events, labels=labels, sessions=sessions)
        self.assertEqual(code, 2)
        self.assertEqual(err, "ERROR: report: rejected by m3_first_join\n")

    def test_missing_input_file_is_input_error(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--sessions", str(self.folder / "none.json"), "--labels", str(self.folder / "none2.json"),
                         "--out", str(self.folder / "r.json"), str(self.folder / "none.jsonl")])
        self.assertEqual(code, 2)
        self.assertNotIn(str(self.folder), err.getvalue())

    def test_script_runs_as_cli(self):
        events = attempt("s1", "tester-01", "a-01", 1_000, started=5_000)
        logs = self.write("log.jsonl", events, lines=True)
        sessions = self.write("sessions.json", [{"testSessionId": "s1", "testerSlots": ["tester-01"]}])
        labels = self.write("labels.json", {
            "assistance": [dict(key("s1", "tester-01", "a-01"), assisted=False)],
            "hostConfirmations": [key("s1", "tester-01", "a-01")]})
        out = self.folder / "report.json"
        run = subprocess.run([sys.executable, "-B", str(SCRIPT), "--sessions", str(sessions),
                              "--labels", str(labels), "--out", str(out), str(logs)],
                             cwd=self.folder, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("1 attempts, 1 assigned sessions, 1 succeeded", run.stdout)
        self.assertEqual(self.first_join().returncode, 0)


if __name__ == "__main__":
    unittest.main()
