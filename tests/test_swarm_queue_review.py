"""Правки очереди по ревью swarm-CR2: `lock`, зоны файлов, дубли ID, P2, устойчивость транспорта.

Правила ревью и слияния (S1–S3) проверяет `tests/test_swarm_rules.py`."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import swarm_lib as lib  # noqa: E402
import swarm_queue as sq  # noqa: E402
from swarm_fakes import FakeGitHub  # noqa: E402
from test_swarm_queue import (C, CFG, L, S, cand, claim, codes, issue, pr, refused, run, snap)  # noqa: E402


class TestMarkerAndLock(unittest.TestCase):
    def test_no_task_marker(self):
        bare = issue(1, "X1", status="status:blocked")
        bare["body"] = "форма без блока"
        s = snap([bare])
        self.assertEqual(run(["unblock"], s)[1]["plan"], [])
        res = run(["next", "--handle", L], s)[1]
        self.assertEqual(cand(res), [])
        self.assertIn("no_task_marker", codes(refused(res, 1)))
        code, res = run(["check"], s)
        self.assertEqual(code, 1)
        self.assertIn("missing_task_marker", {p["type"] for p in res["problems"]})
        ready = issue(2, "X2")
        ready["body"] = "нет блока"
        self.assertEqual(run(["depth"], snap([ready]))[1]["ready"], 0)
        self.assertIn("no_task_marker", codes(refused(run(["next", "--handle", L], snap([ready]))[1], 2)))

    def test_lock_everywhere(self):
        lock = issue(1, "SW-SLICE", labels=["lock", "M0"], files=["x/**"])
        blocked_lock = issue(2, "SW-SYNC", status="status:blocked", labels=["lock"])
        plain = issue(3, "A1")
        s = snap([lock, blocked_lock, plain])
        res = run(["next", "--handle", L], s)[1]
        self.assertEqual(cand(res), [3])
        self.assertEqual(res["refused"], [])
        self.assertEqual(run(["depth"], s)[1]["ready"], 1)
        self.assertEqual(run(["unblock"], s)[1]["plan"], [])
        code, res = run(["check"], snap([issue(4, "SW-X", status="", labels=["lock"])]))
        self.assertEqual((code, res["problems"]), (0, []))

    def test_lock_claims_do_not_count_and_no_takeover(self):
        locks = [issue(i, f"SW-{i}", status="status:claimed", labels=["lock"]) for i in (1, 2, 3)]
        claims = [claim(i, L, "expired", 40) for i in (1, 2, 3)]
        s = snap(locks + [issue(4, "A1")], claims=claims)
        res = run(["next", "--handle", L], s)[1]
        self.assertEqual(cand(res), [4])
        res = run(["next", "--handle", C], s)[1]
        self.assertEqual(res["takeover_candidates"], [])

    def test_lock_does_not_count_for_milestones(self):
        active = [issue(i, f"W{i}", status="status:claimed", labels=[m, "lock"], files=[f"z{i}/**"])
                  for i, m in ((1, "M0"), (2, "M1a"), (3, "M1b"))]
        s = snap(active + [issue(5, "N1", labels=["M2"])], claims=[claim(1, C), claim(2, C), claim(3, S)])
        self.assertEqual(cand(run(["next", "--handle", L], s)[1]), [5])


class TestZones(unittest.TestCase):
    def test_overlap_table(self):
        cases = [
            ("sim/**", "sim/Sim.Core/A.cs", True), ("tools/a.py", "tools/*.py", True),
            ("Assets/Scenes", "Assets/Scenes/Main.unity", True), ("sim", "sim/**", True),
            ("/abs/sim/A.cs", "abs/sim/**", True), ("/sim/A.cs", "sim/**", True), ("sim\\A.cs", "sim/*.cs", True),
            ("Sim/A.cs", "sim/A.cs", False), ("docs/a.md", "docs/b.md", False), ("tools/a.py", "tools/a.pyc", False),
            ("sim", "simulation/x", False), ("Assets/Scenes", "Assets/ScenesOld/x", False),
            ("ext:~/.claude/settings.json", "ext:~/.claude/settings.json", True),
            ("ext:~/.claude/settings.json", "ext:~/.claude/other.json", False),
            ("ext:~/.claude/settings.json", "tools/**", False),
            # Глоб против глоба: сравниваются литеральные префиксы, а не каталоги (#689).
            ("tools/unity-slot*", "tools/tests/**", False), ("tools/unity-slot*", "tools/assets/data/**", False),
            ("tools/unity-slot*", "tools/**", True), ("tools/unity-slot*", "tools/unity-slot.py", True),
            ("tools/unity-slot*", "tools/unity-*/x", True), ("docs/team/**", "docs/team/env/**", True),
            ("**/*.unity", "tools/*.py", True), ("Assets/[A-Z]*/x", "Assets/Scenes/**", True),
        ]
        for a, b, want in cases:
            with self.subTest(a=a, b=b):
                self.assertEqual(sq.globs_overlap(a, b), want)
                self.assertEqual(sq.globs_overlap(b, a), want)

    def test_claim_without_labels_blocks_zone(self):
        busy = issue(1, "A0", status="status:ready", files=["Assets/Scenes/*.unity"])  # метки отстали от ref
        s = snap([busy, issue(2, "A1", files=["Assets/Scenes/Main.unity"]), issue(3, "A2", files=["tools/a.py"])],
                 claims=[claim(1, C)])
        res = run(["next", "--handle", L], s)[1]
        self.assertEqual(cand(res), [3])
        self.assertEqual(refused(res, 2)["reasons"][0], {"code": "file_zone_conflict", "detail": 1})

    def test_review_queue_puts_zone_blocking_pr_first(self):
        # SW-ZONES: `blocks` = зависимости + ready-задачи, которые файлы PR блокируют зоной
        s = snap([issue(1, "SCENE_REVIEW", status="status:in-review", files=["game/Assets/Scenes/*.unity"]),
                  issue(2, "TEXT_REVIEW", status="status:in-review", files=["tools/a.py"]),
                  issue(3, "SCENE", files=["game/Assets/Scenes/Main.unity"]),
                  issue(4, "TOOLS", files=["tools/**"])],
                 prs=[pr(7, C, head="a" * 8, issue_n=2, task_id="TEXT_REVIEW", created="2026-12-01T00:00:00Z",
                         files=["tools/a.py"]),
                      pr(8, C, head="b" * 8, issue_n=1, task_id="SCENE_REVIEW", created="2026-12-09T00:00:00Z",
                         files=["game/Assets/Scenes/Main.unity"])])
        res = run(["review-queue", "--handle", L], s)[1]
        self.assertEqual([(p["pr"], p["blocks"]) for p in res["prs"]], [(8, 1), (7, 0)])

    def test_check_rejects_absolute_paths(self):
        s = snap([issue(1, "A1", files=["/abs/x.py"]), issue(2, "A2", files=["C:\\x\\y.py"]),
                  issue(3, "A3", files=["ok/x.py", "ext:/etc/hosts"])])
        code, res = run(["check"], s)
        self.assertEqual(code, 1)
        self.assertEqual(sorted(p["issue"] for p in res["problems"] if p["type"] == "absolute_file_path"), [1, 2])


class TestDuplicates(unittest.TestCase):
    def test_not_planned_then_completed_duplicate(self):
        s = snap([issue(1, "A1", state="closed", status="", reason="not_planned"),
                  issue(2, "A1", state="closed", status="", reason="completed"),
                  issue(3, "A2", status="status:blocked", deps=["A1"])])
        q = sq.Queue(s, CFG)
        self.assertTrue(q.done("A1"))
        self.assertEqual(q.index["A1"], 2)
        self.assertEqual([p["issue"] for p in run(["unblock"], s)[1]["plan"]], [3])
        code, res = run(["check"], s)
        self.assertEqual((code, res["problems"]), (0, []))  # закрытый дубль — не проблема

    def test_open_preferred_and_open_duplicates_reported(self):
        s = snap([issue(1, "A1", state="closed", status="", reason="completed"), issue(2, "A1"), issue(3, "A1")])
        self.assertEqual(sq.Queue(s, CFG).index["A1"], 2)
        code, res = run(["check"], s)
        self.assertEqual(code, 1)
        self.assertEqual(res["problems"][0], {"type": "duplicate_id", "id": "A1", "issues": [2, 3]})
        self.assertEqual(run(["index"], s)[1]["duplicates"], {"A1": [1, 2, 3]})

    def test_last_when_nothing_else(self):
        s = snap([issue(1, "A1", state="closed", status="", reason="not_planned"),
                  issue(2, "A1", state="closed", status="", reason="not_planned")])
        self.assertEqual(sq.Queue(s, CFG).index["A1"], 2)
        self.assertFalse(sq.Queue(s, CFG).done("A1"))


class TestP2(unittest.TestCase):
    def test_closes_repo_check(self):
        q = sq.Queue(snap(), CFG)
        base = "cl4uneck/pig-game-base"
        dev = "cl4uneck/pig-game-development"
        def p(body, repo):
            return {"repo": repo, "number": 1, "body": body}
        self.assertEqual(q.pr_issue(p("Closes #5", dev)), 5)
        self.assertIsNone(q.pr_issue(p("Closes #5", base)))
        self.assertEqual(q.pr_issue(p(f"Closes {dev}#7", base)), 7)
        self.assertIsNone(q.pr_issue(p("Closes other/repo#9", dev)))
        self.assertIsNone(q.pr_issue(p("> Closes #5", dev)))

    def test_playtest_feedback_and_human_not_in_unblock(self):
        s = snap([issue(1, "P1", status="status:blocked", labels=["type:playtest-feedback"]),
                  issue(2, "P2", status="status:blocked", labels=["type:human"]),
                  issue(3, "P3", status="status:blocked")])
        self.assertEqual([p["issue"] for p in run(["unblock"], s)[1]["plan"]], [3])

    def test_apply_rereads_labels(self):
        s = snap([issue(1, "A1", status="status:blocked"), issue(2, "A2", status="status:blocked")])
        gh = FakeGitHub()
        gh.add_issue(1, labels=["status:claimed", "type:task"])  # уже захвачена
        gh.add_issue(2, labels=["status:blocked", "type:task"])
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log.json"
            log.write_text("{}", encoding="utf-8")
            os.environ["PIG_SESSION_LOG"] = "/nonexistent/ignored.json"
            try:
                code, res = sq.run(["unblock", "--apply", "--handle", L, "--session-log", str(log)],
                                   gh=gh, snapshot=s, cfg=CFG)
                self.assertEqual(os.environ["PIG_SESSION_LOG"], "/nonexistent/ignored.json")
            finally:
                del os.environ["PIG_SESSION_LOG"]
            events = json.loads(log.read_text(encoding="utf-8"))["swarm_events"]
        self.assertEqual((code, res["applied"]), (0, [2]))
        self.assertEqual(res["skipped"][0]["issue"], 1)
        self.assertEqual([c[2] for c in gh.cli_calls if c[:2] == ("issue", "edit")], ["2"])
        self.assertEqual([e["issue"] for e in events], [2])

    def test_tie_shift_by_letter(self):
        s = snap([issue(i, f"T{i}", labels=["M0"]) for i in (1, 2, 3)])
        first = {h: cand(run(["next", "--handle", h, "--left-pct", "100"], s)[1]) for h in (L, C, S)}
        self.assertEqual(first, {L: [1, 2, 3], C: [2, 3, 1], S: [3, 1, 2]})
        # разные приоритеты не сдвигаются
        s = snap([issue(1, "T1", labels=["prio:1"]), issue(2, "T2"), issue(3, "T3")])
        self.assertEqual(cand(run(["next", "--handle", S, "--left-pct", "100"], s)[1])[0], 1)

    def test_candidate_cap_uses_free_slots_regardless_of_quota_availability(self):
        s = snap([issue(i, f"T{i}") for i in range(1, 9)])
        for quota in ([], ["--limit-decision", "unknown"], ["--left-pct", "90"]):
            for free, expected in (([], 6), (["--max", "9"], 6), (["--max", "4"], 4), (["--max", "0"], 0)):
                with self.subTest(quota=quota, free=free):
                    code, res = run(["next", "--handle", L, *quota, *free], s)
                    self.assertEqual(code, 0)
                    self.assertEqual(cand(res), list(range(1, expected + 1)))
                    self.assertNotIn("hint", res)
                    self.assertNotIn("max_effective", res)

    def test_check_runs_pagination(self):
        pages = []

        class Fake:
            def api(self, method, path, fields=None, paginate=False):
                pages.append((fields or {}).get("page"))
                page = (fields or {}).get("page", 1)
                n = 100 if page == 1 else 20
                return 200, {"total_count": 120,
                             "check_runs": [{"name": f"c{page}-{i}", "status": "completed",
                                             "conclusion": "success"} for i in range(n)]}, {}
        runs = sq._check_runs(Fake(), "o/r", "sha")
        self.assertEqual((len(runs), pages), (120, [1, 2]))


class CrOnlyGitHub:
    """Транспорт, падающий `GitHubError` (нет HTTP-заголовков) или отдающий ответ заданного типа."""

    def __init__(self, path_part, data=None, error=True):
        self.path_part, self.data, self.error = path_part, data, error

    def now(self):
        return lib.utc_now()

    def api(self, method, path, fields=None, paginate=False):
        if self.path_part in path:
            if self.error:
                raise sq.GitHubError("gh api GET " + path + ": rc=1: сеть недоступна")
            return 200, self.data, {}
        return 404, None, {}


class TestTransportRobustness(unittest.TestCase):
    """Сетевой `GitHubError` и ответ не того типа у необязательных данных снимка — None, а не падение."""

    def test_try_get_swallows_github_error(self):
        self.assertIsNone(sq._try_get(CrOnlyGitHub("timeline"), "repos/o/r/issues/1/timeline"))

    def test_try_get_none_when_response_is_not_a_list(self):
        # `dict` вместо списка — недостоверные данные, а не «timeline пуст»
        self.assertIsNone(sq._try_get(CrOnlyGitHub("timeline", {"message": "ok"}, error=False),
                                      "repos/o/r/issues/1/timeline", want=list))
        self.assertEqual(sq._try_get(CrOnlyGitHub("timeline", [], error=False),
                                     "repos/o/r/issues/1/timeline", want=list), [])


if __name__ == "__main__":
    unittest.main()
