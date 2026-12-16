"""Independent M4 breed recount (0 PASS, 1 FAIL, 2 INCONCLUSIVE).

Input: {manifest, attempts, breedCoverage, thresholds, exampleOnly, gameVersion,
baseCommit, contentVersion, manifestHash}. Manifest contains the same four binding
fields, plannedAttempts=uniqueSeedsPlanned=5000, selectedM4Breeds (three IDs), and
assignments. Each assignment has attemptId, runSeed (canonical uint64 string),
breedContentId and players (1..4); each attempt repeats these plus outcome.
manifestHash is SHA256 of assignments encoded as UTF-8 JSON with sort_keys=True,
ensure_ascii=False and separators=(',', ':'). Preserve manifest array order.

breedCoverage lists six unique breedContentId/status rows, with all unselected
breeds not_measured and standardizedWinrate=null. thresholds explicitly supplies
breedDeviationPp, maxSpreadPp (decimal numbers or exact fraction strings), and
bandApproved. Unapproved bands are usable only with exampleOnly=true. Synthetic
PASS is solely a fixture result. m4Accepted is always false: this tool cannot
accept a milestone. Primary scope is the P-stratified #602 winrate band, not the
additional composition/route/time diagnostics of the complete #412 protocol.
"""
import sys
sys.dont_write_bytecode = True

import argparse
from collections import Counter
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re


class InconclusiveDataError(ValueError):
    """Incomplete, invalid or incomparable campaign evidence."""


def require(condition, message):
    if not condition:
        raise InconclusiveDataError(message)


def integer(value, name):
    require(type(value) is int, f'{name} must be an integer')
    return value


def text(value, name):
    require(isinstance(value, str) and bool(value.strip()), f'{name} must be a non-empty string')
    return value


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'duplicate JSON key {key!r}')
        result[key] = value
    return result


def load_json_strict(path):
    def reject(value):
        raise InconclusiveDataError(f'invalid JSON constant {value}')
    with Path(path).open(encoding='utf-8-sig') as handle:
        return json.load(handle, object_pairs_hook=unique_object, parse_constant=reject,
                         parse_float=Decimal)


def rows_by_id(rows, field, name):
    require(isinstance(rows, list), f'{name} must be a list')
    result = {}
    # Detect identities before validating payloads: a bad duplicate cannot shadow a good row.
    for row in rows:
        require(isinstance(row, dict), f'{name} row must be an object')
        key = text(row.get(field), f'{name}.{field}')
        require(key not in result, f'duplicate {name} {field}: {key}')
        result[key] = row
    return result


def assignment(row, breeds):
    seed = row.get('runSeed')
    require(isinstance(seed, str) and re.fullmatch(r'0|[1-9][0-9]{0,19}', seed)
            and int(seed) < 2**64, 'runSeed must be a canonical uint64 string')
    players = integer(row.get('players'), 'players')
    require(1 <= players <= 4, 'players outside 1..4')
    breed = text(row.get('breedContentId'), 'breedContentId')
    require(breed in breeds, f'unknown breed {breed}')
    return seed, breed, players


def band_number(value, name):
    require(type(value) in (str, int, float, Decimal), f'{name} must be numeric')
    try:
        number = Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError) as error:
        raise InconclusiveDataError(f'invalid {name}') from error
    require(0 <= number <= 100, f'{name} outside 0..100 percentage points')
    return number


def evaluate_band(rates, deviation, spread_limit):
    """Compare exact rates; all arguments are Fractions, no rounded intermediates."""
    mean = sum(rates.values(), Fraction()) / len(rates)
    spread = (max(rates.values()) - min(rates.values())) * 100
    return mean, spread, spread <= spread_limit and all(
        abs((rate - mean) * 100) <= deviation for rate in rates.values())


