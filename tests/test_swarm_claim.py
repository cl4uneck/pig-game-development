import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import swarm_claim as sc  # noqa: E402
import swarm_lib as lib  # noqa: E402
from swarm_fakes import FakeGitHub  # noqa: E402

TASK_BODY = '<!-- swarm:task {"id":"A1","depends_on":[],"repo":"development"} -->\n## Цель\nТест\n'


def args(cmd, issue=12, handle="alice", session="s1", **kw):
    argv = [cmd, str(issue), "--handle", handle]
    if cmd in ("claim", "heartbeat", "takeover"):
        argv += ["--session", session]
    if cmd in ("claim", "takeover"):
        argv += ["--branch", kw.pop("branch", "task/12-a1"), "--machine", kw.pop("machine", "m1")]
    for k, v in kw.items():
        argv += [f"--{k.replace('_', '-')}"] + ([] if v is True else [str(v)])
    return argv


class SwarmTestCase(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.gh.add_issue(12, body=TASK_BODY, labels=["status:ready"])

    def run_cmd(self, argv, gh=None):
        return sc.run(argv, gh or self.gh)

    def labels(self, n=12):
        return self.gh.issues[n]["labels"]


class TestPureLogic(unittest.TestCase):
    def test_claim_state_boundaries(self):
        self.assertEqual(sc.claim_state(0, 6, 24), "fresh")
        self.assertEqual(sc.claim_state(5.99, 6, 24), "fresh")
        self.assertEqual(sc.claim_state(6, 6, 24), "stale")
        self.assertEqual(sc.claim_state(23.9, 6, 24), "stale")
        self.assertEqual(sc.claim_state(24, 6, 24), "expired")

    def test_takeover_decision(self):
        self.assertFalse(sc.takeover_decision("fresh", "blocking", False)[0])
        self.assertFalse(sc.takeover_decision("stale", None, False)[0])
        self.assertTrue(sc.takeover_decision("stale", "blocking", False)[0])
        self.assertTrue(sc.takeover_decision("stale", "no-ready", False)[0])
        self.assertTrue(sc.takeover_decision("expired", None, False)[0])
        self.assertFalse(sc.takeover_decision("expired", None, True)[0])

    def test_claim_message_roundtrip(self):
        data = {"issue": 1, "holder": "h", "branch": "ветка"}
        self.assertEqual(sc.parse_claim_message(sc.render_claim_message(data)), data)
        self.assertIsNone(sc.parse_claim_message("обычный коммит"))
        self.assertIsNone(sc.parse_claim_message("swarm-claim {битый"))


class TestMarkers(unittest.TestCase):
    def test_roundtrip_cyrillic(self):
        payload = {"holder": "алиса", "note": "готово --> дальше <b>", "n": 3}
        text = lib.render_marker("checkpoint", payload)
        self.assertIn("алиса", text)
        self.assertEqual(text.count("-->"), 1)
        self.assertEqual(lib.parse_marker(text, "checkpoint"), payload)

    def test_multiple_markers_first_and_last(self):
        text = (lib.render_marker("claim", {"n": 1}) + "\nтекст\n" + lib.render_marker("other", {"n": 9})
                + "\n" + lib.render_marker("claim", {"n": 2}))
        self.assertEqual(lib.parse_marker(text, "claim")["n"], 1)
        self.assertEqual(lib.parse_marker(text, "claim", "last")["n"], 2)
        self.assertEqual(lib.parse_marker(text, "other")["n"], 9)
        self.assertIsNone(lib.parse_marker(text, "missing"))
        self.assertIsNone(lib.parse_marker(None, "claim"))

    def test_broken_marker_skipped(self):
        text = "<!-- swarm:claim {не json} -->\n" + lib.render_marker("claim", {"ok": 1})
        self.assertEqual(lib.parse_marker(text, "claim"), {"ok": 1})

    def test_parse_task_meta(self):
        self.assertEqual(lib.parse_task_meta(TASK_BODY)["id"], "A1")
        self.assertIsNone(lib.parse_task_meta("без маркера"))

    def test_parse_http_response(self):
        raw = ('HTTP/2.0 422 Unprocessable Entity\r\nDate: Thu, 10 Dec 2026 10:00:00 GMT\r\n'
               'Content-Type: application/json\r\n\r\n{"message":"Reference already exists"}')
        status, data, headers = lib.parse_http_response(raw)
        self.assertEqual((status, data["message"]), (422, "Reference already exists"))
        self.assertEqual(headers["date"], "Thu, 10 Dec 2026 10:00:00 GMT")
        self.assertEqual(lib.parse_http_response("HTTP/2.0 204 No Content\r\n\r\n")[1], None)

    def test_github_api_with_runner(self):
        calls = []

        def runner(argv, stdin):
            calls.append((argv, stdin))
            return 1, 'HTTP/2.0 404 Not Found\r\nDate: Thu, 10 Dec 2026 10:00:00 GMT\r\n\r\n{"message":"Not Found"}', "gh: Not Found"

        gh = lib.GitHub("o/r", runner=runner)
        status, data, _ = gh.api("PATCH", "repos/o/r/git/refs/heads/x", {"sha": "a", "force": False})
        self.assertEqual(status, 404)
        argv, stdin = calls[0]
        self.assertIn("-i", argv)
        self.assertEqual(json.loads(stdin), {"sha": "a", "force": False})
        self.assertEqual(gh.now().isoformat(), "2026-12-10T10:00:00+00:00")
        with self.assertRaises(lib.GitHubError):
            lib.GitHub("o/r", runner=lambda a, i: (1, "", "network down")).api("GET", "x")


class TestClaim(SwarmTestCase):
    def test_claim_success_and_mirror(self):
        code, out = self.run_cmd(args("claim"))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "claimed")
        self.assertEqual(out["mirror"], "ok")
        self.assertIn("refs/heads/claim/12", self.gh.refs)
        self.assertEqual(self.labels(), ["status:claimed"])
        self.assertEqual(self.gh.issues[12]["assignees"], ["alice"])
        body = self.gh.comments[12][0]["body"]
        self.assertEqual(lib.parse_marker(body, "claim")["holder"], "alice")
        self.assertEqual(out["claim"]["task_id"], "A1")

    def test_two_concurrent_claims_one_wins(self):
        barrier = threading.Barrier(2)
        results = {}

        def worker(handle):
            barrier.wait()
            results[handle] = self.run_cmd(args("claim", handle=handle, session=f"s-{handle}"))

        threads = [threading.Thread(target=worker, args=(h,)) for h in ("alice", "bob")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(code for code, _ in results.values()), [0, 3])
        winner = next(h for h, (c, _) in results.items() if c == 0)
        self.assertEqual(sc.read_claim(sc.Ctx(self.gh, lib.load_config(), self.gh.repo, None), 12)["holder"], winner)

    def test_loser_gets_holder_info(self):
        self.run_cmd(args("claim"))
        code, out = self.run_cmd(args("claim", handle="bob", session="s2"))
        self.assertEqual(code, 3)
        self.assertEqual(out["claim"]["holder"], "alice")

    def test_reclaim_same_session_is_idempotent(self):
        self.run_cmd(args("claim"))
        self.gh.advance(hours=2)
        code, out = self.run_cmd(args("claim"))
        self.assertEqual((code, out["result"]), (0, "already_held"))
        self.assertEqual(len(self.gh.comments[12]), 1)  # без дубля комментария
        self.assertEqual(sc.read_claim(sc.Ctx(self.gh, lib.load_config(), self.gh.repo, None), 12)["age_hours"], 0)

    def test_reclaim_same_handle_other_session_rejected(self):
        self.run_cmd(args("claim"))
        code, _ = self.run_cmd(args("claim", session="s-other"))
        self.assertEqual(code, 3)

    def test_closed_issue_and_pr_rejected(self):
        self.gh.add_issue(13, state="closed")
        self.gh.add_issue(14, pull_request=True)
        self.assertEqual(self.run_cmd(args("claim", issue=13))[0], 4)
        self.assertEqual(self.run_cmd(args("claim", issue=14))[0], 4)
        self.assertEqual(self.run_cmd(args("claim", issue=99))[0], 2)

    def test_dry_run_writes_nothing(self):
        code, out = self.run_cmd(args("claim", dry_run=True))
        self.assertEqual((code, out["result"]), (0, "would_claim"))
        self.assertNotIn("refs/heads/claim/12", self.gh.refs)
        self.assertEqual(self.labels(), ["status:ready"])
        self.assertFalse([c for c in self.gh.calls if c[0] in ("POST", "PATCH", "DELETE")])

    def test_mirror_failure_keeps_claim(self):
        self.gh.fail("POST", r"issues/12/comments$")
        code, out = self.run_cmd(args("claim"))
        self.assertEqual(code, 0)
        self.assertEqual(out["mirror"], "failed")
        self.assertTrue(out["mirror_errors"])
        self.assertIn("refs/heads/claim/12", self.gh.refs)

    def test_revision_kind(self):
        self.gh.issues[12]["labels"] = ["status:in-review"]
        code, out = self.run_cmd(args("claim", kind="revision"))
        self.assertEqual(code, 0)
        self.assertEqual(out["claim"]["kind"], "revision")
        self.assertEqual(self.labels(), ["status:claimed"])


