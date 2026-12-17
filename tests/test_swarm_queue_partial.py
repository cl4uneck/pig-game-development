"""SW-PARTIAL (#865): задача после PR с `Refs` сама уходит на доработку или в ожидание."""

import unittest

from tests.test_swarm_queue import C, CFG, L, S, FakeGitHub, NetFake, cand, claim, codes, issue, pr, refused, run, snap, sq  # noqa: I001

lib = sq.lib
Q = CFG["queue_repo"]
OLD = "2026-12-10T10:00:00Z"  # NOW 12:00, период ожидания in-review 60 мин истёк
MERGED = "2026-12-10T09:00:00Z"

REMAINDER_710 = """Refs cl4uneck/pig-game-development#710

## Что сделано
Вариация `welded_gap`.

## Остаток
- Критерий L1: `route.main` проходим для двух пород — можно делать
- Ресурсы накладки `fence_gap_welded` — ждёт: #711
"""

REMAINDER_40 = """Refs #40

## Остаток
<!-- пункты: можно делать | ждёт: #N, [ID] или YYYY-MM-DD -->
1. Два живых недельных отчёта lead time — ждёт: 2026-12-27

## Проверки
ok
"""


def merged(n, body, author=L, at=MERGED, repo=None, number=None):
    return {"repo": repo or Q, "number": number or 500 + n, "author": author, "merged_at": at, "body": body,
            "url": f"https://github.com/{Q}/pull/{number or 500 + n}"}


def psnap(issues, partial, now=None, **kw):
    s = snap(issues, **kw)
    s["partial_prs"] = {str(n): row for n, row in partial.items()}
    if now:
        s["now"] = now
    return s


def plan_of(s, cfg=None):
    code, res = run(["unblock"], s, cfg)
    assert code == 0, res
    return {p["issue"]: p for p in res["plan"]}


class LabelFake(NetFake):
    """`gh issue edit` меняет метки фейковой issue: повторный прогон видит результат первого."""

    def cli(self, *args, input_text=None):
        out = super().cli(*args, input_text=input_text)
        if args[:2] == ("issue", "edit"):
            labels = self.issues[int(args[2])]["labels"]
            for flag, value in zip(args, args[1:]):
                for name in value.split(","):
                    if flag == "--remove-label" and name in labels:
                        labels.remove(name)
                    elif flag == "--add-label" and name not in labels:
                        labels.append(name)
        return out


class TestParseRemainder(unittest.TestCase):
    def test_items_states_and_conditions(self):
        items = sq.parse_remainder(REMAINDER_710 + "\n## Проверки\n- после заголовка не читается — можно делать\n")
        self.assertEqual([(i["text"], i["state"]) for i in items], [
            ("Критерий L1: `route.main` проходим для двух пород", "can_do"),
            ("Ресурсы накладки `fence_gap_welded`", "waits"),
        ])
        self.assertEqual(items[1]["waits"], [{"repo": None, "issue": 711}])
        items = sq.parse_remainder(REMAINDER_40)
        self.assertEqual(items[0]["waits"], [{"date": "2026-12-27"}])
        multi = sq.parse_remainder("### Остаток\n* X — ждёт: cl4uneck/pig-game-base#3, [SW-A], 2027-01-02\n* Y\n")
        self.assertEqual(multi[0]["waits"], [{"date": "2027-01-02"}, {"repo": "cl4uneck/pig-game-base", "issue": 3},
                                             {"id": "SW-A"}])
        self.assertEqual((multi[1]["text"], multi[1]["state"]), ("Y", "unmarked"))
        self.assertIsNone(sq.parse_remainder("Refs #1\n\n## Что сделано\n- всё — можно делать\n"))
        self.assertEqual(sq.parse_remainder("## Остаток\n\n## Проверки\n- x — можно делать"), [])
        self.assertEqual(sq.parse_remainder("## Остаток\n- X — ждёт: релиза")[0]["state"], "unmarked")

    def test_refs_only(self):
        self.assertTrue(sq.refs_only("Refs #7", Q, Q, 7))
        self.assertTrue(sq.refs_only(f"Refs {Q}#6, {Q}#7", CFG["repos"]["base"], Q, 7))
        self.assertFalse(sq.refs_only("Refs #7", CFG["repos"]["base"], Q, 7))  # #7 в репозитории PR
        self.assertFalse(sq.refs_only("Closes #7\nRefs #7", Q, Q, 7))
        self.assertFalse(sq.refs_only("Closes #7", Q, Q, 7))
        self.assertFalse(sq.refs_only("Refs #8", Q, Q, 7))


