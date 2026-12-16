import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pii_scan  # noqa: E402

DOC = os.path.join(HERE, "..", "..", "docs", "qa", "m3-export-redaction-fixtures.md")
LABELS = ["fixture-network-pig", "fixture-steam-pig", "fixture-host.example.invalid"]
SCRIPT = os.path.join(HERE, "pii_scan.py")

# Синтетические значения: имя из списка меток, SteamID64, RFC 5737/3849, example.invalid.
RAW_VALUES = [
    "fixture-network-pig", "76561198000000001", "192.0.2.10", "2001:db8::1",
    "/Users/tester-a/PigGame", "C:\\Users\\tester_a\\PigGame", "fixture-user@example.invalid",
    "https://example.invalid/build?signature=fixture-not-a-signature",
    "fixture-not-a-token-0123456789abcdef", "FIXTURE-NOT-A-JOIN-CODE", "+1 202 555 0100",
]
RAW_LINE = {
    "event": "x", "displayName": "fixture-network-pig", "steam": "76561198000000001",
    "ipv4": "192.0.2.10:7777", "ipv6": "[2001:db8::1]:7777",
    "p1": "/Users/tester-a/PigGame", "p2": "C:\\Users\\tester_a\\PigGame",
    "mail": "fixture-user@example.invalid", "phone": "+1 202 555 0100",
    "url": "https://example.invalid/build?signature=fixture-not-a-signature",
    "authorization": "Bearer fixture-not-a-token-0123456789abcdef",
    "exception": {"message": "boom lobby-key=FIXTURE-NOT-A-JOIN-CODE",
                  "inner": json.dumps({"message": "join code: FIXTURE-NOT-A-JOIN-CODE"})},
}


def doc_fixtures():
    with open(DOC, encoding="utf-8") as fh:
        text = fh.read()
    out = {}
    for m in re.finditer(r"^## ([A-D]) ·.*?(?=^## )", text, re.S | re.M):
        blocks = re.findall(r"```jsonl\n(.*?)```", m.group(0), re.S)
        out[m.group(1)] = (blocks[0].splitlines(), blocks[1].splitlines())
    return out