class TestHeartbeat(SwarmTestCase):
    def test_heartbeat_by_holder_refreshes_lease(self):
        self.run_cmd(args("claim"))
        self.gh.advance(hours=7)
        self.gh.issues[12]["labels"].append("claim:stale")
        code, out = self.run_cmd(args("heartbeat"))
        self.assertEqual(code, 0, out)
        claim = sc.read_claim(sc.Ctx(self.gh, lib.load_config(), self.gh.repo, None), 12)
        self.assertEqual((claim["state"], claim["kind"]), ("fresh", "heartbeat"))
        self.assertNotIn("claim:stale", self.labels())

    def test_heartbeat_by_other_rejected(self):
        self.run_cmd(args("claim"))
        self.assertEqual(self.run_cmd(args("heartbeat", handle="bob", session="s2"))[0], 4)
        self.assertEqual(self.run_cmd(args("heartbeat", session="wrong"))[0], 4)

    def test_heartbeat_without_claim(self):
        self.assertEqual(self.run_cmd(args("heartbeat"))[0], 4)


class TestTakeover(SwarmTestCase):
    def setUp(self):
        super().setUp()
        self.run_cmd(args("claim"))

    def take(self, reason=None, handle="bob", session="s2"):
        extra = {"reason": reason} if reason else {}
        return self.run_cmd(args("takeover", handle=handle, session=session, **extra))

    def test_fresh_denied(self):
        self.gh.advance(hours=5)
        self.assertEqual(self.take("blocking")[0], 4)

    def test_stale_without_reason_denied(self):
        self.gh.advance(hours=7)
        self.assertEqual(self.take()[0], 4)

    def test_stale_blocking_ok(self):
        self.gh.advance(hours=7)
        self.run_cmd(args("checkpoint", file=self.write_checkpoint()))
        code, out = self.take("blocking")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["previous"]["holder"], "alice")
        self.assertEqual(self.gh.issues[12]["assignees"], ["bob"])
        self.assertIn("swarm:claim", self.gh.comments[12][-1]["body"])
        self.assertIn("issuecomment", self.gh.comments[12][-1]["body"])  # ссылка на чекпоинт
        self.assertEqual(sc.read_claim(sc.Ctx(self.gh, lib.load_config(), self.gh.repo, None), 12)["holder"], "bob")

    def test_expired_ok(self):
        self.gh.advance(hours=25)
        self.assertEqual(self.take()[0], 0)

    def test_own_claim_takeover_denied(self):
        self.gh.advance(hours=30)
        self.assertEqual(self.take(handle="alice", session="s1")[0], 4)

    def test_race_two_takeovers_one_wins(self):
        self.gh.advance(hours=25)
        real_api = self.gh.api
        gate = threading.Barrier(2)

        def synced_api(method, path, fields=None, paginate=False):
            # оба участника читают клейм до того, как кто-то запишет
            result = real_api(method, path, fields, paginate)
            if method == "GET" and path.endswith("git/commits/" + self.gh.refs["refs/heads/claim/12"]) and not getattr(threading.current_thread(), "synced", False):
                threading.current_thread().synced = True
                try:
                    gate.wait(timeout=5)
                except threading.BrokenBarrierError:
                    pass
            return result

        results = {}
        fake = mock.Mock(wraps=self.gh)
        fake.api = synced_api
        fake.now = self.gh.now

        def worker(handle):
            results[handle] = sc.run(args("takeover", handle=handle, session=f"s-{handle}"), fake)

        threads = [threading.Thread(target=worker, args=(h,)) for h in ("bob", "carol")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(code for code, _ in results.values()), [0, 3])

    def write_checkpoint(self):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        tmp.write("# Чекпоинт сессии\n- **Ветка / `HEAD` SHA:** `task/12-a1` @ `0123456789abcdef`\n")
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        return tmp.name

    def test_takeover_dry_run(self):
        self.gh.advance(hours=25)
        code, out = self.run_cmd(args("takeover", handle="bob", session="s2", dry_run=True))
        self.assertEqual((code, out["result"]), (0, "would_takeover"))
        self.assertEqual(sc.read_claim(sc.Ctx(self.gh, lib.load_config(), self.gh.repo, None), 12)["holder"], "alice")


