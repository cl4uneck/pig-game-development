"""Red/green tests for tools/check, tools/env-check and tools/lfs-usage. Stdlib unittest only.

Every check gets a planted defect (red) and a clean twin (green) in a throwaway git repo.
Secret-looking strings are assembled at runtime so this file itself passes no-secrets.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools"
FIXTURES = REPO / "tests" / "game_tools" / "fixtures"
sys.dont_write_bytecode = True
sys.path.insert(0, str(TOOLS))

import check as check_runner  # noqa: E402
from checks import (  # noqa: E402
    case_collisions, common, dotnet_test, lfs_pointers, lfs_usage, no_secrets, provenance,
    sim_boundary, unity_meta_pairs, versions_manifest,
)
from checks.common import has_dotnet_sdk, machine_label, parse_lfs_pointer, sha256_bytes  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
_saved_env: dict = {}


def setUpModule():
    # Hermetic git: no global/system config, so no LFS filter rewrites what we stage.
    global _empty_config
    _empty_config = tempfile.NamedTemporaryFile(delete=False)
    _empty_config.close()
    for key, value in {"GIT_CONFIG_GLOBAL": _empty_config.name, "GIT_CONFIG_NOSYSTEM": "1"}.items():
        _saved_env[key] = os.environ.get(key)
        os.environ[key] = value


def tearDownModule():
    for key, value in _saved_env.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    os.unlink(_empty_config.name)


def pointer(data: bytes) -> bytes:
    return f"version https://git-lfs.github.com/spec/v1\noid sha256:{sha256_bytes(data)}\nsize {len(data)}\n".encode()


def errors(findings: list[dict]) -> list[dict]:
    return [f for f in findings if f["severity"] == "error"]


class TempRepo(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="pig-check-"))
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        self.git("config", "core.autocrlf", "false")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def git(self, *args: str, input: bytes | None = None) -> str:
        proc = subprocess.run(["git", "-C", str(self.root), *args], input=input, capture_output=True, timeout=60)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr.decode())
        return proc.stdout.decode().strip()

    def write(self, rel: str, content: bytes | str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        return path

    def stage_blob(self, rel: str, content: bytes) -> None:
        """Put exact bytes into the index, bypassing filters (also allows case-colliding paths)."""
        blob = self.git("hash-object", "-w", "--no-filters", "--stdin", input=content)
        self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{rel}")


CORE_CSPROJ = ('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>netstandard2.1</TargetFramework>'
               '<LangVersion>9.0</LangVersion></PropertyGroup>{}</Project>')
EMPTY_LOCK = '{"version": 2, "dependencies": {".NETStandard,Version=v2.1": {}}}'


class SimBoundaryTest(TempRepo):
    CSPROJ = CORE_CSPROJ

    def setUp(self):
        super().setUp()
        self.write("sim/Sim.Core/Sim.Core.csproj", self.CSPROJ.format(""))
        self.write("sim/Sim.Core/packages.lock.json", EMPTY_LOCK)
        self.write("sim/Sim.Core/Clean.cs", "namespace Sim.Core { public class UnityEngineering { } }\n")
        # File-level rules only; EvaluatedProjectTest covers the dotnet msbuild rule.
        patcher = mock.patch.object(sim_boundary, "find_dotnet", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def messages(self) -> str:
        return "\n".join(f"{f.get('path')}: {f['message']}" for f in errors(sim_boundary.run(self.root, False)))

    def test_green_clean_core(self):
        self.assertEqual(errors(sim_boundary.run(self.root, False)), [])

    def test_red_unity_engine_using(self):
        self.write("sim/Sim.Core/Bad.cs", "using UnityEngine;\nnamespace Sim.Core { class Bad { } }\n")
        found = errors(sim_boundary.run(self.root, False))
        self.assertEqual([f["path"] for f in found], ["sim/Sim.Core/Bad.cs:1"])

    def test_red_fully_qualified_and_unity_namespaces(self):
        self.write("sim/Sim.Core.Tests/Bad.cs", "using Unity.Mathematics;\nclass B { UnityEditor.Editor e; Godot.Node n; }\n")
        self.assertEqual(len(errors(sim_boundary.run(self.root, False))), 3)

    def test_ignores_build_output(self):
        self.write("sim/Sim.Core/obj/Gen.cs", "using UnityEngine;\n")
        self.assertEqual(errors(sim_boundary.run(self.root, False)), [])

    def test_red_package_and_outside_project_reference(self):
        self.write("sim/Sim.Core/Sim.Core.csproj", self.CSPROJ.format(
            '<ItemGroup><PackageReference Include="Newtonsoft.Json" />'
            '<ProjectReference Include="../../game/Game.csproj" /></ItemGroup>'))
        messages = " ".join(f["message"] for f in errors(sim_boundary.run(self.root, False)))
        self.assertIn("Newtonsoft.Json", messages)
        self.assertIn("outside sim/", messages)

    def test_red_package_in_directory_build_props(self):
        self.write("sim/Directory.Build.props", '<Project><ItemGroup><PackageReference Include="X" /></ItemGroup></Project>')
        self.assertEqual(len(errors(sim_boundary.run(self.root, False))), 1)

    def test_red_nondeterministic_apis_in_core(self):
        self.write("sim/Sim.Core/Bad.cs", "class Bad {\n"
                   "public static int Roll(string s) => new System.Random(s.GetHashCode()).Next() ^ System.DateTime.Now.Millisecond;\n"
                   "System.Guid g = System.Guid.NewGuid(); int t = System.Environment.TickCount;\n"
                   "int h = System.HashCode.Combine(1, 2); var w = System.Diagnostics.Stopwatch.StartNew(); }\n")
        text = self.messages()
        for needle in ("System.Random", "s.GetHashCode", "DateTime.Now", "Guid.NewGuid", "Environment.TickCount",
                       "HashCode.Combine", "Stopwatch"):
            self.assertIn(needle, text)

    def test_green_hash_override_and_tests_may_use_clock(self):
        self.write("sim/Sim.Core/Ok.cs", "struct Ok { public override int GetHashCode() => 1; }\n")
        self.write("sim/Sim.Core.Tests/T.cs", "class T { long t = System.DateTime.UtcNow.Ticks; }\n")
        self.assertEqual(self.messages(), "")

    def test_red_unity_spellings_that_regexes_miss(self):
        variants = ["using global::Unity.Mathematics;", "using Unity . Mathematics;", "using /**/ Unity.Mathematics;",
                    "using @Unity.Mathematics;", "class X { Unity.Mathematics.float3 v; }",
                    "class X { void F() { UnityEngine.Debug.Log(1); } }", "class X { \\u0055nityEngine.Object o; }",
                    'class X { string s = $"{UnityEditor.EditorApplication.isPlaying}"; }']
        for i, text in enumerate(variants):
            self.write(f"sim/Sim.Core/V{i}.cs", text + "\n")
        found = errors(sim_boundary.run(self.root, False))
        self.assertEqual(sorted(f["path"] for f in found), sorted(f"sim/Sim.Core/V{i}.cs:1" for i in range(len(variants))))

    def test_red_upper_case_extension(self):
        self.write("sim/Sim.Core/Up.CS", "class Up { UnityEngine.Object o; }\n")
        self.assertIn("Up.CS", self.messages())

    def test_green_comments_and_strings(self):
        self.write("sim/Sim.Core/X.cs", 'namespace Sim.Core {\n// This assembly must never reference UnityEngine or Godot.\n'
                   '/* using Unity.Mathematics; */ class X { const string S = "UnityEditor"; string V = @"a""Godot";'
                   ' char C = \'"\'; string I = $"Godot {1} UnityEngine"; } }\n')
        self.assertEqual(self.messages(), "")

    def test_red_project_smuggling(self):
        self.write("sim/Sim.Core/Sim.Core.csproj", self.CSPROJ.format(
            '<Import Project="../extra.props" />'
            '<ItemGroup><Reference Include="UnityEngine"><HintPath>x/UnityEngine.dll</HintPath></Reference>'
            '<ProjectReference Include="$(MSBuildThisFileDirectory)../../game/Game.csproj" />'
            '<Compile Include="../../game/Shared.cs" /></ItemGroup>'))
        self.write("sim/Directory.Packages.props", '<Project><ItemGroup><GlobalPackageReference Include="X" Version="1.0.0" />'
                   '</ItemGroup></Project>')
        text = self.messages()
        for needle in ("<Import>", "<Reference>", "Game.csproj", "Shared.cs", "GlobalPackageReference"):
            self.assertIn(needle, text)

    def test_red_lock_file_lists_packages(self):
        self.write("sim/Sim.Core/packages.lock.json",
                   '{"version": 2, "dependencies": {".NETStandard,Version=v2.1": {"xunit.assert": {"type": "Direct"}}}}')
        self.assertIn("xunit.assert", self.messages())

    def test_red_lang_version_bump(self):
        self.write("sim/Sim.Core/Sim.Core.csproj", self.CSPROJ.replace("9.0", "latest").format(""))
        self.assertIn("LangVersion must be 9.0", self.messages())
        self.write("sim/Sim.Core/Sim.Core.csproj", self.CSPROJ.replace("netstandard2.1", "net10.0").format(""))
        self.assertIn("TargetFramework must be netstandard2.1", self.messages())


class DotnetSdkTest(unittest.TestCase):
    """The skip guard of the msbuild test asks for an SDK, not merely for the `dotnet` host:

    a runtime-only install has dotnet.exe but `dotnet msbuild` answers "No .NET SDKs were found",
    which turned a green test red on Windows."""

    def sdk(self, *, found: str | None = "dotnet", listing=None, failure: Exception | None = None) -> bool:
        # Only `run` is patched: replacing the whole `subprocess` module would also replace the
        # exceptions `has_dotnet_sdk` catches, and the guard would stop guarding.
        fake = mock.Mock(side_effect=failure, return_value=listing)
        with mock.patch.object(common, "find_dotnet", return_value=found), \
                mock.patch.object(common.subprocess, "run", fake):
            return has_dotnet_sdk()

    def test_runtime_only_host_has_no_sdk(self):
        self.assertFalse(self.sdk(listing=subprocess.CompletedProcess(
            ["dotnet", "--list-sdks"], 0, stdout="\n", stderr="")))

    def test_listed_sdk_is_an_installed_sdk(self):
        self.assertTrue(self.sdk(listing=subprocess.CompletedProcess(
            ["dotnet", "--list-sdks"], 0, stdout="10.0.100 [C:\\Program Files\\dotnet\\sdk]\n", stderr="")))

    def test_no_dotnet_host_has_no_sdk(self):
        self.assertFalse(self.sdk(found=None))

    def test_a_failing_host_is_not_an_sdk(self):
        self.assertFalse(self.sdk(listing=subprocess.CompletedProcess(
            ["dotnet", "--list-sdks"], 1, stdout="", stderr="boom")))
        self.assertFalse(self.sdk(failure=OSError("cannot execute")))
        self.assertFalse(self.sdk(failure=subprocess.TimeoutExpired(["dotnet"], 60)))


@unittest.skipIf(not has_dotnet_sdk(), "dotnet SDK not installed")
class EvaluatedProjectTest(TempRepo):
    """The dotnet msbuild rule sees what MSBuild sees, e.g. a package added through a nested Import."""

    def setUp(self):
        super().setUp()
        self.write("sim/Sim.Core/packages.lock.json", EMPTY_LOCK)
        self.write("sim/Sim.Core/A.cs", "namespace Sim.Core { class A { } }\n")

    def test_green_and_red(self):
        self.write("sim/Sim.Core/Sim.Core.csproj", CORE_CSPROJ.format(""))
        self.assertEqual(errors(sim_boundary.run(self.root, False)), [])
        # The evaluation resolves Import and conditions the file rules cannot follow.
        self.write("sim/extra.props", '<Project><ItemGroup><PackageReference Include="xunit.assert" Version="2.9.3" />'
                   '</ItemGroup><PropertyGroup><LangVersion>latest</LangVersion></PropertyGroup></Project>')
        self.write("sim/Sim.Core/Sim.Core.csproj", CORE_CSPROJ.replace("</Project>", '<Import Project="../extra.props" /></Project>').format(""))
        found = " ".join(f["message"] for f in errors(sim_boundary._evaluated_rule(self.root)))
        self.assertIn("evaluated Sim.Core has PackageReference xunit.assert", found)
        self.assertIn("evaluated LangVersion is 'latest'", found)


class UnityMetaPairsTest(TempRepo):
    def test_skipped_without_unity_project(self):
        self.assertEqual([f["severity"] for f in unity_meta_pairs.run(self.root, False)], ["skipped"])

    def write_meta(self, target: str, guid_digit: str):
        self.write(f"{target}.meta", f"fileFormatVersion: 2\nguid: {guid_digit * 32}\n")

    def _green_project(self):
        for rel in ["game/Assets/Scripts/Pig.cs", "game/Assets/.hidden", "game/Assets/Temp~/x"]:
            self.write(rel, "x")
        self.write("game/Packages/manifest.json", '{"dependencies": {}}')
        package = "game/Packages/com.pig.tools/package.json"
        self.write(package, '{"name": "com.pig.tools", "version": "1.0.0"}')
        self.write_meta("game/Assets/Scripts", "1")
        self.write_meta("game/Assets/Scripts/Pig.cs", "2")
        self.write_meta(package, "3")

    def test_green_pairs(self):
        self._green_project()
        self.assertEqual(errors(unity_meta_pairs.run(self.root, False)), [])

    def test_red_asset_without_meta(self):
        self._green_project()
        self.write("game/Assets/Scripts/Orphan.cs", "x")
        self.assertEqual([f["path"] for f in errors(unity_meta_pairs.run(self.root, False))],
                         ["game/Assets/Scripts/Orphan.cs"])

    def test_red_meta_without_asset(self):
        self._green_project()
        self.write_meta("game/Assets/Gone.prefab", "4")
        self.write_meta("game/Packages/com.pig.tools/Stale.cs", "5")
        self.assertEqual([f["path"] for f in errors(unity_meta_pairs.run(self.root, False))],
                         ["game/Assets/Gone.prefab.meta", "game/Packages/com.pig.tools/Stale.cs.meta"])


class CaseCollisionsTest(TempRepo):
    def test_green_distinct_paths(self):
        self.stage_blob("docs/a.md", b"a")
        self.stage_blob("docs/b.md", b"b")
        self.assertEqual(errors(case_collisions.run(self.root, False)), [])

    def test_red_file_and_directory_collisions(self):
        self.stage_blob("assets/Pig.png", b"a")
        self.stage_blob("assets/pig.png", b"b")
        self.stage_blob("Docs/x.md", b"c")
        self.stage_blob("docs/y.md", b"d")
        paths = sorted(f["path"] for f in errors(case_collisions.run(self.root, False)))
        self.assertEqual(paths, ["Docs", "assets/Pig.png"])

    def test_red_unicode_normalization(self):
        blob = self.git("hash-object", "-w", "--stdin", input=b"a")
        for form in ("NFC", "NFD"):
            # precomposeunicode=false: macOS git would otherwise store both as NFC.
            self.git("-c", "core.precomposeunicode=false", "update-index", "--add", "--cacheinfo",
                     f"100644,{blob},{unicodedata.normalize(form, 'docs/caf' + chr(0xE9) + '.md')}")
        self.assertEqual(len(errors(case_collisions.run(self.root, False))), 1)


class LfsPointersTest(TempRepo):
    def setUp(self):
        super().setUp()
        self.write(".gitattributes", "*.png filter=lfs diff=lfs merge=lfs -text\n")
        self.git("add", ".gitattributes")

    def test_green_pointer_in_index(self):
        self.stage_blob("assets/a.png", pointer(PNG))
        self.stage_blob("notes.txt", b"plain text is fine")
        self.assertEqual(errors(lfs_pointers.run(self.root, False)), [])

    def test_red_raw_png_in_index(self):
        self.stage_blob("assets/a.png", PNG)
        self.assertEqual([f["path"] for f in errors(lfs_pointers.run(self.root, False))], ["assets/a.png"])

    def test_red_upper_case_extension_regardless_of_ignorecase(self):
        self.write(".gitattributes", (REPO / ".gitattributes").read_text(encoding="utf-8"))
        self.git("add", ".gitattributes")
        self.stage_blob("assets/Z.PNG", PNG)
        for ignorecase in ("false", "true"):
            self.git("config", "core.ignorecase", ignorecase)
            self.assertEqual([f["path"] for f in errors(lfs_pointers.run(self.root, False))], ["assets/Z.PNG"], ignorecase)

    def test_red_large_binary_outside_lfs_patterns(self):
        self.stage_blob("assets/tex.unknownext", b"\0\1\2" * 50_000)
        self.stage_blob("docs/big.txt", b"text line\n" * 20_000)
        self.assertEqual([f["path"] for f in errors(lfs_pointers.run(self.root, False))], ["assets/tex.unknownext"])

    def test_red_pointer_header_with_trailing_garbage(self):
        self.stage_blob("assets/a.png", pointer(PNG) + b"\x00\xff raw bytes")
        self.assertEqual(len(errors(lfs_pointers.run(self.root, False))), 1)

    def test_strict_pointer_parse(self):
        good = pointer(PNG)
        self.assertIsNotNone(parse_lfs_pointer(good))
        self.assertIsNotNone(parse_lfs_pointer(good.replace(b"oid", b"ext-0-foo sha256:00\noid", 1)))
        self.assertIsNone(parse_lfs_pointer(good + b"junk"))
        self.assertIsNone(parse_lfs_pointer(good + b"key \x01\n"))


class ProvenanceTest(TempRepo):
    ASSET = "assets/source/palette/p.png"

    def setUp(self):
        super().setUp()
        for rel in (provenance.SCHEMA, provenance.ALLOWLIST):
            self.write(rel, (REPO / rel).read_bytes())
        self.write(self.ASSET, PNG)
        self.write("assets/README.md", "exempt")
        self.write("assets/terms-snapshots/vendor.html", "exempt")

    def record(self, **overrides) -> dict:
        record = {"path": self.ASSET, "sha256": sha256_bytes(PNG), "tool": "test", "license": "project-owned",
                  "ai_generated": False, "created_utc": "2026-12-09T00:00:00Z", "author_agent": "claude"}
        record.update(overrides)
        return record

    def registry(self, *records: dict, fix: bool = True) -> list[dict]:
        self.write(provenance.REGISTRY, "".join(json.dumps(r) + "\n" for r in records))
        if fix:
            provenance.fix_credits(self.root)
        return errors(provenance.run(self.root, False))

    def test_green_valid_record(self):
        self.assertEqual(self.registry(self.record()), [])

    def test_green_lfs_pointer_on_disk_uses_oid(self):
        self.write(self.ASSET, pointer(PNG))  # CI checks out with lfs: false
        self.assertEqual(self.registry(self.record()), [])

    def test_red_asset_without_record(self):
        found = self.registry()
        self.assertEqual([f["path"] for f in found], [self.ASSET])

    def test_red_denied_license(self):
        found = self.registry(self.record(license="CC-BY-NC-4.0"))
        self.assertTrue(any("denied" in f["message"] for f in found), found)

    def test_red_unknown_license(self):
        found = self.registry(self.record(license="WTFPL"))
        self.assertTrue(any("not in" in f["message"] for f in found), found)

    def test_red_conditional_without_attribution(self):
        self.assertTrue(self.registry(self.record(license="CC-BY-4.0")))
        self.assertEqual(self.registry(self.record(license="CC-BY-4.0", attribution="Jane Doe, freesound.org")), [])

    def test_freesound_by_full_credit_and_idempotence(self):
        for license_id in ("CC-BY-3.0", "CC-BY-4.0"):
            with self.subTest(license=license_id):
                record = self.record(tool="Freesound", license=license_id, title="Rain | roof",
                                     creator="Jane Doe", source_url="https://freesound.org/s/123/",
                                     attribution="Jane Doe")
                self.assertEqual(self.registry(record), [])
                credits = (self.root / provenance.CREDITS).read_text()
                for part in ("Rain \\| roof", "Jane Doe", "https://freesound.org/s/123/", license_id):
                    self.assertIn(part, credits)
                notices = (self.root / provenance.NOTICES).read_text()
                self.assertIn("Jane Doe", notices)
                self.assertIn("https://freesound.org/s/123/", notices)
                self.assertEqual(provenance.fix_credits(self.root), [])

    def test_freesound_by_requires_each_field(self):
        record = self.record(tool="Freesound", license="CC-BY-4.0", title="Rain",
                             creator="Jane", source_url="https://freesound.org/s/123/", attribution="Jane")
        for key in ("title", "creator", "source_url"):
            with self.subTest(field=key):
                found = self.registry({**record, key: "  "})
                self.assertTrue(any("Freesound" in f["message"] and key in f["message"] for f in found), found)

    def test_freesound_url_detected_and_cc0_unaffected(self):
        record = self.record(license="CC-BY-3.0", attribution="Jane", source_url="https://freesound.org/s/123/")
        self.assertTrue(any("title" in f["message"] for f in self.registry(record)))
        self.assertEqual(self.registry(self.record(tool="Freesound", license="CC0-1.0")), [])

    def test_red_wrong_sha(self):
        found = self.registry(self.record(sha256="0" * 64))
        self.assertTrue(any("sha256 mismatch" in f["message"] for f in found), found)

    def test_red_record_for_missing_file_and_duplicates(self):
        found = self.registry(self.record(), self.record(), self.record(path="assets/gone.png"))
        messages = " ".join(f["message"] for f in found)
        self.assertIn("2 records", messages)
        self.assertIn("missing or exempt", messages)

    def test_red_schema_violation(self):
        found = self.registry(self.record(ai_generated="no", extra=1))
        self.assertGreaterEqual(len(found), 2)

    def test_red_license_list_reports_schema_error_not_crash(self):
        found = self.registry(self.record(license=["MIT"]))
        self.assertTrue(found)
        self.assertFalse(any("crash" in f["message"] for f in found), found)
        self.assertTrue(any("does not match" in f["message"] for f in found), found)

    def test_red_exemptions_are_narrow(self):
        self.write("assets/source/README_pig_texture.png", PNG)
        self.write("assets/licenses/pig.png", PNG)
        self.write("assets/terms-snapshots/song.ogg", b"OggS" + b"\0" * 100)
        self.write("assets/licenses/MIT.txt", "license text is exempt")
        os.symlink("/nonexistent/x.png", self.root / "assets/source/broken.png")
        found = {f["path"] for f in self.registry(self.record())}
        self.assertEqual(found, {"assets/source/README_pig_texture.png", "assets/licenses/pig.png",
                                 "assets/terms-snapshots/song.ogg", "assets/source/broken.png"})

    def test_red_binary_art_under_game_assets(self):
        self.write("game/Assets/Art/pig.png", PNG)
        self.write("game/Assets/Scripts/Pig.cs", "class Pig { }")
        self.assertEqual([f["path"] for f in self.registry(self.record())], ["game/Assets/Art/pig.png"])

    def test_stability_notice_is_verbatim(self):
        self.assertEqual(self.registry(self.record(license="Stability-AI-Community", attribution="SF3D")), [])
        notices = (self.root / provenance.NOTICES).read_text(encoding="utf-8").splitlines()
        self.assertIn("This Stability AI Model is licensed under the Stability AI Community License, "
                      "Copyright (c) Stability AI Ltd. All Rights Reserved", notices)
        self.assertIn("Powered by Stability AI", notices)

    def test_red_stale_credits_and_stability_line(self):
        self.assertEqual(self.registry(self.record()), [])
        found = self.registry(self.record(license="Stability-AI-Community", attribution="Stable Fast 3D"), fix=False)
        self.assertEqual(sorted(f["path"] for f in found), [provenance.CREDITS, provenance.NOTICES])
        provenance.fix_credits(self.root)
        self.assertIn("Powered by Stability AI", (self.root / provenance.CREDITS).read_text())
        self.assertEqual(errors(provenance.run(self.root, False)), [])


class NoSecretsTest(TempRepo):
    def test_green_mentions_and_placeholders(self):
        self.write("AGENTS.md", "Never commit config.vdf or a .ulf file.\nUse sk- keys only via env.\n")
        self.write(".github/workflows/x.yml", "env:\n  CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}\n"
                                               "  UNITY_LICENSE=$UNITY_LICENSE\n")
        self.assertEqual(errors(no_secrets.run(self.root, False)), [])

    def test_red_tokens_and_keys(self):
        samples = {
            "a.txt": "token " + "gh" + "p_" + "A1b2C3d4" * 5,
            "b.txt": "x = '" + "sk-" + "ant-" + "api03-" + "Z" * 30 + "'",
            "c.pem": "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nabc\n",
            "d.env.example": "CLAUDE_CODE_OAUTH_TOKEN" + "=" + "q" * 40,
            "e.cfg": "slack " + "xox" + "b-" + "1234567890-abcdef",
        }
        for rel, text in samples.items():
            self.write(rel, text)
        paths = sorted(f["path"].split(":")[0] for f in errors(no_secrets.run(self.root, False)))
        self.assertEqual(paths, sorted(samples))

    def test_red_json_yaml_and_large_files(self):
        samples = {
            "s.json": '{"' + "CLAUDE_CODE_OAUTH_TOKEN" + '": "abcdefghijklmnop1234"}',
            "u.json": '{"' + "UNITY_LICENSE" + '": "PFJvb3Q+PExpY2Vuc2U+abcdefgh"}',
            "w.yml": "env:\n  " + "UNITY_LICENSE" + ": |\n    PFJvb3Q+PExpY2Vuc2U+abcdefgh\n",
            "big.txt": "x" * (no_secrets.MAX_BYTES + 10) + "\n" + "gh" + "p_" + "A1b2C3d4" * 5 + "\n",
        }
        for rel, text in samples.items():
            self.write(rel, text)
        found = errors(no_secrets.run(self.root, False))
        self.assertEqual(sorted(f["path"] for f in found), ["big.txt:2", "s.json:1", "u.json:1", "w.yml:2"])

    def test_green_yaml_block_with_placeholder(self):
        self.write("w.yml", "env:\n  " + "UNITY_LICENSE" + ": |\n    ${{ secrets.UNITY_LICENSE }}\n")
        self.assertEqual(errors(no_secrets.run(self.root, False)), [])

    def test_red_forbidden_file_names(self):
        self.write("steam/config.vdf", "\"InstallConfigStore\" {}")
        self.write("Unity_v6000.ulf", "x")
        self.write("Unity_v6000.alf", "x")
        self.assertEqual(len(errors(no_secrets.run(self.root, False))), 3)

    def test_gitignored_files_are_not_scanned(self):
        self.write(".gitignore", "local/\n")
        self.write("local/token.txt", "gh" + "p_" + "A1b2C3d4" * 5)
        self.assertEqual(errors(no_secrets.run(self.root, False)), [])

    def test_red_lfs_attribute_does_not_skip_oversized_secret(self):
        self.write(".gitattributes", "*.bin filter=lfs\n")
        self.git("add", ".gitattributes")
        self.write("leak.bin", "-----BEGIN " + "RSA PRIVATE KEY-----\n" + "x" * (no_secrets.MAX_BYTES + 128))
        found = errors(no_secrets.run(self.root, False))
        self.assertEqual([f["path"] for f in found], ["leak.bin:1"])

    def test_red_and_green_credential_and_license_regex(self):
        key = "UNITY_" + "PASSWORD"
        bad_cases = [
            f"{key}=abc#def123456",
            f"{key}=xxxRealSecret99",
            f"{key}=$pecialSecret99",
            "<License " + "id='Terminal'>",
            "<License  " + 'id="Terminal">',
        ]
        for sample in bad_cases:
            with self.subTest(bad=sample):
                self.assertTrue(no_secrets.scan_text(sample), f"should catch {sample!r}")
        good_cases = [
            f"{key}=$UNITY_PASSWORD",
            f"{key}=${{{{ secrets.{key} }}}}",
            f"{key}=xxxxx",
            f"{key}=***",
        ]
        for sample in good_cases:
            with self.subTest(good=sample):
                self.assertEqual(no_secrets.scan_text(sample), [], f"should allow {sample!r}")


class VersionsManifestTest(unittest.TestCase):
    def manifest(self) -> dict:
        return json.loads((TOOLS / "versions.json").read_text(encoding="utf-8"))

    def test_green_repo_manifest(self):
        self.assertEqual(versions_manifest.validate_manifest(self.manifest()), [])

    def test_red_missing_tool_and_bad_fields(self):
        data = self.manifest()
        data["tools"] = [t for t in data["tools"] if t["id"] != "unity-editor"]
        data["tools"][0]["match"] = "approx"
        data["tools"][1]["required_for"] = ["everyone"]
        data["tools"][2]["detect"]["regex"] = "no group"
        problems = " ".join(versions_manifest.validate_manifest(data))
        for needle in ("unity-editor", "'match'", "'required_for'", "capture group"):
            self.assertIn(needle, problems)

    def test_green_repo_pins(self):
        self.assertEqual(versions_manifest.check_pins(self.manifest()), [])

    def test_red_changed_pins(self):
        data = self.manifest()
        by_id = {t["id"]: t for t in data["tools"]}
        by_id["unity-editor"]["expected"] = "6000.0.1f1"
        del by_id["unity-editor"]["changeset"]
        by_id["git-lfs"]["expected"] = "1.0"
        problems = " ".join(versions_manifest.check_pins(data))
        for needle in ("unity-editor: pin", "changeset", "git-lfs"):
            self.assertIn(needle, problems)


class EnvCheckTest(unittest.TestCase):
    def env_check(self, *args: str) -> tuple[int, dict]:
        if "--manifest" in args and str(FIXTURES) in " ".join(args):
            args = (*args, "--partial-manifest")  # fixtures hold only deterministic tools
        proc = subprocess.run([sys.executable, str(TOOLS / "env-check.py"), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return proc.returncode, json.loads(proc.stdout)

    def repo_manifest_with(self, change) -> tuple[int, dict]:
        data = json.loads((TOOLS / "versions.json").read_text(encoding="utf-8"))
        change(data)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "versions.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            return self.env_check("--role", "ci", "--manifest", str(path))

    def test_red_invalid_manifests_exit_1_with_json(self):
        def drop_dotnet(d):
            d["tools"] = [t for t in d["tools"] if t["id"] != "dotnet-sdk"]

        def empty_roles(d):
            for t in d["tools"]:
                t["required_for"] = []

        def drop_expected(d):
            del d["tools"][0]["expected"]

        for change in (drop_dotnet, empty_roles, drop_expected):
            code, report = self.repo_manifest_with(change)
            self.assertEqual((code, report["ok"]), (1, False), change.__name__)
            self.assertTrue(report["manifest_errors"], change.__name__)

    def test_unity_changeset_from_info_plist(self):
        import importlib.util
        import plistlib
        spec = importlib.util.spec_from_file_location("env_check_mod", TOOLS / "env-check.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "Unity.app"
            (app / "Contents").mkdir(parents=True)
            with open(app / "Contents" / "Info.plist", "wb") as f:
                plistlib.dump({"UnityBuildNumber": "2fdaaa454674"}, f)
            listing = json.dumps({"data": {"items": [{"version": "6000.3.30f1", "location": str(app)}]}})
            self.assertEqual(module.unity_changeset(listing, "6000.3.30f1"), "2fdaaa454674")
            self.assertIsNone(module.unity_changeset(listing, "6000.3.29f1"))

    def test_green_minimal_manifest(self):
        code, report = self.env_check("--manifest", str(FIXTURES / "env-check" / "manifest-ok.json"))
        self.assertEqual(code, 0, report)
        self.assertFalse(next(t for t in report["tools"] if t["id"] == "optional-missing")["required"])

    def test_red_tampered_version(self):
        code, report = self.env_check("--manifest", str(FIXTURES / "env-check" / "manifest-tampered.json"))
        self.assertEqual(code, 1)
        self.assertEqual(report["missing_or_mismatched"], ["python"])

    def test_red_tampered_repo_manifest(self):
        def tamper(d):
            for tool in d["tools"]:
                if tool["id"] == "python":
                    tool["expected"] = "99.0"
        code, report = self.repo_manifest_with(tamper)
        self.assertEqual(code, 1)
        self.assertIn("python", " ".join(report["manifest_errors"]))

    def test_red_missing_tool(self):
        code, report = self.env_check("--manifest", str(FIXTURES / "env-check" / "manifest-missing-tool.json"))
        self.assertEqual(code, 1)
        self.assertEqual(report["tools"][0]["found"], None)

    def test_human_steps_pending_exit_3_and_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "env" / "machine.json"
            code, report = self.env_check("--manifest", str(FIXTURES / "env-check" / "manifest-human-pending.json"),
                                          "--write", str(out))
            self.assertEqual(code, 3)
            self.assertIn("unity auth login", report["human_steps"]["unity"]["needs_human"])
            self.assertIn("unity terms accept", " ".join(report["human_steps"]["unity"]["needs_human"]))
            self.assertEqual(json.loads(out.read_text(encoding="utf-8")), report)


class LfsUsageTest(TempRepo):
    def commit_pointer(self, rel: str, oid_seed: bytes, size: int) -> None:
        text = f"version https://git-lfs.github.com/spec/v1\noid sha256:{sha256_bytes(oid_seed)}\nsize {size}\n"
        self.stage_blob(rel, text.encode())
        self.git("commit", "-q", "-m", rel)

    def test_counts_unique_oids_across_history_without_download(self):
        self.commit_pointer("a.png", b"a", 2 * lfs_usage.GIB)
        self.commit_pointer("b.png", b"a", 2 * lfs_usage.GIB)  # same oid: stored once
        self.commit_pointer("a.png", b"c", 1 * lfs_usage.GIB)  # old version of a.png still counts
        self.git("rm", "-q", "--cached", "a.png")
        self.git("commit", "-q", "-m", "delete")
        usage = lfs_usage.measure(self.root)
        self.assertEqual((usage["unique_oids"], usage["total_bytes"]), (2, 3 * lfs_usage.GIB))
        self.assertEqual(lfs_usage.evaluate(usage), [])  # no finding below the alarm: the workflow alarms on any

    def test_thresholds(self):
        self.commit_pointer("big.psd", b"x", 7 * lfs_usage.GIB)
        warning = lfs_usage.run(self.root, True)[0]
        self.assertEqual((warning["severity"], warning["total_bytes"]), ("warning", 7 * lfs_usage.GIB))
        self.commit_pointer("bigger.psd", b"y", 3 * lfs_usage.GIB)
        self.assertEqual(lfs_usage.run(self.root, True)[0]["severity"], "error")

    def test_empty_repo(self):
        self.assertEqual(lfs_usage.measure(self.root)["total_bytes"], 0)


class RunnerTest(TempRepo):
    def run_check(self, *args: str, static_sim: bool = False) -> tuple[int, dict | None]:
        report = self.root / "out" / "check.json"
        command = [sys.executable, str(TOOLS / "check.py")]
        if static_sim:
            script = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import check; "
                      "from checks import sim_boundary; "
                      "sim_boundary.find_dotnet = lambda: None; sys.exit(check.main())")
            command = [sys.executable, "-c", script, str(TOOLS)]
        proc = subprocess.run([*command, "--repo", str(self.root),
                               "--report", str(report), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return proc.returncode, json.loads(report.read_text(encoding="utf-8")) if report.exists() else None

    def test_report_schema_2_records_git_and_partial(self):
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.write(".gitignore", "/out/\n/Reports/\n")
        self.write("README.md", "committed\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        base = self.git("rev-parse", "HEAD")
        self.git("switch", "-qc", "report-test")
        self.git("commit", "--allow-empty", "-qm", "topic")
        head = self.git("rev-parse", "HEAD")
        tree = self.git("rev-parse", "HEAD^{tree}")

        args = ("--only", "case-collisions")
        code, report = self.run_check(*args)
        self.assertEqual(code, 0)
        self.assertEqual(
            {key: report.get(key) for key in ("schema", "repo", "dirty", "branch", "merge_base", "partial")},
            {"schema": 2, "repo": {"head": head, "tree": tree}, "dirty": False,
             "branch": "report-test", "merge_base": base, "partial": True},
        )
        self.assertEqual(report["argv"][-2:], list(args))
        self.assertTrue(report["machine"])
        self.assertEqual(report["tool_versions"]["python"], sys.version.split()[0])
        self.assertTrue(report["tool_versions"]["git"])
        self.assertIn("dotnet", report["tool_versions"])
        run_dir, = (self.root / "Reports" / "runs").iterdir()
        self.assertRegex(run_dir.name, rf"^{head[:12]}-\d{{8}}T\d{{6}}\.\d{{6}}Z-\d+$")
        self.assertEqual((run_dir / "check.json").read_bytes(),
                         (self.root / "out" / "check.json").read_bytes())

        self.write("untracked.txt", "untracked\n")
        code, report = self.run_check(*args)
        self.assertEqual(code, 0)
        self.assertIs(report["dirty"], True)
        self.assertEqual(report["repo"]["head"], head)

        (self.root / "untracked.txt").unlink()
        self.git("update-ref", "refs/remotes/origin/main", head)
        self.git("switch", "--detach", head)
        code, report = self.run_check(*args)
        self.assertEqual(code, 0)
        self.assertIs(report["dirty"], False)
        self.assertIsNone(report["branch"])
        self.assertEqual(report["merge_base"], head)

    def test_full_report_is_not_partial(self):
        args = ["--repo", str(self.root)]
        with mock.patch.object(check_runner, "CHECKS", ["case-collisions"]):
            self.assertEqual(check_runner.main(args), 0)
        report = json.loads((self.root / "Reports" / "check.json").read_text())
        self.assertIs(report["partial"], False)
        self.assertEqual(report["argv"], args)
        self.assertEqual(report["repo"], {"head": None, "tree": None})
        self.assertIsNone(report["merge_base"])

    def test_concurrent_runner_is_refused_and_killed_owner_releases_lock(self):
        cmd = [sys.executable, "-B", str(TOOLS / "check.py"),
               "--repo", str(self.root), "--only", "case-collisions"]
        owner_code = """
