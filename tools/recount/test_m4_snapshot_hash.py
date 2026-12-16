"""Independent fixtures and rejection/CLI checks for the synthetic QA oracle."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.recount import m4_snapshot_hash as m


class OracleTests(unittest.TestCase):
    def test_exact_oracles(self):
        report = m.recount()
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(len(report['hashes']), 39)
        self.assertEqual(len(report['rng']), 12)
        self.assertEqual(len(m.EXPECTED_S0_BYTES), 1062)
        self.assertEqual(m.canonical_bytes(m.snapshot()), m.EXPECTED_S0_BYTES)

    def test_wrong_expected_hash_is_red(self):
        with patch.dict(m.EXPECTED_SENSITIVE, {'B01': '0' * 64}):
            self.assertEqual(m.recount()['exit_code'], 1)

    def test_wrong_canonical_bytes_is_red(self):
        with patch.object(m, 'EXPECTED_S0_BYTES', b'{}'):
            self.assertEqual(m.recount()['exit_code'], 1)

    def test_projection_substitution_is_red(self):
        with patch.object(m, 'public_hash', m.full_hash):
            self.assertEqual(m.recount()['exit_code'], 1)


    def test_empty_fixture_group_is_red(self):
        with patch.object(m, 'EQUAL', []):
            self.assertEqual(m.recount()['exit_code'], 1)

    def test_rng_mismatch_is_red(self):
        bad = list(m.RNG_ORACLES)
        seed, name, draws, _, inc = bad[0]
        bad[0] = (seed, name, draws, '0x0000000000000000', inc)
        with patch.object(m, 'RNG_ORACLES', bad):
            self.assertEqual(m.recount()['exit_code'], 1)

    def test_pcg_reference_output_sequence(self):
        gen = m.Pcg32(42, 54)
        self.assertEqual([gen.next() for _ in range(6)],
                         [0xa15c02b7, 0x7b47f409, 0xba1d3330,
                          0x83d2f293, 0xbfa4784b, 0xcbed606e])


class SpecTests(unittest.TestCase):
    @staticmethod
    def source():
        rows = ['## 5. S0', m.H0]
        for group, section in [('A', 6), ('C', 7), ('E', 8), ('B', 9)]:
            rows.append(f'## {section}. {group}')
            expected = (m.EXPECTED_SENSITIVE if group == 'B' else
                        {key: m.H0 for key, _, _ in m.EQUAL if key.startswith(group)})
            rows.extend(f'| `{key}` | `{sha}` |' for key, sha in expected.items())
        rows.extend(['## 10. H',
                     f'| `H01` | `{m.H0}` / `{m.EXTRA_SHA["H01b"]}` |',
                     f'| `H02` | `{m.H0}` / `{m.EXTRA_SHA["H02b"]}` |',
                     f'| `H03` | `{m.PUBLIC_SHA}` |', '## 11. D',
                     f'| `D01` | `{m.H0}` | `{m.PUBLIC_SHA}` |',
                     f'| `D01` | `{m.EXTRA_SHA["D01b"]}` | `{m.PUBLIC_SHA}` |', '## 12. end'])
        return '\n'.join(rows)

    def test_tables_green_then_red_mutations(self):
        source = self.source()
        self.assertEqual(m.recount(source)['status'], 'PASS')
        mutations = [source.replace(m.EXPECTED_SENSITIVE['B01'], '0' * 64),
                     '\n'.join(line for line in source.splitlines() if not line.startswith('| `B11`')),
                     '\n'.join(line for line in source.splitlines() if not line.startswith('| `H03`')),
                     source.replace('| `A01`', '| `A99`'),
                     source.replace('## 7. C', '## 7. C\n| `C01` | `' + m.H0 + '` |'),
                     '', source.replace(m.PUBLIC_SHA, '0' * 64)]
        for changed in mutations:
            with self.subTest(changed=changed):
                self.assertEqual(m.recount(changed)['status'], 'FAIL')

    def test_cli_spec_red_then_green(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'spec.md'
            for source, code in [(self.source().replace(m.EXPECTED_SENSITIVE['B01'], '0'*64), 1),
                                 (self.source(), 0)]:
                path.write_text(source, encoding='utf-8')
                proc = subprocess.run([sys.executable, '-B', m.__file__, '--spec', str(path)],
                                      capture_output=True)
                self.assertEqual(proc.returncode, code, proc.stderr)
                self.assertEqual(json.loads(proc.stdout)['exit_code'], code)


class ValidationTests(unittest.TestCase):
    def test_duplicates_rejected_in_both_orders_and_nested(self):
        for pairs in [('"x":1,"x":2'), ('"x":2,"x":1'),
                      ('"x":1,"\\u0078":1')]:
            for raw in ['{' + pairs + '}', '{"ephemeral":{' + pairs + '}}']:
                with self.subTest(raw=raw), self.assertRaises(m.CanonError):
                    m.strict_loads(raw)

    def test_invalid_json_and_constants(self):
        for raw in ['', '{', '[] trailing', '{"a":NaN}', '{"a":Infinity}',
                    '{"a":-Infinity}', '{"a":01}']:
            with self.subTest(raw=raw), self.assertRaises(m.CanonError):
                m.strict_loads(raw)

    def test_no_decimal_rounding_before_binary32_check(self):
        raw = json.dumps(m.snapshot()).replace('1.25', '1.25000000000000000000000000001')
        with self.assertRaises(m.CanonError):
            m.full_hash(m.strict_loads(raw))

    def test_bad_values_and_shapes(self):
        mutations = [
            ('/domain', 'sim.snapshot.public/1'), ('/tick', True), ('/tickHz', 30.0),
            ('/pigs', []), ('/pigs', None), ('/pigs/0/id', False),
            ('/pigs/0/controllerPeerId', '7'), ('/pigs/0/position', []),
            ('/pigs/0/position/x', 1.1), ('/pigs/0/position/x', True),
            ('/pigs/0/position/x', 10**400), ('/pigs/0/position/x', float('inf')),
            ('/pigs/0/position/x', '0x123'), ('/pigs/0/position/x', None),
            ('/events', {}), ('/events/0/detailId', ''),
            ('/events/0/detailId', '\ud800'), ('/events/0/kind', 2.5),
            ('/privateWorld', []), ('/privateWorld/doorStates', None),
            ('/privateWorld/alarmStates/0/state', 1),
            ('/privateWorld/vote/options', [{}]),
            ('/privateWorld/vote/options', [1]),
            ('/privateWorld/vote/options', ['a', 'a']),
            ('/privateWorld/vote/options', []),
            ('/privateWorld/vote/ballots', None),
            ('/privateWorld/vote/ballots/0/option', 'outside'),
            ('/privateWorld/vote/countdownEndTick', False),
            ('/sharedRng/streams', None), ('/sharedRng/streams/0/name', 'Herd Stream'),
            ('/sharedRng/streams/0/state', None), ('/sharedRng/streams/0/inc', 1),
            ('/sharedRng/streams/0/state', '0x123'), ('/sharedRng/streams/0/draws', -1),
            ('/sharedRng/streams/0/draws', True), ('/sharedRng/runSeed', 439.0),
        ]
        for path, value in mutations:
            with self.subTest(path=path, value=repr(value)), self.assertRaises(m.CanonError):
                m.full_hash(m.variant((path, value)))
        for root in [None, [], 1, 'snapshot']:
            with self.subTest(root=root), self.assertRaises(m.CanonError):
                m.full_hash(root)

    def test_missing_and_extra_fields_at_every_object(self):
        def objects(value, path=''):
            if isinstance(value, dict):
                yield path, value
                for key, child in value.items():
                    if key != 'ephemeral':
                        yield from objects(child, path + '/' + key)
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    yield from objects(child, path + '/' + str(index))
        for path, obj in objects(m.snapshot()):
            extra = dict(obj, unexpected=0)
            missing = {key: value for key, value in obj.items() if key != next(iter(obj))}
            for invalid in [extra, missing]:
                doc = m.snapshot() if path else invalid
                if path:
                    m.poke(doc, path, invalid)
                with self.subTest(path=path, invalid=invalid), self.assertRaises(m.CanonError):
                    m.full_hash(doc)

    def test_duplicate_identity_rejected_in_either_order(self):
        for path in ['/pigs', '/sharedRng/streams', '/privateWorld/doorStates',
                     '/privateWorld/alarmStates', '/privateWorld/vote/ballots']:
            doc = m.snapshot()
            target = doc
            for token in path.strip('/').split('/'):
                target = target[token]
            duplicate = copy.deepcopy(target[0])
            for key, value in [('state', 'changed'), ('controllerPeerId', 999), ('draws', 99)]:
                if key in duplicate:
                    duplicate[key] = value
            for rows in [target + [duplicate], [duplicate] + target]:
                with self.subTest(path=path), self.assertRaises(m.CanonError):
                    m.full_hash(m.poke(m.snapshot(), path, rows))

    def test_sorting_collections_and_preserving_ordered_lists(self):
        doc = m.snapshot()
        for name in ['doorStates', 'alarmStates']:
            doc['privateWorld'][name].append({'id': 99, 'state': 'open'})
        changed = copy.deepcopy(doc)
        changed['pigs'].reverse()
        changed['sharedRng']['streams'].reverse()
        for name in ['doorStates', 'alarmStates']:
            changed['privateWorld'][name].reverse()
        changed['privateWorld']['vote']['ballots'].reverse()
        self.assertEqual(m.full_hash(changed), m.full_hash(doc))
        for path in ['/events', '/privateWorld/vote/options']:
            changed = copy.deepcopy(doc)
            target = changed
            for token in path.strip('/').split('/'):
                target = target[token]
            target.reverse()
            self.assertNotEqual(m.full_hash(changed), m.full_hash(doc))

    def test_each_pig_field_and_rng_field_is_sensitive(self):
        for index in range(2):
            for vector in ['position', 'velocity']:
                for axis in 'xyz':
                    path = f'/pigs/{index}/{vector}/{axis}'
                    with self.subTest(path=path):
                        self.assertNotEqual(m.full_hash(m.variant((path, 16.0))), m.H0)
            for field in ['id', 'controllerPeerId']:
                self.assertNotEqual(m.full_hash(m.variant((f'/pigs/{index}/{field}', 99))), m.H0)
        for field, value in [('state', '0x0000000000000000'), ('inc', '0x0000000000000001'),
                             ('name', 'another'), ('draws', 100)]:
            self.assertNotEqual(m.full_hash(m.variant((f'/sharedRng/streams/0/{field}', value))), m.H0)

    def test_bits_idempotence_and_ephemeral_exclusion(self):
        canonical = m.canonicalize(m.snapshot())
        self.assertEqual(m.canonicalize(canonical), canonical)
        self.assertEqual(m.full_hash(m.strict_loads(m.encode(canonical))), m.H0)
        self.assertEqual(m.full_hash(m.variant(('/ephemeral', {'arbitrary': '☃'}))), m.H0)
        self.assertEqual(m.f32('0x3FA00000', '/'), '0x3fa00000')
        self.assertEqual(m.f32(-0.0, '/'), '0x80000000')
        self.assertEqual(m.f32(2**-149, '/'), '0x00000001')
        with self.assertRaises(m.CanonError):
            m.f32(2**-150, '/')
        self.assertNotEqual(m.public_hash(m.snapshot()), m.H0)
        self.assertEqual(m.public_hash(canonical), m.PUBLIC_SHA)

    def test_quote_bytes(self):
        self.assertEqual(m.quote('"\\\n\t\0é'), '\"\\"\\\\\\u000a\\u0009\\u0000é\"')
        with self.assertRaises(m.CanonError):
            m.encode(True)


class CliTests(unittest.TestCase):
    def cli(self, *args, encoding='utf-8'):
        return subprocess.run([sys.executable, '-B', str(Path(m.__file__)), *map(str, args)],
                              capture_output=True, env={**os.environ, 'PYTHONIOENCODING': encoding})

    def test_suite_ascii_transport(self):
        for encoding in ['utf-8', 'cp1251']:
            proc = self.cli(encoding=encoding)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)['status'], 'PASS')
            proc.stdout.decode('ascii')

    def test_pass_fail_error_and_unicode_diagnostic_cp1251(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'snapshot.json'
            path.write_text(json.dumps(m.snapshot()), encoding='utf-8')
            for sha, code in [(m.H0, 0), ('0' * 64, 1)]:
                proc = self.cli('--snapshot', path, '--expected-sha256', sha)
                self.assertEqual(proc.returncode, code, proc.stderr)
                self.assertEqual(json.loads(proc.stdout)['exit_code'], code)
            path.write_text('{"☃":1,"☃":2}', encoding='utf-8')
            proc = self.cli('--snapshot', path, encoding='cp1251')
            self.assertEqual(proc.returncode, 2)
            proc.stdout.decode('ascii')
            self.assertIn('☃', json.loads(proc.stdout)['errors'][0])
            path.write_bytes(b'\xff')
            self.assertEqual(self.cli('--snapshot', path).returncode, 2)
            self.assertEqual(self.cli('--snapshot', path / 'missing').returncode, 2)
            self.assertEqual(self.cli('--expected-sha256', m.H0).returncode, 2)
            self.assertEqual(self.cli('--unknown').returncode, 2)


if __name__ == '__main__':
    unittest.main()
