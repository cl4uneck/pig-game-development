"""CLI tests for the audio bank coverage gate."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


AUDIO = Path(__file__).resolve().parent
EXAMPLES = AUDIO / "examples"


class CoverageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.temp = Path(temporary.name)
        self.required = EXAMPLES / "required.json"
        self.bank = EXAMPLES / "bank-green.json"
        self.loc = [EXAMPLES / "loc-green.csv"]
        self.provenance = EXAMPLES / "provenance.jsonl"

    def write(self, name, content):
        path = self.temp / name
        path.write_text(content, encoding="utf-8")
        return path

    def change_binding(self, event, **fields):
        bank = json.loads(self.bank.read_text(encoding="utf-8"))
        bank["event-map"][event].update(fields)
        self.bank = self.write("bank.json", json.dumps(bank))

    def run_coverage(self, expected_code, *args):
        result = subprocess.run(
            [sys.executable, "-B", str(AUDIO / "coverage.py"),
             "--required", str(self.required), "--bank", str(self.bank),
             "--loc", *map(str, self.loc), "--provenance", str(self.provenance), *args],
            capture_output=True, text=True, encoding="utf-8", timeout=10,
        )
        self.assertEqual(result.returncode, expected_code, result.stdout + result.stderr)
        return result

    def test_complete_scope_ignores_extra_critical_binding(self):
        result = self.run_coverage(0)
        self.assertEqual(result.stdout.splitlines(),
                         ["events_required=7", "events_missing=0", "coverage_percent=100%"])

    def test_red_example_reports_both_defects(self):
        self.bank = EXAMPLES / "bank-red.json"
        self.loc = [EXAMPLES / "loc-red.csv"]
        output = self.run_coverage(1).stdout
        self.assertIn("events_missing=1", output)
        self.assertIn("coverage_percent=85.7142857143%", output)
        self.assertIn("death_clip.fight: missing event binding", output)
        self.assertIn("en caption a11y.sub.sfx.worker.alarm contains digits", output)

    def test_renamed_binding_becomes_missing(self):
        bank = json.loads(self.bank.read_text(encoding="utf-8"))
        bindings = bank["event-map"]
        bindings["death_clip.fight.renamed"] = bindings.pop("death_clip.fight")
        self.bank = self.write("renamed.json", json.dumps(bank))
        self.assertIn("death_clip.fight: missing event binding", self.run_coverage(1).stdout)

    def test_missing_caption_key_or_incorrect_sound_id(self):
        for caption in (None, {"key": "a11y.sub.sfx.worker.near"}):
            with self.subTest(caption=caption):
                self.change_binding("worker.alarm", caption=caption)
                self.assertIn("expected caption.key a11y.sub.sfx.worker.alarm",
                              self.run_coverage(1).stdout)

    def test_vote_result_rejects_legacy_key_even_with_legacy_translations(self):
        key = "a11y.sub.sfx.vote.result"
        self.change_binding("vote.result", caption={"key": key})
        rows = self.loc[0].read_text(encoding="utf-8")
        self.loc = [self.write("legacy.csv", rows.replace(key + ".res", key))]
        output = self.run_coverage(1).stdout
        self.assertIn(f"vote.result: expected caption.key {key}.res", output)
        for lang in ("en", "ru"):
            self.assertIn(f"vote.result: missing {lang} caption {key}.res", output)

    def test_result_suffix_follows_class_and_sound_id(self):
        key = "a11y.sub.sfx.other"
        self.change_binding("vote.open", **{"class": "vote_result", "sound_id": "sfx.other",
                                             "caption": {"key": key + ".res"}})
        rows = self.loc[0].read_text(encoding="utf-8")
        self.loc = [self.write("other.csv", rows.replace("a11y.sub.sfx.vote.open", key + ".res"))]
        self.run_coverage(0)

    def test_real_stub_reproduces_and_covers_shared_captions(self):
        stub = AUDIO.parents[1] / "game/Assets/Audio/generate_stub.py"
        result = subprocess.run(
            [sys.executable, "-B", str(stub), "--check"], cwd=self.temp,
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("events_required=10", result.stdout)
        for lang in ("en", "ru"):
            self.assertIn(f"vote.result: missing {lang} caption a11y.sub.sfx.vote.result.res",
                          result.stdout)

    def test_localization_cells_and_unicode_digit_check(self):
        rows = (EXAMPLES / "loc-green.csv").read_text(encoding="utf-8")
        self.loc = [self.write("captions.csv", rows.replace(
            "[Alarm! Someone spotted you],[Тревога! Вас заметили]", ",[" + "Я" * 31 + "٢]"
        ))]
        output = self.run_coverage(1).stdout
        self.assertIn("missing en caption a11y.sub.sfx.worker.alarm", output)
        self.assertIn("ru caption a11y.sub.sfx.worker.alarm exceeds 32 characters", output)
        self.assertIn("ru caption a11y.sub.sfx.worker.alarm contains digits", output)

    def test_multiple_localizations_and_exact_caption_length(self):
        rows = (EXAMPLES / "loc-green.csv").read_text(encoding="utf-8").splitlines()
        rows[1] = rows[1].replace("[Тревога! Вас заметили]", "[" + "Я" * 30 + "]")
        self.loc = [
            self.write("first.csv", "\n".join(rows[:2])),
            self.write("second.csv", "\n".join([rows[0], *rows[2:]])),
        ]
        self.run_coverage(0)

    def test_missing_or_blank_clip_and_provenance(self):
        bank = json.loads(self.bank.read_text(encoding="utf-8"))
        del bank["event-map"]["worker.alarm"]["clip"]
        self.bank = self.write("missing-clip.json", json.dumps(bank))
        self.change_binding("worker.near", clip="  ", provenance="")
        output = self.run_coverage(1).stdout
        self.assertIn("events_missing=0", output)
        self.assertIn("worker.alarm: missing clip reference", output)
        self.assertIn("worker.near: missing clip reference", output)
        self.assertIn("worker.near: missing ADR-005 provenance record", output)

    def test_provenance_reference_must_exist(self):
        self.change_binding("worker.alarm", provenance="assets/audio/unregistered.wav")
        self.assertIn("worker.alarm: missing ADR-005 provenance record", self.run_coverage(1).stdout)

    def test_clip_directory_checks_files(self):
        self.assertIn("clip file not found: placeholder.wav",
                      self.run_coverage(1, "--clips-dir", str(self.temp)).stdout)
        self.write("placeholder.wav", "placeholder")
        self.run_coverage(0, "--clips-dir", str(self.temp))

    def test_bad_inputs_return_code_two(self):
        cases = (
            ("required", "[]", "nonempty JSON array"),
            ("required", '["vote.open", "vote.open"]', "duplicate required event"),
            ("bank", "{", "Input error"),
            ("bank", '{"event-map":[]}', "expected a bank object"),
            ("bank", '{"event-map":{},"event-map":{}}', "duplicate JSON key"),
            ("loc", "key,caption\nid,value\n", "expected unique CSV columns"),
            ("provenance", "{", "Input error"),
        )
        for field, content, message in cases:
            with self.subTest(field=field, content=content):
                original = getattr(self, field)
                try:
                    path = self.write("invalid-input", content)
                    setattr(self, field, [path] if field == "loc" else path)
                    self.assertIn(message, self.run_coverage(2).stderr)
                finally:
                    setattr(self, field, original)


if __name__ == "__main__":
    unittest.main()
