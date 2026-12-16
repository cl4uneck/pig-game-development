"""Тесты сверки окна управления Р33 с экспортом (только стандартная библиотека)."""

import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import m3_r33  # noqa: E402
import m3_r33_export as ex  # noqa: E402

BUILD = "0123456789abcdef0123456789abcdef01234567"
SESSION = "s-1"
TESTER = "tester-03"
ROSTER = [f"tester-{i:02}" for i in range(1, 6)]
DAY = "2026-12-12T"


def event(kind, run, time, slot=TESTER, session=SESSION):
    return {"testSessionId": session, "testerSlot": slot, "gameVersion": BUILD,
            "event": kind, "runNumber": run, "tUtc": f"{DAY}{time}Z"}


def journal(g1="10:00:00.000", g3="11:30:00.000", start="11:29:50.000", slot=TESTER):
    """Журнал слота: начало окна G1, старт и управление G3 (None — события нет)."""
    rows = [event("control_granted", 1, g1, slot)] if g1 else []
    if start:
        rows.append(event("run_started", 3, start, slot))
    if g3:
        rows.append(event("control_granted", 3, g3, slot))
    return rows


def protocol(window=5400, control=True, start=True, **extra):
    """Раунд с проверяемым слотом: время протокола — целые секунды от 10:00."""
    observed = {
        "run1_completed": True, "run2_completed": True, "personal_initiative": True,
        "initiative_at": 5300, "run3_requested_by_tester": True, "run3_not_solicited": True,
        "run3_not_save_loaded": True, "run3_not_sibling": True, "ready_confirmed": True,
        "coop_independent": True, "requested_by_tester": True, "lead_declined_to_solicit": True,
    }
    subject = dict(observed, slot=TESTER, started_at=0, run3_started=start,
                   run3_control_granted=control)
    subject.update(extra)
    if control:
        subject["run3_control_at"] = window
        subject["initiative_at"] = min(5300, window)
    elif start:
        subject["run3_control_at"] = window
    others = [{"slot": slot, "started_at": 0, "personal_initiative": False}
              for slot in ROSTER if slot != TESTER]
    return {"schema_version": 1, "rounds": [{
        "build_sha": BUILD, "roster": ROSTER,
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
        "slots": [subject] + others,
    }]}


def run(events, data, **kwargs):
    kwargs.setdefault("session", SESSION)
    kwargs.setdefault("tester_slot", TESTER)
    return ex.build_report(events, data, **kwargs)


def codes(report):
    return {c["code"] for c in report["checks"] if c["code"]}


def check(report, name):
    return next(c for c in report["checks"] if c["check"] == name)


class TimeTests(unittest.TestCase):
    def test_millisecond_precision(self):
        base = ex.parse_utc_ms("2026-12-12T10:00:00.000Z")
        self.assertEqual(ex.parse_utc_ms("2026-12-12T10:00:00.001Z") - base, 1)
        self.assertEqual(ex.parse_utc_ms("2026-12-12T11:30:00.001Z") - base, 5_400_001)
        self.assertEqual(ex.format_seconds(5_400_001), "5400.001")
        self.assertEqual(ex.format_seconds(-1), "-0.001")

    def test_bad_time(self):
        for text in ("2026-12-12T10:00:00Z", "2026-02-30T10:00:00.000Z", 5, "2026-12-12T10:00:00.0001Z"):
            with self.subTest(text=text), self.assertRaises(ex.ExportError):
                ex.parse_utc_ms(text)


