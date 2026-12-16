"""Сценарии второго ревью PR #867 (SW-ZONES #842, SW-PARTIAL #865) на b2932ec.

1. `next` и `claim` считают активную зону одинаково (`lib.active_zones`).
2. `zones_conflict`: маска `**/ProjectSettings/**` и пара «литерал-файл и маска».
3. `unblock --apply` перепроверяет PR обоих репозиториев, состояние и `updated_at` карточки.
4. `partial_closed` снимает метку только со свежезакрытой issue.
Плюс: `claim` уважает 24-часовой резерв доработки так же, как `next`.
"""

import unittest

from tests.test_swarm_queue import C, CFG, L, S, NetFake, cand, codes, issue, pr, refused, run, sc, snap, sq  # noqa: I001

lib = sq.lib
Q = CFG["queue_repo"]
DEV = CFG["repos"]["development"]
BASE = CFG["repos"]["base"]
HERD = "game/Assets/Scripts/Herd.cs"
SCENE = "game/Assets/Scenes/Main.unity"
OLD = NetFake.OLD


def claim_argv(n, handle=L, session="s1"):
    return ["claim", str(n), "--handle", handle, "--session", session, "--branch", f"task/{n}", "--machine", "m1"]


def world(active_files, pr_specs, candidate_files=(SCENE,), candidate_repo="development"):
    """Один набор данных для снимка (`next`) и живого GitHub (`claim`).

    `pr_specs` — открытые PR задачи #1: `[(repo, number, body, files)]`."""
    rows = [issue(1, "ACTIVE", status="status:in-review", files=list(active_files)),
            issue(2, "CAND", files=list(candidate_files), repo=candidate_repo)]
    prs = [{**pr(n, C, repo=repo, files=files), "body": body} for repo, n, body, files in pr_specs]
    gh = NetFake()
    for row in rows:
        gh.add_issue(row["number"], title=row["title"], body=row["body"], labels=list(row["labels"]))
    for repo, n, body, files in pr_specs:
        gh.add_pr(repo, n, body, files)
    return snap(rows, prs=prs), gh


def next_conflict(s):
    res = run(["next", "--handle", L], s)[1]
    return None if 2 in cand(res) else refused(res, 2).get("file_zone_conflict")


class TestActiveZoneParity(unittest.TestCase):
    """Пункт 1: `next` и `claim` дают один ответ на одном наборе данных."""

    def assert_same(self, s, gh, conflict):
        self.assertEqual(next_conflict(s), conflict)
        code, res = sc.run(claim_argv(2), gh)
        if conflict is None:
            self.assertEqual(code, sc.EXIT_OK, res)
        else:
            self.assertEqual((code, res.get("reason")), (sc.EXIT_LOST, "file_zone_conflict"), res)
            self.assertEqual({k: v for k, v in res["file_zone_conflict"].items() if k != "holder"}, conflict)

    def test_pr_changes_scene_outside_declared_zone(self):
        # issue объявила Herd.cs, PR меняет Main.unity: на b2932ec `next` отказывал, `claim` давал второго владельца
        s, gh = world([HERD], [(DEV, 9, "Closes #1", [SCENE])])
        self.assert_same(s, gh, {"issue": 1, "pr": 9, "candidate_path": SCENE, "active_path": SCENE})

    def test_pr_releases_declared_scene(self):
        # обратный набор: на b2932ec `next` выдавал задачу, `claim` отвечал 3 / file_zone_conflict
        s, gh = world([SCENE], [(DEV, 9, "Closes #1", [HERD])])
        self.assert_same(s, gh, None)

    def test_refs_pr_in_base_repository(self):
        body = f"Refs {Q}#1"
        s, gh = world([HERD], [(BASE, 19, body, [SCENE])], candidate_repo="base")
        self.assert_same(s, gh, {"issue": 1, "pr": 19, "candidate_path": SCENE, "active_path": SCENE})
        # та же сцена, но в другом репозитории: PR базы её не держит
        s, gh = world([HERD], [(BASE, 19, body, [SCENE])])
        self.assert_same(s, gh, None)

    def test_without_pr_declared_zone(self):
        s, gh = world([SCENE], [])
        self.assert_same(s, gh, {"issue": 1, "candidate_path": SCENE, "active_path": SCENE})

    def test_claim_unknown_pr_data_keeps_declared_zone(self):
        # список PR базы не прочитан: объявленная сцена плюс известные файлы PR (консервативно)
        _, gh = world([SCENE], [(DEV, 9, "Closes #1", [HERD])])
        gh.broken.add(BASE)
        code, res = sc.run(claim_argv(2), gh)
        self.assertEqual((code, res["file_zone_conflict"]["active_path"]), (sc.EXIT_LOST, SCENE))
        # файлы PR не прочитаны — тоже объявленная зона
        _, gh = world([SCENE], [(DEV, 9, "Closes #1", [HERD])])
        del gh.pr_files[(DEV, 9)]
        self.assertEqual(sc.run(claim_argv(2), gh)[0], sc.EXIT_LOST)

    def test_claim_without_exclusive_files_reads_no_pulls(self):
        _, gh = world([SCENE], [(DEV, 9, "Closes #1", [SCENE])], candidate_files=["tools/a.py"])
        self.assertEqual(sc.run(claim_argv(2), gh)[0], sc.EXIT_OK)
        self.assertFalse([c for c in gh.calls if "/pulls" in c[1]])


