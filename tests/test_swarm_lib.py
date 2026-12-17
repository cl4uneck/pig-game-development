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

import log_session  # noqa: E402
import swarm_lib as lib  # noqa: E402
from swarm_fakes import FakeGitHub  # noqa: E402

EVENT = {"type": "claim", "at": "2026-12-10T10:00:00Z", "repo": "o/r", "issue": 1, "pr": None,
         "task_id": "A1", "actor": "alice", "machine": "m", "details": {}}


class TestParseMarkerLines(unittest.TestCase):
    def test_task_marker_only_from_first_line(self):
        good = lib.render_marker("task", {"id": "A1"})
        self.assertEqual(lib.parse_marker(good + "\nтекст", "task")["id"], "A1")
        quoted = "Текст\n> " + good + "\n```\n" + good + "\n```"
        self.assertIsNone(lib.parse_marker(quoted, "task"))
        self.assertIsNone(lib.parse_marker("текст\n" + good, "pr"))  # другое имя
        self.assertEqual(lib.parse_marker("текст\n" + good, "task", line=None)["id"], "A1")

    def test_pr_marker_from_any_own_line_the_last_one(self):
        old = lib.render_marker("pr", {"session": "old"})
        new = lib.render_marker("pr", {"session": "new", "author_model": "m"})
        sign = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"
        self.assertEqual(lib.parse_marker(f"## Что сделано\n\nтекст\n\n{new}\n\n{sign}", "pr")["session"], "new")
        self.assertEqual(lib.parse_marker(f"{old}\nтекст\n{new}\n", "pr")["session"], "new")
        self.assertEqual(lib.parse_marker(new + "\r\nтекст\r\n", "pr")["session"], "new")
        self.assertEqual(lib.parse_marker("  " + old, "pr")["session"], "old")

    def test_pr_marker_ignores_quotes_code_and_inline(self):
        mk = lib.render_marker("pr", {"session": "x"})
        for body in ("> " + mk, "текст\n  > " + mk, "```\n" + mk + "\n```", "~~~\n" + mk + "\n~~~",
                     "    " + mk, "\t" + mk, "текст " + mk, mk + " текст"):
            with self.subTest(body=body):
                self.assertIsNone(lib.parse_marker(body, "pr"))
        # a fence closed: the marker after it counts; a quoted later one does not replace it
        self.assertEqual(lib.parse_marker("```\nx\n```\n" + mk + "\n> " + lib.render_marker("pr", {"session": "q"}),
                                          "pr")["session"], "x")

    def test_seed_marker_from_last_line(self):
        seed = lib.render_marker("seed", {"hash": "h"})
        self.assertEqual(lib.parse_marker("тело\n" + seed + "\n", "seed", "last")["hash"], "h")
        self.assertIsNone(lib.parse_marker(seed + "\nтело", "seed", "last"))

    def test_comment_marker_first_line(self):
        cp = lib.render_marker("checkpoint", {"holder": "a"})
        self.assertEqual(lib.parse_marker(cp + "\nтекст", "checkpoint", "last", "first")["holder"], "a")
        self.assertIsNone(lib.parse_marker("привет\n" + cp, "checkpoint", "last", "first"))


