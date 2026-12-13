import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest

from tools.recount.m3_first_join import main, recount


def assignment(session, *slots):
    return {"testSessionId": session, "testerSlots": list(slots)}


def attempt(session, slot, *, number=1, started_ms=12_000, assisted=False):
    return {
        "testSessionId": session,
        "testerSlot": slot,
        "attemptId": f"a{number}",
        "manualAttempt": number,
        "netPlayStartedMs": started_ms,
        "assisted": assisted,
    }


def confirmation(client_attempt):
    return {field: client_attempt[field] for field in ("testSessionId", "testerSlot", "attemptId")}


def cohort(successes, assigned):
    attempts = [attempt(f"S{i}", "T1") for i in range(successes)]
    return {
        "sessions": [assignment(f"S{i}", "T1") for i in range(assigned)],
        "attempts": attempts,
        "hostConfirmations": [confirmation(item) for item in attempts],
    }


class FirstJoinTests(unittest.TestCase):
    def setUp(self):
        self.report = cohort(1, 1)
        self.client = self.report["attempts"][0]

    def run_cli(self, source):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            path.write_text(source, encoding="utf-8")
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main([str(path)])
            return code, stdout.getvalue(), stderr.getvalue()

    def test_exactly_thirty_seconds_passes(self):
        self.client["netPlayStartedMs"] = 30_000.0
        self.assertEqual(self.run_cli(json.dumps(self.report))[0], 0)

    def test_above_thirty_seconds_fails_without_truncation(self):
        self.client["netPlayStartedMs"] = 30_001
        source = json.dumps(self.report)
        for elapsed in ("30001", "30000.0000000000001"):
            with self.subTest(elapsed=elapsed):
                self.assertEqual(self.run_cli(source.replace("30001", elapsed))[0], 1)

    def test_lobby_only_fails_even_with_host_confirmation(self):
        self.client["netPlayStartedMs"] = None
        self.assertEqual(recount(self.report), (0, 1))

    def test_automatic_retry_keeps_first_press_and_timer(self):
        # Фикстура S2 из #427: SDK повторил доставку, игра началась через 25 с.
        self.client["netPlayStartedMs"] = 25_000
        self.assertEqual(recount(self.report), (1, 1))

    def test_second_manual_attempt_cannot_replace_first(self):
        self.client["netPlayStartedMs"] = None
        second = attempt("S0", "T1", number=2)
        self.report["attempts"].insert(0, second)
        self.report["hostConfirmations"].append(confirmation(second))
        self.assertEqual(recount(self.report), (0, 1))
        self.report["attempts"].remove(self.client)
        self.assertEqual(recount(self.report), (0, 1))

    def test_assisted_attempt_fails(self):
        self.client["assisted"] = True
        self.assertEqual(recount(self.report), (0, 1))

    def test_all_assigned_clients_must_start(self):
        self.report["sessions"][0]["testerSlots"].append("T2")
        self.assertEqual(recount(self.report), (0, 1))
        other = attempt("S0", "T2")
        self.report["attempts"].append(other)
        self.assertEqual(recount(self.report), (0, 1))
        self.report["hostConfirmations"].append(confirmation(other))
        self.assertEqual(recount(self.report), (1, 1))

    def test_host_confirmation_must_match_entire_attempt_key(self):
        host = self.report["hostConfirmations"][0]
        for field in host:
            with self.subTest(field=field):
                self.report["hostConfirmations"] = [{**host, field: "other"}]
                self.assertEqual(recount(self.report), (0, 1))

    def test_assigned_sessions_with_missing_logs_stay_in_denominator(self):
        report = cohort(3, 3)
        report["attempts"].pop()  # Клиент S2.
        report["hostConfirmations"].pop(1)  # Хост S1.
        self.assertEqual(recount(report), (1, 3))

    def test_threshold_uses_exact_ratio(self):
        for successes, assigned, expected in [(4, 5, 1), (8, 9, 1), (9, 10, 0), (899, 1000, 1)]:
            with self.subTest(successes=successes, assigned=assigned):
                code, stdout, stderr = self.run_cli(json.dumps(cohort(successes, assigned)))
                verdict = "PASS" if expected == 0 else "FAIL"
                self.assertEqual(code, expected)
                self.assertIn(f"{verdict}: {successes}/{assigned} assigned sessions", stdout)
                self.assertEqual(stderr, "")

    def test_duplicate_session_and_slot_assignments_are_errors(self):
        for sessions in [
            [assignment("S0", "T1"), assignment("S0", "T2")],
            [assignment("S0", "T1", "T1")],
        ]:
            with self.subTest(sessions=sessions):
                self.report["sessions"] = sessions
                code, stdout, stderr = self.run_cli(json.dumps(self.report))
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("duplicate", stderr)

    def test_duplicate_attempt_keys_and_press_numbers_are_errors(self):
        for duplicate in [self.client.copy(), {**self.client, "attemptId": "other"}]:
            with self.subTest(duplicate=duplicate):
                self.report["attempts"] = [self.client, duplicate]
                code, stdout, stderr = self.run_cli(json.dumps(self.report))
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("duplicate", stderr)

    def test_invalid_input_returns_error(self):
        good = json.dumps(self.report)
        for source in [
            "{", "[]", '{"sessions":[],"sessions":[]}', json.dumps(cohort(0, 0)),
            good.replace("12000", "NaN"), good.replace("12000", "-1"),
            good.replace("12000", "true"), good.replace('"assisted": false', '"assisted": null'),
        ]:
            with self.subTest(source=source):
                code, stdout, stderr = self.run_cli(source)
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertTrue(stderr.startswith("ERROR: "))


if __name__ == "__main__":
    unittest.main()