class TestZonesConflictMasks(unittest.TestCase):
    """Пункт 2."""

    def test_review_pairs(self):
        cases = [
            ("game/ProjectSettings/Farm.asset", "**/ProjectSettings/**", True),
            ("game/ProjectSettings/ProjectVersion.txt", "**/ProjectSettings/**", True),
            ("game/ProjectSettings", "**/ProjectSettings/**", True),
            ("game/Assets/Scenes/Beach.unity", "**/Net/*.unity", False),
            ("game/Assets/Net/Beach.unity", "**/Net/*.unity", True),
            ("game/**", "**/ProjectSettings/**", False),
        ]
        for a, b, want in cases:
            with self.subTest(a=a, b=b):
                self.assertEqual(lib.zones_conflict([a], [b], CFG), want)
                self.assertEqual(lib.zones_conflict([b], [a], CFG), want)


def zombie_snapshot(**partial):
    s = snap([issue(1, "Z1", status="status:in-review", created=OLD)])
    if partial:
        s["partial_prs"] = {"1": {"repo": Q, "number": 501, "author": L, "merged_at": "2026-12-10T09:00:00Z",
                                  "body": "Refs #1\n\n## Остаток\n- Пункт — можно делать\n", "url": "u"}}
    return s


def apply_unblock(s, gh):
    code, res = sq.run(["unblock", "--apply", "--handle", L], gh=gh, snapshot=s, cfg=CFG)
    return code, res


class TestUnblockLiveRecheck(unittest.TestCase):
    """Пункт 3: зомби in-review и `partial_delivery` по устаревшему снимку не применяются."""

    def gh(self, **kw):
        gh = NetFake()
        gh.add_issue(1, labels=["status:in-review", "type:task"], **kw)
        return gh

    def check_skip(self, s, gh, reason):
        code, res = apply_unblock(s, gh)
        self.assertEqual((code, res["applied"]), (sq.EXIT_OK, []), res)
        self.assertEqual(res["skipped"], [{"issue": 1, "reason": reason}])
        self.assertEqual(gh.cli_calls, [])
        self.assertEqual(gh.issues[1]["labels"], ["status:in-review", "type:task"])

    def test_paths_and_stale_data(self):
        for partial in (False, True):
            s = zombie_snapshot(partial=True) if partial else zombie_snapshot()
            plan = run(["unblock"], s)[1]["plan"]
            self.assertEqual([p["reason"] for p in plan], ["partial_delivery" if partial else "in_review_without_pr"])
            with self.subTest(partial=partial, case="reopened PR in development"):
                gh = self.gh()
                gh.add_pr(DEV, 9, "Closes #1", [HERD])
                self.check_skip(s, gh, "open_pr")
            with self.subTest(partial=partial, case="reopened PR in base via Refs"):
                gh = self.gh()
                gh.add_pr(BASE, 19, f"Refs {Q}#1", ["decisions/README.md"])
                self.check_skip(s, gh, "open_pr")
            with self.subTest(partial=partial, case="card updated within grace period"):
                self.check_skip(s, self.gh(updated_at="2026-12-10T11:30:00Z"), "recently_updated")
            with self.subTest(partial=partial, case="PR list of base unreadable"):
                gh = self.gh()
                gh.broken.add(BASE)
                self.check_skip(s, gh, "pr_data_incomplete")
            with self.subTest(partial=partial, case="no updated_at"):
                gh = self.gh()
                del gh.issues[1]["updated_at"]
                self.check_skip(s, gh, "incomplete_data")
            with self.subTest(partial=partial, case="closed meanwhile"):
                gh = self.gh(state="closed")
                code, res = apply_unblock(s, gh)
                self.assertEqual((res["applied"], res["skipped"]),
                                 ([], [{"issue": 1, "reason": "state_changed", "state": "closed"}]))
                self.assertEqual(gh.cli_calls, [])
            with self.subTest(partial=partial, case="control: still a zombie"):
                gh = self.gh()
                code, res = apply_unblock(s, gh)
                self.assertEqual((code, res["applied"]), (sq.EXIT_OK, [1]), res)
                self.assertEqual(gh.cli_calls[0][:7], ("issue", "edit", "1", "--repo", Q,
                                                       "--remove-label", "status:in-review"))


