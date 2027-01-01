"""Тесты валидатора предпроверки манифеста M4 (issue #1195, раздел 2.1 методики).

Проверяют контракт testing/m4-patrol-scaling-measurement.md#21:
полноту полей раздела 2, состав 16 ячеек на породу, разворачивание диапазонов
сидов, 20 обязательных парных рёбер, замки isolated-рёбер и оба синтетических
примера (Пример A -> PASS 20/20, Пример B -> FAIL 14/20).
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import verify_m4_patrol_preflight as vmp  # noqa: E402

TOOL = ROOT / "tools" / "verify_m4_patrol_preflight.py"


def make_cell(players, profile, comparison, seeds="0..99", **overrides):
    cell = {
        "players": players,
        "profile": profile,
        "comparison": comparison,
        "seeds": seeds,
        "layoutHash": f"layout-std-n{players}" if comparison == "standard" else "layout-v1",
        "contentVersion": "content-v1",
        "patrolConfigHash": "patrol-v1",
        "controllers": vmp.CONTROLLERS.get(players, "хост"),
    }
    cell.update(overrides)
    return cell


def make_manifest(cells, **overrides):
    manifest = {
        "schemaVersion": 1,
        "preflightVersion": "m4-patrol-preflight-v0",
        "synthetic": True,
        "manifestId": "example-preflight",
        "codeCommit": "example-code-sha",
        "knowledgeCommit": "example-base-sha",
        "buildVersion": "example-build",
        "generatorVersion": "example-generator",
        "runtime": "example-runtime",
        "os": "example-os",
        "machine": "example-machine",
        "botProfileVersion": "example-bots-v0",
        "analysisVersion": "example-analysis-v0",
        "breeds": ["example-breed-a"],
        "seedSeries": [0, 99],
        "dogsEnabled": True,
        "events": True,
        "countermeasures": True,
        "cells": cells,
    }
    manifest.update(overrides)
    return manifest


def example_a_cells():
    return [
        make_cell(n, p, c)
        for n in (1, 2, 3, 4)
        for p in ("together", "separate")
        for c in ("isolated", "standard")
    ]


def example_b_cells():
    cells = []
    for n in (1, 2, 4):
        for p in ("together", "separate"):
            for c in ("isolated", "standard"):
                if n == 2 and c == "isolated":
                    cells.append(make_cell(n, p, c, seeds="0..41,104,43..99", contentVersion="content-v2"))
                else:
                    cells.append(make_cell(n, p, c))
    return cells


def run_tool(args, stdin_text=None):
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=60,
        encoding="utf-8", errors="replace",
    )


class ExampleATests(unittest.TestCase):
    """Синтетический пример A раздела 2.1: сопоставимый набор на 1-4 игроков."""

    def setUp(self):
        self.result = vmp.verify_manifest(make_manifest(example_a_cells()))

    def test_verdict_pass(self):
        self.assertEqual(self.result["verdict"], "PASS")
        self.assertTrue(self.result["pass"])
        self.assertEqual(self.result["reasons"], [])

    def test_all_20_edges_ok(self):
        self.assertEqual(self.result["edgesTotal"], 20)
        self.assertEqual(self.result["edgesPresent"], 20)
        self.assertEqual(self.result["edgesOk"], 20)
        self.assertEqual(self.result["edgesFailed"], 0)
        self.assertEqual(self.result["edgesMissing"], 0)

    def test_no_field_or_cell_problems(self):
        self.assertEqual(self.result["fields"], [])
        self.assertEqual(self.result["cellErrors"], [])
        self.assertEqual(self.result["missingCells"], [])
        self.assertEqual(self.result["missingEdges"], [])
        self.assertEqual(self.result["failedEdges"], [])


class ExampleBTests(unittest.TestCase):
    """Синтетический пример B раздела 2.1: нет N=3, подменены сид и версия контента."""

    def setUp(self):
        self.result = vmp.verify_manifest(make_manifest(example_b_cells(), manifestId="example-preflight-b"))

    def test_verdict_fail(self):
        self.assertEqual(self.result["verdict"], "FAIL")
        self.assertFalse(self.result["pass"])

    def test_14_of_20_edges_rejected(self):
        self.assertEqual(self.result["edgesTotal"], 20)
        self.assertEqual(self.result["edgesPresent"], 8)
        self.assertEqual(self.result["edgesOk"], 6)
        self.assertEqual(self.result["edgesFailed"], 2)
        self.assertEqual(self.result["edgesMissing"], 12)

    def test_missing_n3_edges(self):
        labels = "\n".join(self.result["missingEdges"])
        for pair in ("(1,3)", "(2,3)", "(3,4)"):
            for profile in ("together", "separate"):
                for comparison in ("isolated", "standard"):
                    self.assertIn(f"{pair} {profile} {comparison}", labels)

    def test_edge_12_isolated_fails_on_content_and_seeds(self):
        failed = {f["edge"]: f["reasons"] for f in self.result["failedEdges"]}
        self.assertEqual(len(failed), 2)
        for profile in ("together", "separate"):
            reasons = "\n".join(failed[f"example-breed-a (1,2) {profile} isolated"])
            self.assertIn("contentVersion", reasons)
            self.assertIn("сид", reasons)

    def test_reasons_name_substituted_seed_and_content(self):
        text = "\n".join(self.result["reasons"])
        self.assertIn("104", text)
        self.assertIn("contentVersion", text)


class FieldCompletenessTests(unittest.TestCase):
    """Шаг 0: null, пустая строка или отсутствующий ключ — FAIL со списком полей."""

    def verify(self, manifest):
        return vmp.verify_manifest(manifest)

    def test_missing_field_fails(self):
        manifest = make_manifest(example_a_cells())
        del manifest["runtime"]
        result = self.verify(manifest)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("runtime", result["fields"])

    def test_null_field_fails(self):
        result = self.verify(make_manifest(example_a_cells(), codeCommit=None))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("codeCommit", result["fields"])

    def test_empty_string_field_fails(self):
        result = self.verify(make_manifest(example_a_cells(), machine=""))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("machine", result["fields"])

    def test_empty_collection_field_fails(self):
        result = self.verify(make_manifest(example_a_cells(), breeds=[]))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("breeds", result["fields"])

    def test_fields_listed_in_result_and_reasons(self):
        manifest = make_manifest(example_a_cells())
        manifest["os"] = "   "
        del manifest["buildVersion"]
        result = self.verify(manifest)
        self.assertEqual(sorted(result["fields"]), ["buildVersion", "os"])
        self.assertIn("buildVersion", "\n".join(result["reasons"]))

    def test_falsy_but_meaningful_values_pass(self):
        result = self.verify(make_manifest(example_a_cells(), dogsEnabled=False, schemaVersion=0))
        self.assertEqual(result["verdict"], "PASS")


class CellCompositionTests(unittest.TestCase):
    """Шаг 1: состав 16 ячеек на породу и свалка контроллеров с таблицей раздела 3."""

    def test_missing_cell_reported(self):
        cells = [c for c in example_a_cells() if not (c["players"] == 3 and c["profile"] == "together" and c["comparison"] == "isolated")]
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("example-breed-a (N=3, together, isolated)", result["missingCells"])
        self.assertEqual(result["edgesMissing"], 3)

    def test_all_cells_of_one_n_missing(self):
        cells = [c for c in example_a_cells() if c["players"] != 3]
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["edgesMissing"], 12)

    def test_unknown_profile_fails(self):
        cells = example_a_cells()
        cells[0] = make_cell(1, "alone", "isolated")
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(any("alone" in e for e in result["cellErrors"]))

    def test_unknown_comparison_fails(self):
        cells = example_a_cells()
        cells[0] = make_cell(1, "together", "solo")
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(any("solo" in e for e in result["cellErrors"]))

    def test_players_out_of_range_fails(self):
        cells = example_a_cells()
        cells[0] = make_cell(5, "together", "isolated")
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(any("players" in e for e in result["cellErrors"]))

    def test_controllers_mismatch_fails(self):
        cells = example_a_cells()
        cells[0] = make_cell(2, "together", "isolated", controllers="хост")
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(any("контроллер" in e for e in result["cellErrors"]))

    def test_duplicate_cell_fails(self):
        cells = example_a_cells()
        cells.append(make_cell(1, "together", "isolated"))
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(any("дубликат" in e for e in result["cellErrors"]))

    def test_missing_cell_fields_fail(self):
        cells = example_a_cells()
        del cells[0]["layoutHash"]
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(any("layoutHash" in e for e in result["cellErrors"]))

    def test_multi_breed_without_breed_in_cells_fails(self):
        result = vmp.verify_manifest(make_manifest(example_a_cells(), breeds=["b-a", "b-b"]))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(any("порода" in e for e in result["cellErrors"]))

    def test_multi_breed_with_breed_field_passes(self):
        cells = []
        for breed in ("b-a", "b-b"):
            for c in example_a_cells():
                cell = dict(c)
                cell["breed"] = breed
                cells.append(cell)
        result = vmp.verify_manifest(make_manifest(cells, breeds=["b-a", "b-b"]))
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["edgesTotal"], 40)
        self.assertEqual(result["edgesOk"], 40)


class SeedExpansionTests(unittest.TestCase):
    """Разворачивание диапазонов сидов (0..99 и 0..41,104,43..99) без дублей."""

    def test_expand_full_series(self):
        seeds, problems = vmp.expand_seeds("0..99", (0, 99))
        self.assertEqual(problems, [])
        self.assertEqual(seeds, list(range(100)))

    def test_expand_split_series_with_hole(self):
        seeds, problems = vmp.expand_seeds("0..41,104,43..99", (0, 99))
        self.assertEqual(len(seeds), 100)
        self.assertNotIn(42, seeds)
        self.assertIn(104, seeds)
        self.assertEqual(seeds[:42], list(range(42)))
        self.assertEqual(seeds[43:], list(range(43, 100)))
        self.assertTrue(any("104" in p and "вне серии" in p for p in problems))

    def test_outside_series_flagged(self):
        seeds, problems = vmp.expand_seeds("0..98,100", (0, 99))
        self.assertEqual(len(seeds), 100)
        self.assertTrue(any("вне серии" in p and "100" in p for p in problems))

    def test_duplicates_flagged(self):
        seeds, problems = vmp.expand_seeds("5,6,5", (0, 99))
        self.assertEqual(seeds, [5, 6, 5])
        self.assertTrue(any("повторяющиеся сиды" in p for p in problems))

    def test_garbage_rejected(self):
        seeds, problems = vmp.expand_seeds("0..9,abc", (0, 99))
        self.assertIsNone(seeds)
        self.assertTrue(any("abc" in p for p in problems))

    def test_list_of_ints_accepted(self):
        seeds, problems = vmp.expand_seeds([1, 2, 3], (0, 99))
        self.assertEqual(problems, [])
        self.assertEqual(seeds, [1, 2, 3])

    def test_seed_in_cell_outside_series_fails_manifest(self):
        cells = example_a_cells()
        cells[0] = make_cell(1, "together", "isolated", seeds="0..98,100")
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(any("100" in e for e in result["cellErrors"]))


class EdgeLockTests(unittest.TestCase):
    """Шаг 3: замки isolated-рёбер и равенство множеств сидов в обоих видах."""

    def test_isolated_layout_mismatch_fails_edge(self):
        cells = example_a_cells()
        cells[0] = make_cell(1, "together", "isolated", layoutHash="layout-other")
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["edgesFailed"], 3)
        self.assertEqual(
            sorted(e["edge"] for e in result["failedEdges"]),
            [
                "example-breed-a (1,2) together isolated",
                "example-breed-a (1,3) together isolated",
                "example-breed-a (1,4) together isolated",
            ],
        )
        self.assertIn("layoutHash", "\n".join(result["failedEdges"][0]["reasons"]))

    def test_standard_layout_mismatch_allowed(self):
        cells = example_a_cells()
        for c in cells:
            if c["comparison"] == "standard":
                c["layoutHash"] = f"layout-std-{c['players']}-{c['profile']}"
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "PASS")

    def test_seed_set_mismatch_fails_both_kinds(self):
        cells = example_a_cells()
        for c in cells:
            if c["players"] == 2:
                c["seeds"] = [s for s in range(100) if s != 7]
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["edgesFailed"], 8)
        for edge in result["failedEdges"]:
            self.assertRegex(edge["edge"], r"\((1,2)|(2,3)\)")
            self.assertIn("сид", "\n".join(edge["reasons"]))

    def test_cell_level_runtime_override_breaks_isolated_lock(self):
        cells = example_a_cells()
        cells[0] = make_cell(1, "together", "isolated", runtime="other-runtime")
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["edgesFailed"], 3)
        self.assertIn("runtime", "\n".join(result["failedEdges"][0]["reasons"]))

    def test_patrol_config_mismatch_fails_isolated_edge(self):
        cells = example_a_cells()
        cells[0] = make_cell(1, "together", "isolated", patrolConfigHash="patrol-v2")
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["edgesFailed"], 3)
        self.assertIn("patrolConfigHash", "\n".join(result["failedEdges"][0]["reasons"]))


class VerdictTests(unittest.TestCase):
    """Шаг 4: PASS/FAIL, «сравнение невозможно», не-объект на входе."""

    def test_zero_present_edges_is_comparison_impossible(self):
        cells = [c for c in example_a_cells() if c["players"] == 1]
        result = vmp.verify_manifest(make_manifest(cells))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["edgesPresent"], 0)
        self.assertTrue(any("сравнение невозможно" in r for r in result["reasons"]))

    def test_non_object_input_fails(self):
        result = vmp.verify_manifest([1, 2, 3])
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(result["reasons"])

    def test_pass_requires_clean_steps(self):
        result = vmp.verify_manifest(make_manifest(example_a_cells()))
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["verdict"], "PASS")


class CliTests(unittest.TestCase):
    """CLI: --help, JSON-вывод, коды возврата 0/1/2, чтение из файла и stdin."""

    def test_help(self):
        proc = run_tool(["--help"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("usage", proc.stdout)
        self.assertIn("verify_m4_patrol_preflight", proc.stdout)

    def test_file_manifest_pass_exit_zero(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "manifest-a.json"
            path.write_text(json.dumps(make_manifest(example_a_cells()), ensure_ascii=False), encoding="utf-8")
            proc = run_tool([str(path)])
            self.assertEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["verdict"], "PASS")
            self.assertEqual(payload["edgesOk"], 20)

    def test_file_manifest_fail_exit_one(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "manifest-b.json"
            path.write_text(json.dumps(make_manifest(example_b_cells()), ensure_ascii=False), encoding="utf-8")
            proc = run_tool([str(path)])
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["verdict"], "FAIL")
            self.assertEqual(payload["edgesFailed"] + payload["edgesMissing"], 14)

    def test_stdin_manifest(self):
        proc = run_tool(["-"], stdin_text=json.dumps(make_manifest(example_a_cells())))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "PASS")

    def test_broken_json_exit_two(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "broken.json"
            path.write_text("{not json", encoding="utf-8")
            proc = run_tool([str(path)])
            self.assertEqual(proc.returncode, 2)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["verdict"], "ERROR")

    def test_missing_file_exit_two(self):
        proc = run_tool([str(ROOT / "no-such-manifest.json")])
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "ERROR")


if __name__ == "__main__":
    unittest.main()
