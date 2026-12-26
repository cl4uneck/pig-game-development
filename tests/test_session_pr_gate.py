import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import session_pr_gate as gate


class Fake:
    def __init__(self):
        self.calls = []

    def api(self, method, path, fields=None, paginate=True):
        self.calls.append((path, fields))
        if path.endswith("/git/ref/heads/session-logs"):
            return 404, {}, {}
        if path.endswith("/git/ref/heads/main"):
            return 200, {"object": {"sha": "a" * 40}}, {}
        if path.endswith("/commits"):
            return 200, [{"sha": "b" * 40}], {}
        if path.endswith("/pulls"):
            return 200, [{"merged_at": "2026-01-02T00:00:00Z", "base": {"ref": "main"}}], {}
        if "/git/commits/" in path:
            return 200, {"tree": {"sha": "a" * 40}}, {}
        if "/git/trees/" in path:
            entries = [{"path": name, "mode": mode, "type": kind, "sha": "b" * 40, "size": 3}
                       for name, mode, kind in (("logs", "040000", "tree"), ("sessions", "040000", "tree"),
                                                ("2026-01-03_person_M1_abcdef.json", "100644", "blob"))]
            return 200, {"tree": entries, "truncated": False}, {}
        return 200, {"type": "file", "encoding": "base64", "content": base64.b64encode(b"log").decode()}, {}


