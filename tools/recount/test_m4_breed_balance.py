"""Synthetic #602 campaigns; no live M4 acceptance evidence."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction

from tools.recount import m4_breed_balance as recount


def campaign():
    assignments, attempts = [], []
    wins = [[208, 209, 208, 209], [220, 220, 221, 221], [196] * 4]
    for b, breed in enumerate(['breed_a', 'breed_b', 'breed_c']):
        for p in range(1, 5):
            for i in range(417 if b < 2 else 416):
                row = dict(attemptId=str(len(assignments)), runSeed=str(len(assignments)),
                           breedContentId=breed, players=p)
                assignments.append(row)
                attempts.append(dict(row, outcome='escape' if i < wins[b][p-1] else 'game_limit'))
    manifest = dict(gameVersion='a' * 40, baseCommit='b' * 40, contentVersion='synthetic-v1',
                    plannedAttempts=5000, uniqueSeedsPlanned=5000,
                    selectedM4Breeds=['breed_a', 'breed_b', 'breed_c'], assignments=assignments)
    manifest['manifestHash'] = digest(assignments)
    return dict(manifest=manifest, attempts=attempts,
                **{k: manifest[k] for k in ['gameVersion', 'baseCommit', 'contentVersion', 'manifestHash']},
                exampleOnly=True,
                breedCoverage=[dict(breedContentId='breed_' + x, status='measured' if x < 'd' else 'not_measured',
                                    standardizedWinrate=None) for x in 'abcdef'],
                thresholds=dict(breedDeviationPp=10, maxSpreadPp=15, bandApproved=False))


def digest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False).encode()).hexdigest()


class BalanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = campaign()

    def setUp(self):
        self.data = copy.deepcopy(self.fixture)

    def invalid(self):
        with self.assertRaises(recount.InconclusiveDataError):
            recount.recount_breed_balance(self.data)

    def test_fixture_pass_and_exact_values(self):
        r = recount.recount_breed_balance(self.data)
        self.assertEqual(r['status'], 'PASS')
        self.assertFalse(r['m4Accepted'])
        self.assertEqual(Fraction(r['breeds'][0]['standardizedWinrate']), Fraction(1, 2))
        self.assertEqual(Fraction(r['breeds'][1]['standardizedWinrate']), Fraction(147, 278))
        self.assertEqual(r['reportedAttempts'], 5000)

    def test_fixture_602_exact_1502_spread(self):
        # #602 gives illustrative decimal rates, not integer counts for 5000 rows.
        rates = dict(a=Fraction('0.50'), b=Fraction('0.5751'), c=Fraction('0.4249'))
        mean, spread, passed = recount.evaluate_band(rates, Fraction(10), Fraction(15))
        self.assertEqual(mean, Fraction('0.50'))
        self.assertEqual(spread, Fraction('15.02'))
        self.assertFalse(passed)

    def test_band_fail(self):
        self.data['thresholds']['maxSpreadPp'] = '5.76'
        self.assertEqual(recount.recount_breed_balance(self.data)['status'], 'FAIL')

    def test_exact_boundary_and_just_outside(self):
        r = recount.recount_breed_balance(self.data)
        spread = Fraction(r['spreadPercentagePoints'])
        self.data['thresholds']['maxSpreadPp'] = str(spread)
        self.assertEqual(recount.recount_breed_balance(self.data)['status'], 'PASS')
        self.data['thresholds']['maxSpreadPp'] = str(spread - Fraction(1, 10**12))
        self.assertEqual(recount.recount_breed_balance(self.data)['status'], 'FAIL')

    def test_cli_exact_json_numeric_threshold(self):
        # The lower decimal rounds up to the exact spread if parsed as float.
        for threshold, code in [('5.76231322634200332042058660763', 1),
                                ('5.76231322634200332042058660764', 0)]:
            for quoted in (False, True):
                with self.subTest(threshold=threshold, quoted=quoted):
                    self.data['thresholds']['maxSpreadPp'] = threshold
                    content = json.dumps(self.data)
                    if not quoted:
                        content = content.replace(json.dumps(threshold), threshold)
                    with tempfile.TemporaryDirectory() as tmp:
                        path = Path(tmp) / 'input.json'
                        path.write_text(content, encoding='utf-8')
                        p = subprocess.run([sys.executable, '-B', recount.__file__, str(path)],
                                           capture_output=True, text=True)
                    self.assertEqual(p.returncode, code, p.stderr)
                    result = json.loads(p.stdout)
                    self.assertEqual(result['status'], 'FAIL' if code else 'PASS')
                    self.assertEqual(Fraction(result['thresholds']['maxSpreadPp']),
                                     Fraction(threshold))

    def test_cli_duplicate_unicode_key_cp1251(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'input.json'
            path.write_text('{"\\u732a":1,"\\u732a":2}', encoding='ascii')
            p = subprocess.run([sys.executable, '-B', recount.__file__, str(path)],
                               capture_output=True,
                               env={**os.environ, 'PYTHONIOENCODING': 'cp1251'})
        self.assertEqual(p.returncode, 2, p.stderr)
        result = json.loads(p.stdout.decode('ascii'))
        self.assertEqual(result['status'], 'INCONCLUSIVE')
        self.assertEqual(result['exit_code'], 2)
        self.assertIn('duplicate JSON key', result['errors'][0])
        self.assertIn('猪', result['errors'][0])

    def test_deviation_boundary(self):
        r = recount.recount_breed_balance(self.data)
        dev = max(abs(Fraction(b['deviationPercentagePoints'])) for b in r['breeds'])
        self.data['thresholds']['breedDeviationPp'] = str(dev)
        self.assertEqual(recount.recount_breed_balance(self.data)['status'], 'PASS')
        self.data['thresholds']['breedDeviationPp'] = str(dev - Fraction(1, 10**12))
        self.assertEqual(recount.recount_breed_balance(self.data)['status'], 'FAIL')

    def test_missing_attempt_and_breed(self):
        self.data['attempts'].pop()
        self.invalid()
        self.data['attempts'] = [r for r in self.data['attempts'] if r['breedContentId'] != 'breed_c']
        self.invalid()

    def test_technical_failure_kept_in_denominator(self):
        self.data['attempts'][0]['outcome'] = 'technical_failure'
        r = recount.recount_breed_balance(self.data)
        self.assertEqual(r['status'], 'FAIL')
        self.assertEqual(r['technicalFailures'], 1)
        self.assertEqual(r['breeds'][0]['assigned'], 1668)
        self.assertEqual(Fraction(r['breeds'][0]['standardizedWinrate']), Fraction(833, 1668))

    def test_duplicate_attempt_order_independent(self):
        for reverse in [False, True]:
            self.data = copy.deepcopy(self.fixture)
            row = dict(self.data['attempts'][0], outcome='bogus')
            self.data['attempts'].append(row)
            if reverse:
                self.data['attempts'].reverse()
            self.invalid()

    def test_manifest_validation(self):
        for mutate in [lambda m: m['assignments'].pop(),
                       lambda m: m['assignments'][1].update(runSeed='0'),
                       lambda m: m['assignments'][1].update(attemptId='0'),
                       lambda m: m['assignments'][1].update(players=True),
                       lambda m: m['assignments'][1].update(players=5),
                       lambda m: m['assignments'][1].update(breedContentId='unknown'),
                       lambda m: m['assignments'][1].update(runSeed='01'),
                       lambda m: m['assignments'][1].update(runSeed=str(2**64)),
                       lambda m: m.update(plannedAttempts=True),
                       lambda m: m.update(uniqueSeedsPlanned=4999),
                       lambda m: m.update(selectedM4Breeds=['breed_a'] * 3)]:
            with self.subTest(mutate=mutate):
                self.data = copy.deepcopy(self.fixture)
                mutate(self.data['manifest'])
                self.data['manifest']['manifestHash'] = digest(self.data['manifest']['assignments'])
                self.data['manifestHash'] = self.data['manifest']['manifestHash']
                self.invalid()

    def test_binding_and_outcomes(self):
        for field, value in [('gameVersion', 'main'), ('baseCommit', 'c'*40),
                             ('contentVersion', 'other'), ('manifestHash', '0'*64)]:
            self.data = copy.deepcopy(self.fixture)
            self.data[field] = value
            self.invalid()
        for field, value in [('runSeed', '10000'), ('players', 2),
                             ('breedContentId', 'breed_b'), ('outcome', 'unknown')]:
            self.data = copy.deepcopy(self.fixture)
            self.data['attempts'][0][field] = value
            self.invalid()

    def test_no_band_or_unapproved_real_campaign(self):
        for thresholds in [None, {}, dict(breedDeviationPp=True, maxSpreadPp=15),
                           dict(breedDeviationPp=-1, maxSpreadPp=15),
                           dict(breedDeviationPp='NaN', maxSpreadPp=15)]:
            self.data['thresholds'] = thresholds
            self.invalid()
        self.data = copy.deepcopy(self.fixture)
        self.data['exampleOnly'] = False
        self.invalid()
        self.data['thresholds']['bandApproved'] = True
        self.assertEqual(recount.recount_breed_balance(self.data)['status'], 'PASS')
        self.assertFalse(recount.recount_breed_balance(self.data)['m4Accepted'])

    def test_coverage_requires_six_unique_breeds_and_null_unmeasured(self):
        for mutate in [lambda rows: rows.pop(), lambda rows: rows.append(rows[0]),
                       lambda rows: rows[-1].update(standardizedWinrate=0),
                       lambda rows: rows[0].update(status='not_measured')]:
            self.data = copy.deepcopy(self.fixture)
            mutate(self.data['breedCoverage'])
            self.invalid()

    def test_reordered_attempts(self):
        self.data['attempts'].reverse()
        self.assertEqual(recount.recount_breed_balance(self.data)['status'], 'PASS')

    def test_unequal_p_weights(self):
        # Independent exact mean of the four observed rates, not pooled across P.
        for row in self.data['attempts']:
            row['outcome'] = 'escape' if row['players'] == 1 else 'litter_exhausted'
        r = recount.recount_breed_balance(self.data)
        self.assertTrue(all(Fraction(b['standardizedWinrate']) == Fraction(1, 4) for b in r['breeds']))

    def test_cli_noninteger_manifest_players(self):
        # Decimal parsing must still reject invalid assignments with JSON output.
        self.data['manifest']['assignments'][0]['players'] = 1.5
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'input.json'
            path.write_text(json.dumps(self.data), encoding='utf-8')
            p = subprocess.run([sys.executable, '-B', recount.__file__, str(path)],
                               capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(json.loads(p.stdout)['status'], 'INCONCLUSIVE')

    def test_cli_and_strict_json(self):
        for content, code in [(json.dumps(self.data), 0), ('{"a":1,"a":2}', 2),
                              ('{"a":NaN}', 2), ('{', 2), ('[]', 2)]:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'input.json'
                path.write_text(content)
                p = subprocess.run([sys.executable, '-B', recount.__file__, str(path)],
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, code, p.stderr)
                self.assertEqual(json.loads(p.stdout)['exit_code'], code)


if __name__ == '__main__':
    unittest.main()
