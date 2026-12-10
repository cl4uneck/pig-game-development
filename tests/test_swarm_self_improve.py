"""Самоулучшение роя (SI-01): событие `friction`, `swarm_stats frictions`, счётчики в `metrics`."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import log_session  # noqa: E402
import swarm_lib as lib  # noqa: E402
import swarm_stats  # noqa: E402

AT = "2026-12-10T10:00:00Z"
GOOD = {"kind": "tool", "where": "tools/swarm_queue.py", "what": "next падает на null"}


def event(details, at=AT, **extra):
    return {"type": "friction", "at": at, "details": details, **extra}


class TestFrictionValidation(unittest.TestCase):
    def check(self, details):
        for validate in (log_session.validate_event, lib.validate_event):
            validate(event(details))

    def reject(self, details, fragment=None):
        for validate in (log_session.validate_event, lib.validate_event):
            with self.assertRaises(ValueError) as cm:
                validate(event(details))
            if fragment:
                self.assertIn(fragment, str(cm.exception))

    def test_type_is_known(self):
        self.assertIn("friction", log_session.EVENT_TYPES)
        self.assertIn("friction", lib.EVENT_TYPES)

    def test_valid_minimal_and_full(self):
        self.check(GOOD)
        self.check({**GOOD, "cost_min": 10, "fix": "обработать None", "issue": 170})
        self.check({**GOOD, "cost_min": 2.5})

    def test_every_kind_accepted(self):
        for kind in ("rule", "tool", "skill", "template", "doc", "env"):
            self.check({**GOOD, "kind": kind})

    def test_bad_kind(self):
        self.reject({**GOOD, "kind": "bug"}, "kind")
        self.reject({k: v for k, v in GOOD.items() if k != "kind"}, "kind")

    def test_missing_required(self):
        self.reject({k: v for k, v in GOOD.items() if k != "where"}, "where")
        self.reject({k: v for k, v in GOOD.items() if k != "what"}, "what")
        self.reject({**GOOD, "what": "  "}, "what")
        self.reject({**GOOD, "what": "строка 1\nстрока 2"}, "what")

    def test_missing_details(self):
        for validate in (log_session.validate_event, lib.validate_event):
            with self.assertRaises(ValueError):
                validate({"type": "friction", "at": AT})

    def test_bad_optional(self):
        self.reject({**GOOD, "cost_min": "10"}, "cost_min")
        self.reject({**GOOD, "cost_min": True}, "cost_min")
        self.reject({**GOOD, "fix": 5}, "fix")
        self.reject({**GOOD, "issue": "170"}, "issue")

    def test_link_event(self):
        link = {"kind": "tool", "where": "tools/swarm_queue.py", "issue": 170, "link": True}
        self.check(link)
        self.check({**link, "what": "связано с #170"})
        self.reject({k: v for k, v in link.items() if k != "issue"}, "issue")
        self.reject({k: v for k, v in link.items() if k != "where"}, "where")
        self.reject({**link, "kind": "bug"}, "kind")
        self.reject({**link, "link": "yes"}, "link")
        # без link: what по-прежнему обязателен
        self.reject({k: v for k, v in link.items() if k != "link"}, "what")

    def test_event_types_and_kinds_match_between_modules(self):
        self.assertEqual(log_session.EVENT_TYPES, lib.EVENT_TYPES)
        self.assertEqual(log_session.FRICTION_KINDS, lib.FRICTION_KINDS)

    def test_other_types_unaffected(self):
        log_session.validate_event({"type": "claim", "at": AT})

    def test_add_event_cli(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.json"
            path.write_text("{}", encoding="utf-8")
            argv = ["add-event", "--session", str(path), "--type", "friction"]
            rc = log_session.main(argv + ["--details", json.dumps(GOOD)])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(path.read_text())["swarm_events"][0]["details"]["kind"], "tool")
            with contextlib.redirect_stderr(io.StringIO()):
                rc = log_session.main(argv + ["--details", json.dumps({**GOOD, "kind": "x"})])
            self.assertNotEqual(rc, 0)
            self.assertEqual(len(json.loads(path.read_text())["swarm_events"]), 1)


def fr(session, kind, where, what="w", at=AT, **extra):
    return {"_session": session, **event({"kind": kind, "where": where, "what": what, **extra}, at=at)}


class TestFrictionsStats(unittest.TestCase):
    def test_grouping_repeat_needs_task(self):
        rows = swarm_stats.compute_frictions([
            fr("s1", "tool", "a.py", "первое", cost_min=10, fix="f1"),
            fr("s1", "tool", "a.py", "второе", cost_min=5),            # та же сессия: повтора нет
            fr("s1", "doc", "b.md", cost_min=3),
            fr("s2", "doc", "b.md", "позднее", cost_min=2, fix="f2"),  # повтор в другой сессии
            fr("s1", "rule", "r", cost_min=1),
            fr("s2", "rule", "r", issue=170),                          # повтор, но задача уже есть
            {"type": "claim", "at": AT},
        ])
        by = {(r["kind"], r["where"]): r for r in rows}
        a, b, r = by[("tool", "a.py")], by[("doc", "b.md")], by[("rule", "r")]
        self.assertEqual((a["count"], a["sessions"], a["cost_min"], a["repeat"], a["needs_task"]), (2, 1, 15, False, False))
        self.assertEqual((a["last_what"], a["last_fix"]), ("второе", "f1"))
        self.assertEqual((b["count"], b["sessions"], b["cost_min"], b["repeat"], b["needs_task"]), (2, 2, 5, True, True))
        self.assertEqual((b["last_what"], b["last_fix"]), ("позднее", "f2"))
        self.assertEqual((r["repeat"], r["needs_task"], r["issue"]), (True, False, 170))
        self.assertEqual(rows[0]["where"], "b.md")  # needs_task — первыми

    def test_link_lifecycle(self):
        def link(session, at, issue=170):
            return {"_session": session, **event({"kind": "doc", "where": "b.md", "issue": issue, "link": True}, at=at)}

        def row(events):
            return swarm_stats.compute_frictions(events)[0]

        base = [fr("s1", "doc", "b.md", at="2026-12-01T10:00:00Z", cost_min=3),
                fr("s2", "doc", "b.md", at="2026-12-02T10:00:00Z", cost_min=2)]
        r = row(base)
        self.assertEqual((r["count"], r["needs_task"], r["recurred_after_link"]), (2, True, False))
        # привязка: needs_task гаснет, count/сессии/минуты не растут
        linked = base + [link("s3", "2026-12-03T10:00:00Z")]
        r = row(linked)
        self.assertEqual((r["count"], r["sessions"], r["cost_min"]), (2, 2, 5))
        self.assertEqual((r["needs_task"], r["recurred_after_link"], r["issue"]), (False, False, 170))
        # трение после привязки
        again = linked + [fr("s4", "doc", "b.md", at="2026-12-04T10:00:00Z")]
        r = row(again)
        self.assertEqual((r["count"], r["needs_task"], r["recurred_after_link"]), (3, False, True))
        # новая привязка позже — флаг снова гаснет, issue берётся из самой поздней
        relinked = again + [link("s5", "2026-12-05T10:00:00Z", issue=175)]
        r = row(relinked)
        self.assertEqual((r["count"], r["recurred_after_link"], r["issue"]), (3, False, 175))
        # привязки без самих трений группу не создают
        self.assertEqual(swarm_stats.compute_frictions([link("s1", AT)]), [])
        md = swarm_stats.render_frictions_markdown(swarm_stats.compute_frictions(again))
        self.assertIn("Повтор после привязки", md)

    def test_link_not_counted_in_metrics(self):
        evs = [fr("s1", "doc", "b.md", at="2026-12-01T10:00:00Z"), fr("s2", "doc", "b.md", at="2026-12-02T10:00:00Z"),
               {"_session": "s3", "type": "friction", "at": "2026-12-03T10:00:00Z",
                "details": {"kind": "doc", "where": "b.md", "issue": 9, "link": True}},
               fr("s4", "doc", "b.md", at="2026-12-04T10:00:00Z")]
        sw = swarm_stats.compute_metrics(evs, [])["swarm"]
        self.assertEqual((sw["frictions_total"], sw["frictions_repeat_without_task"],
                          sw["frictions_recurred_after_link"]), (3, 0, 1))
        self.assertIn("повторились после привязки: 1", swarm_stats.render_markdown(
            swarm_stats.compute_metrics(evs, [])))

    def test_empty(self):
        self.assertEqual(swarm_stats.compute_frictions([]), [])
        self.assertIn("| — |", swarm_stats.render_frictions_markdown([]))


class TestFrictionsCli(unittest.TestCase):
    def setUp(self):
        import tempfile, shutil
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for sid, day in (("s1", "2026-12-01"), ("s2", "2026-12-09")):
            data = {"schema_version": 2, "session_id": sid, "contributor": "cl4uneck", "swarm_events": [
                event({"kind": "skill", "where": "continue-work", "what": f"из {sid}", "cost_min": 4}, at=f"{day}T10:00:00Z"),
                event({"kind": "skill", "where": "continue-work", "what": f"ещё из {sid}"}, at=f"{day}T10:00:00Z"),
            ]}
            (self.tmp / f"{sid}.json").write_text(json.dumps(data), encoding="utf-8")

    def out(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = swarm_stats.main(["frictions", "--logs", str(self.tmp), *argv])
        self.assertEqual(rc, 0)
        return buf.getvalue()

    def test_json(self):
        rows = json.loads(self.out())
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["count"], rows[0]["sessions"], rows[0]["cost_min"]), (4, 2, 8))
        self.assertTrue(rows[0]["needs_task"])

    def test_since(self):
        rows = json.loads(self.out("--since", "2026-12-05"))
        self.assertEqual((rows[0]["count"], rows[0]["sessions"], rows[0]["repeat"]), (2, 1, False))

    def test_markdown(self):
        text = self.out("--markdown")
        self.assertIn("## Рой: трения", text)
        self.assertIn("`continue-work`", text)

    def test_metrics_counters(self):
        sessions = swarm_stats.load_sessions(self.tmp)
        result = swarm_stats.compute_metrics(swarm_stats.collect_events(sessions), sessions)
        self.assertEqual(result["swarm"]["frictions_total"], 4)
        self.assertEqual(result["swarm"]["frictions_repeat_without_task"], 1)
        self.assertIn("Трений: 4; повторных без задачи: 1; повторились после привязки: 0", swarm_stats.render_markdown(result))


if __name__ == "__main__":
    unittest.main()