def recount_breed_balance(data):
    """Validate all 5000 identities, then compare exact equal-P breed rates."""
    require(isinstance(data, dict), 'input root must be an object')
    manifest = data.get('manifest')
    require(isinstance(manifest, dict), 'missing manifest')
    for field in ('plannedAttempts', 'uniqueSeedsPlanned'):
        require(integer(manifest.get(field), field) == 5000, f'{field} must equal 5000')
    breeds = manifest.get('selectedM4Breeds')
    require(isinstance(breeds, list) and len(breeds) == 3, 'exactly three selectedM4Breeds required')
    for breed in breeds:
        text(breed, 'selectedM4Breeds')
    require(len(set(breeds)) == 3, 'duplicate selectedM4Breeds')
    breeds = sorted(breeds)
    for field in ('gameVersion', 'baseCommit', 'contentVersion', 'manifestHash'):
        value = text(manifest.get(field), field)
        require(data.get(field) == value, f'{field} does not match manifest')
        if field in ('gameVersion', 'baseCommit'):
            require(re.fullmatch(r'[0-9a-f]{40}', value) is not None, f'{field} must be a full SHA')
    planned = rows_by_id(manifest.get('assignments'), 'attemptId', 'assignments')
    require(len(planned) == 5000, 'manifest must contain exactly 5000 assignments')
    canonical = json.dumps(manifest['assignments'], sort_keys=True, ensure_ascii=False,
                           separators=(',', ':')).encode('utf-8')
    require(hashlib.sha256(canonical).hexdigest() == manifest['manifestHash'], 'manifest hash mismatch')
    seeds, quotas, identities = set(), Counter(), {}
    for key, row in planned.items():
        seed, breed, players = assignment(row, breeds)
        require(seed not in seeds, f'duplicate runSeed {seed}')
        seeds.add(seed)
        quotas[breed, players] += 1
        identities[key] = seed, breed, players
    for index, cell in enumerate((b, p) for b in breeds for p in range(1, 5)):
        require(quotas[cell] == (417 if index < 8 else 416), f'incorrect stratum quota {cell}')

    coverage = rows_by_id(data.get('breedCoverage'), 'breedContentId', 'breedCoverage')
    require(len(coverage) == 6 and set(breeds) <= coverage.keys(), 'six-breed coverage required')
    for breed, row in coverage.items():
        require(row.get('status') == ('measured' if breed in breeds else 'not_measured'),
                f'incorrect coverage status {breed}')
        if breed not in breeds:
            require('standardizedWinrate' in row and row['standardizedWinrate'] is None,
                    f'unmeasured breed {breed} requires null standardizedWinrate')

    observed = rows_by_id(data.get('attempts'), 'attemptId', 'attempts')
    require(observed.keys() == planned.keys(), 'missing or unknown attempts; all 5000 required')
    wins, failures = Counter(), Counter()
    for key, row in observed.items():
        ident = assignment(row, breeds)
        require(ident == identities[key], f'attempt {key} does not match manifest assignment')
        outcome = row.get('outcome')
        require(isinstance(outcome, str) and outcome in
                ('escape', 'litter_exhausted', 'game_limit', 'technical_failure'),
                f'invalid outcome for attempt {key}')
        cell = ident[1:]
        wins[cell] += outcome == 'escape'
        failures[cell] += outcome == 'technical_failure'

    thresholds = data.get('thresholds')
    require(isinstance(thresholds, dict), 'explicit thresholds required; no default balance band')
    deviation = band_number(thresholds.get('breedDeviationPp'), 'breedDeviationPp')
    spread_limit = band_number(thresholds.get('maxSpreadPp'), 'maxSpreadPp')
    require(type(data.get('exampleOnly')) is bool, 'exampleOnly must be explicit boolean')
    require(type(thresholds.get('bandApproved')) is bool, 'bandApproved must be explicit boolean')
    require(data['exampleOnly'] or thresholds['bandApproved'], 'real campaign requires approved band')
    rates = {b: sum((Fraction(wins[b, p], quotas[b, p]) for p in range(1, 5)), Fraction()) / 4
             for b in breeds}
    mean, spread, within_band = evaluate_band(rates, deviation, spread_limit)
    results = []
    for b in breeds:
        delta = (rates[b] - mean) * 100
        results.append(dict(breedContentId=b, assigned=sum(quotas[b, p] for p in range(1, 5)),
                            standardizedWinrate=str(rates[b]), deviationPercentagePoints=str(delta),
                            withinDeviation=abs(delta) <= deviation,
                            cells=[dict(players=p, assigned=quotas[b, p], escapes=wins[b, p],
                                        technicalFailures=failures[b, p]) for p in range(1, 5)]))
    technical = sum(failures.values())
    passed = within_band and not technical
    return dict(status='PASS' if passed else 'FAIL', exit_code=0 if passed else 1,
                exampleOnly=data['exampleOnly'], bandApproved=thresholds['bandApproved'], m4Accepted=False,
                plannedAttempts=5000, reportedAttempts=len(observed), technicalFailures=technical,
                playerWeight='1/4', meanWinrate=str(mean), spreadPercentagePoints=str(spread),
                thresholds=dict(breedDeviationPp=str(deviation), maxSpreadPp=str(spread_limit)),
                breeds=results, errors=['technical failures block positive conclusion'] if technical else [])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign', type=Path)
    args = parser.parse_args(argv)
    try:
        result = recount_breed_balance(load_json_strict(args.campaign))
    except (OSError, ValueError, TypeError, RecursionError, OverflowError) as error:
        result = dict(status='INCONCLUSIVE', exit_code=2, m4Accepted=False, errors=[str(error)])
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
