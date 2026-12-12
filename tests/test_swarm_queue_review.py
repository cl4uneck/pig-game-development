"""Правки очереди по ревью swarm-CR2: маркер ревью, правила одобрения как в `tools/merge`,
возвраты, `lock`, зоны файлов, дубли ID, P2."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import swarm_lib as lib  # noqa: E402
import swarm_queue as sq  # noqa: E402
from approval_cases import CASES, GATE_CASES, build  # noqa: E402
from swarm_fakes import FakeGitHub  # noqa: E402
from test_swarm_queue import (C, CFG, L, NOW, S, cand, claim, codes, issue, pr, refused, review, run,  # noqa: E402
                              snap)

HEAD = "a" * 40
OTHER = "b" * 40
AUTHOR_MODEL = "anthropic/claude-sonnet-5-5"


def marker(sha=HEAD, verdict="RECOMMEND_MERGE", model="openai/gpt-5.5", vendor="openai"):
    return f"<!-- agent-review sha={sha} verdict={verdict} reviewer_model={model} reviewer_vendor={vendor} -->"


def mpr(reviews, **kw):
    kw.setdefault("head", HEAD)
    kw.setdefault("commit_authors", ["alice"])
    p = pr(1, "alice", reviews=reviews, **kw)
    p["body"] = lib.render_marker("pr", {"task_id": "A1", "issue": 7, "session": "s", "author_model": AUTHOR_MODEL,
                                         "author_vendor": "anthropic"})
    return p


def rv(user="bob", sha=HEAD, commit=None, state="APPROVED", at="2026-12-10T10:00:00Z", body=None, **mk):
    return {"user": user, "state": state, "commit_id": commit or sha, "submitted_at": at,
            "body": body if body is not None else f"RECOMMEND MERGE\n{marker(sha, **mk)}"}


def approved(p, now=None):
    return sq.pr_approvals(p, lib.parse_iso(now) if now else None)


class TestApprovalRules(unittest.TestCase):
    """Те же строки-маркеры, что в tests/test_merge.py ветки meta/swarm-guard."""

    def test_table(self):
        """Общая таблица с `tests/test_merge.py`: правила одобрения у очереди и `tools/merge` одни."""
        for name, specs, commit_authors, want in CASES:
            with self.subTest(name):
                p = mpr([build(x, HEAD) for x in specs], commit_authors=commit_authors)
                self.assertEqual(approved(p), want)

    def test_gate_table(self):
        """Общая таблица K4/K3/время push с `tests/test_merge.py`: класс и проваленные проверки те же."""
        for case in GATE_CASES:
            with self.subTest(case["name"]):
                p = mpr([build(x, HEAD) for x in case["reviews"]],
                        commit_authors=[a for a in case["authors"] if a],
                        commit_authors_unlinked=any(not a for a in case["authors"]),
                        labels=case["labels"], files=case["files"])
                p["timeline"] = case["events"]
                p["push_records"] = ([{"activity_type": "push", "timestamp": case["push"], "after": HEAD,
                                       "ref": "refs/heads/task/1"}] if case["push"] else [])
                p["human_gate_ever"] = case["issue_gate"] or any(
                    e["event"] == "labeled" and e["label"]["name"] == "human-gate" for e in case["events"])
                ev = sq.evaluate_approvals(p)
                got = {name for name, bad in (("review", ev["reasons"]), ("human-gate", ev["needs_accepted"]),
                                              ("class", ev["problems"]),
                                              ("commit-authors", ev["commit_authors_problem"])) if bad}
                self.assertEqual((ev["class"], got), (case["class"], case["fail"]), ev)
                res = run(["merge-queue", "--handle", L, "--session", "x"], snap(prs=[p]))[1]
                self.assertEqual([r["pr"] for r in res["prs"]], [] if got else [1])
                self.assertEqual([r["pr"] for r in res["waiting"]], [1] if got == {"human-gate"} else [])

    def test_old_snapshot_without_timeline_and_activity_is_conservative(self):
        """У связанной задачи могли снять `human-gate` до сбора старого снимка."""
        p = mpr([rv()])
        for key in ("timeline", "push_records", "human_gate_ever"):
            del p[key]
        snapshot = snap(issues=[issue(7, "A1")], prs=[p])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"
            path.write_text(json.dumps(snapshot), encoding="utf-8")
            code, res = sq.run(["merge-queue", "--handle", L, "--session", "x", "--snapshot", str(path)], cfg=CFG)
        self.assertEqual((code, res["prs"], res["waiting"]), (0, [], []))
        self.assertIn("пересоберите снимок", res["note"])

    def test_old_k3_snapshot_without_author_coverage_is_conservative(self):
        p = mpr([rv()], files=["AGENTS.md"])
        del p["commit_authors_unlinked"]
        code, res = run(["merge-queue", "--handle", L, "--session", "x"], snap(prs=[p]))
        self.assertEqual((code, res["prs"]), (0, []))

    def test_failed_timeline_read_counts_as_human_gate(self):
        p = mpr([rv()])
        p.update(timeline=None, human_gate_ever=None, push_records=[])
        self.assertEqual(sq.evaluate_approvals(p)["class"], "K4")
        self.assertFalse(sq.merge_ready(p)[0])

    def test_no_swarm_pr_marker(self):
        p = {**mpr([rv()]), "body": "text"}
        ev = sq.evaluate_approvals(p)
        self.assertEqual((approved(p), ev["ok"]), ([], False))

    def test_changes_requested_blocks_merge_queue(self):
        p = mpr([rv(state="CHANGES_REQUESTED", at="2026-12-10T09:00:00Z"), rv("carol", model="google/x", vendor="google")])
        self.assertEqual(approved(p), ["carol"])
        self.assertFalse(sq.merge_ready(p)[0])
        code, res = run(["merge-queue", "--handle", L, "--session", "x"], snap(prs=[p]))
        self.assertEqual(res["count"], 0)

    def test_k3_by_paths_only(self):
        one = [rv()]
        # метка guard-change класс не задаёт: `tools/merge` решает по путям
        self.assertEqual(sq.evaluate_approvals(mpr(one, labels=["guard-change"]))["class"], "K1")
        p = mpr(one)
        p["files"] = ["AGENTS.md"]
        ev = sq.evaluate_approvals(p, lib.parse_iso(NOW))
        self.assertEqual((ev["class"], ev["needed"], ev["ok"]), ("K3", 1, True))
        p = mpr([])
        p["files"] = ["AGENTS.md"]
        ev = sq.evaluate_approvals(p, lib.parse_iso(NOW))
        self.assertEqual((ev["class"], ev["needed"], ev["ok"]), ("K3", 1, False))
        p = mpr(one)
        p["files"] = ["tools/other.py", "docs/a.md"]
        self.assertTrue(sq.evaluate_approvals(p)["ok"])
        p["files"] = [".github/workflows/ci.yml"]
        self.assertEqual(sq.evaluate_approvals(p)["class"], "K3")
        p["repo"] = "cl4uneck/pig-game-base"
        p["files"] = ["tools/merge.py"]  # путь охранный в политике обоих репозиториев
        self.assertEqual(sq.evaluate_approvals(p)["class"], "K3")
        p["files"] = ["docs/a.md"]
        self.assertEqual(sq.evaluate_approvals(p)["class"], "K0")

    def test_k3_mixed_content_is_reported_not_hidden(self):
        p = mpr([rv(), rv("carol", model="google/g", vendor="google")])
        p["files"] = ["AGENTS.md", "tools/swarm_queue.py"]
        ev = sq.evaluate_approvals(p)
        self.assertEqual((ev["class"], ev["ok"]), ("K3", True))
        self.assertTrue(ev["problems"])  # `tools/merge` без --bootstrap откажет, очередь это показывает
        code, res = run(["review-queue", "--handle", L], snap(prs=[mpr([], files=["AGENTS.md", "x.py"])]))
        self.assertEqual(res["prs"][0]["class_problems"][0][:14], "раздели PR: ох")

    def test_k3_one_approval_other_vendor_only_if_policy_requires(self):
        one_same = mpr([rv("bob", vendor="anthropic", model="anthropic/claude-opus-5-5")], files=["AGENTS.md"])
        # политика: k3.require_other_vendor = false — одного одобрения достаточно (как в `tools/merge`)
        self.assertTrue(sq.evaluate_approvals(one_same)["ok"])
        strict = json.loads(json.dumps(sq.load_policy()))
        strict["k3"]["require_other_vendor"] = True
        self.assertFalse(sq.evaluate_approvals(one_same, pol=strict)["ok"])
        self.assertTrue(sq.evaluate_approvals(
            mpr([rv("bob"), rv("carol", model="google/g", vendor="google")], files=["AGENTS.md"]), pol=strict)["ok"])
        two = mpr([rv("bob"), rv("carol", model="google/g", vendor="google")], files=["AGENTS.md"])
        self.assertTrue(sq.evaluate_approvals(two)["ok"])

    def test_k3_age_does_not_relax(self):
        for created in ("2026-12-06T08:00:00Z", "2026-12-09T08:00:00Z"):
            ev = sq.evaluate_approvals(mpr([], files=["AGENTS.md"], created=created), lib.parse_iso(NOW))
            self.assertEqual((ev["needed"], ev["ok"]), (1, False))

    def test_merge_queue_shows_k3_with_one_approval(self):
        old = mpr([rv()], files=["AGENTS.md"], created="2026-12-09T08:00:00Z")
        code, res = run(["merge-queue", "--handle", L, "--session", "x"], snap(prs=[old]))
        self.assertEqual([r["pr"] for r in res["prs"]], [1])
        self.assertEqual(res["prs"][0]["approvals_needed"], 1)

    def test_k3_by_path_in_queue(self):
        p = mpr([])
        p["files"] = ["tools/merge.py"]
        code, res = run(["merge-queue", "--handle", L, "--session", "x"], snap(prs=[p]))
        self.assertEqual(res["count"], 0)
        code, res = run(["review-queue", "--handle", L], snap(prs=[p]))
        self.assertEqual(res["prs"][0]["class"], "K3")

    def test_policy_and_rules_come_from_merge_py(self):
        """Своей копии правил и запасного списка охранных путей в очереди нет."""
        self.assertEqual(sq.load_policy(), sq.mg.load_policy())
        for name in ("FALLBACK_POLICY", "guard_files", "parse_review_markers", "pr_class"):
            self.assertFalse(hasattr(sq, name), name)

class TestReturns(unittest.TestCase):
    def test_changes_requested_on_old_head_goes_back_to_review_queue(self):
        cr = rv("bob", sha=OTHER, state="CHANGES_REQUESTED", verdict="RETURN_FOR_REVISION")
        p = mpr([cr])  # голова HEAD, возврат на OTHER
        self.assertIsNone(sq.pr_return(p))
        self.assertEqual(sq.stale_returns(p), ["bob"])
        code, res = run(["review-queue", "--handle", "bob"], snap(prs=[p]))
        self.assertEqual([r["pr"] for r in res["prs"]], [1])
        self.assertTrue(res["prs"][0]["re_review"])
        self.assertEqual(res["prs"][0]["re_review_by"], ["bob"])
        res = run(["mine", "--handle", "alice"], snap(prs=[p]))[1]
        self.assertNotIn("returned", [i["kind"] for i in res["items"]])

    def test_current_head_return_waits_for_author(self):
        cr = rv("bob", state="CHANGES_REQUESTED", verdict="RETURN_FOR_REVISION")
        p = mpr([cr])
        self.assertEqual(sq.pr_return(p)["by"], "bob")
        self.assertEqual(run(["review-queue", "--handle", "carol"], snap(prs=[p]))[1]["count"], 0)
        res = run(["mine", "--handle", "alice"], snap(prs=[p]))[1]
        self.assertIn("returned", [i["kind"] for i in res["items"]])

    def test_returning_reviewer_comes_first(self):
        old = mpr([rv("bob", sha=OTHER, state="CHANGES_REQUESTED")], created="2026-12-09T10:00:00Z")
        old["number"] = 1
        fresh = mpr([], created="2026-12-01T10:00:00Z")
        fresh["number"] = 2
        res = run(["review-queue", "--handle", "bob"], snap(prs=[fresh, old]))[1]
        self.assertEqual([r["pr"] for r in res["prs"]], [1, 2])
        res = run(["review-queue", "--handle", "carol"], snap(prs=[fresh, old]))[1]
        self.assertEqual([r["pr"] for r in res["prs"]], [2, 1])

    def test_markers_canonical_and_legacy_space(self):
        canon = sq.head_marker({"body": marker(verdict="RETURN_FOR_REVISION")}, HEAD)
        self.assertEqual(canon["verdict"], "RETURN FOR REVISION")
        legacy = sq.head_marker({"body": f"<!-- agent-review sha={HEAD} verdict=RETURN FOR REVISION -->"}, HEAD)
        self.assertEqual(legacy["verdict"], "RETURN FOR REVISION")
        self.assertIsNone(sq.head_marker({"body": marker(sha=OTHER)}, HEAD))
        p = mpr([rv("bob", state="COMMENTED", body=f"<!-- agent-review sha={HEAD} verdict=RETURN FOR REVISION -->")])
        self.assertEqual(sq.pr_return(p)["via"], "agent-review")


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
        ]
        for a, b, want in cases:
            with self.subTest(a=a, b=b):
                self.assertEqual(sq.globs_overlap(a, b), want)
                self.assertEqual(sq.globs_overlap(b, a), want)

    def test_claim_without_labels_blocks_zone(self):
        busy = issue(1, "A0", status="status:ready", files=["Assets/Scenes"])  # метки отстали от ref
        s = snap([busy, issue(2, "A1", files=["Assets/Scenes/Main.unity"]), issue(3, "A2", files=["tools/a.py"])],
                 claims=[claim(1, C)])
        res = run(["next", "--handle", L], s)[1]
        self.assertEqual(cand(res), [3])
        self.assertEqual(refused(res, 2)["reasons"][0], {"code": "file_zone_conflict", "detail": 1})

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

    def test_limit_unknown_hint_and_cap(self):
        s = snap([issue(i, f"T{i}", labels=[f"prio:{i}"]) for i in (1, 2, 3, 4)])
        res = run(["next", "--handle", L], s)[1]
        self.assertEqual((cand(res), res["hint"], res["max_effective"]), ([1, 2], "limit_unknown_max_2_tasks", 2))
        res = run(["next", "--handle", L, "--max", "5"], s)[1]
        self.assertEqual(cand(res), [1, 2])
        res = run(["next", "--handle", L, "--max", "1"], s)[1]
        self.assertEqual(cand(res), [1])
        res = run(["next", "--handle", L, "--left-pct", "90", "--max", "3"], s)[1]
        self.assertEqual((cand(res), "hint" in res), ([1, 2, 3], False))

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


PUSH = "2026-12-10T09:30:00Z"       # серверное время push головы HEAD
BEFORE_PUSH = "2026-12-10T09:15:00Z"
AFTER_PUSH = "2026-12-10T09:45:00Z"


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
    """P1 #1: сетевой `GitHubError` и не-`list` в ответе timeline не роняют снимок и не дают «безопасно»."""

    def test_try_get_swallows_github_error(self):
        self.assertIsNone(sq._try_get(CrOnlyGitHub("timeline"), "repos/o/r/issues/1/timeline"))

    def test_try_get_none_when_response_is_not_a_list(self):
        # `dict` вместо списка — недостоверные данные, а не «timeline пуст»
        self.assertIsNone(sq._try_get(CrOnlyGitHub("timeline", {"message": "ok"}, error=False),
                                      "repos/o/r/issues/1/timeline", want=list))
        self.assertEqual(sq._try_get(CrOnlyGitHub("timeline", [], error=False),
                                     "repos/o/r/issues/1/timeline", want=list), [])

    def test_failed_read_of_removed_human_gate_is_not_safe(self):
        """PR с искажённым ответом timeline остаётся K4: снятая `human-gate` не считается безопасной."""
        class Fake:
            def now(self):
                return lib.utc_now()

            def api(self, method, path, fields=None, paginate=False):
                if path.endswith("/timeline"):
                    raise sq.GitHubError("gh api GET " + path + ": rc=1: сеть недоступна")
                raise sq.QueueError("нет данных")
        # сетевой сбой чтения PR-timeline -> timeline None -> human-gate когда-либо неизвестна -> K4
        self.assertIsNone(sq._try_get(Fake(), "repos/o/r/issues/1/timeline", want=list))
        p = mpr([rv()])
        p.update(timeline=None, human_gate_ever=None, push_records=[])
        self.assertEqual(sq.evaluate_approvals(p)["class"], "K4")


