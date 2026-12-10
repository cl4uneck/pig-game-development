import io
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import swarm_github_setup as sgs  # noqa: E402

SPEC_LABELS = [
    "status:ready", "status:blocked", "status:claimed", "status:in-review",
    "type:task", "type:decision", "type:playtest-feedback", "type:human",
    "needs-human", "human-gate", "accepted",
    "unity-editor", "contract-change", "guard-change", "history-import", "proposal", "claim:stale",
    "track:A", "track:B", "track:C", "track:D", "track:meta",
    "M0", "M1a", "M1b", "M2", "M3", "M4", "M5", "M6",
    "repo:development", "repo:base", "for:L", "for:S", "for:C",
    "prio:1", "prio:2", "prio:3",
]


class FakeGh:
    """In-memory gh: метки по репозиториям, журнал вызовов, опциональный отказ по scope."""

    def __init__(self, labels=None, no_scope=False):
        self.labels = {r: {k: dict(v) for k, v in (labels or {}).get(r, {}).items()} for r in sgs.DEFAULT_REPOS}
        self.calls = []
        self.no_scope = no_scope

    def __call__(self, args, stdin=None):
        self.calls.append(list(args))
        if args[:2] == ["label", "list"]:
            repo = args[args.index("--repo") + 1]
            return 0, json.dumps(list(self.labels[repo].values())), ""
        if args[:2] == ["label", "create"]:
            repo = args[args.index("--repo") + 1]
            self.labels[repo][args[2]] = {
                "name": args[2],
                "color": args[args.index("--color") + 1],
                "description": args[args.index("--description") + 1],
            }
            return 0, "", ""
        if args[0] == "project":
            if self.no_scope:
                return 1, "", "error: your authentication token is missing required scopes [read:project]"
            if args[1] == "list":
                return 0, json.dumps({"projects": []}), ""
        return 1, "", "unexpected: " + " ".join(args)

    def writes(self):
        return [c for c in self.calls if c[:2] == ["label", "create"] or c[:2] in (["project", "create"], ["project", "link"])]


def run(argv, fake):
    buf = io.StringIO()
    code = sgs.main(argv, runner=fake, out=buf)
    return code, json.loads(buf.getvalue())


class TestLabelsFile(unittest.TestCase):
    def setUp(self):
        self.labels = sgs.load_labels()

    def test_no_duplicates_and_valid(self):
        names = [l["name"] for l in self.labels]
        self.assertEqual(len(names), len(set(names)))
        for l in self.labels:
            self.assertRegex(l["color"], r"^[0-9a-fA-F]{6}$")
            self.assertLessEqual(len(l["description"]), 100)
            self.assertTrue(l["description"])

    def test_all_spec_labels_present(self):
        self.assertEqual(set(SPEC_LABELS) - {l["name"] for l in self.labels}, set())

    def test_delete_defaults_empty(self):
        data = json.loads(sgs.LABELS_FILE.read_text(encoding="utf-8"))
        self.assertEqual(data["delete_defaults"], [])


class TestLabelsPlan(unittest.TestCase):
    def test_empty_repo_all_create(self):
        code, res = run(["labels", "--dry-run"], FakeGh())
        self.assertEqual(code, 0)
        n = len(sgs.load_labels())
        for repo in sgs.DEFAULT_REPOS:
            self.assertEqual(res["repos"][repo]["counts"], {"create": n, "update": 0, "unchanged": 0})

    def test_dry_run_and_default_do_not_write(self):
        for argv in (["labels", "--dry-run"], ["labels"], ["all", "--dry-run"]):
            fake = FakeGh()
            run(argv, fake)
            self.assertEqual(fake.writes(), [])

    def test_apply_then_unchanged(self):
        fake = FakeGh()
        run(["labels", "--apply"], fake)
        code, res = run(["labels", "--dry-run"], fake)
        n = len(sgs.load_labels())
        for repo in sgs.DEFAULT_REPOS:
            self.assertEqual(res["repos"][repo]["counts"], {"create": 0, "update": 0, "unchanged": n})

    def test_changed_description_and_color_update(self):
        fake = FakeGh()
        run(["labels", "--apply"], fake)
        repo = sgs.DEFAULT_REPOS[0]
        fake.labels[repo]["needs-human"]["description"] = "old"
        fake.labels[repo]["prio:1"]["color"] = "000000"
        _, res = run(["labels", "--repo", repo], fake)
        counts = res["repos"][repo]["counts"]
        self.assertEqual(counts["update"], 2)
        self.assertEqual(list(res["repos"]), [repo])

    def test_extra_labels_untouched(self):
        fake = FakeGh({sgs.DEFAULT_REPOS[0]: {"bug": {"name": "bug", "color": "d73a4a", "description": "x"}}})
        run(["labels", "--apply"], fake)
        self.assertIn("bug", fake.labels[sgs.DEFAULT_REPOS[0]])
        self.assertFalse([c for c in fake.calls if c[:2] == ["label", "delete"]])


