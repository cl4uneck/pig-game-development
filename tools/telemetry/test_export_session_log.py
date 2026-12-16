"""CLI acceptance tests for the M3 export adapter and its publication boundary."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "tools/telemetry/export_session_log.py"
SCANNER = ROOT / "tools/privacy/pii_scan.py"
FIXTURE_DOC = ROOT / "docs/qa/m3-export-redaction-fixtures.md"
FIXTURES = {}
for name, section in re.findall(
    r"^## ([A-D]) · (.*?)(?=^## )", FIXTURE_DOC.read_text(encoding="utf-8"), re.M | re.S
):
    raw, export = re.findall(r"^```jsonl\n(.*?)^```", section, re.M | re.S)
    removed, _ = re.findall(r"^```json\n(.*?)^```", section, re.M | re.S)
    FIXTURES[name] = (raw, export, json.loads(removed))


def jsonl(events):
    return "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)


def records(text):
    return [json.loads(line) for line in text.split("\n") if line]


class ExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.source = self.directory / "synthetic-raw.jsonl"
        self.output = self.directory / "fixture-export.jsonl"
        self.labels = self.directory / "labels.txt"
        self.labels.write_text(
            "fixture-network-pig\nfixture-steam-pig\nfixture-host.example.invalid\n"
            "synthetic-alias\nтестовый-поросёнок\n",
            encoding="utf-8",
        )

    def invoke(self, text, *, check=False):
        self.source.write_bytes(text.encode("utf-8"))
        args = ["--check"] if check else ["--out", str(self.output)]
        return self.run_cli(self.source, "--labels", self.labels, *args)

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(CLI), *args],
            env={**os.environ, "PYTHONIOENCODING": "cp1251"},
            capture_output=True,
            check=False,
        )

    def assert_report(self, run, code, report=None):
        self.assertEqual(run.returncode, code, run.stderr)
        self.assertEqual(run.stderr, b"")
        result = json.loads(run.stdout.decode("ascii"))
        if report is not None:
            self.assertEqual(result, report)
        return result

    def assert_blocked(self, text, issue, *, check=False, count=1):
        self.assert_report(self.invoke(text, check=check), 1, {issue: count})
        self.assertFalse(self.output.exists())
        self.assertEqual(set(self.directory.iterdir()), {self.source, self.labels})

    def test_strict_parser_matches_validator_and_preserves_output(self):
        import test_validate_session_log as validation
        base = validation.gline("run_started")
        nested = json.loads(json.dumps(validation.gev("countermeasure_applied")))
        nested["conditions"][0]["params"]["slotId"] += "\n"
        cases = [
            (base[:-1] + ', "runNumber": 8}', "parse_error"),
            (base[:-1] + ', "diagnostics": {"exception": {"message": "secret", "message": "secret"}}}', "parse_error"),
            (base[:-1] + ', "diagnostics": {"exception": {"inner": {"secret-key": "secret-value"}}}}', "unknown_field"),
            (json.dumps(nested), "invalid_value"),
        ]
        for line, expected in cases:
            with self.subTest(expected=expected):
                self.output.write_text("existing", encoding="utf-8")
                run = self.invoke(line + "\n")
                report = self.assert_report(run, 1)
                self.assertIn(expected, report)
                self.assertIn(expected, [e["code"] for e in validation.v.validate_lines([line], validation.SCHEMA, True)[1]])
                self.assertNotIn(b"secret", run.stdout + run.stderr)
                self.assertEqual(self.output.read_text(encoding="utf-8"), "existing")

    def test_a_b_c_d(self):
        for name, (raw, expected, removed) in FIXTURES.items():
            with self.subTest(fixture=name):
                self.source.write_bytes(raw.encode("utf-8"))
                red = subprocess.run(
                    [sys.executable, "-B", str(SCANNER), str(self.source),
                     "--labels", str(self.labels), "--report", os.devnull],
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(red.returncode, 1, red.stderr)
                report = self.assert_report(self.invoke(raw), 0)
                self.assertEqual(report["input"], removed)
                self.assertTrue(report["output"])
                self.assertFalse(any(report["output"].values()))
                exported = self.output.read_bytes().decode("ascii")
                self.assertEqual(records(exported), records(expected))
                self.assertEqual(
                    [list(event) for event in records(exported)],
                    [list(event) for event in records(expected)],
                )
                self.assert_report(
                    self.run_cli(self.output, "--check", "--labels", self.labels),
                    0, report["output"],
                )

    def test_a_plus_b_and_c_plus_d(self):
        for host, client in ("AB", "CD"):
            with self.subTest(pair=host + client):
                a, b = FIXTURES[host], FIXTURES[client]
                self.assert_report(self.invoke(a[0] + b[0]), 0)
                self.assertEqual(records(self.output.read_text("ascii")), records(a[1] + b[1]))

    def test_e1_unknown_nested_field(self):
        for name in "AB":
            with self.subTest(fixture=name):
                source = records(FIXTURES[name][0])
                source[0]["diagnostics"]["exception"]["inner"]["/Users/tester-a/private"] = "private-value"
                self.assert_blocked(jsonl(source), "unknown_field")

    def test_e2_unknown_event(self):
        for name in "AB":
            with self.subTest(fixture=name):
                source = records(FIXTURES[name][0])
                source[0]["event"] = "fixture_unknown_event"
                self.assert_blocked(jsonl(source), "unknown_event")

    def test_e3_metric_has_wrong_type(self):
        for name, metric, value in (("A", "playerCount", "2"), ("B", "connectMs", "30000")):
            with self.subTest(fixture=name):
                source = records(FIXTURES[name][0])
                source[1][metric] = value
                self.assert_blocked(jsonl(source), "invalid_type")

    def test_e4_malformed_line(self):
        for name in "AB":
            with self.subTest(fixture=name):
                first, rest = FIXTURES[name][0].split("\n", 1)
                self.assert_blocked(first[:-1] + "\n" + rest, "parse_error")

    def test_e5_diagnostics_in_final_export(self):
        for name in "AB":
            with self.subTest(fixture=name):
                raw, expected, _ = FIXTURES[name]
                export = records(expected)
                export[0]["diagnostics"] = records(raw)[0]["diagnostics"]
                self.assert_blocked(jsonl(export), "unknown_field", check=True)

    def test_duplicate_keys_at_multiple_depths(self):
        raw = FIXTURES["A"][0]
        for old, new in (
            ('"joinMode":', '"joinMode":"relay","joinMode":'),
            ('"sessionId":', '"sessionId":"hidden","sessionId":'),
            ('"inner":', '"inner":{},"inner":'),
            ('"message":', '"m\\u0065ssage":"hidden","message":'),
        ):
            with self.subTest(key=old):
                self.assert_blocked(raw.replace(old, new, 1), "parse_error")

    def test_invalid_types_in_removed_fields_and_unknown_top_level_secrets(self):
        base = records(FIXTURES["A"][0])[0]
        for key in ("sessionId", "codeHash", "diagnostics"):
            with self.subTest(key=key):
                self.assert_blocked(jsonl([dict(base, **{key: []})]), "invalid_type")
        for key in ("userName", "token", "email", "ip", "userPath"):
            with self.subTest(key=key):
                self.assert_blocked(jsonl([dict(base, **{key: "synthetic-secret"})]), "unknown_field")
        for key in ("hostName", "exception"):
            with self.subTest(key=key):
                source = records(FIXTURES["A"][0])
                source[0]["diagnostics"][key] = False
                self.assert_blocked(jsonl(source), "invalid_type")

    def test_invalid_json_and_nonfinite_numbers(self):
        raw = FIXTURES["A"][0]
        for value in ("NaN", "Infinity", "-Infinity", "1e9999", "2.0000000000000000001"):
            with self.subTest(value=value):
                self.assert_blocked(raw.replace('"playerCount":2', f'"playerCount":{value}'), "parse_error")
        for raw in ("", "\r\n", " \n", '{"x":1}\r{"x":2}', "[" * 20000 + "]" * 20000):
            with self.subTest(length=len(raw)):
                self.assert_blocked(raw, "parse_error")

    def test_crlf_unicode_diagnostics_and_ascii_output(self):
        events = records(FIXTURES["A"][0])
        events[0]["diagnostics"]["exception"]["message"] = "Ошибка\u2028сети\u0085синтетическая"
        run = self.invoke(jsonl(events).replace("\n", "\r\n"))
        self.assert_report(run, 0)
        data = self.output.read_bytes()
        self.assertEqual(data.decode("cp1251"), data.decode("ascii"))
        self.assertEqual(records(data.decode("ascii")), records(FIXTURES["A"][1]))
        self.assertNotIn(b"\r", data)

    def test_pii_inside_schema_accepted_fields(self):
        base = records(FIXTURES["A"][0])[0]
        for value, expected in (
            ("192.0.2.42", "ipv4"),
            ("synthetic-alias", "network_name"),
            ("fixture-network-pig", "network_name"),
            ("ghp_Synthetic0123456789", "token"),
            ("fixture-host.invalid", "network_name"),
            ("FIXTURE-NOT-A-JOIN-CODE", "network_name"),
        ):
            with self.subTest(value=value):
                self.assert_blocked(jsonl([dict(base, gameVersion=value)]), expected)

    def test_numeric_steamid_in_export_and_check(self):
        base = records(FIXTURES["A"][1])[-1]
        for number in ("76561198000000000", "76561198000000000.0", "7.6561198e16"):
            for check in (False, True):
                with self.subTest(number=number, check=check):
                    event = dict(base, tick=0)
                    text = jsonl([event]).replace('"tick": 0', '"tick": ' + number)
                    self.assert_blocked(text, "steam_id", check=check)

    def test_version_metadata_passes_export_and_check(self):
        for version in ("1.2.3-rc.1+build.ci", "1.2.3+build.ci"):
            with self.subTest(version=version):
                events = [dict(event, gameVersion=version)
                          for event in records(FIXTURES["A"][1])]
                report = self.assert_report(self.invoke(jsonl(events)), 0)
                self.assertEqual(records(self.output.read_text("ascii")), events)
                self.assertFalse(any(report["output"].values()))
                self.assert_report(self.invoke(jsonl(events), check=True), 0, report["output"])

    def test_dns_version_is_blocked_in_export_and_check(self):
        base = records(FIXTURES["A"][1])[0]
        for version in ("build.ci", "fixture-host.invalid", "1.2.3.build.ci"):
            for check in (False, True):
                with self.subTest(version=version, check=check):
                    self.assert_blocked(jsonl([dict(base, gameVersion=version)]),
                                        "network_name", check=check)

    def test_filename_is_checked_before_publication(self):
        raw = FIXTURES["A"][0]
        for name, expected in (
            ("192.0.2.10.jsonl", {"ipv4": 1}),
            ("synthetic-alias.jsonl", {"network_name": 1}),
            ("fixture-not-a-join-code.jsonl", {"login_code": 1, "network_name": 1}),
            ("ghp_Synthetic0123456789.jsonl", {"token": 1}),
            ("tester@example.invalid.jsonl", {"email": 1}),
            ("unsafe.name.jsonl", {"invalid_filename": 1}),
        ):
            with self.subTest(name=name):
                self.output = self.directory / name
                self.assert_report(self.invoke(raw), 1, expected)
                self.assertFalse(self.output.exists())

    def test_attempt_links_and_duplicate_results(self):
        raw = records(FIXTURES["B"][0])
        self.assert_blocked(jsonl(raw[1:]), "orphan_attempt", count=2)
        self.assert_blocked(jsonl([*raw, raw[1]]), "duplicate_attempt")

    def test_failed_publish_cleans_staging_file(self):
        self.output.mkdir()
        self.assert_report(self.invoke(FIXTURES["A"][0]), 2, {"io_error": 1})
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertEqual(set(self.directory.iterdir()), {self.source, self.labels, self.output})

    def test_prior_export_survives_failed_replacement(self):
        self.output.write_bytes(b"previous contents\n")
        self.assert_report(self.invoke(FIXTURES["A"][0] + "{\n"), 1, {"parse_error": 1})
        self.assertEqual(self.output.read_bytes(), b"previous contents\n")
        self.assertEqual(set(self.directory.iterdir()), {self.source, self.labels, self.output})

    def test_invalid_cli_or_io_has_stable_ascii_diagnostics(self):
        self.assert_report(self.run_cli("--bad", "synthetic-secret"), 2, {"usage_error": 1})
        self.source.write_bytes(b"\xff")
        args = ("--labels", self.labels, "--out", self.output)
        self.assert_report(self.run_cli(self.source, *args), 1, {"parse_error": 1})
        self.source.write_text(FIXTURES["A"][0], encoding="utf-8")
        self.labels.write_text("# empty labels\n", encoding="utf-8")
        self.assert_report(self.run_cli(self.source, *args), 2, {"labels_error": 1})
        self.labels.write_text("synthetic-alias\n", encoding="utf-8")
        self.assert_report(
            self.run_cli(self.source, "--labels", self.labels, "--out", self.source),
            2, {"io_error": 1},
        )
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