class TestServerPushTime(unittest.TestCase):
    """P1 #2: клиентская дата коммита не заменяет серверное время push в `supersedes`."""

    def _pr(self, push_records=None, **kw):
        p = mpr([rv("bob", sha=OTHER, state="CHANGES_REQUESTED", at=BEFORE_PUSH),
                 rv("carol", model="google/gemini-3", vendor="google", at="2026-12-10T10:00:00Z",
                    body="RECOMMEND MERGE\n<!-- agent-review sha=%s verdict=RECOMMEND_MERGE "
                         "reviewer_model=google/gemini-3 reviewer_vendor=google supersedes=bob -->" % HEAD)], **kw)
        p["head_committed_at"] = PUSH  # клиентская дата коммита — вводит в заблуждение, если ей верить
        p["push_records"] = push_records if push_records is not None else []
        p["branch"] = "task/1"
        p["created_at"] = "2026-12-09T08:00:00Z"
        return p

    def test_no_push_records_does_not_supersede_by_client_date(self):
        """Без `push_records` старый `CHANGES_REQUESTED` не снимается `supersedes` по дате коммита."""
        p = self._pr()
        self.assertIsNone(sq.push_time(p, exact=True))
        ev = sq.evaluate_approvals(p)
        self.assertFalse(ev["ok"])
        self.assertTrue(any("bob" in r and "CHANGES_REQUESTED" in r for r in ev["reasons"]), ev["reasons"])
        del p["push_records"]
        self.assertIsNone(sq.push_time(p, exact=True))
        self.assertFalse(sq.evaluate_approvals(p)["ok"])

    def test_push_of_another_sha_does_not_count(self):
        """Запись `activity` чужого SHA: время push текущей головы неизвестно — `supersedes` не снимает."""
        p = self._pr([{"activity_type": "push", "timestamp": PUSH, "after": OTHER,
                       "ref": "refs/heads/task/1"}])
        self.assertIsNone(sq.push_time(p, exact=True))
        self.assertFalse(sq.evaluate_approvals(p)["ok"])

    def test_server_push_of_head_does_supersede(self):
        """Серверное время push текущей головы есть: возврат до push снимается `supersedes`."""
        p = self._pr([{"activity_type": "push", "timestamp": PUSH, "after": HEAD,
                       "ref": "refs/heads/task/1"}])
        self.assertEqual(sq.push_time(p, exact=True), lib.parse_iso(PUSH))
        self.assertEqual(sq.evaluate_approvals(p)["reasons"], [])


