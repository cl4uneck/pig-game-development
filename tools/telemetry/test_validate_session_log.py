import copy
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

import validate_session_log as v

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
FIXTURES = os.path.join(ROOT, "docs", "qa", "m3-export-redaction-fixtures.md")
SCHEMA = v.load_schema(v.DEFAULT_SCHEMA)


def fixtures():
    """{'A': (вход, ожидаемый экспорт)} - строки JSONL из блоков раздела A..D документа фикстур."""
    with open(FIXTURES, encoding="utf-8") as f:
        text = f.read()
    out = {}
    for name in "ABCD":
        m = re.search(r"^## %s · .*?(?=^## )" % name, text, re.S | re.M)
        blocks = re.findall(r"```jsonl\n(.*?)```", m.group(0), re.S)
        out[name] = tuple(b.splitlines() for b in blocks[:2])
    return out


def codes(lines, raw=False):
    return [(e["line"], e["pointer"], e["code"]) for e in v.validate_lines(lines, SCHEMA, raw)[1]]


GV = "52dd55bc682d6ca60e72e1e5516149510f8e16e5"
COMMON = {"testSessionId": "s-1", "testerSlot": "tester-01", "gameVersion": GV,
          "tUtc": "2026-12-12T10:00:00.000Z", "joinMode": "direct", "joinMethod": "ip"}


def ev(event, **kw):
    return json.dumps(dict(COMMON, event=event, **kw))


def attempt(aid="a-1"):
    return ev("connect_attempt", attemptId=aid, tPressUtc="2026-12-12T10:00:00.000Z")


def result(aid="a-1", **kw):
    return ev("connect_result", attemptId=aid, **dict({"outcome": "ok", "reason": "connected", "connectMs": 5}, **kw))


class FixtureTests(unittest.TestCase):
    def test_fixtures_a_to_d_project_to_expected_export(self):
        for name, (raw, expected) in fixtures().items():
            with self.subTest(name=name):
                projected = [v.project_raw(json.loads(x)) for x in raw]
                want = [json.loads(x) for x in expected]
                self.assertEqual(projected, want)
                self.assertEqual([list(p) for p in projected], [list(w) for w in want])
                self.assertEqual(codes(expected), [])
                self.assertEqual(codes(raw, raw=True), [])

    def test_raw_input_is_rejected_without_projection(self):
        raw, _ = fixtures()["A"]
        self.assertIn("unknown_field", [c for _, _, c in codes(raw)])

    def test_pairs_a_plus_b_and_c_plus_d(self):
        f = fixtures()
        self.assertEqual(codes(f["A"][1] + f["B"][1]), [])
        self.assertEqual(codes(f["C"][1] + f["D"][1]), [])


class RedTests(unittest.TestCase):
    def test_extra_fields(self):
        for key in ("displayName", "ip", "sessionId", "codeHash", "diagnostics"):
            with self.subTest(key=key):
                self.assertEqual(codes([ev("session_created", **{key: "x"}).replace("tester-01", "host")]),
                                 [(1, "/<key>" if key == "ip" else "/" + key, "unknown_field")])

    def test_values_outside_enums(self):
        self.assertEqual(codes([attempt(), result(reason="boom")]), [(2, "/reason", "invalid_value")])
        self.assertEqual(codes([attempt(), result(outcome="success")]), [(2, "/outcome", "invalid_value")])
        self.assertEqual(codes([attempt().replace('"direct"', '"lan"')]), [(1, "/joinMode", "invalid_value")])

    def test_missing_session_or_slot(self):
        for key in ("testSessionId", "testerSlot"):
            d = json.loads(attempt())
            del d[key]
            self.assertEqual(codes([json.dumps(d)]), [(1, "/" + key, "missing_field")])

    def test_host_event_with_attempt_id(self):
        line = ev("session_created", attemptId="a-1").replace("tester-01", "host")
        self.assertEqual(codes([line]), [(1, "/attemptId", "unknown_field")])
        line = ev("players_joined", playerCount=1, attemptId="a-1").replace("tester-01", "host")
        self.assertEqual(codes([line]), [(1, "/attemptId", "unknown_field")])

    def test_host_event_from_client_slot(self):
        self.assertEqual(codes([ev("session_created")]), [(1, "/testerSlot", "invalid_value")])

    def test_key_too_long(self):
        d = json.loads(attempt())
        d["k" * 33] = 1
        self.assertEqual(codes([json.dumps(d)]), [(1, "/<key>", "key_too_long"), (1, "/<key>", "unknown_field")])
        d = json.loads(attempt())
        d["/Users/tester-a/private"] = "x"
        self.assertEqual(codes([json.dumps(d)]), [(1, "/<key>", "unknown_field")])

    def test_unknown_event_type_and_parse(self):
        self.assertEqual(codes([ev("fixture_unknown_event")]), [(1, "/event", "unknown_event")])
        self.assertEqual(codes([attempt(), result(connectMs="30000")]), [(2, "/connectMs", "invalid_type")])
        self.assertEqual(codes([attempt()[:-1]]), [(1, "/", "parse_error")])
        self.assertEqual(codes(["[1]"]), [(1, "/", "invalid_type")])
        self.assertEqual(codes([result(connectMs=True)])[0][2], "invalid_type")

    def test_report_has_no_values(self):
        d = json.loads(attempt())
        d["displayName"] = "SECRET-NAME"
        _, errs = v.validate_lines([json.dumps(d)], SCHEMA)
        self.assertNotIn("SECRET-NAME", json.dumps(errs))