class TestRelease(SwarmTestCase):
    def test_release_ready_deletes_ref_and_sets_label(self):
        self.run_cmd(args("claim"))
        code, out = self.run_cmd(args("release", to="ready"))
        self.assertEqual(code, 0, out)
        self.assertNotIn("refs/heads/claim/12", self.gh.refs)
        self.assertEqual(self.labels(), ["status:ready"])
        self.assertEqual(self.gh.issues[12]["assignees"], [])

    def test_release_in_review_and_done(self):
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="in-review"))
        self.assertEqual(self.labels(), ["status:in-review"])
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="done"))
        self.assertEqual(self.labels(), [])

    def test_release_by_other_denied(self):
        self.run_cmd(args("claim"))
        self.assertEqual(self.run_cmd(args("release", handle="bob", to="ready"))[0], 4)
        self.assertIn("refs/heads/claim/12", self.gh.refs)

    def test_release_without_claim_is_noop(self):
        code, out = self.run_cmd(args("release", to="ready"))
        self.assertEqual((code, out["result"]), (0, "no_claim"))


class TestListAndReap(SwarmTestCase):
    def test_list_empty_and_filled(self):
        code, out = self.run_cmd(["list"])
        self.assertEqual((code, out["claims"]), (0, []))
        self.run_cmd(args("claim"))
        self.gh.advance(hours=7)
        code, out = self.run_cmd(["list"])
        self.assertEqual(out["claims"][0]["state"], "stale")
        self.assertEqual(out["claims"][0]["holder"], "alice")
        self.assertEqual(self.run_cmd(["list", "--handle", "bob"])[1]["claims"], [])

    def actions(self, out):
        return sorted((a["issue"], a["action"]) for a in out["actions"])

    def test_reap_deletes_ref_of_closed_issue(self):
        self.run_cmd(args("claim"))
        self.gh.issues[12]["state"] = "closed"
        code, out = self.run_cmd(["reap"])
        self.assertEqual(code, 0, out)
        self.assertNotIn("refs/heads/claim/12", self.gh.refs)
        self.assertNotIn("status:claimed", self.labels())

    def test_reap_claimed_without_ref_returns_to_ready(self):
        self.gh.issues[12]["labels"] = ["status:claimed", "claim:stale"]
        code, out = self.run_cmd(["reap"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.labels(), ["status:ready"])

    def test_reap_stale_label_set_and_removed(self):
        self.run_cmd(args("claim"))
        self.gh.advance(hours=7)
        self.run_cmd(["reap"])
        self.assertIn("claim:stale", self.labels())
        self.assertEqual(self.run_cmd(["reap"])[1]["actions"], [])  # идемпотентно
        self.run_cmd(args("heartbeat"))
        self.gh.issues[12]["labels"].append("claim:stale")
        out = self.run_cmd(["reap"])[1]
        self.assertEqual(self.actions(out), [(12, "unlabel_stale")])
        self.assertNotIn("claim:stale", self.labels())

    def test_reap_repairs_missing_mirror(self):
        self.run_cmd(args("claim"))
        self.gh.issues[12]["labels"] = ["status:ready"]
        self.gh.issues[12]["assignees"] = []
        self.run_cmd(["reap"])
        self.assertEqual(self.labels(), ["status:claimed"])
        self.assertEqual(self.gh.issues[12]["assignees"], ["alice"])

    def test_reap_dry_run(self):
        self.gh.issues[12]["labels"] = ["status:claimed"]
        code, out = self.run_cmd(["reap", "--dry-run"])
        self.assertEqual(self.actions(out), [(12, "return_to_ready")])
        self.assertEqual(self.labels(), ["status:claimed"])


class TestCheckpoint(SwarmTestCase):
    def make_file(self, text):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        tmp.write(text)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        return tmp.name

    def test_publish_and_latest(self):
        self.run_cmd(args("claim"))
        path = self.make_file("# Чекпоинт\n- **Ветка / `HEAD` SHA:** `task/12-a1` @ `abcdef0123456789`\nПервый\n")
        code, out = self.run_cmd(args("checkpoint", file=path))
        self.assertEqual(code, 0, out)
        path2 = self.make_file("# Чекпоинт\n- **Ветка / `HEAD` SHA:** `task/12-a1` @ `fedcba9876543210`\nВторой\n")
        self.run_cmd(args("checkpoint", file=path2))
        body = self.gh.comments[12][-1]["body"]
        marker = lib.parse_marker(body, "checkpoint")
        self.assertEqual((marker["holder"], marker["branch"], marker["head_sha"]),
                         ("alice", "task/12-a1", "fedcba9876543210"))
        code, out = self.run_cmd(["checkpoint", "12", "--latest"])
        self.assertEqual(code, 0)
        self.assertEqual(out["checkpoint"]["marker"]["head_sha"], "fedcba9876543210")
        self.assertIn("Второй", out["checkpoint"]["body"])

    def test_latest_none(self):
        self.assertIsNone(self.run_cmd(["checkpoint", "12", "--latest"])[1]["checkpoint"])

    def test_checkpoint_by_non_holder_denied(self):
        self.run_cmd(args("claim"))
        path = self.make_file("текст")
        self.assertEqual(self.run_cmd(args("checkpoint", handle="bob", file=path))[0], 4)

    def test_missing_file(self):
        self.assertEqual(self.run_cmd(args("checkpoint", file="/nonexistent/x.md"))[0], 2)


class TestEmitEvent(SwarmTestCase):
    def test_no_env_is_silent(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PIG_SESSION_LOG", None)
            self.assertFalse(lib.emit_event({"type": "claim"}))
            code, _ = self.run_cmd(args("claim"))
            self.assertEqual(code, 0)

    def test_appends_to_log_file(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "session.json"
            log.write_text(json.dumps({"session_id": "x", "swarm_events": [{"type": "stop"}]}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"PIG_SESSION_LOG": str(log)}):
                self.run_cmd(args("claim"))
                self.run_cmd(args("heartbeat"))
            data = json.loads(log.read_text(encoding="utf-8"))
            self.assertEqual(data["session_id"], "x")
            self.assertEqual([e["type"] for e in data["swarm_events"]], ["stop", "claim", "heartbeat"])
            event = data["swarm_events"][1]
            self.assertEqual((event["issue"], event["task_id"], event["actor"], event["machine"], event["pr"]),
                             (12, "A1", "alice", "m1", None))
            self.assertEqual(list(d_ for d_ in os.listdir(d)), ["session.json"])  # tmp не оставлен

    def test_missing_log_file_is_silent(self):
        with mock.patch.dict(os.environ, {"PIG_SESSION_LOG": "/nonexistent/log.json"}):
            self.assertFalse(lib.emit_event({"type": "claim"}))

    def test_failed_claim_emits_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "s.json"
            log.write_text("{}", encoding="utf-8")
            with mock.patch.dict(os.environ, {"PIG_SESSION_LOG": str(log)}):
                self.run_cmd(args("claim"))
                self.run_cmd(args("claim", handle="bob", session="s2"))
            self.assertEqual(len(json.loads(log.read_text(encoding="utf-8"))["swarm_events"]), 1)


class TestCli(unittest.TestCase):
    def test_help_parses(self):
        with self.assertRaises(SystemExit) as cm:
            sc.build_parser("m").parse_args(["--help"])
        self.assertEqual(cm.exception.code, 0)

    def test_repo_override(self):
        fake = FakeGitHub("owner/test-repo")
        code, out = sc.run(["list", "--repo", "owner/test-repo"], fake)
        self.assertEqual((code, out["repo"]), (0, "owner/test-repo"))
        code, out = sc.run(["--repo", "owner/test-repo", "list"], fake)
        self.assertEqual(out["repo"], "owner/test-repo")


if __name__ == "__main__":
    unittest.main()
