"""The build notices include verified OFL terms only for the shipped font."""

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.legal import deps_notices
from tests.game_tools.test_deps_notices import DepsNoticesTest


class FontBuildNoticesTest(DepsNoticesTest):
    def test_font_terms_are_complete_and_idempotent(self):
        self.confirm_transport()
        self.output.parent.mkdir()
        shutil.copy2(deps_notices.REPO / 'assets/fonts/ofl/SourceSans3-Regular.ttf', self.output.parent)
        result = self.run_check('--asset-notices', self.assets)
        self.assertEqual(result.returncode, 0, result.stdout)
        terms = (deps_notices.REPO / 'assets/fonts/ofl/OFL.txt').read_text(encoding='utf-8').rstrip('\n')
        first = self.output.read_text(encoding='utf-8')
        self.assertEqual(first.count(terms), 1)
        self.assertIn('Fixture built-in terms.', first)
        self.assertTrue(first.startswith(self.asset_text))
        self.assertEqual(self.run_check('--asset-notices', self.assets).returncode, 0)
        self.assertEqual(self.output.read_text(encoding='utf-8'), first)

    def test_absent_font_omits_full_license(self):
        self.confirm_transport()
        self.assertEqual(self.run_check('--asset-notices', self.assets).returncode, 0)
        self.assertNotIn('## Source Sans 3 license', self.output.read_text(encoding='utf-8'))

    def test_missing_or_modified_registered_terms_fail(self):
        with tempfile.TemporaryDirectory() as root:
            repo = Path(root)
            (repo / 'assets/fonts/ofl').mkdir(parents=True)
            font = b'font fixture'
            digest = hashlib.sha256(font).hexdigest()
            terms = b'license fixture'
            terms_digest = hashlib.sha256(terms).hexdigest()
            records = [
                {'path': 'assets/fonts/ofl/SourceSans3-Regular.ttf', 'sha256': digest, 'terms_snapshot_sha256': terms_digest},
                {'path': 'assets/fonts/ofl/OFL.txt', 'sha256': terms_digest},
            ]
            (repo / 'assets/provenance.jsonl').write_text('\n'.join(map(json.dumps, records)), encoding='utf-8')
            build = repo / 'build'
            build.mkdir()
            (build / 'SourceSans3-Regular.ttf').write_bytes(font)
            with patch.object(deps_notices, 'REPO', repo):
                with self.assertRaises(FileNotFoundError):
                    deps_notices.font_license(build)
                (repo / 'assets/fonts/ofl/OFL.txt').write_text('modified', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'modified registered license'):
                    deps_notices.font_license(build)
