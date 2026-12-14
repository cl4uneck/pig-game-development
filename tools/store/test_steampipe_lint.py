"""Synthetic offline SteamPipe fixtures; never use real account data."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import steampipe_lint as lint

APP = '''"AppBuild"
{
 "AppID" "<PLACEHOLDER_APP_ID>"
 "Desc" "Synthetic template"
 "ContentRoot" "./build_output/"
 "BuildOutput" "./steampipe_logs/"
 "SetLive" "internal-rc"
 "Depots" { "<PLACEHOLDER_DEPOT_WIN64>" "depot_build_win64_template.vdf" }
}
'''
DEPOT = '''"DepotBuildConfig" {
 "DepotID" "<PLACEHOLDER_DEPOT_WIN64>"
 "FileMapping" { "LocalPath" "*" "DepotPath" "." "Recursive" "1" }
}'''
CARD = {
    "AppID": "<PLACEHOLDER_APP_ID>", "buildId": "BUILD_PLACEHOLDER_0042",
    "source_sha": "0" * 40, "tag": "v0.0.0-rc1", "gameVersion": "0.0.0",
    "contentVersion": "1", "protocolVersion": "1", "closed_branch": "internal-rc",
    "public_branch": "default", "rollback_version": "v0.0.0-prev",
    "rollback_build_id": "BUILD_PLACEHOLDER_0041", "save_compat_notes": "Совместимо 🐷",
    "closed_branch_run": {"branch": "internal-rc", "buildId": "BUILD_PLACEHOLDER_0042",
                          "source_sha": "0" * 40, "status": "PASS",
                          "url": "https://example.invalid/runs/42"},
}


class SteamPipeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.card = copy.deepcopy(CARD)
        self.write()

    def write(self, app=APP, depot=DEPOT):
        (self.root / "app.vdf").write_text(app, encoding="utf-8")
        (self.root / "depot_build_win64_template.vdf").write_text(depot, encoding="utf-8")
        (self.root / "release.json").write_text(json.dumps(self.card, ensure_ascii=False), encoding="utf-8")

    def report(self):
        return lint.lint_package(self.root, "release.json")

    def codes(self):
        return {f["code"] for f in self.report()["findings"]}

    def cli(self, *args, cp1251=False):
        return subprocess.run([sys.executable, "-B", str(HERE / "steampipe_lint.py"),
                               str(self.root), *args], capture_output=True,
                              env={**os.environ, "PYTHONIOENCODING": "cp1251" if cp1251 else "utf-8"})

    def test_case1_pass_and_deterministic(self):
        self.assertEqual(self.report(), {"verdict": "PASS", "findings": []})
        self.assertEqual(self.cli("release.json").stdout, self.cli("release.json").stdout)

    def test_case2_config_never_read(self):
        p = self.root / "nested" / "CONFIG.VDF"
        p.parent.mkdir()
        p.write_bytes(b"\xff\xfe")  # Invalid UTF-8 would ERROR if read.
        report = self.report()
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn({"file": "nested/CONFIG.VDF", "line": 1, "code": "forbidden_config"}, report["findings"])

    def test_case2_password_and_marker_locations_without_values(self):
        self.write(app=APP.replace(' "Desc"', ' "Password" "do-not-echo-me"\n "Desc"') +
                   '// SYNTHETIC_DUMMY_NOT_A_SECRET\n')
        report = self.report()
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("secret", self.codes())
        self.assertNotIn("do-not-echo-me", json.dumps(report))
        self.assertTrue(all(f["line"] > 0 for f in report["findings"]))

    def test_case3_public_requires_matching_successful_run(self):
        for change in (None, {"buildId": "OTHER"}, {"source_sha": "1" * 40},
                       {"branch": "public"}, {"status": "FAIL"}, {"url": ""}):
            with self.subTest(change=change):
                self.card = copy.deepcopy(CARD)
                if change is None:
                    del self.card["closed_branch_run"]
                else:
                    self.card["closed_branch_run"].update(change)
                self.write(app=APP.replace('"internal-rc"', '"public"'))
                self.assertIn("closed_run", self.codes())

    def test_public_with_matching_run_passes(self):
        self.write(app=APP.replace('"internal-rc"', '"default"'))
        self.assertEqual(self.report()["verdict"], "PASS")

    def test_case4_and_all_required_fields(self):
        for field in CARD:
            if field == "closed_branch_run":
                continue
            for value in (None, "", "  ", False, []):
                with self.subTest(field=field, value=value):
                    self.card = copy.deepcopy(CARD)
                    if value is None:
                        del self.card[field]
                    else:
                        self.card[field] = value
                    self.write()
                    self.assertEqual(self.report()["verdict"], "FAIL")

    def test_real_ids_and_unsafe_paths(self):
        for old, new in (('<PLACEHOLDER_APP_ID>', '480'),
                         ('<PLACEHOLDER_DEPOT_WIN64>', '481'),
                         ('./build_output/', '/Users/operator/build/'),
                         ('./build_output/', 'C:\\\\operator\\\\build'),
                         ('./build_output/', '../outside/'),
                         ('./steampipe_logs/', '~/logs/'),
                         ('./build_output/', '%HOME%/build/')):
            with self.subTest(new=new):
                self.write(app=APP.replace(old, new))
                self.assertEqual(self.report()["verdict"], "FAIL")

    def test_missing_and_mismatched_depot(self):
        (self.root / "depot_build_win64_template.vdf").unlink()
        self.assertIn("depot_reference", self.codes())
        self.write(depot=DEPOT.replace('WIN64', 'OTHER'))
        self.assertIn("depot_reference", self.codes())

    def test_secret_keys_tokens_comments_and_escaped_json(self):
        for value in ("ghp_" + "x" * 36, "github_pat_" + "x" * 40,
                      "-----BEGIN " + "PRIVATE KEY-----", "/home/operator/config.vdf"):
            with self.subTest(value=value):
                self.write(app=APP + '// ' + value)
                self.assertIn("secret", self.codes())
                self.assertNotIn(value, json.dumps(self.report()))
        for key in ("Password", "steam_guard", "access_token", "secret", "api-key"):
            self.card = copy.deepcopy(CARD)
            self.card[key] = "do-not-echo"
            self.write()
            self.assertIn("secret", self.codes())
        self.card = copy.deepcopy(CARD)
        self.card["notes"] = "ghp_" + "x" * 36
        self.write()
        p = self.root / "release.json"
        p.write_text(p.read_text().replace('ghp_', '\\u0067hp_'), encoding="utf-8")
        self.assertIn("secret", self.codes())

    def test_escaped_json_secret_has_exact_line_and_is_redacted(self):
        p = self.root / "release.json"
        raw = json.dumps(CARD, indent=2)
        raw = raw[:-1] + ',\n "Password": "do-not-echo"\n}'
        raw = raw.replace('Password', r'\u0050assword')
        p.write_text(raw, encoding="utf-8")
        findings = self.report()["findings"]
        self.assertIn({"file": "release.json", "line": len(raw.splitlines()) - 1,
                       "code": "secret"}, findings)
        self.assertNotIn("do-not-echo", json.dumps(findings))

    def test_strict_vdf_syntax_and_duplicates(self):
        for app in (APP + 'garbage', APP[:-2], APP + '}',
                    APP.replace('"Desc"', '"APPID" "480" "Desc"'),
                    APP.replace('"AppID"', 'AppID'), APP + '/* unclosed',
                    APP.replace('Synthetic template', 'bad\\q')):
            with self.subTest(app=app):
                self.write(app=app)
                self.assertEqual(self.report()["verdict"], "ERROR")

    def test_wrong_vdf_types_are_fail_not_crash(self):
        for app in (APP.replace('"<PLACEHOLDER_APP_ID>"', '{}'),
                    APP.replace('"./build_output/"', '{}'),
                    APP.replace('"internal-rc"', '{}')):
            self.write(app=app)
            self.assertEqual(self.report()["verdict"], "FAIL")
        self.write(depot=DEPOT.replace('"<PLACEHOLDER_DEPOT_WIN64>"', '{}'))
        self.assertEqual(self.report()["verdict"], "FAIL")
        self.write(depot=DEPOT.replace('"LocalPath" "*"', '"LocalPath" {}'))
        self.assertEqual(self.report()["verdict"], "FAIL")

    def test_strict_json(self):
        for raw in ('{"buildId":"x","buildId":"y"}', '{"x":NaN}', '[]', '{} {}',
                    '{"x":{"y":1,"y":2}}'):
            with self.subTest(raw=raw):
                (self.root / "release.json").write_text(raw)
                self.assertEqual(self.report()["verdict"], "ERROR")

    def test_comments_supported_but_no_hidden_tokens(self):
        self.write(app='// comment\n' + APP + '/* comment */')
        self.assertEqual(self.report()["verdict"], "PASS")

    def test_no_templates_or_no_app_is_not_pass(self):
        (self.root / "app.vdf").unlink()
        self.assertIn("app_template", self.codes())
        (self.root / "depot_build_win64_template.vdf").unlink()
        self.assertIn("app_template", self.codes())

    def test_symlinks_and_outside_card_rejected(self):
        (self.root / "linked").symlink_to(self.root, target_is_directory=True)
        self.assertEqual(self.report()["verdict"], "ERROR")
        self.assertEqual(lint.lint_package(self.root, "../release.json")["verdict"], "ERROR")

    def test_cli_red_green_error_cp1251(self):
        self.card["rollback_version"] = ""
        self.write()
        red = self.cli("release.json")
        self.assertEqual(red.returncode, 1, red)
        self.assertEqual(json.loads(red.stdout)["verdict"], "FAIL")
        self.card = copy.deepcopy(CARD)
        self.write()
        green = self.cli("release.json", cp1251=True)
        self.assertEqual(green.returncode, 0, green)
        self.assertTrue(green.stdout.isascii())
        self.assertEqual(json.loads(green.stdout)["verdict"], "PASS")
        (self.root / "поросята🐷.vdf").write_text('"broken"', encoding="utf-8")
        error = self.cli("release.json", cp1251=True)
        self.assertEqual(error.returncode, 2, error)
        self.assertTrue(error.stdout.isascii())
        self.assertIn("поросята🐷.vdf", [f["file"] for f in json.loads(error.stdout)["findings"]])
        self.assertEqual(json.loads(error.stdout)["verdict"], "ERROR")
        self.assertEqual(self.cli().returncode, 2)


if __name__ == "__main__":
    unittest.main()
