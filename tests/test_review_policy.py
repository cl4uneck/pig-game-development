"""Review and merge eligibility, evaluated locally on recorded evidence."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))
import team_data as lib
import review_policy as rules
from session_events import parse_iso
from test_team_data import render_marker

NOW = "2026-12-10T12:00:00Z"
CFG = lib.load_config()
L, C, S = "o-e-lytvynskyi", "cl4uneck", "Serafym-lab"


def review(user, sha, verdict="RECOMMEND MERGE", state="APPROVED", at="2026-12-10T10:00:00Z", commit=None,
           model="m", vendor="v", body=None):
    verdict = verdict.replace(" ", "_")
    if body is None:
        body = f"<!-- agent-review sha={sha} verdict={verdict} reviewer_model={model} reviewer_vendor={vendor} -->"
    return {"user": user, "state": state, "commit_id": commit or sha, "submitted_at": at, "body": body}


def pr(n, author, head="aaaaaaa1", issue_n=None, labels=(), reviews=(), commit_authors=None, checks="success",
       session="sess-author", repo="cl4uneck/pig-game-development", draft=False, created="2026-12-09T10:00:00Z",
       task_id=None, files=("tools/x.py",), pushed=None, mergeable="MERGEABLE", base="main"):
    """`pushed` — серверное время push головы (`activity`); `files` по умолчанию вне зоны самослияния."""
    marker = render_marker("pr", {"task_id": task_id or "", "issue": issue_n or 0, "session": session,
                                      "author_model": "claude-x", "author_vendor": "anthropic"})
    row = {"repo": repo, "number": n, "title": f"PR {n}", "author": author, "branch": f"task/{n}", "head": head,
           "labels": list(labels), "body": marker, "draft": draft, "created_at": created, "updated_at": created,
           "files": list(files), "reviews": list(reviews), "commit_authors": commit_authors if commit_authors is not None else [author],
           "commit_authors_unlinked": False, "mergeable": mergeable, "base": base,
           "checks": {"state": checks, "total": 1, "failed": ["ci"] if checks == "failure" else [], "pending": [],
                      "passed": list(CFG["required_checks"].get(repo, [])) if checks != "none" else []}}
    row["push_records"] = [{"activity_type": "push", "timestamp": pushed, "after": head,
                            "ref": f"refs/heads/task/{n}"}] if pushed else []
    return row
DEV, BASE = "cl4uneck/pig-game-development", "cl4uneck/pig-game-base"
HEAD, OLD = "a" * 40, "b" * 40
HUMANS = frozenset({L.lower(), C.lower(), S.lower()})
NOW_DT = parse_iso(NOW)
RECENT_PUSH = "2026-12-10T02:00:00Z"   # 10 ч назад
OLD_PUSH = "2026-12-09T06:00:00Z"      # 30 ч назад


def returned(push=OLD_PUSH, extra=(), **kw):
    """PR автора C: S вернул его на старой голове до push, автор запушил новую голову в `push`."""
    reviews = [review(S, OLD, "RETURN FOR REVISION", "CHANGES_REQUESTED", at="2026-12-09T01:00:00Z"), *extra]
    return pr(1, C, head=HEAD, reviews=reviews, pushed=push, **kw)


def eligible_reviews(handle, *prs):
    # Compare the policy results on fixtures without dispatching review work.
    slots = [(p["number"], rules.review_slot(p, handle, HUMANS, NOW_DT)) for p in prs]
    return sorted(((n, slot["re_review"]) for n, slot in slots if slot["ok"]),
                  key=lambda item: not item[1])


class TestSelfMergeZone(unittest.TestCase):
    def test_config_has_both_repos(self):
        self.assertEqual(set(CFG["self_merge"]), {DEV, BASE})
        for repo in (DEV, BASE):
            self.assertEqual(set(CFG["self_merge"][repo]), {"allow", "deny"})

    def test_development_zone(self):
        cases = [
            (["docs/a.md"], True), (["logs/sessions/s.json"], False), (["logs/contributors/c.json"], True), (["README.md"], True),
            (["tools/README.md"], True), (["Docs/Team/A.MD"], True), (["docs\\a.md"], True),
            (["docs/team/machines.yaml"], True),
            (["AGENTS.md"], False), (["sub/AGENTS.md"], False), (["CLAUDE.md"], False), (["docs/CLAUDE.md"], False),
            ([".agents/skills/x/SKILL.md"], False), ([".claude/a.md"], False), ([".codex/a.md"], False),
            ([".github/a.md"], False), ([".githooks/README.md"], False), (["tools/x.py"], False),
            (["docs/a.md", "tools/x.py"], False), ([], False), (["agents.md"], False),
        ]
        for files, want in cases:
            with self.subTest(files=files):
                self.assertEqual(rules.in_self_merge_zone(files, CFG, DEV), want)

    def test_base_zone(self):
        cases = [
            (["research/x.md"], True), (["production/roadmap/a.json"], True), (["design/a.png", "log/x.md"], True),
            (["decisions/README.md"], False), (["decisions/adr/ADR-9.md"], False), (["tools/x.py"], False),
            (["AGENTS.md"], False), (["production/AGENTS.md"], False), ([".github/workflows/x.yml"], False),
            (["research/x.md", "decisions/README.md"], False),
        ]
        for files, want in cases:
            with self.subTest(files=files):
                self.assertEqual(rules.in_self_merge_zone(files, CFG, BASE), want)

    def test_unknown_repo_or_no_config_needs_review(self):
        self.assertFalse(rules.in_self_merge_zone(["docs/a.md"], CFG, "other/repo"))
        self.assertFalse(rules.in_self_merge_zone(["docs/a.md"], {}, DEV))
        self.assertFalse(rules.in_self_merge_zone(["docs/a.md"], {"self_merge": {DEV: {"deny": []}}}, DEV))

    def test_glob_semantics(self):
        self.assertTrue(rules.matches("a/b/c.md", ["**/*.md"]))
        self.assertTrue(rules.matches("c.md", ["**/*.md"]))
        self.assertFalse(rules.matches("a/c.md", ["*.md"]))
        self.assertTrue(rules.matches("logs/x", ["logs/**"]))
        self.assertFalse(rules.matches("logsx/x", ["logs/**"]))


class TestMergeState(unittest.TestCase):
    def state(self, p, gated=None):
        return rules.merge_state(p, CFG, HUMANS, "main", gated)

    def test_approved_on_head_is_ready(self):
        ev = self.state(pr(1, C, head=HEAD, reviews=[review(S, HEAD)]))
        self.assertEqual((ev["ok"], ev["approved_by"], ev["reasons"]), (True, [S], []))

    def test_required_checks_policy_is_explicit_and_valid(self):
        self.assertEqual(rules.required_checks(CFG, DEV), ["checks / diff", "checks / python", "checks / dotnet"])
        self.assertEqual(rules.required_checks(CFG, BASE), [])
        for policy in (None, {}, {DEV: None}, {DEV: "checks / diff"}, {DEV: [True]}, {DEV: [" "]}):
            with self.subTest(policy=policy), self.assertRaisesRegex(ValueError, "required_checks"):
                rules.merge_state(pr(1, C), {**CFG, "required_checks": policy}, HUMANS)

    def test_reason_codes_in_order(self):
        p = pr(1, C, head=HEAD, draft=True, base="dev", mergeable="CONFLICTING", checks="failure",
               labels=["human-gate"], reviews=[review(S, HEAD, "RETURN FOR REVISION", "CHANGES_REQUESTED")])
        self.assertEqual(self.state(p)["reasons"], ["draft", "not_main", "conflict", "checks_red", "human_gate",
                                                    "changes_requested", "needs_review"])
        self.assertEqual(self.state(pr(1, C, checks="pending"))["reasons"], ["checks_pending", "needs_review"])

    def test_changes_requested_on_head_blocks_even_with_approval(self):
        p = pr(1, C, head=HEAD, reviews=[review(S, HEAD), review(L, HEAD, "RETURN FOR REVISION",
                                                                     "CHANGES_REQUESTED", at="2026-12-10T11:00:00Z")])
        ev = self.state(p)
        self.assertEqual((ev["ok"], ev["changes_requested_by"], ev["approved_by"]), (False, [L], [S]))
        # тот же ревьюер одобрил после своего возврата — возврат снят
        p["reviews"].append(review(L, HEAD, at="2026-12-10T11:30:00Z"))
        self.assertTrue(self.state(p)["ok"])

    def test_old_head_changes_requested_does_not_block(self):
        p = pr(1, C, head=HEAD, reviews=[review(L, OLD, "RETURN FOR REVISION", "CHANGES_REQUESTED"),
                                         review(S, HEAD, at="2026-12-10T11:00:00Z")])
        self.assertTrue(self.state(p)["ok"])

    def test_approval_must_be_from_participant_not_author(self):
        self.assertFalse(self.state(pr(1, C, head=HEAD, reviews=[review("stranger", HEAD)]))["ok"])
        self.assertFalse(self.state(pr(1, C, head=HEAD, reviews=[review(C, HEAD)]))["ok"])
        # одобрил автор одного из коммитов PR — не считается
        self.assertFalse(self.state(pr(1, C, head=HEAD, commit_authors=[C, S], reviews=[review(S, HEAD)]))["ok"])
        # логины сравниваются без учёта регистра
        self.assertTrue(self.state(pr(1, C, head=HEAD, reviews=[review(S.upper(), HEAD)]))["ok"])

    def test_self_merge_needs_no_review_but_still_needs_green_and_no_gate(self):
        p = pr(1, C, head=HEAD, files=["docs/a.md"])
        self.assertTrue(self.state(p)["ok"])
        self.assertTrue(self.state(p)["self_merge"])
        self.assertEqual(self.state(pr(1, C, files=["docs/a.md"], checks="failure"))["reasons"], ["checks_red"])
        self.assertEqual(self.state(p, gated=True)["reasons"], ["human_gate"])
        p["reviews"] = [review(S, HEAD, "RETURN FOR REVISION", "CHANGES_REQUESTED")]
        self.assertEqual(self.state(p)["reasons"], ["changes_requested"])

    def test_unknown_mergeable_and_base_do_not_block(self):
        p = pr(1, C, head=HEAD, reviews=[review(S, HEAD)], mergeable=None, base=None)
        self.assertTrue(self.state(p)["ok"])
        p["mergeable"] = "UNKNOWN"
        self.assertTrue(self.state(p)["ok"])


class TestOneReviewer(unittest.TestCase):

    def test_return_on_old_head_within_24h_belongs_to_reviewer(self):
        p = returned(RECENT_PUSH)
        self.assertEqual(eligible_reviews(L, p), [])
        self.assertEqual(eligible_reviews(S, p), [(1, True)])

    def test_return_on_old_head_after_24h_is_free(self):
        p = returned(OLD_PUSH)
        self.assertEqual(eligible_reviews(L, p), [(1, False)])
        self.assertEqual(eligible_reviews(S, p), [(1, True)])

    def test_review_on_new_head_keeps_the_pr(self):
        p = returned(OLD_PUSH, extra=[review(S, HEAD, "", "COMMENTED", at="2026-12-10T08:00:00Z", body="ok")])
        self.assertEqual(eligible_reviews(L, p), [])

    def test_push_time_unknown_keeps_the_pr_and_commit_date_is_fallback(self):
        p = returned(None)
        self.assertEqual(eligible_reviews(L, p), [])
        p["head_committed_at"] = OLD_PUSH
        self.assertEqual(eligible_reviews(L, p), [(1, False)])

    def test_push_record_of_head_wins_over_older_branch_push(self):
        p = returned(RECENT_PUSH)
        p["push_records"].insert(0, {"activity_type": "push", "timestamp": "2026-12-08T00:00:00Z", "after": OLD,
                                     "ref": "refs/heads/task/1"})
        self.assertEqual(rules.push_time(p), parse_iso(RECENT_PUSH))
        self.assertEqual(eligible_reviews(L, p), [])

    def test_approve_on_old_head_keeps_the_pr_with_same_reviewer(self):
        p = pr(1, C, head=HEAD, reviews=[review(S, OLD)], pushed=OLD_PUSH)
        self.assertEqual(eligible_reviews(L, p), [])
        self.assertEqual(eligible_reviews(S, p), [(1, False)])

    def test_any_review_state_takes_the_pr(self):
        p = pr(1, C, head=HEAD, reviews=[review(S, OLD, "", "COMMENTED", body="вопрос")], pushed=OLD_PUSH)
        self.assertEqual(eligible_reviews(L, p), [])

    def test_non_participant_review_does_not_take_the_pr(self):
        p = pr(1, C, head=HEAD, reviews=[review("copilot-bot", OLD, "", "COMMENTED", body="x")])
        self.assertEqual(eligible_reviews(L, p), [(1, False)])

    def test_current_head_return_waits_for_author_and_approved_is_done(self):
        back = pr(1, C, head=HEAD, reviews=[review(S, HEAD, "RETURN FOR REVISION", "CHANGES_REQUESTED")])
        self.assertEqual(eligible_reviews(S, back), [])
        self.assertEqual(eligible_reviews(L, back), [])
        done = pr(2, C, head=HEAD, reviews=[review(S, HEAD)])
        self.assertEqual(eligible_reviews(L, done), [])
        self.assertEqual(eligible_reviews(S, done), [])

    def test_re_review_goes_first(self):
        fresh = pr(2, L, head="c" * 40, created="2026-12-01T00:00:00Z")
        p = returned(RECENT_PUSH)
        self.assertEqual(eligible_reviews(S, fresh, p), [(1, True), (2, False)])

    def test_review_slot_reasons(self):
        self.assertEqual(rules.review_slot(pr(1, C), C, HUMANS, NOW_DT)["reason"], "author")
        slot = rules.review_slot(returned(RECENT_PUSH), L, HUMANS, NOW_DT)
        self.assertEqual((slot["ok"], slot["reason"], slot["reviewer"]), (False, "other_reviewer", S.lower()))


class TestHumansFromOriginMain(unittest.TestCase):

    def test_origin_main_wins_over_worktree_copy(self):
        seen = []

        def fake_show(ref, rel):
            seen.append((ref, rel))
            return "alice\n# комментарий\n\n@Bob\n"

        with patch.object(rules, "git_show", fake_show), \
                patch.object(Path, "read_text", side_effect=AssertionError("worktree read")):
            humans = rules.load_humans()
        self.assertEqual(humans, {"alice", "bob"})
        self.assertEqual(seen, [("origin/main", "docs/team/humans.txt")])

    def test_worktree_copy_is_fallback_only(self):
        with patch.object(rules, "git_show", lambda ref, rel: None):
            humans = rules.load_humans()
        self.assertEqual(humans, rules.parse_humans(rules.HUMANS_PATH.read_text(encoding="utf-8")))


class TestNoMergeScript(unittest.TestCase):
    def test_merge_script_is_gone_and_queue_does_not_import_it(self):
        for name in ("merge", "merge.cmd", "merge.py", "merge_policy.json"):
            self.assertFalse((ROOT / "tools" / name).exists(), name)
        self.assertNotIn("merge", sys.modules)


if __name__ == "__main__":
    unittest.main()
