import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import swarm_claim as sc  # noqa: E402
import swarm_lib as lib  # noqa: E402
from swarm_fakes import FakeGitHub  # noqa: E402

TASK_BODY = '<!-- swarm:task {"id":"A1","depends_on":[],"repo":"development","files":["test/**"]} -->\n## Цель\nТест\n'


def args(cmd, issue=12, handle="alice", session="s1", **kw):
    argv = [cmd, str(issue), "--handle", handle]
    if cmd in ("claim", "heartbeat", "takeover", "release"):
        if session is not None:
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
        cfg = lib.load_config()
        cfg["participants"] = {"alice": "A", "bob": "B", "carol": "C"}
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(cfg, tmp)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        self.cfg_path = tmp.name
        self.cfg = cfg

    def run_cmd(self, argv, gh=None):
        return sc.run(list(argv) + ["--config", self.cfg_path], gh or self.gh)

    def ctx(self, command="x"):
        return sc.Ctx(self.gh, self.cfg, self.gh.repo, mock.Mock(command=command, session_log=None))

    def ref_data(self, n=12):
        """Разобранный коммит, на который указывает ref клейма."""
        return sc.parse_claim_message(self.gh.commits[self.gh.refs[f"refs/heads/claim/{n}"]]["message"])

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
    def test_claim_rejects_invalid_task_metadata_before_writes(self):
        wrong = {'id': 'A1', 'files': ['x'], 'depends_on': [], 'deps': ['NEW']}
        for body, fields in [('', ['id', 'files']),
                             (lib.render_marker('task', wrong), ['deps']),
                             (lib.render_marker('task', {'task_id': 'A1', 'files': ['x']}), ['id']),
                             (lib.render_marker('task', {'id': 'A1', 'files': []}), ['files']),
                             (lib.render_marker('task', {'id': 'A1', 'files': 'x'}), ['files'])]:
            with self.subTest(body=body):
                self.gh.issues[12]['body'] = body
                code, result = self.run_cmd(args('claim'))
                self.assertEqual(code, 4)
                self.assertEqual(result['fields'], fields)
                self.assertNotIn('refs/heads/claim/12', self.gh.refs)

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
        code, out = self.run_cmd(args("claim", session="s-other"))
        self.assertEqual(code, 4)  # свой handle: не «проиграл», а «use heartbeat»
        self.assertEqual(out["hint"], "use heartbeat")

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