class ScanTests(unittest.TestCase):
    def test_raw_journal_finds_all_classes(self):
        rep = pii_scan.scan_lines([json.dumps(RAW_LINE)], LABELS)
        self.assertFalse(rep["clean"])
        for cls in ("network_name", "steam_id", "email", "phone", "user_path", "ipv4",
                    "ipv6", "ip_port", "url", "token", "login_code"):
            self.assertGreater(rep["counts"][cls], 0, cls)
        self.assertTrue(all(f["line"] == 1 for f in rep["findings"]))

    def test_report_has_no_values(self):
        rep = json.dumps(pii_scan.scan_lines([json.dumps(RAW_LINE)], LABELS, "fixture-network-pig.jsonl"))
        for value in RAW_VALUES + ["tester-a", "tester_a", "example.invalid"]:
            self.assertNotIn(value, rep)

    def test_file_name_is_scanned(self):
        rep = pii_scan.scan_lines(['{"event":"a"}'], LABELS, "fixture-network-pig.jsonl")
        self.assertEqual(rep["counts"]["network_name"], 1)
        self.assertEqual(rep["findings"][0]["where"], "file_name")

    def test_keys_are_scanned(self):
        rep = pii_scan.scan_lines([json.dumps({"/Users/tester-a/x": 1})], LABELS)
        self.assertEqual(rep["counts"]["user_path"], 1)

    def test_numeric_steamid(self):
        rep = pii_scan.scan_lines(['{"id":76561198000000001}'], LABELS)
        self.assertEqual(rep["counts"]["steam_id"], 1)

    def test_a_to_d_raw_has_findings_and_export_is_clean(self):
        fixtures = doc_fixtures()
        self.assertEqual(sorted(fixtures), ["A", "B", "C", "D"])
        for name, (raw, export) in fixtures.items():
            with self.subTest(case=name):
                self.assertFalse(pii_scan.scan_lines(raw, LABELS, "fixture-export.jsonl")["clean"])
                rep = pii_scan.scan_lines(export, LABELS, "fixture-export.jsonl")
                self.assertTrue(rep["clean"], rep["findings"])
                self.assertEqual(sum(rep["counts"].values()), 0)

    def test_raw_fixture_classes(self):
        raw = doc_fixtures()["A"][0]
        counts = pii_scan.scan_lines(raw, LABELS)["counts"]
        for cls in ("network_name", "ipv4", "ipv6", "user_path", "url", "login_code"):
            self.assertGreater(counts[cls], 0, cls)

    def counts(self, line, labels=LABELS):
        return pii_scan.scan_lines([line], labels)["counts"]

    def test_steamid64_full_range(self):
        for value in ("76561197960265728", "76561198000000001", "76561199999999999",
                      "76561200000000000", "76561202255233023"):
            self.assertEqual(self.counts(json.dumps({"s": value}))["steam_id"], 1, value)
            self.assertEqual(self.counts('{"s": %s}' % value)["steam_id"], 1, value)
            self.assertEqual(self.counts(json.dumps({"m": "id=" + value}))["steam_id"], 1, value)
        for value in ("76561197960265727", "76561202255233024", "12345678901234567"):
            self.assertEqual(self.counts(json.dumps({"s": value}))["steam_id"], 0, value)

    def test_numeric_steamid_notation_and_boundaries(self):
        for number in ("76561198000000000", "76561198000000000.0", "7.6561198e16",
                       "7.656119796026573e16", "7.656120225523301e16"):
            with self.subTest(number=number):
                self.assertEqual(self.counts('{"metric":' + number + '}')["steam_id"], 1)
        for number in ("7.656119796026571e16", "7.656120225523302e16",
                       "1e16", "1.5", "1e9999", "true"):
            with self.subTest(number=number):
                self.assertEqual(self.counts('{"metric":' + number + '}')["steam_id"], 0)

    def test_ipv6_after_separator(self):
        for text in ("ip:2001:db8::1", "addr=2001:db8::1", "host:2001:db8::2:", "ip:::1"):
            self.assertEqual(self.counts(json.dumps({"m": text}))["ipv6"], 1, text)
        self.assertEqual(self.counts(json.dumps({"m": "time 10:20:30"}))["ipv6"], 0)

    def test_ipv4_in_compound_identifiers(self):
        for value in ("slot.192.0.2.1", "slot1.192.0.2.1", "slot_.192.0.2.1",
                      "nested.slot.198.51.100.42", "192.0.2.1",
                      "slot-1.192.0.2.1", "slot-.192.0.2.1", "slot..192.0.2.1",
                      ".192.0.2.1", "a-.192.0.2.1"):
            with self.subTest(value=value):
                report = pii_scan.scan_lines([json.dumps({"slotId": value})], LABELS)
                self.assertEqual(report["counts"]["ipv4"], 1)
                self.assertNotIn(value, json.dumps(report))
        for value in ("slot.alpha.beta", "1.2.3", "1.2.3-rc.1+build.ci",
                      "slot.256.0.0.1", "slot1.256.0.0.1", "slot-1.256.0.0.1", "1.2.3.4.5",
                      "10.0.1.2.3", "slot.1.2.3.4.5"):
            with self.subTest(value=value):
                self.assertEqual(self.counts(json.dumps({"slotId": value}))["ipv4"], 0)

    def test_profile_fields_without_label(self):
        for key in ("displayName", "steamPersona", "hostName", "display_name"):
            rep = pii_scan.scan_lines([json.dumps({key: "fixture-unlisted-pig"})], LABELS)
            self.assertEqual(rep["counts"]["network_name"], 1, key)
        self.assertEqual(self.counts('{"displayName":""}')["network_name"], 0)

    def test_encoded_label(self):
        self.assertEqual(self.counts('{"m":"fixture%2Dnetwork%2Dpig"}')["network_name"], 1)
        self.assertEqual(self.counts('{"m":"fixture%252Dnetwork%252Dpig"}')["network_name"], 1)
        self.assertEqual(self.counts('{"m":"FIXTURE-NETWORK-PIG"}')["network_name"], 1)
        self.assertEqual(pii_scan.scan_lines(['{"a":1}'], LABELS, "fixture%2Dnetwork%2Dpig.jsonl")
                         ["counts"]["network_name"], 1)

    def test_tester_slot_not_label_hit(self):
        self.assertEqual(self.counts('{"testerSlot":"tester-01"}', ["tester"])["network_name"], 0)
        self.assertEqual(self.counts('{"testerSlot":"host"}', ["host"])["network_name"], 0)
        self.assertEqual(self.counts('{"testerSlot":"tester-alice"}', ["tester"])["network_name"], 1)
        self.assertEqual(self.counts('{"attemptId":"tester-01"}', ["tester"])["network_name"], 1)

    def test_duplicate_keys_are_all_scanned(self):
        rep = pii_scan.scan_lines(['{"message":"fixture-user@example.invalid","message":"ok"}'], LABELS)
        self.assertEqual(rep["counts"]["email"], 1)
        nested = json.dumps({"x": '{"m":"192.0.2.10","m":"ok"}'})
        self.assertEqual(self.counts(nested)["ipv4"], 1)

    def test_errors(self):
        with self.assertRaises(pii_scan.ScanError):
            pii_scan.scan_lines(["{не json"], LABELS)
        with self.assertRaises(pii_scan.ScanError):
            pii_scan.scan_lines(["", "  "], LABELS)
        with self.assertRaises(pii_scan.ScanError):
            pii_scan.scan_lines(['{"a":1}'], [])


