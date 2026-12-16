#!/usr/bin/env python3
"""Независимый пересчёт гейта покрытия маршрутов M4 из сводного отчёта.

Источник порогов: pig-game-base/testing/m4-route-coverage.md (issue 1211,
M4-TOOLS-ROUTE-COVERAGE). Скрипт читает JSON-отчёт прогона (формат — раздел 6
плана), пересчитывает чеклист раздела 7 по своим правилам и возвращает
ненулевой код выхода при любом нарушении:

- M1/чек 1-2: у каждой из 3 пород в каждом из 4 контекстов (соло, P2-P4)
  >= 2 независимых обязательных маршрутов, и у лучшей пары нет общих узких
  мест (chokeOverlap = 0); неполная матрица и пустые наборы — провал;
- M3/чек 4: доля отказов кандидатов L1 <= 20% (rejected / candidates);
- M6/чек 8: каждый именованный обязательный маршрут используется ботами
  >= 5% прогонов, поле share сходится с usedRuns / runs.

`crowd` и `electric_fence` в обязательные маршруты не входят (раздел 2.3
плана: `У` для всех пород, пока нет `crowd_guarantee`). Округление не
допускается: 199/200 покрытия — провал.

Только стандартная библиотека Python 3.9+; без __pycache__ в tools/
(tests/test_no_bytecode.py).

Выход: 0 — все проверки пройдены (PASS), 1 — гейт провален (FAIL),
2 — ошибка входа (файл не читается, JSON не разбирается).
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import json
from pathlib import Path
from typing import Any, Optional

REPORT_KIND = "m4-route-coverage"
SCHEMA_VERSION = 1

# Породы и контексты M4 (раздел 3 плана): 3 играбельные породы, соло + кооп P2-P4.
M4_BREEDS = ("breed.large_white", "breed.mangalitsa", "breed.pot_bellied")
M4_CONTEXTS = ("solo", "coop2", "coop3", "coop4")

# Условные рёбра не бывают обязательными без crowd_guarantee / выключенного
# условия (ADR-004, раздел 2.1 плана), поэтому в гарантию >= 2 они не идут.
NON_MANDATORY_KINDS = frozenset({"crowd", "electric_fence"})

MIN_INDEPENDENT_ROUTES = 2
MIN_ROUTE_SHARE = 0.05
MAX_L1_REJECTION_SHARE = 0.20
SHARE_EPSILON = 1e-9

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_INPUT_ERROR = 2


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _int_field(container: dict, key: str, where: str, failed: list) -> Optional[int]:
    value = container.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        failed.append(f"{where}: поле {key!r} должно быть целым числом >= 0, получено {value!r}")
        return None
    return value


def _route_is_mandatory(route: dict) -> bool:
    kind = route.get("kind")
    if kind in NON_MANDATORY_KINDS:
        return False
    # Явная пометка отчёта может сделать условное ребро обязательным,
    # например crowd при фактической гарантии crowd_guarantee.
    return bool(route.get("mandatory", True))


def _independent_mandatory_routes(cell: dict) -> list:
    """Обязательные маршруты клетки, способные образовать пару без общих узких мест."""
    picked = []
    for route in cell.get("routes", []):
        if not isinstance(route, dict) or not _route_is_mandatory(route):
            continue
        if route.get("valid", 0) <= 0:
            continue
        if route.get("chokeOverlap", 0) != 0:
            continue
        picked.append(route)
    return picked


def _check_matrix(report: dict, breeds: tuple, contexts: tuple, failed: list, summary: dict) -> None:
    cells = report.get("coverage")
    if not isinstance(cells, list) or not cells:
        failed.append("M1: coverage пуст — пустой набор считается провалом, а не «не выполнялось»")
        return

    by_key: dict = {}
    for idx, cell in enumerate(cells):
        if not isinstance(cell, dict):
            failed.append(f"M1: coverage[{idx}] не объект")
            continue
        breed, context = cell.get("breed"), cell.get("context")
        if not breed or not context:
            failed.append(f"M1: coverage[{idx}] без breed/context")
            continue
        if (breed, context) in by_key:
            failed.append(f"M1: дубликат пары {breed} × {context} в coverage")
        by_key[(breed, context)] = cell

    for breed in breeds:
        for context in contexts:
            if (breed, context) not in by_key:
                failed.append(f"M1: неполная матрица — нет пары {breed} × {context}")

    summary["cells"] = len(by_key)
    route_ids: set = set()
    for (breed, context), cell in sorted(by_key.items()):
        where = f"M1 {breed} × {context}"
        layouts = _int_field(cell, "layouts", where, failed)
        independent = _int_field(cell, "layoutsWithTwoIndependent", where, failed)
        routes = cell.get("routes")
        if not isinstance(routes, list) or not routes:
            failed.append(f"{where}: нет маршрутов — пустой набор считается провалом")
            continue
        if layouts is None or independent is None:
            continue
        if layouts <= 0:
            failed.append(f"{where}: layouts = {layouts}, пустая выдача считается провалом")
            continue
        # Округление не допускается: 199/200 — провал.
        if independent < layouts:
            failed.append(
                f"{where}: покрытие независимыми маршрутами {independent}/{layouts} < 100% "
                f"(округление не допускается)")
        pair = _independent_mandatory_routes(cell)
        if len(pair) < MIN_INDEPENDENT_ROUTES:
            overlap = [
                r.get("routeId", "?") for r in routes
                if isinstance(r, dict) and _route_is_mandatory(r) and r.get("chokeOverlap", 0) != 0
            ]
            detail = f"; узкие места пересекаются у: {', '.join(overlap)}" if overlap else ""
            failed.append(
                f"{where}: меньше {MIN_INDEPENDENT_ROUTES} независимых обязательных маршрутов "
                f"(найдено {len(pair)}){detail}")
        route_ids.update(
            r.get("routeId") for r in routes
            if isinstance(r, dict) and _route_is_mandatory(r) and r.get("routeId"))
    summary["routes"] = len(route_ids)
    summary["routeIds"] = sorted(route_ids)


def _check_l1_rejections(report: dict, failed: list, summary: dict,
                         max_l1_rejection: float) -> None:
    """M3: отказы кандидатов L1 <= 20% (чек 4 чеклиста)."""
    l1 = report.get("l1")
    if not isinstance(l1, dict):
        failed.append("M3: нет блока l1 с отказами кандидатов L1 — пустой набор считается провалом")
        return
    candidates = _int_field(l1, "candidates", "M3 l1", failed)
    rejected = _int_field(l1, "rejected", "M3 l1", failed)
    if candidates is None or rejected is None:
        return
    if candidates <= 0:
        failed.append("M3: candidates = 0, пустой набор считается провалом")
        return
    if rejected > candidates:
        failed.append(f"M3: rejected ({rejected}) больше candidates ({candidates})")
        return
    share = rejected / candidates
    summary["l1RejectionShare"] = round(share, 6)
    if share > max_l1_rejection:
        failed.append(
            f"M3: доля отказов L1 {share:.2%} > {max_l1_rejection:.0%} ({rejected}/{candidates})")


def _check_route_usage(report: dict, route_ids: tuple, failed: list, summary: dict,
                       min_share: float) -> None:
    """M6: каждый именованный маршрут используется ботами >= 5% (чек 8)."""
    usage_list = report.get("routeUsage")
    if not isinstance(usage_list, list) or not usage_list:
        failed.append("M6: routeUsage пуст — пустой набор считается провалом")
        return
    usage: dict = {}
    for idx, entry in enumerate(usage_list):
        if not isinstance(entry, dict) or not entry.get("routeId"):
            failed.append(f"M6: routeUsage[{idx}] без routeId")
            continue
        if entry["routeId"] in usage:
            failed.append(f"M6: дубликат routeUsage для {entry['routeId']}")
        usage[entry["routeId"]] = entry

    shares = {}
    for route_id in route_ids:
        entry = usage.get(route_id)
        if entry is None:
            failed.append(f"M6: для маршрута {route_id} нет записи в routeUsage")
            continue
        where = f"M6 {route_id}"
        runs = _int_field(entry, "runs", where, failed)
        used = _int_field(entry, "usedRuns", where, failed)
        share = entry.get("share")
        if runs is None or used is None:
            continue
        if runs <= 0:
            failed.append(f"{where}: runs = {runs}, пустой набор считается провалом")
            continue
        if used > runs:
            failed.append(f"{where}: usedRuns ({used}) больше runs ({runs})")
            continue
        recomputed = used / runs
        if not _is_number(share) or abs(share - recomputed) > SHARE_EPSILON:
            failed.append(
                f"{where}: share {share!r} не сходится с usedRuns/runs = {recomputed:.6f}")
            continue
        shares[route_id] = share
        if share < min_share:
            failed.append(
                f"{where}: маршрут используется в {share:.2%} прогонов < {min_share:.0%}")
    summary["usageShares"] = {k: round(v, 6) for k, v in sorted(shares.items())}


def verify(report: Any, *, breeds: tuple = M4_BREEDS, contexts: tuple = M4_CONTEXTS,
           min_share: float = MIN_ROUTE_SHARE,
           max_l1_rejection: float = MAX_L1_REJECTION_SHARE) -> tuple:
    """Пересчитать гейт из отчёта. Возвращает (passed, failedChecks, summary)."""
    failed: list = []
    summary: dict = {"verdict": "FAIL"}

    if not isinstance(report, dict):
        failed.append("отчёт должен быть JSON-объектом")
        return False, failed, summary

    if report.get("reportKind") != REPORT_KIND:
        failed.append(
            f"reportKind = {report.get('reportKind')!r}, ожидается {REPORT_KIND!r}")
    if report.get("schemaVersion") != SCHEMA_VERSION:
        failed.append(
            f"schemaVersion = {report.get('schemaVersion')!r}, поддерживается {SCHEMA_VERSION}")
    verdict = report.get("verdict")
    if verdict not in ("PASS", "FAIL"):
        failed.append(f"verdict = {verdict!r}, ожидается PASS или FAIL")
    elif verdict == "FAIL":
        failed.append("отчёт сам помечен вердиктом FAIL — частичный результат не компенсируется")

    _check_matrix(report, breeds, contexts, failed, summary)
    _check_l1_rejections(report, failed, summary, max_l1_rejection)
    _check_route_usage(report, tuple(summary.get("routeIds", ())), failed, summary, min_share)

    passed = not failed
    summary["verdict"] = "PASS" if passed else "FAIL"
    return passed, failed, summary


def load_report(path: str):
    if path == "-":
        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Валидатор покрытия маршрутов M4: независимость узких мест, "
                    "отказы L1 <= 20%, использование маршрутов >= 5%.")
    parser.add_argument("report", help="путь к сводному JSON-отчёту прогона, '-' — stdin")
    parser.add_argument("--breeds", default=",".join(M4_BREEDS),
                        help="породы через запятую (по умолчанию 3 породы M4)")
    parser.add_argument("--contexts", default=",".join(M4_CONTEXTS),
                        help="контексты через запятую (по умолчанию соло + P2-P4)")
    parser.add_argument("--min-share", type=float, default=MIN_ROUTE_SHARE,
                        help=f"минимальная доля использования маршрута (по умолчанию {MIN_ROUTE_SHARE})")
    parser.add_argument("--max-l1-rejection", type=float, default=MAX_L1_REJECTION_SHARE,
                        help=f"максимальная доля отказов L1 (по умолчанию {MAX_L1_REJECTION_SHARE})")
    parser.add_argument("--json", action="store_true",
                        help="печатать машинный JSON-вердикт вместо текста")
    args = parser.parse_args(argv)

    try:
        report = load_report(args.report)
    except FileNotFoundError:
        print(f"ERROR: отчёт не найден: {args.report}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except json.JSONDecodeError as exc:
        print(f"ERROR: отчёт не разбирается как JSON: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    passed, failed, summary = verify(
        report,
        breeds=tuple(b.strip() for b in args.breeds.split(",") if b.strip()),
        contexts=tuple(c.strip() for c in args.contexts.split(",") if c.strip()),
        min_share=args.min_share,
        max_l1_rejection=args.max_l1_rejection,
    )
    summary["failedChecks"] = failed

    if args.json:
        print(json.dumps({"passed": passed, **summary}, ensure_ascii=False, indent=2))
    else:
        for check in failed:
            print(f"FAIL {check}")
        print(f"Вердикт: {'PASS' if passed else 'FAIL'} "
              f"(ячеек матрицы: {summary.get('cells', 0)}, "
              f"маршрутов: {summary.get('routes', 0)})")
    return EXIT_PASS if passed else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