class TestUnblockPartial(unittest.TestCase):
    def test_can_do_goes_ready_with_comment(self):
        s = psnap([issue(710, "GAP", status="status:in-review", created=OLD),
                   issue(711, "BLENDER", status="status:ready")], {710: merged(710, REMAINDER_710)})
        p = plan_of(s)[710]
        self.assertEqual((p["from"], p["to"], p["reason"], p["add_labels"]),
                         ("status:in-review", "status:ready", "partial_delivery", ["partial-delivery"]))
        self.assertEqual(p["pr"], {"repo": Q, "number": 1210, "author": L, "merged_at": MERGED})
        self.assertTrue(p["remainder_described"])
        body = p["comment"]
        for text in ("**Сдано:** PR cl4uneck/pig-game-development#1210", "**Остаток:**",
                     "Критерий L1: `route.main` проходим для двух пород — можно делать",
                     "Ресурсы накладки `fence_gap_welded` — ждёт: #711",
                     "**Чего ждёт:** часть остатка можно делать сейчас, остальное ждёт #711", f"автору `{L}` первой"):
            self.assertIn(text, body)

    def test_all_waiting_goes_blocked_and_returns_by_date(self):
        s = psnap([issue(40, "METRICS", status="status:in-review", created=OLD)], {40: merged(40, REMAINDER_40)})
        p = plan_of(s)[40]
        self.assertEqual((p["to"], p["reason"]), ("status:blocked", "partial_delivery"))
        self.assertIn("**Чего ждёт:** 2026-12-27", p["comment"])
        self.assertIn("не держит зону файлов", p["comment"])
        # после перевода: blocked + partial-delivery; до даты не трогаем, в дату — обратно в ready
        blocked = issue(40, "METRICS", status="status:blocked", labels=["partial-delivery"], created=OLD)
        self.assertEqual(plan_of(psnap([blocked], {40: merged(40, REMAINDER_40)})), {})
        p = plan_of(psnap([blocked], {40: merged(40, REMAINDER_40)}, now="2026-12-27T00:30:00Z"))[40]
        self.assertEqual((p["from"], p["to"], p["reason"]), ("status:blocked", "status:ready", "partial_wait_over"))
        self.assertIn("наступило 2026-12-27", p["comment"])

    def test_wait_for_issue_and_task_id(self):
        body = "Refs #1\n## Остаток\n- A — ждёт: #2\n- B — ждёт: [DEP]\n"
        open_dep = [issue(2, "OTHER", status="status:ready"), issue(3, "DEP", status="status:ready")]
        s = psnap([issue(1, "T", status="status:in-review", created=OLD), *open_dep], {1: merged(1, body)})
        self.assertEqual(plan_of(s)[1]["to"], "status:blocked")
        blocked = issue(1, "T", status="status:blocked", labels=["partial-delivery"])
        # закрыта задача DEP (completed) — наступило условие второго пункта
        done = [issue(2, "OTHER", status="status:ready"), issue(3, "DEP", state="closed", status="")]
        self.assertEqual(plan_of(psnap([blocked, *done], {1: merged(1, body)}))[1]["to"], "status:ready")
        closed = [issue(2, "OTHER", state="closed", reason="not_planned", status=""), open_dep[1]]
        self.assertEqual(plan_of(psnap([blocked, *closed], {1: merged(1, body)}))[1]["to"], "status:ready")
        self.assertEqual(plan_of(psnap([blocked, *open_dep], {1: merged(1, body)})), {})

    def test_unverifiable_condition_does_not_hang(self):
        body = f"Refs #1\n## Остаток\n- A — ждёт: {CFG['repos']['base']}#9\n"
        p = plan_of(psnap([issue(1, "T", status="status:in-review", created=OLD)], {1: merged(1, body)}))[1]
        self.assertEqual(p["to"], "status:ready")
        self.assertIn("не проверить автоматически", p["comment"])

    def test_no_remainder_section_goes_ready(self):
        s = psnap([issue(1, "T", status="status:in-review", created=OLD)], {1: merged(1, "Refs #1\n\n## Что сделано\n")})
        p = plan_of(s)[1]
        self.assertEqual((p["to"], p["reason"], p["remainder_described"]), ("status:ready", "partial_delivery", False))
        self.assertIn("не описан", p["comment"])
        self.assertIn("сверь критерии", p["comment"])
        self.assertIn("**Чего ждёт:** неизвестно", p["comment"])
        # заблокированную вручную задачу без условий `unblock` не возвращает, «можно делать» — тоже
        blocked = issue(1, "T", status="status:blocked", labels=["partial-delivery"])
        self.assertEqual(plan_of(psnap([blocked], {1: merged(1, "Refs #1\n\n## Что сделано\n")})), {})
        self.assertEqual(plan_of(psnap([blocked], {1: merged(1, "Refs #1\n## Остаток\n- A — можно делать\n")})), {})

    def test_unmet_dependency_wins(self):
        s = psnap([issue(1, "T", status="status:in-review", deps=["DEP"], created=OLD),
                   issue(2, "DEP", status="status:ready")], {1: merged(1, REMAINDER_710.replace("#710", "#1"))})
        p = plan_of(s)[1]
        self.assertEqual(p["to"], "status:blocked")
        self.assertIn("зависимостей `DEP`", p["comment"])

    def test_closes_pr_or_unknown_timeline_keeps_zombie_path(self):
        rows = {1: merged(1, "Closes #1\n## Остаток\n- A — можно делать"), 2: None}
        s = psnap([issue(1, "T1", status="status:in-review", created=OLD),
                   issue(2, "T2", status="status:in-review", created=OLD),
                   issue(3, "T3", status="status:in-review", created=OLD)], rows)
        plan = plan_of(s)
        self.assertEqual({n: (p["reason"], p["to"]) for n, p in plan.items()},
                         {n: ("in_review_without_pr", "status:ready") for n in (1, 2, 3)})

    def test_blocked_partial_without_timeline_data_untouched(self):
        blocked = issue(1, "T", status="status:blocked", labels=["partial-delivery"])
        self.assertEqual(plan_of(psnap([blocked], {})), {})
        # лента прочитана, слитого PR нет — обычное правило зависимостей
        self.assertEqual(plan_of(psnap([blocked], {1: None}))[1]["to"], "status:ready")

    def test_closed_issue_loses_label(self):
        s = psnap([issue(1, "T", state="closed", status="", labels=["partial-delivery"]),
                   issue(2, "U", state="closed", status="")], {})
        self.assertEqual({n: (p["from"], p["to"], p["reason"]) for n, p in plan_of(s).items()},
                         {1: ("partial-delivery", None, "partial_closed")})


