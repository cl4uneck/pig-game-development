"""Exercise the UXML lint CLI with repository fixtures and isolated inputs."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parent
ROOT = UI.parents[1]


class LintUxmlTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, name, contents):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
        return path

    def run_lint(self, path, expected_exit, *args):
        run = subprocess.run(
            [sys.executable, "-B", str(UI / "lint_uxml.py"), str(path), "--json", *map(str, args)],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(run.returncode, expected_exit, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def test_green_examples(self):
        report = self.run_lint("tools/ui/examples", 0)
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["checked_files"], [
            "tools/ui/examples/litter.uss", "tools/ui/examples/litter.uxml",
        ])

    def test_red_examples_have_all_six_rule_errors(self):
        report = self.run_lint("tools/ui/examples-red", 1)
        self.assertEqual({code: count for code, count in report["counts"].items() if count}, {
            "hardcoded_text": 1, "unknown_loc_key": 1, "missing_uss_class": 1,
            "missing_stylesheet": 1, "empty_name": 1, "duplicate_name": 1,
        })
        self.assertEqual({item["code"]: item["line"] for item in report["findings"]}, {
            "missing_stylesheet": 3, "hardcoded_text": 4, "missing_uss_class": 4,
            "unknown_loc_key": 5, "empty_name": 5, "duplicate_name": 7,
        })
        self.assertEqual({item["file"] for item in report["findings"]}, {"tools/ui/examples-red/litter.uxml"})

    def test_empty_directory_is_input_error(self):
        self.write("stray.uss", ".label { color: white; }")
        report = self.run_lint(self.root, 2)
        self.assertEqual(report["counts"]["input_error"], 1)
        self.assertEqual(report["checked_files"], [])

    def test_text_attributes_and_input_hints(self):
        uxml = self.write("screen.uxml", """<UXML>
    <TextField name="search" placeholder="Hold {input:interact}"
        label="breed.landrace.name" tooltip="{input:interact}" />
    <Label label="Plain label" tooltip="Press Esc {input:interact}"
        placeholder="{input:UP}" text="Plain text" />
    <Label text="{name}" />
    <Label text="{input:interact} {input:}" />
</UXML>
""")
        report = self.run_lint(uxml, 1)
        self.assertEqual(report["counts"]["hardcoded_text"], 6)
        self.assertEqual([item["line"] for item in report["findings"]], [4, 4, 4, 4, 6, 7])

    def test_csv_tables_ignore_pseudo_and_glossary(self):
        self.write("loc/ui.csv",
                   'key,context,max_chars,en,ru,origin_en,origin_ru,status\n'
                   'ui.menu.play,"with comma,\nand newline",12,Play,Play,human,human,draft\n')
        self.write("loc/actions.json", '{"actions": ["interact"]}\n')
        self.write("loc/glossary.csv", "key\nui.menu.term\n")
        self.write("loc/ui.pseudo.csv", "key\nui.menu.pseudo\n")
        uxml = self.write("screen.uxml", """<UXML>
    <Label text="ui.menu.play" />
    <Label text="ui.menu.term" />
    <Label text="ui.menu.pseudo" />
</UXML>
""")
        report = self.run_lint(uxml, 1, "--loc", self.root / "loc")
        self.assertEqual([item["line"] for item in report["findings"]], [3, 4])
        self.assertEqual(report["counts"]["unknown_loc_key"], 2)

    def test_imports_are_relative_and_classes_are_document_local(self):
        self.write("main.uss", '@import url("styles/other sheet.uss");\n')
        self.write("styles/other sheet.uss", '@import "../main.uss";\n.a.b:hover { color: white; }\n')
        self.write("nested/first.uxml", '<UXML><Style src="../main.uss" /><Button name="ok" class="a b" /></UXML>')
        second = self.write("nested/second.uxml", '<UXML><Button name="ok" class="a" /></UXML>')
        report = self.run_lint(self.root, 1)
        self.assertEqual(len(report["checked_files"]), 4)
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(report["findings"][0]["code"], "missing_uss_class")
        self.assertEqual(report["findings"][0]["file"], second.as_posix())

    def test_missing_import_reports_line_in_stylesheet(self):
        self.write("main.uss", '/* Header */\n@import "missing.uss";\n')
        uxml = self.write("screen.uxml", '<UXML><Style src="main.uss" /></UXML>')
        report = self.run_lint(uxml, 1)
        self.assertEqual(report["counts"]["missing_stylesheet"], 1)
        self.assertTrue(report["findings"][0]["file"].endswith("/main.uss"))
        self.assertEqual(report["findings"][0]["line"], 2)

    def test_focusable_noninteractive_element_requires_name(self):
        uxml = self.write("screen.uxml", """<UXML>
    <VisualElement focusable="true" name=" " />
    <VisualElement focusable="false" />
    <TextField />
</UXML>
""")
        report = self.run_lint(uxml, 1)
        self.assertEqual(report["counts"]["empty_name"], 2)
        self.assertEqual([item["line"] for item in report["findings"]], [2, 4])

    def test_explicit_focusable_overrides_interactive_default(self):
        uxml = self.write("screen.uxml", """<UXML>
    <Button focusable="false" text="breed.landrace.name" />
    <Button focusable="true" />
    <Button />
</UXML>
""")
        report = self.run_lint(uxml, 1)
        self.assertEqual(report["counts"]["empty_name"], 2)
        self.assertEqual([item["line"] for item in report["findings"]], [3, 4])

    def test_invalid_xml_reports_parse_line(self):
        uxml = self.write("screen.uxml", "<UXML>\n<Label>\n</UXML>\n")
        report = self.run_lint(uxml, 1)
        self.assertEqual(report["counts"]["invalid_uxml"], 1)
        self.assertEqual(report["findings"][0]["line"], 3)

    def test_unknown_input_action_is_rejected(self):
        self.write("loc/ui.csv", "key,en,ru\nui.menu.play,Play,Играть\n")
        self.write("loc/actions.json", '{"actions": ["interact"]}\n')
        uxml = self.write("screen.uxml", '<UXML><Label text="{input:nonexistent_action_xyz}" /></UXML>\n')
        report = self.run_lint(uxml, 1, "--loc", self.root / "loc")
        self.assertEqual(report["counts"]["hardcoded_text"], 1)
        self.assertEqual(report["findings"][0]["line"], 1)

    def test_valid_input_action_passes(self):
        self.write("loc/ui.csv", "key,en,ru\nui.menu.play,Play,Играть\n")
        self.write("loc/actions.json", '{"actions": ["interact"]}\n')
        uxml = self.write("screen.uxml", '<UXML><Label text="{input:interact}" /></UXML>\n')
        report = self.run_lint(uxml, 0, "--loc", self.root / "loc")
        self.assertEqual(report["findings"], [])

    def test_missing_actions_json_is_input_error(self):
        self.write("loc/ui.csv", "key,en,ru\nui.menu.play,Play,Играть\n")
        uxml = self.write("screen.uxml", '<UXML><Label text="{input:interact}" /></UXML>\n')
        report = self.run_lint(uxml, 2, "--loc", self.root / "loc")
        self.assertEqual(report["counts"]["input_error"], 1)
        self.assertIn("actions.json", report["findings"][0]["message"])
