"""Exercise the build notices CLI with a self-contained font, even without LFS."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
CLI = Path("tools/legal/deps_notices.py")
FONT = Path("assets/fonts/ofl/SourceSans3-Regular.ttf")
LICENSE = FONT.with_name("OFL.txt")
FIXTURE = b"fixture font bytes"


class FontBuildNoticesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / CLI).parent.mkdir(parents=True)
        shutil.copyfile(REPO / CLI, self.root / CLI)
        self.terms = self.root / LICENSE
        self.terms.parent.mkdir(parents=True)
        shutil.copyfile(REPO / LICENSE, self.terms)
        self.expected = self.terms.read_bytes().rstrip(b"\n")
        self.registry = self.root / "assets/provenance.jsonl"
        registry = (REPO / "assets/provenance.jsonl").read_text(encoding="utf-8")
        records = [json.loads(line) for line in registry.splitlines() if line.strip()]
        self.font = next(record for record in records if record["path"] == FONT.as_posix())
        self.license = next(record for record in records if record["path"] == LICENSE.as_posix())
        self.font["sha256"] = hashlib.sha256(FIXTURE).hexdigest()

        self.build = self.root / "build"
        self.renamed = self.build / "Data/StreamingAssets/UI.ttf"
        self.renamed.parent.mkdir(parents=True)
        self.output = self.build / "THIRD_PARTY_NOTICES.md"
        (self.root / "assets.md").write_text("# Asset notices\n", encoding="utf-8")
        (self.root / "manifest.json").write_text('{"dependencies": {}}', encoding="utf-8")
        (self.root / "packages-lock.json").write_text(
            '{"dependencies": {"pkg": {"version": "1", "source": "builtin"}}}', encoding="utf-8")
        (self.root / "licenses.json").write_text(
            '{"pkg": {"1": {"license": "Fixture", "notice": "Fixture built-in terms."}}}', encoding="utf-8")

    def check_build(self, error=None):
        self.registry.write_text("\n".join(map(json.dumps, [self.font, self.license])), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-B", str(CLI), "--manifest", "manifest.json", "--licenses", "licenses.json",
             "--asset-notices", "assets.md", "--output-dir", "build"],
            cwd=self.root, capture_output=True, check=False,
            timeout=60,
        )
        self.assertEqual(result.returncode, int(error is not None), result.stderr or result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report["ok"], error is None, report)
        if error:
            self.assertIn(error, report["errors"][0])
            self.assertFalse(self.output.exists())
        else:
            return self.output.read_bytes()

    def test_renamed_font_requires_terms_and_repeats_exactly_once(self):
        self.renamed.write_bytes(FIXTURE)
        first = self.check_build()
        self.assertTrue(first.startswith(b"# Asset notices\n"))
        self.assertIn(b"Fixture built-in terms.", first)
        self.assertEqual(first.count(self.expected), 1)
        self.assertEqual(self.check_build(), first)
        (self.build / FONT.name).write_bytes(FIXTURE)
        self.assertEqual(self.check_build(), first)

    def test_renamed_font_missing_or_modified_terms_fail(self):
        self.renamed.write_bytes(FIXTURE)
        self.terms.unlink()
        self.check_build("OFL.txt")
        self.terms.write_bytes(b"modified")
        self.check_build("modified registered license")

    def test_renamed_binary_requires_matching_license_record(self):
        (self.build / "UI.bytes").write_bytes(FIXTURE)
        self.font["terms_snapshot_sha256"] = "0" * 64
        self.check_build("inconsistent license provenance")

    def test_unrelated_font_does_not_require_terms(self):
        self.renamed.write_bytes(b"unrelated font")
        self.terms.unlink()
        self.assertNotIn(self.expected, self.check_build())

    def test_substitution_fails_even_with_a_valid_copy(self):
        self.renamed.write_bytes(FIXTURE)
        (self.build / FONT.name).write_bytes(b"substitute")
        self.check_build("shipped font differs")

    def test_lfs_oid_is_not_proof_of_shipped_bytes(self):
        pointer = f"version https://git-lfs.github.com/spec/v1\noid sha256:{self.font['sha256']}\nsize {len(FIXTURE)}\n"
        (self.build / FONT.name).write_bytes(pointer.encode("ascii"))
        self.check_build("shipped font differs")