class TestClaimZones(SwarmTestCase):
    def task(self, number, files, repo="development", **meta):
        body = lib.render_marker("task", {"id": f"T{number}", "repo": repo, "files": files, **meta})
        self.gh.add_issue(number, body=body, labels=["status:ready"])

    def test_in_review_tombstone_blocks_overlapping_claim(self):
        self.task(12, ["Assets/Level.unity"])
        self.task(13, ["Assets/Level.unity"])
        self.assertEqual(self.run_cmd(args("claim", issue=12))[0], 0)
        self.assertEqual(self.run_cmd(args("release", issue=12, to="in-review"))[0], 0)
        code, result = self.run_cmd(args("claim", issue=13, handle="bob", session="s2"))
        self.assertEqual(code, sc.EXIT_LOST, result)
        self.assertEqual(result["file_zone_conflict"]["issue"], 12)

    def test_active_label_without_ref_blocks_overlapping_claim(self):
        for label in ("status:claimed", "status:in-review"):
            with self.subTest(label=label):
                self.task(12, ["Assets/Level.unity"])
                self.task(13, ["Assets/Level.unity"])
                self.gh.issues[12]["labels"] = [label]
                code, result = self.run_cmd(args("claim", issue=13, handle="bob", session="s2"))
                self.assertEqual(code, sc.EXIT_LOST, result)
                self.assertEqual(result["file_zone_conflict"]["issue"], 12)

    def test_normalized_aliases_reproduce_audit_pair(self):
        # SW-ZONES: замок — только несливаемые файлы Unity; пара аудита перенесена на сцену
        self.task(247, ["game/Assets/Main.unity", ".agents/skills/continue-work/SKILL.md"],
                  " CL4UNECK/PIG-GAME-DEVELOPMENT/ ")
        self.task(250, [r".\game\Assets\Main.unity", ".agents/skills/continue-work/SKILL.md"], "Development")
        self.assertEqual(self.run_cmd(args("claim", issue=247))[0], 0)
        for dry_run in (False, True):
            flags = {"dry_run": True} if dry_run else {}
            with self.subTest(dry_run=dry_run):
                code, result = self.run_cmd(args("claim", issue=250, handle="bob", session="s2", **flags))
                self.assertEqual(code, sc.EXIT_LOST, result)
                self.assertEqual(result["reason"], "file_zone_conflict")
                self.assertEqual(result["file_zone_conflict"], {
                    "issue": 247, "holder": "alice", "candidate_path": r".\game\Assets\Main.unity",
                    "active_path": "game/Assets/Main.unity",
                })
        self.assertNotIn("refs/heads/claim/250", self.gh.refs)
        self.assertEqual(self.labels(250), ["status:ready"])

    def test_paths_and_repository_boundaries(self):
        self.task(12, ["./Assets/Scenes/*.unity"])
        self.task(13, [r"Assets\Scenes\**\[LS]evel.unity"])
        self.task(14, ["Assets/Scenes/Level.unity"], "base")
        self.task(15, ["Assets/ScenesBackup/Level.unity"])
        self.assertEqual(self.run_cmd(args("claim"))[0], 0)
        self.assertEqual(self.run_cmd(args("claim", issue=13))[0], sc.EXIT_LOST)
        self.assertEqual(self.run_cmd(args("claim", issue=14))[0], 0)
        self.assertEqual(self.run_cmd(args("claim", issue=15))[0], 0)

    def test_index_appends_allow_disjoint_keys_only(self):
        index = "decisions/README.md"
        self.task(12, [index], "base", index_appends={index: ["ADR-020"]})
        self.task(13, [r".\decisions\README.md"], "cl4uneck/pig-game-base",
                  index_appends={index: ["ADR-021"]})
        self.task(14, [index], "base", index_appends={index: [" adr-020 "]})
        self.assertEqual(self.run_cmd(args("claim"))[0], 0)
        self.assertEqual(self.run_cmd(args("claim", issue=13))[0], 0)
        # SW-ZONES: текстовый индекс не замок — пересечение ключей разрешает автор при слиянии
        self.assertEqual(self.run_cmd(args("claim", issue=14))[0], 0)

    def claim_concurrently(self):
        barrier = threading.Barrier(2, timeout=5)
        reserve = sc.reserve_claim

        def after_scan(ctx, issue, payload, raw):
            barrier.wait()
            return reserve(ctx, issue, payload, raw)

        with mock.patch.object(sc, "reserve_claim", side_effect=after_scan), ThreadPoolExecutor(2) as pool:
            jobs = {n: pool.submit(self.run_cmd, args("claim", issue=n, handle=handle, session=f"s{n}"))
                    for n, handle in [(12, "alice"), (13, "bob")]}
            return {n: job.result() for n, job in jobs.items()}

    def test_two_sessions_admit_exactly_one_overlapping_zone(self):
        self.task(12, ["Assets/*.unity"])
        self.task(13, ["Assets/Level.unity"])
        self.task(14, ["tools/init.py"])
        self.gh.page_size = 1
        self.assertEqual(self.run_cmd(args("claim", issue=14))[0], 0)
        results = self.claim_concurrently()
        self.assertEqual(sorted(code for code, _ in results.values()), [0, sc.EXIT_LOST], results)
        winner = next(n for n, (code, _) in results.items() if code == 0)
        loser = 13 if winner == 12 else 12
        self.assertEqual(results[loser][1]["file_zone_conflict"]["issue"], winner)
        self.assertFalse(self.ref_data(winner).get("zone_pending"))
        self.assertEqual(self.ref_data(loser)["kind"], lib.KIND_RELEASED)
        self.assertEqual(self.labels(winner), ["status:claimed"])
        self.assertEqual(self.labels(loser), ["status:ready"])
        self.assertEqual(self.gh.comments[loser], [])

    def test_two_sessions_retry_concurrently_for_disjoint_repositories(self):
        self.task(12, ["AGENTS.md"])
        self.task(13, ["AGENTS.md"], "base")
        results = self.claim_concurrently()
        self.assertEqual([code for code, _ in results.values()], [0, 0], results)
        self.assertEqual(self.labels(12), ["status:claimed"])
        self.assertEqual(self.labels(13), ["status:claimed"])

    def test_takeover_heartbeat_and_reclaim_do_not_conflict_with_their_own_zone(self):
        self.task(12, ["Assets/**"])
        self.assertEqual(self.run_cmd(args("claim"))[0], 0)
        self.assertEqual(self.run_cmd(args("heartbeat"))[0], 0)
        self.assertEqual(self.run_cmd(args("claim"))[1]["result"], "already_held")
        self.gh.advance(hours=25)
        code, result = self.run_cmd(args("takeover", handle="bob", session="s2"))
        self.assertEqual((code, result["result"]), (0, "taken_over"))
        self.assertEqual(self.run_cmd(args("heartbeat", handle="bob", session="s2"))[0], 0)

    def test_abandoned_reservation_can_retry_without_mirroring_first(self):
        self.task(12, ["Assets/**"])
        create_ref = sc.create_ref

        def interrupt(ctx, issue, sha):
            if issue == sc.ZONE_REF:
                raise KeyboardInterrupt
            return create_ref(ctx, issue, sha)

        with mock.patch.object(sc, "create_ref", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            self.run_cmd(args("claim"))
        self.assertTrue(self.ref_data()["zone_pending"])
        self.assertEqual(self.run_cmd(args("heartbeat"))[1]["reason"], "zone_admission_pending")
        self.assertEqual(self.run_cmd(["reap"])[0], 0)
        self.assertEqual(self.labels(), ["status:ready"])
        self.assertEqual(self.run_cmd(args("claim"))[0], 0)
        self.assertFalse(self.ref_data().get("zone_pending"))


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
    def test_release_ready_writes_tombstone_and_sets_label(self):
        self.run_cmd(args("claim"))
        code, out = self.run_cmd(args("release", to="ready"))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.ref_data()["kind"], "released")  # ref остаётся, это надгробие
        self.assertIsNone(sc.read_claim(self.ctx(), 12))
        self.assertEqual(self.run_cmd(["list"])[1]["claims"], [])
        self.assertEqual(self.labels(), ["status:ready"])
        self.assertEqual(self.gh.issues[12]["assignees"], [])

    def test_release_in_review_and_done(self):
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="in-review"))
        self.assertEqual(self.labels(), ["status:in-review"])
        self.assertEqual(self.run_cmd(args("claim"))[0], 4)  # kind=claim поверх in-review нельзя
        self.assertEqual(self.run_cmd(args("claim", kind="revision"))[0], 0)  # поверх надгробия: CAS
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

    def test_reap_clean_queue_with_tombstone_has_no_actions(self):
        """После release надгробие на ref не порождает действий (раньше: unlabel_stale_no_ref)."""
        self.run_cmd(args("claim"))
        self.assertEqual(self.run_cmd(args("release", to="ready"))[0], 0)
        self.assertEqual(self.labels(), ["status:ready"])
        out = self.run_cmd(["reap"])[1]
        self.assertEqual((out["actions"], out["skipped"]), ([], []))
        self.gh.advance(minutes=30)
        self.assertEqual(self.run_cmd(["reap"])[1]["actions"], [])

    def test_reap_ignores_issue_listed_by_label_it_no_longer_has(self):
        """Список issues по метке отстаёт: issue без `claim:stale` и без исполнителя не чиним."""
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="ready"))
        lagging = [dict(self.gh.issues[12], number=12)]
        with mock.patch.object(sc, "fetch_issues", return_value=lagging):
            out = self.run_cmd(["reap"])[1]
        self.assertEqual(out["actions"], [])
        self.assertEqual(self.labels(), ["status:ready"])

    def test_reap_still_removes_real_stale_label_without_ref_claim(self):
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="ready"))
        self.gh.issues[12]["labels"] = ["status:ready", "claim:stale"]
        out = self.run_cmd(["reap"])[1]
        self.assertEqual(self.actions(out), [(12, "unlabel_stale_no_ref")])
        self.assertEqual(self.labels(), ["status:ready"])

    def test_reap_event_lists_actions_and_stats_count_them(self):
        import subprocess
        import swarm_stats
        root = tempfile.mkdtemp()
        init = subprocess.run([sys.executable, str(ROOT / "tools/log_session.py"), "--root", root, "init",
                               "--contributor", "alice", "--milestone", "swarm", "--branch", "x",
                               "--orchestrator-model", "m"], capture_output=True, text=True, check=True)
        log = Path(json.loads(init.stdout)["path"])
        self.run_cmd(args("claim"))
        self.gh.advance(hours=7)
        code, out = self.run_cmd(["reap", "--session-log", str(log)])
        self.assertEqual((code, self.actions(out)), (0, [(12, "label_stale")]))
        events = [e for e in json.loads(log.read_text())["swarm_events"] if e["type"] == "reap"]
        self.assertEqual(events[0]["details"]["actions"], [{"issue": 12, "action": "label_stale"}])
        self.assertEqual(swarm_stats.build(log.parent)["swarm"]["stale_claims_reaped"], 1)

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

    def test_lost_claim_emits_lost_event(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "s.json"
            log.write_text("{}", encoding="utf-8")
            with mock.patch.dict(os.environ, {"PIG_SESSION_LOG": str(log)}):
                self.run_cmd(args("claim"))
                self.run_cmd(args("claim", handle="bob", session="s2"))
                events = json.loads(log.read_text(encoding="utf-8"))["swarm_events"]
            self.assertEqual([(e["type"], e["details"].get("result")) for e in events],
                             [("claim", "won"), ("claim", "lost")])


class TestReleaseTombstone(SwarmTestCase):
    def test_release_loses_to_takeover_between_read_and_write(self):
        """P0-1: takeover B между read_claim и записью release A не теряется."""
        self.run_cmd(args("claim"))
        self.gh.advance(hours=7)
        taken = []
        self.gh.hook("PATCH", r"git/refs/heads/claim/12$", lambda gh: taken.append(
            self.run_cmd(args("takeover", handle="bob", session="s2", reason="no-ready"))[0]))
        code, out = self.run_cmd(args("release", to="ready"))
        self.assertEqual((taken, code), ([0], 3), out)
        self.assertEqual(self.ref_data()["holder"], "bob")
        self.assertEqual(self.labels(), ["status:claimed"])  # метки не тронуты
        self.assertEqual(self.gh.issues[12]["assignees"], ["bob"])
        self.assertEqual(self.run_cmd(args("claim", handle="carol", session="s3"))[0], 3)

    def test_claim_over_tombstone_uses_cas_patch(self):
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="ready"))
        tomb = self.gh.refs["refs/heads/claim/12"]
        self.gh.calls.clear()
        code, out = self.run_cmd(args("claim", handle="bob", session="s2"))
        self.assertEqual(code, 0, out)
        self.assertIn(("PATCH", "repos/cl4uneck/pig-game-development/git/refs/heads/claim/12"), self.gh.calls)
        self.assertNotIn(("POST", "repos/cl4uneck/pig-game-development/git/refs"), self.gh.calls)
        pending = self.gh.commits[self.gh.refs["refs/heads/claim/12"]]["parents"][0]["sha"]
        self.assertEqual(self.gh.commits[pending]["parents"], [{"sha": tomb}])
        self.assertEqual(self.ref_data()["holder"], "bob")

    def test_claim_over_tombstone_race_one_wins(self):
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="ready"))
        self.gh.hook("PATCH", r"git/refs/heads/claim/12$", lambda gh: self.run_cmd(
            args("claim", handle="carol", session="s3")), times=1)
        self.assertEqual(self.run_cmd(args("claim", handle="bob", session="s2"))[0], 3)
        self.assertEqual(self.ref_data()["holder"], "carol")

    def test_tombstone_is_no_claim_everywhere(self):
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="ready"))
        self.assertIsNone(sc.read_claim(self.ctx(), 12))
        self.assertEqual(sc.list_claims(self.ctx()), [])
        self.assertEqual(len(sc.list_claims(self.ctx(), include_released=True)), 1)
        self.assertEqual(self.run_cmd(args("heartbeat"))[0], 4)
        code, out = self.run_cmd(args("release", to="ready"))
        self.assertEqual((code, out["result"]), (0, "no_claim"))
        self.assertEqual(self.run_cmd(["list"])[1]["claims"], [])


