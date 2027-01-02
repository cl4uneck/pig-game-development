"""M2 2.20.14: damaged {input:<action>} tokens stop the Smart Strings export.

The gate must report every broken token with its key, form (column) and line, even when
en and ru repeat the same defect, and an explicitly missing --actions file is an error
instead of a silent skip of the action list.
"""
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools/loc"
COLUMNS = ["key", "context", "slot", "max_chars", "en", "ru", "en_one", "en_other",
           "ru_one", "ru_few", "ru_many", "ru_other", "origin_en", "origin_ru", "status"]


def row(key, en, ru, **forms):
    values = dict.fromkeys(COLUMNS, "")
    values.update(key=key, context="Hint", slot="body", en=en, ru=ru,
                  origin_en="human", origin_ru="human", status="draft")
    values.update(forms)
    return values


class InputTokenGateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.content = Path(tmp.name) / "content"
        self.loc = self.content / "loc"
        self.loc.mkdir(parents=True)
        for name in ("actions.json", "glossary.csv", "electric_fence.cutscene.json", "death.csv"):
            shutil.copyfile(ROOT / "content/loc" / name, self.loc / name)
        (self.content / "deathclips").mkdir()
        shutil.copyfile(ROOT / "content/deathclips/electric_fence.none.json",
                        self.content / "deathclips/electric_fence.none.json")
        self.ui = self.loc / "ui.csv"
        self.actions = self.loc / "actions.json"
        self.out = self.content / "projection.json"

    def write(self, *rows):
        with self.ui.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    def run_tool(self, script, *args):
        run = subprocess.run([sys.executable, "-X", "utf8", TOOLS / script, *args],
                             capture_output=True, encoding="utf-8", cwd=ROOT, timeout=60)
        return run.returncode, run.stdout + run.stderr

    def check(self, actions=None):
        code, out = self.run_tool("check_strings.py", self.loc, "--actions",
                                  self.actions if actions is None else actions,
                                  "--glossary", self.loc / "glossary.csv")
        return code, json.loads(out)

    def importer(self):
        code, out = self.run_tool("import_strings.py", "--content", self.content, "--out", self.out)
        return code, json.loads(out)

    @staticmethod
    def by_code(report, code):
        return [finding for finding in report["findings"] if finding["code"] == code]

    def test_truncated_token_reports_key_form_and_column_for_both_languages(self):
        self.write(row("ui.hint.submit", "Press {input:ui_submit", "Нажми {input:ui_submit"))
        code, report = self.check()
        self.assertEqual(1, code, report)
        findings = self.by_code(report, "bad_input_token")
        self.assertEqual(["en", "ru"], [finding["column"] for finding in findings])
        for finding in findings:
            self.assertEqual("ui.hint.submit", finding["key"])
            self.assertEqual(2, finding["line"])
            self.assertEqual(str(self.ui), finding["file"])
            self.assertIn("{input:ui_submit", finding["message"])
            self.assertIn("unclosed", finding["message"])
        code, report = self.importer()
        self.assertEqual(1, code, report)
        self.assertEqual(["en", "ru"], [finding["column"]
                                        for finding in self.by_code(report, "bad_input_token")])
        self.assertFalse(self.out.exists())

    def test_extra_closing_brace_is_rejected_before_export(self):
        self.write(row("ui.hint.submit", "{input:ui_submit}}", "{input:ui_submit}"))
        code, report = self.check()
        self.assertEqual(1, code, report)
        findings = self.by_code(report, "bad_input_token")
        self.assertEqual(["en"], [finding["column"] for finding in findings])
        self.assertEqual("ui.hint.submit", findings[0]["key"])
        self.assertIn("stray", findings[0]["message"])
        self.assertEqual(1, self.importer()[0])
        self.assertFalse(self.out.exists())

    def test_broken_syntax_is_rejected_in_every_form(self):
        for token in ("{input:}", "{Input:ui_submit}", "{input: ui_submit}",
                      "{input:ui_submit extra}", "{input_ui_submit}", "{input}"):
            with self.subTest(token=token):
                self.write(row("ui.hint.submit", token, token))
                code, report = self.check()
                self.assertEqual(1, code, report)
                findings = self.by_code(report, "bad_input_token")
                self.assertEqual(["en", "ru"], [finding["column"] for finding in findings])
                self.assertTrue(all(finding["key"] == "ui.hint.submit" for finding in findings))

    def test_unknown_action_is_reported_for_each_language(self):
        self.write(row("ui.hint.submit", "{input:ui_launch}", "{input:ui_launch}"))
        code, report = self.check()
        self.assertEqual(1, code, report)
        findings = self.by_code(report, "unknown_input_action")
        self.assertEqual(["en", "ru"], [finding["column"] for finding in findings])
        for finding in findings:
            self.assertEqual("ui.hint.submit", finding["key"])
            self.assertEqual(2, finding["line"])
            self.assertIn("{input:ui_launch}", finding["message"])
        self.assertEqual(1, self.importer()[0])
        self.assertFalse(self.out.exists())

    def test_input_named_parameter_survives_projection(self):
        self.write(row("ui.hint.submit", "{inputCount}", "{inputCount}"))
        code, report = self.check()
        self.assertEqual(0, code, report)
        self.assertEqual([], self.by_code(report, "bad_input_token"))
        code, report = self.importer()
        self.assertEqual(0, code, report)
        record = next(record for record in json.loads(self.out.read_text(encoding="utf-8"))["records"]
                      if record["key"] == "ui.hint.submit")
        self.assertEqual("{inputCount}", record["en"])
        self.assertEqual("{inputCount}", record["ru"])

    def test_leading_space_and_extra_opening_brace_stop_projection(self):
        for token in ("{ input:ui_submit}", "{{input:ui_submit}"):
            with self.subTest(token=token):
                self.write(row("ui.hint.submit", token, token))
                for command in (self.check, self.importer):
                    code, report = command()
                    self.assertEqual(1, code, report)
                    self.assertEqual(["en", "ru"], [finding["column"] for finding in
                                                    self.by_code(report, "bad_input_token")])
                self.assertFalse(self.out.exists())

    def test_missing_actions_file_is_an_error_not_a_silent_skip(self):
        self.write(row("ui.hint.submit", "{input:ui_launch}", "{input:ui_launch}"))
        missing = self.loc / "missing-actions.json"
        code, out = self.run_tool("check_strings.py", self.loc, "--actions", missing,
                                  "--glossary", self.loc / "glossary.csv")
        self.assertEqual(2, code, out)
        error = json.loads(out)["error"]
        self.assertIn("actions file not found", error)
        self.assertIn(str(missing), error)
        code, report = self.check()
        self.assertEqual(1, code, report)
        self.assertEqual(["en", "ru"], [finding["column"]
                                        for finding in self.by_code(report, "unknown_input_action")])

    def test_valid_tokens_parameters_and_plural_forms_survive(self):
        plural = dict(en_one="{input:ui_submit} {n} day",
                      en_other="{input:ui_submit} {n} days",
                      ru_one="{input:ui_submit} {n} день",
                      ru_few="{input:ui_submit} {n} дня",
                      ru_many="{input:ui_submit} {n} дней",
                      ru_other="{input:ui_submit} {n} дня")
        self.write(
            row("ui.hint.submit", "{input:ui_submit} {player}", "{input:ui_submit} {player}"),
            row("ui.hud.days", "", "", **plural),
        )
        code, report = self.check()
        self.assertEqual(0, code, report)
        self.assertEqual([], self.by_code(report, "bad_input_token"))
        code, report = self.importer()
        self.assertEqual(0, code, report)
        records = {record["key"]: record
                   for record in json.loads(self.out.read_text(encoding="utf-8"))["records"]}
        hint = records["ui.hint.submit"]
        self.assertEqual("{input:ui_submit} {player}", hint["en"])
        self.assertEqual("{input:ui_submit} {player}", hint["ru"])
        self.assertTrue(hint["smart_string"])
        days = records["ui.hud.days"]
        self.assertEqual("{n:plural:{input:ui_submit} {n} день|{input:ui_submit} {n} дня|"
                         "{input:ui_submit} {n} дней|{input:ui_submit} {n} дня}", days["ru"])
        self.assertIn("{input:ui_submit}", days["en"])
        self.assertTrue(days["smart_string"])

    def test_token_only_string_stays_a_plain_glyph_reference(self):
        self.write(row("ui.hint.submit", "{input:ui_submit}", "{input:ui_submit}"))
        self.assertEqual(0, self.check()[0])
        self.assertEqual(0, self.importer()[0])
        record = next(record for record in
                      json.loads(self.out.read_text(encoding="utf-8"))["records"]
                      if record["key"] == "ui.hint.submit")
        self.assertEqual("{input:ui_submit}", record["en"])
        self.assertEqual("{input:ui_submit}", record["ru"])
        self.assertIs(False, record["smart_string"])

    def test_broken_token_in_a_plural_form_names_that_form(self):
        plural = dict(en_one="{n} day", en_other="{n} days",
                      ru_one="{input:ui_submit} {n} день",
                      ru_few="{input:ui_submit {n} дня",
                      ru_many="{input:ui_submit} {n} дней",
                      ru_other="{input:ui_submit} {n} дня")
        self.write(row("ui.hud.days", "", "", **plural))
        code, report = self.check()
        self.assertEqual(1, code, report)
        findings = self.by_code(report, "bad_input_token")
        self.assertEqual(["ru_few"], [finding["column"] for finding in findings])
        self.assertEqual("ui.hud.days", findings[0]["key"])
        self.assertIn("{input:ui_submit", findings[0]["message"])
        self.assertEqual(1, self.importer()[0])
        self.assertFalse(self.out.exists())

    def test_repository_corpus_has_no_broken_tokens(self):
        code, out = self.run_tool("check_strings.py", ROOT / "content/loc",
                                  "--actions", ROOT / "content/loc/actions.json",
                                  "--glossary", ROOT / "content/loc/glossary.csv")
        report = json.loads(out)
        self.assertEqual(0, code, [finding for finding in report["findings"]
                                   if finding["severity"] == "error"])
        self.assertEqual([], self.by_code(report, "bad_input_token"))


if __name__ == "__main__":
    unittest.main()
