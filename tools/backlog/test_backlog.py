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


if __name__ == "__main__":
    unittest.main(verbosity=2)