class TestResume(SwarmTestCase):
    def setUp(self):
        super().setUp()
        self.run_cmd(args("claim", machine="m1"))

    def hb(self, session, machine, handle="alice"):
        return self.run_cmd(args("heartbeat", handle=handle, session=session, machine=machine))

    def test_resume_after_an_hour_from_other_machine(self):
        self.gh.advance(hours=1)
        code, out = self.hb("s2", "m2")
        self.assertEqual((code, out["result"]), (0, "resume"), out)
        data = self.ref_data()
        self.assertEqual((data["kind"], data["session"], data["from_session"], data["machine"]),
                         ("resume", "s2", "s1", "m2"))
        self.assertEqual(sc.read_claim(self.ctx(), 12)["state"], "fresh")

    def test_resume_denied_when_recent_on_other_machine_allowed_on_same(self):
        self.gh.advance(minutes=5)
        code, out = self.hb("s2", "m2")
        self.assertEqual((code, out["reason"]), (4, "live_session_other_machine"))
        self.assertEqual(self.ref_data()["session"], "s1")
        code, out = self.hb("s2", "m1")
        self.assertEqual((code, out["result"]), (0, "resume"))

    def test_resume_in_stale_and_expired_state(self):
        self.gh.advance(hours=8)
        self.assertEqual(self.hb("s2", "m3")[0], 0)
        self.gh.advance(hours=30)
        self.assertEqual(sc.read_claim(self.ctx(), 12)["state"], "expired")
        self.assertEqual(self.hb("s3", "m4")[0], 0)

    def test_resume_by_other_handle_denied_and_claim_hint(self):
        self.gh.advance(hours=1)
        self.assertEqual(self.hb("s2", "m1", handle="bob")[0], 4)
        code, out = self.run_cmd(args("claim", session="s2", machine="m1"))
        self.assertEqual((code, out["hint"]), (4, "use heartbeat"))
        code, out = self.run_cmd(args("claim", handle="bob", session="s9"))
        self.assertEqual(code, 3)

    def test_takeover_by_same_handle_denied(self):
        self.gh.advance(hours=30)
        self.assertEqual(self.run_cmd(args("takeover", session="s5"))[0], 4)


