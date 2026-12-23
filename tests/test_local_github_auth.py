import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import github_reader

spec = importlib.util.spec_from_file_location('local_auth_whoami', ROOT / 'tools/whoami.py')
whoami = importlib.util.module_from_spec(spec)
spec.loader.exec_module(whoami)


def result(code, out='', err=''):
    return subprocess.CompletedProcess([], code, out, err)


class LocalAuth(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_existing_auth_skips_credentials(self):
        for token in ('GH_TOKEN', 'GITHUB_TOKEN'):
            with self.subTest(token=token), mock.patch.dict(os.environ, {token: 'existing'}), \
                    mock.patch.object(github_reader.subprocess, 'run', return_value=result(1, err='HTTP 401')) as run:
                github_reader.run_gh(['api', 'user'])
                self.assertEqual(run.call_count, 1)
        with mock.patch.object(github_reader.subprocess, 'run', return_value=result(0, 'ok')) as run:
            self.assertEqual(github_reader.run_gh(['api', 'user']), (0, 'ok', ''))
            self.assertEqual(run.call_count, 1)

    def test_fallback_and_redaction(self):
        with mock.patch.object(github_reader.subprocess, 'run', side_effect=[
                result(1, err='gh auth login'), result(0, 'username=x\npassword=secret\n'),
                result(1, 'secret stdout', 'secret stderr')]) as run:
            self.assertEqual(github_reader.run_gh(['api', 'user']),
                             (1, '[REDACTED] stdout', '[REDACTED] stderr'))
            args, kw = run.call_args_list[1]
            self.assertEqual(args[0], ['git', 'credential', 'fill'])
            self.assertEqual(kw['input'], 'protocol=https\nhost=github.com\n\n')
            self.assertEqual((kw['env']['GIT_TERMINAL_PROMPT'], kw['env']['GCM_INTERACTIVE'],
                              kw['env']['GIT_ASKPASS'], kw['env']['SSH_ASKPASS']), ('0', 'never', '', ''))
            self.assertEqual(run.call_args_list[2].kwargs['env']['GH_TOKEN'], 'secret')
            self.assertNotIn('GH_TOKEN', os.environ)

    def test_non_auth_and_failed_credential(self):
        with mock.patch.object(github_reader.subprocess, 'run', return_value=result(1, err='HTTP 404')) as run:
            self.assertEqual(github_reader.run_gh(['api', 'user']), (1, '', 'HTTP 404'))
            self.assertEqual(run.call_count, 1)
        for credential in (result(1), result(0, 'username=x\n'), OSError(), subprocess.TimeoutExpired('git', 10)):
            with self.subTest(credential=type(credential).__name__), mock.patch.object(
                    github_reader.subprocess, 'run', side_effect=[result(1, err='gh auth login'), credential]):
                self.assertEqual(github_reader.run_gh(['api', 'user']), (1, '', 'gh auth login'))

    def test_auth_markers(self):
        for marker in ('gh auth login', 'not logged into any GitHub hosts', 'To get started with GitHub CLI'):
            self.assertTrue(github_reader.is_gh_auth_error(marker))
        for marker in ('authentication required', 'Bad credentials', 'HTTP 401', 'requires authentication'):
            self.assertFalse(github_reader.is_gh_auth_error(marker))

    def test_revoked_credentials_do_not_fallback(self):
        for error in ('HTTP 401', 'Bad credentials'):
            with self.subTest(error=error), mock.patch.object(
                    github_reader.subprocess, 'run', return_value=result(1, err=error)) as run:
                self.assertEqual(github_reader.run_gh(['api', 'user']), (1, '', error))
                self.assertEqual(run.call_count, 1)

    def test_exit_code_four_falls_back(self):
        with mock.patch.object(github_reader.subprocess, 'run', side_effect=[
                result(4), result(0, 'password=secret\n'), result(0, 'ok')]) as run:
            self.assertEqual(github_reader.run_gh(['api', 'user']), (0, 'ok', ''))
            self.assertEqual(run.call_count, 3)

    def test_whoami_fallback_and_failure(self):
        def responses(success):
            return [result(1, err='gh auth login'), result(0, 'password=secret\n' if success else '')] + (
                [result(0, 'cl4uneck\n')] if success else [])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'tools').mkdir()
            (root / 'tools/team_config.json').write_text(json.dumps({'participants': {'cl4uneck': 'C'}}), encoding='utf-8')
            with mock.patch.object(github_reader.subprocess, 'run', side_effect=responses(True)):
                self.assertEqual(whoami.gh_login(), 'cl4uneck')
            with mock.patch.object(github_reader.subprocess, 'run', side_effect=responses(True)):
                code, data = whoami.resolve(root, None, 'google', {}, root / 'missing')
                self.assertEqual((code, data['handle'], data['letter']), (0, 'cl4uneck', 'C'))
            with mock.patch.object(github_reader.subprocess, 'run', side_effect=responses(False)):
                code, data = whoami.resolve(root, None, 'google', {}, root / 'missing')
                self.assertEqual(code, 2)
                self.assertIn('Git Credential Manager', data['warnings'][0])


if __name__ == '__main__':
    unittest.main()
