#!/usr/bin/env python3
"""Валидатор допустимости пары (cold, warm) по журналу устройства и perf.json.

Реализует п. 3.3.1 testing/m4-loading-memory-measurement.md: режимы cold/warm
подтверждаются порядком событий журнала (перезагрузка -> холодный запуск ->
штатное завершение -> повторный запуск), а не подписью в строке протокола.
Пара допустима к сравнению, когда: у cold между reboot-done и process-start
игра не запускалась; warm следует за process-exit code=0 того же прогона без
reboot-begin и rebuild между ними; совпадают build.codeSha, gameVersion,
contentVersion, kind, scriptingBackend; у обоих прогонов есть perf first-menu,
perf.json и metrics.timings.launchToMenuMs.

Использование:
  python3 tools/verify_m4_loading_pairs.py --journal J --cold-perf C.json --warm-perf W.json

Коды возврата: 0 — пара допустима, 1 — пара отклонена, 2 — ошибка данных/использования.
Новых порогов не вводит и бюджетов не утверждает (разделы 9–10 методики).
Только стандартная библиотека Python 3.12+.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

EXIT_PASS, EXIT_FAIL, EXIT_DATA = 0, 1, 2

# Поле process-start в журнале -> поле build в perf.json (раздел 7 методики).
BUILD_FIELDS = (
    ("build", "codeSha"),
    ("gameVersion", "gameVersion"),
    ("contentVersion", "contentVersion"),
    ("kind", "kind"),
    ("backend", "scriptingBackend"),
)


class DataError(Exception):
    """Журнал или perf.json структурно непригодны (код возврата 2)."""


@dataclass
class LogEvent:
    lineno: int
    ts: str
    actor: str
    event: str
    kv: dict


@dataclass
class Run:
    """Прогон серии: строка process-start и подтверждённые события прогона."""

    mode: str
    start: LogEvent
    menu: LogEvent | None
    exit_event: LogEvent | None

    @property
    def build(self) -> dict:
        return {json_name: self.start.kv[jname] for jname, json_name in BUILD_FIELDS}


def parse_journal(text: str) -> list:
    """Строки 'время субъект событие [ключ=значение ...]'; '#' и пустые — мимо."""
    events = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        if len(tokens) < 3:
            raise DataError(f"журнал, строка {lineno}: ожидается 'время субъект событие [ключ=значение...]'")
        kv = {}
        for tok in tokens[3:]:
            key, sep, value = tok.partition("=")
            if sep and key and value:
                kv[key] = value
        events.append(LogEvent(lineno, tokens[0], tokens[1], tokens[2], kv))
    if not events:
        raise DataError("журнал пуст")
    return events


def _find(events: list, actor: str, event: str, start: int = 0) -> int:
    for i in range(start, len(events)):
        e = events[i]
        if e.actor == actor and e.event == event:
            return i
    return -1


def _collect_run(events: list, start_idx: int, mode: str, failures: list, *, require_exit: bool) -> Run:
    start = events[start_idx]
    missing = [jname for jname, _ in BUILD_FIELDS if jname not in start.kv]
    if missing:
        raise DataError(f"журнал, строка {start.lineno}: у process-start нет полей сборки: {', '.join(missing)}")
    exit_idx = _find(events, "game", "process-exit", start_idx + 1) if require_exit else -1
    menu_idx = _find(events, "perf", "first-menu", start_idx + 1)
    menu = None
    if menu_idx >= 0 and not (0 <= exit_idx < menu_idx):
        menu = events[menu_idx]
    else:
        failures.append(f"{mode}: после process-start (строка {start.lineno}) нет perf first-menu — "
                        "первый кадр главного меню не подтверждён")
    exit_event = None
    if require_exit:
        if exit_idx < 0:
            failures.append(f"{mode}: после process-start (строка {start.lineno}) нет game process-exit — "
                            "штатное завершение не подтверждено")
        else:
            candidate = events[exit_idx]
            start_pid, exit_pid = start.kv.get("pid"), candidate.kv.get("pid")
            if start_pid and exit_pid and start_pid != exit_pid:
                failures.append(f"{mode}: process-exit (строка {candidate.lineno}) относится к другому pid: "
                                f"{exit_pid} вместо {start_pid}")
            else:
                exit_event = candidate
                code = exit_event.kv.get("code")
                if code is None:
                    failures.append(f"журнал, строка {exit_event.lineno}: у process-exit нет code= — "
                                    "штатное завершение не подтверждено")
                elif code != "0":
                    failures.append(f"{mode}: process-exit (строка {exit_event.lineno}) code={code} — "
                                    "завершение не штатное, условие warm не выполнено (п. 3.3)")
    return Run(mode=mode, start=start, menu=menu, exit_event=exit_event)


def confirm_series(events: list, failures: list):
    """Разбор серии по п. 3.3.1: (cold, warm); причины отказа копятся в failures."""
    rb = _find(events, "device", "reboot-begin")
    if rb < 0:
        failures.append("в журнале нет device reboot-begin: перезагрузка перед серией не подтверждена (п. 3.3)")
        return None, None
    rd = _find(events, "device", "reboot-done", rb + 1)
    if rd < 0:
        failures.append(f"после device reboot-begin (строка {events[rb].lineno}) нет device reboot-done: "
                        "cold не подтверждён")
        return None, None
    cold_idx = _find(events, "game", "process-start", rd + 1)
    if cold_idx < 0:
        failures.append(f"после device reboot-done (строка {events[rd].lineno}) нет game process-start: "
                        "cold не подтверждён")
        return None, None
    for i in range(rb + 1, rd):
        e = events[i]
        if e.actor == "game" and e.event == "process-start":
            failures.append(f"журнал, строка {e.lineno}: запуск игры между reboot-begin и reboot-done")
    for i in range(rd + 1, cold_idx):
        e = events[i]
        if e.actor == "perf" and e.event == "first-menu":
            failures.append(f"журнал, строка {e.lineno}: perf first-menu между reboot-done и первым "
                            "process-start — игра запускалась до холодного прогона")
    cold = _collect_run(events, cold_idx, "cold", failures, require_exit=True)
    if cold.exit_event is None:
        return cold, None
    exit_idx = _find(events, "game", "process-exit", cold_idx + 1)
    warm_idx = _find(events, "game", "process-start", exit_idx + 1)
    if warm_idx < 0:
        failures.append(f"после process-exit cold (строка {cold.exit_event.lineno}) нет game process-start: "
                        "warm не подтверждён")
        return cold, None
    for i in range(exit_idx + 1, warm_idx):
        e = events[i]
        if e.actor == "device" and e.event == "reboot-begin":
            failures.append(f"журнал, строка {e.lineno}: перезагрузка между cold и warm — получаются два cold, "
                            "а не пара (п. 3.3.1)")
        elif e.actor == "build" and e.event == "rebuild":
            failures.append(f"журнал, строка {e.lineno}: пересборка между cold и warm — разные сборки "
                            "не сравниваются (п. 3.2)")
        elif e.actor == "perf" and e.event == "first-menu":
            failures.append(f"журнал, строка {e.lineno}: perf first-menu между cold и warm — "
                            "незалогированный запуск игры")
    warm = _collect_run(events, warm_idx, "warm", failures, require_exit=False)
    return cold, warm


def check_perf(path: str, mode: str, journal_build: dict, failures: list):
    """perf.json одного прогона: файл, build, runMode, launchToMenuMs."""
    if not Path(path).is_file():
        failures.append(f"{mode}: perf.json не найден: {path} — прогон без артефакта "
                        "не член пары (п. 3.3.1)")
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DataError(f"{path}: {e}")
    if not isinstance(data, dict):
        raise DataError(f"{path}: perf.json должен быть объектом")
    build = data.get("build")
    if not isinstance(build, dict):
        raise DataError(f"{path}: нет объекта build (раздел 7)")
    for _, json_name in BUILD_FIELDS:
        value = build.get(json_name)
        if not isinstance(value, str) or not value:
            raise DataError(f"{path}: build.{json_name}: нет непустой строки (раздел 7)")
    env = data.get("environment")
    if not isinstance(env, dict):
        raise DataError(f"{path}: нет объекта environment (раздел 7)")
    run_mode = env.get("runMode")
    if not isinstance(run_mode, str) or not run_mode:
        raise DataError(f"{path}: environment.runMode: нет непустой строки")
    if "cold" in run_mode and "warm" in run_mode:
        failures.append(f"Отказ B: {path}: runMode={run_mode} — смешанная строка cold/warm; "
                        "среднее по обоим режимам не является замером (п. 3.3, раздел 8)")
    elif run_mode != mode:
        failures.append(f"Отказ B: {path}: runMode={run_mode} не совпадает с режимом, "
                        f"подтверждённым журналом ({mode})")
    for jname, json_name in BUILD_FIELDS:
        if build[json_name] != journal_build[json_name]:
            failures.append(f"Отказ A: {path}: build.{json_name}={build[json_name]} не совпадает "
                            f"с журналом ({journal_build[json_name]})")
    metrics = data.get("metrics")
    timings = metrics.get("timings") if isinstance(metrics, dict) else None
    if not isinstance(timings, dict) or timings.get("launchToMenuMs") is None:
        failures.append(f"{path}: metrics.timings.launchToMenuMs отсутствует — "
                        "первый кадр меню не зафиксирован (раздел 7)")
    return data


def verify_pair(journal_text: str, cold_perf_path: str, warm_perf_path: str):
    """Возвращает (ок, отчёт): пара (cold, warm) допустима к сравнению или нет."""
    events = parse_journal(journal_text)
    failures: list = []
    report: list = []
    cold, warm = confirm_series(events, failures)
    if cold is not None:
        pid = cold.start.kv.get("pid", "?")
        report.append(f"cold подтверждён журналом: process-start (строка {cold.start.lineno}, pid={pid}, "
                      f"build={cold.build['codeSha']}) — первый запуск после reboot-done, "
                      "игра между ними не запускалась")
    if cold is not None and cold.exit_event is not None and warm is not None:
        pid = warm.start.kv.get("pid", "?")
        report.append(f"warm подтверждён журналом: process-start (строка {warm.start.lineno}, pid={pid}) — "
                      f"запуск после штатного завершения cold (process-exit code=0, строка "
                      f"{cold.exit_event.lineno}), без reboot-begin и rebuild между ними")
    if cold is not None and warm is not None:
        for _, json_name in BUILD_FIELDS:
            if cold.build[json_name] != warm.build[json_name]:
                failures.append(f"Отказ A: {json_name} различается между прогонами: "
                                f"{cold.build[json_name]} (cold) против {warm.build[json_name]} (warm) — "
                                "разные сборки не сравниваются (п. 3.2, раздел 7)")
        if cold.build == warm.build:
            b = cold.build
            report.append(f"сборка обоих прогонов совпадает: codeSha={b['codeSha']} "
                          f"gameVersion={b['gameVersion']} contentVersion={b['contentVersion']} "
                          f"kind={b['kind']} scriptingBackend={b['scriptingBackend']}")
        check_perf(cold_perf_path, "cold", cold.build, failures)
        check_perf(warm_perf_path, "warm", warm.build, failures)
    if failures:
        report.append("Пара (cold, warm) отклонена:")
        report.extend(f"  - {f}" for f in failures)
        return False, report
    report.append("Пара (cold, warm) допустима к сравнению: у обоих прогонов есть первый кадр меню, "
                  "perf.json и launchToMenuMs (п. 3.3.1 testing/m4-loading-memory-measurement.md)")
    return True, report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--journal", required=True,
                    help="журнал устройства и процесса (формат примера п. 3.3.1)")
    ap.add_argument("--cold-perf", required=True,
                    help="perf.json холодного прогона (структура раздела 7)")
    ap.add_argument("--warm-perf", required=True,
                    help="perf.json повторного прогона (структура раздела 7)")
    args = ap.parse_args(argv)
    try:
        journal_text = Path(args.journal).read_text(encoding="utf-8")
    except OSError as e:
        print(f"ошибка данных: {e}", file=sys.stderr)
        return EXIT_DATA
    try:
        ok, report = verify_pair(journal_text, args.cold_perf, args.warm_perf)
    except DataError as e:
        print(f"ошибка данных: {e}", file=sys.stderr)
        return EXIT_DATA
    for line in report:
        print(line)
    return EXIT_PASS if ok else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
