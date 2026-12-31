import base64
import json
import sys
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

    def check(self):
        return gate.check(self.gh, "o/r", "a" * 40, "2026-01-02T00:00:00Z", self.pr)

    def test_session_id_ignores_examples_and_rejects_ambiguity(self):
        examples = "> Session-ID: quoted\n````md\n```\nSession-ID: x\n````\n  ~~~\nSession-ID: y\n~~~\n"
        self.assertIsNone(gate.session_id(examples))
        self.assertEqual(gate.session_id(examples + "```inline```\nSession-ID:  abc  \r\n"), "abc")
        for body in ("Session-ID: ", "Session-ID: x\nSession-ID: x", "Session-ID:\nSession-ID: y"):
            with self.subTest(body=body):
                self.assertEqual(gate.session_id(body), "")

    def test_publication_requires_valid_finish_and_snapshot(self):
        valid = dict(schema_version=2, date="2026-01-03", contributor="person", milestone="M1",
                     session_id="2026-01-03_person_M1_abcdef", swarm={"stop_reason": "done"},
                     started_at="2026-01-03T00:00:00Z", t3={"status": "not_installed"})
        for stamp, expected in [(None, "invalid_publication"), ("invalid", "invalid_publication"),
                                ("2026-01-03", "invalid_publication"), ("2026-01-02T23:59:59Z", "invalid_publication"),
                                ("2026-01-03T02:00:00+02:00", "accepted")]:
            data = dict(valid, finished_at=stamp) if stamp else valid
            with self.subTest(stamp=stamp), patch.object(gate, "_publication", return_value=json.dumps(data).encode()):
                self.assertEqual(self.check(), expected)
        for change in (dict(schema_version=1), dict(note="token=placeholder"), dict(t3={})):
            data = dict(valid, finished_at="2026-01-03T01:00:00Z", **change)
            with self.subTest(change=change), patch.object(gate, "_publication", return_value=json.dumps(data).encode()):
                self.assertEqual(self.check(), "invalid_publication")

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