import sys
import time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import check

def hold_check(name, repo, ci, run_dir):
    (repo / "Reports" / "ready").touch()
    time.sleep(60)

check.run_check = hold_check
sys.exit(check.main(sys.argv[2:]))
"""
        reports = self.root / "Reports"
        with subprocess.Popen([sys.executable, "-B", "-c", owner_code, str(TOOLS), *cmd[3:]],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace") as owner:
            try:
                deadline = time.monotonic() + 10
                while not (reports / "ready").exists():
                    if owner.poll() is not None:
                        self.fail(f"lock owner exited early: {owner.stderr.read()}")
                    if time.monotonic() >= deadline:
                        self.fail("lock owner did not reach its check")
                    time.sleep(0.01)

                contender = subprocess.run(cmd, capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
                self.assertEqual(contender.returncode, 2, contender.stdout + contender.stderr)
                self.assertIn("another check is running in this worktree", contender.stderr)
                self.assertEqual(len(list((reports / "runs").iterdir())), 1)
                self.assertFalse((reports / "check.json").exists())
            finally:
                owner.kill()
                owner.wait(timeout=10)

        self.assertTrue((reports / "check.lock").is_file())
        retry = subprocess.run(cmd, capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
        self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
        self.assertTrue(json.loads((reports / "check.json").read_text(encoding="utf-8"))["ok"])

    def test_machine_label_prefers_local_inventory(self):
        env_key = "LOCALAPPDATA" if os.name == "nt" else "XDG_STATE_HOME"
        with mock.patch.dict(os.environ, {env_key: str(self.root)}):
            self.assertEqual(machine_label(), socket.gethostname())
            self.write("pig-game/machine-inventory.json", '{"label": "test-machine"}')
            self.assertEqual(machine_label(), "test-machine")
            self.write("pig-game/machine-inventory.json", "{")
            self.assertEqual(machine_label(), socket.gethostname())

    def test_report_shape_and_exit_codes(self):
        self.write("sim/Sim.Core/Sim.Core.csproj", CORE_CSPROJ.format(""))
        self.write("sim/Sim.Core/packages.lock.json", EMPTY_LOCK)
        self.write("sim/Sim.Core/A.cs", "class A { }\n")
        code, report = self.run_check("--only", "sim-boundary,unity-meta-pairs", static_sim=True)
        self.assertEqual(code, 0)
        self.assertEqual([c["name"] for c in report["checks"]], ["sim-boundary", "unity-meta-pairs"])
        self.assertEqual(report["checks"][1]["status"], "skipped")
        for check in report["checks"]:
            self.assertTrue({"name", "ok", "duration_s", "findings"} <= set(check))

        self.write("sim/Sim.Core/B.cs", "using UnityEngine;\n")
        code, report = self.run_check("--only", "sim-boundary", static_sim=True)
        self.assertEqual((code, report["ok"], report["checks"][0]["ok"]), (1, False, False))
        self.assertIn("engine reference 'UnityEngine'", report["checks"][0]["findings"][0]["message"])

    def test_console_encoding_handles_unicode_finding(self):
        self.write("sim/Sim.Core/Sim.Core.csproj", CORE_CSPROJ.format(""))
        self.write("sim/Sim.Core/packages.lock.json", EMPTY_LOCK)
        self.write("sim/Sim.Core/\U0001f437.cs", "using UnityEngine;\n")
        env = dict(os.environ, PYTHONIOENCODING="cp1251")
        proc = subprocess.run([sys.executable, str(TOOLS / "check.py"), "--repo", str(self.root),
                               "--only", "sim-boundary"], capture_output=True, env=env, timeout=60)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn(b"UnityEngine", proc.stdout)
        report = json.loads((self.root / "Reports" / "check.json").read_text(encoding="utf-8"))
        self.assertTrue(any("\U0001f437.cs" in f.get("path", "") for f in report["checks"][0]["findings"]))

    def test_unknown_check(self):
        self.assertEqual(self.run_check("--only", "nope")[0], 2)

    def test_empty_selection_and_duplicates(self):
        self.assertEqual(self.run_check("--only", "")[0], 2)
        self.assertEqual(self.run_check("--only", ",")[0], 2)
        self.write("sim/Sim.Core/Sim.Core.csproj", CORE_CSPROJ.format(""))
        self.write("sim/Sim.Core/packages.lock.json", EMPTY_LOCK)
        code, report = self.run_check("--only", "unity-meta-pairs,unity-meta-pairs")
        self.assertEqual((code, [c["name"] for c in report["checks"]]), (0, ["unity-meta-pairs"]))


class ChangedSinceTest(TempRepo):
    CHEAP = {
        "case-collisions", "unity-meta-pairs", "lfs-pointers", "provenance",
        "versions-manifest", "no-secrets",
    }

    def setUp(self):
        super().setUp()
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.write(".gitignore", "/Reports/\n")
        self.write("tools/check-map.json", (TOOLS / "check-map.json").read_bytes())
        self.write("sim/Old.cs", "class Old {}\n")
        self.write("sim/Removed.cs", "class Removed {}\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("switch", "-qc", "topic")
        ci_env = mock.patch.dict(os.environ, {"CI": ""})
        ci_env.start()
        self.addCleanup(ci_env.stop)

    def cli(self, *args: str, base: str = "main", fail_dotnet: bool = False) -> dict:
        # Exercise the real CLI and report with deterministic check results in the fixture repo.
        script = """