class RegressionTests(unittest.TestCase):
    def test_integer_semantics_like_json_schema(self):
        base = dict(json.loads(ev("players_joined", playerCount=2)), testerSlot="host")
        for val, want in ((1.0, []), (2.0, []), (1.5, [(1, "/playerCount", "invalid_type")]),
                          (0.0, [(1, "/playerCount", "invalid_value")]), (0, [(1, "/playerCount", "invalid_value")]),
                          (True, [(1, "/playerCount", "invalid_type")]), ("1", [(1, "/playerCount", "invalid_type")])):
            with self.subTest(val=val):
                self.assertEqual(codes([json.dumps(dict(base, playerCount=val))]), want)

    def test_unicode_separators_are_not_record_boundaries(self):
        d = json.loads(attempt())
        d["diagnostics"] = {"hostName": "a\u2028b\u0085c"}
        text = json.dumps(d, ensure_ascii=False) + "\r\n" + result() + "\n"
        lines = v.split_records(text)
        self.assertEqual(len(lines), 2)
        self.assertEqual(codes(lines, raw=True), [])
        self.assertEqual(v.split_records("a\n\nb"), ["a", "", "b"])

    def test_blank_vs_garbage_lines(self):
        self.assertEqual(codes(["", attempt()]), [])
        self.assertEqual(codes(["\u00a0"]), [(1, "/", "parse_error")])
        self.assertEqual(codes(["   "]), [(1, "/", "parse_error")])
        code, rep = CliTests._run(["\u00a0", attempt()])
        self.assertEqual((code, rep["errors"]), (1, 1))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.jsonl")
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(attempt() + "\n\u2028\n")
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(v.main([p]), 1)
            self.assertEqual(json.loads(buf.getvalue())["files"][0]["lines"], 2)

    def test_pointer_hides_unknown_key_names(self):
        d = json.loads(attempt())
        d["JaneDoe"] = 1
        d["displayName"] = "x"
        _, errs = v.validate_lines([json.dumps(d)], SCHEMA)
        self.assertEqual([e["pointer"] for e in errs], ["/<key>", "/displayName"])
        self.assertNotIn("JaneDoe", json.dumps(errs))

    def test_calendar_dates(self):
        good = ["2026-12-12T10:00:00.000Z", "2024-02-29T23:59:59.999Z", "2000-02-29T00:00:00.000Z"]
        bad = ["2026-99-99T99:99:99.000Z", "2026-02-29T10:00:00.000Z", "1900-02-29T10:00:00.000Z", "2026-04-31T10:00:00.000Z",
               "2026-00-10T10:00:00.000Z", "2026-12-00T10:00:00.000Z", "2026-12-12T24:00:00.000Z", "2026-12-12T10:60:00.000Z",
               "2026-12-12T10:00:60.000Z", "2026-13-01T10:00:00.000Z"]
        for t in good:
            with self.subTest(t=t):
                self.assertEqual(codes([attempt(), json.dumps(dict(json.loads(attempt()), tUtc=t))]), [])
        for t in bad:
            with self.subTest(t=t):
                self.assertEqual(codes([json.dumps(dict(json.loads(attempt()), tUtc=t))]), [(1, "/tUtc", "invalid_value")])
                self.assertEqual(codes([json.dumps(dict(json.loads(attempt()), tPressUtc=t))]), [(1, "/tPressUtc", "invalid_value")])