class TestClaimIssueState(SwarmTestCase):
    def claim_with(self, labels, **kw):
        self.gh.issues[12]["labels"] = list(labels)
        return self.run_cmd(args("claim", **kw))

    def test_denied_states(self):
        for labels in (["status:in-review"], ["status:blocked"], ["status:ready", "needs-human"],
                       ["status:claimed"], []):
            code, out = self.claim_with(labels)
            self.assertEqual(code, 4, (labels, out))
        self.assertNotIn("refs/heads/claim/12", self.gh.refs)

    def test_revision_only_in_review(self):
        self.assertEqual(self.claim_with(["status:ready"], kind="revision")[0], 4)
        self.assertEqual(self.claim_with(["status:blocked"], kind="revision")[0], 4)
        self.assertEqual(self.claim_with(["status:in-review"], kind="revision")[0], 0)

    def test_lock_task_any_status(self):
        self.assertEqual(self.claim_with(["lock", "status:blocked"])[0], 0)
        self.gh.refs.pop("refs/heads/claim/12")
        self.assertEqual(self.claim_with(["lock", "needs-human"])[0], 4)

    def test_slicing_freeze_blocks_sw_slice_only(self):
        slice_body = lib.render_marker("task", {"id": "SW-SLICE"}) + "\nНарезка"
        sync_body = lib.render_marker("task", {"id": "SW-SYNC"}) + "\nСинхронизация"
        self.gh.add_issue(20, title="[SW-SLICE] Нарезка", body=slice_body, labels=["lock", "status:ready"])
        self.gh.add_issue(21, title="[SW-SLICE] Без маркера", body="текст", labels=["lock", "status:ready"])
        self.gh.add_issue(22, title="[SW-SYNC] Синхр", body=sync_body, labels=["lock", "status:ready"])
        self.gh.issues[12]["labels"] = ["lock", "status:ready"]
        frozen_cfg = {**self.cfg, "slicing": {"frozen": True, "reason": "пауза"}}
        Path(self.cfg_path).write_text(json.dumps(frozen_cfg), encoding="utf-8")

        for issue_n in (20, 21):
            for dry in (False, True):
                kw = {"dry_run": True} if dry else {}
                with self.subTest(issue=issue_n, dry_run=dry):
                    code, out = self.run_cmd(args("claim", issue=issue_n, **kw))
                    self.assertEqual(code, sc.EXIT_DENIED, out)
                    self.assertEqual(out["reason"], "slicing_frozen")
                    self.assertIn("пауза", out["error"])
                    self.assertNotIn(f"refs/heads/claim/{issue_n}", self.gh.refs)

        # Другие lock-задачи не блокируются
        self.assertEqual(self.run_cmd(args("claim", issue=22))[0], 0)
        self.assertEqual(self.run_cmd(args("claim", issue=12))[0], 0)

        # Невалидный конфиг slicing — ошибка конфига до захвата ref
        bad_cfg = {**self.cfg, "slicing": {"frozen": "yes"}}
        Path(self.cfg_path).write_text(json.dumps(bad_cfg), encoding="utf-8")
        code, out = self.run_cmd(args("claim", issue=12))
        self.assertEqual(code, sc.EXIT_ERROR, out)

        # При frozen=False замок SW-SLICE берётся
        unfrozen_cfg = {**self.cfg, "slicing": {"frozen": False}}
        Path(self.cfg_path).write_text(json.dumps(unfrozen_cfg), encoding="utf-8")
        self.assertEqual(self.run_cmd(args("claim", issue=20))[0], 0)