class TestHumansFromOriginMain(unittest.TestCase):
    """P1 #3: `humans.txt` читается с `origin/main`; рабочая копия — только запасной путь."""

    def setUp(self):
        self._saved = sq._HUMANS

    def tearDown(self):
        sq._HUMANS = self._saved

    def test_origin_main_wins_over_worktree_copy(self):
        sq._HUMANS = None
        real_show = sq.mg.show
        seen = []

        def fake_show(ref, rel):
            seen.append((ref, rel))
            return "alice\n# комментарий\n\n@Bob\n"

        sq.mg.show = fake_show
        try:
            with patch.object(Path, "read_text", side_effect=AssertionError("worktree read")):
                humans = sq.load_humans()
        finally:
            sq.mg.show = real_show
        self.assertEqual(humans, {"alice", "bob"})
        self.assertEqual(seen, [("origin/main", "docs/team/humans.txt")])

    def test_worktree_copy_is_fallback_only(self):
        sq._HUMANS = None
        real_show = sq.mg.show
        sq.mg.show = lambda ref, rel: None  # git show недоступен
        try:
            humans = sq.load_humans()
        finally:
            sq.mg.show = real_show
        self.assertEqual(humans, sq.mg.parse_humans(sq.HUMANS_PATH.read_text(encoding="utf-8")))

    def test_tests_can_still_replace_cache(self):
        self.assertTrue(hasattr(sq, "_HUMANS"))


