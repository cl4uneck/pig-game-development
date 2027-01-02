import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.checks import provenance

ROOT = Path(__file__).resolve().parents[2]


class TermsSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        import subprocess
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True, timeout=60)
        for rel in (provenance.SCHEMA, provenance.ALLOWLIST):
            dest = self.repo / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, dest)
        self.asset = 'assets/fonts/example.ttf'
        self.snapshot = 'assets/fonts/OFL.txt'
        self.write(self.asset, b'font')
        self.write(self.snapshot, b'license\n')
        self.records = [self.record(self.asset, b'font'), self.record(self.snapshot, b'license\n')]
        self.records[0]['terms_snapshot_sha256'] = self.digest(b'license\n')

    @staticmethod
    def digest(data):
        return hashlib.sha256(data).hexdigest()

    def write(self, rel, data):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def record(self, path, data):
        return {'path': path, 'sha256': self.digest(data), 'tool': 'test',
                'license': 'project-owned', 'ai_generated': False,
                'created_utc': '2026-01-01T00:00:00Z', 'author_agent': 'test'}

    def findings(self):
        self.write(provenance.REGISTRY, ''.join(json.dumps(r) + '\n' for r in self.records).encode())
        provenance.fix_credits(self.repo)
        return [f for f in provenance.run(self.repo, False) if f['severity'] == 'error']

    def test_adjacent_snapshot(self):
        self.assertEqual(self.findings(), [])

    def test_adjacent_game_font_snapshot(self):
        (self.repo / self.asset).unlink()
        (self.repo / self.snapshot).unlink()
        self.asset = 'game/Assets/Fonts/font.ttf'
        self.write(self.asset, b'font')
        self.write('game/Assets/Fonts/OFL.txt', b'license\n')
        self.records = [self.record(self.asset, b'font')]
        self.records[0]['terms_snapshot_sha256'] = self.digest(b'license\n')
        self.assertEqual(self.findings(), [])
        self.records[0]['terms_snapshot_sha256'] = self.digest(b'different\n')
        self.assertTrue(any(f.get('path') == self.asset and
                            'terms_snapshot_sha256' in f['message'] for f in self.findings()))

    def test_dedicated_directory(self):
        (self.repo / self.snapshot).unlink()
        self.records.pop()
        self.write('assets/terms-snapshots/license.txt', b'license\n')
        self.assertEqual(self.findings(), [])

    def test_random_hash_and_tampered_snapshot(self):
        self.records[0]['terms_snapshot_sha256'] = 'a' * 64
        self.assertTrue(any(f.get('path') == self.asset for f in self.findings()))
        self.records[0]['terms_snapshot_sha256'] = self.digest(b'license\n')
        self.write(self.snapshot, b'tampered\n')
        self.records[1]['sha256'] = self.digest(b'tampered\n')
        self.assertTrue(any(f.get('path') == self.asset for f in self.findings()))

    def test_no_reference(self):
        del self.records[0]['terms_snapshot_sha256']
        (self.repo / self.snapshot).unlink()
        self.records.pop()
        self.assertEqual(self.findings(), [])

    def test_crlf_checkout_and_content_change(self):
        self.write(self.snapshot, b'license\r\n')
        self.records[1]['sha256'] = self.digest(b'license\r\n')
        self.assertEqual(self.findings(), [])
        self.write(self.snapshot, b'changed\r\n')
        self.records[1]['sha256'] = self.digest(b'changed\r\n')
        self.assertTrue(any(f.get('path') == self.asset for f in self.findings()))
