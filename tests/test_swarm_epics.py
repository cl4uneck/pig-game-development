"""«Маяк»: epics.json, строгая нарезка swarm_seed, прогресс swarm_progress, остановка depth в swarm_queue."""

import copy
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import swarm_epics as se  # noqa: E402
import swarm_lib as lib  # noqa: E402
import swarm_progress as sp  # noqa: E402
import swarm_queue as sq  # noqa: E402
import swarm_seed as ss  # noqa: E402
from swarm_fakes import FakeGitHub  # noqa: E402


def epic(id_, status="slicing", milestone="M3", budget=3, cap=4, deps=(), baseline=0, existing=(),
         deliverables=None):
    return {
        "id": id_, "milestone": milestone, "title": f"Эпик {id_}", "layer": "sim", "status": status,
        "depends_on": list(deps), "budget_tasks": budget, "hard_cap": cap, "baseline_pct": baseline,
        "existing_open_issues": list(existing), "expected_result": "результат",
        "report_path": f"log/epics/{id_}-report.md",
        "deliverables": deliverables if deliverables is not None else [
            {"id": "D1", "title": "веха 1", "weight": 60, "done": False},
            {"id": "D2", "title": "веха 2", "weight": 40, "done": False}],
        "excludes": [],
    }


def epics_doc(*epics):
    return {"schema_version": "epics.v1", "updated_on": "2026-12-17", "slicing_freeze_note": "",
            "milestones": {"M2": {"title": "M2", "status": "active"}, "M3": {"title": "M3", "status": "planned"}},
            "epics": list(epics)}


DOC = epics_doc(
    epic("M2-E1", status="done", milestone="M2", budget=2, cap=2),
    epic("M3-E1", status="sealed", deps=["M2-E1"]),
    epic("M3-E2", status="slicing", deps=["M3-E1"], budget=3, cap=4),
    epic("M3-E3", status="locked", deps=["M3-E2"], budget=5, cap=7, baseline=10),
)


def task(id_, **kw):
    base = {
        "id": id_, "title": f"Задача {id_}", "type": "task", "milestone": "M3", "track": "A",
        "repo": "development", "source": "production/roadmap/epics.json", "depends_on": [],
        "files": [f"sim/{id_.lower()}/**"], "unity_editor": False, "role": "gameplay-programmer",
        "size": "M", "for": None, "priority": 2, "goal": f"Цель {id_}", "acceptance": ["критерий"],
        "evidence": ["лог"], "notes": "", "epic": "M3-E2", "deliverable": "D1",
    }
    base.update(kw)
    return base


class TmpCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        # Изоляция: автопоиск не должен найти настоящий epics.json рядом с репозиторием.
        env = mock.patch.dict(os.environ, {"PIG_EPICS_FILE": "", "PIG_KB_PATH": str(self.dir / "kb")})
        env.start()
        self.addCleanup(env.stop)
        cand = mock.patch.object(se, "candidate_paths", lambda repo_root=None: [self.dir / "kb" / se.EPICS_REL])
        cand.start()
        self.addCleanup(cand.stop)
        self.epics_path = self.write_epics(DOC)

    def write_epics(self, doc, kb=True):
        path = (self.dir / "kb" / se.EPICS_REL) if kb else (self.dir / "epics.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return path

    def write_json(self, name, data):
        path = self.dir / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path


# --------------------------------------------------------------------------- swarm_epics

class TestEpicsSchema(TmpCase):
    def test_valid_document(self):
        self.assertEqual(se.validate_epics_data(DOC), [])
        data = se.load_epics(self.epics_path)
        self.assertEqual([e["id"] for e in se.slicing_epics(data)], ["M3-E2"])
        self.assertEqual(se.get_epic(data, "M3-E3")["status"], "locked")
        self.assertIsNone(se.get_epic(data, "M9-E9"))

    def test_schema_errors(self):
        bad = copy.deepcopy(DOC)
        bad["epics"].append(copy.deepcopy(bad["epics"][0]))  # дубль id
        bad["epics"][1]["status"] = "open"
        bad["epics"][2]["deliverables"][0]["weight"] = 50  # сумма 90
        bad["epics"][2]["hard_cap"] = 2  # меньше budget_tasks=3
        bad["epics"][3]["depends_on"] = ["M9-E1"]
        bad["epics"][3]["report_path"] = " "
        bad["epics"][0]["budget_tasks"] = 0
        errors = "\n".join(se.validate_epics_data(bad))
        for needle in ("M2-E1: id повторяется", "status='open'", "сумма весов вех = 90",
                       "hard_cap=2 меньше budget_tasks=3", "M9-E1 не найден", "пустой report_path",
                       "budget_tasks=0"):
            self.assertIn(needle, errors)
        self.assertIn("schema_version", "\n".join(se.validate_epics_data({**DOC, "schema_version": "v0"})))

    def test_load_raises_and_cli_validate(self):
        bad = copy.deepcopy(DOC)
        bad["epics"][0]["status"] = "wip"
        path = self.write_epics(bad, kb=False)
        with self.assertRaises(se.EpicsError):
            se.load_epics(path)
        code, res = se.run(["validate", "--epics-file", str(path)])
        self.assertEqual((code, res["ok"]), (1, False))
        code, res = se.run(["validate"])  # автопоиск через PIG_KB_PATH
        self.assertEqual((code, res["by_status"]), (0, {"locked": 1, "slicing": 1, "sealed": 1, "done": 1}))
        with self.assertRaises(se.EpicsError):
            se.load_epics(self.dir / "missing.json")

    def test_subtask_depth(self):
        self.assertIsNone(se.check_epic_subtask_depth("M3-E2.1", "M3-E2"))
        self.assertIsNone(se.check_epic_subtask_depth("M3-E2", "M3-E2"))
        self.assertIsNone(se.check_epic_subtask_depth("SIM-12"))
        self.assertIn("глубина", se.check_epic_subtask_depth("M3-E2.1.2", "M3-E2"))
        self.assertIn("глубина", se.check_epic_subtask_depth("A5.1.2.3"))
        self.assertEqual(se.run(["depth", "M3-E2.1.2"])[0], 1)


# --------------------------------------------------------------------------- swarm_seed

class TestSeedEpics(TmpCase):
    def setUp(self):
        super().setUp()
        self.gh = FakeGitHub()
        p = mock.patch.object(ss, "_sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)
        self.cfg = self.write_json("cfg.json", {**lib.load_config(), "slicing": {"frozen": False}})
        self.cfg_enforce = self.write_json("cfg_enforce.json", {**lib.load_config(),
                                                                "slicing": {"frozen": False, "epics_enforce": True}})

    def seed(self, tasks):
        return self.write_json("seed.json", tasks)

    def run_seed(self, cmd, tasks, *extra, cfg=None):
        argv = ["--config", str(cfg or self.cfg), cmd, "--seed", str(self.seed(tasks)), *extra]
        if cmd == "apply":
            argv += ["--sleep", "0"]
        return ss.run(argv, self.gh)

    def test_slicing_epic_passes_and_marker_has_epic(self):
        code, res = self.run_seed("validate", [task("M3-E2.1"), task("M3-E2.2", deliverable="D2")],
                                  "--epics-file", str(self.epics_path))
        self.assertEqual(code, 0, res)
        code, res = self.run_seed("apply", [task("M3-E2.1")], "--epics-file", str(self.epics_path))
        self.assertEqual(code, 0, res)
        body = next(iter(self.gh.issues.values()))["body"]
        meta = lib.parse_marker(body, "task")
        self.assertEqual((meta["epic"], meta["deliverable"]), ("M3-E2", "D1"))
        # повторный apply идемпотентен: хэш учитывает epic/deliverable стабильно
        code, res = self.run_seed("apply", [task("M3-E2.1")], "--epics-file", str(self.epics_path))
        self.assertEqual((code, res["created"], res["updated"], res["unchanged"]), (0, [], [], 1))

    def test_epic_id_alias_and_export_roundtrip(self):
        t = task("M3-E2.1")
        t["epic_id"], t["deliverable_id"] = t.pop("epic"), t.pop("deliverable")
        code, res = self.run_seed("apply", [t], "--epics-file", str(self.epics_path))
        self.assertEqual(code, 0, res)
        out = self.dir / "export.json"
        code, _ = ss.run(["--config", str(self.cfg), "export", "--out", str(out)], self.gh)
        exported = json.loads(out.read_text(encoding="utf-8"))
        items = exported["tasks"] if isinstance(exported, dict) else exported
        self.assertEqual((items[0]["epic"], items[0]["deliverable"]), ("M3-E2", "D1"))

    def test_refuses_non_slicing_epics(self):
        for eid, status in (("M3-E3", "locked"), ("M3-E1", "sealed"), ("M2-E1", "done")):
            with self.subTest(status=status):
                code, res = self.run_seed("validate", [task(f"{eid}.1", epic=eid)], "--epics-file",
                                          str(self.epics_path))
                self.assertEqual(code, 1)
                self.assertTrue(any(f"статусе '{status}'" in e for e in res["errors"]), res["errors"])
                code, res = self.run_seed("apply", [task(f"{eid}.1", epic=eid)], "--epics-file",
                                          str(self.epics_path))
                self.assertEqual(code, 1)
                self.assertEqual(self.gh.issues, {})

    def test_refuses_unknown_deliverable_depth_missing_fields_and_unknown_epic(self):
        cases = [
            (task("M3-E2.1", deliverable="D9"), "веха D9 не найдена"),
            (task("M3-E2.1.2"), "глубина подзадачи 2"),
            (task("M3-E2.1", deliverable=None), "нет поля `deliverable`"),
            (task("M3-E2.1", epic="M9-E9"), "эпик M9-E9 не найден"),
        ]
        for t, needle in cases:
            with self.subTest(needle=needle):
                code, res = self.run_seed("validate", [t], "--epics-file", str(self.epics_path))
                self.assertEqual(code, 1)
                self.assertTrue(any(needle in e for e in res["errors"]), res["errors"])

    def test_hard_cap_counts_queue_and_seed(self):
        tasks = [task(f"M3-E2.{i}") for i in range(1, 6)]  # 5 > hard_cap 4
        code, res = self.run_seed("validate", tasks, "--epics-file", str(self.epics_path))
        self.assertEqual(code, 1)
        self.assertTrue(any("hard_cap=4" in e for e in res["errors"]), res["errors"])
        # в очереди уже 2 задачи эпика: 2 + 3 > 4
        for n, ident in ((1, "M3-E2.8"), (2, "M3-E2.9")):
            self.gh.add_issue(n, f"[{ident}] x", lib.render_marker("task", {"id": ident, "epic": "M3-E2"}),
                              labels=["status:ready"])
        code, res = self.run_seed("plan", tasks[:3], "--epics-file", str(self.epics_path))
        self.assertEqual(code, 1)
        self.assertTrue(any("в очереди 2 + в seed 3" in e for e in res["errors"]), res["errors"])
        code, res = self.run_seed("plan", tasks[:2], "--epics-file", str(self.epics_path))
        self.assertEqual(code, 0, res)

    def test_enforce_requires_epic_and_legacy_seed_without_epics_unchanged(self):
        legacy = task("A1")
        legacy.pop("epic"), legacy.pop("deliverable")
        code, res = self.run_seed("validate", [legacy])  # без enforce и без файла: старое поведение
        self.assertEqual(code, 0, res)
        self.assertNotIn("epics_file", res)
        code, res = self.run_seed("validate", [legacy], cfg=self.cfg_enforce)  # enforce + найден файл
        self.assertEqual(code, 1)
        self.assertTrue(any("нет поля `epic`" in e for e in res["errors"]), res["errors"])
        self.epics_path.unlink()  # enforce без файла — старое поведение
        code, res = self.run_seed("validate", [legacy], cfg=self.cfg_enforce)
        self.assertEqual(code, 0, res)
        code, res = self.run_seed("validate", [task("M3-E2.1")])  # у задачи epic, а файла нет
        self.assertEqual(code, 1)
        self.assertIn("epics.json не найден", res["errors"][0])

    def test_enforce_exempts_pre_beacon_milestones_meta_and_human(self):
        exempt = [task("A1", milestone="M1a"), task("SW-SLICE-2", track="meta"), task("AUD-7"),
                  {**task("H-1", type="human"), "for": "O", "human_reason": "секрет", "tried": "пробовал",
                   "human_kind": "secret", "size": "S", "files": []}]
        for t in exempt:
            t.pop("epic"), t.pop("deliverable")
        code, res = self.run_seed("validate", exempt, cfg=self.cfg_enforce)
        self.assertEqual(code, 0, res)
        # мета-задача с явным эпиком всё равно проверяется
        code, res = self.run_seed("validate", [task("SW-X", epic="M3-E3")], cfg=self.cfg_enforce)
        self.assertEqual(code, 1)

    def test_legacy_hash_unchanged_without_epic(self):
        legacy = ss.normalize([{**task("A1"), "epic": None, "deliverable": None}])[0]
        self.assertNotIn("epic", legacy)
        self.assertNotIn('"epic"', ss.task_marker(legacy))


# --------------------------------------------------------------------------- swarm_progress

def gh_issue(n, ident, epic_id=None, deliverable=None, state="open", reason=None, title=None):
    meta = {"id": ident}
    if epic_id:
        meta["epic"] = epic_id
    if deliverable:
        meta["deliverable"] = deliverable
    return {"number": n, "title": title or f"[{ident}] задача", "state": state,
            "state_reason": reason or ("completed" if state == "closed" else None),
            "labels": [{"name": "type:task"}], "body": lib.render_marker("task", meta)}


class TestProgress(TmpCase):
    def doc(self):
        d = copy.deepcopy(DOC)
        d["epics"][1]["existing_open_issues"] = [50]
        return d

    def issues(self):
        return [
            gh_issue(10, "M3-E2.1", "M3-E2", "D1", state="closed"),
            gh_issue(11, "M3-E2.2", "M3-E2", "D1"),
            gh_issue(12, "M3-E2.3", "M3-E2", "D2", state="closed"),
            gh_issue(13, "M3-E2.4", "M3-E2", "D2", state="closed", reason="not_planned"),
            gh_issue(20, "X", title="[M3-E1.1] по заголовку", state="closed"),
            gh_issue(50, "LEGACY", state="closed"),  # existing_open_issues эпика M3-E1
            {"number": 99, "title": "[M3-E2.9] PR", "pull_request": {}, "state": "open"},
        ]

    def rows(self, res):
        return {r["id"]: r for r in res["epics"]}

    def test_pct_remaining_and_report_flags(self):
        kb = self.dir / "kb"
        res = sp.compute(self.doc(), self.issues(), kb_root=kb)
        rows = self.rows(res)
        # slicing: D1 1/2 × 60 = 30, D2 1/1 × 40 = 40 → 70%; остаток max(1, 3 − 2) = 1
        self.assertEqual((rows["M3-E2"]["pct"], rows["M3-E2"]["remaining_tasks"]), (70.0, 1))
        self.assertEqual((rows["M3-E2"]["issues_open"], rows["M3-E2"]["issues_closed"]), (1, 2))
        self.assertEqual(rows["M3-E2"]["done_deliverables"], 1)
        # sealed без открытых задач → нужен отчёт; % по baseline (задачи без вех)
        self.assertEqual((rows["M3-E1"]["remaining_tasks"], rows["M3-E1"]["issues_closed"]), (0, 2))
        self.assertTrue(rows["M3-E1"]["needs_report"])
        # locked: остаток = budget, % = baseline
        self.assertEqual((rows["M3-E3"]["pct"], rows["M3-E3"]["remaining_tasks"]), (10.0, 5))
        # done: 100% и 0, но файла отчёта нет
        self.assertEqual((rows["M2-E1"]["pct"], rows["M2-E1"]["remaining_tasks"]), (100.0, 0))
        self.assertTrue(rows["M2-E1"]["report_missing"])
        self.assertEqual((res["reports_due"], res["reports_missing"]), (["M3-E1"], ["M2-E1"]))
        self.assertEqual(res["horizon"]["remaining_tasks"], 0 + 0 + 1 + 5)
        self.assertEqual(list(res["milestones"]), ["M2", "M3"])

    def test_done_deliverables_and_baseline_without_issues(self):
        d = self.doc()
        d["epics"][3]["deliverables"][0]["done"] = True  # locked, веха D1 (60) выполнена
        rows = self.rows(sp.compute(d, []))
        self.assertEqual((rows["M3-E3"]["pct"], rows["M3-E3"]["done_deliverables"]), (60.0, 1))
        self.assertEqual(rows["M3-E2"]["remaining_tasks"], 3)  # slicing без задач: budget
        self.assertTrue(rows["M3-E1"]["needs_report"])  # sealed без открытых задач

    def test_sealed_with_open_issue_needs_no_report_and_report_file_clears_missing(self):
        issues = [gh_issue(30, "M3-E1.1", "M3-E1", "D1")]
        rows = self.rows(sp.compute(self.doc(), issues + [gh_issue(50, "LEGACY", state="closed")]))
        self.assertEqual((rows["M3-E1"]["remaining_tasks"], rows["M3-E1"]["needs_report"]), (1, False))
        report = self.dir / "kb" / "log" / "epics" / "M2-E1-report.md"
        report.parent.mkdir(parents=True)
        report.write_text("# отчёт\n", encoding="utf-8")
        rows = self.rows(sp.compute(self.doc(), [], kb_root=self.dir / "kb"))
        self.assertFalse(rows["M2-E1"]["report_missing"])

    def test_cli_offline_formats_and_check_reports(self):
        self.write_epics(self.doc())
        issues = self.write_json("issues.json", {"issues": self.issues()})
        base = ["--epics-file", str(self.epics_path), "--issues-json", str(issues)]
        code, res = sp.run(base + ["--format", "json"])
        self.assertEqual((code, res["reports_due"]), (0, ["M3-E1"]))
        self.assertEqual(sp.run(base + ["--check-reports"])[0], 1)
        code, res = sp.run(base + ["--milestone", "M2"])
        self.assertEqual([r["id"] for r in res["epics"]], ["M2-E1"])
        for fmt, needle in (("table", "Горизонт до 1.0"), ("markdown", "| Эпик |")):
            buf = io.StringIO()
            with redirect_stdout(buf):
                sp.main(base + ["--format", fmt])
            self.assertIn(needle, buf.getvalue())
            self.assertIn("M3-E1", buf.getvalue())
        code, res = sp.run(["--epics-file", str(self.dir / "none.json"), "--issues-json", str(issues)])
        self.assertEqual((code, res["ok"]), (1, False))


# --------------------------------------------------------------------------- swarm_queue depth

def q_snap(issues=()):
    cfg = lib.load_config()
    return {"schema": 1, "now": "2026-12-17T12:00:00Z", "queue_repo": cfg["queue_repo"], "repos": cfg["repos"],
            "issues": list(issues), "prs": [], "open_pr_counts": {}, "merged_prs": [], "claims": []}


class TestQueueDepthEpics(TmpCase):
    def cfg(self, **slicing):
        return {**lib.load_config(), "slicing": {"frozen": False, **slicing}}

    def test_no_slicing_epics_stops_slicing(self):
        doc = copy.deepcopy(DOC)
        doc["epics"][2]["status"] = "sealed"
        self.write_epics(doc)
        code, res = sq.run(["depth"], snapshot=q_snap(), cfg=self.cfg(epics_enforce=True))
        self.assertEqual(code, 0)
        self.assertEqual((res["slicing_open_epics"], res["needs_slicing"], res["slicing_stop_reason"]),
                         (0, False, "no_slicing_epics"))

    def test_open_slicing_epic_keeps_threshold(self):
        code, res = sq.run(["depth"], snapshot=q_snap(), cfg=self.cfg(epics_enforce=True))
        self.assertEqual((res["slicing_open_epics"], res["needs_slicing"]), (1, True))
        self.assertNotIn("slicing_stop_reason", res)

    def test_without_enforce_depth_is_unchanged(self):
        code, res = sq.run(["depth"], snapshot=q_snap(), cfg=self.cfg())
        self.assertNotIn("slicing_open_epics", res)
        self.assertTrue(res["needs_slicing"])
        code, res = sq.run(["depth", "--epics-file", str(self.epics_path)], snapshot=q_snap(), cfg=self.cfg())
        self.assertEqual((res["slicing_open_epics"], res["needs_slicing"]), (1, True))


if __name__ == "__main__":
    unittest.main()
