#!/usr/bin/env python3
"""Валидатор машиночитаемой шапки отчёта прогона 5 000 сидов M4 (M4-SEED-REPORT).

Проверяет JSON-шапку по контракту
pig-game-base/testing/m4-seed-run-report-template.md, раздел 3:
версия схемы, полные SHA обоих репозиториев, чистое дерево, версии раннера
и симулятора, SHA-256 конфигурации, набор сидов без подмен, сходимость
распределений в 5 000. Вердикт PASS дополнительно требует полный и
сходящийся results и непустые ссылки на сырые артефакты.

Использование:
    python3 tools/verify_m4_seed_report.py <отчёт.json>
Код возврата: 0 — шапка валидна, 1 — найдены ошибки, 2 — отчёт не прочитан.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import json
import re
from pathlib import Path

REPORT_SCHEMA_VERSION = 1
SEED_COUNT = 5000
SHA1_RE = re.compile(r"[0-9a-fA-F]{40}")
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
PLAYER_KEYS = ("1", "2", "3", "4")  # M4 играется при 1–4 игроках (шаблон, раздел 5)
BREED_ROWS = 3  # M4 играется тремя породами (шаблон, раздел 5)


def _is_int(value: object) -> bool:
    # bool — подкласс int, в отчёте он счётчиком не является.
    return isinstance(value, int) and not isinstance(value, bool)


def _check_repo(repro: dict, key: str, errors: list[str]) -> None:
    repo = repro.get(key)
    if not isinstance(repo, dict):
        errors.append(f"reproducibility.{key}: отсутствует или не объект")
        return
    sha = repo.get("commitSha")
    if not isinstance(sha, str) or not SHA1_RE.fullmatch(sha):
        errors.append(
            f"reproducibility.{key}.commitSha: ожидается полный 40-символьный hex SHA, получено {sha!r}")
    if repo.get("treeDirty") is not False:
        errors.append(
            f"reproducibility.{key}.treeDirty: доказательство с грязной копии не принимается, получено {repo.get('treeDirty')!r}")
    for field in ("name", "branch"):
        value = repo.get(field)
        if not isinstance(value, str) or not value:
            errors.append(f"reproducibility.{key}.{field}: должно быть непустой строкой")


def _check_distribution(distribution: object, errors: list[str]) -> None:
    if not isinstance(distribution, dict):
        errors.append("distribution: отсутствует или не объект")
        return
    by_players = distribution.get("byPlayers")
    if not isinstance(by_players, dict):
        errors.append("distribution.byPlayers: отсутствует или не объект")
    else:
        if sorted(by_players) != sorted(PLAYER_KEYS):
            errors.append(
                f"distribution.byPlayers: нужны строки на игроков {', '.join(PLAYER_KEYS)}, получены {sorted(by_players)}")
        elif not all(_is_int(v) and v > 0 for v in by_players.values()):
            errors.append("distribution.byPlayers: счётчики должны быть положительными целыми")
        elif sum(by_players.values()) != SEED_COUNT:
            errors.append(
                f"distribution.byPlayers: сумма {sum(by_players.values())} не сходится в {SEED_COUNT}")
    by_breed = distribution.get("byBreed")
    if not isinstance(by_breed, dict):
        errors.append("distribution.byBreed: отсутствует или не объект")
    else:
        if len(by_breed) != BREED_ROWS:
            errors.append(
                f"distribution.byBreed: нужны строки на все {BREED_ROWS} породы, получено {len(by_breed)}")
        elif not all(
            isinstance(k, str) and k and _is_int(v) and v > 0 for k, v in by_breed.items()
        ):
            errors.append("distribution.byBreed: счётчики должны быть положительными целыми с непустыми породами")
        elif sum(by_breed.values()) != SEED_COUNT:
            errors.append(
                f"distribution.byBreed: сумма {sum(by_breed.values())} не сходится в {SEED_COUNT}")


def _check_seeds(seeds: object, errors: list[str]) -> None:
    if not isinstance(seeds, dict):
        errors.append("seeds: отсутствует или не объект")
        return
    if seeds.get("count") != SEED_COUNT or not _is_int(seeds.get("count")):
        errors.append(f"seeds.count: ожидается {SEED_COUNT}, получено {seeds.get('count')!r}")
    replaced = seeds.get("replaced")
    if replaced != []:
        errors.append("seeds.replaced: подмены сидов запрещены, список должен быть пуст")
    spec_type = seeds.get("specType")
    if spec_type == "range":
        rng = seeds.get("range")
        if not isinstance(rng, dict) or not _is_int(rng.get("start")) or not _is_int(rng.get("end")):
            errors.append("seeds.range: ожидаются целые start и end")
        elif rng["end"] - rng["start"] + 1 != SEED_COUNT:
            errors.append(
                f"seeds.range: диапазон {rng['start']}..{rng['end']} покрывает не {SEED_COUNT} сидов")
    elif spec_type == "list":
        if not isinstance(seeds.get("listFile"), str) or not seeds.get("listFile"):
            errors.append("seeds.listFile: для явного списка нужен путь к файлу")
        list_sha = seeds.get("listSha256")
        if not isinstance(list_sha, str) or not SHA256_RE.fullmatch(list_sha):
            errors.append("seeds.listSha256: для явного списка нужен SHA-256 файла (64 hex)")
    else:
        errors.append("seeds.specType: ожидается 'range' или 'list'")


def _check_pass_verdict(report: dict, errors: list[str]) -> None:
    results = report.get("results")
    if not isinstance(results, dict):
        errors.append("results: отсутствует или не объект")
        return
    total, passed = results.get("total"), results.get("passed")
    if total != SEED_COUNT or not _is_int(total):
        errors.append(f"results.total: PASS возможен только при total == {SEED_COUNT}, получено {total!r}")
        return
    if not _is_int(passed) or not _is_int(results.get("failed")):
        errors.append("results.passed/failed: ожидаются целые числа")
        return
    if passed + results["failed"] != total:
        errors.append(
            f"results: passed ({passed}) + failed ({results['failed']}) != total ({total})")
    if passed == 0:
        errors.append("results.passed: PASS при нуле пройденных сидов невозможен")
    if results.get("anomalous") != 0:
        errors.append("results.anomalous: PASS требует 0 аномальных сидов")
    artifacts = report.get("artifacts")
    if not isinstance(artifacts, dict):
        errors.append("artifacts: PASS требует ссылки на сырые артефакты")
        return
    for field in ("perSeedReportsDir", "summaryCsv", "runnerLog"):
        value = artifacts.get(field)
        if not isinstance(value, str) or not value:
            errors.append(f"artifacts.{field}: PASS требует непустую ссылку на артефакт")
    verdict = report.get("verdict")
    recount = verdict.get("recountBy") if isinstance(verdict, dict) else None
    if not isinstance(recount, str) or not recount:
        errors.append("verdict.recountBy: PASS требует записи о независимом пересчёте сводных чисел")


def verify_report(report: object) -> list[str]:
    """Возвращает список ошибок шапки отчёта; пустой список — шапка валидна."""
    errors: list[str] = []
    if not isinstance(report, dict):
        return ["отчёт: ожидается JSON-объект"]
    if report.get("reportSchemaVersion") != REPORT_SCHEMA_VERSION or not _is_int(report.get("reportSchemaVersion")):
        errors.append(f"reportSchemaVersion: ожидается {REPORT_SCHEMA_VERSION}, получено {report.get('reportSchemaVersion')!r}")

    repro = report.get("reproducibility")
    if not isinstance(repro, dict):
        errors.append("reproducibility: отсутствует или не объект")
    else:
        _check_repo(repro, "repoBase", errors)
        _check_repo(repro, "repoDevelopment", errors)
        runner = repro.get("runnerVersion")
        if not isinstance(runner, str) or not runner:
            errors.append("reproducibility.runnerVersion: должно быть непустой строкой")
        simulator = repro.get("simulatorVersion")
        if not isinstance(simulator, dict):
            errors.append("reproducibility.simulatorVersion: отсутствует или не объект")
        else:
            for field in ("contentVersion", "gameVersion", "generatorVersion"):
                value = simulator.get(field)
                if not isinstance(value, str) or not value:
                    errors.append(f"reproducibility.simulatorVersion.{field}: должно быть непустой строкой")

    config = report.get("config")
    if not isinstance(config, dict):
        errors.append("config: отсутствует или не объект")
    else:
        if not isinstance(config.get("configFile"), str) or not config.get("configFile"):
            errors.append("config.configFile: должен быть непустым путём в репозитории")
        config_sha = config.get("configSha256")
        if not isinstance(config_sha, str) or not SHA256_RE.fullmatch(config_sha):
            errors.append("config.configSha256: ожидается SHA-256 (64 hex)")

    _check_seeds(report.get("seeds"), errors)
    _check_distribution(report.get("distribution"), errors)

    results = report.get("results")
    if not isinstance(results, dict):
        errors.append("results: отсутствует или не объект")
    else:
        for field in ("total", "passed", "failed", "anomalous"):
            if not _is_int(results.get(field)) or results[field] < 0:
                errors.append(f"results.{field}: ожидается неотрицательное целое")

    verdict = report.get("verdict")
    if not isinstance(verdict, dict):
        errors.append("verdict: отсутствует или не объект")
    else:
        if verdict.get("status") not in ("PASS", "FAIL"):
            errors.append(f"verdict.status: ожидается 'PASS' или 'FAIL', получено {verdict.get('status')!r}")
        if not isinstance(verdict.get("reason"), str) or not verdict.get("reason"):
            errors.append("verdict.reason: причина вердикта обязательна")

    if isinstance(verdict, dict) and verdict.get("status") == "PASS":
        _check_pass_verdict(report, errors)
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Проверить машиночитаемую шапку отчёта прогона 5 000 сидов M4 (M4-SEED_REPORT).")
    parser.add_argument("report", help="путь к JSON-отчёту прогона")
    args = parser.parse_args(argv)

    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"не удалось прочитать отчёт: {exc}", file=sys.stderr)
        return 2

    errors = verify_report(report)
    if errors:
        for error in errors:
            print(f"ОШИБКА: {error}", file=sys.stderr)
        return 1
    print("Шапка отчёта валидна.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
