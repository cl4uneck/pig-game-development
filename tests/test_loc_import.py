"""M2 2.20: the five predeclared cases in docs/qa/m2-text-gate-defect-cases.md."""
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
PLAY = "ui.menu.play,Menu,button,32,Play,Играть,,,,,,,ai_translated,ai_draft,draft\n"


class ImportTest(unittest.TestCase):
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
        self.ui.write_text(HEADER + PLAY, encoding="utf-8")
        self.out = self.content / "projection.json"

    def command(self, expected, *args):
        run = subprocess.run([sys.executable, "-X", "utf8", *args], capture_output=True,
                             encoding="utf-8", cwd=ROOT, timeout=60)
        self.assertEqual(expected, run.returncode, run.stdout + run.stderr)
        return run.stdout

    def run_import(self, expected=0):
        return json.loads(self.command(expected, TOOLS / "import_strings.py", "--content",
                                       self.content, "--out", self.out))

    def defect(self, code):
        findings = self.run_import(1)["findings"]
        self.assertFalse(self.out.exists())
        self.assertIn(code, [f["code"] for f in findings])
        return next(f for f in findings if f["code"] == code)

    def test_1_duplicate_key(self):
        self.ui.write_text(HEADER + PLAY * 2, encoding="utf-8")
        self.defect("duplicate_key")

    def test_2_missing_reference(self):
        path = self.content / "narrative/prologue.json"
        path.parent.mkdir()
        path.write_text('{"textKeys":["ui.menu.play","ui.hint.push_gate"]}', encoding="utf-8")
        error = self.defect("missing_key")
        self.assertEqual(("ui.hint.push_gate", str(path)), (error["key"], error["file"]))

    def test_3_missing_ru(self):
        self.ui.write_text(HEADER + PLAY.replace("Играть", ""), encoding="utf-8")
        self.defect("missing_ru")

    def test_4_placeholder_mismatch(self):
        self.ui.write_text(HEADER + PLAY.replace("Play,Играть", "{name},{player}"), encoding="utf-8")
        self.defect("placeholder_mismatch")

    def test_5_bom(self):
        self.ui.write_bytes(b"\xef\xbb\xbf" + self.ui.read_bytes())
        self.defect("bom")

    def test_keyboard_literal(self):
        self.ui.write_text(HEADER + PLAY.replace("Play", "Press E"), encoding="utf-8")
        self.defect("literal_key_name")

    def test_unknown_input(self):
        self.ui.write_text(HEADER + PLAY.replace("Play,Играть", "{input:bad},{input:bad}"), encoding="utf-8")
        self.defect("unknown_input_action")

    def test_glossary(self):
        self.ui.write_text(HEADER + PLAY.replace("Играть", "кабан"), encoding="utf-8")
        self.defect("glossary_forbidden")

    def test_whitespace_in_ru_one_preserves_plain_text(self):
        fields = PLAY.split(",")
        fields[HEADER.split(",").index("ru_one")] = " "
        self.ui.write_text(HEADER + ",".join(fields), encoding="utf-8")
        self.run_import()
        records = json.loads(self.out.read_text(encoding="utf-8"))["records"]
        record = next(r for r in records if r["key"] == "ui.menu.play")
        self.assertEqual("Play", record["en"])
        self.assertEqual("Играть", record["ru"])
        self.assertIs(record["smart_string"], False)

    def test_plural_and_reimport(self):
        plural = "ui.hud.days,HUD,body,40,,,{n} day,{n} days,{n} день,{n} дня,{n} дней,{n} дня,ai_translated,ai_draft,draft\n"
        self.ui.write_text(HEADER + PLAY + plural, encoding="utf-8")
        self.run_import()
        first = self.out.rename(self.content / "first.json")
        record = next(x for x in json.loads(first.read_text(encoding="utf-8"))["records"]
                      if x["key"] == "ui.hud.days")
        self.assertTrue(record["smart_string"])
        self.assertEqual("{n:plural:{n} день|{n} дня|{n} дней|{n} дня}", record["ru"])
        self.ui.write_text(HEADER + plural + PLAY, encoding="utf-8")
        self.run_import()
        self.command(0, TOOLS / "compare_projection.py", first, self.out)
        self.out.unlink()
        self.ui.write_text(HEADER + plural.replace("{n} дней", ""), encoding="utf-8")
        self.defect("plural_missing_form")

    def test_clip(self):
        self.run_import()
        data = json.loads(self.out.read_text(encoding="utf-8"))
        scene = data["cutscene"]
        self.assertEqual("electric_fence.none", scene["sequence"]["id"])
        for key in scene["captions"].values():
            record = next(r for r in data["records"] if r["key"] == key)
            for language in ("ru", "en"):
                self.assertIn("{number}", record[language])
        self.out.unlink()
        path = self.loc / "electric_fence.cutscene.json"
        path.write_text(path.read_text(encoding="utf-8").replace(".title", ".card"), encoding="utf-8")
        self.defect("clip_mismatch")

    def test_repository_corpus(self):
        self.command(0, TOOLS / "import_strings.py", "--out", self.out)
        self.command(0, TOOLS / "hardcoded_scan.py", "--coverage")

    def test_cs(self):
        path = self.content / "Hud.cs"
        path.write_text('a.text = "Play"; b.text = "ui.menu.missing"; c.text = "ui.menu.play";', encoding="utf-8")
        result = json.loads(self.command(1, TOOLS / "hardcoded_scan.py", path, "--coverage",
                                         "--loc", self.loc, "--json"))
        self.assertEqual(["hardcoded_text", "missing_key"], [f["code"] for f in result["findings"]])
