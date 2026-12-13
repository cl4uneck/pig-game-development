#!/usr/bin/env python3
"""Unit and CLI tests for tools/loc/check_runtime_trace.py (stdlib only)."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LOC_DIR = Path(__file__).resolve().parent
if str(LOC_DIR) not in sys.path:
    sys.path.insert(0, str(LOC_DIR))

import check_runtime_trace as crt

BUILD_SHA = "cbb192e9f5fb7fa77fcee90e1313d7835073b672"
OTHER_SHA = "0123456789abcdef0123456789abcdef01234567"
TABLE_VERSION = "b2fbc365a45b35c0244261d744e42760f007cecd"


def make_row(
    *,
    screen="menu.main",
    state="static",
    key="ui.menu.play",
    source="data/ui.json#/items/0/labelKey",
    locale="en",
    result="resolved",
    value_len=4,
    seq=1,
    build_sha=BUILD_SHA,
    table_version=TABLE_VERSION,
):
    return {
        "screen": screen,
        "state": state,
        "key": key,
        "source": source,
        "locale": locale,
        "result": result,
        "value_len": value_len,
        "seq": seq,
        "build_sha": build_sha,
        "table_version": table_version,
    }


def make_inventory(screens=None, build_sha=BUILD_SHA, table_version=TABLE_VERSION):
    if screens is None:
        screens = [
            {"screen": "menu.main", "state": "static"},
            {"screen": "litter.breed_name", "state": "static"},
        ]
    return {
        "build_sha": build_sha,
        "table_version": table_version,
        "screens": screens,
    }


def make_passing_rows():
    return [
        make_row(
            screen="menu.main",
            state="static",
            key="ui.menu.play",
            source="data/ui.json#/items/0/labelKey",
            locale="en",
            result="resolved",
            value_len=4,
            seq=1,
        ),
        make_row(
            screen="menu.main",
            state="static",
            key="ui.menu.play",
            source="data/ui.json#/items/0/labelKey",
            locale="ru",
            result="resolved",
            value_len=6,
            seq=1,
        ),
        make_row(
            screen="litter.breed_name",
            state="static",
            key="breed.landrace.name",
            source="data/breeds.json#/items/0/nameKey",
            locale="en",
            result="resolved",
            value_len=8,
            seq=2,
        ),
        make_row(
            screen="litter.breed_name",
            state="static",
            key="breed.landrace.name",
            source="data/breeds.json#/items/0/nameKey",
            locale="ru",
            result="resolved",
            value_len=7,
            seq=2,
        ),
        make_row(
            screen="litter.breed_name",
            state="ru_few",
            key="breed.landrace.name",
            source="data/breeds.json#/items/0/nameKey",
            locale="ru",
            result="not_exercised",
            value_len=0,
            seq=3,
        ),
    ]


class CheckRuntimeTraceTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)

    def tearDown(self):
        self._tmpdir.cleanup()

    def write_files(self, inventory, rows, newline="\n"):
        inv_path = self.tmp / "inventory.json"
        trace_path = self.tmp / "trace.jsonl"
        inv_bytes = json.dumps(inventory).encode("utf-8") if isinstance(inventory, dict) else inventory
        inv_path.write_bytes(inv_bytes)
        if isinstance(rows, (bytes, bytearray)):
            trace_path.write_bytes(rows)
        else:
            lines = [row if isinstance(row, str) else json.dumps(row) for row in rows]
            content = newline.join(lines) + (newline if lines else "")
            trace_path.write_bytes(content.encode("utf-8"))
        return inv_path, trace_path

    def run_cli_inproc(self, inv_path, trace_path):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = crt.main([str(inv_path), str(trace_path)])
        return code, json.loads(stdout.getvalue())

    def test_full_coverage_pass_with_not_exercised(self):
        inv_path, trace_path = self.write_files(make_inventory(), make_passing_rows())
        code, report = self.run_cli_inproc(inv_path, trace_path)
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["build_sha"], BUILD_SHA)
        self.assertEqual(report["table_version"], TABLE_VERSION)
        self.assertEqual(report["screen_coverage"], {"required": 2, "visited_in_both_locales": 2})
        self.assertEqual(report["used_keys"], 2)
        self.assertEqual(report["locales"]["en"]["requested"], 2)
        self.assertEqual(report["locales"]["en"]["exercised"], 2)
        self.assertEqual(report["locales"]["en"]["resolved"], 2)
        self.assertEqual(report["locales"]["ru"]["requested"], 3)
        self.assertEqual(report["locales"]["ru"]["exercised"], 2)
        self.assertEqual(report["locales"]["ru"]["not_exercised"], 1)
        self.assertEqual(report["locales"]["ru"]["resolved"], 2)
        self.assertEqual(report["missing_screens"], [])
        self.assertEqual(report["missing_observations"], [])
        self.assertEqual(report["unexercised_key_locales"], [])

    def test_missing_screen_and_not_exercised_only_screen_fail(self):
        inv = make_inventory(
            screens=[
                {"screen": "menu.main", "state": "static"},
                {"screen": "litter.breed_name", "state": "static"},
                {"screen": "hud.gameover", "state": "error"},
            ]
        )
        rows = make_passing_rows()
        rows.append(
            make_row(
                screen="hud.gameover",
                state="error",
                key="ui.menu.play",
                source="data/ui.json#/items/0/labelKey",
                locale="ru",
                result="not_exercised",
                value_len=0,
                seq=4,
            )
        )
        inv_path, trace_path = self.write_files(inv, rows)
        code, report = self.run_cli_inproc(inv_path, trace_path)
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["screen_coverage"], {"required": 3, "visited_in_both_locales": 2})
        self.assertEqual(
            report["missing_screens"],
            [
                {"screen": "hud.gameover", "state": "error", "locale": "en"},
                {"screen": "hud.gameover", "state": "error", "locale": "ru"},
            ],
        )

    def test_missing_key_empty_value_and_masked_fallback_fail(self):
        rows = [
            make_row(key="ui.menu.missing", locale="en", result="missing_key", value_len=0, seq=1),
            make_row(key="ui.menu.missing", locale="ru", result="missing_key", value_len=0, seq=1),
            make_row(
                screen="litter.breed_name",
                key="breed.landrace.name",
                source="data/breeds.json#/items/0/nameKey",
                locale="en",
                result="empty_value",
                value_len=0,
                seq=2,
            ),
            make_row(
                screen="litter.breed_name",
                key="breed.landrace.name",
                source="data/breeds.json#/items/0/nameKey",
                locale="ru",
                result="masked_fallback",
                value_len=8,
                seq=2,
            ),
        ]
        inv_path, trace_path = self.write_files(make_inventory(), rows)
        code, report = self.run_cli_inproc(inv_path, trace_path)
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(len(report["missing_key"]), 2)
        self.assertEqual(len(report["empty_value"]), 1)
        self.assertEqual(report["empty_value"][0]["locale"], "en")
        self.assertEqual(len(report["masked_fallback"]), 1)
        self.assertEqual(report["masked_fallback"][0]["locale"], "ru")

    def test_missing_ru_observation_and_unexercised_key_locale_fail(self):
        rows = [
            make_row(screen="menu.main", state="static", key="ui.menu.play", locale="en", result="resolved", value_len=4, seq=1),
            make_row(screen="menu.main", state="static", key="ui.menu.play", locale="ru", result="resolved", value_len=6, seq=1),
            make_row(
                screen="litter.breed_name",
                state="static",
                key="breed.landrace.name",
                source="data/breeds.json#/items/0/nameKey",
                locale="en",
                result="resolved",
                value_len=8,
                seq=2,
            ),
        ]
        inv_path, trace_path = self.write_files(make_inventory(), rows)
        code, report = self.run_cli_inproc(inv_path, trace_path)
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(
            report["missing_observations"],
            [
                {
                    "screen": "litter.breed_name",
                    "state": "static",
                    "key": "breed.landrace.name",
                    "source": "data/breeds.json#/items/0/nameKey",
                    "locale": "ru",
                }
            ],
        )
        self.assertEqual(report["unexercised_key_locales"], [{"key": "breed.landrace.name", "locale": "ru"}])

    def test_sha_and_table_version_verification(self):
        cases = [
            ("bad_inv_sha", make_inventory(build_sha="abc123"), make_passing_rows()),
            (
                "mixed_trace_sha",
                make_inventory(),
                [make_row(build_sha=OTHER_SHA, locale="en", seq=1)],
            ),
            (
                "mixed_table_version",
                make_inventory(),
                [make_row(table_version="other-table-v2", locale="en", seq=1)],
            ),
        ]
        for label, inv, rows in cases:
            with self.subTest(label=label):
                inv_path, trace_path = self.write_files(inv, rows)
                code, report = self.run_cli_inproc(inv_path, trace_path)
                self.assertEqual(code, 2)
                self.assertEqual(report["status"], "INVALID")

    def test_invalid_json_duplicates_and_empty_inputs(self):
        valid_inv = make_inventory()
        valid_rows = make_passing_rows()

        cases = [
            ("empty_inventory_screens", make_inventory(screens=[]), valid_rows),
            (
                "duplicate_inventory_screen",
                make_inventory(
                    screens=[
                        {"screen": "menu.main", "state": "static"},
                        {"screen": "menu.main", "state": "static"},
                    ]
                ),
                valid_rows,
            ),
            ("broken_json_inventory", b"{broken", valid_rows),
            ("duplicate_json_key_inventory", b'{"build_sha":"' + BUILD_SHA.encode() + b'","build_sha":"' + BUILD_SHA.encode() + b'","table_version":"v1","screens":[{"screen":"a","state":"b"}]}', valid_rows),
            ("utf8_bom_inventory", b"\xef\xbb\xbf" + json.dumps(valid_inv).encode("utf-8"), valid_rows),
            ("empty_trace", valid_inv, b""),
            ("broken_json_trace", valid_inv, ["{bad json"]),
            ("nan_constant_trace", valid_inv, ['{"screen":"a","state":"b","key":"k","source":"s","locale":"en","result":"resolved","value_len":1,"seq":NaN,"build_sha":"' + BUILD_SHA + '","table_version":"' + TABLE_VERSION + '"}']),
            (
                "duplicate_json_key_trace",
                valid_inv,
                ['{"screen":"menu.main","screen":"menu.main","state":"static","key":"ui.menu.play","source":"s","locale":"en","result":"resolved","value_len":4,"seq":1,"build_sha":"' + BUILD_SHA + '","table_version":"' + TABLE_VERSION + '"}'],
            ),
            (
                "duplicate_seq_per_locale",
                valid_inv,
                [
                    make_row(locale="en", seq=1),
                    make_row(locale="en", seq=1, key="ui.menu.other"),
                ],
            ),
            (
                "inconsistent_value_len_resolved",
                valid_inv,
                [make_row(result="resolved", value_len=0, seq=1)],
            ),
            (
                "inconsistent_value_len_empty",
                valid_inv,
                [make_row(result="empty_value", value_len=3, seq=1)],
            ),
            (
                "invalid_locale",
                valid_inv,
                [make_row(locale="de", seq=1)],
            ),
            (
                "invalid_result",
                valid_inv,
                [make_row(result="skipped", seq=1)],
            ),
        ]
        for label, inv, rows in cases:
            with self.subTest(label=label):
                inv_path, trace_path = self.write_files(inv, rows)
                code, report = self.run_cli_inproc(inv_path, trace_path)
                self.assertEqual(code, 2)
                self.assertEqual(report["status"], "INVALID")

    def test_strict_jsonl_line_endings_lf_and_crlf(self):
        inv_path, crlf_trace = self.write_files(make_inventory(), make_passing_rows(), newline="\r\n")
        code, report = self.run_cli_inproc(inv_path, crlf_trace)
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "PASS")

        lines = [json.dumps(r).encode("utf-8") for r in make_passing_rows()]
        cr_only_trace = self.tmp / "cr_only.jsonl"
        cr_only_trace.write_bytes(b"\r".join(lines) + b"\r")
        code, report = self.run_cli_inproc(inv_path, cr_only_trace)
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "INVALID")

    def test_bool_is_not_accepted_as_int(self):
        inv = make_inventory()
        for field in ("seq", "value_len"):
            for bad_val in (True, False, -1, 1.5):
                with self.subTest(field=field, bad_val=bad_val):
                    row = make_row()
                    row[field] = bad_val
                    inv_path, trace_path = self.write_files(inv, [row])
                    code, report = self.run_cli_inproc(inv_path, trace_path)
                    self.assertEqual(code, 2)
                    self.assertEqual(report["status"], "INVALID")

    def test_cli_subprocess_exit_codes(self):
        script = LOC_DIR / "check_runtime_trace.py"
        inv_path, pass_trace = self.write_files(make_inventory(), make_passing_rows())
        proc_pass = subprocess.run(
            [sys.executable, str(script), str(inv_path), str(pass_trace)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_pass.returncode, 0)
        self.assertEqual(json.loads(proc_pass.stdout)["status"], "PASS")

        fail_rows = [make_row(locale="en", result="empty_value", value_len=0, seq=1)]
        inv_path, fail_trace = self.write_files(make_inventory(), fail_rows)
        proc_fail = subprocess.run(
            [sys.executable, str(script), str(inv_path), str(fail_trace)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_fail.returncode, 1)
        self.assertEqual(json.loads(proc_fail.stdout)["status"], "FAIL")

        proc_missing = subprocess.run(
            [sys.executable, str(script), str(inv_path), str(self.tmp / "does_not_exist.jsonl")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_missing.returncode, 2)
        self.assertEqual(json.loads(proc_missing.stdout)["status"], "INVALID")


if __name__ == "__main__":
    unittest.main()
