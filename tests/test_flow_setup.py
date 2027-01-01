"""Exercise first install and update using a generated package and an offline CLI double."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("flow_setup", ROOT / "tools/flow_setup.py")
setup = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", sys.path.copy()):
    SPEC.loader.exec_module(setup)
flow = setup.flow


class CheckoutVersionTests(unittest.TestCase):
    def test_review_requires_supported_version_policy(self):
        rules = json.loads((ROOT / ".orchestration/team.json").read_bytes())
        answers = {"project": {"id": flow.PROJECT, "mode": "team"}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            team = root / ".orchestration/team.json"
            team.parent.mkdir()

            with patch.object(setup, "ROOT", root), patch.object(setup, "VERSION", "1.6.3"):
                for spec, accepted in (("=1.6.3", True), ("~1.6.1", True), ("^1.6.1", True),
                                       ("=1.6.1", False), ("~1.6.4", False), ("~1.5.1", False),
                                       (">=1.6.1 <1.7.0", False)):
                    with self.subTest(spec=spec):
                        rules["flowVersion"] = spec
                        team.write_text(json.dumps(rules), encoding="utf-8")
                        responses = [b"a" * 40, team.read_bytes(), json.dumps(answers).encode()]
                        with patch.object(setup, "git", side_effect=responses):
                            if accepted:
                                setup.checkout()
                            else:
                                with self.assertRaisesRegex(flow.Refused, "REVIEW_TEAM_RULES"):
                                    setup.checkout()


class SetupTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="installer test "))).resolve()
        self.config = self.root / "member settings.json"
        self.archive = self.root / "test release.tar.gz"
        self.profile = self.root / "existing profile"
        self.rules = json.loads((ROOT / ".orchestration/team.json").read_bytes())
        self.calls = []
        self.verified = True
        self.enabled = False
        self.fields = ["eventId"]
        self.data = dict(profile=str(self.profile), archive=str(self.archive), actor="fixture",
                         recipient="Test only", receiver="https://receiver.invalid",
                         coordinator="https://coordinator.invalid")
        for key, value in [("coordinatorTokenFile", "a"), ("receiverTokenFile", "b")]:
            path = self.root / key
            path.write_text(value * 48)
            path.chmod(0o600)
            self.data[key] = str(path)
        self.package()
        stack.enter_context(patch.object(Path, "home", return_value=self.root))
        stack.enter_context(patch.dict(os.environ, {}, clear=True))
        self.sha = "a" * 40
        self.suites = json.loads((ROOT / "docs/flow/setup.example.json").read_bytes())["testSuites"]
        stack.enter_context(patch.object(setup, "checkout", side_effect=lambda: (
            self.sha, self.rules, {"project": dict(allowedPaths=["tools/"], snapshotPaths=["tools/", "tests/"],
                actions=["propose", "research_note"], testSuites=["parallel-tests"]), "testSuites": self.suites.copy()})))
        stack.enter_context(patch.object(flow, "runtime", return_value=self.cli))
        self.pins = dict(version=flow.VERSION, downloadPath="/v1/release",
                         archiveSha256=self.data["archiveSha256"], manifestSha256=self.data["manifestSha256"])
        stack.enter_context(patch.object(setup, "release_pins", return_value=self.pins))
        self.watch = stack.enter_context(patch.object(setup, "watch_installed", return_value=False))
        self.active = self.root / ".180-days-flow/active.json"
        self.meta = self.active.with_name("setup-meta.json")
        self.install = dict(activeRuns=0, t3Runs=0)
        self.fail_self_check = False
        self.service = stack.enter_context(patch.object(setup, "install_watch"))
        if os.name == "nt":
            # A test account may live under an inherited ACL. Keep host policy outside these fixtures.
            stack.enter_context(patch.object(setup, "restricted", side_effect=lambda p: p))

    def package(self, extra=None, source_sha="3" * 40):
        files = {name: b"// test only" for name in flow.REQUIRED | {d + "/stub.ts" for d in flow.RUNTIME}}
        meta = dict(version=flow.VERSION, name="t3-multi-agent-workflow")
        files["flow.json"] = json.dumps(meta).encode()
        manifest = dict(**meta, schemaVersion=1, sourceSha=source_sha,
                        files={name: flow.digest(body) for name, body in files.items()})
        files["flow-manifest.json"] = json.dumps(manifest).encode()
        if extra:
            files[extra] = b"bad"
        with tarfile.open(self.archive, "w:gz") as dest:
            for name, body in files.items():
                entry = tarfile.TarInfo(meta["name"] + "-" + flow.VERSION + "/" + name)
                entry.size = len(body)
                dest.addfile(entry, io.BytesIO(body))
        self.data.update(archiveSha256=flow.digest(self.archive.read_bytes()),
                         manifestSha256=flow.digest(files["flow-manifest.json"]))

    def cli(self, command, *args):
        self.calls.append((command, *args))
        pin = setup.fingerprint(self.rules)
        if command == "setup":
            if self.fail_self_check and "--no-active-t3-runs" not in args:
                raise flow.Refused("SELF_CHECK_FAILED", self.fail_self_check)
            if "--update" in args:
                self.assertNotIn("--accept-team-rules", args)
                return dict(install=self.install)
            self.assertEqual("--replace" in args, (self.profile / "profile.json").exists())
            source = args[args.index("--answers") + 1]
            answers = setup.private_json(source)
            submitted = answers["testSuites"]
            project = answers["project"]
            project["allowedActions"] = project.pop("actions")
            project.setdefault("blockedPaths", [])
            project.setdefault("limits", {"maxCalls": 4})
            project["review"] = dict(independent=True, distinctModelFamily=True, minReviewers=1)
            self.assertEqual(submitted, {} if "--replace" in args else self.suites)
            state = self.profile / "state"
            directory = state / "config/team" / flow.PROJECT
            directory.mkdir(parents=True, exist_ok=True)
            setup.save(directory / (pin + ".json"), self.rules)
            setup.save(self.profile / "profile.json", dict(installationId="local-id", testSuites=self.suites, paths=dict(stateDir=str(state)),
                       projects={flow.PROJECT: dict(project, mode="team", team=dict(rulesHash=pin),
                           executionModes=["deterministic", "agent"] if "--model" in args else ["deterministic"])}))
            return dict(install=self.install)
        if command == "coordinate":
            self.assertIn(args[1], ("doctor", "list"))
            return dict(rulesHash=pin, version=flow.VERSION, active=True, actor="fixture")
        self.assertEqual(command, "telemetry")
        if args[0] == "contract":
            return dict(projectId=flow.PROJECT, retentionDays=30, rulesHash=pin, fields=self.fields,
                        changes=dict(needsConsent=not self.enabled), teamRequiresDelivery=True)
        if args[0] == "status":
            return dict(projects=[dict(projectId=flow.PROJECT, mode="team", enabled=self.enabled,
                                       journal=dict(ok=True), queue={})])
        if args[0] == "enable":
            self.enabled = True
            return {}
        self.assertEqual(args[0], "test")
        if not self.verified:
            raise flow.Refused("TELEMETRY_PENDING")
        return dict(eventId="test-event", status="verified", comparison=dict(matches=True))

    def invoke(self, *args, error=None):
        setup.save(self.config, self.data)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["flow_setup.py", "--config", str(self.config), *args]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(setup.main(), int(bool(error)), err.getvalue())
        text = out.getvalue() + err.getvalue()
        for secret in ("a" * 48, "b" * 48, str(self.root)):
            self.assertNotIn(secret, text)
        result = json.loads(text)
        if error:
            self.assertEqual(result["code"], error)
        return result

    def accept_rules(self):
        first = self.invoke()
        return self.invoke("--accept-rules", first["rulesDigest"])["telemetryDigest"]

    def upgrade(self, *args, rc=0, answers=None):
        out, err = io.StringIO(), io.StringIO()
        stdin = io.StringIO(answers or "")
        stdin.isatty = lambda: answers is not None
        with patch.object(sys, "stdin", stdin), patch.object(sys, "argv", ["flow_setup.py", "--upgrade", *args]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(setup.main(), rc, (out.getvalue(), err.getvalue()))
        self.messages = err.getvalue()
        for secret in ("a" * 48, "b" * 48, str(self.root)):
            self.assertNotIn(secret, out.getvalue() + self.messages)
        return json.loads(out.getvalue() or self.messages[self.messages.rfind('{"ready"'):])

    def installed(self):
        self.invoke("--accept-telemetry", self.accept_rules())
        self.calls.clear()
        return self.active.read_bytes()

    def test_release_pins(self):
        pins = setup.validate_pins(json.loads((ROOT / ".orchestration/flow-release.json").read_bytes()))
        self.assertEqual(self.rules["flowVersion"], "~1.6.1")
        self.assertTrue(setup.supported_version(self.rules["flowVersion"]))
        self.assertEqual(pins["version"], flow.VERSION)
        self.assertEqual(pins["downloadPath"], "/v1/release")
        for key, values in {"version": ["1.6.0"], "manifestSha256": ["A" * 64, "g" * 64],
                            "archiveSha256": ["f" * 63, None], "downloadPath": [
                                "https://host/path", "//host/path", "///host", "rel", "/x?", "/x#",
                                "/x\n", "/../x", "/\\host"]}.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(flow.Refused):
                    setup.validate_pins(dict(pins, **{key: value}))

    def test_download_and_reuse_without_settings_pins(self):
        for key in ("archive", "archiveSha256", "manifestSha256"):
            del self.data[key]
        response = io.BytesIO(self.archive.read_bytes())
        response.status = 200
        with patch.object(setup, "build_opener") as factory:
            transport = factory.return_value.open
            transport.return_value = response
            self.installed()
            transport.assert_called_once()
            request = transport.call_args.args[0]
            self.assertEqual(request.full_url, "https://coordinator.invalid/v1/release")
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.get_header("Authorization"), "Bearer " + "a" * 48)
            self.assertEqual(transport.call_args.kwargs["timeout"], 30)
            self.assertIsInstance(factory.call_args.args[0], setup.NoRedirect)
            cache, = (self.root / "releases").iterdir()
            if os.name != "nt":
                self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
            cache.unlink()
            self.assertEqual(self.upgrade()["mode"], "runtime-only")
            transport.assert_called_once()

    def test_download_failures_leave_activation_and_credentials_private(self):
        before = self.installed()
        self.pins["manifestSha256"] = "0" * 64
        for status, payload, code in [(403, b"", "RELEASE_DOWNLOAD_FAILED"), (500, b"", "RELEASE_DOWNLOAD_FAILED"),
                                      (302, b"", "RELEASE_DOWNLOAD_FAILED"), (200, b"bad", "ARCHIVE_MISMATCH"),
                                      (200, b"x" * (16 * 1024**2 + 1), "ARCHIVE_TOO_LARGE"),
                                      (200, self.archive.read_bytes(), "MANIFEST_MISMATCH")]:
            response = io.BytesIO(payload)
            response.status = status
            with patch.object(setup, "build_opener") as factory:
                factory.return_value.open.return_value = response
                self.assertEqual(self.upgrade(rc=1)["code"], code)
                self.assertEqual(before, self.active.read_bytes())
        with self.assertRaises(flow.Refused):
            setup.NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere.invalid")
        transport = Mock()
        transport.open.side_effect = ValueError("a" * 48)
        with self.assertRaisesRegex(flow.Refused, "^RELEASE_DOWNLOAD_FAILED$"):
            setup.download_release(dict(self.data, **self.pins), self.archive, transport)
        for origin in ("http://127.0.0.1", "https://host/", "https://host?q", "https://host#",
                       "https://a@host", "https://host:99999", "https://host\n"):
            with self.assertRaisesRegex(flow.Refused, "HTTPS_ORIGIN_REQUIRED"):
                setup.download_release(dict(self.data, coordinator=origin), self.archive, transport)
        transport.open.assert_called_once()

    def test_runtime_only_preserves_consent_and_old_release(self):
        self.installed()
        old = self.root / "old"
        old.mkdir()
        manifest = json.dumps(dict(version="1.6.0")).encode()
        (old / "flow-manifest.json").write_bytes(manifest)
        setup.save(self.active, dict(flow.settings(), FLOW_HOME=str(old), FLOW_MANIFEST_SHA256=flow.digest(manifest)))
        result = self.upgrade()
        self.assertEqual((result["status"], result["mode"], result["previousVersion"]),
                         ("upgraded", "runtime-only", "1.6.0"))
        self.assertTrue(result["consentUnchanged"] and result["ready"])
        self.assertTrue(old.is_dir())
        self.assertNotEqual(flow.verify_release(), old)
        self.assertEqual(setup.private_json(self.meta)["settingsPath"], str(self.config))
        self.assertFalse(any("--accept-team-rules" in c or "enable" in c for c in self.calls))
        self.service.assert_not_called()
        self.watch.return_value = True
        self.config.unlink()
        self.upgrade()
        self.service.assert_called_once()

    def test_active_schema_and_private_metadata(self):
        self.installed()
        for step in ("install", "upgrade"):
            if step == "upgrade":
                self.upgrade()
            self.assertEqual(set(flow.settings()), {"FLOW_HOME", "FLOW_MANIFEST_SHA256", "T3_FLOW_PROFILE"})
            self.assertEqual(setup.private_json(self.meta), {"settingsPath": str(self.config)})
            if os.name != "nt":
                self.assertEqual(self.meta.stat().st_mode & 0o777, 0o600)

    def test_list_failure_never_runs_setup(self):
        before = self.installed()
        def snapshot():
            return {p: p.read_bytes() for p in self.profile.rglob("*") if p.is_file()}
        original = snapshot()
        for failure, code in ((dict(actor="other"), "ACTOR_MISMATCH"), (dict(active=False), "CHECK_COORDINATOR"),
                              (dict(version="old"), "CHECK_COORDINATOR"), (None, "COORDINATOR_UNREACHABLE")):
            def cli(*args):
                result = self.cli(*args)
                if args[:3] == ("coordinate", "--op", "list"):
                    if failure is None:
                        raise flow.Refused(code)
                    result.update(failure)
                return result
            with self.subTest(code=code), patch.object(flow, "runtime", return_value=cli):
                self.assertEqual(self.upgrade(rc=1)["code"], code)
                self.assertFalse(any(c[0] == "setup" for c in self.calls))
                self.assertEqual(self.active.read_bytes(), before)
                self.assertEqual(snapshot(), original)

    def test_preflight_can_use_verified_active_runtime_for_old_profile(self):
        self.installed()
        path = self.profile / "profile.json"
        setup.save(path, dict(setup.private_json(path), flow={"version": flow.VERSION}))
        def new_cli(*args):
            if args[:3] == ("coordinate", "--op", "list"):
                raise flow.Refused("VERIFY_RELEASE")
            return self.cli(*args)
        previous_cli = Mock(side_effect=self.cli)
        with patch.object(flow, "runtime", side_effect=[new_cli, previous_cli]):
            self.assertTrue(self.upgrade()["ready"])
        previous_cli.assert_called_once_with("coordinate", "--op", "list", "--profile", self.profile,
                                             "--project", flow.PROJECT)
        self.assertLess(next(i for i, c in enumerate(self.calls) if "list" in c),
                        next(i for i, c in enumerate(self.calls) if c[0] == "setup"))

    def test_complete_agent_choices_are_forwarded_without_expanding_catalog(self):
        models = {role: dict(model="local/" + role, family="test") for role in self.rules["roles"]["required"]}
        project = dict(mode="team", models=models, executionModes=["deterministic", "agent"])
        profile = dict(projects={flow.PROJECT: project}, modelCatalog=[m["model"] for m in models.values()])
        self.assertEqual(setup.model_options(profile, self.rules),
                         ["--model", ",".join(f"{r}=local/{r}:test" for r in models)])
        profile["modelCatalog"].pop()
        with self.assertRaisesRegex(flow.Refused, "REVIEW_MODEL_SETTINGS"):
            setup.model_options(profile, self.rules)

    def test_activation_failure_rolls_back_runtime_files(self):
        before = self.installed()
        profile = self.profile / "profile.json"
        policy = self.profile / "state/config/policy.json"
        version = self.profile / "install/workflows/VERSION.json"
        version.parent.mkdir(parents=True)
        backup = self.profile / "profile.json.bak"
        setup.save(policy, {"old": True})
        original = {p: p.read_bytes() for p in (profile, policy, self.meta)}
        def cli(*args):
            if args[0] == "setup":
                for path in (profile, policy, version, backup):
                    setup.save(path, {"new": True})
            return self.cli(*args)
        with patch.object(flow, "runtime", return_value=cli), patch.object(
                setup, "activate", side_effect=flow.Refused("ACTIVATION_FAILED")):
            self.assertEqual(self.upgrade(rc=1)["code"], "ACTIVATION_FAILED")
        self.assertEqual(self.active.read_bytes(), before)
        self.assertEqual(original, {p: p.read_bytes() for p in original})
        self.assertFalse(version.exists() or backup.exists())

    def test_runtime_activation_failure_does_not_refresh_watch(self):
        self.installed()
        profile = self.profile / "profile.json"
        before = profile.read_bytes()
        self.watch.return_value = True
        def cli(*args):
            if args[0] == "setup":
                setup.save(profile, {"changed": True})
            return self.cli(*args)
        with patch.object(flow, "runtime", return_value=cli), patch.object(
                setup, "activate", side_effect=flow.Refused("ACTIVATION_FAILED")):
            self.assertEqual(self.upgrade(rc=1)["code"], "ACTIVATION_FAILED")
        self.assertEqual(profile.read_bytes(), before)
        self.service.assert_not_called()

    def test_upgrade_recheck_rejects_paused_or_unreachable_and_rolls_back(self):
        self.installed()
        self.enabled = False
        review = self.upgrade(rc=1)
        profile = self.profile / "profile.json"
        receipt = self.profile / "participant.json"
        original = {p: p.read_bytes() for p in (profile, receipt)}
        for failure in ("paused", "inactive", "unreachable"):
            lists = 0
            def cli(*args):
                nonlocal lists
                if args[0] == "setup":
                    setup.save(profile, {"changed": True})
                    setup.save(receipt, {"changed": True})
                result = self.cli(*args)
                if args[:3] == ("coordinate", "--op", "list"):
                    lists += 1
                    if lists == 2:
                        if failure == "unreachable":
                            raise flow.Refused("COORDINATOR_UNREACHABLE")
                        result.update({"paused": True} if failure == "paused" else {"active": False})
                return result
            with self.subTest(failure=failure), patch.object(flow, "runtime", return_value=cli), \
                    patch.object(setup, "activate") as activate:
                code = "COORDINATOR_UNREACHABLE" if failure == "unreachable" else "CHECK_COORDINATOR"
                self.assertEqual(self.upgrade("--accept-telemetry", review["telemetryDigest"], rc=1)["code"], code)
                activate.assert_not_called()
                self.assertEqual({p: p.read_bytes() for p in original}, original)

    def test_new_watch_needs_separate_interactive_consent(self):
        self.installed()
        self.assertFalse(self.upgrade("--install-watch")["watchInstalled"])
        self.assertFalse(self.upgrade("--interactive", "--install-watch", answers="n\n")["watchInstalled"])
        self.assertIn("Install login watch service? [y/N]", self.messages)
        self.service.assert_not_called()
        self.assertTrue(self.upgrade("--interactive", answers="y\n")["watchInstalled"])
        self.service.assert_called_once()

    def test_upgrade_preserves_deterministic_and_rejects_incomplete_agent_settings(self):
        self.prepare_rules_upgrade()
        review = self.upgrade(rc=1)
        path = self.profile / "profile.json"
        data = setup.private_json(path)
        project = data["projects"][flow.PROJECT]
        project["models"] = {"author": dict(model="local", family="a")}
        data["modelCatalog"] = ["local"]
        for modes in (["agent"], ["deterministic", "agent"]):
            project["executionModes"] = modes
            setup.save(path, data)
            self.assertEqual(self.upgrade("--accept-rules", review["rulesDigest"], rc=1)["code"],
                             "REVIEW_MODEL_SETTINGS")
            self.assertFalse(self.calls)
        project["executionModes"] = ["deterministic"]
        setup.save(path, data)
        self.upgrade("--accept-rules", review["rulesDigest"], rc=1)
        self.assertNotIn("--model", self.calls[0])
        self.assertEqual(setup.private_json(path)["projects"][flow.PROJECT]["executionModes"], ["deterministic"])

    def test_pending_telemetry_restarts_rules_after_checkout_change(self):
        self.prepare_rules_upgrade()
        first = self.upgrade(rc=1)
        telemetry = self.upgrade("--accept-rules", first["rulesDigest"], rc=1)
        self.assertEqual(self.upgrade(rc=1)["step"], "review-telemetry")
        self.sha = "b" * 40
        new = self.upgrade(rc=1)
        self.assertEqual(new["step"], "review-rules")
        self.assertNotEqual(first["rulesDigest"], new["rulesDigest"])
        self.assertEqual(self.upgrade("--accept-telemetry", telemetry["telemetryDigest"], rc=1)["step"],
                         "review-rules")
        self.assertTrue(self.upgrade("--interactive", answers="y\ny\nn\n")["ready"])
        self.assertIn("Accept Team rules?", self.messages)

    def test_offline_does_not_hide_other_self_check_failures(self):
        self.prepare_rules_upgrade()
        review = self.upgrade(rc=1)
        with patch.object(setup, "probe_t3_offline", return_value="unknown") as probe:
            for failed in (["journal.local"], ["policy.server"], ["flow.integrity"],
                           ["project.policy.FLOW_VERSION_MISMATCH", "journal.executor"], True):
                self.fail_self_check = failed
                self.assertEqual(self.upgrade("--accept-rules", review["rulesDigest"], rc=1)["code"],
                                 "SELF_CHECK_FAILED")
            probe.assert_not_called()

    def test_legacy_settings_discovery_and_offline_override(self):
        self.installed()
        self.meta.unlink()
        self.config.rename(self.root / "settings.json")
        self.assertTrue(self.upgrade()["ready"])
        self.assertEqual(setup.private_json(self.meta)["settingsPath"], str(self.root / "settings.json"))
        self.pins["manifestSha256"] = "0" * 64
        with patch.object(setup, "build_opener") as opener:
            self.assertEqual(self.upgrade("--archive", str(self.archive), rc=1)["code"], "MANIFEST_MISMATCH")
            opener.assert_not_called()

    def test_failed_probe_requires_retry_without_reenabling(self):
        self.installed()
        self.enabled = False
        self.verified = False
        review = self.upgrade(rc=1)
        self.assertEqual(self.upgrade("--accept-telemetry", review["telemetryDigest"], rc=1)["code"],
                         "TELEMETRY_PENDING")
        self.assertEqual(self.upgrade(rc=1)["code"], "TELEMETRY_PENDING")
        self.verified = True
        self.assertTrue(self.upgrade("--accept-telemetry", review["telemetryDigest"])["ready"])
        self.assertEqual(sum(c[:2] == ("telemetry", "enable") for c in self.calls), 1)

    def test_status_failure_preserves_new_agreement_and_retries_probe(self):
        self.installed()
        self.data["receiver"] = "https://new.invalid"
        setup.save(self.config, self.data)
        review = self.upgrade(rc=1)
        journal_seq = 17
        agreement = {}

        def cli(*args):
            if args[:2] == ("telemetry", "enable"):
                agreement.update(endpoint=args[args.index("--endpoint") + 1], afterSeq=journal_seq)
            if args[:2] == ("telemetry", "status") and journal_seq == 17:
                raise flow.Refused("STATUS_FAILED")
            return self.cli(*args)

        with patch.object(flow, "runtime", return_value=cli):
            result = self.upgrade("--accept-telemetry", review["telemetryDigest"], rc=1)
        self.assertEqual(agreement, dict(endpoint=self.data["receiver"], afterSeq=17))
        self.assertEqual(result["code"], "STATUS_FAILED")
        path = self.profile / "participant.json"
        receipt = setup.private_json(path)
        self.assertTrue(receipt["pendingProbe"])
        self.assertEqual(receipt["telemetryDigest"], review["telemetryDigest"])
        self.assertFalse(any(c[:2] == ("telemetry", "test") for c in self.calls))
        journal_seq += 1
        with patch.object(flow, "runtime", return_value=cli):
            self.assertTrue(self.upgrade()["ready"])
        self.assertEqual(agreement["afterSeq"], 17)
        self.assertEqual(sum(c[:2] == ("telemetry", "enable") for c in self.calls), 1)
        self.assertEqual(self.calls[-1][:2], ("telemetry", "test"))
        self.assertNotIn("pendingProbe", setup.private_json(path))

    def prepare_build_upgrade(self):
        path = self.profile / "profile.json"
        setup.save(path, dict(setup.private_json(path), flow=dict(version=flow.VERSION, sourceSha="3" * 40)))
        self.package(source_sha="4" * 40)
        self.pins.update({k: self.data[k] for k in ("archiveSha256", "manifestSha256")})

        def source(home):
            return json.loads((home / "flow-manifest.json").read_bytes())["sourceSha"]

        def runtime(home):
            def cli(*args):
                data = setup.private_json(path)
                if args[0] == "coordinate" and data["flow"]["sourceSha"] != source(home):
                    raise flow.Refused("VERIFY_RELEASE")
                if args[0] == "setup":
                    data["flow"]["sourceSha"] = source(home)
                    setup.save(path, data)
                return self.cli(*args)
            return cli

        return path, source, runtime

    def test_missing_activation_requires_trusted_restore_across_builds(self):
        backup = self.installed()
        self.active.unlink()
        path, _, runtime = self.prepare_build_upgrade()
        original = path.read_bytes()
        with patch.object(flow, "runtime", side_effect=runtime):
            for _ in range(2):
                error = self.upgrade("--config", str(self.config), "--archive", str(self.archive), rc=1)
                self.assertEqual(error["code"], "MISSING_PREVIOUS_ACTIVATION")
                self.assertIn("trusted private backup", error["recovery"])
                self.assertEqual(path.read_bytes(), original)
                self.assertFalse(self.active.exists())
                self.assertFalse(any(c[0] == "setup" for c in self.calls))
            setup.save_bytes(self.active, backup)
            self.assertTrue(self.upgrade()["ready"])
            self.assertEqual(setup.private_json(path)["flow"]["sourceSha"], "4" * 40)

    def test_watch_failure_removes_new_activation(self):
        self.installed()
        self.active.unlink()
        path = self.profile / "profile.json"
        original = path.read_bytes()
        self.watch.return_value = True

        def fail_watch(*args):
            self.assertTrue(self.active.exists())
            raise flow.Refused("WATCH_INSTALL_FAILED")

        self.service.side_effect = fail_watch

        def cli(*args):
            if args[0] == "setup":
                setup.save(path, dict(setup.private_json(path), updated=True))
            return self.cli(*args)

        with patch.object(flow, "runtime", return_value=cli):
            result = self.upgrade("--config", str(self.config), rc=1)
        self.assertEqual(result["code"], "WATCH_INSTALL_FAILED")
        self.assertFalse(self.active.exists())
        self.assertEqual(path.read_bytes(), original)

    def test_watch_failure_restores_active_and_profile_across_builds(self):
        before = self.installed()
        _, source, runtime = self.prepare_build_upgrade()
        self.watch.return_value = True
        self.service.side_effect = [flow.Refused("WATCH_INSTALL_FAILED"), None]

        with patch.object(flow, "runtime", side_effect=runtime):
            result = self.upgrade("--archive", str(self.archive), rc=1)
            self.assertEqual(result["code"], "WATCH_INSTALL_FAILED")
            self.assertEqual(self.active.read_bytes(), before)
            if os.name != "nt":
                for path in (self.active, self.profile / "profile.json"):
                    self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertTrue(runtime(flow.verify_release())("coordinate", "--op", "list")["active"])
            self.assertTrue(self.upgrade()["ready"])
            self.assertEqual(source(flow.verify_release()), "4" * 40)
            self.assertTrue(runtime(flow.verify_release())("coordinate", "--op", "list")["active"])
        self.assertEqual(self.service.call_count, 2)

    def test_active_work_blocks_runtime_switch(self):
        before = self.installed()
        self.install.update(activeRuns=1)
        self.assertEqual(self.upgrade("--no-active-t3-runs", rc=1)["code"], "FINISH_ACTIVE_RUNS_AND_RETRY")
        self.install.update(activeRuns=0, t3Runs="unknown", deferred=False)
        offline = self.upgrade(rc=1)
        self.assertEqual(offline["code"], "DEFERRED_T3_OFFLINE")
        self.assertIn("Confirm personally", offline["recovery"])
        self.assertIn("--no-active-t3-runs", offline["recovery"])
        self.assertEqual(self.active.read_bytes(), before)
        self.assertTrue(self.upgrade("--no-active-t3-runs")["ready"])

    def prepare_rules_upgrade(self):
        self.rules["flowVersion"] = "=1.6.0"
        before = self.installed()
        path = self.profile / "profile.json"
        setup.save(path, dict(setup.private_json(path), flow={"version": "1.6.0"}))
        self.rules["flowVersion"] = "=" + flow.VERSION
        return before

    def test_probe_uses_isolated_home_and_nonterminal_statuses(self):
        home = self.profile / "isolated t3"
        (home / "userdata").mkdir(parents=True)
        setup.save(self.profile / "profile.json", dict(paths=dict(t3Home=str(home))))
        with patch.object(setup.shutil, "which", return_value=str(self.root / "t3.exe")), \
                patch.object(setup.subprocess, "run") as run:
            run.side_effect = [Mock(stdout=b'[]'), Mock(stdout=b'[{"name":"other"}]'),
                               Mock(stdout=b'[{"workflow":"t3_multi_agent"}]')]
            self.assertEqual(setup.probe_t3_offline(self.profile), 1)
            for call, status in zip(run.call_args_list, ("running", "waiting", "paused")):
                self.assertEqual(call.args[0][1:], ["workflow", "list", "--json", "--status", status,
                                                   "--limit", "500", "--base-dir", str(home)])
                self.assertEqual(call.kwargs["env"]["T3CODE_HOME"], str(home))
            run.side_effect = setup.subprocess.TimeoutExpired("t3", 5)
            self.assertEqual(setup.probe_t3_offline(self.profile), "unknown")

    def test_upgrade_self_check_diagnoses_only_blocked_t3(self):
        before = self.prepare_rules_upgrade()
        review = self.upgrade(rc=1)
        self.fail_self_check = ["project.policy.FLOW_VERSION_MISMATCH"]
        for runs, code in (("unknown", "DEFERRED_T3_OFFLINE"), (2, "DEFERRED_ACTIVE_RUNS"),
                           (0, "SELF_CHECK_FAILED")):
            with self.subTest(runs=runs), patch.object(setup, "probe_t3_offline", return_value=runs) as probe:
                error = self.upgrade("--accept-rules", review["rulesDigest"], rc=1)
                probe.assert_called_once_with(self.profile)
                self.assertEqual(error["code"], code)
                if runs:
                    self.assertTrue(error["deferred"])
                    self.assertEqual(error["t3Runs"], runs)
                self.assertEqual("--no-active-t3-runs" in error["recovery"], runs == "unknown")
                self.assertEqual(self.active.read_bytes(), before)

    def test_deferred_install_preserves_flow_profile(self):
        before = self.prepare_rules_upgrade()
        review = self.upgrade(rc=1)
        for active, code in ((0, "DEFERRED_T3_OFFLINE"), (1, "DEFERRED_ACTIVE_RUNS")):
            self.install.update(deferred=True, t3Runs="unknown", activeRuns=active)
            error = self.upgrade("--accept-rules", review["rulesDigest"], rc=1)
            self.assertEqual(error["code"], code)
            self.assertTrue(error["deferred"])
            self.assertEqual(error["t3Runs"], "unknown")
            self.assertEqual("--no-active-t3-runs" in error["recovery"], not active)
            self.assertEqual(setup.previous(self.profile)[0], setup.fingerprint(self.rules))
            self.assertEqual(self.active.read_bytes(), before)

    @patch.object(setup, "probe_t3_offline", return_value="unknown")
    def test_interactive_offline_requires_separate_confirmation(self, probe):
        before = self.prepare_rules_upgrade()
        self.fail_self_check = ["project.policy.FLOW_VERSION_MISMATCH"]
        error = self.upgrade("--interactive", answers="y\nn\n", rc=1)
        self.assertEqual(error["code"], "DEFERRED_T3_OFFLINE")
        self.assertIn("t3Runs: unknown", self.messages)
        self.assertIn("Confirm personally", self.messages)
        self.assertNotIn("Accept telemetry delivery?", self.messages)
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("--no-active-t3-runs", self.calls[0])
        self.assertEqual(self.active.read_bytes(), before)
        self.calls.clear()
        self.assertTrue(self.upgrade("--interactive", answers="y\ny\nyes\nn\n")["ready"])
        self.assertEqual(self.calls[1], (*self.calls[0], "--no-active-t3-runs"))
        self.assertIn("Accept telemetry delivery?", self.messages)
        self.assertEqual(probe.call_count, 2)

    def test_replace_preserves_local_policy(self):
        self.prepare_rules_upgrade()
        path = self.profile / "profile.json"
        data = setup.private_json(path)
        local = dict(allowedPaths=["tools/checks/"], blockedPaths=["tools/checks/private/"],
                     snapshotPaths=["tests/"], allowedActions=["propose"], limits=dict(maxCalls=1, maxCostUsd=0))
        data["projects"][flow.PROJECT].update(local)
        setup.save(path, data)
        review = self.upgrade(rc=1)
        self.assertTrue(review["onlyFlowVersionChanged"])
        self.upgrade("--accept-rules", review["rulesDigest"], rc=1)
        updated = setup.private_json(path)["projects"][flow.PROJECT]
        self.assertEqual({k: updated[k] for k in local}, local)

    def test_unsupported_review_stops_before_confirmation(self):
        self.prepare_rules_upgrade()
        path = self.profile / "profile.json"
        data = setup.private_json(path)
        data["projects"][flow.PROJECT]["review"]["minReviewers"] = 2
        setup.save(path, data)
        report = self.upgrade("--interactive", answers="y", rc=1)
        self.assertEqual(report["code"], "REVIEW_LOCAL_RESTRICTIONS")
        self.assertFalse(report["onlyFlowVersionChanged"])
        self.assertEqual(report["effectiveReview"]["previous"]["minReviewers"], 2)
        self.assertEqual(report["effectiveReview"]["proposed"]["minReviewers"], 1)
        self.assertNotIn("Accept Team rules?", self.messages)
        self.assertFalse(self.calls)

    def test_version_change_and_separate_digests(self):
        self.rules["flowVersion"] = "=1.6.0"
        before = self.installed()
        self.rules["flowVersion"] = "=" + flow.VERSION
        review = self.upgrade(rc=1)
        self.assertTrue(review["onlyFlowVersionChanged"])
        self.assertEqual(review["status"], "consent_required")
        self.assertEqual(review["changedSections"], ["flowVersion"])
        self.assertFalse(self.calls)
        telemetry = self.upgrade("--accept-rules", review["rulesDigest"], rc=1)
        self.assertEqual(self.active.read_bytes(), before)
        self.assertTrue(self.upgrade("--accept-telemetry", telemetry["telemetryDigest"])["ready"])

    def test_suite_and_telemetry_changes_stop_activation(self):
        before = self.installed()
        self.suites["parallel-tests"]["timeoutMs"] += 1
        self.assertEqual(self.upgrade(rc=1)["changedSections"], ["testSuites"])
        self.suites["parallel-tests"]["timeoutMs"] -= 1
        self.enabled = False
        review = self.upgrade(rc=1)
        self.assertEqual(review["status"], "consent_required")
        self.assertIn("telemetryDigest", review)
        self.assertEqual(self.active.read_bytes(), before)
        self.assertFalse(any("enable" in c for c in self.calls))
        self.assertTrue(self.upgrade("--accept-telemetry", review["telemetryDigest"])["ready"])

    def test_interactive_requires_terminal_and_explicit_approvals(self):
        self.assertEqual(self.upgrade("--interactive", rc=1)["code"], "INTERACTIVE_TTY_REQUIRED")
        self.rules["flowVersion"] = "=1.6.0"
        before = self.installed()
        self.rules["flowVersion"] = "=" + flow.VERSION
        self.upgrade("--interactive", answers="n\n", rc=1)
        self.assertFalse(self.calls)
        self.assertEqual(self.active.read_bytes(), before)
        self.assertTrue(self.upgrade("--interactive", answers="yes\ny\nn\n")["ready"])
        for message in ("Only flowVersion changed", "Accept Team rules?", "Accept telemetry delivery?",
                        "Install/refresh login watch service?"):
            self.assertIn(message, self.messages)
        self.service.assert_not_called()

    def test_separate_reviews_retry_and_cached_activation(self):
        preview = self.invoke()
        self.assertFalse(preview["ready"])
        self.assertFalse(self.profile.exists())
        self.assertFalse(self.calls)
        self.invoke("--install-watch", error="WATCH_REQUIRES_TELEMETRY_CONSENT")
        self.invoke("--accept-rules", "x", error="REVIEW_RULES_AGAIN")
        consent = self.accept_rules()
        self.invoke("--accept-telemetry", "x", error="REVIEW_TELEMETRY_AGAIN")
        self.assertFalse(self.enabled)
        self.archive.unlink()
        self.verified = False
        self.invoke("--accept-telemetry", consent, error="TELEMETRY_PENDING")
        self.assertFalse(flow.settings())
        self.verified = True
        self.assertTrue(self.invoke("--accept-telemetry", consent)["ready"])
        self.service.assert_not_called()
        self.invoke("--accept-telemetry", consent, "--install-watch")
        self.service.assert_called_once()
        self.assertEqual(sum(c[:2] == ("telemetry", "enable") for c in self.calls), 1)
        self.assertEqual(flow.configured("T3_FLOW_PROFILE"), self.profile)
        self.assertEqual(flow.verify_release().parent, self.root)
        with patch.dict(os.environ, FLOW_HOME=""):
            with self.assertRaisesRegex(flow.Refused, "MISSING_FLOW_HOME"):
                flow.verify_release()
        (flow.verify_release() / "cli/main.ts").write_text("tampered")
        self.invoke(error="RUNTIME_MISMATCH")

    def test_telemetry_reinstalls_runtime_removed_after_rules_review(self):
        consent = self.accept_rules()
        installed = self.root / ("flow-" + self.data["manifestSha256"])
        shutil.rmtree(installed)

        self.assertTrue(self.invoke("--accept-telemetry", consent)["ready"])
        # The release staging directory is gone once the command returns.
        self.assertEqual(Path(setup.private_json(self.active)["FLOW_HOME"]), installed)
        self.assertEqual(flow.verify_release(), installed)
        self.assertEqual(setup.private_json(self.meta)["settingsPath"], str(self.config))

    def test_changes_invalidate_old_consent_without_erasing_history(self):
        consent = self.accept_rules()
        self.invoke("--accept-telemetry", consent)
        history = self.profile / "state/history"
        history.write_text("preserve")
        old_pin = setup.fingerprint(self.rules)
        self.rules["limits"]["maxCalls"] += 1
        self.invoke("--accept-telemetry", consent, error="REVIEW_RULES_AGAIN")
        update = self.invoke()
        self.assertEqual(update["previousRulesHash"], old_pin)
        self.assertEqual(update["changedSections"], ["limits"])
        self.fields.append("durationMs")
        review = self.invoke("--accept-rules", update["rulesDigest"])
        self.assertEqual(review["previousContract"]["fields"], ["eventId"])
        self.assertIn("fields", review["changedSections"])
        self.invoke("--accept-telemetry", consent, error="REVIEW_TELEMETRY_AGAIN")
        self.assertTrue(self.invoke("--accept-telemetry", review["telemetryDigest"])["ready"])
        self.assertEqual(history.read_text(), "preserve")

    def test_updater_requires_review_of_a_changed_registered_suite(self):
        self.accept_rules()
        self.suites["parallel-tests"]["timeoutMs"] += 1
        review = self.invoke()
        self.invoke("--accept-rules", review["rulesDigest"], error="REVIEW_CHANGED_TEST_SUITE")
        self.assertEqual(sum(c[0] == "setup" for c in self.calls), 1)

    def test_wrong_coordinator_identity_preserves_previous_connection(self):
        self.data["actor"] = "unexpected"
        consent = self.accept_rules()
        previous = dict(endpoint="https://previous.invalid", tokenFile="old")
        setup.save(self.profile / "coordinator.json", previous)
        self.invoke("--accept-telemetry", consent, error="ACTOR_MISMATCH")
        self.assertEqual(setup.private_json(self.profile / "coordinator.json"), previous)
        self.assertFalse(self.enabled)
        self.assertFalse(flow.settings())

    def test_archive_pins_and_unsafe_entries(self):
        self.data["archiveSha256"] = "0" * 64
        self.invoke(error="ARCHIVE_MISMATCH")
        self.package()
        self.data["manifestSha256"] = "0" * 64
        self.invoke(error="MANIFEST_MISMATCH")
        for name in ("../escape", "cli/MAIN.ts", "/absolute", "A:stream", "NUL"):
            self.package(name)
            self.invoke(error="UNSAFE_ARCHIVE")
        self.assertFalse(self.calls)

    def test_private_settings_and_https(self):
        for url in ("http://unsafe.invalid", "https://member@unsafe.invalid", "https://unsafe.invalid/api",
                    "http://127.0.0.1:8000"):
            self.data["receiver"] = url
            self.invoke(error="HTTPS_ORIGIN_REQUIRED")
        self.invoke("--allow-loopback")
        if os.name != "nt":
            Path(self.data["receiverTokenFile"]).chmod(0o644)
            self.invoke("--allow-loopback", error="PRIVATE_FILE_REQUIRED")
        self.assertFalse(self.calls)


@unittest.skipUnless(os.name == "nt", "Windows access control lists")
class WindowsAclTests(unittest.TestCase):
    def icacls(self, path, *args):
        subprocess.run(["icacls", str(path), *args], check=True, capture_output=True, timeout=60)

    def test_python_private_directories_pass_and_shared_ones_do_not(self):
        user = subprocess.run(["whoami"], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()
        with tempfile.TemporaryDirectory() as base:
            private = Path(base) / "private"
            private.mkdir(mode=0o700)
            token = private / "token"
            token.write_text("x")
            for path in (private, token):
                # An elevated shell creates files owned by the Administrators group, and a new owner
                # switches the owner-rights entry off. Set both as an ordinary shell leaves them.
                self.icacls(path, "/setowner", user)
                self.icacls(path, "/grant", "*S-1-3-4:F")
                self.assertEqual(setup.restricted(path), path)
                self.icacls(path, "/grant", "*S-1-1-0:R")  # Everyone
                with self.assertRaisesRegex(flow.Refused, "PRIVATE_ACL_REQUIRED"):
                    setup.restricted(path)


if __name__ == "__main__":
    unittest.main()
