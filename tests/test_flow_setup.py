"""Exercise first install and update using a generated package and an offline CLI double."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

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

            def git(*args, **kwargs):
                command = args[0]
                if "rev-parse" in command:
                    body = b"a" * 40
                elif command[-1].endswith("team.json"):
                    body = json.dumps(rules).encode()
                else:
                    body = json.dumps(answers).encode()
                return type("Result", (), {"stdout": body})()

            with patch.object(setup, "ROOT", root), patch.object(setup.subprocess, "run", side_effect=git):
                for version in ("=1.6.1", "~1.6.1", "~1.6.0", "^1.6.1", ">=1.6.1 <1.7.0"):
                    with self.subTest(version=version):
                        rules["flowVersion"] = version
                        team.write_text(json.dumps(rules), encoding="utf-8")
                        if version in ("=1.6.1", "~1.6.1"):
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
        self.suites = json.loads((ROOT / "docs/flow/setup.example.json").read_bytes())["testSuites"]
        stack.enter_context(patch.object(setup, "checkout", side_effect=lambda: (
            "a" * 40, self.rules, {"testSuites": self.suites.copy()})))
        stack.enter_context(patch.object(flow, "runtime", return_value=self.cli))
        self.service = stack.enter_context(patch.object(setup, "install_watch"))
        if os.name == "nt":
            # A test account may live under an inherited ACL. Keep host policy outside these fixtures.
            stack.enter_context(patch.object(setup, "restricted", side_effect=lambda p: p))

    def package(self, extra=None):
        files = {name: b"// test only" for name in flow.REQUIRED | {d + "/stub.ts" for d in flow.RUNTIME}}
        meta = dict(version=flow.VERSION, name="t3-multi-agent-workflow")
        files["flow.json"] = json.dumps(meta).encode()
        manifest = dict(**meta, schemaVersion=1, sourceSha="3" * 40,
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
            self.assertEqual("--replace" in args, (self.profile / "profile.json").exists())
            source = args[args.index("--answers") + 1]
            submitted = setup.private_json(source)["testSuites"]
            self.assertEqual(submitted, {} if "--replace" in args else self.suites)
            state = self.profile / "state"
            directory = state / "config/team" / flow.PROJECT
            directory.mkdir(parents=True, exist_ok=True)
            setup.save(directory / (pin + ".json"), self.rules)
            setup.save(self.profile / "profile.json", dict(installationId="local-id", testSuites=self.suites, paths=dict(stateDir=str(state)),
                       projects={flow.PROJECT: dict(mode="team", team=dict(rulesHash=pin))}))
            return {}
        if command == "coordinate":
            self.assertIn(args[1], ("doctor", "list"))
            return dict(rulesHash=pin, version=flow.VERSION, active=True, actor="fixture")
        self.assertEqual(command, "telemetry")
        if args[0] == "contract":
            return dict(projectId=flow.PROJECT, retentionDays=30, rulesHash=pin, fields=self.fields,
                        changes=dict(needsConsent=not self.enabled), teamRequiresDelivery=True)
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


if __name__ == "__main__":
    unittest.main()
