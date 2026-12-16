"""Validate research drafts without treating them as imported assets."""
import json
from pathlib import Path
import re
import sys
import unittest
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.checks import minischema


class ShortlistTest(unittest.TestCase):
    def test_candidates_and_provenance(self):
        doc = (ROOT / 'docs/audio/stage1-cc0-shortlist.md').read_text(encoding='utf-8')
        block, = re.findall(r'```json shortlist\n(.*?)\n```', doc, re.S)
        candidates = json.loads(block)
        schema = json.loads((ROOT / 'assets/provenance.schema.json').read_text())
        expected = set(json.loads((ROOT / 'game/Assets/Audio/stub-m2.json').read_text())['event-map'])
        covered = set()
        for candidate in candidates:
            with self.subTest(candidate=candidate['id']):
                self.assertTrue(candidate['author'])
                self.assertRegex(candidate['license_checked'], r'^\d{4}-\d{2}-\d{2}$')
                self.assertTrue(candidate['events'])
                covered.update(candidate['events'])
                record = candidate['draft']
                self.assertEqual([], list(minischema.validate(record, schema)))
                url = urlparse(record['source_url'])
                self.assertEqual(url.scheme, 'https')
                self.assertIn(url.hostname, {'kenney.nl', 'freesound.org', 'pixabay.com'})
                if url.hostname == 'freesound.org':
                    self.assertEqual(record['license'], 'CC0-1.0')
                self.assertIn(record['license'], {'CC0-1.0', 'Pixabay'})
                self.assertEqual(record['sha256'], '0' * 64)
                self.assertTrue(record['path'].startswith('assets/audio/DRAFT-'))
        self.assertEqual(expected, covered)
        self.assertEqual({'kenney.nl', 'freesound.org', 'pixabay.com'},
                         {urlparse(c['draft']['source_url']).hostname for c in candidates})


if __name__ == '__main__':
    unittest.main()