class TestEmitEvent(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.log = self.tmp / "s.json"

    def test_v1_log_upgraded_and_add_task_works(self):
        sid = "s1"
        self.assertEqual(log_session.main(
            ["--root", str(self.tmp), "init", "--contributor", "cl4uneck", "--milestone", "M0", "--branch", "m0/x",
             "--orchestrator-model", "anthropic/claude-opus-5-5", "--orchestrator-effort", "high", "--session-id", sid]), 0)
        path = self.tmp / "logs" / "sessions" / f"{sid}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["schema_version"] = 1  # лог, начатый до появления swarm_events
        data.pop("machine", None), data.pop("vendor", None)
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertTrue(lib.emit_event(dict(EVENT), path))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["schema_version"], 2)
        rc = log_session.main(["--root", str(self.tmp), "add-task", "--session", str(path), "--task-id", "T1",
                               "--title", "t", "--role", "tool-engineer", "--model", "anthropic/claude-sonnet-5-5",
                               "--effort", "medium", "--active-sec", "10"])
        self.assertEqual(rc, 0)

    def test_path_param_beats_env(self):
        other = self.tmp / "other.json"
        self.log.write_text("{}", encoding="utf-8")
        other.write_text("{}", encoding="utf-8")
        with mock.patch.dict(os.environ, {"PIG_SESSION_LOG": str(other)}):
            self.assertTrue(lib.emit_event(dict(EVENT), self.log))
        self.assertEqual(len(json.loads(self.log.read_text(encoding="utf-8"))["swarm_events"]), 1)
        self.assertNotIn("swarm_events", json.loads(other.read_text(encoding="utf-8")))

    def test_invalid_event_not_written(self):
        self.log.write_text("{}", encoding="utf-8")
        with mock.patch("sys.stderr"):
            self.assertFalse(lib.emit_event({"type": "bogus", "at": "2026-12-10T10:00:00Z"}, self.log))
            self.assertFalse(lib.emit_event({"type": "claim", "at": "вчера"}, self.log))
            self.assertFalse(lib.emit_event({"type": "claim", "at": "2026-12-10T10:00:00Z", "issue": "1"}, self.log))
        self.assertEqual(json.loads(self.log.read_text(encoding="utf-8")), {})

    def test_parallel_writes_do_not_lose_events(self):
        self.log.write_text("{}", encoding="utf-8")
        n_threads, per_thread = 6, 8

        def worker(i):
            for j in range(per_thread):
                lib.emit_event({**EVENT, "issue": i * 100 + j}, self.log)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        events = json.loads(self.log.read_text(encoding="utf-8"))["swarm_events"]
        self.assertEqual(len(events), n_threads * per_thread)
        self.assertEqual(os.listdir(self.tmp), ["s.json"])


class TestSharedClaimHelpers(unittest.TestCase):
    def test_live_claim_issues_skips_tombstones(self):
        gh = FakeGitHub()
        main_tree = gh.commits[gh.refs["refs/heads/main"]]["tree"]["sha"]
        live = gh._make_commit(lib.render_claim_message({"issue": 1, "holder": "a", "kind": "claim"}), main_tree, [])
        tomb = gh._make_commit(lib.render_claim_message({"issue": 2, "holder": "a", "kind": "released"}), main_tree, [])
        junk = gh._make_commit("обычный коммит", main_tree, [])
        gh.refs.update({"refs/heads/claim/1": live, "refs/heads/claim/2": tomb, "refs/heads/claim/3": junk})
        self.assertEqual(lib.live_claim_issues(gh, gh.repo), {1, 3})
        self.assertEqual([n for n, _ in lib.claim_refs(gh, gh.repo)], [1, 2, 3])



class TestExclusiveZones(unittest.TestCase):
    """SW-ZONES: замок только на несливаемых файлах Unity, явно перечисленных в зоне."""

    def test_exclusive_path(self):
        globs = lib.DEFAULT_EXCLUSIVE_GLOBS
        for path, want in (
            ("game/Assets/Scenes/Main.unity", True), ("game/Assets/**/*.prefab", True),
            ("game/Assets/Data/Herd.ASSET", True), ("game/ProjectSettings/**", True),
            ("game/ProjectSettings", True), ("ProjectSettings/TagManager.asset", True),
            ("game/**", False), ("game/Assets/**", False), ("**", False), ("game/Assets/Scenes", False),
            ("game/Assets/Scenes/*.unity*", False), ("tools/a.py", False), ("ext:замок", False),
        ):
            with self.subTest(path=path):
                self.assertEqual(lib.exclusive_path(path, globs), want)

    def test_file_zone_overlap_only_on_exclusive_files(self):
        cfg = lib.load_config()
        cases = (
            (["game/**"], ["game/Assets/Net/**"], None),
            (["game/Assets/A.unity"], ["game/Assets/A.unity"], ("game/Assets/A.unity", "game/Assets/A.unity")),
            (["ext:замок"], ["ext:замок"], ("ext:замок", "ext:замок")),
            (["tools/swarm_lib.py"], ["tools/**"], None),
        )
        for cand_files, active_files, want in cases:
            with self.subTest(cand=cand_files, active=active_files):
                got = lib.file_zone_overlap(cfg, {"files": cand_files}, [], {"files": active_files}, [])
                self.assertEqual(got and (got["candidate_path"], got["active_path"]), want)