class TestPartialClosedFresh(unittest.TestCase):
    """Пункт 4: снимок застал issue закрытой, к применению её переоткрыли в `blocked`."""

    def test_reopened_card_keeps_label(self):
        s = snap([issue(1, "T", state="closed", status="", labels=["partial-delivery"])])
        self.assertEqual([p["reason"] for p in run(["unblock"], s)[1]["plan"]], ["partial_closed"])
        gh = NetFake()
        gh.add_issue(1, labels=["status:blocked", "type:task", "partial-delivery"])
        code, res = apply_unblock(s, gh)
        self.assertEqual((code, res["applied"]), (sq.EXIT_OK, []))
        self.assertEqual(res["skipped"], [{"issue": 1, "reason": "state_changed", "state": "open"}])
        self.assertEqual(gh.cli_calls, [])
        self.assertIn("partial-delivery", gh.issues[1]["labels"])
        # контроль: issue по-прежнему закрыта — метка снимается
        gh = NetFake()
        gh.add_issue(1, labels=["type:task", "partial-delivery"], state="closed")
        code, res = apply_unblock(s, gh)
        self.assertEqual((code, res["applied"]), (sq.EXIT_OK, [1]))


class TestClaimRevisionReserve(unittest.TestCase):
    """Замечание: прямой `claim` уважает резерв доработки так же, как `next` (`partial_revision_reserved`)."""

    MERGED = "2026-12-10T06:00:00Z"  # NOW 12:00: прошло 6 ч из 24

    def setUp(self):
        self.row = issue(710, "GAP", status="status:ready", labels=["partial-delivery"])
        self.pr = {"repo": Q, "number": 1210, "author": L, "merged_at": self.MERGED, "body": "Refs #710", "url": "u"}
        self.gh = NetFake()
        self.gh.add_issue(710, title=self.row["title"], body=self.row["body"], labels=list(self.row["labels"]))
        self.gh.timelines[710] = [{"event": "cross-referenced", "source": {"type": "issue", "issue": {
            "number": 1210, "body": "Refs #710", "user": {"login": L}, "html_url": "u",
            "repository": {"full_name": Q}, "pull_request": {"merged_at": self.MERGED}}}}]

    def test_other_participant_denied_like_next(self):
        s = snap([self.row])
        s["partial_prs"] = {"710": self.pr}
        self.assertEqual(codes(refused(run(["next", "--handle", S], s)[1], 710)), ["partial_revision_reserved"])
        code, res = sc.run(claim_argv(710, handle=S), self.gh)
        self.assertEqual((code, res["reason"], res["reserved_for"]),
                         (sc.EXIT_DENIED, "partial_revision_reserved", L), res)
        self.assertNotIn("refs/heads/claim/710", self.gh.refs)

    def test_author_allowed_and_reserve_expires(self):
        self.assertEqual(sc.run(claim_argv(710, handle=L), self.gh)[0], sc.EXIT_OK)
        self.setUp()
        self.gh.advance(hours=19)  # 25 ч после слияния
        self.assertEqual(sc.run(claim_argv(710, handle=S), self.gh)[0], sc.EXIT_OK)

    def test_unreadable_timeline_is_error(self):
        del self.gh.timelines[710]
        code, res = sc.run(claim_argv(710, handle=S), self.gh)
        self.assertEqual(code, sc.EXIT_ERROR, res)
        self.assertNotIn("refs/heads/claim/710", self.gh.refs)


if __name__ == "__main__":
    unittest.main()
