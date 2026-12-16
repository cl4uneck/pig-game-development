#!/usr/bin/env python3
"""Предпроверка манифеста масштабирования патрулей M4 (раздел 2.1 методики).

Реализует синтетический контракт раздела 2.1 testing/m4-patrol-scaling-measurement.md:
  шаг 0 — полнота обязательных полей раздела 2 (null, пустая строка или
          отсутствующий ключ дают FAIL с перечнем полей);
  шаг 1 — состав 16 ячеек на породу (N in {1,2,3,4} x together/separate x
          isolated/standard), свалка контроллеров с таблицей раздела 3 и
          разворачивание диапазонов сидов ("0..41,104,43..99") без дублей
          и вне серии;
  шаг 2 — 20 обязательных парных рёбер на породу: 5 пар N — {(1,2),(1,3),
          (1,4),(2,3),(3,4)} — x 2 профиля x 2 вида сравнения;
  шаг 3 — замки isolated-рёбер (layoutHash, contentVersion, patrolConfigHash,
          runtime, dogsEnabled, флаги событий и контрмер) и равенство множеств
          сидов в рёбрах обоих видов; в standard равенство раскладок не требуется;
  шаг 4 — вердикт PASS/FAIL; ноль присутствующих рёбер — «сравнение невозможно».

Валидатор не проводит измерений, не утверждает новых коэффициентов патрулей
(θ и k(N) раздела 5 не затрагиваются) и не меняет статус методики «измерения
не проведены». PASS означает только полноту и попарную сопоставимость
запланированных входов.

Вход: JSON-манифест (файл, '-' или stdin). Выход: JSON на stdout.
Код возврата: 0 — PASS, 1 — FAIL, 2 — ошибка входа (не читается/не парсится).
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import re
from pathlib import Path

TOOL_NAME = "verify_m4_patrol_preflight"

# Обязательные поля манифеста (раздел 2 методики). Набор закреплён
# синтетическим примером манифеста в разделе 2.1; поле cells — вход шага 1.
REQUIRED_MANIFEST_FIELDS = (
    "schemaVersion", "preflightVersion", "synthetic", "manifestId",
    "codeCommit", "knowledgeCommit", "buildVersion", "generatorVersion",
    "runtime", "os", "machine", "botProfileVersion", "analysisVersion",
    "breeds", "seedSeries", "dogsEnabled", "events", "countermeasures", "cells",
)

PLAYER_COUNTS = (1, 2, 3, 4)
PROFILES = ("together", "separate")
COMPARISONS = ("isolated", "standard")
# Таблица раздела 3 методики: ожидаемый состав контроллеров по N.
CONTROLLERS = {
    1: "хост",
    2: "хост + 1 гость",
    3: "хост + 2 гостя",
    4: "хост + 3 гостя",
}
CELL_REQUIRED_FIELDS = (
    "players", "profile", "comparison", "seeds",
    "layoutHash", "contentVersion", "patrolConfigHash", "controllers",
)
# Обязательные пары N рёбер: {пары с N=1} ∪ {соседние}; (1,2) входит один раз.
EDGE_N_PAIRS = ((1, 2), (1, 3), (1, 4), (2, 3), (3, 4))
# Замки isolated-ребра (раздел 2.1, шаг 3).
ISOLATED_LOCK_FIELDS = (
    "layoutHash", "contentVersion", "patrolConfigHash",
    "runtime", "dogsEnabled", "events", "countermeasures",
)

SEED_RANGE_RE = re.compile(r"^\s*(\d+)\s*\.\.\s*(\d+)\s*$")


def is_empty(value) -> bool:
    """null, пустая или пробельная строка и пустая коллекция считаются пустыми."""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (list, dict, tuple)):
        return len(value) == 0
    return False


def check_fields(manifest: dict) -> list[str]:
    """Шаг 0: отсутствующие, null или пустые обязательные поля раздела 2."""
    return [f for f in REQUIRED_MANIFEST_FIELDS if f not in manifest or is_empty(manifest[f])]


def expand_seeds(spec, series: tuple[int, int]):
    """Разворачивает '0..41,104,43..99' или список int в список сидов серии.

    Возвращает (seeds, problems); seeds равен None, только если запись не
    разбирается вовсе. Нарушения серии и дубли — проблемы (problems), а не
    разворачивание: ячейка остаётся на месте, чтобы её ребра сравнивались
    по множествам сидов (пересчёт примера B раздела 2.1).
    """
    lo, hi = series
    seeds: list[int] = []
    if isinstance(spec, str):
        for part in spec.split(","):
            m = SEED_RANGE_RE.match(part)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                if b < a:
                    return None, [f"диапазон сидов с неверными границами: {part.strip()!r}"]
                seeds.extend(range(a, b + 1))
                continue
            try:
                seeds.append(int(part))
            except ValueError:
                return None, [f"не разобрать элемент списка сидов: {part.strip()!r}"]
    elif isinstance(spec, list) and all(isinstance(s, int) and not isinstance(s, bool) for s in spec):
        seeds = list(spec)
    else:
        return None, [f"сиды заданы не строкой диапазонов и не списком целых: {spec!r}"]
    if not seeds:
        return None, ["пустой список сидов"]
    problems: list[str] = []
    seen: set[int] = set()
    dups = sorted({s for s in seeds if s in seen or seen.add(s)})
    if dups:
        problems.append("повторяющиеся сиды: " + ", ".join(str(s) for s in dups))
    outside = sorted({s for s in seeds if not lo <= s <= hi})
    if outside:
        problems.append(f"сиды вне серии {lo}..{hi}: " + ", ".join(str(s) for s in outside))
    return seeds, problems


def parse_seed_series(manifest: dict):
    """seedSeries как пара [min, max] целых; иначе (None, причина)."""
    series = manifest.get("seedSeries")
    if (isinstance(series, list) and len(series) == 2
            and all(isinstance(x, int) and not isinstance(x, bool) for x in series)
            and series[0] <= series[1]):
        return (series[0], series[1]), None
    return None, "seedSeries должен быть парой [min, max] целых чисел, min <= max"


def check_cells(manifest: dict):
    """Шаг 1: состав ячеек, контроллеры и списки сидов.

    Возвращает (cells_by_key, errors, missing_cells); ключ ячейки —
    (порода, N, профиль, вид сравнения).
    """
    errors: list[str] = []
    missing_cells: list[str] = []
    cells_by_key: dict[tuple, dict] = {}

    breeds = manifest.get("breeds") if isinstance(manifest.get("breeds"), list) else []
    series, series_err = parse_seed_series(manifest)
    if series_err:
        errors.append(series_err)

    cells = manifest.get("cells")
    if not isinstance(cells, list):
        errors.append("cells должен быть списком ячеек")
        return cells_by_key, errors, missing_cells

    for idx, cell in enumerate(cells):
        where = f"ячейка #{idx}"
        if not isinstance(cell, dict):
            errors.append(f"{where}: не объект")
            continue
        absent = [f for f in CELL_REQUIRED_FIELDS if f not in cell or is_empty(cell[f])]
        if absent:
            errors.append(f"{where}: отсутствуют или пусты поля: {', '.join(absent)}")
            continue
        players = cell["players"]
        profile = cell["profile"]
        comparison = cell["comparison"]
        breed = cell.get("breed")
        if breed is None and len(breeds) == 1:
            breed = breeds[0]
        if breed is None:
            errors.append(f"{where}: не указана порода (breed), а в манифесте {len(breeds)} пород")
            continue
        if breed not in breeds:
            errors.append(f"{where}: порода {breed!r} не входит в breeds манифеста")
            continue
        if players not in PLAYER_COUNTS:
            errors.append(f"{where}: players={players!r} вне {{1, 2, 3, 4}}")
            continue
        if profile not in PROFILES:
            errors.append(f"{where}: профиль {profile!r} вне {list(PROFILES)}")
            continue
        if comparison not in COMPARISONS:
            errors.append(f"{where}: вид сравнения {comparison!r} вне {list(COMPARISONS)}")
            continue
        expected = CONTROLLERS[players]
        actual = " ".join(str(cell["controllers"]).split()).lower()
        if actual != expected:
            errors.append(
                f"{where}: состав контроллеров {cell['controllers']!r} не соответствует "
                f"таблице раздела 3 для N={players} (ожидалось {expected!r})"
            )
            continue
        if series is None:
            continue
        seeds, problems = expand_seeds(cell["seeds"], series)
        if seeds is None:
            errors.append(f"{where} ({breed}, N={players}, {profile}, {comparison}): {problems[0]}")
            continue
        for problem in problems:
            errors.append(f"{where} ({breed}, N={players}, {profile}, {comparison}): {problem}")
        key = (breed, players, profile, comparison)
        if key in cells_by_key:
            errors.append(f"{where}: дубликат ячейки ({breed}, N={players}, {profile}, {comparison})")
            continue
        cells_by_key[key] = {"seeds": seeds, "cell": cell}

    if breeds:
        for breed in breeds:
            for players in PLAYER_COUNTS:
                for profile in PROFILES:
                    for comparison in COMPARISONS:
                        if (breed, players, profile, comparison) not in cells_by_key:
                            missing_cells.append(f"{breed} (N={players}, {profile}, {comparison})")
    return cells_by_key, errors, missing_cells


def lock_value(cell: dict, manifest: dict, field: str):
    """Значение замка: переопределение на ячейке или поле манифеста."""
    if field in cell and not is_empty(cell[field]):
        return cell[field]
    return manifest.get(field)


def check_edges(cells_by_key: dict, manifest: dict):
    """Шаги 2-3: присутствие 20 рёбер на породу, замки и множества сидов.

    Возвращает (missing_labels, failed_edges, present_count, ok_count).
    """
    missing: list[str] = []
    failed: list[dict] = []
    present = 0
    ok = 0
    breeds = manifest.get("breeds")
    if not isinstance(breeds, list) or not breeds:
        breeds = sorted({key[0] for key in cells_by_key})
    for breed in breeds:
        for players_a, players_b in EDGE_N_PAIRS:
            for profile in PROFILES:
                for comparison in COMPARISONS:
                    label = f"{breed} ({players_a},{players_b}) {profile} {comparison}"
                    cell_a = cells_by_key.get((breed, players_a, profile, comparison))
                    cell_b = cells_by_key.get((breed, players_b, profile, comparison))
                    if cell_a is None or cell_b is None:
                        missing.append(label)
                        continue
                    present += 1
                    reasons: list[str] = []
                    if comparison == "isolated":
                        for field in ISOLATED_LOCK_FIELDS:
                            value_a = lock_value(cell_a["cell"], manifest, field)
                            value_b = lock_value(cell_b["cell"], manifest, field)
                            if value_a != value_b:
                                reasons.append(f"{field}: {value_a!r} != {value_b!r}")
                    seeds_a, seeds_b = set(cell_a["seeds"]), set(cell_b["seeds"])
                    if seeds_a != seeds_b:
                        detail = "множества сидов не равны"
                        only_a = sorted(seeds_a - seeds_b)
                        only_b = sorted(seeds_b - seeds_a)
                        if only_a:
                            detail += f"; только в N={players_a}: {only_a}"
                        if only_b:
                            detail += f"; только в N={players_b}: {only_b}"
                        reasons.append(detail)
                    if reasons:
                        failed.append({"edge": label, "reasons": reasons})
                    else:
                        ok += 1
    return missing, failed, present, ok


def verify_manifest(manifest):
    """Полная предпроверка раздела 2.1; возвращает JSON-совместимый результат."""
    if not isinstance(manifest, dict):
        return {
            "tool": TOOL_NAME, "preflightVersion": None, "manifestId": None,
            "verdict": "FAIL", "pass": False,
            "edgesTotal": 0, "edgesPresent": 0, "edgesOk": 0,
            "edgesFailed": 0, "edgesMissing": 0,
            "fields": [], "cellErrors": [], "missingCells": [],
            "missingEdges": [], "failedEdges": [],
            "reasons": ["вход должен быть JSON-объектом (манифестом раздела 2)"],
        }

    fields = check_fields(manifest)
    cells_by_key, cell_errors, missing_cells = check_cells(manifest)
    missing_edges, failed_edges, present, ok = check_edges(cells_by_key, manifest)

    breeds = manifest.get("breeds")
    total = 20 * len(breeds) if isinstance(breeds, list) and breeds else 20 * len({k[0] for k in cells_by_key})

    reasons: list[str] = []
    if fields:
        reasons.append("шаг 0: отсутствуют или пусты обязательные поля раздела 2: " + ", ".join(fields))
    if missing_cells:
        reasons.append(
            f"шаг 1: не хватает ячеек ({len(missing_cells)}): " + "; ".join(missing_cells)
        )
    reasons.extend(f"шаг 1: {e}" for e in cell_errors)
    if missing_edges:
        reasons.append(
            f"шаг 2: отсутствуют обязательные рёбра ({len(missing_edges)}): " + "; ".join(missing_edges)
        )
    for edge in failed_edges:
        reasons.append(f"шаг 3: ребро {edge['edge']} отказало: " + "; ".join(edge["reasons"]))
    if present == 0 and total > 0:
        reasons.append("шаг 4: сравнение невозможно: ни одного присутствующего ребра")

    verdict = "PASS" if not reasons else "FAIL"
    return {
        "tool": TOOL_NAME,
        "preflightVersion": manifest.get("preflightVersion"),
        "manifestId": manifest.get("manifestId"),
        "verdict": verdict,
        "pass": verdict == "PASS",
        "edgesTotal": total,
        "edgesPresent": present,
        "edgesOk": ok,
        "edgesFailed": len(failed_edges),
        "edgesMissing": len(missing_edges),
        "fields": fields,
        "cellErrors": cell_errors,
        "missingCells": missing_cells,
        "missingEdges": missing_edges,
        "failedEdges": failed_edges,
        "reasons": reasons,
    }


def error_result(reason: str) -> dict:
    return {
        "tool": TOOL_NAME, "preflightVersion": None, "manifestId": None,
        "verdict": "ERROR", "pass": False,
        "edgesTotal": 0, "edgesPresent": 0, "edgesOk": 0,
        "edgesFailed": 0, "edgesMissing": 0,
        "fields": [], "cellErrors": [], "missingCells": [],
        "missingEdges": [], "failedEdges": [],
        "reasons": [reason],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="verify_m4_patrol_preflight.py",
        description=(
            "Предпроверка манифеста масштабирования патрулей M4 (раздел 2.1 методики): "
            "полнота полей раздела 2, 16 ячеек на породу, 20 парных рёбер, "
            "замки isolated-рёбер и равенство множеств сидов."
        ),
    )
    parser.add_argument(
        "manifest", nargs="?", default="-",
        help="путь к JSON-манифесту или '-' для stdin (по умолчанию stdin)",
    )
    parser.add_argument("--indent", type=int, default=2, help="отступ JSON-вывода (по умолчанию 2)")
    args = parser.parse_args(argv)

    try:
        if args.manifest == "-":
            text = sys.stdin.read()
        else:
            text = Path(args.manifest).read_text(encoding="utf-8")
    except OSError as exc:
        print(json.dumps(error_result(f"не прочитать манифест: {exc}"), ensure_ascii=False, indent=args.indent))
        return 2

    try:
        manifest = json.loads(text)
    except json.JSONDecodeError as exc:
        print(json.dumps(error_result(f"манифест не является корректным JSON: {exc}"), ensure_ascii=False, indent=args.indent))
        return 2

    result = verify_manifest(manifest)
    print(json.dumps(result, ensure_ascii=False, indent=args.indent))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