class CliTests(unittest.TestCase):
    def run_cli(self, content, labels="fixture-network-pig\n", name="fixture-export.jsonl", write_labels=True):
        with tempfile.TemporaryDirectory() as d:
            export = os.path.join(d, name)
            with open(export, "w", encoding="utf-8") as fh:
                fh.write(content)
            labels_path = os.path.join(d, "labels.txt")
            if write_labels:
                with open(labels_path, "w", encoding="utf-8") as fh:
                    fh.write(labels)
            report = os.path.join(d, "pii-scan.json")
            proc = subprocess.run(
                [sys.executable, "-B", SCRIPT, export, "--labels", labels_path, "--report", report],
                capture_output=True, text=True)
            data = None
            if os.path.exists(report):
                with open(report, encoding="utf-8") as fh:
                    data = json.load(fh)
            return proc, data

    def test_exit_codes(self):
        proc, rep = self.run_cli(json.dumps(RAW_LINE) + "\n")
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(rep["clean"])
        for value in RAW_VALUES:
            self.assertNotIn(value, proc.stdout + proc.stderr)
        clean = '{"event":"a","tUtc":"2026-12-12T10:00:00.000Z","tick":1}\n'
        proc, rep = self.run_cli(clean)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(rep["clean"])

    def test_unicode_line_separator_in_value(self):
        content = '{"event":"a","note":"x\u2028y"}\n'.replace("\\u2028", "\u2028")
        proc, rep = self.run_cli(content)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(rep["lines_scanned"], 1)
        proc, rep = self.run_cli('{"a":1}\r\n{"b":2}\r\n')
        self.assertEqual(rep["lines_scanned"], 2)

    def test_exit_2(self):
        self.assertEqual(self.run_cli("")[0].returncode, 2)
        self.assertEqual(self.run_cli("не json\n")[0].returncode, 2)
        self.assertEqual(self.run_cli('{"a":1}\n', labels="# only comment\n")[0].returncode, 2)
        self.assertEqual(self.run_cli('{"a":1}\n', write_labels=False)[0].returncode, 2)


if __name__ == "__main__":
    unittest.main()