class WindowBoundaryTests(unittest.TestCase):
    def test_exactly_5400_is_match(self):
        report = run(journal(), protocol(5400))
        self.assertEqual(report["status"], "match")
        window = check(report, "window")
        self.assertEqual((window["export_seconds"], window["exceeded_exact"]), ("5400.000", False))
        self.assertTrue(report["m3_r33_row"]["credited"])

    def test_5400_001_is_not_rounded_away(self):
        report = run(journal(g3="11:30:00.001"), protocol(5400))
        self.assertEqual(report["status"], "mismatch")
        self.assertEqual(codes(report), {"window.exceeded_by_fraction"})
        window = check(report, "window")
        self.assertEqual((window["export_seconds"], window["exceeded_by_ms"]), ("5400.001", 1))
        # Целосекундный m3_r33.py по-прежнему зачёл бы слот — именно это сверка и показывает.
        self.assertTrue(report["m3_r33_row"]["credited"])

    def test_fractional_start_boundaries(self):
        data = protocol(5400)
        ok = run(journal(g1="10:00:00.600", g3="11:30:00.600"), data)
        self.assertEqual((ok["status"], check(ok, "window")["export_seconds"]), ("match", "5400.000"))
        late = run(journal(g1="10:00:00.600", g3="11:30:00.601"), data)
        self.assertEqual((late["status"], codes(late)), ("mismatch", {"window.exceeded_by_fraction"}))
        early = run(journal(g1="10:00:00.600", g3="11:30:00.599"), protocol(5399))
        self.assertEqual((early["status"], check(early, "window")["export_seconds"]), ("match", "5399.999"))

    def test_5400_999_truncates_to_protocol_but_exceeds(self):
        report = run(journal(g3="11:30:00.999"), protocol(5400))
        self.assertEqual(codes(report), {"window.exceeded_by_fraction"})

    def test_protocol_exceeded_and_export_agree(self):
        report = run(journal(g3="11:30:01.000"), protocol(5401))
        self.assertEqual(report["status"], "match")
        self.assertTrue(check(report, "window")["exceeded_exact"])
        self.assertEqual(report["m3_r33_row"]["code"], "window.exceeded")

    def test_protocol_duration_differs(self):
        report = run(journal(g3="11:30:00.000"), protocol(5300))
        self.assertEqual(codes(report), {"window.duration_differs"})


class AttributionTests(unittest.TestCase):
    def test_foreign_slot_session_and_network_events_are_ignored(self):
        noise = [
            event("control_granted", 1, "09:00:00.000", slot="tester-04"),
            event("run_started", 3, "09:30:00.000", session="s-2"),
            event("control_granted", 3, "09:31:00.000", slot="tester-01"),
            {"testSessionId": SESSION, "testerSlot": TESTER, "gameVersion": BUILD,
             "event": "net_play_started", "attemptId": "a-1", "tUtc": f"{DAY}09:00:00.000Z"},
        ]
        report = run(noise + journal(), protocol(5400))
        self.assertEqual(report["status"], "match")
        self.assertEqual(report["export"]["foreign_events_ignored"], 3)

    def test_sibling_regrant_is_not_a_start(self):
        extra = [event("control_granted", 1, "10:05:00.000"), event("control_granted", 3, "11:40:00.000")]
        report = run(journal() + extra, protocol(5400))
        self.assertEqual(report["status"], "match")
        self.assertEqual(report["export"]["repeated_events_ignored"],
                         {"control_g1": 1, "start_g3": 0, "control_g3": 1})

    def test_event_order_does_not_matter(self):
        report = run(list(reversed(journal())), protocol(5400))
        self.assertEqual(report["status"], "match")

    def test_replaced_slot_is_detected(self):
        # Слот заменён без перепривязки: действующий m3_r33.py не даёт посчитать раунд.
        data = protocol(5400)
        data["rounds"][0]["slots"][0]["assigned_slot"] = "tester-06"
        with self.assertRaises(m3_r33.ProtocolError):
            run(journal(), data)

    def test_other_slot_cannot_take_the_evidence(self):
        # Протокольный слот tester-04 не имеет управления G3, а экспорт tester-03 его показывает.
        report = run(journal(), protocol(5400), slot="tester-04")
        self.assertEqual(report["status"], "mismatch")
        self.assertIn("g3_control.not_marked_in_protocol", codes(report))

    def test_slot_replaced_in_roster(self):
        # Протокол согласован, но в составе tester-03 заменён на tester-06.
        data = protocol(5400)
        round_data = data["rounds"][0]
        round_data["roster"] = [s if s != TESTER else "tester-06" for s in ROSTER]
        round_data["slots"][0].update(slot="tester-06", assigned_slot="tester-06")
        round_data["slots"].append({"slot": TESTER, "in_round": False})
        report = run(journal(), data)
        self.assertEqual(report["status"], "mismatch")
        self.assertIn("slot.not_in_roster", codes(report))

    def test_unknown_protocol_slot_is_input_error(self):
        with self.assertRaises(ex.ExportError):
            run(journal(), protocol(5400), slot="tester-99")


