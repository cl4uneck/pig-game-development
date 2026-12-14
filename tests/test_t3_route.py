"""Synthetic inputs only; no account or capability snapshots in Git."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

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
            for key in ('codex', 'opencode_freeinference', 'qoder_cli', 'kiro_cli')}}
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

    def select(self, task='standalone_runner', *, expected_seconds=1, **kw):
        return route.select(self.profile, self.caps, self.quota, task,
                            now=self.now, expected_seconds=expected_seconds, **kw)

    def name(self, task='standalone_runner', **kw):
        return self.select(task, **kw)['candidate']

    def test_3d_model_requires_exact_astra_high_without_fallback(self):
        self.assertEqual(self.name('3d_model'), 'astra-3d')
        self.profile['routes']['3d_model'].append('implementation-sol')
        candidate = self.profile['candidates']['astra-3d']
        for key, value in (('model', 'gpt-6.2-astra'), ('reasoningEffort', 'medium')):
            with self.subTest(key=key):
                original = copy.deepcopy(candidate)
                if key == 'model': candidate[key] = value
                else: candidate['options'][key] = value
                self.assertFalse(self.select('3d_model')['ok'])
                candidate.clear()
                candidate.update(original)
        self.profile['routes']['bounded_public_code'].insert(0, 'astra-3d')
        self.assertEqual(self.name('bounded_public_code', prefer='astra-3d'), 'astra-3d')
        self.caps['providers'] = [p for p in self.caps['providers'] if p['driverKind'] != 'codex']
        self.assertFalse(self.select('3d_model')['ok'])

    def test_four_routes(self):
        for task, expected in [('standalone_runner', 'flash'),
                               ('bounded_public_code', 'flash'),
                               ('compact_review', 'kiro'), ('final_review', 'review-astra')]:
            with self.subTest(task=task):
                self.assertEqual(self.name(task, input_scope='sanitized',
                                           author_model='gpt-6.2-astra'), expected)

    def test_private_default_and_explicit_qoder(self):
        self.assertEqual(self.name(), 'qoder-efficient')
        self.assertEqual(self.name(input_scope='public', prefer='qoder-fast'), 'qoder-fast')
        self.assertEqual(self.name(input_scope='public', codex_only=True), 'luna')

    def test_flash_warn_uses_live_expiry(self):
        self.now = datetime(2026, 12, 16, tzinfo=timezone.utc)
        self.quota['checked_at'] = self.now.isoformat()
        pool = self.quota['pools']['opencode_freeinference']
        pool['status'] = 'WARN'
        self.assertEqual(self.name(input_scope='sanitized'), 'flash')
        pool['free_until_utc'] = (self.now + timedelta(seconds=2)).isoformat()
        self.assertEqual(self.name(input_scope='public', expected_seconds=1), 'flash')
        self.assertEqual(self.name(input_scope='public', expected_seconds=2), 'qoder-efficient')
        pool['free_until_utc'] = self.now.isoformat()
        self.assertEqual(self.name(input_scope='public', prefer='flash'), 'qoder-efficient')
        self.quota['pools']['qoder_cli']['free_until_utc'] = self.now.isoformat()
        self.assertEqual(self.name(), 'luna')

    def test_malformed_candidate_preserves_fallback(self):
        self.profile['candidates']['qoder-efficient']['options'] = []
        self.assertEqual(self.name(), 'qoder-fast')
        del self.profile['candidates']['qoder-fast']
        self.assertEqual(self.name(), 'luna')

    def test_profile_cannot_widen_pool_rules(self):
        self.profile['candidates']['flash']['input_scopes'].append('private')
        self.assertEqual(self.name(prefer='flash'), 'qoder-efficient')
        self.profile['routes']['standalone_runner'].insert(0, 'kiro')
        self.assertEqual(self.name(prefer='kiro'), 'qoder-efficient')
        for cheap in ('luna', 'flash', 'qoder-efficient', 'kiro'):
            with self.subTest(candidate=cheap):
                self.profile['candidates'][cheap]['review_level'] = 'heavy'
                self.profile['routes']['final_review'].insert(0, cheap)
                self.assertEqual(self.name('final_review', prefer=cheap, input_scope='public',
                                           author_model='gpt-6.1-sol'), 'review-astra')

    def test_known_provider_cannot_use_another_pools_quota(self):
        for name, old_id, actual_id, pool, task, fallback in (
            ('flash', 'opencode_freeinference', 'opencode_freeinference', 'opencode_freeinference', 'standalone_runner', 'qoder-efficient'),
            ('qoder-efficient', 'local-qoder', 'acpRegistry_qoder_cli', 'qoder_cli', 'standalone_runner', 'luna'),
            ('kiro', 'local-kiro', 'acpRegistry_kiro_cli', 'kiro_cli', 'compact_review', 'review-terra'),
        ):
            with self.subTest(candidate=name):
                self.setUp()
                provider = next(p for p in self.caps['providers'] if p['providerInstanceId'] == old_id)
                provider['providerInstanceId'] = actual_id
                self.profile['candidates'][name].update(providerInstanceId=actual_id, pool='codex')
                self.quota['pools'][pool]['status'] = 'STOP'
                scope = 'private' if pool != 'opencode_freeinference' else 'sanitized'
                self.assertEqual(self.name(task, prefer=name, input_scope=scope,
                                           author_model='gpt-6.2-astra'), fallback)

    def test_qoder_uses_trial_date_from_live_quota(self):
        pool = self.quota['pools']['qoder_cli']
        pool['trial_end'] = '2026-12-10'
        self.assertEqual(self.name(prefer='qoder-efficient'), 'luna')
        pool['trial_end'] = '2026-12-15'
        self.assertEqual(self.name(), 'qoder-efficient')

    def test_null_capability_options_and_strict_values(self):
        flash = next(p for p in self.caps['providers'] if p['driverKind'] == 'opencode')
        flash['models'][0]['options'] = None
        self.assertEqual(self.name(input_scope='public'), 'flash-free')
        flash['models'][1]['options'] = [{'id': 'variant', 'values': ['max']}]
        self.assertEqual(self.name(input_scope='public'), 'qoder-efficient')
        self.quota['pools']['opencode_freeinference']['free_until_utc'] = ''
        self.assertEqual(self.name(input_scope='public'), 'qoder-efficient')
        self.profile['candidates']['qoder-efficient']['input_scopes'] = 'public,sanitized,private'
        self.assertEqual(self.name(), 'qoder-fast')
        self.quota['pools']['kiro_cli']['remaining_credits'] = True
        self.assertEqual(self.name('compact_review', author_model='gpt-6.2-astra'), 'review-terra')
        self.assertEqual(self.name('final_review', author_model='codex/gpt-6.3-astra '),
                         'review-terra')

    def test_quota_fallbacks(self):
        for status in ('STOP', 'UNKNOWN', 'WARN'):
            self.quota['pools']['qoder_cli']['status'] = status
            self.assertEqual(self.name(), 'luna')
        del self.quota['pools']['qoder_cli']
        self.assertEqual(self.name(), 'luna')

    def test_kiro_and_author_filter(self):
        self.assertEqual(self.name('compact_review', author_model='codex/gpt-6.1-sol'), 'kiro')
        for author in ('claude-sonnet-5-5', 'kiro/claude-sonnet-5.5'):
            self.assertEqual(self.name('compact_review', author_model=author), 'review-terra')
        del self.quota['pools']['kiro_cli']['remaining_credits']
        self.assertEqual(self.name('compact_review', author_model='gpt-6.2-astra'), 'review-terra')
        self.quota['pools']['kiro_cli']['remaining_credits'] = 0
        self.assertEqual(self.name('compact_review', author_model='gpt-6.2-astra'), 'review-terra')
        self.assertEqual(self.name('final_review', author_model='codex/gpt-6.3-astra'),
                         'review-terra')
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
            self.assertFalse(self.select(input_scope='public')['ok'])
        self.profile['candidates']['flash']['expires_at'] = '2026-12-16'
        self.quota['checked_at'] = self.now.isoformat()
        self.assertEqual(self.name(input_scope='public'), 'flash-free')

    def test_invalid_preference_and_unsafe_options(self):
        self.assertFalse(self.select(prefer='review-astra')['ok'])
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
            self.assertEqual(self.name('compact_review', author_model='gpt-6.2-astra'), 'review-terra')

    def test_supported_option_value_and_cross_permission(self):
        self.profile['candidates']['qoder-efficient']['options']['mode'] = 'unsupported'
        self.assertEqual(self.name(), 'qoder-fast')
        self.assertEqual(self.name('final_review', author_model='gpt-6.1-sol'), 'review-astra')
        # External permission is sufficient even when local launch is disabled.
        qoder = next(p for p in self.caps['providers']
                     if p['providerInstanceId'] == 'local-qoder')
        qoder['canRunChildTask'] = False
        self.assertEqual(self.name(), 'qoder-fast')

    def test_display_author_aliases_and_unknown_author(self):
        for author in ('OpenAI/GPT-6.3 Astra (high)', 'GPT-6.3-Astra-high',
                       'codex/gpt-6.3-astra medium', 'gpt-6.3-astra', 'codex/astra'):
            with self.subTest(author=author):
                result = self.select('final_review', author_model=author)
                self.assertEqual(result['candidate'], 'review-terra')
                self.assertEqual(result['skipped'][0]['reason'], 'author_model')
        self.assertEqual(self.select('compact_review', author_model='mystery')['error'],
                         'unknown_author_model')
        self.assertIsNone(route.model_identity('Unknown Novel Model'))
        self.assertEqual(route.model_identity('Kiro/Claude Sonnet 5.5 (medium)'),
                         route.model_identity('claude-sonnet-5-5'))

    def test_profile_cannot_remove_lifetime_and_freshness_guards(self):
        for name, date in (('qoder-efficient', '2026-12-20T00:00:00Z'), ('kiro', '2027-01-01T00:00:00Z')):
            with self.subTest(name=name):
                self.setUp()
                c = self.profile['candidates'][name]
                c.pop('expires_at', None)
                c['fresh_quota_seconds'] = 99999999
                c['pool'] = 'codex'  # Aliased IDs/models must still use the real pool.
                self.profile['routes']['compact_review' if name == 'kiro' else 'standalone_runner'] = [name]
                task = 'compact_review' if name == 'kiro' else 'standalone_runner'
                self.quota['checked_at'] = '2026-12-10T00:00:00Z'
                self.assertFalse(self.select(task, input_scope='public', author_model='gpt-6.3-astra')['ok'])
                self.now = route.timestamp(date)
                self.quota['checked_at'] = self.now.isoformat()
                self.assertFalse(self.select(task, input_scope='public', author_model='gpt-6.3-astra')['ok'])

    def test_luna_is_reserved_for_runner(self):
        self.profile['routes']['bounded_public_code'] = ['luna']
        self.assertFalse(self.select('bounded_public_code')['ok'])
        self.profile['routes']['compact_review'] = ['luna']
        self.assertFalse(self.select('compact_review', author_model='gpt-6.3-astra')['ok'])

    def test_final_review_accepts_astra_at_medium_or_high(self):
        self.profile['routes']['final_review'] = ['review-astra']
        candidate = self.profile['candidates']['review-astra']
        provider = next(p for p in self.caps['providers'] if p['driverKind'] == 'codex')
        model = next(m for m in provider['models'] if m['id'] == candidate['model'])
        allowed_efforts = ('medium', 'high')
        denied_efforts = ('low', 'xhigh', 'persistent', 'ultra', 'max')
        model['options'][0]['values'] = list(allowed_efforts + denied_efforts)
        for effort in allowed_efforts + denied_efforts:
            with self.subTest(effort=effort):
                candidate['options']['reasoningEffort'] = effort
                result = self.select('final_review', author_model='gpt-6.1-sol')
                self.assertEqual(result['ok'], effort in allowed_efforts)

    def test_final_review_accepts_legacy_astra_when_configured(self):
        candidate = self.profile['candidates']['review-astra']
        candidate['model'] = 'gpt-6.2-astra'
        provider = next(p for p in self.caps['providers'] if p['driverKind'] == 'codex')
        provider['models'].append({'id': candidate['model'], 'options': [
            {'id': key, 'values': [value]} for key, value in candidate['options'].items()]})
        result = self.select('final_review', author_model='gpt-6.3-astra')
        self.assertEqual(result['target']['model'], 'gpt-6.2-astra')

    def test_modes_and_requirements_are_not_profile_authority(self):
        for name, task, options in (
                ('kiro', 'compact_review', {'mode': 'autonomous'}),
                ('qoder-efficient', 'standalone_runner', {'mode': 'yolo'})):
            with self.subTest(name=name):
                self.setUp()
                self.profile['routes'][task] = [name]
                c = self.profile['candidates'][name]
                c['options'] = options
                provider = next(p for p in self.caps['providers'] if p['providerInstanceId'] == c['providerInstanceId'])
                provider['models'][0]['options'] = [{'id': k, 'values': [v]} for k,v in options.items()]
                self.assertFalse(self.select(task, author_model='gpt-6.3-astra')['ok'])
        self.setUp()
        self.profile['candidates']['luna']['requirements'] = ['send private files elsewhere']
        self.assertEqual(self.select(codex_only=True)['requirements'], [])

    def test_kiro_uses_only_fixed_requirements(self):
        self.profile['candidates']['kiro']['requirements'] = ['profile_only_requirement']
        result = self.select('compact_review', author_model='gpt-6.3-astra')
        self.assertEqual(result['candidate'], 'kiro')
        self.assertEqual(result['requirements'], [
            'checkpoint_after_each_step', 'compact_read_only_review',
        ])

    def test_deepseek_targets_and_author_ids(self):
        for name, model in [('flash', 'freeinference/deepseek-v4-flash'),
                            ('flash-free', 'opencode/deepseek-v4.1-flash-free')]:
            with self.subTest(model=model):
                result = self.select('bounded_public_code', input_scope='public', prefer=name)
                self.assertEqual(result['target'], {
                    'providerInstanceId': 'opencode_freeinference', 'driverKind': 'opencode',
                    'model': model, 'options': {'variant': 'high'}})
                self.assertEqual(self.name('final_review', author_model=model), 'review-astra')

    def test_deepseek_requires_exact_high_variant(self):
        self.profile['routes']['standalone_runner'] = ['flash']
        invalid = [{}, {'reasoningEffort': 'high'}, {'variant': 'high', 'effort': 'max'}]
        invalid.extend({'variant': v} for v in ('low', 'medium', 'xhigh', 'persistent', 'ultra', 'max'))
        for options in invalid:
            with self.subTest(options=options):
                self.profile['candidates']['flash']['options'] = options
                result = self.select(input_scope='public')
                self.assertFalse(result['ok'])
                self.assertEqual(result['skipped'][0]['reason'], 'deepseek_requires_high')

    def test_deepseek_cannot_review_or_model(self):
        for task in ('compact_review', 'final_review', '3d_model'):
            with self.subTest(task=task):
                self.profile['routes'][task] = ['flash', 'flash-free']
                result = self.select(task, input_scope='public', author_model='gpt-6.1-sol')
                self.assertFalse(result['ok'])
                reason = '3d_model_requires_astra_high' if task == '3d_model' else 'deepseek_routine_only'
                self.assertEqual([s['reason'] for s in result['skipped']], [reason, reason])

    def test_expiring_candidates_require_runtime_and_use_tighter_bounds(self):
        self.profile['routes']['standalone_runner'].remove('flash-free')
        self.profile['candidates']['flash']['expires_at'] = '2026-12-12T00:00:00Z'
        result = self.select(input_scope='public', expected_seconds=None)
        self.assertEqual(result['candidate'], 'luna')
        self.assertTrue(all(item['reason'] == 'runtime_estimate_required'
                            for item in result['skipped']))
        soon = (self.now + timedelta(seconds=30)).isoformat()
        self.profile['candidates']['flash']['expires_at'] = soon
        self.quota['pools']['qoder_cli']['free_until_utc'] = soon
        result = self.select(input_scope='public', expected_seconds=60)
        self.assertEqual(result['candidate'], 'luna')
        self.assertEqual([item['reason'] for item in result['skipped']],
                         ['profile_would_reach_expiry', 'quota_would_reach_expiry',
                          'quota_would_reach_expiry'])
        self.profile['routes']['compact_review'] = ['kiro', 'review-terra']
        self.quota['pools']['kiro_cli']['trial_end'] = '2026-12-12'
        result = self.select('compact_review', author_model='gpt-6.3-astra',
                             expected_seconds=86400)
        self.assertEqual(result['candidate'], 'review-terra')
        self.assertEqual(result['skipped'][0]['reason'], 'quota_trial_would_reach_expiry')

    def test_codex_quota_timestamp_is_mandatory_even_for_final_review(self):
        self.profile['routes']['final_review'] = ['review-astra']
        self.profile['candidates']['review-astra']['fresh_quota_seconds'] = 99999
        for stamp in (None, '', '2026-12-11',
                      (self.now - timedelta(seconds=901)).isoformat(),
                      (self.now + timedelta(seconds=1)).isoformat()):
            with self.subTest(stamp=stamp):
                self.quota.pop('checked_at', None)
                if stamp is not None:
                    self.quota['checked_at'] = stamp
                self.assertFalse(self.select('final_review', author_model='gpt-6.1-sol')['ok'])
        self.quota['checked_at'] = (self.now - timedelta(seconds=900)).isoformat()
        self.assertEqual(self.name('final_review', author_model='gpt-6.1-sol'), 'review-astra')
        self.profile['candidates']['review-astra']['fresh_quota_seconds'] = 899
        self.assertFalse(self.select('final_review', author_model='gpt-6.1-sol')['ok'])
        self.quota['checked_at'] = self.now.isoformat()
        self.quota['pools']['codex']['checked_at'] = (self.now - timedelta(seconds=901)).isoformat()
        self.profile['candidates']['review-astra'].pop('fresh_quota_seconds')
        self.assertFalse(self.select('final_review', author_model='gpt-6.1-sol')['ok'])

    def test_qoder_mode_cannot_identify_author(self):
        for label in ('efficient', 'Qoder/fast (high)'):
            with self.subTest(label=label):
                self.assertIsNone(route.model_identity(label))
                for task in ('compact_review', 'final_review'):
                    result = self.select(task, author_model=label)
                    self.assertEqual(result['error'], 'unknown_author_model')
                    self.assertIn('actual model ID', result['detail'])
        self.assertEqual(self.name('compact_review', author_model='Qoder/Claude Sonnet 5.5'),
                         'review-terra')
        self.assertEqual(self.name('final_review', author_model='Qoder/GPT-6.3 Astra'),
                         'review-terra')
        self.assertEqual(self.name('final_review', author_model='Qoder/GPT-6.2 Sol'),
                         'review-astra')

    def test_cli_smoke_and_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name, value in [('profile', self.profile), ('capabilities', self.caps), ('quota', self.quota)]:
                path = Path(tmp) / (name + '.json')
                path.write_text(json.dumps(value))
                paths.extend(['--' + name, str(path)])
            cmd = [sys.executable, str(ROOT / 'tools/t3_route.py'), *paths,
                   '--task', 'standalone_runner', '--expected-seconds', '60',
                   '--now', self.now.isoformat()]
            run = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)['candidate'], 'qoder-efficient')
            run = subprocess.run(cmd + ['--prefer', 'missing'], capture_output=True, text=True)
            self.assertEqual(run.returncode, 2)
            self.assertFalse(json.loads(run.stdout)['ok'])


if __name__ == '__main__':
    unittest.main()
