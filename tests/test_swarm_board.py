"""`swarm_queue.py board`: Markdown доски, замена блока между маркерами, «нет изменений — нет записи»,
игнорирование issue-доски очередью."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import swarm_lib as lib  # noqa: E402
import swarm_queue as sq  # noqa: E402
from test_swarm_queue import (C, CFG, L, S, NOW, claim, issue, pr, review, run,  # noqa: E402
                              snap)

BOARD_ISSUE = {"number": 200, "title": "[SW-BOARD] Доска роя", "body": f"{sq.BOARD_MARKER}\nтекст",
               "labels": ["track:meta"], "assignees": [], "state": "open", "state_reason": None,
               "created_at": "2026-12-08T12:00:00Z", "updated_at": "2026-12-08T12:00:00Z", "closed_at": None}


def human_issue(n, ident, letter):
    row = issue(n, ident, status=None, labels=("needs-human", f"for:{letter}"))
    row["body"] = lib.render_marker("human", {"id": ident, "for": letter, "kind": "login", "blocks": []})
    row["labels"] = ["needs-human", f"for:{letter}", "type:human"]
    return row


def fixture():
    issues = [
        issue(1, "A1", labels=("prio:1", "track:A")),
        issue(2, "A2", labels=("track:B",)),
        issue(3, "A3", status="status:claimed"),
        issue(4, "A4", status="status:blocked", deps=("A9",)),
        issue(5, "A5", status="status:in-review"),
        human_issue(6, "H-1", "O"),
        human_issue(7, "H-2", "S"),
        BOARD_ISSUE,
    ]
    issues[0]["title"] = "[A1] Опасное | название <b>@all</b>\nвторая строка"
    prs = [pr(50, S, issue_n=5, task_id="A5", reviews=[review(L, "aaaaaaa1")]),
           pr(51, C, issue_n=3, task_id="A3", checks="failure")]
    return snap(issues, prs, [claim(3, L, state="stale", age=7.2, task_id="A3")])


class FakeBoardGh:
    """gh: список открытых issues, журнал записей; `gh issue pin` может падать."""

    def __init__(self, issues=(), pin_fails=False):
        self.issues = [dict(i) for i in issues]
        self.pin_fails = pin_fails
        self.writes = []

    def api(self, method, path, fields=None, paginate=False):
        if path.endswith("/issues"):
            return 200, self.issues, {}
        if path == "user":
            return 200, {"login": "board-bot"}, {}
        return 404, {}, {}

    def cli(self, *args, input_text=None):
        self.writes.append((args, input_text))
        if args[:2] == ("issue", "pin") and self.pin_fails:
            raise lib.GitHubError("pin: forbidden")
        if args[:2] == ("issue", "create"):
            return "https://github.com/cl4uneck/pig-game-development/issues/321\n"
        return ""

    def edits(self):
        return [w for w in self.writes if w[0][:2] == ("issue", "edit")]


class TestRender(unittest.TestCase):
    def test_live_board_uses_publication_gate_for_readiness(self):
        for publication, expected in (("accepted", "готов к слиянию"),
                                      ("missing_publication", "ждёт опубликованный журнал сессии")):
            with self.subTest(publication=publication):
                state = fixture()
                state["prs"][0]["session_publication"] = publication
                with mock.patch.object(sq, "collect_live_snapshot", return_value=state) as collect:
                    code, result = sq.run(["board", "--handle", "tester"], gh=object(), cfg=CFG)
                self.assertEqual(code, 0)
                self.assertTrue(collect.call_args.kwargs["session_gate"])
                self.assertIn(expected, result["markdown"])

    def render(self, **kw):
        code, res = run(["board", *sum(([k, v] for k, v in kw.items()), [])], fixture())
        self.assertEqual(code, 0)
        return res["markdown"]

    def test_sections_counters_and_time(self):
        md = self.render(**{"--handle": "agent-1"})
        self.assertIn("Сформировано: 2026-12-10 12:00 UTC; кем: `agent-1`", md)
        self.assertIn("ready 2 · claimed 1 · in-review 1 · blocked 1 · needs-human 2", md)
        for head in ("### В работе", "### На ревью", "### Готово к захвату", "### Ждёт человека"):
            self.assertIn(head, md)
        self.assertIn("| #3 | A3 | `o-e-lytvynskyi` | 7 ч | stale |", md)
        self.assertIn("pig-game-development#50", md)
        self.assertIn("pig-game-development#51", md)
        self.assertIn("красные проверки", md)
        self.assertIn("Заблокировано задач: 1.", md)

    def test_ready_in_next_order_with_for_prio_track(self):
        md = self.render()
        lines = [l for l in md.splitlines() if l.startswith("| #") and "prio:" in l]
        self.assertEqual([l.split("|")[1].strip() for l in lines], ["#1", "#2"])  # prio:1 раньше prio:2
        self.assertIn("| любой | prio:1 | A |", lines[0])
        self.assertIn("| любой | prio:2 | B |", lines[1])

    def test_ready_limited_to_15(self):
        issues = [issue(n, f"R{n}") for n in range(1, 21)]
        _, res = run(["board"], snap(issues))
        self.assertIn("первые 15 из 20", res["markdown"])
        self.assertEqual(sum(1 for l in res["markdown"].splitlines() if l.startswith("| #")), 15)

    def test_humans_by_letter(self):
        md = self.render()
        section = md.split("### Ждёт человека")[1]
        self.assertLess(section.index("**O:**"), section.index("**S:**"))
        self.assertIn("#6", section)
        self.assertIn("#7", section)

    def test_untrusted_text_is_neutralised(self):
        md = self.render()
        self.assertNotIn("<b>", md)
        self.assertNotIn("@all", md)
        self.assertNotIn("\nвторая строка", md)
        for line in md.splitlines():
            if line.startswith("| #1 "):
                self.assertEqual(line.count("|"), 7)  # `|` из названия не ломает таблицу

    def test_handle_unknown_without_gh(self):
        with mock.patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("PIG_HANDLE", None)
            md = self.render()
        self.assertIn("кем: неизвестен", md)

    def test_plain_board_writes_nothing(self):
        gh = FakeBoardGh()
        code, res = sq.run(["board"], gh=gh, snapshot=fixture(), cfg=CFG)
        self.assertEqual(code, 0)
        self.assertEqual(gh.writes, [])
        self.assertNotIn("apply", res)
        self.assertIn("кем: `board-bot`", res["markdown"])  # логин из gh, если известен


class TestApply(unittest.TestCase):
    def apply(self, gh):
        return sq.run(["board", "--apply", "--handle", "h"], gh=gh, snapshot=fixture(), cfg=CFG)

    def test_creates_and_pins(self):
        gh = FakeBoardGh()
        code, res = self.apply(gh)
        self.assertEqual((code, res["apply"]["action"], res["apply"]["issue"], res["apply"]["pinned"]),
                         (0, "created", 321, True))
        create = gh.writes[0][0]
        self.assertEqual(create[create.index("--title") + 1], "[SW-BOARD] Доска роя")
        self.assertEqual(create[create.index("--label") + 1], "track:meta")
        body = create[create.index("--body") + 1]
        self.assertEqual(body.splitlines()[0], sq.BOARD_MARKER)
        self.assertIn(sq.BOARD_START, body)
        self.assertIn(sq.BOARD_END, body)
        self.assertEqual(gh.writes[1][0][:3], ("issue", "pin", "321"))

    def test_pin_failure_is_a_warning(self):
        code, res = self.apply(FakeBoardGh(pin_fails=True))
        self.assertEqual(code, 0)
        self.assertIs(res["apply"]["pinned"], False)
        self.assertIn("не закреплена", res["apply"]["warning"])

    def test_replaces_only_the_block(self):
        body = f"{sq.BOARD_MARKER}\nшапка\n\n{sq.BOARD_START}\nстарое\n{sq.BOARD_END}\n\nподвал человека\n"
        gh = FakeBoardGh([{**BOARD_ISSUE, "number": 9, "body": body}])
        code, res = self.apply(gh)
        self.assertEqual((code, res["apply"]["action"], res["apply"]["issue"]), (0, "updated", 9))
        (args, new_body), = gh.edits()
        self.assertEqual(args[2], "9")
        self.assertTrue(new_body.startswith(f"{sq.BOARD_MARKER}\nшапка\n\n{sq.BOARD_START}\n"))
        self.assertTrue(new_body.endswith(f"{sq.BOARD_END}\n\nподвал человека\n"))
        self.assertNotIn("старое", new_body)
        self.assertIn("### В работе", new_body)

    def test_no_markers_appends_block(self):
        gh = FakeBoardGh([{**BOARD_ISSUE, "body": f"{sq.BOARD_MARKER}\nпросто текст"}])
        self.apply(gh)
        (_, new_body), = gh.edits()
        self.assertTrue(new_body.startswith(f"{sq.BOARD_MARKER}\nпросто текст\n\n{sq.BOARD_START}\n"))
        self.assertTrue(new_body.rstrip().endswith(sq.BOARD_END))

    def test_unchanged_block_is_not_written_even_if_time_differs(self):
        gh = FakeBoardGh([{**BOARD_ISSUE, "body": ""}])
        gh.issues[0]["body"] = sq.board_body(sq.render_board_block(sq.Queue(fixture(), CFG), "h"))
        later = fixture()
        later["now"] = "2026-12-10T18:00:00Z"  # другое время, тот же состав
        code, res = sq.run(["board", "--apply", "--handle", "other"], gh=gh, snapshot=later, cfg=CFG)
        self.assertEqual((code, res["apply"]["action"]), (0, "unchanged"))
        self.assertEqual(gh.writes, [])

    def test_changed_content_is_written(self):
        gh = FakeBoardGh([{**BOARD_ISSUE, "body": sq.board_body(sq.render_board_block(sq.Queue(fixture(), CFG), "h"))}])
        changed = fixture()
        changed["issues"].append(issue(30, "A30"))
        _, res = sq.run(["board", "--apply"], gh=gh, snapshot=changed, cfg=CFG)
        self.assertEqual(res["apply"]["action"], "updated")
        self.assertEqual(len(gh.edits()), 1)

    def test_picks_open_issue_with_title_prefix_only(self):
        other = {**BOARD_ISSUE, "number": 1, "title": "Не доска"}
        pull = {**BOARD_ISSUE, "number": 2, "pull_request": {}}
        gh = FakeBoardGh([other, pull, {**BOARD_ISSUE, "number": 8}])
        _, res = self.apply(gh)
        self.assertEqual(res["apply"]["issue"], 8)

    def test_repo_option(self):
        gh = FakeBoardGh()
        sq.run(["board", "--apply", "--repo", "o/other", "--handle", "h"], gh=gh, snapshot=fixture(), cfg=CFG)
        create = gh.writes[0][0]
        self.assertEqual(create[create.index("--repo") + 1], "o/other")

    def test_main_prints_markdown_or_apply_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(
                sq, "run", return_value=(0, {"ok": True, "markdown": "# доска"})):
            self.assertEqual(sq.main(["board"]), 0)
        self.assertEqual(out.getvalue().strip(), "# доска")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(
                sq, "run", return_value=(0, {"ok": True, "markdown": "x", "apply": {"action": "unchanged"}})):
            sq.main(["board", "--apply"])
        self.assertEqual(json.loads(out.getvalue()), {"ok": True, "apply": {"action": "unchanged"}})


class TestQueueIgnoresBoard(unittest.TestCase):
    def snapshot(self):
        board = {**BOARD_ISSUE, "labels": ["track:meta", "type:task", "status:ready"]}  # хуже некуда: метки задачи
        return snap([issue(1, "A1"), board])

    def test_check_has_no_problems(self):
        code, res = run(["check"], self.snapshot())
        self.assertEqual((code, res["problems"]), (0, []))

    def test_other_commands_do_not_see_it(self):
        s = self.snapshot()
        _, res = run(["next", "--handle", L], s)
        self.assertEqual([c["issue"] for c in res["candidates"]], [1])
        self.assertEqual(res["refused"], [])
        _, res = run(["depth"], s)
        self.assertEqual(res["ready"], 1)
        _, res = run(["index"], s)
        self.assertEqual(list(res["index"]), ["A1"])
        code, _ = run(["unblock"], s)
        self.assertEqual(code, 0)
        _, res = run(["humans"], s)
        self.assertEqual(res["total"], 0)

    def test_marker_must_be_the_first_line(self):
        self.assertTrue(sq.is_board_issue({"body": "\n  <!-- swarm:board -->\nx"}))
        self.assertFalse(sq.is_board_issue({"body": "x\n<!-- swarm:board -->"}))
        self.assertFalse(sq.is_board_issue({"body": None}))

    def test_snapshot_collection_skips_it(self):
        from swarm_fakes import FakeGitHub

        class NoPulls(FakeGitHub):
            def api(self, method, path, fields=None, paginate=False):
                if path.endswith("/pulls"):
                    return 200, [], self._headers()
                return super().api(method, path, fields, paginate)
        gh = NoPulls()
        gh.add_issue(1, body=f"{sq.BOARD_MARKER}\nx", title="[SW-BOARD] Доска роя", labels=["track:meta"])
        gh.add_issue(2, title="[A0] t", body=lib.render_marker("task", {"id": "A0"}), labels=["status:ready", "type:task"])
        snapshot = sq.collect_snapshot(gh, CFG)
        self.assertEqual([i["number"] for i in snapshot["issues"]], [2])


if __name__ == "__main__":
    unittest.main()