class KeyTests(unittest.TestCase):
    def test_transport_retry_same_attempt_is_not_new(self):
        self.assertEqual(codes([attempt(), attempt(), result()]), [])

    def test_new_press_needs_new_attempt_id(self):
        second = attempt().replace("2026-12-12T10:00:00.000Z\"}", "2026-12-12T10:00:09.000Z\"}")
        self.assertEqual(codes([attempt(), second]), [(2, "/attemptId", "duplicate_attempt")])
        self.assertEqual(codes([attempt(), second.replace("a-1", "a-2")]), [])

    def test_duplicate_result_and_play(self):
        play = ev("net_play_started", attemptId="a-1", tick=1)
        self.assertEqual(codes([attempt(), result(), result()]), [(3, "/attemptId", "duplicate_attempt")])
        self.assertEqual(codes([attempt(), play, play]), [(3, "/attemptId", "duplicate_attempt")])

    def test_same_attempt_id_in_other_slot_or_session_is_distinct(self):
        other_slot = attempt().replace("tester-01", "tester-02")
        other_session = attempt().replace('"s-1"', '"s-2"')
        self.assertEqual(codes([attempt(), other_slot, other_session]), [])

    def test_client_result_without_attempt(self):
        self.assertEqual(codes([result()]), [(1, "/attemptId", "orphan_attempt")])
        host_play = ev("net_play_started", attemptId="h-1", tick=1).replace("tester-01", "host")
        self.assertEqual(codes([host_play]), [])