class TestRepeatedPartial(unittest.TestCase):
    """#118: очередной PR с Refs слит до истечения часа после перехода в in-review."""

    def setUp(self):
        updated = "2026-12-16T13:07:58Z"
        self.gh = LabelFake(now="2026-12-16T13:28:00Z")
        self.row = issue(118, "2.10", status="status:in-review", labels=["partial-delivery"], created=updated)
        self.gh.add_issue(118, labels=list(self.row["labels"]), body=self.row["body"], updated_at=updated)
        self.source = {"number": 1308, "body": f"Refs {Q}#118\n## Остаток\n- Замер — можно делать",
                       "repository": {"full_name": Q}, "user": {"login": L},
                       "pull_request": {"merged_at": "2026-12-16T13:12:09Z"}}
        self.gh.timelines[118] = [{"event": "cross-referenced", "source": {"issue": self.source}}]

    def snapshot(self, **kw):
        self.row["labels"] = list(self.gh.issues[118]["labels"])
        s = snap([dict(self.row)], **kw)
        s["now"] = lib.iso(self.gh.now())
        s["partial_prs"] = sq.collect_partial_prs(self.gh, Q, s["issues"], s["prs"])
        return s

    def apply(self, s):
        code, res = sq.run(["unblock", "--apply", "--handle", L], gh=self.gh, snapshot=s, cfg=CFG)
        self.assertEqual(code, 0, res)
        return res

    def test_confirmed_refs_returns_to_author_once(self):
        s = self.snapshot()
        self.assertEqual(plan_of(s)[118]["to"], "status:ready")
        self.assertEqual(self.apply(s)["applied"], [118])
        after = self.snapshot()
        self.assertEqual(sq.Queue(after, CFG).revision_reserved_for(118), L)
        self.assertEqual(self.apply(after)["plan"], [])
        self.assertEqual(self.apply(s)["applied"], [])
        self.assertEqual(len(self.gh.cli_calls), 2)

    def test_waits_and_incomplete_or_old_evidence(self):
        self.source["body"] = "Refs #118\n## Остаток\n- Замер — ждёт: 2026-12-27"
        s = self.snapshot()
        self.assertEqual(plan_of(s)[118]["to"], "status:blocked")
        self.assertEqual(plan_of(self.snapshot(claims=[claim(118, C)])), {})
        self.assertEqual(plan_of(self.snapshot(prs=[pr(8, C, issue_n=118)])), {})
        self.assertEqual(plan_of({**s, "open_pr_counts": {}}), {})
        self.assertEqual(plan_of({k: v for k, v in s.items() if k != "claims"}), {})
        for at in (None, "bad", "2026-12-15T13:00:00Z", "2026-12-16T15:00:00Z"):
            with self.subTest(at=at):
                self.source["pull_request"]["merged_at"] = at
                self.assertEqual(plan_of(self.snapshot()), {})
        self.gh.timelines.clear()
        self.assertEqual(plan_of({**self.snapshot(), "now": "2026-12-16T16:00:00Z"}), {})
        self.assertEqual(self.apply(s)["applied"], [])
        self.assertEqual(self.gh.cli_calls, [])

    def test_changed_remainder_or_newer_card_preserves_review(self):
        s = self.snapshot()
        self.source["body"] = "Refs #118\n## Остаток\n- Замер — ждёт: 2026-12-27"
        self.assertEqual(self.apply(s)["skipped"][0]["reason"], "partial_pr_changed")
        self.gh.issues[118]["updated_at"] = "2026-12-16T13:20:00Z"
        self.assertEqual(self.apply(s)["skipped"][0]["reason"], "recently_updated")
        self.assertEqual(self.gh.cli_calls, [])

    def test_activity_after_snapshot_prevents_early_return(self):
        s = self.snapshot()
        self.gh.add_pr(CFG["repos"]["base"], 7, f"Refs {Q}#118", ["docs/a.md"])
        self.assertEqual(self.apply(s)["skipped"][0]["reason"], "open_pr")
        self.gh.open_prs.clear()
        self.gh.refs["refs/heads/claim/118"] = self.gh._make_commit(lib.render_claim_message(
            {"issue": 118, "holder": C, "session": "s", "kind": "claim"}), "tree", [])
        self.assertEqual(self.apply(s)["skipped"][0]["reason"], "live_claim")
        self.assertEqual(self.gh.cli_calls, [])


