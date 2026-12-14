"""Synthetic, offline CLI contract tests for fact_lint."""
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOL = Path(__file__).with_name('fact_lint.py')


class FactLintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.catalog = self.root / 'facts.json'
        self.catalog.write_text(json.dumps({'facts': [
            {'id': 'farm', 'evidence': 'S'}, {'id': 'estimate', 'evidence': 'E'},
            {'id': 'fiction', 'evidence': 'D'}, {'id': 'rumor', 'evidence': 'U'}]}))
        self.table = self.root / 'strings.csv'
        self.write_rows([{'key': 'tag.fact', 'evidence': 'S', 'source_ref': 'farm'}])

    def write_rows(self, rows):
        with self.table.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=['key', 'en', 'ru', 'notes', 'evidence', 'source_ref'])
            writer.writeheader()
            writer.writerows(rows)

    def run_cli(self, expected, *args, encoding='utf-8'):
        env = dict(os.environ, PYTHONIOENCODING=encoding)
        result = subprocess.run([sys.executable, '-B', str(TOOL), str(self.table),
                                 '--facts', str(self.catalog), *map(str, args)],
                                capture_output=True, env=env)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertEqual(result.stderr, b'')
        return json.loads(result.stdout.decode(encoding))

    def test_allowed_and_fiction(self):
        self.write_rows([{'key': 'tag.fact', 'evidence': 'S', 'source_ref': 'farm'},
                         {'key': 'tag.estimate', 'evidence': '[E]', 'source_ref': 'estimate'},
                         {'key': 'tag.story', 'en': 'The moon is made of feed.'},
                         {'key': 'tag.design', 'evidence': 'D'}])
        self.assertEqual(self.run_cli(0)['summary']['rows'], 4)

    def test_missing_unknown_and_forbidden(self):
        for row, code in [({'evidence': 'S'}, 'missing_source_ref'),
                          ({'evidence': 'E', 'source_ref': 'absent'}, 'unknown_fact'),
                          ({'evidence': 'S', 'source_ref': 'rumor'}, 'unverified_fact'),
                          ({'notes': '[U]'}, 'unverified_label'),
                          ({'en': '[U] rumor', 'source_ref': 'farm'}, 'unverified_label'),
                          ({'evidence': 'U'}, 'unverified_label'),
                          ({'notes': '[S]'}, 'missing_source_ref'),
                          ({'ru': '[E] факт'}, 'missing_source_ref')]:
            with self.subTest(row=row):
                self.write_rows([{'key': 'tag.bad', **row}])
                findings = self.run_cli(1)['findings']
                self.assertIn(code, [f['code'] for f in findings])
                self.assertTrue(all(f['key'] == 'tag.bad' for f in findings))

    def test_all_references_checked(self):
        self.write_rows([{'key': 'tag.fact', 'evidence': 'S', 'source_ref': 'farm|absent|rumor'}])
        self.assertEqual({f['code'] for f in self.run_cli(1)['findings']},
                         {'unknown_fact', 'unverified_fact'})

    def test_factual_claim_cannot_use_fiction_as_source(self):
        for annotation in [{'evidence': 'S'}, {'evidence': 'E'},
                           {'notes': '[S]'}, {'en': '[E] claim'}]:
            with self.subTest(annotation=annotation):
                self.write_rows([{'key': 'tag.falsepass', 'source_ref': 'fiction',
                                  **annotation}])
                findings = self.run_cli(1)['findings']
                self.assertEqual([f['code'] for f in findings], ['nonfactual_source'])
                self.assertEqual(findings[0]['key'], 'tag.falsepass')
                self.assertEqual(findings[0]['line'], 2)

    def test_factual_claim_accepts_supported_and_estimated_sources(self):
        self.write_rows([{'key': 'tag.' + label, 'evidence': label,
                          'source_ref': 'farm|estimate'} for label in ['S', 'E']])
        self.assertEqual(self.run_cli(0)['summary']['rows'], 2)

    def test_mixed_package_preserves_fiction_provenance(self):
        self.write_rows([
            {'key': 'events.ventilation_silence.caption',
             'en': 'The fans stopped. Everyone noticed.',
             'source_ref': 'seed ventilation_silence'},
            {'key': 'tag.design', 'evidence': 'D', 'source_ref': 'card escape'},
            {'key': 'tag.fact', 'evidence': 'S', 'source_ref': 'farm'}])
        self.assertEqual(self.run_cli(0)['summary']['rows'], 3)

    def test_unverified_label_with_fiction_provenance_is_rejected(self):
        self.write_rows([{'key': 'tag.rumor', 'notes': '[U]',
                          'source_ref': 'seed ventilation_silence'}])
        self.assertEqual([f['code'] for f in self.run_cli(1)['findings']],
                         ['unverified_label'])

    def test_bad_evidence_does_not_pass(self):
        self.write_rows([{'key': 'tag.fact', 'evidence': 's', 'source_ref': 'farm'}])
        self.assertEqual(self.run_cli(1)['findings'][0]['code'], 'bad_evidence')

    def test_report_and_legacy_stdout_encodings(self):
        self.write_rows([{'key': 'tag.🐷', 'evidence': 'S', 'source_ref': 'несуществующий🐷'}])
        report = self.root / 'report.json'
        for encoding in ['ascii', 'cp1251']:
            with self.subTest(encoding=encoding):
                data = self.run_cli(1, '--out', report, encoding=encoding)
                self.assertEqual(json.loads(report.read_text(encoding='utf-8')), data)
                self.assertEqual(data['findings'][0]['key'], 'tag.🐷')

    def test_invalid_catalogs(self):
        for content in ['{', '[]', '{}', '{"facts":{}}', '{"facts":[null]}',
                        '{"facts":[{"id":"a","evidence":"X"}]}',
                        '{"facts":[{"id":"","evidence":"S"}]}',
                        '{"facts":[{"id":"a","evidence":"S"},{"id":"a","evidence":"E"}]}',
                        '{"facts":[],"facts":[]}']:
            with self.subTest(content=content):
                self.catalog.write_text(content)
                self.assertEqual(self.run_cli(2)['status'], 'error')

    def test_invalid_csv(self):
        for content in ['en\ntext\n', 'key,key\na,a\n', 'key,en\na,b,c\n',
                        'key,en\na\n', 'key,en\n"unterminated', 'key\n""\n', 'key\na\na\n']:
            with self.subTest(content=content):
                self.table.write_text(content)
                self.assertEqual(self.run_cli(2)['status'], 'error')

    def test_missing_and_invalid_utf8_inputs(self):
        self.catalog.unlink()
        self.run_cli(2)
        self.catalog.write_bytes(b'\xff')
        self.run_cli(2)
        self.catalog.write_text('{"facts":[]}')
        self.table.write_bytes(b'\xff')
        self.run_cli(2)
        self.table.unlink()
        self.run_cli(2)

    def test_empty_directory_is_error(self):
        self.table.unlink()
        self.table.mkdir()
        self.run_cli(2)

    def test_directory_filters_auxiliary_tables(self):
        self.table.unlink()
        self.table.mkdir()
        (self.table / 'tag.csv').write_text('key,en\ntag.story,hello\n')
        (self.table / 'glossary.csv').write_text('not a string table')
        (self.table / 'tag.pseudo.csv').write_text('not a string table')
        self.assertEqual(self.run_cli(0)['summary']['files'], 1)

    def test_bom_and_multiline_csv(self):
        self.table.write_text('\ufeffkey,en,evidence,source_ref\n'
                              'tag.fact,"line one\nline two",S,farm\n', encoding='utf-8')
        self.assertEqual(self.run_cli(0)['summary']['rows'], 1)

    def test_duplicate_keys_across_package(self):
        self.table.unlink()
        self.table.mkdir()
        for name in ['a.csv', 'b.csv']:
            (self.table / name).write_text('key,en\ntag.same,hello\n')
        self.run_cli(2)

    def test_missing_cli_arguments(self):
        result = subprocess.run([sys.executable, '-B', str(TOOL)], capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b'Traceback', result.stderr)

    def test_output_failure(self):
        self.run_cli(2, '--out', self.root)

    def test_empty_catalog_and_header_only_package(self):
        self.catalog.write_text('{"facts":[]}')
        self.write_rows([])
        self.assertEqual(self.run_cli(0)['summary']['rows'], 0)


if __name__ == '__main__':
    unittest.main()
