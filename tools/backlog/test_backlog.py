"""Проверки CLI бэклога и совместимости плана с seed роя."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

import yaml

from validate_backlog import PARALLEL, QUEUE_SNAPSHOT, ROADMAP, kb_path


TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent


class BacklogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        self.backlog = self.temp / "M2.yaml"
        self.data = yaml.safe_load((ROOT / "backlog/M2.yaml").read_text(encoding="utf-8"))

    def run_cli(self, script, *args, expected=0, **kwargs):
        result = subprocess.run(
            [sys.executable, str(TOOLS / script), *map(str, args)],
            cwd=self.temp, capture_output=True, text=True, check=False, **kwargs,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def validate(self, *args, expected=1):
        self.backlog.write_text(yaml.safe_dump(self.data, allow_unicode=True), encoding="utf-8")
        return self.run_cli("backlog/validate_backlog.py", self.backlog, "--json", *args, expected=expected)

    def copy_kb(self):
        original = kb_path(None)
        checkout = self.temp / "pig-game-base"
        for relative in (PARALLEL, QUEUE_SNAPSHOT, ROADMAP):
            dest = checkout / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original / relative, dest)
        return checkout

    def card(self, task_id):
        return next(card for card in self.data["tasks"] if card["id"] == task_id)

    def test_green(self):
        report = self.validate(expected=0)
        self.assertEqual(report["coverage"], 100)
        self.assertGreater(report["roadmap"]["total"], 0)
        self.assertGreater(report["parallel_plan"]["total"], 0)

    def test_cycle(self):
        self.card("B2a")["depends_on"].append("B2b")
        self.assertIn("цикл зависимостей", " ".join(self.validate()["errors"]))

    def test_unknown_dependency(self):
        self.card("B0")["depends_on"].append("missing")
        self.assertIn("missing", " ".join(self.validate()["errors"]))

    def test_duplicate_id(self):
        self.data["tasks"].append(dict(self.card("B0")))
        self.assertIn("ID повторяется", " ".join(self.validate()["errors"]))

    def test_schema_rejects_bad_priority(self):
        self.card("B0")["priority"] = True
        self.assertIn("priority", " ".join(self.validate()["errors"]))

    def test_missing_roadmap_row(self):
        self.data["tasks"].remove(self.card("2.11"))
        report = self.validate()
        self.assertEqual(report["roadmap"]["missing"], ["2.11"])
        self.assertLess(report["coverage"], 100)

    def test_missing_parallel_plan_row(self):
        self.data["tasks"].remove(self.card("B2b"))
        self.card("B4.2")["depends_on"].remove("B2b")
        report = self.validate()
        self.assertEqual(report["roadmap"]["missing"], [])
        self.assertEqual(report["parallel_plan"]["missing"], ["B2b"])

    def test_roadmap_drift(self):
        checkout = self.copy_kb()
        roadmap = checkout / ROADMAP
        text = roadmap.read_text(encoding="utf-8")
        updated = text.replace("**Выход M2:**", "| 2.99 | Новая проба | Агент | Отчёт |\n\n**Выход M2:**")
        self.assertNotEqual(updated, text)
        roadmap.write_text(updated, encoding="utf-8")
        self.assertEqual(self.validate("--kb", checkout)["roadmap"]["missing"], ["2.99"])

    def test_cycle_through_external_dependency(self):
        checkout = self.copy_kb()
        source = checkout / QUEUE_SNAPSHOT
        snapshot = json.loads(source.read_text(encoding="utf-8"))
        decision = next(task for task in snapshot["tasks"] if task["id"] == "ЗР-01")
        decision["depends_on"].append("B0")
        source.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        report = self.validate("--kb", checkout)
        self.assertIn("цикл зависимостей через снимок очереди", " ".join(report["errors"]))

    def test_cp1251_json_output(self):
        env = os.environ.copy()
        env.pop("PYTHONUTF8", None)
        env["PYTHONIOENCODING"] = "cp1251"
        for script, args in (
            ("backlog/produce.py", ("--dry-run", "--json")),
            ("backlog/validate_backlog.py", ("--json",)),
        ):
            with self.subTest(script=script):
                expected = self.run_cli(script, *args)
                actual = self.run_cli(script, *args, env=env, encoding="ascii")
                self.assertEqual(actual, expected)
                if script.endswith("produce.py"):
                    cards = actual["tasks"] + actual["excluded"]
                    self.assertEqual({card["id"]: card for card in cards},
                                     {card["id"]: card for card in self.data["tasks"]})
                    self.assertIn("→", json.dumps(actual, ensure_ascii=False))

        self.card("B0")["depends_on"].append("неизвестная→зависимость")
        self.backlog.write_text(yaml.safe_dump(self.data, allow_unicode=True), encoding="utf-8")
        for script in ("backlog/produce.py", "backlog/validate_backlog.py"):
            with self.subTest(script=script, invalid=True):
                args = (self.backlog, "--json")
                expected = self.run_cli(script, *args, expected=1)
                actual = self.run_cli(script, *args, expected=1, env=env, encoding="ascii")
                self.assertEqual(actual, expected)
                self.assertIn("неизвестная→зависимость", " ".join(actual["errors"]))

    def test_dry_run_seed(self):
        plan = self.run_cli("backlog/produce.py", "--dry-run", "--json")
        self.assertTrue(plan["dry_run"])
        cards = plan["tasks"]
        ids = [card["id"] for card in cards]
        self.assertNotIn("2.11", ids)
        self.assertIn("2.11", {task["id"] for task in plan["excluded"]})
        positions = {task_id: index for index, task_id in enumerate(ids)}
        for card in cards:
            for dep in card["depends_on"]:
                if dep in positions:
                    self.assertLess(positions[dep], positions[card["id"]])
        seed, snapshot = self.temp / "seed.json", self.temp / "snapshot.json"
        seed.write_text(json.dumps(plan), encoding="utf-8")
        snapshot.write_text(json.dumps(plan["external_dependencies"]), encoding="utf-8")
        self.assertTrue(self.run_cli("swarm_seed.py", "validate", "--seed", seed,
                                     "--queue-snapshot", snapshot)["ok"])


class SyncTests(unittest.TestCase):
    """Проверки sync.py: расхождения со снимком, граф зависимостей, лимит WIP, cp1251."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        self.real_backlog = self.temp / "M2.yaml"
        shutil.copyfile(ROOT / "backlog/M2.yaml", self.real_backlog)

    def run_sync(self, args, expected=0, env=None, encoding=None):
        result = subprocess.run(
            [sys.executable, str(TOOLS / "backlog/sync.py"), *map(str, args)],
            cwd=self.temp, capture_output=True, text=True, encoding=encoding or "utf-8",
            check=False, env=env,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def run_json(self, args, expected=0, env=None, encoding=None):
        return json.loads(self.run_sync(args, expected, env, encoding).stdout)

    def write_backlog(self, tasks):
        path = self.temp / "synthetic.yaml"
        data = {"milestone": "M2", "external_dependencies": [], "tasks": tasks}
        path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        return path

    def issue(self, number, sid, labels, state="open", state_reason=None, deps=None, assignees=None):
        marker = json.dumps({"id": sid, "depends_on": deps or []}, ensure_ascii=False)
        body = f'<!-- swarm:task {marker} -->\n\n## Цель\nПроба {sid}.\n'
        return {"number": number, "title": f"[{sid}] проба", "body": body, "labels": labels,
                "state": state, "state_reason": state_reason,
                "assignees": [{"login": login} for login in assignees or []],
                "created_at": "2026-12-12T00:00:00Z", "updated_at": "2026-12-12T00:00:00Z",
                "closed_at": "2026-12-12T00:00:00Z" if state == "closed" else None}

    def write_snapshot(self, issues, claims=None):
        path = self.temp / "snapshot.json"
        doc = {"schema": 1, "now": "2026-12-12T00:00:00Z",
               "queue_repo": "cl4uneck/pig-game-development",
               "repos": {"development": "cl4uneck/pig-game-development", "base": "cl4uneck/pig-game-base"},
               "issues": issues, "prs": [], "claims": claims or []}
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return path

    def copy_kb(self):
        original = kb_path(None)
        checkout = self.temp / "pig-game-base"
        for relative in (PARALLEL, QUEUE_SNAPSHOT, ROADMAP):
            dest = checkout / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original / relative, dest)
        return checkout

    def card(self, task_id):
        data = yaml.safe_load(self.real_backlog.read_text(encoding="utf-8"))
        return next(card for card in data["tasks"] if card["id"] == task_id)

    def modify_card(self, task_id, **changes):
        data = yaml.safe_load(self.real_backlog.read_text(encoding="utf-8"))
        card = next(card for card in data["tasks"] if card["id"] == task_id)
        card.update(changes)
        self.real_backlog.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    def test_sync_categories(self):
        backlog = self.write_backlog([
            {"id": "A", "status": "ready", "depends_on": []},
            {"id": "B", "status": "blocked", "depends_on": ["A"]},
            {"id": "C", "status": "ready", "depends_on": []},
            {"id": "D", "status": "ready", "depends_on": []},
            {"id": "F", "status": "blocked", "depends_on": ["A"]},
            {"id": "G", "status": "done", "depends_on": []},
            {"id": "H", "status": "deferred", "depends_on": []},
        ])
        snapshot = self.write_snapshot([
            self.issue(1, "A", ["M2", "status:ready"]),
            self.issue(2, "B", ["M2", "status:blocked"], deps=["A"]),
            self.issue(3, "C", ["M2", "status:claimed"]),
            self.issue(4, "F", ["M2", "status:blocked"], deps=[]),
            self.issue(5, "G", ["M2", "status:ready"], state="closed", state_reason="completed"),
            self.issue(6, "E", ["M2", "status:ready"]),
        ])
        report = self.run_json(("--backlog", backlog, "--snapshot", snapshot, "--json"))
        self.assertTrue(report["ok"])
        self.assertEqual({item["id"] for item in report["in_sync"]}, {"A", "B", "G"})
        self.assertEqual([item["id"] for item in report["missing_in_github"]], ["D"])
        self.assertEqual([item["id"] for item in report["extra_in_github"]], ["E"])
        drift = {item["id"]: item for item in report["status_drift"]}
        self.assertEqual(drift["C"]["github"], "claimed")
        self.assertEqual(drift["C"]["backlog"], "ready")
        deps_drift = {item["id"]: item for item in report["deps_drift"]}
        self.assertEqual(deps_drift["F"]["backlog"], ["A"])
        self.assertEqual(deps_drift["F"]["github"], [])
        self.assertNotIn("H", {item["id"] for item in report["missing_in_github"]})

    def test_graph_green(self):
        kb = self.copy_kb()
        report = self.run_json(("graph", "--backlog", self.real_backlog, "--kb", kb, "--json"))
        self.assertTrue(report["ok"])
        data = yaml.safe_load(self.real_backlog.read_text(encoding="utf-8"))
        active = [card for card in data["tasks"] if card["status"] != "deferred"]
        order = report["topo_order"]
        positions = {task_id: index for index, task_id in enumerate(order)}
        self.assertEqual(sorted(positions), sorted(card["id"] for card in active))
        for card in active:
            for dep in card["depends_on"]:
                if dep in positions:
                    self.assertLess(positions[dep], positions[card["id"]])
        chain = report["critical_path"]
        self.assertEqual(len(chain), report["critical_path_length"])
        self.assertGreaterEqual(len(chain), 1)
        by_id = {card["id"]: card for card in data["tasks"]}
        for first, second in zip(chain, chain[1:]):
            self.assertIn(first, by_id[second]["depends_on"])
        ready = set(report["ready_to_start"])
        blocked = {item["id"]: item["unmet_deps"] for item in report["blocked"]}
        self.assertFalse(ready & blocked.keys())
        self.assertEqual(ready | blocked.keys(), positions.keys())
        for task_id in ready:
            for dep in by_id[task_id]["depends_on"]:
                self.assertEqual(by_id[dep]["status"], "done", f"{task_id} готов при незакрытой {dep}")

    def test_graph_ready_with_snapshot(self):
        kb = self.copy_kb()
        snapshot = self.write_snapshot([
            self.issue(7, "ЗР-01", ["M1b", "status:ready"], state="closed", state_reason="completed"),
        ])
        report = self.run_json(("graph", "--backlog", self.real_backlog, "--kb", kb,
                                "--snapshot", snapshot, "--json"))
        self.assertTrue(report["ok"])
        self.assertIn("B0", report["ready_to_start"])

    def test_graph_cycle_and_dangling_exit_1(self):
        kb = self.copy_kb()
        self.modify_card("B2a", depends_on=self.card("B2a")["depends_on"] + ["B2b"])
        report = self.run_json(("graph", "--backlog", self.real_backlog, "--kb", kb, "--json"), expected=1)
        self.assertFalse(report["ok"])
        self.assertIn("цикл зависимостей", " ".join(report["errors"]))
        self.restore_card("B2a")
        self.modify_card("B0", depends_on=self.card("B0")["depends_on"] + ["missing"])
        report = self.run_json(("graph", "--backlog", self.real_backlog, "--kb", kb, "--json"), expected=1)
        self.assertIn("missing", " ".join(report["errors"]))

    def restore_card(self, task_id):
        data = yaml.safe_load((ROOT / "backlog/M2.yaml").read_text(encoding="utf-8"))
        card = next(card for card in data["tasks"] if card["id"] == task_id)
        self.modify_card(task_id, depends_on=card["depends_on"])

    def test_wip_limits(self):
        snapshot = self.write_snapshot(
            [
                self.issue(10, "W1", ["M2", "status:claimed"]),
                self.issue(11, "W2", ["M2", "status:in-review"]),
                self.issue(12, "W3", ["M2", "status:claimed"]),
                self.issue(13, "W4", ["M2", "status:ready"]),
            ],
            claims=[
                {"issue": 11, "task_id": "W2", "holder": "cl4uneck", "letter": "C", "state": "fresh"},
                {"issue": 12, "task_id": "W3", "holder": "Serafym-lab", "letter": "S", "state": "fresh"},
            ],
        )
        over = self.run_json(("wip", "--snapshot", snapshot, "--wip-limit", 2, "--json"), expected=1)
        self.assertFalse(over["ok"])
        self.assertEqual(over["total"], 3)
        self.assertTrue(over["violators"])
        under = self.run_json(("wip", "--snapshot", snapshot, "--wip-limit", 5, "--json"))
        self.assertTrue(under["ok"])
        self.assertEqual(under["total"], 3)
        self.assertEqual(under["per_participant"], {"unassigned": 1, "C": 1, "S": 1})
        self.assertEqual(under["violators"], [])

    def test_wip_assignee_without_claim(self):
        """in-review без клейма: исполнитель берётся из `assignees`, иначе лимит WIP не ловится."""
        snapshot = self.write_snapshot(
            [
                self.issue(20, "R1", ["M2", "status:in-review"], assignees=["cl4uneck"]),
                self.issue(21, "R2", ["M2", "status:claimed"],
                           assignees=["Serafym-lab"]),
                self.issue(22, "R3", ["M2", "status:ready"]),
            ],
            claims=[{"issue": 21, "task_id": "R2", "holder": "Serafym-lab", "letter": "S",
                     "state": "fresh"}],
        )
        report = self.run_json(("wip", "--snapshot", snapshot, "--json"))
        self.assertEqual(report["total"], 2)
        self.assertEqual(report["per_participant"], {"C": 1, "S": 1})
        over = self.run_json(("wip", "--snapshot", snapshot, "--wip-limit", 1, "--json"), expected=1)
        self.assertFalse(over["ok"])
        self.assertEqual(over["total"], 2)
        self.assertIn({"scope": "total", "participant": None, "count": 2, "limit": 1}, over["violators"])
        under = self.run_json(("wip", "--snapshot", snapshot, "--wip-limit", 2, "--json"))
        self.assertTrue(under["ok"])

    def test_wip_assignee_two_tasks_same_participant(self):
        """Задача в `in-review` без клейма + задача `C` с клеймом = 2 задачи на `C` (регресс ревью #373)."""
        snapshot = self.write_snapshot(
            [
                self.issue(20, "R1", ["M2", "status:in-review"], assignees=["cl4uneck"]),
                self.issue(21, "R2", ["M2", "status:claimed"], assignees=["cl4uneck"]),
            ],
            claims=[{"issue": 21, "task_id": "R2", "holder": "cl4uneck", "letter": "C",
                     "state": "fresh"}],
        )
        report = self.run_json(("wip", "--snapshot", snapshot, "--json"))
        self.assertEqual(report["total"], 2)
        self.assertEqual(report["per_participant"], {"C": 2})
        over = self.run_json(("wip", "--snapshot", snapshot, "--wip-limit", 1, "--json"), expected=1)
        self.assertFalse(over["ok"])
        self.assertIn("C", {v["participant"] for v in over["violators"] if v["scope"] == "participant"})

    def test_wip_stale_claim_with_ready_label(self):
        """Клейм `stale`/`expired` при отставшей метке `status:ready` остаётся в активном WIP."""
        snapshot = self.write_snapshot(
            [
                self.issue(23, "T1", ["M2", "status:ready"]),
                self.issue(24, "T2", ["M2", "status:ready"]),
                self.issue(25, "T3", ["M2", "status:ready"]),
            ],
            claims=[
                {"issue": 23, "task_id": "T1", "holder": "cl4uneck", "letter": "C", "state": "stale"},
                {"issue": 24, "task_id": "T2", "holder": "Serafym-lab", "letter": "S", "state": "expired"},
            ],
        )
        report = self.run_json(("wip", "--snapshot", snapshot, "--json"))
        self.assertGreaterEqual(report["total"], 2)
        self.assertEqual(report["per_participant"], {"C": 1, "S": 1})
        self.assertEqual({item["claim_state"] for item in report["active"]}, {"stale", "expired"})

    def test_wip_participant_normalization(self):
        """Ник -> буква через `participants`, алиас буквы, неизвестный assignee -> unassigned."""
        snapshot = self.write_snapshot(
            [
                self.issue(30, "N1", ["M2", "status:claimed"], assignees=["o-e-lytvynskyi"]),
                self.issue(31, "N2", ["M2", "status:in-review"], assignees=["dependabot[bot]"]),
                self.issue(32, "N3", ["M2", "status:in-review"],
                           assignees=["dependabot[bot]", "cl4uneck"]),
            ],
            claims=[{"issue": 30, "task_id": "N1", "holder": "o-e-lytvynskyi", "letter": "L",
                     "state": "fresh"}],
        )
        report = self.run_json(("wip", "--snapshot", snapshot, "--json"))
        self.assertEqual(report["total"], 3)
        self.assertEqual(report["per_participant"], {"O": 1, "unassigned": 1, "C": 1})

    def test_sync_mode_wip_limit(self):
        backlog = self.write_backlog([{"id": "A", "status": "ready", "depends_on": []}])
        snapshot = self.write_snapshot(
            [self.issue(10, "A", ["M2", "status:claimed"]), self.issue(11, "W2", ["M2", "status:in-review"])],
        )
        over = self.run_json(("--backlog", backlog, "--snapshot", snapshot, "--wip-limit", 1, "--json"), expected=1)
        self.assertFalse(over["ok"])
        self.assertFalse(over["wip"]["ok"])
        under = self.run_json(("--backlog", backlog, "--snapshot", snapshot, "--wip-limit", 5, "--json"))
        self.assertTrue(under["ok"])
        self.assertTrue(under["wip"]["ok"])

    def test_cli_snapshot_source_required(self):
        """Ровно один источник снимка: без флага, с обоими флагами и `graph --live` — код 2 без сети."""
        snapshot = self.write_snapshot([self.issue(1, "A", ["M2", "status:ready"])])
        env = self.utf8_env()
        cases = {
            ("wip", "--json"): "ровно один источник",
            ("wip", "--snapshot", snapshot, "--live", "--json"): "ровно один источник",
            ("--backlog", self.real_backlog, "--json"): "ровно один источник",
            ("--backlog", self.real_backlog, "--snapshot", snapshot, "--live", "--json"): "ровно один источник",
            ("graph", "--backlog", self.real_backlog, "--live", "--json"): "graph",
        }
        for args, needle in cases.items():
            with self.subTest(args=args):
                result = self.run_sync(args, expected=2, env=env)
                self.assertEqual(result.stdout, "")
                self.assertIn(needle, result.stderr)
                self.assertNotIn("github.com", result.stderr)

    def test_missing_snapshot_exit_2(self):
        missing = self.temp / "нет-такого-файла.json"
        report = self.run_json(("wip", "--snapshot", missing, "--json"), expected=2)
        self.assertFalse(report["ok"])
        self.assertIn("снимок не прочитан", " ".join(report["errors"]))
        backlog = self.write_backlog([{"id": "A", "status": "ready", "depends_on": []}])
        self.run_json(("--backlog", backlog, "--snapshot", missing, "--json"), expected=2)

    def test_malformed_snapshot_exit_1(self):
        broken = self.temp / "broken.json"
        broken.write_text('{"schema": 1, "now": "2026-12-12T00:00:00Z"}', encoding="utf-8")
        report = self.run_json(("wip", "--snapshot", broken, "--json"), expected=1)
        self.assertFalse(report["ok"])

    def clean_env(self):
        env = os.environ.copy()
        env.pop("PYTHONUTF8", None)
        env.pop("PYTHONIOENCODING", None)
        return env

    def utf8_env(self):
        env = self.clean_env()
        env["PYTHONIOENCODING"] = "utf-8"
        return env

    def test_graph_formats(self):
        kb = self.copy_kb()
        text = self.run_sync(("graph", "--backlog", self.real_backlog, "--kb", kb, "--format", "text"),
                             env=self.clean_env()).stdout
        self.assertIn("->", text)
        mermaid = self.run_sync(("graph", "--backlog", self.real_backlog, "--kb", kb,
                                 "--format", "mermaid"), env=self.clean_env()).stdout
        self.assertTrue(mermaid.startswith("graph TD"))
        dot = self.run_sync(("graph", "--backlog", self.real_backlog, "--kb", kb,
                             "--format", "dot"), env=self.clean_env()).stdout
        self.assertIn("digraph", dot)

    def test_cp1251_sync_json(self):
        env = self.clean_env()
        env["PYTHONIOENCODING"] = "cp1251"
        snapshot = self.write_snapshot([self.issue(1, "A", ["M2", "status:ready"])])
        args = ("--backlog", self.real_backlog, "--snapshot", snapshot, "--json")
        expected = self.run_json(args, env=self.clean_env())
        actual = self.run_json(args, env=env, encoding="ascii")
        self.assertEqual(actual, expected)
        kb = self.copy_kb()
        graph_args = ("graph", "--backlog", self.real_backlog, "--kb", kb, "--format", "text")
        text = self.run_sync(graph_args, env=self.clean_env()).stdout
        cp_text = self.run_sync(graph_args, env=env, encoding="cp1251").stdout
        self.assertEqual(cp_text, text)
        # ошибка CLI под cp1251: сообщение в stderr кодируется без падения
        result = self.run_sync(("wip", "--json"), expected=2, env=env, encoding="cp1251")
        self.assertIn("ровно один источник", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
