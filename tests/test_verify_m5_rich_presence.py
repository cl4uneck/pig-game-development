"""Тесты tools/verify_m5_rich_presence.py — S1-S4, N1, N2, CLI (issue #1200)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import verify_m5_rich_presence as vr  # noqa: E402


def catalog_entry(achievement_id: str, key: str, en: str = "Synthetic", ru: str = "Синтетическое") -> dict:
    return {"achievementId": achievement_id, "key": key, "en": en, "ru": ru}


def good_catalog() -> dict:
    return {
        "entries": [
            catalog_entry("ach.example.a", "rp.state.example_a", "Synthetic state A", "Синтетическое состояние A"),
            catalog_entry("ach.example.b", "rp.state.example_b", "Synthetic state B", "Синтетическое состояние B"),
        ]
    }


def good_report() -> dict:
    return {
        "resultSchemaVersion": 1,
        "runId": "M5-RP-20261215-01",
        "scenario": "S1",
        "replay": {
            "initialKey": "rp.state.example_a",
            "eventKey": "rp.state.example_b",
            "eventId": "example-event-01",
            "observedAfterFirst": "rp.state.example_b",
            "observedAfterRepeat": "rp.state.example_b",
            "sideEffectsAfterRepeat": 1,
            "lastAppliedEventId": "example-event-01",
        },
    }


class CatalogTests(unittest.TestCase):
    def test_s1_unique_ids_and_full_locales_pass(self):
        result = vr.validate_catalog(good_catalog())
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["duplicateIds"], [])
        self.assertEqual(result["missingLocale"], [])
        self.assertEqual(result["entryCount"], 2)

    def test_n1_s3_duplicate_id_detected(self):
        catalog = good_catalog()
        catalog["entries"].append(
            catalog_entry("ach.example.b", "rp.state.example_dupe", "Dupe", "Дубль")
        )
        result = vr.validate_catalog(catalog)
        self.assertEqual(result["duplicateIds"], ["ach.example.b"])
        self.assertTrue(any("ach.example.b" in e for e in result["errors"]))
        self.assertTrue(any("rp.state.example_b" in e and "rp.state.example_dupe" in e
                            for e in result["errors"]))

    def test_n2_s2_missing_ru_named(self):
        catalog = good_catalog()
        del catalog["entries"][1]["ru"]
        result = vr.validate_catalog(catalog)
        self.assertEqual(result["missingLocale"], [
            {"achievementId": "ach.example.b", "key": "rp.state.example_b", "language": "ru"}
        ])

    def test_n2_missing_en_named(self):
        catalog = good_catalog()
        catalog["entries"][0]["en"] = None
        result = vr.validate_catalog(catalog)
        self.assertEqual(result["missingLocale"], [
            {"achievementId": "ach.example.a", "key": "rp.state.example_a", "language": "en"}
        ])

    def test_n2_empty_translation_counts_as_missing(self):
        catalog = good_catalog()
        catalog["entries"][1]["ru"] = "   "
        result = vr.validate_catalog(catalog)
        self.assertEqual(
            result["missingLocale"],
            [{"achievementId": "ach.example.b", "key": "rp.state.example_b", "language": "ru"}],
        )

    def test_n2_one_line_per_missing_language(self):
        catalog = good_catalog()
        catalog["entries"][0]["en"] = ""
        del catalog["entries"][0]["ru"]
        result = vr.validate_catalog(catalog)
        languages = sorted(m["language"] for m in result["missingLocale"])
        self.assertEqual(languages, ["en", "ru"])
        self.assertEqual(len(result["errors"]), 2)

    def test_n2_bad_entry_shape_reported(self):
        result = vr.validate_catalog({"entries": ["not-an-object", 42]})
        self.assertEqual(len(result["errors"]), 2)
        self.assertTrue(all("ожидается JSON-объект" in e for e in result["errors"]))

    def test_n2_bad_top_level_shape_reported(self):
        for raw in (None, 42, "x", {"no_entries": []}):
            result = vr.validate_catalog(raw)
            self.assertTrue(result["errors"], raw)


class ReplayTests(unittest.TestCase):
    def test_s1_trace_pass(self):
        result = vr.validate_replay(good_report())
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["checked"])

    def test_s4_repeat_delivery_keeps_b_and_single_side_effect(self):
        report = good_report()
        report["scenario"] = "S4"
        report["replay"]["observedAfterFirst"] = None
        result = vr.validate_replay(report)
        self.assertEqual(result["errors"], [])

    def test_replay_reset_to_a_fails(self):
        report = good_report()
        report["replay"]["observedAfterRepeat"] = "rp.state.example_a"
        result = vr.validate_replay(report)
        self.assertTrue(any("observedAfterRepeat" in e for e in result["errors"]))

    def test_replay_third_value_after_repeat_fails(self):
        report = good_report()
        report["replay"]["observedAfterRepeat"] = "rp.state.example_c"
        result = vr.validate_replay(report)
        self.assertTrue(any("observedAfterRepeat" in e for e in result["errors"]))

    def test_replay_side_effect_growth_fails(self):
        report = good_report()
        report["replay"]["sideEffectsAfterRepeat"] = 2
        result = vr.validate_replay(report)
        self.assertTrue(any("sideEffectsAfterRepeat" in e for e in result["errors"]))

    def test_replay_last_applied_event_id_change_fails(self):
        report = good_report()
        report["replay"]["lastAppliedEventId"] = "example-event-02"
        result = vr.validate_replay(report)
        self.assertTrue(any("lastAppliedEventId" in e for e in result["errors"]))

    def test_replay_unmeasured_states_fail(self):
        report = good_report()
        report["replay"]["observedAfterRepeat"] = None
        report["replay"]["sideEffectsAfterRepeat"] = None
        result = vr.validate_replay(report)
        self.assertEqual(len(result["errors"]), 2)

    def test_replay_wrong_first_observation_fails(self):
        report = good_report()
        report["replay"]["observedAfterFirst"] = "rp.state.example_a"
        result = vr.validate_replay(report)
        self.assertTrue(any("observedAfterFirst" in e for e in result["errors"]))

    def test_replay_missing_replay_block_fails(self):
        result = vr.validate_replay({"resultSchemaVersion": 1})
        self.assertFalse(result["checked"])
        self.assertTrue(any("replay" in e for e in result["errors"]))

    def test_replay_same_initial_and_event_key_fails(self):
        report = good_report()
        report["replay"]["initialKey"] = "rp.state.example_b"
        result = vr.validate_replay(report)
        self.assertTrue(any("initialKey" in e for e in result["errors"]))


class VerifyTests(unittest.TestCase):
    def test_s1_full_pass(self):
        report = vr.verify(good_catalog(), good_report())
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["failures"], [])

    def test_s3_catalog_only_duplicate(self):
        catalog = good_catalog()
        catalog["entries"].append(catalog_entry("ach.example.b", "rp.state.example_dupe"))
        report = vr.verify(catalog, None)
        self.assertEqual(report["verdict"], "FAIL_DUPLICATE_ID")
        self.assertEqual(report["catalog"]["duplicateIds"], ["ach.example.b"])

    def test_s2_mixed_game_ok_catalog_missing_ru_is_fail_with_link(self):
        catalog = good_catalog()
        del catalog["entries"][1]["ru"]
        report = vr.verify(catalog, good_report())
        self.assertEqual(report["verdict"], "FAIL_MISSING_LOCALE")
        self.assertTrue(report["replay"]["checked"])
        self.assertEqual(report["replay"]["errors"], [])

    def test_both_links_failing_gives_fail(self):
        catalog = good_catalog()
        catalog["entries"].append(catalog_entry("ach.example.b", "rp.state.example_dupe"))
        report_doc = good_report()
        report_doc["replay"]["observedAfterRepeat"] = "rp.state.example_a"
        report = vr.verify(catalog, report_doc)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertEqual(sorted(report["failures"]),
                         ["FAIL_DUPLICATE_ID", "FAIL_REPLAY"])

    def test_malformed_replay_report_gives_fail_replay(self):
        report = vr.verify(good_catalog(), {"replay": "nope"})
        self.assertEqual(report["verdict"], "FAIL_REPLAY")

    def test_report_json_is_deterministic(self):
        catalog = good_catalog()
        del catalog["entries"][1]["ru"]
        one = vr.format_report_json(vr.verify(catalog, good_report()))
        two = vr.format_report_json(vr.verify(catalog, good_report()))
        self.assertEqual(one, two)
        self.assertNotIn("NaN", one)
        self.assertNotIn("Infinity", one)

    def test_strict_json_rejects_duplicate_keys(self):
        with self.assertRaises(ValueError):
            vr.loads_strict('{"a": 1, "a": 2}')

    def test_strict_json_rejects_nonfinite(self):
        with self.assertRaises(ValueError):
            vr.loads_strict('{"a": NaN}')


class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name: str, data) -> Path:
        path = self.tmp / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def run_cli(self, *argv: str) -> subprocess.CompletedProcess:
        script = Path(__file__).resolve().parent.parent / "tools" / "verify_m5_rich_presence.py"
        return subprocess.run(
            [sys.executable, str(script), *argv],
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
            encoding="utf-8", errors="replace",
        )

    def test_help_exit_zero(self):
        proc = self.run_cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--catalog", proc.stdout)

    def test_s1_pass_exit_zero_and_json_report(self):
        catalog = self.write("catalog.json", good_catalog())
        report = self.write("report.json", good_report())
        proc = self.run_cli("--catalog", str(catalog), "--report", str(report), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        parsed = json.loads(proc.stdout)
        self.assertEqual(parsed["verdict"], "PASS")
        self.assertEqual(parsed["catalog"]["missingLocale"], [])

    def test_catalog_only_run_supported(self):
        catalog = self.write("catalog.json", good_catalog())
        proc = self.run_cli("--catalog", str(catalog), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "PASS")

    def test_s3_duplicate_exit_one(self):
        catalog = good_catalog()
        catalog["entries"].append(catalog_entry("ach.example.b", "rp.state.example_dupe"))
        proc = self.run_cli("--catalog", str(self.write("catalog.json", catalog)), "--json")
        self.assertEqual(proc.returncode, 1)
        parsed = json.loads(proc.stdout)
        self.assertEqual(parsed["verdict"], "FAIL_DUPLICATE_ID")

    def test_s2_missing_locale_exit_one(self):
        catalog = good_catalog()
        del catalog["entries"][1]["ru"]
        proc = self.run_cli("--catalog", str(self.write("catalog.json", catalog)))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FAIL_MISSING_LOCALE", proc.stdout)
        self.assertIn("ru", proc.stdout)

    def test_replay_failure_exit_one(self):
        catalog = self.write("catalog.json", good_catalog())
        report_doc = good_report()
        report_doc["replay"]["sideEffectsAfterRepeat"] = 2
        proc = self.run_cli("--catalog", str(catalog), "--report",
                            str(self.write("report.json", report_doc)), "--json")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "FAIL_REPLAY")

    def test_missing_catalog_file_exit_two(self):
        proc = self.run_cli("--catalog", str(self.tmp / "nope.json"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ERROR", proc.stderr)

    def test_missing_report_file_exit_two(self):
        catalog = self.write("catalog.json", good_catalog())
        proc = self.run_cli("--catalog", str(catalog), "--report", str(self.tmp / "nope.json"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ERROR", proc.stderr)

    def test_malformed_catalog_json_exit_one(self):
        path = self.tmp / "bad.json"
        path.write_text("{not json", encoding="utf-8")
        proc = self.run_cli("--catalog", str(path), "--json")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "FAIL")

    def test_output_flag_writes_file(self):
        catalog = self.write("catalog.json", good_catalog())
        out = self.tmp / "out" / "report.json"
        proc = self.run_cli("--catalog", str(catalog), "--output", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["verdict"], "PASS")

    def test_missing_required_argument_exit_two(self):
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
