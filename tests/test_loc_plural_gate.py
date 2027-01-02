"""M2 2.20.6: ru_other is mandatory for the import, only a warning for the checker (Б7, ADR-015).

One temporary corpus without ru_other, same real CLIs from tools/loc, no Unity, no repo corpus edits.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools/loc"
HEADER = ("key,context,slot,max_chars,en,ru,en_one,en_other,ru_one,ru_few,ru_many,"
          "ru_other,origin_en,origin_ru,status\n")
PLURAL = ("ui.hud.days,HUD,body,40,,,{n} day,{n} days,{n} день,{n} дня,{n} дней,%s,"
          "ai_translated,ai_draft,draft\n")


class RuOtherGateTest(unittest.TestCase):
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
        self.out = self.content / "projection.json"

    def corpus(self, ru_other):
        self.ui.write_text(HEADER + PLURAL % ru_other, encoding="utf-8")

    def cli(self, script, *args):
        run = subprocess.run([sys.executable, "-X", "utf8", TOOLS / script, *args],
                             capture_output=True, encoding="utf-8", cwd=ROOT, timeout=60)
        return run.returncode, run.stdout + run.stderr

    def check(self):
        code, out = self.cli("check_strings.py", self.loc, "--actions", self.loc / "actions.json",
                             "--glossary", self.loc / "glossary.csv")
        return code, json.loads(out)["findings"]

    def importer(self):
        code, out = self.cli("import_strings.py", "--content", self.content, "--out", self.out)
        return code, json.loads(out)["findings"]

    @staticmethod
    def other(findings):
        return [f for f in findings if f["code"] == "plural_missing_other"]

    def test_missing_ru_other_warns_in_checker_but_fails_import(self):
        self.corpus("")
        code, findings = self.check()
        self.assertEqual(0, code, findings)
        self.assertEqual(["warning"], [f["severity"] for f in self.other(findings)])
        self.assertEqual("ui.hud.days", self.other(findings)[0]["key"])
        code, findings = self.importer()
        self.assertEqual(1, code, findings)
        self.assertEqual(["error"], [f["severity"] for f in self.other(findings)])
        self.assertFalse(self.out.exists())

    def test_restored_ru_other_is_fourth_ru_branch(self):
        self.corpus("")
        self.assertEqual(1, self.importer()[0])
        self.corpus("{n} кг")
        code, findings = self.check()
        self.assertEqual(0, code, findings)
        self.assertEqual([], self.other(findings))
        code, findings = self.importer()
        self.assertEqual(0, code, findings)
        self.assertEqual([], self.other(findings))
        record = next(r for r in json.loads(self.out.read_text(encoding="utf-8"))["records"]
                      if r["key"] == "ui.hud.days")
        self.assertTrue(record["smart_string"])
        self.assertEqual("{n:plural:{n} день|{n} дня|{n} дней|{n} кг}", record["ru"])


if __name__ == "__main__":
    unittest.main()