class GateTests(unittest.TestCase):
    def setUp(self):
        self.gh = Fake()
        self.pr = {"author": "person", "author_type": "User", "created_at": "2026-01-03T00:00:00Z",
                   "body": 'Session-ID: 2026-01-03_person_M1_abcdef'}
        self.log = {"contributor": "person", "finished_at": "2026-01-03T01:00:00Z"}

    def check(self, **kwargs):
        return gate.check(self.gh, "o/r", "a" * 40, "2026-01-02T00:00:00Z", self.pr, **kwargs)

    def test_relay_field_ignores_examples_and_detects_ambiguity(self):
        examples = "> Relay-Author: quoted\n````md\n```\nRelay-Author: x\n````\n  ~~~\nRelay-Author: y\n~~~\n"
        self.assertIsNone(gate.relay_author(examples))
        self.assertEqual(gate.relay_author(examples + "Relay-Author:  Foo-Bar  \r\n"), "Foo-Bar")
        for field in ("Relay-Author: ", "Relay-Author: x\nRelay-Author: x", "Relay-Author:\nRelay-Author: y"):
            self.assertEqual(gate.relay_author(field), "")

    def test_humans_file(self):
        with patch.object(gate.review_policy, "load_humans", return_value={"trusted"}):
            self.assertEqual(gate.load_humans(), {"trusted"})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "team"
            path.write_text(" # comment\n\n Alice  # lead\n Bob\nalice\n", encoding="utf-8")
            self.assertEqual(gate.load_humans(path), {"alice", "bob"})

    def test_relay_requires_distinct_team_members(self):
        for author, field in (("person", "PERSON"), ("other", "outsider"), ("outsider", "person"),
                              ("other", ""), ("other", "person\nRelay-Author: person")):
            self.pr.update(author=author, body=f"Relay-Author: {field}")
            with self.subTest(author=author, field=field):
                self.assertEqual(self.check(humans={"person", "other"}), "invalid_relay_author")
        self.assertFalse(self.gh.calls)

    def test_relay_author_and_inclusive_window(self):
        self.pr["author"] = "Publisher"
        self.pr["body"] += "\nRelay-Author: PERSON"
        with patch.object(gate, "load_humans", return_value={"publisher", "person"}), \
                patch.object(gate.validator, "validate_publication", return_value=self.log):
            for stamp in ("2025-12-31T02:00:00+02:00", "2026-01-02T23:00:00Z", "2026-01-04T00:00:00Z"):
                self.log["finished_at"] = stamp
                self.assertEqual(self.check(), "accepted")
            self.log["contributor"] = "Publisher"
            self.assertEqual(self.check(), "author_mismatch")
            self.log["contributor"] = "person"
            for stamp in ("2025-12-30T23:59:59Z", None, "invalid", "2026-01-03"):
                self.log["finished_at"] = stamp
                self.assertEqual(self.check(), "old_publication")

    def test_inline_code_does_not_hide_relay_fields(self):
        body = "```inline```\nRelay-Author: person\nSession-ID: abc"
        self.assertEqual(gate.relay_author(body), "person")
        self.assertEqual(gate.session_id(body), "abc")

    def test_invalid_finish_does_not_mask_schema_or_credentials(self):
        self.pr["body"] += "\nRelay-Author: other"
        valid = dict(schema_version=2, date="2026-01-03", contributor="person", milestone="M1",
                     session_id="2026-01-03_person_M1_abcdef", swarm={"stop_reason": "done"},
                     started_at="2026-01-03T00:00:00Z", t3={"status": "not_installed"})
        for data in (valid, dict(valid, finished_at="invalid")):
            with patch.object(gate, "_publication", return_value=json.dumps(data).encode()):
                self.assertEqual(self.check(humans={"other", "person"}), "old_publication")
            for change in (dict(schema_version=1), dict(note="token=placeholder"), dict(t3={})):
                with patch.object(gate, "_publication", return_value=json.dumps({**data, **change}).encode()):
                    self.assertEqual(self.check(humans={"other", "person"}), "invalid_publication")

    def test_plain_pr_never_needs_team_or_receives_relay_grace(self):
        self.pr["body"] += "\n~~~\nRelay-Author: someone\n~~~"
        with patch.object(gate, "load_humans", side_effect=AssertionError), \
                patch.object(gate.validator, "validate_publication", return_value=self.log):
            self.assertEqual(self.check(), "accepted")
            self.log["finished_at"] = "2026-01-02T23:59:59Z"
            self.assertEqual(self.check(), "old_publication")

    def test_flow_template_has_one_unambiguous_session_field(self):
        template = Path(__file__).resolve().parents[1] / ".github/pull_request_template.md"
        sid = "2026-01-03_person_M1_abcdef"
        body = template.read_text(encoding="utf-8").replace("<session_id>", sid).replace("\n", "\r\n")
        self.assertEqual(gate.session_id(body), sid)
        self.assertIsNone(gate.session_id("> Session-ID: quoted\n~~~text\nSession-ID: code\n~~~"))
        self.pr["body"] = body + "\nSession-ID: " + sid
        self.assertEqual(self.check(), "invalid_session")

    def test_activation_is_merge_time(self):
        self.assertEqual(gate.activation(self.gh, "o/r"), ("a" * 40, "2026-01-02T00:00:00Z"))

    def test_activation_without_file_or_on_api_error(self):
        original = self.gh.api
        def api(method, path, fields=None, paginate=True):
            if path.endswith("/commits"):
                return 200, [], {}
            return original(method, path, fields, paginate)
        self.gh.api = api
        self.assertEqual(gate.activation(self.gh, "o/r"), ("a" * 40, None))
        self.gh.api = lambda *args, **kwargs: (503, {}, {})
        with self.assertRaises(ValueError):
            gate.activation(self.gh, "o/r")

    def test_merge_and_squash_with_one_associated_pr(self):
        # Both kinds of deployment expose the introducing commit and its merged PR.
        for first_sha in ("b" * 40, "c" * 40):
            with self.subTest(first_sha=first_sha):
                original = Fake().api
                def api(method, path, fields=None, paginate=True):
                    if path.endswith("/commits"):
                        return 200, [{"sha": first_sha}], {}
                    return original(method, path, fields, paginate)
                self.gh.api = api
                self.assertEqual(gate.activation(self.gh, "o/r")[1], "2026-01-02T00:00:00Z")

    def test_main_publication_and_reuse(self):
        with patch.object(gate.validator, "validate_publication", return_value=self.log):
            self.assertEqual(self.check(), "accepted")
            self.assertTrue(any(path.endswith("/git/trees/" + "a" * 40) for path, _ in self.gh.calls))
            self.log["finished_at"] = "2026-01-02T23:59:59Z"
            self.assertEqual(self.check(), "old_publication")
            self.log["finished_at"] = "2026-01-03T01:00:00Z"
            self.log["contributor"] = "someone-else"
            self.assertEqual(self.check(), "author_mismatch")

    def test_second_branch_and_cross_branch_conflicts(self):
        original = self.gh.api
        for code, historical, current, expected in [
                (200, None, b"log", "accepted"), (200, b"log", b"log", "accepted"),
                (200, b"log\n", b"log\r\n", "accepted"), (200, b"log\r\n", b"log\n", "accepted"),
                (200, b"log\n", b"log \r\n", "invalid_publication"),
                (200, b"log", b"new", "invalid_publication"), (200, None, None, "missing_publication"),
                (403, b"log", None, "publication_unavailable"), (500, b"log", None, "publication_unavailable"),
                (200, b"log", b"truncated", "publication_unavailable")]:
            def api(method, path, fields=None, paginate=True):
                if path.endswith("/git/ref/heads/session-logs"):
                    return code, {"object": {"sha": "d" * 40}}, {}
                status, doc, headers = original(method, path, fields, paginate)
                source = current if path.endswith("d" * 40) else historical
                if "/git/commits/" in path:
                    doc["tree"]["sha"] = path[-40:]
                if "/git/trees/" in path:
                    doc["truncated"] = source == b"truncated"
                    for entry in doc["tree"]:
                        entry["sha"] = path[-40:]
                        if entry["type"] == "blob" and source is not None:
                            entry["size"] = len(source)
                    if source is None:
                        doc["tree"] = []
                if "/git/blobs/" in path:
                    doc["content"] = base64.b64encode(source).decode()
                return status, doc, headers
            self.gh.api = api
            with self.subTest(expected=expected), patch.object(gate.validator, "validate_publication", return_value=self.log):
                self.assertEqual(self.check(), expected)

    def test_existing_and_bots(self):
        self.pr["created_at"] = "2026-01-01T00:00:00Z"
        self.assertEqual(self.check(), "exempt_existing")
        self.pr["author_type"] = "Bot"
        self.assertEqual(self.check(), "exempt_bot")

    def test_invalid_session_and_publication(self):
        self.pr["body"] = "No marker"
        self.assertEqual(self.check(), "missing_session")
        self.pr["body"] = 'Session-ID: ../bad'
        self.assertEqual(self.check(), "invalid_session")
        self.pr["body"] = 'Session-ID: 2026-01-03_person_M1_abcdef'
        with patch.object(gate.validator, "validate_publication", side_effect=ValueError):
            self.assertEqual(self.check(), "invalid_publication")

    def test_symlink_and_missing_publication_are_rejected(self):
        original = self.gh.api
        def api(method, path, fields=None, paginate=True):
            status, data, headers = original(method, path, fields, paginate)
            if "/git/trees/" in path:
                for entry in data["tree"]:
                    if entry["path"].endswith(".json"):
                        entry["mode"] = "120000"
            return status, data, headers
        self.gh.api = api
        self.assertEqual(self.check(), "invalid_publication")

    def test_unavailable_publication_api_fails_closed(self):
        self.gh.api = lambda *args, **kwargs: (503, {}, {})
        self.assertEqual(self.check(), "publication_unavailable")

    def test_activation_ambiguous_fails_closed(self):
        original = self.gh.api
        def api(method, path, fields=None, paginate=True):
            status, data, headers = original(method, path, fields, paginate)
            if path.endswith("/pulls"):
                data.append(data[0])
            return status, data, headers
        self.gh.api = api
        with self.assertRaises(ValueError):
            gate.activation(self.gh, "o/r")


if __name__ == "__main__":
    unittest.main()