class MissingEvidenceTests(unittest.TestCase):
    def test_skipped_g3_control_after_start(self):
        report = run(journal(g3=None), protocol(5400))
        self.assertEqual(report["status"], "mismatch")
        self.assertEqual(check(report, "g3_control")["code"], "g3_control.skipped_in_export")

    def test_no_g3_events_at_all_is_no_evidence(self):
        report = run(journal(g3=None, start=None), protocol(5400))
        self.assertEqual(report["status"], "no_evidence")
        self.assertEqual(check(report, "g3_start")["code"], "g3_start.missing_in_export")

    def test_missing_g1_control(self):
        report = run(journal(g1=None), protocol(5400))
        self.assertEqual(report["status"], "no_evidence")
        self.assertIn("g1_control.missing_in_export", codes(report))

    def test_empty_export(self):
        self.assertEqual(run([], protocol(5400))["status"], "no_evidence")

    def test_protocol_without_run3_matches_export_without_run3(self):
        report = run(journal(g3=None, start=None), protocol(control=False, start=False))
        self.assertEqual(report["status"], "match")

    def test_export_run3_not_marked_in_protocol(self):
        data = protocol(control=False, start=False)
        report = run(journal(), data)
        self.assertEqual(report["status"], "mismatch")
        self.assertTrue({"g3_start.not_marked_in_protocol", "g3_control.not_marked_in_protocol"} <= codes(report))

    def test_control_before_start_and_before_g1(self):
        report = run(journal(start="11:31:00.000"), protocol(5400))
        self.assertIn("g3_control.before_start", codes(report))
        report = run(journal(start="09:59:00.000"), protocol(5400))
        self.assertIn("g3_start.before_g1_control", codes(report))


class CliTests(unittest.TestCase):
    def invoke(self, events, data, *extra):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            export, proto = folder / "export.jsonl", folder / "protocol.json"
            export.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
            proto.write_text(json.dumps(data), encoding="utf-8")
            before = hashlib.sha256(proto.read_bytes()).hexdigest()
            outputs = []
            for _ in range(2):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    code = ex.main([str(export), str(proto), "--session", SESSION,
                                    "--tester-slot", TESTER, *extra])
                outputs.append((code, out.getvalue(), err.getvalue()))
            self.assertEqual(before, hashlib.sha256(proto.read_bytes()).hexdigest())
            self.assertEqual(outputs[0], outputs[1])
            return outputs[0]

    def test_exit_codes(self):
        self.assertEqual(self.invoke(journal(), protocol(5400))[0], 0)
        self.assertEqual(self.invoke(journal(g3="11:30:00.001"), protocol(5400))[0], 2)
        self.assertEqual(self.invoke(journal(g3=None, start=None), protocol(5400))[0], 3)

    def test_json_report(self):
        code, out, _ = self.invoke(journal(g3="11:30:00.001"), protocol(5400), "--json")
        report = json.loads(out)
        self.assertEqual((code, report["status"]), (2, "mismatch"))
        self.assertEqual(report["binding"],
                         {"testSessionId": SESSION, "testerSlot": TESTER, "protocol_slot": TESTER})

    def test_invalid_export_and_protocol(self):
        broken = journal()
        broken[0]["tUtc"] = "2026-02-30T10:00:00.000Z"
        code, _, err = self.invoke(broken, protocol(5400))
        self.assertEqual(code, 1)
        self.assertIn("export:", err)
        data = protocol(5400)
        data["rounds"][0]["slots"][0]["run3_control_at"] = None
        code, _, err = self.invoke(journal(), data)
        self.assertEqual(code, 1)
        self.assertIn("run3_control_at", err)

    def test_m3_r33_integer_seconds_unchanged(self):
        self.assertEqual(m3_r33.parse_time(5400, "x"), 5400)
        with self.assertRaises(m3_r33.ProtocolError):
            m3_r33.parse_time("90:00.001", "x")
        self.assertEqual(m3_r33.WINDOW_SECONDS, 5400)

    def test_consistent_protocol_verifies_with_m3_r33(self):
        data = protocol(5400)
        before = copy.deepcopy(data)
        report = run(journal(), data)
        self.assertEqual(data, before)
        self.assertEqual(report["m3_r33_row"], {"credited": True, "code": None, "window_seconds": 5400})


if __name__ == "__main__":
    unittest.main()