class TestReapRaces(SwarmTestCase):
    def test_reap_vs_release_to_in_review_between_snapshot_and_write(self):
        """P0-2: снимок refs устарел, автор успел release --to in-review."""
        self.run_cmd(args("claim"))
        self.gh.issues[12]["labels"] = ["status:ready"]  # зеркало сломано -> repair_mirror
        self.gh.issues[12]["assignees"] = []
        released = []
        self.gh.hook("GET", r"git/ref/heads/claim/12$", lambda gh: released.append(
            self.run_cmd(args("release", to="in-review"))[0]))
        code, out = self.run_cmd(["reap"])
        self.assertEqual((code, released), (0, [0]), out)
        self.assertEqual(out["actions"][0]["skipped"], "ref_changed")
        self.assertEqual(self.labels(), ["status:in-review"])
        self.gh.advance(minutes=30)
        self.assertEqual(self.run_cmd(["reap"])[1]["actions"], [])
        self.assertEqual(self.labels(), ["status:in-review"])  # и повторный reap не возвращает в ready

    def test_reap_stale_snapshot_release_in_review_before_ref_listing(self):
        self.run_cmd(args("claim"))
        self.gh.hook("GET", r"git/matching-refs/", lambda gh: self.run_cmd(args("release", to="in-review")))
        code, out = self.run_cmd(["reap"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.labels(), ["status:in-review"])
        self.assertEqual([r["reason"] for r in out["skipped"]], ["grace"])

    def test_reap_vs_fresh_claim(self):
        self.gh.hook("GET", r"git/matching-refs/", lambda gh: self.run_cmd(args("claim", handle="bob", session="s2")))
        code, out = self.run_cmd(["reap"])
        self.assertEqual(code, 0, out)
        self.assertIn("refs/heads/claim/12", self.gh.refs)
        self.assertEqual(self.labels(), ["status:claimed"])
        self.assertEqual(out["actions"], [])

    def test_reap_does_not_return_to_ready_inside_grace_period(self):
        self.gh.issues[12]["labels"] = ["status:claimed"]
        self.gh.comments[12].append({"id": 1, "created_at": "2026-12-10T10:00:00Z", "html_url": "u",
                                     "user": {"login": "alice"},
                                     "body": lib.render_marker("claim", {"holder": "alice"}) + "\nвзял"})
        self.gh.advance(minutes=5)
        code, out = self.run_cmd(["reap"])
        self.assertEqual((out["actions"], out["skipped"][0]["reason"]), ([], "grace"))
        self.assertEqual(self.labels(), ["status:claimed"])
        self.gh.advance(minutes=6)
        self.run_cmd(["reap"])
        self.assertEqual(self.labels(), ["status:ready"])

    def test_reap_ref_vs_labels_claim_between_label_fetch_and_apply(self):
        self.gh.issues[12]["labels"] = ["status:claimed"]  # метка без ref, грейса нет
        self.gh.hook("GET", r"git/ref/heads/claim/12$", lambda gh: gh.refs.update(
            {"refs/heads/claim/12": gh._make_commit(lib.render_claim_message({"issue": 12, "holder": "bob"}), "t", [])}))
        code, out = self.run_cmd(["reap"])
        self.assertEqual(out["actions"][0]["skipped"], "ref_changed")
        self.assertEqual(self.labels(), ["status:claimed"])

    def _reap_ref_without_issue(self, gone_status):
        self.gh.add_issue(5, body=TASK_BODY, labels=["status:ready"])
        self.gh.add_issue(6, labels=["status:claimed"])
        self.run_cmd(args("claim", issue=5))
        del self.gh.issues[5]  # issue удалён; GET вернёт 404 или 410 (Gone)
        if gone_status == 410:
            self.gh.deleted_issues.add(5)
        self.gh.advance(minutes=30)  # вне грейса
        code, out = self.run_cmd(["reap"])
        self.assertEqual(code, 0, out)
        self.assertIn((5, "delete_ref_missing_issue"), [(x["issue"], x["action"]) for x in out["actions"]])
        self.assertNotIn("refs/heads/claim/5", self.gh.refs)
        self.assertEqual(self.gh.issues[6]["labels"], ["status:ready"])  # остальные issues чинятся

    def test_reap_ref_without_issue_404(self):
        self._reap_ref_without_issue(404)

    def test_reap_ref_without_issue_410(self):
        self._reap_ref_without_issue(410)

    def test_reap_deletes_tombstone_of_closed_issue_only(self):
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="done"))
        self.run_cmd(["reap"])
        self.assertIn("refs/heads/claim/12", self.gh.refs)  # issue открыт: надгробие остаётся
        self.gh.issues[12]["state"] = "closed"
        self.run_cmd(["reap"])
        self.assertNotIn("refs/heads/claim/12", self.gh.refs)

    def test_reap_does_not_repair_mirror_of_in_review(self):
        self.run_cmd(args("claim"))
        self.gh.issues[12]["labels"] = ["status:in-review"]
        out = self.run_cmd(["reap"])[1]
        self.assertEqual(out["actions"], [])
        self.assertEqual(self.labels(), ["status:in-review"])


class TestCheckpointTrust(SwarmTestCase):
    def cp_file(self, text="тело\n"):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        tmp.write(text)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        return tmp.name

    def raw_comment(self, body, login):
        self.gh.comments[12].append({"id": 7000 + len(self.gh.comments[12]), "body": body, "html_url": "u",
                                     "created_at": "2026-12-10T10:00:00Z", "user": {"login": login}})

    def test_quote_and_foreign_author_ignored(self):
        self.run_cmd(args("claim"))
        self.run_cmd(args("checkpoint", file=self.cp_file("честный\n")))
        good = lib.render_marker("checkpoint", {"holder": "alice", "branch": "ok"})
        self.raw_comment("> цитата\n> " + lib.render_marker("checkpoint", {"holder": "alice", "branch": "quote"}), "alice")
        self.raw_comment(lib.render_marker("checkpoint", {"holder": "mallory", "branch": "evil"}) + "\nx", "mallory")
        self.raw_comment(lib.render_marker("checkpoint", {"holder": "alice", "branch": "spoof"}) + "\nx", "bob")
        self.raw_comment("привет\n" + good, "alice")  # маркер не в первой строке
        cp = self.run_cmd(["checkpoint", "12", "--latest"])[1]["checkpoint"]
        self.assertEqual(cp["marker"]["branch"], "task/12-a1")
        self.assertIn("честный", cp["body"])

    def test_publish_without_claim_only_last_holder_or_pr_author(self):
        path = self.cp_file()
        self.assertEqual(self.run_cmd(args("checkpoint", file=path))[0], 4)  # никто
        self.run_cmd(args("claim"))
        self.run_cmd(args("release", to="in-review"))
        self.assertEqual(self.run_cmd(args("checkpoint", handle="bob", file=path))[0], 4)
        self.assertEqual(self.run_cmd(args("checkpoint", handle="alice", file=path))[0], 0)
        self.gh.pulls.append({"number": 3, "user": {"login": "bob"}, "body": "Closes cl4uneck/pig-game-development#12"})
        self.assertEqual(self.run_cmd(args("checkpoint", handle="bob", file=path))[0], 0)
        self.assertEqual(self.run_cmd(args("checkpoint", handle="carol", file=path))[0], 4)