class TestConditionalGitHub(unittest.TestCase):
    """Кэш условных запросов (`If-None-Match`/304), счётчики REST и GraphQL, полнота пагинации."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "cache.json"
        self.calls = []
        self.pages = {1: [{"n": i} for i in range(100)], 2: [{"n": 100}]}
        self.etag_ok = True

    def runner(self, args, input_text=None):
        self.calls.append(list(args))
        if args[0] != "api":
            return 0, "{}", ""
        url = args[-1]
        inm = args[args.index("-H") + 1].split(": ", 1)[1] if "-H" in args else None
        if "/git/commits/" in url:
            return 0, 'HTTP/2.0 200 OK\r\nDate: Wed, 16 Dec 2026 12:00:00 GMT\r\n\r\n{"message": "m"}', ""
        page = int(url.rsplit("page=", 1)[1]) if "page=" in url else 1
        data = self.pages.get(page, [])
        etag = f'W/"{page}-{len(data)}"'
        if inm == etag and self.etag_ok:
            return 1, "HTTP/2.0 304 Not Modified\r\nDate: Wed, 16 Dec 2026 12:00:01 GMT\r\n\r\n", "gh: HTTP 304"
        return 0, f"HTTP/2.0 200 OK\r\nETag: {etag}\r\n\r\n" + json.dumps(data), ""

    def gh(self):
        return lib.GitHub("o/r", runner=self.runner, http_cache=lib.HttpCache(self.path))

    def test_304_reuses_body_and_is_not_billable(self):
        gh = self.gh()
        self.assertEqual(len(gh.api("GET", "repos/o/r/issues", None, True)[1]), 101)
        gh.http_cache.save(prune=True)
        warm = self.gh()
        status, data, _ = warm.api("GET", "repos/o/r/issues", None, True)
        self.assertEqual((status, len(data)), (200, 101))
        self.assertEqual(lib.api_budget(warm.stats)["rest_billable"], 0)
        self.assertEqual(warm.stats["rest_not_modified"], 2)
        self.assertEqual(warm.now().second, 1)  # время сервера берётся из ответа 304
        self.pages[2] = [{"n": 100}, {"n": 101}]  # новая запись: изменившаяся страница читается заново
        status, data, _ = warm.api("GET", "repos/o/r/issues", None, True)
        self.assertEqual(len(data), 102)
        self.assertEqual(lib.api_budget(warm.stats)["rest_billable"], 1)

    def test_full_last_page_from_304_still_checks_next_page(self):
        self.pages = {1: [{"n": i} for i in range(100)]}
        gh = self.gh()
        gh.api("GET", "repos/o/r/issues", None, True)
        self.pages[2] = [{"n": 100}]  # новая запись открыла вторую страницу, первая не изменилась
        status, data, _ = gh.api("GET", "repos/o/r/issues", None, True)
        self.assertEqual(len(data), 101)

    def test_unsolicited_304_and_page_overflow_fail(self):
        gh = lib.GitHub("o/r", runner=lambda a, i=None: (1, "HTTP/2.0 304 Not Modified\r\n\r\n", ""),
                        http_cache=lib.HttpCache(self.path))
        with self.assertRaises(lib.GitHubError):
            gh.api("GET", "repos/o/r/pulls/1/reviews")
        full = lambda a, i=None: (0, "HTTP/2.0 200 OK\r\n\r\n" + json.dumps([{}] * 100), "")  # noqa: E731
        with self.assertRaises(lib.GitHubError):
            lib.GitHub("o/r", runner=full).api("GET", "repos/o/r/issues", None, True)

    def test_immutable_commit_cached_and_counters(self):
        gh = self.gh()
        sha = "a" * 40
        gh.api("GET", f"repos/o/r/git/commits/{sha}")
        gh.api("GET", f"repos/o/r/git/commits/{sha}")
        gh.cli("pr", "view", "1", "-R", "o/r", "--json", "mergeable")
        gh.cli("api", "graphql", "-f", "query=q")
        gh.cli("label", "list")
        self.assertEqual(gh.stats, {"rest": 1, "rest_not_modified": 0, "rest_cache_hits": 1, "graphql": 2, "cli": 1})

    def test_broken_cache_and_disable(self):
        self.path.write_text("{oops", encoding="utf-8")
        self.assertEqual(lib.HttpCache(self.path).etags, {})
        for bad_version in (1, True, "2"):
            self.path.write_text(json.dumps({"version": bad_version, "etags": {"k": {"etag": "e", "data": 1}},
                                             "immutable": {"old": [1]}}), encoding="utf-8")
            loaded = lib.HttpCache(self.path)
            self.assertEqual((loaded.etags, loaded.immutable), ({}, {}))
        with mock.patch.dict(os.environ, {lib.HTTP_CACHE_ENV: "off"}):
            self.assertIsNone(lib.http_cache_from_env())
        self.assertIsNone(lib.http_cache_from_env(self.path, enabled=False))
        self.assertEqual(lib.http_cache_from_env(self.path).path, self.path)

    def test_prune_keeps_only_used_entries(self):
        gh = self.gh()
        gh.api("GET", "repos/o/r/issues", None, True)
        gh.http_cache.save()
        other = self.gh()
        other.api("GET", "repos/o/r/issues", {"state": "all"}, True)
        other.http_cache.save(prune=True)
        keys = set(json.loads(self.path.read_text(encoding="utf-8"))["etags"])
        self.assertTrue(keys and all("state=all" in k for k in keys))

    def test_truncated_200_and_nonzero_rc_fail_without_caching(self):
        gh_bad_json = lib.GitHub(
            "o/r",
            runner=lambda a, i=None: (0, 'HTTP/2.0 200 OK\r\nETag: W/"bad"\r\n\r\n{"incomplete":', ""),
            http_cache=lib.HttpCache(self.path),
        )
        with self.assertRaises(lib.GitHubError):
            gh_bad_json.api("GET", "repos/o/r/issues")
        self.assertEqual(gh_bad_json.http_cache.etags, {})
        gh_bad_rc = lib.GitHub(
            "o/r",
            runner=lambda a, i=None: (1, 'HTTP/2.0 200 OK\r\nETag: W/"rc1"\r\n\r\n[]', "stream reset"),
            http_cache=lib.HttpCache(self.path),
        )
        with self.assertRaises(lib.GitHubError):
            gh_bad_rc.api("GET", "repos/o/r/issues")
        self.assertEqual(gh_bad_rc.http_cache.etags, {})


class TestSlicingFreezeHelpers(unittest.TestCase):
    def test_slicing_frozen_valid_and_defaults(self):
        self.assertEqual(lib.slicing_frozen(None), (False, None))
        self.assertEqual(lib.slicing_frozen({}), (False, None))
        self.assertEqual(lib.slicing_frozen({"slicing": None}), (False, None))
        self.assertEqual(lib.slicing_frozen({"slicing": {}}), (False, None))
        self.assertEqual(lib.slicing_frozen({"slicing": {"frozen": False, "reason": "  "}}), (False, None))
        self.assertEqual(lib.slicing_frozen({"slicing": {"frozen": True}}), (True, None))
        self.assertEqual(
            lib.slicing_frozen({"slicing": {"frozen": True, "reason": "  пауза  "}}),
            (True, "пауза"),
        )

    def test_slicing_frozen_invalid_types_raise_value_error(self):
        for bad_cfg in (
            {"slicing": []},
            {"slicing": "yes"},
            {"slicing": {"frozen": "yes"}},
            {"slicing": {"frozen": 1}},
            {"slicing": {"frozen": None}},
            {"slicing": {"frozen": True, "reason": 123}},
        ):
            with self.subTest(cfg=bad_cfg):
                with self.assertRaises(ValueError):
                    lib.slicing_frozen(bad_cfg)

    def test_is_slice_lock_issue(self):
        slice_body = lib.render_marker("task", {"id": "SW-SLICE"}) + "\nтекст"
        sync_body = lib.render_marker("task", {"id": "SW-SYNC"}) + "\nтекст"
        self.assertTrue(lib.is_slice_lock_issue({"title": "Нарезка", "body": slice_body, "labels": ["lock"]}))
        self.assertTrue(lib.is_slice_lock_issue({"title": "[SW-SLICE] Нарезка", "body": "", "labels": [{"name": "lock"}]}))
        self.assertTrue(lib.is_slice_lock_issue({"title": "Замок", "body": "", "labels": ["lock"]}, {"id": "SW-SLICE"}))
        self.assertFalse(lib.is_slice_lock_issue({"title": "[SW-SYNC] Синхр", "body": sync_body, "labels": ["lock"]}))
        self.assertFalse(lib.is_slice_lock_issue({"title": "[SW-SLICE] Нарезка", "body": slice_body, "labels": ["status:ready"]}))


if __name__ == "__main__":
    unittest.main()