class TestApplyPartial(unittest.TestCase):
    def test_batch_rechecks_each_card_after_first_edit(self):
        for reason in ("in_review_without_pr", "partial_delivery"):
            for new_activity in (*CFG["repos"].values(), "live_claim"):
                with self.subTest(reason=reason, new_activity=new_activity):
                    class ActivityAfterEdit(LabelFake):
                        def cli(self, *args, input_text=None):
                            out = super().cli(*args, input_text=input_text)
                            if args[:3] == ("issue", "edit", "1"):
                                if new_activity == "live_claim":
                                    self.refs["refs/heads/claim/2"] = self._make_commit(lib.render_claim_message(
                                        {"issue": 2, "holder": C, "session": "s", "kind": "claim"}), "tree", [])
                                else:
                                    self.add_pr(new_activity, 99, f"Refs {Q}#2", ["tools/a.py"])
                            return out

                    rows = [issue(n, f"T{n}", status="status:in-review", created=OLD) for n in (1, 2)]
                    partial = ({n: merged(n, f"Refs #{n}") for n in (1, 2)}
                               if reason == "partial_delivery" else {})
                    s = psnap(rows, partial)
                    self.assertEqual([p["reason"] for p in plan_of(s).values()], [reason, reason])
                    gh = ActivityAfterEdit()
                    for row in rows:
                        gh.add_issue(row["number"], labels=list(row["labels"]))

                    code, res = sq.run(["unblock", "--apply", "--handle", L], gh=gh, snapshot=s, cfg=CFG)

                    self.assertEqual((code, res["applied"]), (0, [1]))
                    expected = "live_claim" if new_activity == "live_claim" else "open_pr"
                    self.assertEqual(res["skipped"], [{"issue": 2, "reason": expected}])
                    self.assertIn("status:in-review", gh.issues[2]["labels"])
                    self.assertNotIn("status:ready", gh.issues[2]["labels"])
                    self.assertFalse(any(c[2] == "2" for c in gh.cli_calls))

    def setUp(self):
        self.issues = [issue(710, "GAP", status="status:in-review", created=OLD, labels=["partial-delivery"]),
                       issue(40, "METRICS", status="status:in-review", created=OLD),
                       issue(529, "DONE", state="closed", status="", labels=["partial-delivery"]),
                       issue(711, "BLENDER", status="status:ready")]
        self.partial = {710: merged(710, REMAINDER_710), 40: merged(40, REMAINDER_40, author=C)}
        self.gh = LabelFake()
        for row in self.issues:
            self.gh.add_issue(row["number"], labels=list(row["labels"]), state=row["state"])

    def fresh_snapshot(self):
        rows = [{**row, "labels": list(self.gh.issues[row["number"]]["labels"])} for row in self.issues]
        return psnap(rows, self.partial)

    def test_apply_labels_comment_check_and_idempotent(self):
        s = psnap(self.issues, self.partial)
        before = [p for p in run(["check"], s)[1]["problems"] if p["type"] == "in_review_without_pr"]
        self.assertEqual({p["issue"]: p.get("partial_pr") for p in before},
                         {40: f"{Q}#540", 710: f"{Q}#1210"})
        code, res = sq.run(["unblock", "--apply", "--handle", L], gh=self.gh, snapshot=s, cfg=CFG)
        self.assertEqual((code, sorted(res["applied"])), (0, [40, 529, 710]))
        edits = [c for c in self.gh.cli_calls if c[1] == "edit"]
        self.assertEqual(edits, [
            ("issue", "edit", "40", "--repo", Q, "--remove-label", "status:in-review",
             "--add-label", "status:blocked,partial-delivery"),
            ("issue", "edit", "529", "--repo", Q, "--remove-label", "partial-delivery"),
            # метка уже стояла вручную: добавляется только статус
            ("issue", "edit", "710", "--repo", Q, "--remove-label", "status:in-review", "--add-label", "status:ready"),
        ])
        comments = {c[2]: c[-1] for c in self.gh.cli_calls if c[1] == "comment"}
        self.assertEqual(sorted(comments), ["40", "710"])
        self.assertIn("**Сдано:**", comments["710"])
        self.assertEqual(self.gh.issues[40]["labels"], ["type:task", "status:blocked", "partial-delivery"])
        self.assertNotIn("partial-delivery", self.gh.issues[529]["labels"])
        # после одного прогона `check` чист, повтор ничего не пишет (и со свежим, и со старым снимком)
        after = run(["check"], self.fresh_snapshot())[1]
        self.assertEqual([p for p in after["problems"] if p["type"] == "in_review_without_pr"], [])
        calls = len(self.gh.cli_calls)
        code, res = sq.run(["unblock", "--apply", "--handle", L], gh=self.gh, snapshot=self.fresh_snapshot(), cfg=CFG)
        self.assertEqual((code, res["plan"], res["applied"]), (0, [], []))
        code, res = sq.run(["unblock", "--apply", "--handle", L], gh=self.gh, snapshot=s, cfg=CFG)
        self.assertEqual((code, res["applied"]), (0, []))
        self.assertEqual({x["reason"] for x in res["skipped"]}, {"labels_changed"})
        self.assertEqual(len(self.gh.cli_calls), calls)

    def test_live_claim_skips_partial(self):
        self.gh.refs["refs/heads/claim/710"] = self.gh._make_commit(lib.render_claim_message(
            {"issue": 710, "holder": C, "session": "s", "kind": "claim"}), "tree", [])
        code, res = sq.run(["unblock", "--apply", "--handle", L], gh=self.gh,
                           snapshot=psnap(self.issues, self.partial), cfg=CFG)
        self.assertIn({"issue": 710, "reason": "live_claim"}, res["skipped"])
        self.assertNotIn("710", [c[2] for c in self.gh.cli_calls])