class TestNetworkEdges(SwarmTestCase):
    def test_5xx_after_successful_post_ref_counts_as_win(self):
        self.gh.fail_after("POST", r"git/refs$", 502)
        code, out = self.run_cmd(args("claim"))
        self.assertEqual((code, out["result"]), (0, "claimed"), out)
        self.assertEqual(self.ref_data()["holder"], "alice")

    def test_5xx_after_successful_patch_counts_as_win(self):
        self.run_cmd(args("claim"))
        self.gh.fail_after("PATCH", r"git/refs/heads/claim/12$", 503)
        self.assertEqual(self.run_cmd(args("heartbeat"))[0], 0)

    def test_5xx_without_write_is_error(self):
        self.gh.fail("POST", r"git/refs$", 502)
        self.assertEqual(self.run_cmd(args("claim"))[0], 2)

    def test_object_does_not_exist_is_error_not_lost(self):
        real = self.gh.api

        def api(method, path, fields=None, paginate=False):
            if method == "POST" and path.endswith("git/commits"):
                status, data, h = real(method, path, fields, paginate)
                self.gh.commits.pop(data["sha"])  # коммит «пропал»: POST ref ответит Object does not exist
                return status, data, h
            return real(method, path, fields, paginate)

        fake = mock.Mock(wraps=self.gh)
        fake.api, fake.now = api, self.gh.now
        code, out = self.run_cmd(args("claim"), gh=fake)
        self.assertEqual(code, 2, out)
        self.assertIn("Object does not exist", out["error"])

    def test_matching_refs_called_without_pagination(self):
        self.run_cmd(args("claim"))
        seen = []
        real = self.gh.api

        def api(method, path, fields=None, paginate=False):
            if "matching-refs" in path:
                seen.append(paginate)
            return real(method, path, fields, paginate)

        fake = mock.Mock(wraps=self.gh)
        fake.api, fake.now = api, self.gh.now
        self.run_cmd(["list"], gh=fake)
        self.assertEqual(seen, [False])


class TestSessionLogFlag(SwarmTestCase):
    def test_flag_beats_env_and_lost_event_logged(self):
        with tempfile.TemporaryDirectory() as d:
            log, env_log = Path(d) / "a.json", Path(d) / "env.json"
            log.write_text("{}", encoding="utf-8")
            env_log.write_text("{}", encoding="utf-8")
            with mock.patch.dict(os.environ, {"PIG_SESSION_LOG": str(env_log)}):
                self.run_cmd(args("claim", session_log=log))
                self.run_cmd(args("claim", handle="bob", session="s2", session_log=log))
            data = json.loads(log.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], 2)
            self.assertEqual([(e["type"], e["details"]["result"]) for e in data["swarm_events"]],
                             [("claim", "won"), ("claim", "lost")])
            self.assertNotIn("swarm_events", json.loads(env_log.read_text(encoding="utf-8")))