class TestBoard(unittest.TestCase):
    def test_missing_scope_exit_5(self):
        code, res = run(["board", "--dry-run"], FakeGh(no_scope=True))
        self.assertEqual(code, 5)
        self.assertEqual(res["board"], "skipped")
        self.assertEqual(res["reason"], "missing_scope_project")
        self.assertEqual(res["fix"], "gh auth refresh -s project,read:project")

    def test_all_skips_board_but_ok(self):
        code, res = run(["all", "--dry-run"], FakeGh(no_scope=True))
        self.assertEqual(code, 0)
        self.assertEqual(res["skipped"], ["board"])
        self.assertEqual(res["done"], ["labels", "templates"])
        self.assertEqual(res["board"], "skipped_missing_scope_project")
        self.assertEqual(res["board_detail"]["fix"], "gh auth refresh -s project,read:project")

    def test_all_require_board_exit_5(self):
        code, res = run(["all", "--dry-run", "--require-board"], FakeGh(no_scope=True))
        self.assertEqual(code, 5)
        self.assertEqual(res["board"], "skipped_missing_scope_project")

    def test_project_link_error_goes_to_warnings(self):
        runner_calls = []

        def runner(args, stdin=None):
            runner_calls.append(args)
            if args[:2] == ["project", "link"]:
                return 1, "", "boom"
            if args[:2] == ["project", "list"]:
                return 0, json.dumps({"projects": [{"title": sgs.BOARD_TITLE, "number": 7, "id": "P"}]}), ""
            return 0, "{}", ""
        res = sgs.cmd_board(runner, "cl4uneck", True, ["a/b"])
        self.assertTrue(any("boom" in w for w in res.get("warnings", [])), res)

    def test_board_dry_run_without_board_plans_create(self):
        fake = FakeGh()
        code, res = run(["board", "--dry-run"], fake)
        self.assertEqual(code, 0)
        self.assertIn("create_board", res["actions"])
        self.assertEqual(fake.writes(), [])

    def test_desired_status(self):
        f = sgs.desired_status
        self.assertEqual(f(["status:ready", "needs-human"], "OPEN", False), "Needs human")
        self.assertEqual(f(["status:claimed"], "OPEN", False), "Claimed")
        self.assertEqual(f([], "OPEN", True), "In review")
        self.assertEqual(f(["status:ready"], "CLOSED", False), "Done")
        self.assertEqual(f([], "MERGED", True), "Done")


class TestTemplates(unittest.TestCase):
    def test_real_files_pass(self):
        code, res = run(["templates", "--check"], FakeGh())
        self.assertEqual(code, 0, res)
        self.assertTrue(res["ok"])

    def test_bad_form_detected(self):
        errs = sgs.check_form("name: x\nbody:\n  - attributes:\n      label: a\n")
        self.assertTrue(any("description" in e for e in errs))
        self.assertTrue(any("без type" in e for e in errs))

    def test_missing_root(self):
        res = sgs.cmd_templates(ROOT / "nonexistent")
        self.assertFalse(res["ok"])

    def test_form_labels_exist_in_labels_file(self):
        known = {l["name"] for l in sgs.load_labels()}
        for rel in sgs.FORM_FILES:
            text = (ROOT / rel).read_text(encoding="utf-8")
            block = re.search(r"^labels:\n((?:  - .*\n)+)", text, re.M)
            self.assertIsNotNone(block, rel)
            for name in re.findall(r'- "(.+)"', block.group(1)):
                self.assertIn(name, known, rel)


if __name__ == "__main__":
    unittest.main()