class TestRevisionForAuthor(unittest.TestCase):
    def setUp(self):
        self.rows = [issue(1, "OTHER", labels=["prio:1"]),
                     issue(710, "GAP", status="status:ready", labels=["partial-delivery"])]
        self.partial = {710: merged(710, REMAINDER_710, author=L, at="2026-12-10T06:00:00Z")}

    def test_mine_and_next_put_revision_first_for_author(self):
        s = psnap(self.rows, self.partial)
        items = run(["mine", "--handle", L], s)[1]["items"]
        self.assertEqual([(i["kind"], i["issue"], i["pr"]) for i in items], [("partial_revision", 710, 1210)])
        res = run(["next", "--handle", L], s)[1]
        self.assertEqual(cand(res), [710, 1])  # своя доработка раньше prio:1
        self.assertTrue(res["candidates"][0]["revision"])
        self.assertEqual(run(["mine", "--handle", S], s)[1]["items"], [])
        # с клеймом — уже не доработка в `mine`
        self.assertEqual(run(["mine", "--handle", L], psnap(self.rows, self.partial, claims=[claim(710, L)]))[1]
                         ["counts"].get("partial_revision"), None)

    def test_reserved_for_author_then_open_to_all(self):
        res = run(["next", "--handle", S], psnap(self.rows, self.partial))[1]
        self.assertEqual(cand(res), [1])
        self.assertEqual(codes(refused(res, 710)), ["partial_revision_reserved"])
        self.assertEqual(refused(res, 710)["reasons"][0]["detail"], L)
        late = run(["next", "--handle", S], psnap(self.rows, self.partial, now="2026-12-11T07:00:00Z"))[1]
        self.assertEqual(cand(late), [1, 710])
        self.assertFalse(late["candidates"][1]["revision"])