class TestSessionOwnership(SwarmTestCase):
    """AUD-CLAIM-SESSION: операции записи привязаны к сессии-владельцу."""

    def resume(self, session="NEW", machine="m1"):
        return self.run_cmd(args("heartbeat", session=session, machine=machine))

    def snapshot(self):
        return (self.gh.refs["refs/heads/claim/12"], list(self.labels()), list(self.gh.issues[12]["assignees"]))

    def test_resume_same_machine_records_handoff(self):
        self.run_cmd(args("claim", session="OLD"))
        code, out = self.resume()
        self.assertEqual((code, out["result"]), (0, "resume"), out)
        d = self.ref_data()
        self.assertEqual((d["session"], d["epoch"], d["superseded"], d["from_session"], d["handoff_reason"]),
                         ("NEW", 2, ["OLD"], "OLD", "same_machine"))
        code, out = self.run_cmd(args("heartbeat", session="NEW", machine="m1"))  # свой heartbeat хранит версию
        self.assertEqual((code, out["result"]), (0, "heartbeat"))
        self.assertEqual((self.ref_data()["epoch"], self.ref_data()["superseded"]), (2, ["OLD"]))

    def test_old_session_cannot_heartbeat_or_release_after_handoff(self):
        self.run_cmd(args("claim", session="OLD"))
        self.resume()
        before = self.snapshot()
        for dry in (False, True):
            kw = {"dry_run": True} if dry else {}
            code, out = self.run_cmd(args("heartbeat", session="OLD", machine="m1", **kw))
            self.assertEqual((code, out["reason"]), (4, "session_superseded"), out)
            code, out = self.run_cmd(args("release", session="OLD", to="ready", **kw))
            self.assertEqual((code, out["reason"]), (4, "session_superseded"), out)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.ref_data()["session"], "NEW")

    def test_old_session_denied_also_on_other_machine_after_idle(self):
        self.run_cmd(args("claim", session="OLD"))
        self.gh.advance(minutes=45)
        code, out = self.resume(machine="m2")
        self.assertEqual((code, out["claim"]["epoch"]), (0, 2), out)
        self.assertEqual(self.run_cmd(args("heartbeat", session="OLD", machine="m1"))[1]["reason"], "session_superseded")
        self.gh.advance(minutes=45)  # даже спустя простой вытесненная сессия не возвращает задачу
        self.assertEqual(self.run_cmd(args("heartbeat", session="OLD", machine="m1"))[1]["reason"], "session_superseded")
        self.assertEqual(self.ref_data()["session"], "NEW")

    def test_other_machine_within_30_min_still_denied(self):
        self.run_cmd(args("claim", session="OLD"))
        code, out = self.resume(machine="m2")
        self.assertEqual((code, out["reason"]), (4, "live_session_other_machine"))
        self.assertEqual(self.ref_data()["session"], "OLD")

    def test_stale_reader_loses_cas_race(self):
        """Старый процесс прочитал запись OLD, но между чтением и записью NEW принял владение."""
        self.run_cmd(args("claim", session="OLD"))
        self.gh.hook("PATCH", r"git/refs/heads/claim/12$", lambda gh: self.resume())
        code, out = self.run_cmd(args("release", session="OLD", to="ready"))
        self.assertEqual(code, 3, out)
        self.assertEqual(self.ref_data()["session"], "NEW")
        self.assertEqual(self.labels(), ["status:claimed"])

    def test_release_by_unrelated_session_denied(self):
        self.run_cmd(args("claim", session="OLD"))
        code, out = self.run_cmd(args("release", session="X", to="ready", dry_run=True))
        self.assertEqual((code, out["reason"]), (4, "not_session_owner"))
        self.assertEqual(self.ref_data()["kind"], "claim")

    def test_release_takes_session_from_log_or_env(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "s.json"
            log.write_text(json.dumps({"session_id": "s1"}), encoding="utf-8")
            self.run_cmd(args("claim"))
            code, out = self.run_cmd(args("release", session=None, to="in-review", session_log=log))
            self.assertEqual(code, 0, out)
            self.assertEqual(self.ref_data()["kind"], "released")
            self.run_cmd(args("claim", kind="revision"))
            with mock.patch.dict(os.environ, {"PIG_SESSION_LOG": str(log)}):
                self.assertEqual(self.run_cmd(args("release", session=None, to="in-review"))[0], 0)
            log.write_text(json.dumps({"session_id": "other"}), encoding="utf-8")
            self.run_cmd(args("claim", kind="revision"))
            code, out = self.run_cmd(args("release", session=None, to="in-review", session_log=log))
            self.assertEqual((code, out["reason"]), (4, "not_session_owner"))

    def test_release_without_any_session_fails_closed(self):
        self.run_cmd(args("claim"))
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "s.json"
            log.write_text("{}", encoding="utf-8")  # нет session_id
            env = {k: v for k, v in os.environ.items() if k != "PIG_SESSION_LOG"}
            with mock.patch.dict(os.environ, env, clear=True):
                for extra in ({}, {"session_log": log}, {"session_log": Path(d) / "нет.json"}):
                    code, out = self.run_cmd(args("release", session=None, to="ready", **extra))
                    self.assertEqual((code, out["reason"]), (4, "session_required"), out)
        self.assertEqual(self.ref_data()["kind"], "claim")
        self.assertEqual(self.labels(), ["status:claimed"])

    def test_release_without_claim_needs_no_session(self):
        code, out = self.run_cmd(args("release", session=None, to="ready"))
        self.assertEqual((code, out["result"]), (0, "no_claim"))

    def test_legacy_claim_without_new_fields(self):
        """Запись без epoch/superseded читается; from_session старой записи считается вытесненной."""
        self.run_cmd(args("claim", session="NEW"))
        legacy = {k: v for k, v in self.ref_data().items() if k not in ("epoch", "superseded")}
        legacy["from_session"] = "OLD"
        self.gh.refs["refs/heads/claim/12"] = sc.create_commit(self.ctx(), legacy, [])
        self.assertEqual(sc.claim_epoch(legacy), 1)
        self.assertEqual(self.run_cmd(["list"])[1]["claims"][0]["session"], "NEW")
        self.assertEqual(self.run_cmd(args("heartbeat", session="OLD", machine="m1"))[1]["reason"], "session_superseded")
        code, out = self.run_cmd(args("heartbeat", session="NEW", machine="m1"))
        self.assertEqual((code, out["result"]), (0, "heartbeat"))
        self.assertEqual(self.ref_data()["superseded"], ["OLD"])
        code, out = self.run_cmd(args("heartbeat", session="THIRD", machine="m1"))
        self.assertEqual((code, out["claim"]["epoch"], out["claim"]["superseded"]), (0, 2, ["OLD", "NEW"]))

    def test_takeover_bumps_epoch_and_old_session_of_previous_holder_denied(self):
        self.run_cmd(args("claim", session="OLD"))
        self.gh.advance(hours=7)
        self.run_cmd(args("takeover", handle="bob", session="B1", reason="no-ready"))
        d = self.ref_data()
        self.assertEqual((d["holder"], d["epoch"], d["superseded"]), ("bob", 2, ["OLD"]))
        self.assertEqual(self.run_cmd(args("release", session="OLD", to="ready"))[0], 4)
        self.assertEqual(self.ref_data()["holder"], "bob")

    def test_claim_after_release_continues_epoch_history(self):
        self.run_cmd(args("claim", session="OLD"))
        self.resume()
        self.run_cmd(args("release", session="NEW", to="in-review"))
        self.run_cmd(args("claim", session="NEW", kind="revision"))
        d = self.ref_data()
        self.assertEqual((d["session"], d["epoch"], d["superseded"]), ("NEW", 3, ["OLD"]))

    def test_claim_other_holder_over_tombstone_starts_fresh_history(self):
        self.run_cmd(args("claim", session="OLD"))
        self.resume()
        self.run_cmd(args("release", session="NEW", to="ready"))
        code, _ = self.run_cmd(args("claim", handle="bob", session="B1"))
        self.assertEqual(code, 0)
        d = self.ref_data()
        self.assertEqual((d["holder"], d["epoch"], d["superseded"]), ("bob", 1, []))

    def test_pingpong_superseded_cannot_reclaim_after_release(self):
        self.run_cmd(args("claim", session="OLD"))
        self.resume()
        self.run_cmd(args("release", session="NEW", to="in-review"))
        before = self.snapshot()
        for dry in (False, True):
            kw = {"dry_run": True} if dry else {}
            code, out = self.run_cmd(args("claim", session="OLD", kind="revision", **kw))
            self.assertEqual((code, out["reason"]), (4, "session_superseded"), out)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.ref_data()["kind"], "released")

    def test_superseded_release_after_tombstone_keeps_labels(self):
        self.run_cmd(args("claim", session="OLD"))
        self.resume()
        self.run_cmd(args("release", session="NEW", to="in-review"))
        self.assertEqual(self.labels(), ["status:in-review"])
        before = self.snapshot()
        for dry in (False, True):
            kw = {"dry_run": True} if dry else {}
            code, out = self.run_cmd(args("release", session="OLD", to="ready", **kw))
            self.assertEqual((code, out["reason"]), (4, "session_superseded"), out)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.labels(), ["status:in-review"])
        for dry in (False, True):  # неизвестная сессия при надгробии чужой сессии: отказ, метки не трогаем
            kw = {"dry_run": True} if dry else {}
            code, out = self.run_cmd(args("release", session="UNKNOWN", to="ready", **kw))
            self.assertEqual((code, out["reason"]), (4, "not_session_owner"), out)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.gh.issues[12]["assignees"], ["alice"])

    def test_late_release_without_session_after_tombstone_keeps_review(self):
        """P1-2: запоздалый release --to ready без сессии не возвращает задачу из ревью в очередь."""
        self.run_cmd(args("claim", session="OLD"))
        self.resume()
        self.run_cmd(args("release", session="NEW", to="in-review"))
        before = self.snapshot()
        self.assertEqual((before[1], before[2]), (["status:in-review"], ["alice"]))
        env = {k: v for k, v in os.environ.items() if k != "PIG_SESSION_LOG"}
        with mock.patch.dict(os.environ, env, clear=True):
            for dry in (False, True):
                kw = {"dry_run": True} if dry else {}
                code, out = self.run_cmd(args("release", session=None, to="ready", **kw))
                self.assertEqual((code, out["reason"]), (4, "session_required"), out)
        code, out = self.run_cmd(args("release", handle="bob", session="B1", to="ready"))  # чужой holder
        self.assertEqual(code, 4, out)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.ref_data()["kind"], "released")

    def test_repeat_release_by_same_session_and_no_ref_still_work(self):
        """Повтор release той же сессией над своим надгробием и release задачи без ref — код 0."""
        code, out = self.run_cmd(args("release", session=None, to="ready"))  # нет ref: починка меток
        self.assertEqual((code, out["result"]), (0, "no_claim"))
        self.run_cmd(args("claim", session="S1"))
        self.assertEqual(self.run_cmd(args("release", session="S1", to="in-review"))[0], 0)
        code, out = self.run_cmd(args("release", session="S1", to="in-review"))
        self.assertEqual((code, out["result"]), (0, "no_claim"), out)
        self.assertEqual(self.labels(), ["status:in-review"])

    def test_service_lock_claimed_and_released_by_different_sessions_over_time(self):
        """Служебный замок (SW-SLICE и т. п.): каждая сессия берёт и снимает его сама, в том числе прежняя."""
        self.gh.issues[12]["labels"] = ["lock", "status:ready"]
        for s in ("S1", "S2", "S1"):
            code, out = self.run_cmd(args("claim", session=s))
            self.assertEqual((code, out["result"]), (0, "claimed"), out)
            self.assertEqual(self.run_cmd(args("heartbeat", session=s, machine="m1"))[0], 0)
            self.assertEqual(self.run_cmd(args("release", session=s, to="ready"))[0], 0)
        self.assertEqual(self.ref_data()["kind"], "released")

    def test_late_heartbeat_of_released_session_cannot_steal_revision_claim(self):
        """P1-1: OLD сняла клейм в ревью, NEW взяла доработку; запоздалый heartbeat OLD — код 4."""
        self.run_cmd(args("claim", session="OLD"))
        self.run_cmd(args("release", session="OLD", to="in-review"))
        code, out = self.run_cmd(args("claim", session="NEW", kind="revision"))
        self.assertEqual(code, 0, out)
        d = self.ref_data()
        self.assertEqual((d["session"], d["epoch"], d["superseded"], d["prior_release_sessions"]),
                         ("NEW", 2, [], ["OLD"]))
        before = self.snapshot()
        for dry in (False, True):
            kw = {"dry_run": True} if dry else {}
            code, out = self.run_cmd(args("heartbeat", session="OLD", machine="m1", **kw))
            self.assertEqual((code, out["reason"]), (4, "session_superseded"), out)
        self.gh.advance(minutes=45)  # и после простоя тоже
        self.assertEqual(self.run_cmd(args("heartbeat", session="OLD", machine="m1"))[0], 4)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.ref_data()["session"], "NEW")
        code, out = self.run_cmd(args("heartbeat", session="NEW", machine="m1"))
        self.assertEqual((code, out["result"]), (0, "heartbeat"), out)
        self.assertEqual(self.ref_data()["prior_release_sessions"], ["OLD"])  # heartbeat переносит список
        code, out = self.run_cmd(args("release", session="NEW", to="in-review"))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.ref_data()["prior_release_sessions"], ["OLD"])  # и надгробие тоже

    def test_denial_hints_do_not_advise_foreign_session(self):
        self.run_cmd(args("claim", session="OLD"))
        self.resume()
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "cp.md"
            f.write_text("текст", encoding="utf-8")
            outs = [
                self.run_cmd(args("release", session="OLD", to="ready"))[1],
                self.run_cmd(args("heartbeat", session="OLD", machine="m1"))[1],
                self.run_cmd(["checkpoint", "12", "--handle", "alice", "--file", str(f), "--session", "OLD"])[1],
                self.run_cmd(args("release", session="X", to="ready"))[1],
            ]
        for out in outs:
            self.assertIn(out["hint"], sc.DENIAL_HINTS.values())
            self.assertIn("не подставляй", out["hint"])
            self.assertNotIn("или передай --session", out["hint"])
        self.assertEqual([o["reason"] for o in outs],
                         ["session_superseded", "session_superseded", "session_superseded", "not_session_owner"])
        self.assertTrue(sc.DENIAL_HINTS["session_required"].startswith("передай --session-log"))

    def test_resume_by_third_session_loses_cas_race(self):
        self.run_cmd(args("claim", session="OLD"))
        self.gh.hook("PATCH", r"git/refs/heads/claim/12$", lambda gh: self.resume())
        code, out = self.run_cmd(args("heartbeat", session="THIRD", machine="m1"))
        self.assertEqual(code, 3, out)
        d = self.ref_data()
        self.assertEqual((d["session"], d["epoch"], d["superseded"]), ("NEW", 2, ["OLD"]))

    def test_checkpoint_from_superseded_session_denied(self):
        self.run_cmd(args("claim", session="OLD"))
        self.resume()
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "cp.md"
            f.write_text("текст", encoding="utf-8")
            base = ["checkpoint", "12", "--handle", "alice", "--file", str(f)]
            code, out = self.run_cmd(base + ["--session", "OLD"])
            self.assertEqual((code, out["reason"]), (4, "session_superseded"))
            self.assertEqual(self.run_cmd(base + ["--session", "NEW"])[0], 0)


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