import sys
sys.path.insert(0, sys.argv.pop(1))
import check

fail_dotnet = sys.argv.pop(1) == "1"
def run_check(name, repo, ci, run_dir):
    fails = fail_dotnet and name == "dotnet-test"
    return {"name": name, "ok": not fails, "status": "fail" if fails else "pass",
            "duration_s": 0, "findings": []}

check.run_check = run_check
sys.exit(check.main())
"""
        proc = subprocess.run(
            [sys.executable, "-B", "-c", script, str(TOOLS), str(int(fail_dotnet)),
             "--repo", str(self.root), f"--changed-since={base}", *args],
            capture_output=True, text=True, timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, int(fail_dotnet), proc.stdout + proc.stderr)
        report = json.loads((self.root / "Reports" / "check.json").read_text(encoding="utf-8"))
        self.assertEqual(report["selection"]["base"], base)
        return report

    def assert_selection(self, report: dict, expected: set[str]) -> None:
        selection = report["selection"]
        self.assertEqual(list(selection["selected"]), [n for n in check_runner.CHECKS if n in expected])
        self.assertEqual(list(selection["selected"]), [check["name"] for check in report["checks"]])
        self.assertEqual(set(selection["skipped"]), set(check_runner.CHECKS) - expected)
        self.assertIs(report["partial"], bool(selection["skipped"]))
        for reason in (*selection["selected"].values(), *selection["skipped"].values()):
            self.assertTrue(reason)

    def test_path_rules(self):
        always, rules = check_runner.load_check_map(self.root)
        cases = {
            "docs/notes/review.md": set(),
            "tools/checks/common.py": {"tools-tests"},
            "tests/game_tools/fixtures/sample.json": {"tools-tests"},
            "sim/Sim.Core/Actor.cs": {"sim-boundary", "dotnet-test", "unity-gate"},
            "content/data/breeds.json": {"dotnet-test"},
            "game/Assets/Scripts/SimClock.cs": {"lfs-usage", "gltf-validate", "unity-gate"},
        }
        for path, extra in cases.items():
            with self.subTest(path=path):
                self.assertEqual(set(check_runner.select_checks_by_path([path], always, rules)),
                                 self.CHEAP | extra)
        self.assertEqual(set(check_runner.select_checks_by_path(list(cases), always, rules)),
                         self.CHEAP | {"tools-tests", "sim-boundary", "dotnet-test", "unity-gate",
                                       "lfs-usage", "gltf-validate"})

    def test_docs_only_uses_merge_base_and_skips_dotnet(self):
        self.git("switch", "-q", "main")
        self.write("upstream.txt", "not a topic change\n")
        self.git("add", ".")
        self.git("commit", "-qm", "advance main")
        self.git("switch", "-q", "topic")
        self.write("docs/план ревью.md", "notes\n")
        self.git("add", ".")
        self.git("commit", "-qm", "docs")
        report = self.cli()
        self.assert_selection(report, self.CHEAP)
        self.assertEqual(report["selection"]["merge_base"], self.base)
        self.assertIn("no changed path", report["selection"]["skipped"]["dotnet-test"])

    def test_python_only_then_mixed_local_changes(self):
        self.write("tools/local tool.py", "# python\n")
        self.assert_selection(self.cli(), self.CHEAP | {"tools-tests"})
        self.git("add", "tools")
        self.write("sim/Old.cs", "class Edited {}\n")
        self.assert_selection(self.cli(), self.CHEAP | {"tools-tests", "sim-boundary", "dotnet-test", "unity-gate"})

    def test_sim_only_includes_renamed_and_deleted_paths(self):
        self.write("docs/renamed.md", (self.root / "sim" / "Old.cs").read_bytes())
        self.git("rm", "-q", "sim/Old.cs", "sim/Removed.cs")
        self.git("add", "docs")
        self.git("commit", "-qm", "move and delete sim files")
        self.assertEqual(check_runner.changed_paths(self.root, self.base),
                         ["docs/renamed.md", "sim/Old.cs", "sim/Removed.cs"])
        self.assert_selection(self.cli(), self.CHEAP | {"sim-boundary", "dotnet-test", "unity-gate"})

    def test_content_change_runs_dotnet_and_propagates_its_failure(self):
        self.write("content/data/breeds.json", "{}\n")
        report = self.cli(fail_dotnet=True)
        self.assert_selection(report, self.CHEAP | {"dotnet-test"})
        self.assertIn("content/data/breeds.json", report["selection"]["selected"]["dotnet-test"])
        self.assertFalse(report["ok"])
        self.assertTrue(self.cli()["ok"])

    def test_unknown_config_and_workflow_paths_run_every_check(self):
        for path in ("future/input.txt", "global.json", "tools/versions.json",
                     ".github/workflows/checks.yml", "sim/Sim.Core/.gitattributes"):
            with self.subTest(path=path):
                changed = self.write(path, "{}\n")
                report = self.cli()
                self.assert_selection(report, set(check_runner.CHECKS))
                self.assertIn(path, report["selection"]["selected"]["dotnet-test"])
                changed.unlink()

    def test_invalid_ref_and_invalid_map_run_every_check(self):
        report = self.cli(base="missing-ref")
        self.assert_selection(report, set(check_runner.CHECKS))
        self.assertIsNone(report["selection"]["merge_base"])
        self.assertIn("rev-parse", report["selection"]["selected"]["dotnet-test"])
        self.write("tools/check-map.json", '{"always":["typo"],"paths":{"sim/*":[]}}')
        report = self.cli()
        self.assert_selection(report, set(check_runner.CHECKS))
        self.assertIn("invalid check list", report["selection"]["selected"]["dotnet-test"])

    def test_ci_and_main_use_full_selection(self):
        self.write("docs/notes.md", "notes\n")
        self.assert_selection(self.cli("--ci"), set(check_runner.CHECKS))
        with mock.patch.dict(os.environ, {"CI": "true"}):
            self.assert_selection(self.cli(), set(check_runner.CHECKS))
        self.git("switch", "-q", "main")
        report = self.cli()
        self.assert_selection(report, set(check_runner.CHECKS))
        self.assertEqual(report["selection"]["selected"]["dotnet-test"], "full run on main")

    def test_only_and_changed_since_are_mutually_exclusive(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOLS / "check.py"), "--repo", str(self.root),
             "--changed-since", "main", "--only", "case-collisions"],
            capture_output=True, text=True, timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("not allowed with argument", proc.stderr)


class WrapperTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "POSIX sh wrappers")
    def test_too_old_python_gets_a_clear_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("python3", "python3.14", "python3.13", "python3.12", "python"):
                fake = Path(tmp) / name
                fake.write_text("#!/bin/sh\nexit 1\n")  # every probe says: older than 3.12
                fake.chmod(0o755)
            env = dict(os.environ, PATH=f"{tmp}:/usr/bin:/bin")
            for wrapper in ("check", "env-check", "lfs-usage"):
                proc = subprocess.run([str(TOOLS / wrapper), "--help"], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
                self.assertEqual(proc.returncode, 127, wrapper)
                self.assertIn("Python 3.12+ required", proc.stderr)

    def test_fix_credits_avoids_newer_write_text_api(self):
        # Path.write_text(newline=) is 3.10+; keep the gate importable and runnable on the oldest pinned Python.
        self.assertNotIn("write_text(text, encoding=\"utf-8\", newline=", (TOOLS / "checks" / "provenance.py").read_text())


class DotnetTrxTest(unittest.TestCase):
    def test_runner_counts_only_trx_from_its_own_run(self):
        trx = '<TestRun><Counters total="37" passed="37" failed="0"/></TestRun>'
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            shared_results = repo / "Reports" / "dotnet-test"

            def run_dotnet(cmd, cwd, env):
                if cmd[1] == "restore":
                    # An earlier invocation finishes writing after the shared-dir cleanup.
                    shared_results.mkdir(parents=True, exist_ok=True)
                    (shared_results / "earlier.trx").write_text(trx, encoding="utf-8")
                else:
                    results = cwd / cmd[cmd.index("--results-directory") + 1]
                    (results / "current.trx").write_text(trx, encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout="")

            with mock.patch.object(dotnet_test, "find_dotnet", return_value="dotnet"), \
                    mock.patch.object(dotnet_test, "_run", side_effect=run_dotnet):
                self.assertEqual(check_runner.main(["--repo", str(repo), "--only", "dotnet-test"]), 0)

            report_path = repo / "Reports" / "check.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            finding, = report["checks"][0]["findings"]
            self.assertEqual(finding["message"], "37/37 passed, 0 failed")
            run_dir, = (repo / "Reports" / "runs").iterdir()
            self.assertEqual((run_dir / "check.json").read_bytes(), report_path.read_bytes())
            self.assertTrue((run_dir / "current.trx").is_file())
            self.assertTrue((shared_results / "earlier.trx").is_file())

    def test_summarize_trx(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(FIXTURES / "dotnet" / "sample.trx.xml", Path(tmp) / "run.trx")
            totals, failed = dotnet_test.summarize_trx(Path(tmp))
        self.assertEqual(totals, {"total": 2, "passed": 1, "failed": 1})
        self.assertEqual(failed, ["Sim.Core.Tests.ContentTests.RepoContent_IsValid"])

    def test_failure_message_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(FIXTURES / "dotnet" / "sample.trx.xml", Path(tmp) / "run.trx")
            _, failed = dotnet_test.summarize_trx_details(Path(tmp))
        self.assertIn("scoreMult", failed[0][1])


if __name__ == "__main__":
    unittest.main()