class TestReReviewAfterPush(unittest.TestCase):
    """P2: `CHANGES_REQUESTED` на старой голове, поданный ПОСЛЕ пуша, — не `re_review`."""

    def _p(self, submitted):
        p = mpr([rv("bob", sha=OTHER, state="CHANGES_REQUESTED", verdict="RETURN_FOR_REVISION", at=submitted)])
        p["branch"] = "task/1"
        p["push_records"] = [{"activity_type": "push", "timestamp": PUSH, "after": HEAD,
                              "ref": "refs/heads/task/1"}]
        return p

    def test_return_before_push_is_re_review(self):
        p = self._p(BEFORE_PUSH)
        self.assertEqual(sq.stale_returns(p), ["bob"])
        res = run(["review-queue", "--handle", "bob"], snap(prs=[p]))[1]
        self.assertEqual(res["prs"][0]["pr"], 1)
        self.assertTrue(res["prs"][0]["re_review"])
        self.assertEqual(res["prs"][0]["re_review_by"], ["bob"])

    def test_return_after_push_is_not_re_review(self):
        """Автор после возврата ничего не пушил: замечания ещё не отвечены, `re_review` не ставится."""
        p = self._p(AFTER_PUSH)
        self.assertEqual(sq.stale_returns(p), [])
        code, res = run(["review-queue", "--handle", "bob"], snap(prs=[p]))
        self.assertEqual(code, 0)
        self.assertEqual(res["count"], 1)
        self.assertFalse(res["prs"][0]["re_review"])
        self.assertEqual(res["prs"][0]["re_review_by"], [])

    def test_unknown_push_time_keeps_re_review(self):
        p = self._p(AFTER_PUSH)
        p["push_records"] = []
        self.assertEqual(sq.stale_returns(p), ["bob"])


if __name__ == "__main__":
    unittest.main()
