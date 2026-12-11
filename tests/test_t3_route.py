"""Synthetic inputs only; no account or capability snapshots in Git."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('t3_route', ROOT / 'tools/t3_route.py')
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.profile = json.loads((ROOT / 'docs/swarm/t3-routing.example.json').read_text())
        self.now = datetime(2026, 12, 11, tzinfo=timezone.utc)
        self.quota = {'checked_at': self.now.isoformat(), 'pools': {
            key: {'status': 'OK', 'remaining_credits': 10}
            for key in ('codex', 'pi_packet', 'qoder_cli', 'kiro_cli')}}
        self.quota['pools']['kiro_cli']['status'] = 'WARN'
        self.caps = {'inheritedProviderInstanceId': 'local-codex', 'providers': []}
        for c in self.profile['candidates'].values():
            providers = self.caps['providers']
            p = next((p for p in providers if p['providerInstanceId'] == c['providerInstanceId']), None)
            if p is None:
                p = {k: c[k] for k in ('providerInstanceId', 'driverKind')}
                p.update(canRunChildTask=True, canRunCrossProviderChildTask=True, models=[])
                providers.append(p)
            p['models'].append({'id': c['model'], 'options': [
                {'id': k, 'values': [v]} for k, v in c['options'].items()]})

    def select(self, task='standalone_runner', **kw):
        return route.select(self.profile, self.caps, self.quota, task,
                            now=self.now, **kw)

    def name(self, task='standalone_runner', **kw):
        return self.select(task, **kw)['candidate']

    def test_four_routes(self):
        for task, expected in [('standalone_runner', 'packet'),
                               ('bounded_public_code', 'packet'),
                               ('compact_review', 'kiro'), ('final_review', 'sol')]:
            with self.subTest(task=task):
                self.assertEqual(self.name(task, input_scope='sanitized',
                                           author_model='other'), expected)

    def test_private_default_and_explicit_qoder(self):
        self.assertEqual(self.name(), 'qoder-efficient')
        self.assertEqual(self.name(input_scope='public', prefer='qoder-fast'), 'qoder-fast')
        self.assertEqual(self.name(input_scope='public', codex_only=True), 'luna')

    def test_expiry_cannot_be_overridden(self):
        self.now = datetime(2026, 12, 16, tzinfo=timezone.utc)
        self.quota['checked_at'] = self.now.isoformat()
        self.assertEqual(self.name(input_scope='public', prefer='packet'), 'qoder-efficient')
        self.quota['pools']['qoder_cli']['free_until_utc'] = self.now.isoformat()
        self.assertEqual(self.name(), 'luna')

    def test_packet_warn_is_eligible_until_cutoff(self):
        self.now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
        self.quota['checked_at'] = self.now.isoformat()
        self.quota['pools']['pi_packet']['status'] = 'WARN'
        self.assertEqual(self.name(input_scope='sanitized'), 'packet')
        self.now = datetime(2026, 12, 16, tzinfo=timezone.utc)
        self.quota['checked_at'] = self.now.isoformat()
        self.assertEqual(self.name(input_scope='sanitized'), 'qoder-efficient')

    def test_malformed_candidate_preserves_fallback(self):
        self.profile['candidates']['qoder-efficient']['options'] = []
        self.assertEqual(self.name(), 'qoder-fast')
        del self.profile['candidates']['qoder-fast']
        self.assertEqual(self.name(), 'luna')

    def test_profile_cannot_widen_pool_rules(self):
        self.profile['candidates']['packet']['input_scopes'].append('private')
        self.assertEqual(self.name(prefer='packet'), 'qoder-efficient')
        self.profile['routes']['standalone_runner'].insert(0, 'kiro')
        self.assertEqual(self.name(prefer='kiro'), 'qoder-efficient')
        for cheap in ('luna', 'packet', 'qoder-efficient', 'kiro'):
            with self.subTest(candidate=cheap):
                self.profile['candidates'][cheap]['review_level'] = 'heavy'
                self.profile['routes']['final_review'].insert(0, cheap)
                self.assertEqual(self.name('final_review', prefer=cheap, input_scope='public',
                                           author_model='gpt-6.1-sol'), 'sol')

    def test_known_provider_cannot_use_another_pools_quota(self):
        for name, old_id, actual_id, pool, task, fallback in (
            ('packet', 'local-packet', 'pi_packet', 'pi_packet', 'standalone_runner', 'qoder-efficient'),
            ('qoder-efficient', 'local-qoder', 'acpRegistry_qoder_cli', 'qoder_cli', 'standalone_runner', 'luna'),
            ('kiro', 'local-kiro', 'acpRegistry_kiro_cli', 'kiro_cli', 'compact_review', 'review-sol'),
        ):
            with self.subTest(candidate=name):
                self.setUp()
                provider = next(p for p in self.caps['providers'] if p['providerInstanceId'] == old_id)
                provider['providerInstanceId'] = actual_id
                self.profile['candidates'][name].update(providerInstanceId=actual_id, pool='codex')
                self.quota['pools'][pool]['status'] = 'STOP'
                scope = 'private' if pool != 'pi_packet' else 'sanitized'
                self.assertEqual(self.name(task, prefer=name, input_scope=scope,
                                           author_model='other'), fallback)

    def test_qoder_uses_trial_date_from_live_quota(self):
        pool = self.quota['pools']['qoder_cli']
        pool['trial_end'] = '2026-12-10'
        self.assertEqual(self.name(prefer='qoder-efficient'), 'luna')
        pool['trial_end'] = '2026-12-15'
        self.assertEqual(self.name(), 'qoder-efficient')

    def test_null_capability_options_and_strict_values(self):
        packet = next(p for p in self.caps['providers'] if p['driverKind'] == 'pi')
        packet['models'][0]['options'] = None
        self.assertEqual(self.name(input_scope='public'), 'packet')
        self.quota['pools']['pi_packet']['free_until_utc'] = ''
        self.assertEqual(self.name(input_scope='public'), 'qoder-efficient')
        self.profile['candidates']['qoder-efficient']['input_scopes'] = 'public,sanitized,private'
        self.assertEqual(self.name(), 'qoder-fast')
        self.quota['pools']['kiro_cli']['remaining_credits'] = True
        self.assertEqual(self.name('compact_review', author_model='other'), 'review-sol')
        self.assertFalse(self.select('final_review', author_model='codex/gpt-6.2-sol ')['ok'])

    def test_quota_fallbacks(self):
        for status in ('STOP', 'UNKNOWN', 'WARN'):
            self.quota['pools']['qoder_cli']['status'] = status
            self.assertEqual(self.name(), 'luna')
        del self.quota['pools']['qoder_cli']
        self.assertEqual(self.name(), 'luna')

    def test_kiro_and_author_filter(self):
        self.assertEqual(self.name('compact_review', author_model='codex/gpt-6.1-sol'), 'kiro')
        for author in ('claude-sonnet-5-5', 'kiro/claude-sonnet-5.5'):
            self.assertEqual(self.name('compact_review', author_model=author), 'review-sol')
        del self.quota['pools']['kiro_cli']['remaining_credits']
        self.assertEqual(self.name('compact_review', author_model='other'), 'review-sol')
        self.quota['pools']['kiro_cli']['remaining_credits'] = 0
        self.assertEqual(self.name('compact_review', author_model='other'), 'review-sol')
        self.assertFalse(self.select('final_review', author_model='codex/gpt-6.2-sol')['ok'])
        self.assertFalse(self.select('compact_review')['ok'])
        self.assertFalse(self.select('compact_review', author_model='  ')['ok'])

    def test_missing_capability_permission_and_option(self):
        base = copy.deepcopy(self.caps)
        for field in ('provider', 'model', 'option', 'child', 'cross', 'driver'):
            with self.subTest(field=field):
                self.caps = copy.deepcopy(base)
                p = next(p for p in self.caps['providers'] if p['driverKind'] == 'codex')
                if field == 'provider': self.caps['providers'].remove(p)
                if field == 'model': p['models'] = []
                if field == 'option': p['models'][0]['options'] = []
                if field == 'child': p['canRunChildTask'] = False
                if field == 'cross':
                    self.caps['inheritedProviderInstanceId'] = 'external'
                    p['canRunCrossProviderChildTask'] = False
                if field == 'driver': p['driverKind'] = 'other'
                result = self.select(codex_only=True)
                self.assertFalse(result['ok'])
                self.assertTrue(result['skipped'])

    def test_stale_future_and_malformed_dates(self):
        for stamp in ('2026-12-10T00:00:00Z', '2026-12-12T00:00:00Z', '2026-12-11'):
            self.quota['checked_at'] = stamp
            self.assertEqual(self.name(input_scope='public'), 'luna')
        self.profile['candidates']['packet']['expires_at'] = '2026-12-16'
        self.quota['checked_at'] = self.now.isoformat()
        self.assertEqual(self.name(input_scope='public'), 'qoder-efficient')

    def test_invalid_preference_and_unsafe_options(self):
        self.assertFalse(self.select(prefer='sol')['ok'])
        for key, value in [('reasoningEffort', 'xhigh'), ('serviceTier', 'priority')]:
            self.profile['candidates']['luna']['options'][key] = value
            self.assertFalse(self.select(codex_only=True)['ok'])

    def test_missing_qoder_and_credit_values(self):
        self.caps['providers'] = [p for p in self.caps['providers']
                                  if p['providerInstanceId'] != 'local-qoder']
        self.assertEqual(self.name(), 'luna')
        self.setUp()
        for credits in (0, -1, 'NaN', 'Infinity', None):
            self.quota['pools']['qoder_cli']['remaining_credits'] = credits
            self.assertEqual(self.name(), 'luna')

    def test_qoder_boundary_and_kiro_status(self):
        self.now = datetime(2026, 12, 20, tzinfo=timezone.utc)
        self.quota['checked_at'] = self.now.isoformat()
        self.assertEqual(self.name(prefer='qoder-efficient'), 'luna')
        for status in ('STOP', 'UNKNOWN'):
            self.quota['pools']['kiro_cli']['status'] = status
            self.assertEqual(self.name('compact_review', author_model='other'), 'review-sol')

    def test_supported_option_value_and_cross_permission(self):
        self.profile['candidates']['qoder-efficient']['options']['mode'] = 'unsupported'
        self.assertEqual(self.name(), 'qoder-fast')
        self.assertEqual(self.name('final_review', author_model='gpt-6.1-sol'), 'sol')
        # External permission is sufficient even when local launch is disabled.
        qoder = next(p for p in self.caps['providers']
                     if p['providerInstanceId'] == 'local-qoder')
        qoder['canRunChildTask'] = False
        self.assertEqual(self.name(), 'qoder-fast')

    def test_cli_smoke_and_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name, value in [('profile', self.profile), ('capabilities', self.caps), ('quota', self.quota)]:
                path = Path(tmp) / (name + '.json')
                path.write_text(json.dumps(value))
                paths.extend(['--' + name, str(path)])
            cmd = [sys.executable, str(ROOT / 'tools/t3_route.py'), *paths,
                   '--task', 'standalone_runner', '--now', self.now.isoformat()]
            run = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)['candidate'], 'qoder-efficient')
            run = subprocess.run(cmd + ['--prefer', 'missing'], capture_output=True, text=True)
            self.assertEqual(run.returncode, 2)
            self.assertFalse(json.loads(run.stdout)['ok'])


if __name__ == '__main__':
    unittest.main()
