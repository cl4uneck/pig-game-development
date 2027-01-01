"""Offline regression tests with synthetic gate output only."""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from checks import unity_proof_privacy as privacy  # noqa: E402

SHA = "ab12" * 10
GATE = {
    "head": SHA, "dirty": False, "status": "fail", "exit_code": 1,
    "home": "/Users/Nébula",
    "project": r"D:\Users\Pixel Pilot\Work\game",
    "steps": [{"name": "editmode", "status": "fail", "tests": {"result": "Failed", "failed": 1},
               "commands": [{"argv": ["test", "-accessToken", "fake value", "--hubSessionId=hidden fake-hub",
                                      "--password", "fake-phrase", "--strict"],
                             "exit_code": 18, "error_code": "OPEN_BLOCKED_BY_DIALOG"}]}],
}
NUNIT = """<test-run total="2" passed="1" failed="1" result="Failed">
  <environment user="fake-account" machine-name="fake-device"/>
  <test-case name="Pig.Fails" result="Failed">
    <failure><message><![CDATA[Error <x> & /Users/MoonFox/work]]></message></failure>
    <output>MOONFOX &amp; pilot&#64;example.invalid</output>
  </test-case>
  <test-case name="Pig.Passes" result="Passed"/>
</test-run>"""
LOG = r"""Channel-LIC-MoOnFoX-35 | NÉBULA | PIXEL PILOT | cli_cloudcub | LIMEHOST | flightdeck
file:///Users/MoonFox/work C:\Users\Pixel Pilot\Work D:/Users/StarCat/Project
/home/SkyAnt/Work  \\sample-share\team\work
-ACCESStoken
fake-access
-hubSessionId <redacted by unity-gate>
--password="fake phrase" -serial 'fake serial' -username fake-login
"--accessToken", "fake-secret"
-password hidden,fake-suffix
Authorization: Bearer fake-auth
"D:\Local Directory\fake-project\game" '/scratch/tmp folder/fake-path'
Machine ID: fake-machine
Session Id: fake-session
contact pilot+qa@example.invalid
status fail exit 1
"""


class UnityProofPrivacyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "MoonFox"
        self.source.mkdir()
        self.dest = Path(tmp.name) / "public"
        for name in privacy.REQUIRED:
            data = json.dumps(GATE) if name == "gate.json" else NUNIT if name.endswith(".xml") else LOG
            (self.source / name).write_text(data, encoding="utf-8")
        self.enterContext(mock.patch.object(privacy.getpass, "getuser", return_value="CloudCub"))
        self.enterContext(mock.patch.object(privacy.socket, "gethostname", return_value="LimeHost.local"))

    def cli(self, action, code=0):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            actual = privacy.main([action, str(self.source), str(self.dest), "--name", "FlightDeck"])
        self.assertEqual(actual, code, output.getvalue())
        self.assertNotRegex(output.getvalue().lower(),
                            r"moonfox|fake|example|flightdeck|traceback|pixel|private|123456789012|ab12cd34ef56")

    def test_full_bundle_preserves_facts_and_source(self):
        (self.source / "editmode.junit.xml").write_text(
            '<testsuite tests="2" failures="1"><system-out>starcat SKYANT</system-out></testsuite>',
            encoding="utf-8")
        (self.source / "build").mkdir()
        (self.source / "build" / "private.log").write_bytes(b"private")
        (self.source / "extra.log").write_bytes(b"private")
        before = {p: p.read_bytes() for p in self.source.rglob("*") if p.is_file()}
        self.cli("prepare")
        self.cli("check")
        self.assertEqual(before, {p: p.read_bytes() for p in self.source.rglob("*") if p.is_file()})
        self.assertEqual({p.name for p in self.dest.iterdir()}, privacy.REQUIRED | {"editmode.junit.xml"})
        for path in self.dest.iterdir():
            self.assertNotRegex(path.read_text(encoding="utf-8").lower(),
                                r"moonfox|nébula|pixel|pilot|starcat|skyant|cloudcub|limehost|flightdeck|fake|"
                                r"users|/home|sample-share|example|[cd]:[\\/]")
        gate = json.loads((self.dest / "gate.json").read_bytes())
        for key in ("head", "dirty", "status", "exit_code"):
            self.assertEqual(gate[key], GATE[key])
        step = gate["steps"][0]
        self.assertEqual(step["status"], "fail")
        self.assertEqual(step["tests"], GATE["steps"][0]["tests"])
        command = step["commands"][0]
        self.assertEqual((command["exit_code"], command["error_code"]), (18, "OPEN_BLOCKED_BY_DIALOG"))
        self.assertEqual(command["argv"][-1], "--strict")
        root = ET.parse(self.dest / "editmode.xml").getroot()
        self.assertEqual(root.attrib, ET.fromstring(NUNIT).attrib)
        self.assertEqual([case.get("result") for case in root.iter("test-case")], ["Failed", "Passed"])
        self.assertIn("Error <x> &", root.findtext(".//message"))
        self.assertEqual(ET.parse(self.dest / "editmode.junit.xml").getroot().get("failures"), "1")
        self.assertIn(b"status fail exit 1", (self.dest / "Editor.log").read_bytes())

    def test_one_argument_per_line_masks_entire_value(self):
        log = self.source / "Editor.log"
        log.write_bytes(b"-password\nsynthetic SuffixMarker\n-batchmode\n--TOKEN\r\nfake value\r\n")
        self.cli("prepare")
        self.assertEqual((self.dest / log.name).read_bytes(), b"-password\n***\n-batchmode\n--TOKEN\r\n***\r\n")
        self.cli("check")

    def test_xml_only_home_names_are_removed_across_files(self):
        (self.source / "editmode.xml").write_text(
            '<test-run dir="D:\\Users\\Fake Pilot"><output>/Users/Fake&#70;ox</output>'
            '<output><![CDATA[/home/FakeCub]]></output>/Users/FakeTail</test-run>', encoding="utf-8")
        (self.source / "build.log").write_bytes(b"Channel-LIC-FaKeFoX-35 | FAKE PILOT | FakeCub | faketail")
        self.cli("prepare")
        self.assertEqual((self.dest / "build.log").read_bytes(), b"Channel-LIC-***-35 | *** | *** | ***")
        self.assertNotIn(b"fake", (self.dest / "editmode.xml").read_bytes().lower())
        self.cli("check")

    def test_xml_user_attribute_name_is_not_an_identity_leak(self):
        with (mock.patch.object(privacy.Path, "home", return_value=Path("C:/Users/user")),
              mock.patch.object(privacy.getpass, "getuser", return_value="user")):
            (self.source / "playmode.xml").write_text('<environment user="***"/>', encoding="utf-8")
            self.cli("prepare")
            self.cli("check")
            copy = self.dest / "playmode.xml"
            for leaked in ('<environment user="user"/>', '<environment note="user"/>',
                           '<environment>user</environment>'):
                with self.subTest(leaked=leaked):
                    copy.write_text(leaked, encoding="utf-8")
                    self.cli("check", 1)

    def test_xml_secret_patterns_in_names_are_rejected(self):
        path = self.source / "playmode.xml"
        original = path.read_text(encoding="utf-8")
        self.cli("prepare")
        # Split so no-secrets does not flag this file; the runtime strings are unchanged.
        for xml in ('<environment STEAM_' + 'PASSWORD="synthetic-example"/>',
                    '<Developer' + 'Data Value="synthetic-example"/>'):
            with self.subTest(xml=xml):
                path.write_text(xml, encoding="utf-8")
                self.cli("check", 1)
                other = self.dest
                self.dest = other.parent / "new-copy"
                self.cli("prepare", 1)
                self.assertFalse(self.dest.exists())
                self.dest = other
        path.write_text(original, encoding="utf-8")

    def test_same_spaced_path_is_hidden_across_the_entire_bundle(self):
        path = r"D:\Team Work\PrivateClient\game"
        gate = dict(GATE, project=path, argv=["test", "-projectPath", path, "--out=" + path, "--strict"])
        (self.source / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
        log = "editmode-Editor.log"
        (self.source / log).write_bytes(
            f"-projectPath\n{path}\n-logFile\r\n{path}\\Editor.log\r\n-batchmode\n".encode())
        (self.source / "editmode.xml").write_text(
            f'<test-suite type="Assembly" fullname="{path}\\Library\\ScriptAssemblies\\Tests.dll" '
            'result="Failed" failed="1"/>', encoding="utf-8")
        self.cli("prepare")
        for file in self.dest.iterdir():
            with self.subTest(file=file.name):
                self.assertNotIn(b"PrivateClient", file.read_bytes())
        copy = json.loads((self.dest / "gate.json").read_bytes())
        self.assertEqual(copy["project"], "***")
        self.assertEqual(copy["argv"], ["test", "-projectPath", "***", "--out=***", "--strict"])
        self.assertEqual((self.dest / log).read_bytes(), b"-projectPath\n***\n-logFile\r\n***\r\n-batchmode\n")
        suite = ET.parse(self.dest / "editmode.xml").getroot()
        self.assertEqual(suite.attrib, {"type": "Assembly", "fullname": "***", "result": "Failed", "failed": "1"})
        self.cli("check")
        # A copy produced by the old sanitizer must no longer pass verification.
        old_copy = (self.dest / log).read_bytes().replace(b"***", rb"*** Work\PrivateClient\game", 1)
        (self.dest / log).write_bytes(old_copy)
        self.cli("check", 1)

    def test_spaced_paths_in_log_messages_and_decoded_xml(self):
        (self.source / "build.log").write_bytes(
            b"project: /opt/Team Work/PrivateClient/game\n"
            b"-projectPath\n/ Team Work/PrivateClient\n"
            b"-logFile=\\\\share\\Team Work\\PrivateClient\\build.log\r\n"
            b'opened "/opt/Team Work/PrivateClient" ok\nstatus fail exit 1')
        (self.source / "playmode.junit.xml").write_bytes(
            b'<testsuite tests="2" failures="1" file="file:///Team&#32;Work/PrivateClient&#10;Suffix.xml">'
            b'<system-out><![CDATA[loaded: / Team Work/PrivateClient/game\nfailed 1]]></system-out></testsuite>')
        self.cli("prepare")
        self.assertEqual((self.dest / "build.log").read_bytes(),
                         b"project: ***\n-projectPath\n***\n-logFile=***\r\nopened *** ok\nstatus fail exit 1")
        suite = ET.parse(self.dest / "playmode.junit.xml").getroot()
        self.assertEqual(suite.attrib, {"tests": "2", "failures": "1", "file": "***"})
        self.assertEqual(suite.findtext("system-out"), "loaded: ***\nfailed 1")
        self.cli("check")

    def test_path_masking_preserves_secret_boundaries(self):
        (self.source / "Editor.log").write_bytes(
            b'-password "fake Suffix /opt/Team Work" -batchmode\n'
            b"-license D:\\Team Work\\PrivateClient\n"
            b"-logFile\n//share/Team Work/PrivateClient\npassed / failed: 1 / 1")
        self.cli("prepare")
        self.assertEqual((self.dest / "Editor.log").read_bytes(),
                         b"-password *** -batchmode\n-license ***\n-logFile\n***\npassed / failed: 1 / 1")
        self.cli("check")

    def test_licensing_values_and_truncated_prefixes_are_masked(self):
        # Synthetic values only: the shape follows Unity licensing messages, the content is made up.
        log = (b"[Licensing::Module] Successfully updated the access token FaKe0Tok42...\n"
               b"[Licensing::Module] Successfully updated the access token\n"
               b"[Licensing::Client] Successfully resolved entitlement details\n"
               b"Activation token FaKe1Act77\r\n"
               b"Activation token: 'fake act value'\n"
               b"License serial FAKE-SER1-AL22-ZZ99\n"
               b"License serial=FAKE-SER2\n"
               b"Serial number: FAKE-SN-1234 (synthetic)\n"
               b"license key fakekeyonly\xe2\x80\xa6\n"
               b"LICENSE_KEY \"fake key 7\"\n"
               b"access token:\n[Licensing::Client] Connected\n"
               b"License serial:\r\n-batchmode\n"
               b"UNITY_LICENSE_KEY FaKe2Key88\n"
               b'"--access-token"\n"fake quoted value"\n')
        (self.source / "Editor.log").write_bytes(log)
        self.cli("prepare")
        self.assertEqual((self.dest / "Editor.log").read_bytes(),
                         b"[Licensing::Module] Successfully updated the access token ***\n"
                         b"[Licensing::Module] Successfully updated the access token\n"
                         b"[Licensing::Client] Successfully resolved entitlement details\n"
                         b"Activation token ***\r\n"
                         b"Activation token: ***\n"
                         b"License serial ***\n"
                         b"License serial=***\n"
                         b"Serial number: *** (synthetic)\n"
                         b"license key ***\n"
                         b"LICENSE_KEY ***\n"
                         b"access token:\n[Licensing::Client] Connected\n"
                         b"License serial:\r\n-batchmode\n"
                         b"UNITY_LICENSE_KEY ***\n"
                         b'"--access-token"\n***\n')
        self.cli("check")
        # Repeatable: a second prepare from the same source writes the same bytes.
        first = {p.name: p.read_bytes() for p in self.dest.iterdir()}
        self.dest = self.dest.parent / "second"
        self.cli("prepare")
        self.assertEqual(first, {p.name: p.read_bytes() for p in self.dest.iterdir()})
        cleaned = (self.dest / "Editor.log").read_text(encoding="utf-8")
        identity = privacy.identities({}, [])
        self.assertEqual(privacy.clean_file("Editor.log", cleaned, identity), cleaned)

    def test_licensing_values_in_xml_and_json_are_masked(self):
        gate = dict(GATE, note="Successfully updated the access token FaKe0Tok42...")
        (self.source / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
        (self.source / "playmode.xml").write_text(
            '<test-run result="Passed"><output>Activation token FaKe1Act77\nlicense key: '
            'FAKE-KEY-9</output><property name="info" value="License serial FAKE-SER1"/></test-run>',
            encoding="utf-8")
        self.cli("prepare")
        self.assertEqual(json.loads((self.dest / "gate.json").read_bytes())["note"],
                         "Successfully updated the access token ***")
        root = ET.parse(self.dest / "playmode.xml").getroot()
        self.assertEqual(root.findtext("output"), "Activation token ***\nlicense key: ***")
        self.assertEqual(root.find("property").get("value"), "License serial ***")
        self.cli("check")

    def test_check_detects_residual_licensing_values(self):
        self.cli("prepare")
        log = self.dest / "Editor.log"
        original = log.read_bytes()
        for leak in [b"updated the access token FaKe0Tok42...", b"Activation token FaKe1Act77",
                     b"Serial number FAKE-SN-1234", b"license key: FAKE-KEY-9", b"License serial ***-SER1"]:
            with self.subTest(leak=leak):
                log.write_bytes(original + leak + b"\n")
                self.cli("check", 1)
        log.write_bytes(original)
        self.cli("check")

    def test_values_after_a_kept_word_fail_closed(self):
        # The sanitizer keeps ordinary words. A value-like token behind one is refused, not written.
        for line in (b"Activation token for FAKE1ACT77 ok",
                     b"License serial is FakeSer123456"):
            with self.subTest(line=line):
                (self.source / "build.log").write_bytes(line)
                self.cli("prepare", 1)
                self.assertFalse(self.dest.exists())

    def test_review_1474_regressions(self):
        # Flag on the line after an empty label, cut or dotted values, and the kept negation.
        cases = {
            b"access token:\n-password=FakePwd1234\n": b"access token:\n-password=***\n",
            b"access token:\r\n-password=FakePwd1234\r\n": b"access token:\r\n-password=***\r\n",
            b'access token:\n"fakekeyonly\xe2\x80\xa6"\n': b"access token:\n***\n",
            b"Access token:\nFaKe0Tok42.AbCd...\n": b"Access token:\n***\n",
            b"Successfully updated the access token for user with FaKe0Tok42...\n":
                b"Successfully updated the access token for user with ***\n",
            b"License key: not found\n": b"License key: not found\n",
            b"Access token: not available\n": b"Access token: not available\n",
            b"Serial number: missing\n": b"Serial number: missing\n",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                (self.source / "build.log").write_bytes(raw)
                self.cli("prepare")
                self.assertEqual((self.dest / "build.log").read_bytes(), expected)
                self.cli("check")
                shutil.rmtree(self.dest)

    def test_check_rejects_same_open_value_in_source_and_copy(self):
        self.cli("prepare")
        for raw in (b"access token:\n-password=FakePwd1234\n", b'access token:\n"fakekeyonly\xe2\x80\xa6"\n',
                    b"updated the access token for user with FaKe0Tok42...\n",
                    b"-password missing.1234\n", b"-password invalid\r\n",
                    b'Successfully updated the access token for user with "fakekeyonly\xe2\x80\xa6"\r\n',
                    b"access token:\n-password bob\n", b"Access token:\r\nFaKe0Tok42.AbCd\r\n",
                    b"Successfully updated the access token for user with FaKe0Tok42\n",
                    b"Access token:\n\nfakekeyonly\n",
                    b"Serial number=\r\nFakeKeyOnly (synthetic)\r\n"):
            with self.subTest(raw=raw):
                (self.source / "build.log").write_bytes(raw)
                (self.dest / "build.log").write_bytes(raw)
                self.cli("check", 1)

    def roundtrip(self, container, text, code=0):
        """Put text into Editor.log, an XML attribute or a gate.json string; return the copy's text."""
        path = self.source / container
        original = path.read_bytes()
        if self.dest.exists():
            shutil.rmtree(self.dest)
        if container == "playmode.xml":
            root = ET.Element("test-run", result="Passed")
            ET.SubElement(root, "property", name="info", value=text)
            path.write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")
        elif container == "gate.json":
            path.write_text(json.dumps(dict(GATE, note=text)), encoding="utf-8")
        else:
            path.write_bytes(text.encode("utf-8"))
        try:
            self.cli("prepare", code)
            if code:
                self.assertFalse(self.dest.exists())
                return None
            self.cli("check")
            data = (self.dest / container).read_bytes()
            if container == "playmode.xml":
                return ET.fromstring(data).find("property").get("value")
            if container == "gate.json":
                gate = json.loads(data)
                self.assertEqual({k: gate[k] for k in ("head", "status", "exit_code")},
                                 {k: GATE[k] for k in ("head", "status", "exit_code")})
                return gate["note"]
            return data.decode("utf-8")
        finally:
            path.write_bytes(original)

    CONTAINERS = ("Editor.log", "playmode.xml", "gate.json")

    def test_review_1474_followup_values_are_hidden(self):
        # Synthetic values only. Each case left the value open with prepare and check returning 0.
        masked = {
            "-password missing.1234{nl}": "-password ***{nl}",
            "-password invalid{nl}": "-password ***{nl}",
            "--password=none{nl}": "--password=***{nl}",
            "password: missing{nl}": "password: ***{nl}",
            "Bearer invalid{nl}": "Bearer ***{nl}",
            "-accessToken=invalid{nl}": "-accessToken=***{nl}",
            "License key: invalid.1234{nl}": "License key: ***{nl}",
            "Access token:{nl}missing.1234{nl}": "Access token:{nl}***{nl}",
            "access token:{nl}-password bob{nl}": "access token:{nl}-password ***{nl}",
            'access token:{nl}-password "my secret"{nl}': "access token:{nl}-password ***{nl}",
            "access token:{nl}{nl}-password=FakePwd1234{nl}": "access token:{nl}{nl}-password=***{nl}",
            "Access token:{nl}FaKe0Tok42.AbCd{nl}": "Access token:{nl}***{nl}",
            "Access token:{nl}eyJhbGciOi.eyJzdWIi.SflKxwRJ{nl}": "Access token:{nl}***{nl}",
            "Access token:{nl}{nl}  FaKe0Tok42.AbCd (synthetic){nl}": "Access token:{nl}{nl}  *** (synthetic){nl}",
            'Successfully updated the access token for user with "fakekeyonly\u2026"{nl}':
                "Successfully updated the access token for user with ***{nl}",
            "Successfully updated the access token for user with 'FaKe0Tok42...'{nl}":
                "Successfully updated the access token for user with ***{nl}",
        }
        # A value behind kept words cannot be told from a message reliably: refuse the bundle.
        refused = ("Successfully updated the access token for user with FaKe0Tok42{nl}",
                   "Successfully updated the access token for user with FaKe0Tok42.AbCd{nl}",
                   "Activation token was refreshed for the user with id 123456789{nl}",
                   "access token:{nl}for user with FaKe0Tok42{nl}")
        for container in self.CONTAINERS:
            for nl in ("\n", "\r\n"):
                for raw, expected in masked.items():
                    with self.subTest(container=container, nl=nl, raw=raw):
                        self.assertEqual(self.roundtrip(container, raw.format(nl=nl)), expected.format(nl=nl))
                for raw in refused:
                    with self.subTest(container=container, nl=nl, raw=raw):
                        self.roundtrip(container, raw.format(nl=nl), code=1)

    def test_review_1474_diagnostics_and_names_are_kept(self):
        kept = ("License key: not found{nl}",
                "License key: invalid{nl}",
                "Access token: INVALID{nl}",
                "License serial: invalid.{nl}",
                "Access token:{nl}invalid{nl}",
                "Access token: not available{nl}",
                "[Licensing::Client] Unity.Licensing.Client started{nl}",
                "[Licensing::Module] Successfully updated the access token{nl}Unity.Licensing.Client: connected{nl}",
                "access token:{nl}[Licensing::Client] Connected{nl}",
                "License serial:{nl}-batchmode{nl}",
                "Serial number:{nl}{nl}Not available{nl}",
                "License serial:{nl}Checking license... done{nl}",
                "Serial number:{nl}Error 401 while validating{nl}",
                "License serial:{nl}Re-trying connection in 5s...{nl}",
                "Refreshing access token for user... ok{nl}",
                "status fail exit 1{nl}")
        for container in self.CONTAINERS:
            for nl in ("\n", "\r\n"):
                for raw in kept:
                    with self.subTest(container=container, nl=nl, raw=raw):
                        self.assertEqual(self.roundtrip(container, raw.format(nl=nl)), raw.format(nl=nl))

    def test_long_lines_stay_fast_and_repeatable(self):
        # About 1 MB per line. Backtracking regular expressions took minutes or hours on these.
        size = 1 << 20
        identity = privacy.identities({}, [])
        lines = {
            "dots after a kept word": "access token for " + "." * size + "x\n",
            "spaces after a label": "access token" + " " * size + "x\n",
            "spaces before a diagnostic": "License key:" + " " * size + "not found\n",
            "blank lines after a label": "access token:" + "\n" * size + "FaKe0Tok42.AbCd\n",
            "dotted value": "Access token:\n" + "Ab1." * (size // 4) + "\n",
            "hyphen groups": "License serial:\r\n" + "AB12-" * (size // 5) + "\r\n",
            "many labels": "access token: " * (size // 14) + "\n",
            "secret key": "password" + " " * size + "\n",
        }
        for name, text in lines.items():
            with self.subTest(name=name):
                start = time.monotonic()
                cleaned = privacy.clean_file("Editor.log", text, identity)
                privacy.licensing_residual(cleaned)
                self.assertEqual(privacy.clean_file("Editor.log", cleaned, identity), cleaned)
                self.assertLess(time.monotonic() - start, 10)
                self.assertNotIn("FaKe0Tok42", cleaned)
                self.assertNotIn("Ab1.Ab1", cleaned)

    def test_next_line_licensing_values_are_masked_with_lf_and_crlf(self):
        # Synthetic values only: continuous alphanumeric and hyphen-grouped values on the next line.
        log = (
            b"License serial:\nFAKE-SER1-AL22-ZZ99\n"
            b"License serial:\r\nAB12CD34EF56\r\n"
            b"Serial number:\n123456789012\n"
            b"Serial number:\r\n  FAKE-SN-1234 (synthetic)\r\n"
            b"License serial:   \nABCD-EFGH-IJKL-MNOP\n"
            b"Serial number=\r\nFAKESERIALKEY\r\n"
            b"access token:\nFaKe0Tok42...\n"
            b"License serial:\n\"FAKE-QUOT-5678\"\n"
            b"License serial:\nSerial number:\nFAKE-NEST-9012\n"
        )
        (self.source / "Editor.log").write_bytes(log)
        self.cli("prepare")
        self.assertEqual(
            (self.dest / "Editor.log").read_bytes(),
            b"License serial:\n***\n"
            b"License serial:\r\n***\r\n"
            b"Serial number:\n***\n"
            b"Serial number:\r\n  *** (synthetic)\r\n"
            b"License serial:   \n***\n"
            b"Serial number=\r\n***\r\n"
            b"access token:\n***\n"
            b"License serial:\n***\n"
            b"License serial:\nSerial number:\n***\n",
        )
        self.cli("check")
        cleaned = (self.dest / "Editor.log").read_text(encoding="utf-8")
        identity = privacy.identities({}, [])
        self.assertEqual(privacy.clean_file("Editor.log", cleaned, identity), cleaned)

    def test_next_line_licensing_values_in_xml_and_json_are_masked(self):
        gate = dict(GATE, note="License serial:\r\nFAKE-JSON-1234")
        (self.source / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
        (self.source / "playmode.xml").write_text(
            '<test-run result="Passed"><output>Serial number:\nAB12CD34EF56</output></test-run>',
            encoding="utf-8",
        )
        self.cli("prepare")
        self.assertEqual(json.loads((self.dest / "gate.json").read_bytes())["note"], "License serial:\r\n***")
        root = ET.parse(self.dest / "playmode.xml").getroot()
        self.assertEqual(root.findtext("output"), "Serial number:\n***")
        self.cli("check")

    def test_check_rejects_unmasked_next_line_values_and_fails_closed(self):
        self.cli("prepare")
        log = self.dest / "Editor.log"
        original = log.read_bytes()
        for leak in (
            b"License serial:\nFAKE-SER1-AL22-ZZ99\n",
            b"License serial:\r\nAB12CD34EF56\r\n",
            b"Serial number:\n123456789012\n",
            b"Serial number:\r\nFAKE-SN-1234\r\n",
        ):
            with self.subTest(leak=leak):
                log.write_bytes(original + leak)
                self.cli("check", 1)
        log.write_bytes(original)
        self.cli("check")

        # Even if both source and dest hold the unmasked next-line leak, check must reject it.
        for leak in (
            b"License serial:\nFAKE-SER1-AL22-ZZ99\n",
            b"Serial number:\r\nAB12CD34EF56\r\n",
            b"Serial number:\n123456789012\n",
        ):
            with self.subTest(both_unmasked=leak):
                self.assertTrue(privacy.licensing_residual(leak.decode("utf-8")))
                (self.source / "Editor.log").write_bytes(leak)
                log.write_bytes(leak)
                self.cli("check", 1)

        # Value preceded by an ordinary word on the next line must fail closed in both prepare and check.
        for residual in (
            b"License serial:\nis FakeSer123456\n",
            b"Serial number:\r\nvalue FAKE-SN-1234\r\n",
            b"Serial number:\nis 123456789012\n",
            b"License serial:\nfor FaKe0Tok42...\n",
        ):
            with self.subTest(residual=residual):
                (self.source / "build.log").write_bytes(residual)
                other = self.dest
                self.dest = other.parent / "blocked-copy"
                self.cli("prepare", 1)
                self.assertFalse(self.dest.exists())
                self.dest = other
                self.cli("check", 1)

        (self.source / "gate.json").write_text(
            json.dumps(dict(GATE, note="License serial:\nis FakeSer123456")),
            encoding="utf-8",
        )
        other = self.dest
        self.dest = other.parent / "blocked-json"
        self.cli("prepare", 1)
        self.assertFalse(self.dest.exists())
        self.dest = other
        self.cli("check", 1)

    def test_next_line_ordinary_diagnostics_are_not_absorbed(self):
        log = (
            b"License serial:\n[Licensing::Client] Connected\n"
            b"License serial:\r\n-batchmode\r\n"
            b"License serial:\n  -batchmode\n"
            b"Serial number:\n--strict\n"
            b"Serial number:\r\nNot available\r\n"
            b"License serial:\nWARNING: license not found\n"
            b"License serial:\nChecking license... done\n"
            b"Serial number:\r\nChecking license... done\r\n"
            b"Serial number:\nError 401 while validating\n"
            b"Serial number:\r\nError 401 while validating\r\n"
            b"License serial:\nRe-trying connection in 5s...\n"
            b"License serial:\r\nRe-trying connection in 5s...\r\n"
            b"Serial number:\r\n2026-12-16 12:00:00 [Licensing] ok\r\n"
            b"License serial:\n2026-12-16T22:10:12Z [Licensing] ok\n"
            b"License serial:\nNullReferenceException: missing\n"
            b"License serial:\nSerial number: ***\n"
            b"Access token\nChecking license... done\n"
            b"Successfully updated the access token\r\nRe-trying connection in 5s...\r\n"
            b"Serial number\nError 401 while validating\n"
            b"Serial number:\n\n"
            b"[Licensing::Client] status fail exit 1\n"
        )
        self.assertFalse(privacy.licensing_residual(log.decode("utf-8")))
        (self.source / "build.log").write_bytes(log)
        self.cli("prepare")
        self.assertEqual((self.dest / "build.log").read_bytes(), log)
        self.cli("check")

    def test_any_word_after_an_announced_value_is_masked(self):
        # "<phrase>:" / "<phrase>=" masks standalone values and CamelCase tokens with notes, while
        # preserving recognizable multi-word diagnostic phrases (both LF and CRLF) and idempotency.
        log = (b"License serial:\nChecking license... done\n"
               b"Serial number:\r\nError 401 while validating\r\n"
               b"License serial:\nRe-trying connection in 5s...\n"
               b"Access token:\n\nfakekeyonly\n"
               b"Access token:\r\nfakekeyonly\r\n"
               b"License serial:\n\"fakekeyonly\"\n"
               b"Serial number:\r\n'fakekeyonly'\r\n"
               b"Serial number=\r\nFakeKeyOnly (synthetic)\r\n"
               b"Access token:\nFakeTokenValue\n")
        expected = (b"License serial:\nChecking license... done\n"
                    b"Serial number:\r\nError 401 while validating\r\n"
                    b"License serial:\nRe-trying connection in 5s...\n"
                    b"Access token:\n\n***\n"
                    b"Access token:\r\n***\r\n"
                    b"License serial:\n***\n"
                    b"Serial number:\r\n***\r\n"
                    b"Serial number=\r\n*** (synthetic)\r\n"
                    b"Access token:\n***\n")
        (self.source / "build.log").write_bytes(log)
        self.cli("prepare")
        self.assertEqual((self.dest / "build.log").read_bytes(), expected)
        self.cli("check")
        cleaned = (self.dest / "build.log").read_text(encoding="utf-8")
        identity = privacy.identities({}, [])
        self.assertEqual(privacy.clean_file("build.log", cleaned, identity), cleaned)

    def test_ordinary_licensing_diagnostics_are_unchanged(self):
        log = (b"[Licensing::Client] Successfully resolved entitlement details\n"
               b"[Licensing::Module] Successfully updated the access token\n"
               b"Activation token expired.\n"
               b"Activation token (refresh) scheduled\n"
               b"Checking license key... done\n"
               b"License key was not found, retrying in 5s...\n"
               b"License key expires 2027-01-01\n"
               b"Serial number is invalid\n"
               b"Refreshing access token for user... ok\n"
               b"Access tokens are cached\n"
               b"status fail exit 1\n")
        (self.source / "build.log").write_bytes(log)
        self.cli("prepare")
        self.assertEqual((self.dest / "build.log").read_bytes(), log)
        self.cli("check")

    def test_xml_path_in_result_fails_before_write(self):
        (self.source / "editmode.xml").write_bytes(b'<test-run result="D:/Team Work/PrivateClient"/>')
        self.cli("prepare", 1)
        self.assertFalse(self.dest.exists())

    def test_xml_identity_conflicting_with_gate_fact_fails_before_write(self):
        (self.source / "editmode.xml").write_bytes(b"<test-run><output>/Users/fail</output></test-run>")
        self.cli("prepare", 1)
        self.assertFalse(self.dest.exists())

    def test_check_rejects_each_leak_and_any_changed_fact_without_echoing(self):
        self.cli("prepare")
        log = self.dest / "build.log"
        original = log.read_bytes()
        for leak in [b"mOoNfoX", b"Pixel PILOT", b"/Users/MoonFox", b"fake@example.invalid", b"-serial fake"]:
            with self.subTest(leak=leak):
                log.write_bytes(original + leak)
                self.cli("check", 1)
                self.assertEqual(log.read_bytes(), original + leak)
        log.write_bytes(original)
        gate = self.dest / "gate.json"
        data = gate.read_bytes()
        for old, new in [(SHA.encode(), b"0" * 40), (b'"fail"', b'"pass"'), (b'"exit_code": 1', b'"exit_code": 0')]:
            gate.write_bytes(data.replace(old, new))
            self.cli("check", 1)
        gate.write_bytes(data)
        extra = self.dest / "private.log"
        extra.touch()
        self.cli("check", 1)
        extra.unlink()
        log.unlink()
        self.cli("check", 1)

    def test_invalid_input_fails_before_writing(self):
        malformed = json.dumps(dict(GATE, argv=["-password", {"fake": "private"}])).encode()
        for name, bad in [("gate.json", malformed), ("gate.json", b'{"private":fake}'), ("editmode.xml", b"<private>"),
                          ("build.log", b"\xff"), ("Editor.log", b"gh" + b"p_" + b"x" * 35)]:
            with self.subTest(name=name):
                path = self.source / name
                old = path.read_bytes()
                path.write_bytes(bad)
                self.cli("prepare", 1)
                self.assertFalse(self.dest.exists())
                path.write_bytes(old)
        (self.source / "playmode.xml").unlink()
        self.cli("prepare", 1)

    def test_no_overwrite_or_nested_output(self):
        self.dest.mkdir()
        (self.dest / "private").write_bytes(b"keep")
        self.cli("prepare", 1)
        self.assertEqual((self.dest / "private").read_bytes(), b"keep")
        self.dest = self.source
        self.cli("prepare", 1)
        self.dest = self.source / "copy"
        self.cli("prepare", 1)
        self.assertFalse(self.dest.exists())

    def test_no_symlinks(self):
        link = self.source / "editmode.junit.xml"
        try:
            link.symlink_to(self.source / "editmode.xml")
        except OSError:
            self.skipTest("symlinks unavailable")
        self.cli("prepare", 1)
        link.unlink()
        self.cli("prepare")
        log = self.dest / "Editor.log"
        log.unlink()
        log.symlink_to(self.dest / "build.log")
        self.cli("check", 1)

    def test_prefixed_ip_ipv6_and_darwin_computer_name(self):
        log_text = (
            "ip_192.168.1.170 host=fe80::1a2b:3c4d:5e6f:7890 "
            "ula=fd12:3456::1 computer=MacBook Pro\u00a0— Серафим local=PigMac-Local\n"
        )
        (self.source / "Editor.log").write_text(log_text, encoding="utf-8")
        (self.source / "editmode.xml").write_text(
            '<test-run result="Passed"><msg>node_192.168.1.170 fe80::1234:5678:9abc:def0</msg></test-run>',
            encoding="utf-8",
        )

        def fake_run(cmd, **_kwargs):
            key = cmd[-1]
            values = {"LocalHostName": "PigMac-Local\n", "ComputerName": "MacBook Pro\u00a0— Серафим\n"}
            return mock.Mock(returncode=0, stdout=values.get(key, ""))

        with (mock.patch.object(privacy.sys, "platform", "darwin"),
              mock.patch("subprocess.run", side_effect=fake_run)):
            self.cli("prepare")
            cleaned_log = (self.dest / "Editor.log").read_text(encoding="utf-8")
            cleaned_xml = (self.dest / "editmode.xml").read_text(encoding="utf-8")
            for leaked in ("192.168.1.170", "fe80::", "fd12:3456::1", "MacBook Pro", "PigMac-Local"):
                self.assertNotIn(leaked, cleaned_log)
                self.assertNotIn(leaked, cleaned_xml)
            self.assertIn("ip_***", cleaned_log)
            self.assertIn("node_***", cleaned_xml)

        # Residual check must reject leaked IP/IPv6 even if clean_file fails to mask them.
        for leaked in ("ip_192.168.1.170", "fe80::1234:5678:9abc:def0"):
            with self.subTest(leaked=leaked):
                (self.source / "Editor.log").write_text(leaked + "\n", encoding="utf-8")
                with mock.patch.object(privacy, "clean_file", side_effect=lambda _n, r, _i: r):
                    with self.assertRaises(privacy.Unsafe):
                        privacy.process(self.source, self.dest.parent / "residual", [], prepare=True)


if __name__ == "__main__":
    unittest.main()
