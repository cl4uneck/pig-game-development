"""M2 2.20.10: verify NFC normalization of translations in import_strings.py."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unicodedata
import unittest

ROOT = Path(__file__).resolve().parents[1]
IMPORT_TOOL = ROOT / "tools/loc/import_strings.py"
HEADER = (
    "key", "context", "slot", "max_chars", "en", "ru",
    "en_one", "en_other", "ru_one", "ru_few", "ru_many", "ru_other",
    "origin_en", "origin_ru", "status",
)

PLAIN_KEY = "ui.hint.cafe"
PLAIN_EN = "Café {input:interact}"
PLAIN_RU = "Мой кафетерий {input:interact}"

PLURAL_KEY = "ui.hud.realm"
PLURAL_EN = ("{n} naïve realm for {player}", "{n} naïve realms for {player}")
PLURAL_RU = (
    "{n} новый край для {player}",
    "{n} новых края для {player}",
    "{n} новых краёв для {player}",
    "{n} нового края для {player}",
)


def make_row(key, en="", ru="", en_forms=("", ""), ru_forms=("", "", "", "")):
    return [
        key, "Test", "body", "120", en, ru,
        *en_forms, *ru_forms, "human", "human", "accepted",
    ]


def write_fixture(root, form, plain_en=PLAIN_EN, plain_ru=PLAIN_RU):
    content = root / "content"
    loc = content / "loc"
    clips = content / "deathclips"
    loc.mkdir(parents=True)
    clips.mkdir(parents=True)

    (loc / "actions.json").write_text('["interact"]', encoding="utf-8")
    (loc / "glossary.csv").write_text(
        "term,ru,en,forbidden_ru,forbidden_en,notes\n",
        encoding="utf-8",
    )
    (loc / "electric_fence.cutscene.json").write_text(
        json.dumps({
            "id": "cutscene.death.electric_fence",
            "player": "DeathClipSequencePlayer",
            "clip": "electric_fence.none",
            "format": "deathclip.v1",
            "lateJoin": "in_world_only",
            "skip": "local_only",
            "parameters": ["number"],
            "captions": {
                "tag": "ui.death.title",
                "card": "ui.death.card",
            },
        }),
        encoding="utf-8",
    )
    (clips / "electric_fence.none.json").write_text(
        json.dumps({
            "schema": "deathclip.v1",
            "id": "electric_fence.none",
            "duration_s": 3.0,
            "skippable": True,
            "coop_visibility": "victim_fullscreen_others_inworld",
            "steps": [
                {"type": "tag", "key": "ui.death.title"},
                {"type": "card", "key": "ui.death.card"},
            ],
        }),
        encoding="utf-8",
    )

    norm = lambda text: unicodedata.normalize(form, text) if text else ""
    rows = [
        make_row("ui.death.title", en="Shock {number}", ru="Разряд {number}"),
        make_row("ui.death.card", en="Fence {number}", ru="Забор {number}"),
        make_row(PLAIN_KEY, en=norm(plain_en), ru=norm(plain_ru)),
        make_row(
            PLURAL_KEY,
            en_forms=tuple(norm(v) for v in PLURAL_EN),
            ru_forms=tuple(norm(v) for v in PLURAL_RU),
        ),
    ]
    with (loc / "ui.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(HEADER)
        writer.writerows(rows)
    return content


class ImportUnicodeNfcTest(unittest.TestCase):
    def run_export(self, form, plain_en=PLAIN_EN, plain_ru=PLAIN_RU):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            content = write_fixture(root, form, plain_en=plain_en, plain_ru=plain_ru)
            out = root / "projection.json"
            run = subprocess.run(
                [sys.executable, "-X", "utf8", str(IMPORT_TOOL),
                 "--content", str(content), "--out", str(out)],
                cwd=ROOT, capture_output=True, encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            return json.loads(out.read_text(encoding="utf-8"))["records"]

    def test_nfc_and_nfd_produce_identical_nfc_records(self):
        self.assertNotEqual(PLAIN_EN, unicodedata.normalize("NFD", PLAIN_EN))
        self.assertNotEqual(PLAIN_RU, unicodedata.normalize("NFD", PLAIN_RU))
        self.assertNotEqual(PLURAL_RU[0], unicodedata.normalize("NFD", PLURAL_RU[0]))

        nfc_records = self.run_export("NFC")
        nfd_records = self.run_export("NFD")
        self.assertEqual(nfc_records, nfd_records)

        by_key = {record["key"]: record for record in nfd_records}

        plain = by_key[PLAIN_KEY]
        self.assertEqual(plain["en"], unicodedata.normalize("NFC", PLAIN_EN))
        self.assertEqual(plain["ru"], unicodedata.normalize("NFC", PLAIN_RU))
        self.assertIs(plain["smart_string"], False)
        self.assertIn("{input:interact}", plain["en"])
        self.assertIn("{input:interact}", plain["ru"])

        plural = by_key[PLURAL_KEY]
        expected_en = unicodedata.normalize("NFC", "{n:plural:" + "|".join(PLURAL_EN) + "}")
        expected_ru = unicodedata.normalize("NFC", "{n:plural:" + "|".join(PLURAL_RU) + "}")
        self.assertEqual(plural["en"], expected_en)
        self.assertEqual(plural["ru"], expected_ru)
        self.assertIs(plural["smart_string"], True)
        for token in ("{n}", "{player}"):
            self.assertIn(token, plural["en"])
            self.assertIn(token, plural["ru"])

    def test_semantic_letter_change_remains_distinct(self):
        baseline = {r["key"]: r for r in self.run_export("NFC")}
        changed = {
            r["key"]: r
            for r in self.run_export(
                "NFC",
                plain_en="Cafe {input:interact}",
                plain_ru="Мои кафетерий {input:interact}",
            )
        }
        self.assertNotEqual(baseline[PLAIN_KEY]["en"], changed[PLAIN_KEY]["en"])
        self.assertNotEqual(baseline[PLAIN_KEY]["ru"], changed[PLAIN_KEY]["ru"])
        self.assertEqual(baseline[PLURAL_KEY], changed[PLURAL_KEY])


if __name__ == "__main__":
    unittest.main()
