"""M4 font attribution and coverage of the shipped localization tables."""

import json
import string
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.checks.common import content_sha256, parse_lfs_pointer
from tools.loc.check_font import font_codepoints, required_codepoints

FONT = ROOT / "assets/fonts/ofl/SourceSans3-Regular.ttf"
LICENSE = FONT.with_name("OFL.txt")


class FontProvenanceTests(unittest.TestCase):
    def test_font_and_license_records(self):
        registry = ROOT / "assets/provenance.jsonl"
        records = [json.loads(line) for line in registry.read_text(encoding="utf-8").splitlines()]
        terms = LICENSE.read_text(encoding="utf-8")
        self.assertIn("Copyright 2010-2024 Adobe", terms)
        self.assertIn("SIL OPEN FONT LICENSE Version 1.1", terms)
        for path in (FONT, LICENSE):
            rel = path.relative_to(ROOT).as_posix()
            with self.subTest(asset=rel):
                matches = [record for record in records if record["path"] == rel]
                self.assertEqual(len(matches), 1, f"Expected one provenance record for {rel}")
                record = matches[0]
                self.assertEqual(record["license"], "OFL-1.1")
                self.assertIs(record["ai_generated"], False)
                self.assertIn("Adobe", record["attribution"])
                self.assertRegex(record["source_url"], r"^https://.+")
                self.assertEqual(record["sha256"], content_sha256(path))
                if path == FONT:
                    self.assertEqual(record["terms_snapshot_sha256"], content_sha256(LICENSE))

    def test_font_covers_english_and_russian(self):
        if parse_lfs_pointer(FONT.read_bytes()):
            self.skipTest("Glyph coverage requires git lfs pull (CI checks the font oid)")
        covered = font_codepoints(FONT)
        required = required_codepoints([ROOT / "content/loc"], generate_pseudo=True)
        russian = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
        alphabet = string.ascii_letters + russian + russian.lower()
        missing = (required.keys() | set(map(ord, alphabet))) - covered
        self.assertEqual([f"U+{cp:04X}" for cp in sorted(missing)], [])


if __name__ == "__main__":
    unittest.main()
