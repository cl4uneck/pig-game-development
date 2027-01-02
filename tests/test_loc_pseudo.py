"""M2 2.20.4: verify the pseudo-locale exported by the strings CLI."""
import csv
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

CHECK = Path(__file__).resolve().parents[1] / "tools/loc/check_strings.py"
PLAIN = "{input:dig} here, {name}, then {input:dig} again for {name}"
ONE = "{input:feed} gives {n} apple"
OTHER = "{n} apples with {input:feed}"
EXPECTED = {
    ("ui.hint.dig", "en"): PLAIN,
    ("ui.hint.feed", "en_one"): ONE,
    ("ui.hint.feed", "en_other"): OTHER,
}
TOKENS = re.compile(r"\{[^{}]+\}")


def write_fixture(root):
    (root / "actions.json").write_text('["dig", "feed"]', encoding="utf-8")
    (root / "glossary.csv").write_text(
        "term,ru,en,forbidden_ru,forbidden_en,notes\napple,яблоко,apple,,,\n", encoding="utf-8")
    with (root / "ui.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow("key context max_chars en ru en_one en_other ru_one ru_few ru_many "
                        "ru_other origin_en origin_ru status".split())
        metadata = ("ai_translated", "ai_draft", "draft")
        writer.writerow(["ui.hint.dig", "Dig", 150, PLAIN,
                         "{input:dig} тут, {name}, ещё {input:dig} для {name}",
                         "", "", "", "", "", "", *metadata])
        writer.writerow(["ui.hint.feed", "Feed", 150, "", "", ONE, OTHER,
                         "{input:feed} даёт {n} яблоко", "{input:feed} даёт {n} яблока",
                         "{input:feed} даёт {n} яблок", "{input:feed} даёт {n} яблока", *metadata])


class PseudoLocaleTest(unittest.TestCase):
    def assert_tokens(self, source, pseudo):
        self.assertEqual(TOKENS.findall(source), TOKENS.findall(pseudo), "token sequence")

    def test_pseudo_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_fixture(root)
            run = subprocess.run(
                [sys.executable, "-X", "utf8", CHECK, "ui.csv", "--actions", "actions.json",
                 "--glossary", "glossary.csv", "--pseudo-out", "out", "--strict"],
                cwd=root, capture_output=True, encoding="utf-8", timeout=60)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            with (root / "out/ui.pseudo.csv").open(newline="", encoding="utf-8-sig") as stream:
                rows = list(csv.DictReader(stream))

        self.assertCountEqual([(row["key"], row["form"]) for row in rows], EXPECTED.keys())
        for row in rows:
            pair = row["key"], row["form"]
            source = EXPECTED[pair]
            pseudo = row["pseudo"]
            with self.subTest(pair=pair):
                self.assertTrue(pseudo.startswith("⟦") and pseudo.endswith("⟧"), pseudo)
                self.assertGreaterEqual(5 * len(pseudo), 7 * len(source))
                self.assert_tokens(source, pseudo)

        # Remove only one occurrence so a set-based comparison would miss the loss.
        dig = next(row["pseudo"] for row in rows if row["key"] == "ui.hint.dig")
        for token in ("{input:dig}", "{name}"):
            with self.subTest(removed=token), self.assertRaisesRegex(AssertionError, "token sequence"):
                self.assert_tokens(PLAIN, dig.replace(token, "", 1))


if __name__ == "__main__":
    unittest.main()
