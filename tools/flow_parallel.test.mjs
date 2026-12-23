// Flow accepts a node:test entry point. The Python runner owns discovery and execution.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));

test('parallel-tests', () => {
  assert(!process.env.FLOW_PARALLEL_RUNNING, 'Recursive full gate');
  assert(lstatSync(join(root, 'tools/parallel_test_runner.py')).isFile(), 'Missing runner');
  const tests = join(root, 'tests');
  assert(lstatSync(tests).isDirectory(), 'Missing tests directory');
  const expected = readdirSync(tests, { withFileTypes: true }).flatMap(entry => {
    if (entry.isDirectory() && existsSync(join(tests, entry.name, '__init__.py'))) return [entry.name + '/'];
    return entry.isFile() && /^test\w*\.py$/.test(entry.name) ? [entry.name.slice(0, -3)] : [];
  }).sort();
  assert(expected.includes('test_flow_retirement'), 'Incomplete test checkout');

  const env = { FLOW_PARALLEL_RUNNING: '1', DOTNET_CLI_TELEMETRY_OPTOUT: '1', PYTHONDONTWRITEBYTECODE: '1' };
  for (const key of ['PATH', 'HOME', 'USERPROFILE', 'SystemRoot', 'TEMP', 'TMP', 'TMPDIR', 'LANG',
    'DOTNET_ROOT', 'DOTNET_CLI_HOME', 'NUGET_PACKAGES', 'DEV_ANALYTICS_LOCAL_DIR']) {
    if (process.env[key]) env[key] = process.env[key];
  }
  const result = spawnSync('python3', [
    'tools/parallel_test_runner.py', '--full-gate', '--tests-dir', 'tests', '--workers', '4',
  ], { cwd: root, env, shell: false, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'],
    timeout: 1_740_000, killSignal: 'SIGKILL', maxBuffer: 8 * 1024 * 1024 });
  assert(!result.error && !result.signal && result.status === 0, 'Full gate failed or timed out');
  let report;
  try {
    report = JSON.parse(result.stdout);
  } catch {
    assert.fail('Invalid full-gate report');
  }
  assert(report?.parallel === true && report.fail_fast_disabled === true);
  assert(report.suites_total === expected.length && report.suites_passed === expected.length);
  assert(report.suites_failed === 0 && Array.isArray(report.failed_suites) && !report.failed_suites.length);
  assert(Array.isArray(report.results) && report.results.length === expected.length);
  assert(report.results.every(row => row?.passed === true && row.returncode === 0));
  assert.deepEqual(report.results.map(row => row.name).sort(), expected, 'Partial suite coverage');
});
