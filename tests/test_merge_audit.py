"""Tests for .github/scripts/main_audit.py (marker swarm:merge) and the workflow."""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / ".github/scripts/main_audit.py"


class MainAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.fake = self.tmp / "gh"
        self.fake.mkdir()
        self.env = dict(os.environ, GH_FAKE_DIR=str(self.fake), GH_REPO="o/r",
                        PIG_AUDIT_RETRY_DELAY="0", PIG_AUDIT_PULLS_ATTEMPTS="1")
        self.env.pop("AUDIT_DIR", None)
        self.script = SCRIPT

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, key, data):
        (self.fake / f"{key}.json").write_text(json.dumps(data))

    def calls(self, key):
        log = self.fake / "calls.jsonl"
        rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return [r for r in rows if r["key"] == key]

    SHA, HEAD = "3" * 40, "9" * 40

    @classmethod
    def merged(cls, sha=None, number=1, labels=(), author="alice-agent"):
        return [{"number": number, "merged_at": "2026-12-10T10:00:00Z",
                 "merge_commit_sha": sha or cls.SHA, "base": {"ref": "main"},
                 "labels": [{"name": n} for n in labels], "user": {"login": author},
                 "head": {"sha": cls.HEAD}}]

    @classmethod
    def approval(cls, login="cl4uneck", commit=None, state="APPROVED"):
        return {"user": {"login": login}, "state": state, "commit_id": commit or cls.HEAD}

    def audit(self, pulls, comments, reviews=None, event_extra=None, shas=None):
        event = {"before": "1" * 40, "after": "3" * 40, "forced": False,
                 "pusher": {"name": "alice"}, "commits": [], "head_commit": {"id": "3" * 40}}
        event.update(event_extra or {})
        (self.tmp / "event.json").write_text(json.dumps(event))
        shas = shas or ["3" * 40]
        self.put("compare", {"total_commits": len(shas), "commits": [{"sha": x} for x in shas]})
        self.put("commit-pulls", pulls)
        if not (self.fake / "pull.json").exists() and not (self.fake / "pull.error").exists():
            self.put("pull", {})  # merged_by unknown: not a human merge
        self.put("audit-comments", [comments])
        self.put("audit-reviews", [[self.approval()] if reviews is None else reviews])
        return subprocess.run([sys.executable, str(self.script), str(self.tmp / "event.json")],
                              env=self.env, capture_output=True, text=True, encoding="utf-8")

    def marker(self, pr=1, sha=None, user="o-e-lytvynskyi", created="2026-12-10T10:00:05Z"):
        return {"body": f'<!-- swarm:merge {json.dumps({"pr": pr, "sha": sha or self.SHA})} -->',
                "user": {"login": user}, "created_at": created}

    def issue_text(self):
        return " ".join(self.calls("issue-create")[0]["args"])

    def test_clean_push(self):
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])

    def test_direct_commit_opens_issue_with_labels(self):
        out = self.audit([], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        args = self.calls("issue-create")[0]["args"]
        self.assertIn("guard-change", args)
        self.assertIn("prio:1", args)

    def test_merge_without_marker_opens_issue(self):
        out = self.audit(self.merged(), [{"body": "LGTM"}, self.marker(pr=99)])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("swarm:merge", self.issue_text())

    def test_marker_from_non_participant_or_before_merge_flags(self):
        out = self.audit(self.merged(), [self.marker(user="stranger")])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не участник", self.issue_text())
        self.tearDown()
        self.setUp()
        out = self.audit(self.merged(), [self.marker(created="2026-12-10T09:59:59Z")])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("раньше слияния", self.issue_text())

    def test_marker_sha_mismatch_flags(self):
        out = self.audit(self.merged(), [self.marker(sha="f" * 40)])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("merge_commit_sha", self.issue_text())

    def test_forged_marker_without_head_approval_flags(self):
        for reviews in ([], [self.approval(commit="8" * 40)],  # approval on another head
                        [self.approval(login="alice-agent")],  # the author approves himself
                        [self.approval(login="stranger")],  # not a participant
                        [self.approval(state="COMMENTED")], [self.approval(state="DISMISSED")]):
            with self.subTest(reviews=reviews):
                self.tearDown()
                self.setUp()
                out = self.audit(self.merged(), [self.marker()], reviews=reviews)
                self.assertEqual(out.returncode, 1, out.stderr)
                self.assertIn("нет одобрения участника, не автора PR", self.issue_text())

    def test_history_import_merge_commits_pass(self):
        pulls = self.merged(sha="4" * 40, labels=["history-import"])
        out = self.audit(pulls, [self.marker(sha="4" * 40)])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_issue_creation_failure_is_loud_and_nonzero(self):
        (self.fake / "issue-create.error").write_text("HTTP 403")
        (self.fake / "issue-create-nolabels.error").write_text("HTTP 403")
        out = self.audit([], [])
        self.assertEqual(out.returncode, 2)
        self.assertIn("создание issue", out.stderr)
        self.assertIn("HTTP 403", out.stderr)

    def test_issue_falls_back_to_no_labels(self):
        (self.fake / "issue-create.error").write_text("label guard-change not found")
        out = self.audit([], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(len(self.calls("issue-create-nolabels")), 1)

    def test_api_error_exits_nonzero_with_message(self):
        (self.fake / "audit-reviews.error").write_text("HTTP 500")
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 2)
        self.assertIn("main-audit: ошибка", out.stderr)

    def test_pr_with_one_approval_passes(self):
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_pr_without_approval_flags(self):
        out = self.audit(self.merged(), [self.marker()], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("нет одобрения участника, не автора PR", self.issue_text())

    def test_pr_counts_only_latest_formal_review_and_its_head(self):
        approval = dict(self.approval(), submitted_at="2026-12-10T09:00:00Z")
        for state, head, code in (("CHANGES_REQUESTED", self.HEAD, 1),
                                  ("APPROVED", "8" * 40, 1),
                                  ("COMMENTED", self.HEAD, 0)):
            with self.subTest(state=state, head=head):
                later = dict(self.approval("CL4UNECK", head, state),
                             submitted_at="2026-12-10T09:30:00Z")
                out = self.audit(self.merged(), [self.marker()], [later, approval])
                self.assertEqual(out.returncode, code, out.stderr + out.stdout)
                if code:
                    self.assertIn("нужно 1, есть 0", out.stdout)

    def test_pr_only_ignores_dismissal_by_same_reviewer_for_same_review(self):
        approval = dict(self.approval(), submitted_at="2026-12-10T09:00:00Z")
        dismissed = dict(self.approval(state="DISMISSED"), id=42,
                         submitted_at="2026-12-10T09:30:00Z")
        for actor, review_id, code in (("CL4UNECK", 42, 0), ("stranger", 42, 1),
                                       ("cl4uneck", 43, 1)):
            with self.subTest(actor=actor, review_id=review_id):
                self.put("audit-timeline", [[{"event": "review_dismissed", "actor": {"login": actor},
                                             "dismissed_review": {"review_id": review_id}}]])
                out = self.audit(self.merged(), [self.marker()], [approval, dismissed])
                self.assertEqual(out.returncode, code, out.stderr + out.stdout)
                if code:
                    self.assertIn("нужно 1, есть 0", out.stdout)

    def test_two_approvals_of_pr_author_do_not_count(self):
        out = self.audit(self.merged(author="cl4uneck"), [self.marker()],
                         [self.approval("cl4uneck"), self.approval("CL4UNECK")])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_author_approval_does_not_count(self):
        out = self.audit(self.merged(author="cl4uneck"), [self.marker()],
                         [self.approval("cl4uneck")])
        self.assertEqual(out.returncode, 1, out.stderr)

    DEV = "cl4uneck/pig-game-development"
    LOG = {"status": "added",
           "filename": "logs/sessions/2026-12-11_o-e-lytvynskyi_swarm_31e791.json"}
    PR_MARKER = ('<!-- swarm:pr {"session":"sw-1","author_model":"codex/gpt-6.2-sol",'
                 '"author_vendor":"codex"} -->')
    RETURN = f"<!-- agent-review sha={HEAD} verdict=RETURN_FOR_REVISION -->"
    RECOMMEND = (f"<!-- agent-review sha={HEAD} verdict=RECOMMEND_MERGE "
                 "reviewer_model=openai/gpt-6.3-astra reviewer_vendor=openai -->")

    def log_audit(self, *, files=None, changed_files=1, repo=DEV, author="o-e-lytvynskyi",
                  policy=True, body=PR_MARKER, reviews=(), comments=(), event_extra=None):
        self.tree(name=f"root-{len(list(self.tmp.glob('root-*')))}")
        self.env["GH_REPO"] = repo
        if policy is not None:
            policy_text = (REPO / "tools/merge_policy.json").read_text()
            if isinstance(policy, dict):
                config = json.loads(policy_text)
                config["log_automerge"].update(policy)
                policy_text = json.dumps(config)
            elif isinstance(policy, str):
                policy_text = policy
            policy_path = self.script.parents[2] / "tools/merge_policy.json"
            policy_path.parent.mkdir()
            policy_path.write_text(policy_text)
        pulls = self.merged(author=author)
        self.put("pull", dict(pulls[0], body=body, changed_files=changed_files))
        self.put("audit-files", [[self.LOG]] if files is None else files)
        return self.audit(pulls, [self.marker(), *comments], list(reviews), event_extra=event_extra)

    def api_policy(self, data=None):
        if data is None:
            data = (REPO / "tools/merge_policy.json").read_bytes()
        return {"encoding": "base64", "content": base64.encodebytes(data).decode("ascii")}

    def test_k0_log_reads_missing_local_policy_at_before(self):
        self.put("merge-policy", self.api_policy())
        before = "a" * 40
        out = self.log_audit(policy=None, event_extra={"before": before})
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        self.assertEqual(self.calls("merge-policy"), [{
            "key": "merge-policy",
            "args": ["api", f"repos/{self.DEV}/contents/tools/merge_policy.json?ref={before}"],
        }])
        self.assertEqual(self.calls("issue-create"), [])

    def test_k0_log_requires_approval_when_policy_api_fails(self):
        for error, response in (
            ("HTTP 404", None),
            ("network error", None),
            (None, self.api_policy(b"{")),
            (None, {"encoding": "base64", "content": "not!base64"}),
        ):
            with self.subTest(error=error, response=response):
                error_path = self.fake / "merge-policy.error"
                if error:
                    error_path.write_text(error)
                else:
                    error_path.unlink(missing_ok=True)
                    self.put("merge-policy", response)
                previous_calls = len(self.calls("merge-policy"))
                out = self.log_audit(policy=None)
                self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
                self.assertIn("нужно 1, есть 0", out.stdout)
                self.assertEqual(len(self.calls("merge-policy")), previous_calls + 1)

    def test_k0_log_requires_approval_without_trusted_before(self):
        self.put("merge-policy", self.api_policy())
        for event_extra in (
            {"before": "0" * 40}, {"before": ""}, {"before": None}, {"before": "main"},
            {"forced": True},
        ):
            with self.subTest(event_extra=event_extra):
                out = self.log_audit(event_extra=event_extra)
                self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
                self.assertIn("нужно 1, есть 0", out.stdout)
                self.assertEqual(self.calls("merge-policy"), [])
                self.assertEqual(self.calls("audit-files"), [])

    def test_k0_log_ignores_policy_in_pushed_workflow_fallback(self):
        self.env["AUDIT_DIR"] = "pushed"
        self.put("merge-policy", self.api_policy())
        out = self.log_audit()
        self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
        self.assertIn("нужно 1, есть 0", out.stdout)
        self.assertEqual(self.calls("merge-policy"), [])

    def test_k0_log_uses_local_policy_without_api_fallback(self):
        self.put("merge-policy", self.api_policy())
        out = self.log_audit(policy="{")
        self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
        self.assertIn("нужно 1, есть 0", out.stdout)
        self.assertEqual(self.calls("merge-policy"), [])

    def test_k0_log_with_zero_approvals_passes(self):
        out = self.log_audit(author="O-E-LYTVYNSKYI")
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        self.assertEqual(self.calls("issue-create"), [])

    def test_k0_log_uses_all_file_pages(self):
        second = dict(self.LOG, filename=self.LOG["filename"].replace("31e791", "other"))
        out = self.log_audit(files=[[self.LOG], [second]], changed_files=2)
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        self.assertEqual(self.calls("audit-files")[0]["args"], [
            "api", f"repos/{self.DEV}/pulls/1/files?per_page=100", "--paginate", "--slurp",
        ])

    def test_k0_log_exemption_requires_policy_marker_and_complete_own_additions(self):
        for case in (
            {"files": [[dict(self.LOG, status="modified")]]},
            {"files": [[dict(self.LOG, status="removed")]]},
            {"files": [[dict(self.LOG, status="renamed")]]},
            {"files": [[dict(self.LOG, previous_filename="old")]]},
            {"files": [[dict(self.LOG, filename=self.LOG["filename"].replace("o-e-lytvynskyi", "cl4uneck"))]]},
            {"files": [[self.LOG], [{"filename": "README.md", "status": "added"}]], "changed_files": 2},
            {"files": [[self.LOG], [self.LOG]], "changed_files": 2},
            {"repo": "cl4uneck/pig-game-base"},
            {"policy": None},
            {"policy": "{"},
            {"policy": {"enabled": False}},
            {"policy": {"approvals": False}},
            {"policy": {"approvals": 1}},
            {"policy": {"path_pattern": ""}},
            {"policy": {"path_pattern": "["}},
            {"changed_files": 2},
            {"changed_files": 0, "files": [[]]},
            {"author": "stranger"},
            {"body": ""},
            {"body": "> " + self.PR_MARKER},
            {"body": "~~~\n" + self.PR_MARKER + "\n~~~"},
            {"body": self.PR_MARKER.replace('"author_vendor":"codex"', '"author_vendor":"other"')},
            {"body": self.PR_MARKER + '\n<!-- swarm:pr {"session":"sw-2"} -->'},
        ):
            with self.subTest(case=case):
                out = self.log_audit(**case)
                self.assertEqual(out.returncode, 1, out.stderr + out.stdout)

    def test_k0_log_rejects_non_newline_pr_marker_separators(self):
        for separator in ("\u2028", "\x0c"):
            with self.subTest(separator=repr(separator)):
                out = self.log_audit(body="x" + separator + self.PR_MARKER)
                self.assertEqual(out.returncode, 1, out.stderr + out.stdout)

    def test_k0_log_file_api_failure_fails_audit(self):
        (self.fake / "audit-files.error").write_text("HTTP 500")
        out = self.log_audit()
        self.assertEqual(out.returncode, 2, out.stderr + out.stdout)
        self.assertIn("HTTP 500", out.stderr)

    def test_k0_log_blocks_changes_requested_by_any_reviewer(self):
        request = dict(self.approval("stranger", commit="8" * 40, state="CHANGES_REQUESTED"),
                       submitted_at="2026-12-10T09:00:00Z")
        out = self.log_audit(reviews=[request])
        self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
        self.assertIn("CHANGES_REQUESTED", out.stdout)

    def test_k0_log_block_falls_back_to_independent_head_approval(self):
        request = dict(self.approval("stranger", commit="8" * 40, state="CHANGES_REQUESTED"),
                       submitted_at="2026-12-10T09:00:00Z")
        for login, commit, code in (("cl4uneck", self.HEAD, 0),
                                    ("cl4uneck", "8" * 40, 1),
                                    ("o-e-lytvynskyi", self.HEAD, 1)):
            with self.subTest(login=login, commit=commit):
                approval = dict(self.approval(login, commit), body=self.RECOMMEND,
                                submitted_at="2026-12-10T09:30:00Z")
                out = self.log_audit(reviews=[request, approval])
                self.assertEqual(out.returncode, code, out.stderr + out.stdout)
                if code:
                    self.assertIn("нужно 1, есть 0", out.stdout)

    def test_k0_log_return_revokes_same_reviewers_approval_on_head(self):
        approval = dict(self.approval(), body=self.RECOMMEND,
                        submitted_at="2026-12-10T09:00:00Z")
        request = dict(self.approval("CL4UNECK", state="CHANGES_REQUESTED"), body=self.RETURN,
                       submitted_at="2026-12-10T09:30:00Z")
        out = self.log_audit(reviews=[request, approval])
        self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
        self.assertIn("нужно 1, есть 0; K0-log: cl4uneck: CHANGES_REQUESTED", out.stdout)

    def test_k0_log_blocks_return_in_reviews_and_comments(self):
        review = dict(self.approval("stranger", state="COMMENTED"), body=self.RETURN,
                      submitted_at="2026-12-10T09:00:00Z")
        comment = {"user": review["user"], "body": self.RETURN, "created_at": review["submitted_at"]}
        for inputs in ({"reviews": [review]}, {"comments": [comment]}):
            with self.subTest(inputs=inputs):
                out = self.log_audit(**inputs)
                self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
                self.assertIn("RETURN_FOR_REVISION", out.stdout)

    def test_k0_log_later_approval_clears_formal_request(self):
        blocker = dict(self.approval("stranger", state="CHANGES_REQUESTED"),
                       submitted_at="2026-12-10T09:00:00Z")
        approval = dict(self.approval("STRANGER"), submitted_at="2026-12-10T09:30:00Z")
        out = self.log_audit(reviews=[approval, blocker])
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)

    def test_k0_log_unmarked_approval_does_not_clear_return(self):
        blocker = dict(self.approval("stranger", state="CHANGES_REQUESTED"), body=self.RETURN,
                       submitted_at="2026-12-10T09:00:00Z")
        approval = dict(self.approval("STRANGER"), submitted_at="2026-12-10T09:30:00Z")
        out = self.log_audit(reviews=[approval, blocker])
        self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
        self.assertIn("RETURN_FOR_REVISION", out.stdout)
        self.assertNotIn("CHANGES_REQUESTED", out.stdout)

    def test_k0_log_later_approval_on_another_sha_does_not_clear_return(self):
        old_head = "8" * 40
        blocker = dict(self.approval("cl4uneck", state="COMMENTED"), body=self.RETURN,
                       submitted_at="2026-12-10T09:00:00Z")
        approval = dict(self.approval("CL4UNECK", old_head),
                        body=self.RECOMMEND.replace(self.HEAD, old_head),
                        submitted_at="2026-12-10T09:30:00Z")
        out = self.log_audit(reviews=[approval, blocker])
        self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
        self.assertIn("RETURN_FOR_REVISION", out.stdout)

    def test_k0_log_approval_older_than_return_does_not_clear_it(self):
        approval = dict(self.approval("stranger"), submitted_at="2026-12-10T09:00:00Z")
        comment = {"user": approval["user"], "body": self.RETURN.replace(self.HEAD, "8" * 40),
                   "created_at": "2026-12-10T09:30:00Z"}
        out = self.log_audit(reviews=[approval], comments=[comment])
        self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
        self.assertIn("RETURN_FOR_REVISION", out.stdout)

    def test_k0_log_later_unmarked_comment_does_not_clear_return(self):
        comments = [
            {"user": {"login": "stranger"}, "body": self.RETURN,
             "created_at": "2026-12-10T09:00:00Z"},
            {"user": {"login": "stranger"}, "body": "Reviewed again",
             "created_at": "2026-12-10T09:30:00Z"},
        ]
        out = self.log_audit(comments=comments)
        self.assertEqual(out.returncode, 1, out.stderr + out.stdout)
        self.assertIn("RETURN_FOR_REVISION", out.stdout)

    def test_k0_log_later_marker_in_comment_replaces_return_on_same_sha(self):
        first = {"user": {"login": "stranger"}, "body": self.RETURN,
                 "created_at": "2026-12-10T09:00:00Z"}
        for body in (self.RECOMMEND, self.RECOMMEND.replace("RECOMMEND_MERGE", "UNKNOWN")):
            with self.subTest(body=body):
                second = {"user": {"login": "STRANGER"}, "body": body,
                          "created_at": "2026-12-10T09:30:00Z"}
                out = self.log_audit(comments=[second, first])
                self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
                self.assertEqual(self.calls("issue-create"), [])

    def test_k0_log_only_accepts_self_dismissal_of_same_review(self):
        review = dict(self.approval("stranger", state="DISMISSED"), id=42,
                      submitted_at="2026-12-10T09:00:00Z")
        dismissal = {"event": "review_dismissed", "dismissed_review": {"review_id": 42}}
        for actor, code in (("cl4uneck", 1), ("STRANGER", 0)):
            with self.subTest(actor=actor):
                self.put("audit-timeline", [[dict(dismissal, actor={"login": actor})]])
                out = self.log_audit(reviews=[review])
                self.assertEqual(out.returncode, code, out.stderr + out.stdout)

    def test_docs_say_how_to_rerun_and_what_audit_proves(self):
        text = SCRIPT.read_text(encoding="utf-8")
        yml = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        for blob in (text, yml):
            self.assertIn("gh run rerun", blob)
            self.assertIn("NOT prove", blob)

    def test_workflow_uses_trusted_scripts_and_no_merge_py(self):
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.before", text)
        self.assertIn("swarm:merge", text)
        self.assertNotIn("tools/merge.py", text)

    def test_workflow_first_push_falls_back_to_pushed_scripts(self):
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("-f .github/scripts/main_audit.py", text)  # probe of the trusted commit
        self.assertIn("steps.probe.outputs.present != 'true'", text)
        self.assertIn("path: pushed", text)
        self.assertIn("steps.probe.outputs.present == 'true' && '.' || 'pushed'", text)
        self.assertIn("::warning::", text)  # the fallback is written to the log
        self.assertIn("docs/team", text)  # humans.txt travels with the scripts
        self.assertNotIn("tools/lib", text)  # main_audit.py is self-contained
        flat = " ".join(line.lstrip("# ") for line in text.splitlines())
        self.assertIn("NO server-side protection", flat)  # truth about CODEOWNERS
        self.assertNotIn("(CODEOWNERS)", text)

    # --- docs/team/audit-exceptions.txt -------------------------------------------------
    def tree(self, exceptions=None, name="root"):
        """A copy of the script with its own docs/team: the script reads exceptions beside itself."""
        root = self.tmp / name
        (root / ".github/scripts").mkdir(parents=True)
        (root / "docs/team").mkdir(parents=True)
        shutil.copy(SCRIPT, root / ".github/scripts/main_audit.py")
        shutil.copy(REPO / "docs/team/humans.txt", root / "docs/team/humans.txt")
        if exceptions is not None:
            (root / "docs/team/audit-exceptions.txt").write_text(exceptions, encoding="utf-8")
        self.script = root / ".github/scripts/main_audit.py"

    def test_exception_from_trusted_tree_passes_and_is_reported(self):
        self.tree("# разовое\no/r#1  # указание Oleksandr\n")
        out = self.audit(self.merged(), [])  # no marker, no approval
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])
        self.assertIn("ИСКЛЮЧЕНИЕ аудита", out.stderr)
        self.assertIn("ИСКЛЮЧЕНИЕ аудита", json.loads(out.stdout)["notes"][0])

    def test_exception_is_per_pr_number(self):
        self.tree("o/r#2\n")
        out = self.audit(self.merged(number=1), [])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_exception_only_in_pushed_commit_does_not_count(self):
        # The trusted tree (ROOT) has no entry; the pushed commit would add it. The audit
        # never looks at the pushed commit in the normal mode, so the PR is not exempt.
        self.tree(None)
        pushed = self.tmp / "pushed"
        (pushed / "docs/team").mkdir(parents=True)
        (pushed / "docs/team/audit-exceptions.txt").write_text("o/r#1\n", encoding="utf-8")
        out = self.audit(self.merged(), [])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertNotIn("ИСКЛЮЧЕНИЕ", out.stderr)

    def test_first_push_reads_exceptions_of_pushed_commit(self):
        # In the first-push fallback the workflow runs the script from the `pushed` checkout,
        # so ROOT is the pushed commit and its list counts.
        self.tree("o/r#1\n", name="pushed")
        out = self.audit(self.merged(), [])
        self.assertEqual(out.returncode, 0, out.stderr)
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("path: pushed", text)
        self.assertIn("steps.probe.outputs.present == 'true' && '.' || 'pushed'", text)

    def test_other_repository_entry_does_not_match(self):
        self.tree("other/repo#1\nO/R-x#1\n")
        out = self.audit(self.merged(), [])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_repository_name_is_case_insensitive(self):
        self.tree("O/R#1\n")
        out = self.audit(self.merged(), [])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_missing_file_is_empty_list(self):
        self.tree(None)
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_broken_line_is_an_audit_error(self):
        for bad in ("o/r#1x\n", "o/r 1\n", "#1\n o/r#\n", "o/r#1 comment\n", "o/r#1#2\n", "o/r #1\n"):
            with self.subTest(bad=bad):
                self.tree(bad, name="bad" + str(abs(hash(bad))))
                out = self.audit(self.merged(), [self.marker()])
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertIn("некорректная строка", out.stderr)
                self.assertEqual(self.calls("issue-create"), [])

    def test_real_exception_files_parse(self):
        sys.path.insert(0, str(SCRIPT.parent))
        keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            import main_audit
            text = (REPO / "docs/team/audit-exceptions.txt").read_text(encoding="utf-8")
            self.assertEqual(main_audit.parse_exceptions(text, "cl4uneck/pig-game-development"), {152, 160, 161, 165, 166})
            self.assertEqual(main_audit.parse_exceptions(text, "cl4uneck/pig-game-base"), set())
        finally:
            sys.dont_write_bytecode = keep
            sys.path.remove(str(SCRIPT.parent))

    # --- слияние человеком, коммиты PR при merge-коммите (H-SI-12) -----------------------
    def human_marker(self, pr=1, sha=None, by="cl4uneck"):
        body = json.dumps({"pr": pr, "sha": sha or self.SHA, "by": by})
        return {"body": f"<!-- swarm:human-merge {body} -->", "user": {"login": "o-e-lytvynskyi"},
                "created_at": "2026-12-10T10:00:05Z"}

    def human_comments(self):
        return self.calls("human-merge-comment")

    def test_human_merge_without_marker_is_not_a_problem(self):
        self.put("pull", {"merged_by": {"login": "CL4uneck"}})
        out = self.audit(self.merged(), [], [])  # no marker, no approvals
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])
        self.assertIn("слияние человеком CL4uneck".lower(), out.stderr.lower())
        self.assertIn("слияние человеком", json.loads(out.stdout)["notes"][0])
        calls = self.human_comments()
        self.assertEqual(len(calls), 1)
        body = " ".join(calls[0]["args"])
        self.assertIn("swarm:human-merge", body)
        self.assertIn(f'"sha": "{self.SHA}"', body)

    def test_human_merge_comment_is_idempotent(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(), [self.human_marker()], [])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.human_comments(), [])
        self.assertIn("слияние человеком", json.loads(out.stdout)["notes"][0])

    def test_human_merge_comment_for_other_sha_is_rewritten(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(), [self.human_marker(sha="f" * 40)], [])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.human_comments()), 1)

    def test_merge_by_non_human_flags(self):
        for pull in ({"merged_by": {"login": "stranger"}}, {"merged_by": None}, {},
                     {"merged_by": {"login": "github-actions[bot]"}}):
            with self.subTest(pull=pull):
                self.tearDown()
                self.setUp()
                self.put("pull", pull)
                out = self.audit(self.merged(), [], [])
                self.assertEqual(out.returncode, 1, out.stderr)
                self.assertIn("swarm:merge", self.issue_text())
                self.assertIn("слил не участник", self.issue_text())
                self.assertEqual(self.human_comments(), [])

    def test_valid_marker_without_approval_still_flags_even_for_human(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(), [self.marker()], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("нет одобрения участника", self.issue_text())
        self.assertEqual(self.calls("pull"), [])

    def test_pull_read_error_is_audit_error(self):
        (self.fake / "pull.error").write_text("HTTP 500")
        out = self.audit(self.merged(), [], [])
        self.assertEqual(out.returncode, 2)
        self.assertIn("main-audit: ошибка", out.stderr)

    def test_comment_write_failure_is_a_note_only(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        (self.fake / "human-merge-comment.error").write_text("HTTP 403")
        out = self.audit(self.merged(), [], [])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])
        notes = json.loads(out.stdout)["notes"]
        self.assertTrue(any("не записан" in n and "HTTP 403" in n for n in notes), notes)

    def test_invalid_json_on_comment_recheck_is_a_note_only(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(), [], [])  # first read (marker_problem): fine
        self.assertEqual(out.returncode, 0, out.stderr)
        self.tearDown()
        self.setUp()
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        self.put("audit-comments", [[]])
        (self.fake / "audit-comments.2.json").write_text("{not json")
        # audit() re-puts audit-comments.json, the .2 file overrides the second read
        out = self.audit(self.merged(), [], [])
        self.assertEqual(out.returncode, 0, out.stderr)
        notes = json.loads(out.stdout)["notes"]
        self.assertTrue(any("не записан" in n for n in notes), notes)
        self.assertEqual(self.human_comments(), [])

    def test_pr_commits_arriving_with_merge_commit_pass_once(self):
        merge = "4" * 40
        out = self.audit(self.merged(sha=merge), [self.marker(sha=merge)],
                         shas=["1" * 39 + "a", "2" * 40, merge])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.calls("audit-reviews")), 1)
        notes = json.loads(out.stdout)["notes"]
        self.assertEqual(sum("коммит PR #1" in n for n in notes), 2, notes)

    def test_human_merged_pr_with_own_commits_comments_once(self):
        merge = "4" * 40
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(sha=merge), [], [], shas=["2" * 40, merge])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.human_comments()), 1)
        self.assertEqual(len(self.calls("pull")), 1)

    def test_commit_of_pr_without_its_merge_commit_in_push_flags(self):
        out = self.audit(self.merged(sha="4" * 40), [self.marker(sha="4" * 40)],
                         shas=["2" * 40])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не является merge-коммитом", self.issue_text())

    def test_direct_push_without_pr_flags(self):
        out = self.audit([], [], shas=["2" * 40, "3" * 40])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не является merge-коммитом", self.issue_text())

    def test_force_push_flags_even_with_valid_merge(self):
        out = self.audit(self.merged(), [self.marker()], event_extra={"forced": True})
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("force push", self.issue_text())

    def test_script_has_no_tools_lib_import(self):
        body = SCRIPT.read_text(encoding="utf-8").split('"""', 2)[2]
        self.assertNotRegex(body, r"(?m)^\s*(from|import)\s+(tools|lib)\b")
        self.assertNotIn("sys.path", body)


if __name__ == "__main__":
    unittest.main()
