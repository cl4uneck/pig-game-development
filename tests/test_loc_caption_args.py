"""M2 2.20.9: verify cutscene caption parameter alignment for tag and card."""
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IMPORT = ROOT / "tools/loc/import_strings.py"
CAPTIONS = {
    "tag": "death.electric_fence.title",
    "card": "death.electric_fence.card",
}


class CutsceneCaptionArgsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.content = Path(tmp.name) / "content"
        self.loc = self.content / "loc"
        self.loc.mkdir(parents=True)
        for name in ("actions.json", "glossary.csv", "electric_fence.cutscene.json", "death.csv"):
            shutil.copyfile(ROOT / "content/loc" / name, self.loc / name)
        (self.content / "deathclips").mkdir()
        shutil.copyfile(
            ROOT / "content/deathclips/electric_fence.none.json",
            self.content / "deathclips/electric_fence.none.json",
        )
        self.death_csv = self.loc / "death.csv"
        self.original_death_csv = self.death_csv.read_text(encoding="utf-8")
        self.spec_path = self.loc / "electric_fence.cutscene.json"
        self.out = self.content / "projection.json"

    def run_import(self, expected_exit):
        run = subprocess.run(
            [sys.executable, "-X", "utf8", IMPORT, "--content", self.content, "--out", self.out],
            cwd=ROOT,
            capture_output=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(run.returncode, expected_exit, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def replace_caption_arg(self, key, old="{number}", new="{count}"):
        with self.death_csv.open("r", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            fieldnames = reader.fieldnames
            rows = list(reader)
        found = False
        for row in rows:
            if row["key"] == key:
                for lang in ("en", "ru"):
                    self.assertIn(old, row[lang])
                    row[lang] = row[lang].replace(old, new)
                found = True
        self.assertTrue(found, f"missing key {key}")
        with self.death_csv.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fieldnames, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    def _assert_mismatch_then_restore(self, key):
        self.replace_caption_arg(key)
        report = self.run_import(1)
        self.assertFalse(self.out.exists())
        findings = report["findings"]
        codes = [f["code"] for f in findings]
        self.assertNotIn("placeholder_mismatch", codes)
        self.assertEqual(
            [("error", "clip_parameters", key, str(self.spec_path))],
            [(f["severity"], f["code"], f["key"], f["file"]) for f in findings],
        )

        self.death_csv.write_text(self.original_death_csv, encoding="utf-8", newline="\n")
        restored = self.run_import(0)
        self.assertEqual([], restored["findings"])
        self.assertTrue(self.out.exists())
        data = json.loads(self.out.read_text(encoding="utf-8"))
        by_key = {record["key"]: record for record in data["records"]}
        for caption_key in CAPTIONS.values():
            record = by_key[caption_key]
            self.assertTrue(record["smart_string"])
            for lang in ("en", "ru"):
                self.assertIn("{number}", record[lang])

    def test_tag_caption_parameter_mismatch(self):
        self._assert_mismatch_then_restore(CAPTIONS["tag"])

    def test_card_caption_parameter_mismatch(self):
        self._assert_mismatch_then_restore(CAPTIONS["card"])


if __name__ == "__main__":
    unittest.main()