class CliTests(unittest.TestCase):
    def run_cli(self, lines, *extra):
        return self._run(lines, *extra)

    @staticmethod
    def _run(lines, *extra):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "fixture-export.jsonl")
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = v.main([p, *extra])
        return code, json.loads(buf.getvalue())

    def test_green_and_red_exit_codes(self):
        code, rep = self.run_cli(fixtures()["B"][1])
        self.assertEqual((code, rep["errors"]), (0, 0))
        code, rep = self.run_cli([attempt(), result(reason="boom")])
        self.assertEqual((code, rep["errors"]), (1, 1))
        self.assertEqual(rep["files"][0]["errors"][0]["pointer"], "/reason")

    def test_raw_flag(self):
        self.assertEqual(self.run_cli(fixtures()["A"][0])[0], 1)
        self.assertEqual(self.run_cli(fixtures()["A"][0], "--raw")[0], 0)

    def test_missing_file(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(v.main(["/nonexistent/x.jsonl"]), 2)

    def test_schema_is_json_with_closed_events(self):
        self.assertEqual(SCHEMA["properties"]["event"]["enum"][:5],
                         ["session_created", "players_joined", "connect_attempt", "connect_result", "net_play_started"])
        self.assertEqual(SCHEMA["properties"]["event"]["enum"][5:], list(GAME))

GCOMMON = {"testSessionId": "s-1", "testerSlot": "tester-01", "gameVersion": GV, "tUtc": "2026-12-12T10:00:00.000Z"}
TAG = {"stage": 1, "outcome": "escape", "base_escape_score": 100, "stage_mult": 1.0, "outcome_factor": 1, "breed_mult": 1.25,
       "generation_mult": 1, "trait_mult": 1.1, "total_player_mult": 1.375, "stage_clear_bonus": 0, "full_path_bonus": 0,
       "raw_score": 137.5}
# событие §9 -> (поля сверх общих, вход пересчёта tools/recount)
GAME = {
    "fork_branch_chosen": {"seed": 7, "layoutId": "layout-a", "profileId": "profile-a", "farmMemoryId": "mem-0",
                           "contentVersion": "c1", "branchId": "yard", "routeIds": ["route.yard"], "distanceMeters": 18.5,
                           "guardExposureSeconds": 0, "outcome": "pass", "errors": []},
    "countermeasure_applied": {"runSeed": 7, "contentVersion": "c1", "stageId": "stage1",
                               "slots": [{"slotId": "slot-1", "variationId": "welded_gap"}],
                               "conditions": [{"id": "countermeasure.welded_gap_v1", "params": {"slotId": "slot-1"}}]},
    "memory_observed": {"escape_tag": "tag.passage.narrow_gap", "runNumber": 2},
    "pig_died": {"runNumber": 1, "deathReason": "fall", "stage": 1, "deathScore": 12.5},
    "run_score_tag": {"seed": 7, "breed": "breed-a", "outcome": "escape", "stage": 1, "raw_score": 137.5, "tag": TAG},
    "run_started": {"runNumber": 3},
    "control_granted": {"runNumber": 3},
    "generation_compared": {"seed": 7, "breed": "breed-a", "generation": 2, "unlock": "burrow_v1",
                            "trait_source": "inherited", "ability": "dig_fast",
                            "weight_before": 45.5, "weight_after": 44.0,
                            "stamina_before": 100.0, "stamina_after": 92.5,
                            "countermeasure": "welded_gap", "route": "service_corridor",
                            "time": 114.25, "noise": 20.0},
}


def gev(name, **kw):
    d = dict(GCOMMON, event=name, **GAME[name])
    d.update(kw)
    return d


def gline(name, drop=(), **kw):
    d = gev(name, **kw)
    for k in drop:
        d.pop(k, None)
    return json.dumps(d)


# (поле, плохое значение, ожидаемый (указатель, код)) для каждого события
RED = {
    "fork_branch_chosen": [("branchId", "road", "/branchId", "invalid_value"), ("outcome", "ok", "/outcome", "invalid_value"),
                           ("distanceMeters", "18", "/distanceMeters", "invalid_type"), ("distanceMeters", -1, "/distanceMeters", "invalid_value"),
                           ("routeIds", "route.yard", "/routeIds", "invalid_type"), ("routeIds", [], "/routeIds", "invalid_value"),
                           ("errors", [3], "/errors/<key>", "invalid_type"), ("seed", 1.5, "/seed", "invalid_type")],
    "countermeasure_applied": [("slots", [], "/slots", "invalid_value"), ("conditions", {}, "/conditions", "invalid_type"),
                               ("slots", [{"slotId": "a", "variationId": "b", "x": 1}], "/slots/<key>/<key>", "unknown_field"),
                               ("conditions", [{"id": "c", "params": {"slotId": 5}}], "/conditions/<key>/params/slotId", "invalid_type"),
                               ("runSeed", "7", "/runSeed", "invalid_type")],
    "memory_observed": [("escape_tag", "narrow_gap", "/escape_tag", "invalid_value"), ("runNumber", 0, "/runNumber", "invalid_value"),
                        ("runNumber", "2", "/runNumber", "invalid_type")],
    "pig_died": [("deathReason", "fell off", "/deathReason", "invalid_value"), ("stage", 0, "/stage", "invalid_value"),
                 ("deathScore", "12", "/deathScore", "invalid_type"), ("deathScore", True, "/deathScore", "invalid_type")],
    "run_score_tag": [("outcome", "win", "/outcome", "invalid_value"), ("raw_score", "137.5", "/raw_score", "invalid_type"),
                      ("tag", dict(TAG, extra=1), "/tag/<key>", "unknown_field"),
                      ("tag", dict(TAG, outcome="draw"), "/tag/outcome", "invalid_value"),
                      ("tag", dict(TAG, trait_mult="1"), "/tag/trait_mult", "invalid_type")],
    "run_started": [("runNumber", 0, "/runNumber", "invalid_value"), ("runNumber", "3", "/runNumber", "invalid_type")],
    "control_granted": [("runNumber", None, "/runNumber", "invalid_type"), ("runNumber", 2.5, "/runNumber", "invalid_type")],
    "generation_compared": [("seed", -1, "/seed", "invalid_value"), ("generation", 0, "/generation", "invalid_value"),
                            ("breed", "bad breed", "/breed", "invalid_value"), ("weight_before", -1, "/weight_before", "invalid_value"),
                            ("stamina_after", "92", "/stamina_after", "invalid_type"), ("noise", -0.5, "/noise", "invalid_value")],
}


class StrictParsingTests(unittest.TestCase):
    def test_duplicates_and_internal_fields(self):
        line = gline("run_started")
        for bad in (line[:-1] + ', "runNumber": 9}',
                    line[:-1] + ', "diagnostics": {"exception": {"message": "secret", "message": "secret"}}}'):
            self.assertEqual(codes([bad], raw=True)[0][2], "parse_error")
        event = json.loads(line)
        event["diagnostics"] = {"exception": {"inner": {"secret-key": "secret-value"}}}
        errors = v.validate_lines([json.dumps(event)], SCHEMA, True)[1]
        self.assertEqual(errors[0]["code"], "unknown_field")
        self.assertNotIn("secret", json.dumps(errors))
        event["diagnostics"] = {"exception": {"message": "secret-value"}}
        self.assertEqual(codes([json.dumps(event)], raw=True), [])
        self.assertIn("unknown_field", [c for _, _, c in codes([json.dumps(event)])])

    def test_nested_identifier_final_lf(self):
        event = copy.deepcopy(gev("countermeasure_applied"))
        event["conditions"][0]["params"]["slotId"] += "\n"
        self.assertIn("invalid_value", [c for _, _, c in codes([json.dumps(event)], raw=True)])


class GameEventTests(unittest.TestCase):
    def test_green_each_event(self):
        for name in GAME:
            with self.subTest(name=name):
                self.assertEqual(codes([gline(name)]), [])

    def test_green_all_in_one_journal_with_network_events(self):
        lines = [attempt(), result()] + [gline(n) for n in GAME]
        self.assertEqual(codes(lines), [])

    def test_green_host_slot_and_no_attempt_key_needed(self):
        for name in GAME:
            self.assertEqual(codes([gline(name, testerSlot="host")]), [])

    def test_red_extra_field(self):
        for name in GAME:
            for key in ("displayName", "attemptId", "joinMode", "sessionId"):
                with self.subTest(name=name, key=key):
                    self.assertEqual(codes([gline(name, **{key: "x"})]), [(1, "/" + key, "unknown_field")])

    def test_red_missing_field(self):
        for name in GAME:
            for key in GAME[name]:
                with self.subTest(name=name, key=key):
                    self.assertEqual(codes([gline(name, drop=(key,))]), [(1, "/" + key, "missing_field")])
            with self.subTest(name=name, key="testSessionId"):
                self.assertEqual(codes([gline(name, drop=("testSessionId",))]), [(1, "/testSessionId", "missing_field")])

    def test_red_bad_values(self):
        for name, cases in RED.items():
            self.assertEqual(set(GAME) - set(RED), set())
            for key, bad, pointer, code in cases:
                with self.subTest(name=name, key=key, bad=bad):
                    self.assertEqual(codes([gline(name, **{key: bad})]), [(1, pointer, code)])

    def test_red_common_fields(self):
        for name in GAME:
            self.assertEqual(codes([gline(name, testerSlot="player-1")]), [(1, "/testerSlot", "invalid_value")])
            self.assertEqual(codes([gline(name, tUtc="2026-02-30T10:00:00.000Z")]), [(1, "/tUtc", "invalid_value")])
            self.assertEqual(codes([gline(name, gameVersion=5)]), [(1, "/gameVersion", "invalid_type")])

    def test_nan_is_not_a_number(self):
        line = gline("pig_died").replace("12.5", "NaN")
        self.assertEqual(codes([line]), [(1, "/", "parse_error")])

    def test_network_attempt_rules_unchanged_by_game_events(self):
        play = gline("run_started")
        self.assertEqual(codes([play, result()]), [(2, "/attemptId", "orphan_attempt")])

    def test_field_names_match_recount_inputs(self):
        recount = os.path.join(ROOT, "tools", "recount")
        wanted = {
            "m3_fork.py": ("fork_branch_chosen", ["seed", "layoutId", "profileId", "farmMemoryId", "contentVersion", "gameVersion",
                                                   "branchId", "routeIds", "distanceMeters", "guardExposureSeconds", "outcome", "errors"]),
            "m3_countermeasure.py": ("countermeasure_applied", ["runSeed", "contentVersion", "stageId", "slots", "conditions"]),
            "m3_score_tag.py": ("run_score_tag", ["seed", "breed", "outcome", "stage", "raw_score", "tag"] + list(TAG)),
        }
        for fname, (event, fields) in wanted.items():
            with open(os.path.join(recount, fname), encoding="utf-8") as f:
                src = f.read()
            for field in fields:
                with self.subTest(file=fname, field=field):
                    self.assertIn(field.replace("runNumber", "run"), src)
        for field in ("seed", "layoutId", "branchId", "routeIds"):
            self.assertIn(field, GAME["fork_branch_chosen"] | GCOMMON)
        branch = next(b for b in SCHEMA["allOf"] if b["if"]["properties"]["event"]["const"] == "run_score_tag")
        self.assertEqual(set(TAG), set(branch["then"]["properties"]["tag"]["properties"]))

    def test_r33_window_starts_at_first_control(self):
        sys.path.insert(0, os.path.join(ROOT, "tools", "recount"))
        try:
            import m3_r33
        finally:
            sys.path.pop(0)
        with open(os.path.join(ROOT, "tools", "recount", "m3_r33.py"), encoding="utf-8") as f:
            src = f.read()
        for name in ("started_at", "run3_control_at", "run3_control_granted", "run3_started"):
            self.assertIn(name, src)
        events = [
            gev("run_started", runNumber=1, tUtc="2026-02-01T10:00:00.000Z"),
            gev("control_granted", runNumber=1, tUtc="2026-02-01T10:00:20.000Z"),
            gev("run_started", runNumber=3, tUtc="2026-02-01T11:30:00.000Z"),
            gev("control_granted", runNumber=3, tUtc="2026-02-01T11:30:10.000Z"),
        ]
        self.assertEqual(codes([json.dumps(e) for e in events]), [])

        def at(name, n):
            return next(e["tUtc"] for e in events if e["event"] == name and e["runNumber"] == n)

        def sec(t):
            return int(t[11:13]) * 3600 + int(t[14:16]) * 60 + int(t[17:19]) - 10 * 3600
        started_at = sec(at("control_granted", 1))
        run3_control_at = sec(at("control_granted", 3))
        self.assertEqual(run3_control_at - started_at, 89 * 60 + 50)
        self.assertLessEqual(run3_control_at - started_at, m3_r33.WINDOW_SECONDS)
        # отсчёт от run_started дал бы 90:10 и выход за окно
        self.assertGreater(sec(at("control_granted", 3)) - sec(at("run_started", 1)), m3_r33.WINDOW_SECONDS)

    def test_huge_integer_does_not_abort_journal(self):
        lines = [ev("session_created").replace("tester-01", "host"), attempt(), result()]
        lines += [gline(n) for n in GAME]
        lines += [gline("pig_died") for _ in range(7)]
        lines.append(gline("pig_died").replace("12.5", "1" + "0" * 309))
        with tempfile.TemporaryDirectory() as d:
            journal = os.path.join(d, "journal.jsonl")
            out = os.path.join(d, "report.json")
            with open(journal, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = v.main([journal, "--out", out])
            rep = json.loads(buf.getvalue())
            self.assertEqual((code, rep["errors"], rep["files"][0]["lines"]), (0, 0, 19))
            self.assertTrue(os.path.exists(out))

    def test_synthetic_journal_cli_and_pii_scan(self):
        lines = [ev("session_created").replace("tester-01", "host"), attempt(), result()]
        lines += [gline(n) for n in GAME]
        with tempfile.TemporaryDirectory() as d:
            journal = os.path.join(d, "journal.jsonl")
            with open(journal, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(v.main([journal]), 0)
            self.assertEqual(json.loads(buf.getvalue())["errors"], 0)
            labels = os.path.join(d, "labels.txt")
            with open(labels, "w", encoding="utf-8") as f:
                f.write("Tester A\n")
            scan = os.path.join(ROOT, "tools", "privacy", "pii_scan.py")
            r = subprocess.run([sys.executable, "-B", scan, journal, "--labels", labels, "--report", os.path.join(d, "r.json")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
