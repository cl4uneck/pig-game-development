"""Synthetic protocol fixtures; no Unity builds or real symbol archives."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.release import symbol_archive_check as checker

# Verbatim synthetic archive and GREEN-1/RED-1/RED-2 matrix from base#510.
ARCHIVE = json.loads(r'''
{
  "archiveId": "SYM-2027-03-01-WIN-001",
  "createdAt": "2027-03-01T11:20:00Z",
  "platform": "win-x64",
  "sha256": "3f0a1b7c5d2e8f94a1b6c3d7e8f0a2b4c5d6e7f8a9b0c1d2e3f4a5b6c7d8e9f0",
  "access": "закрытое хранилище, доступ ограничен; отдельно от распространяемой сборки (ADR-012, п. 5)",
  "build": {
    "tag": "stage1-preview-2027-03-01",
    "sha": "9d17c0ff2e8a41b5a0c3d6f7b8e2a5c4d1e0f9a8",
    "gameVersion": "0.4.0-m4",
    "contentVersion": "content-2027-02-25",
    "netProtoVersion": "1",
    "artifactId": "stage1-preview-2027-03-01-win-x64-0042"
  },
  "symbolFiles": [
    {
      "path": "Game_BackUpThisFolder_ButDontShipItWithYourGame/Game.pdb",
      "sha256": "6e4d2b8f1a3c5e7d9b0f2a4c6e8d0b2f4a6c8e0d2f4a6b8c0d2e4f6a8b0c2d4e",
      "sizeBytes": 4194304
    }
  ],
  "distributableInventoryRef": "манифест распространения артефакта stage1-preview-2027-03-01-win-x64-0042, снят с артефакта; инвентарь в примерах ниже приведён в матрице пар",
  "symbolization": {
    "fixture": "заложенный сбой в тестовой сборке; локальный след сбоя по ADR-011, версия сборки из отчёта --report",
    "restored": true
  }
}
''')

MATRIX = json.loads(r'''
{
  "pairs": [
    {
      "id": "GREEN-1",
      "build": {
        "tag": "stage1-preview-2027-03-01",
        "sha": "9d17c0ff2e8a41b5a0c3d6f7b8e2a5c4d1e0f9a8",
        "gameVersion": "0.4.0-m4",
        "contentVersion": "content-2027-02-25",
        "netProtoVersion": "1",
        "artifactId": "stage1-preview-2027-03-01-win-x64-0042"
      },
      "archive": {
        "tag": "stage1-preview-2027-03-01",
        "sha": "9d17c0ff2e8a41b5a0c3d6f7b8e2a5c4d1e0f9a8",
        "gameVersion": "0.4.0-m4",
        "contentVersion": "content-2027-02-25",
        "netProtoVersion": "1",
        "artifactId": "stage1-preview-2027-03-01-win-x64-0042"
      },
      "platformMatch": true,
      "symbolizationRestored": true,
      "distributableFiles": [
        "PigGame.exe",
        "UnityPlayer.dll",
        "PigGame_Data/il2cpp_data/Metadata/global-metadata.dat",
        "PigGame_Data/level0"
      ],
      "expected": "green",
      "detectedBy": null
    },
    {
      "id": "RED-1",
      "build": {
        "tag": "stage1-hotfix-2027-03-08",
        "sha": "b3f5a1c8d7e2f0b4a6c8d0e2f4a6b8c0d2e4f6a8",
        "gameVersion": "0.4.0-m4",
        "contentVersion": "content-2027-03-05",
        "netProtoVersion": "1",
        "artifactId": "stage1-hotfix-2027-03-08-win-x64-0051"
      },
      "archive": {
        "tag": "stage1-preview-2027-03-01",
        "sha": "9d17c0ff2e8a41b5a0c3d6f7b8e2a5c4d1e0f9a8",
        "gameVersion": "0.4.0-m4",
        "contentVersion": "content-2027-02-25",
        "netProtoVersion": "1",
        "artifactId": "stage1-preview-2027-03-01-win-x64-0042"
      },
      "platformMatch": true,
      "symbolizationRestored": false,
      "distributableFiles": [
        "PigGame.exe",
        "UnityPlayer.dll",
        "PigGame_Data/il2cpp_data/Metadata/global-metadata.dat",
        "PigGame_Data/level0"
      ],
      "expected": "red",
      "detectedBy": "связка полей карточки сборки и карточки архива: tag, sha, contentVersion и artifactId расходятся при совпавшем gameVersion"
    },
    {
      "id": "RED-2",
      "build": {
        "tag": "stage1-preview-2027-03-01",
        "sha": "9d17c0ff2e8a41b5a0c3d6f7b8e2a5c4d1e0f9a8",
        "gameVersion": "0.4.0-m4",
        "contentVersion": "content-2027-02-25",
        "netProtoVersion": "1",
        "artifactId": "stage1-preview-2027-03-01-win-x64-0042"
      },
      "archive": {
        "tag": "stage1-preview-2027-03-01",
        "sha": "9d17c0ff2e8a41b5a0c3d6f7b8e2a5c4d1e0f9a8",
        "gameVersion": "0.4.0-m4",
        "contentVersion": "content-2027-02-25",
        "netProtoVersion": "1",
        "artifactId": "stage1-preview-2027-03-01-win-x64-0042"
      },
      "platformMatch": true,
      "symbolizationRestored": true,
      "distributableFiles": [
        "PigGame.exe",
        "UnityPlayer.dll",
        "PigGame_Data/il2cpp_data/Metadata/global-metadata.dat",
        "Game_BackUpThisFolder_ButDontShipItWithYourGame/Game.pdb"
      ],
      "expected": "red",
      "detectedBy": "инвентарь файлов распространяемого архива: запрещённый паттерн *.pdb"
    }
  ]
}
''')

def cards():
    archive = copy.deepcopy(ARCHIVE)
    build = dict(archive['build'], platform=archive['platform'])
    build['distributableFiles'] = MATRIX['pairs'][0]['distributableFiles'][:]
    return build, archive


class CardTests(unittest.TestCase):
    def test_protocol_matrix(self):
        for pair in MATRIX['pairs']:
            with self.subTest(pair=pair['id']):
                b, a = cards()
                b.update(pair['build'])
                b['distributableFiles'] = pair['distributableFiles']
                a['build'].update(pair['archive'])
                a['symbolization']['restored'] = pair['symbolizationRestored']
                report, code = checker.check_cards(b, a)
                self.assertEqual(code, 0 if pair['expected'] == 'green' else 1)
                self.assertEqual(report['status'], 'PASS' if code == 0 else 'FAIL')

    def test_all_binding_fields_report_both_values(self):
        for field in (*checker.BIND_FIELDS, 'artifactId', 'platform'):
            with self.subTest(field=field):
                b, a = cards()
                b[field] = 'a' * 40 if field == 'sha' else 'other'
                report, code = checker.check_cards(b, a)
                self.assertEqual(code, 1)
                diff = next(x for x in report['findings'] if x['field'] == field)
                self.assertEqual(diff['build'], b[field])
                self.assertEqual(diff['archive'], a.get(field, a['build'].get(field)))

    def test_required_build_fields(self):
        for field in (*checker.BIND_FIELDS, 'platform'):
            b, a = cards()
            del b[field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                checker.check_cards(b, a)

    def test_required_archive_fields(self):
        for field in ARCHIVE:
            b, a = cards()
            del a[field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                checker.check_cards(b, a)
        for field in checker.BIND_FIELDS:
            b, a = cards()
            del a['build'][field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                checker.check_cards(b, a)

    def test_artifact_id_conditional(self):
        b, a = cards()
        for side in ('build', 'archive', 'neither'):
            bb, aa = copy.deepcopy(b), copy.deepcopy(a)
            if side != 'archive':
                del bb['artifactId']
            if side != 'build':
                del aa['build']['artifactId']
            report, code = checker.check_cards(bb, aa)
            self.assertEqual(code, 0 if side == 'neither' else 1)
            if code:
                self.assertEqual(report['findings'][0]['field'], 'artifactId')

    def test_malformed_values(self):
        cases = [('sha', 'f'*39), ('gameVersion', ''), ('contentVersion', ' '),
                 ('netProtoVersion', 1), ('tag', None), ('artifactId', True)]
        for field, value in cases:
            for side in ('build', 'archive'):
                b, a = cards()
                (b if side == 'build' else a['build'])[field] = value
                with self.subTest(field=field, side=side), self.assertRaises(ValueError):
                    checker.check_cards(b, a)
        for field, value in [('sha256', 'x'*64), ('createdAt', 'yesterday'),
                             ('access', ''), ('build', []), ('symbolFiles', []),
                             ('symbolization', {'fixture': 'crash', 'restored': 1})]:
            b, a = cards()
            a[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                checker.check_cards(b, a)

    def test_symbol_file_validation(self):
        for field in ('path', 'sha256', 'sizeBytes'):
            b, a = cards()
            del a['symbolFiles'][0][field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                checker.check_cards(b, a)
        for field, value in [('path', ''), ('sha256', 'f'*63), ('sizeBytes', True),
                             ('sizeBytes', -1), ('sizeBytes', 1.5)]:
            b, a = cards()
            a['symbolFiles'][0][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                checker.check_cards(b, a)

    def test_platform_symbol_kind(self):
        for platform, path, expected in [('win-x64', 'Game.pdb', 0),
                ('win-x64', 'Game.dSYM/Contents/Resources/DWARF/Game', 1),
                ('osx-arm64', 'Game.dSYM/Contents/Resources/DWARF/Game', 0),
                ('osx-arm64', 'Game.pdb', 1), ('win-x64', 'Game.txt', 1)]:
            b, a = cards()
            b['platform'] = a['platform'] = platform
            a['symbolFiles'][0]['path'] = path
            with self.subTest(platform=platform, path=path):
                self.assertEqual(checker.check_cards(b, a)[1], expected)

    def test_archive_requires_nonempty_symbol_payload(self):
        cases = [('win-x64', 'Game.pdb', 0),
                 ('osx-arm64', 'Game.dSYM/Contents/Info.plist', 100),
                 ('osx-arm64', 'Game.dSYM', 100),
                 ('osx-arm64', 'Game.dSYM/Contents/Resources/DWARF/', 100),
                 ('osx-arm64', 'Game.dSYM/Contents/Resources/DWARF/Game', 0),
                 ('osx-arm64', 'Game.dSYM/Contents/Resources/DWARF/Game.pdb', 100)]
        for platform, path, size in cases:
            with self.subTest(platform=platform, path=path, size=size):
                b, a = cards()
                b['platform'] = a['platform'] = platform
                a['symbolFiles'][0].update(path=path, sizeBytes=size)
                report, code = checker.check_cards(b, a)
                self.assertEqual(code, 1)
                self.assertTrue(any(f['field'] == 'symbolFiles' for f in report['findings']))

    def test_dsym_metadata_with_payload_and_inventory_leaks(self):
        for platform in ('osx-arm64', 'macos-x64'):
            for separator in ('/', chr(92)):
                with self.subTest(platform=platform, separator=separator):
                    b, a = cards()
                    b['platform'] = a['platform'] = platform
                    a['symbolFiles'][0]['path'] = 'Game.dSYM/Contents/Info.plist'
                    payload = dict(a['symbolFiles'][0],
                                   path='Game.dSYM/Contents/Resources/DWARF/Game'.replace('/', separator))
                    a['symbolFiles'].append(payload)
                    self.assertEqual(checker.check_cards(b, a)[1], 0)
                    b['distributableFiles'].append(a['symbolFiles'][0]['path'])
                    self.assertEqual(checker.check_cards(b, a)[1], 1)

    def test_unsupported_archive_platform_reports_both_values(self):
        b, a = cards()
        a['platform'] = 'win_x64'
        with self.assertRaises(ValueError) as error:
            checker.check_cards(b, a)
        self.assertIn(b['platform'], str(error.exception))
        self.assertIn(a['platform'], str(error.exception))

    def test_inventory_leaks_and_symbolization(self):
        for path in ['Game.PDB', r'Game.dSYM\Contents\Info.plist',
                     'Game_BackUpThisFolder_ButDontShipItWithYourGame/data']:
            b, a = cards()
            b['distributableFiles'].append(path)
            self.assertEqual(checker.check_cards(b, a)[1], 1)
        b, a = cards()
        a['symbolization']['restored'] = False
        self.assertEqual(checker.check_cards(b, a)[1], 1)

    def test_nested_types_and_missing_checks(self):
        for value in (None, [], 'card', 42, True):
            b, a = cards()
            with self.subTest(value=value), self.assertRaises(ValueError):
                checker.check_cards(value, a)
            with self.assertRaises(ValueError):
                checker.check_cards(b, value)
        for field, value in [('symbolFiles', [None]), ('symbolFiles', {}),
                             ('symbolization', []), ('createdAt', '2027-03-01'),
                             ('createdAt', '2027-03-01T11:20:00')]:
            b, a = cards()
            a[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                checker.check_cards(b, a)
        for field in ('fixture', 'restored'):
            b, a = cards()
            del a['symbolization'][field]
            with self.assertRaises(ValueError):
                checker.check_cards(b, a)
        for value in (None, {}, [None], ['']):
            b, a = cards()
            b['distributableFiles'] = value
            with self.assertRaises(ValueError):
                checker.check_cards(b, a)

    def test_hash_case_and_optional_inventory(self):
        b, a = cards()
        b['sha'] = b['sha'].upper()
        b['sha256'] = a['sha256'].upper()
        del b['distributableFiles']
        report, code = checker.check_cards(b, a)
        self.assertEqual(code, 0)
        self.assertFalse(report['inventoryChecked'])
        a['platform'] = b['platform'] = 'future-arch'
        with self.assertRaisesRegex(ValueError, 'unsupported'):
            checker.check_cards(b, a)

    def test_optional_archive_binding(self):
        for field in ('archiveId', 'sha256'):
            b, a = cards()
            b[field] = a[field]
            self.assertEqual(checker.check_cards(b, a)[1], 0)
            b[field] = 'b'*64 if field == 'sha256' else 'other'
            self.assertEqual(checker.check_cards(b, a)[1], 1)


class CliTests(unittest.TestCase):
    def run_cli(self, build, archive, *args, encoding='utf-8'):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp)/'build.json', Path(tmp)/'archive.json']
            for path, obj in zip(paths, (build, archive)):
                path.write_bytes(obj if isinstance(obj, bytes) else
                                 json.dumps(obj, ensure_ascii=False).encode('utf-8'))
            env = dict(os.environ, PYTHONIOENCODING=encoding)
            return subprocess.run([sys.executable, '-B', str(Path(checker.__file__)),
                                   *map(str, paths), *args], env=env, capture_output=True)

    def test_red_then_green_cli_and_cp1251(self):
        b, a = cards()
        b['gameVersion'] = 'чужая версия 🐷'
        red = self.run_cli(b, a, encoding='cp1251')
        self.assertEqual(red.returncode, 1, red.stderr)
        self.assertTrue(red.stdout.isascii())
        self.assertEqual(json.loads(red.stdout)['findings'][0]['build'], b['gameVersion'])
        b['gameVersion'] = a['build']['gameVersion']
        green = self.run_cli(b, a, encoding='cp1251')
        self.assertEqual(green.returncode, 0, green.stderr)
        self.assertEqual(json.loads(green.stdout)['status'], 'PASS')
        self.assertEqual(green.stdout, self.run_cli(b, a).stdout)

    def test_incomplete_symbol_archive_cli(self):
        for platform, path, size in [
                ('win-x64', 'Game.pdb', 0),
                ('osx-arm64', 'Game.dSYM/Contents/Info.plist', 100)]:
            with self.subTest(platform=platform):
                b, a = cards()
                b['platform'] = a['platform'] = platform
                a['symbolFiles'][0].update(path=path, sizeBytes=size)
                out = self.run_cli(b, a, encoding='cp1251')
                self.assertEqual(out.returncode, 1)
                self.assertEqual(json.loads(out.stdout)['status'], 'FAIL')
                a['symbolFiles'][0].update(sizeBytes=100, path=(
                    'Game.pdb' if platform == 'win-x64' else
                    'Game.dSYM/Contents/Resources/DWARF/Game'))
                self.assertEqual(self.run_cli(b, a).returncode, 0)

    def test_bad_json(self):
        for raw in [b'{', b'[]', b'null', b'{"tag":1,"tag":2}',
                    b'{"x":{"y":1,"y":2}}', b'{"x":NaN}',
                    b'{"x":Infinity}', b'{"x":-Infinity}', b'{"x":1e999}', b'\xff']:
            with self.subTest(raw=raw):
                out = self.run_cli(raw, ARCHIVE)
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertEqual(json.loads(out.stdout)['status'], 'ERROR')
                self.assertEqual(out.stderr, b'')
        b, _ = cards()
        self.assertEqual(self.run_cli(b, b'{"x":1,"x":2}').returncode, 2)

    def test_every_mismatch_cli(self):
        for field in (*checker.BIND_FIELDS, 'artifactId', 'platform'):
            b, a = cards()
            b[field] = 'a'*40 if field == 'sha' else 'different'
            with self.subTest(field=field):
                out = self.run_cli(b, a)
                self.assertEqual(out.returncode, 1, out.stderr)
                report = json.loads(out.stdout)
                self.assertEqual(report['findings'][0]['field'], field)
                self.assertEqual(report['findings'][0]['build'], b[field])

    def test_usage_and_missing_file(self):
        for args in [[], ['missing-build', 'missing-archive'], ['--unknown']]:
            out = subprocess.run([sys.executable, '-B', checker.__file__, *args], capture_output=True)
            self.assertEqual(out.returncode, 2)
            self.assertEqual(json.loads(out.stdout)['status'], 'ERROR')


if __name__ == '__main__':
    unittest.main()