class TestPartialZone(unittest.TestCase):
    def test_blocked_partial_does_not_hold_zone(self):
        scene = "game/Assets/Scenes/Farm.unity"
        ready = issue(2, "NEXT", files=[scene])
        held = run(["next", "--handle", L],
                   psnap([issue(1, "T", status="status:in-review", files=[scene]), ready], {}))[1]
        self.assertEqual(codes(refused(held, 2)), ["file_zone_conflict"])
        free = run(["next", "--handle", L], psnap([issue(1, "T", status="status:blocked", files=[scene],
                                                         labels=["partial-delivery"]), ready], {}))[1]
        self.assertEqual(cand(free), [2])


class TestCollectPartial(unittest.TestCase):
    def test_latest_merged_refs_pr_from_timeline(self):
        def xref(number, body, merged_at, repo=Q, user=C):
            return {"event": "cross-referenced", "source": {"type": "issue", "issue": {
                "number": number, "body": body, "user": {"login": user}, "html_url": f"u/{number}",
                "repository": {"full_name": repo}, "pull_request": {"merged_at": merged_at}}}}

        timeline = [
            {"event": "labeled"}, "мусор",
            xref(5, "Refs #7", "2026-12-09T00:00:00Z"),
            xref(6, f"Refs {Q}#7", "2026-12-10T00:00:00Z", repo=CFG["repos"]["base"], user=S),
            xref(8, "Refs #7", None),                         # не слит
            xref(9, "упоминание #7", "2026-12-11T00:00:00Z"),  # не связан
            {"event": "cross-referenced", "source": {"type": "issue", "issue": {"number": 10, "body": "Refs #7",
                                                                                "repository": {"full_name": Q}}}},
        ]
        best = sq.latest_merged_pr(timeline, 7, Q)
        self.assertEqual((best["repo"], best["number"], best["author"]), (CFG["repos"]["base"], 6, S))

        class TimelineFake(FakeGitHub):
            def __init__(self):
                super().__init__()
                self.fetched = []

            def api(self, method, path, fields=None, paginate=False):
                if path.endswith("/timeline"):
                    self.fetched.append(path)
                    return (200, timeline, {}) if "/7/" in path else (404, {"message": "x"}, {})
                return super().api(method, path, fields, paginate)

        gh = TimelineFake()
        issues = [{"number": n, "labels": labels, "state": "open"} for n, labels in
                  ((7, ["status:in-review"]), (8, ["status:in-review"]), (9, ["status:ready"]),
                   (10, ["status:in-review"]), (11, ["status:blocked", "partial-delivery"]))]
        open_prs = [{"repo": Q, "body": "Closes #10"}]
        out = sq.collect_partial_prs(gh, Q, issues, open_prs)
        # 9 — не in-review, 10 — есть открытый PR: ленту не читаем
        self.assertEqual(sorted(gh.fetched), sorted(f"repos/{Q}/issues/{n}/timeline" for n in (7, 8, 11)))
        self.assertEqual(list(out), ["7"])  # 8 и 11: лента не прочитана (404) — ключа нет
        self.assertEqual(out["7"]["number"], 6)


if __name__ == "__main__":
    unittest.main()
