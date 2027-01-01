"""M2 2.20.7: validate nested content translation references via the CLI."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


IMPORT = Path(__file__).resolve().parents[1] / "tools/loc/import_strings.py"
FIELDS = ("nameKey", "descKey", "textKey", "textKeys[0]", "textKeys[1]")


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


class NestedReferencesTest(unittest.TestCase):
    def test_nested_references_in_each_content_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            content = root / "content"
            loc = content / "loc"
            loc.mkdir(parents=True)
            (loc / "actions.json").write_text("[]", encoding="utf-8")
            (loc / "glossary.csv").write_text(
                "term,ru,en,forbidden_ru,forbidden_en,notes\n", encoding="utf-8")
            keys = ["ui.test.name", "ui.test.desc", "ui.test.text", "ui.test.first", "ui.test.second",
                    "ui.test.tag", "ui.test.card"]
            with (loc / "ui.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow("key context max_chars en ru origin_en origin_ru status".split())
                for key in keys:
                    writer.writerow([key, "Test", 80, "Test", "Тест", "human", "human", "draft"])
            captions = {"tag": "ui.test.tag", "card": "ui.test.card"}
            write_json(loc / "electric_fence.cutscene.json", {
                "clip": "fixture", "player": "DeathClipSequencePlayer", "format": "deathclip.v1",
                "lateJoin": "in_world_only", "skip": "local_only", "parameters": [],
                "captions": captions,
            })
            write_json(content / "deathclips/fixture.json", {
                "id": "fixture", "schema": "deathclip.v1", "skippable": True,
                "duration_s": 3, "coop_visibility": "victim_fullscreen_others_inworld",
                "steps": [{"type": kind, "key": key} for kind, key in captions.items()],
            })
            output = root / "projection.json"

            def run_import(expected):
                output.unlink(missing_ok=True)
                run = subprocess.run(
                    [sys.executable, "-X", "utf8", IMPORT, "--content", content, "--out", output],
                    cwd=root, capture_output=True, encoding="utf-8", timeout=60)
                self.assertEqual(run.returncode, expected, run.stdout + run.stderr)
                return json.loads(run.stdout)

            for folder in ("data", "narrative"):
                path = content / folder / "nested" / "fixture.json"
                values = {"id": "not.a.translation", "nameKey": keys[0], "descKey": keys[1],
                          "textKey": keys[2], "textKeys": keys[3:5]}
                document = {"outer": [{"inner": [values]}]}
                write_json(path, document)
                self.assertEqual(run_import(0)["summary"]["errors"], 0)
                self.assertTrue(output.is_file())
                for index, field in enumerate(FIELDS):
                    with self.subTest(folder=folder, field=field):
                        missing = f"ui.test.missing_{index}"
                        if field.startswith("textKeys"):
                            position = int(field[-2])
                            original = values["textKeys"][position]
                            values["textKeys"][position] = missing
                        else:
                            original = values[field]
                            values[field] = missing
                        write_json(path, document)
                        report = run_import(1)
                        findings = [f for f in report["findings"] if f["code"] == "missing_key"]
                        self.assertEqual(findings, [{"code": "missing_key", "file": str(path),
                                                     "key": missing, "severity": "error"}])
                        self.assertFalse(output.exists())
                        if field.startswith("textKeys"):
                            values["textKeys"][position] = original
                        else:
                            values[field] = original
                        write_json(path, document)
                        self.assertEqual(run_import(0)["summary"]["errors"], 0)
                        self.assertTrue(output.is_file())


if __name__ == "__main__":
    unittest.main()
