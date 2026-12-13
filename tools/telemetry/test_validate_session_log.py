import copy
import io
import json
import os
import re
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
                                 [(1, "/" + key, "unknown_field")])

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
        self.assertEqual(SCHEMA["properties"]["event"]["enum"],
                         ["session_created", "players_joined", "connect_attempt", "connect_result", "net_play_started"])


if __name__ == "__main__":
    unittest.main()
