---
name: parallel-qa-run
description: Параллельный запуск независимых тест-сьютов без fail-fast и с компактным триажем ошибок.
---

# Skill: `parallel-qa-run`

Применяется `qa-tester` и `build-runner` для всех наборов тестов, которые можно выполнять параллельно.

## Правила
1. **Всегда запускай независимые тест-сьюты параллельно** через `tools/parallel_test_runner.py` (`--tests-dir` или `--config`).
2. **Никогда не включай `fail-fast`:** ошибка в одном тесте не должна прерывать или заставлять перепрогонять остальные независимые сьюты.
3. После прогона перепрогоняй **только** упавшие или затронутые правками сьюты.
4. Если лог падения длиннее 100 строк — прогони его через `python tools/log_trim.py <logfile>` перед передачей менеджеру или `debugger`.
5. В телеметрии задачи зафиксируй `--parallel-tests --suites-total N --suites-passed M`.

## Изоляция сьютов

По умолчанию сьюты имеют `isolation: "parallel"`. Используй отдельные фикстуры и временные файлы сьюта. Для каждого запуска runner создаёт временный каталог, передаёт его через `TMPDIR`, `TEMP` и `TMP`, затем удаляет каталог. Автообнаруженные Python-сьюты запускаются с `-B`, а все дочерние команды получают `PYTHONDONTWRITEBYTECODE=1`.

Если сьют использует общий порт, редактор Unity или другой ресурс, требующий последовательного доступа, укажи `"isolation": "exclusive"` в записи сьюта в `--config` или добавь `# parallel-test: exclusive` в блок комментариев в начале `test_*.py`. Runner сначала завершает все параллельные сьюты, затем запускает эксклюзивные по одному. Обе группы продолжают работу после падения сьюта.

## Полный и выборочный прогоны

```sh
python -B tools/parallel_test_runner.py --tests-dir tests --json-out report.json
python -B tools/parallel_test_runner.py --tests-dir tests --rerun-failed report.json
python -B tools/parallel_test_runner.py --tests-dir tests --only test_merge,test_swarm_queue
python -B tools/parallel_test_runner.py --tests-dir tests --changed-files tests/test_swarm_queue.py,tools/swarm_claim.py
```

Без фильтра запускаются все сьюты. Выбирай один фильтр за запуск. `--rerun-failed` читает имена упавших сьютов из `failed_suites` и при пустом списке возвращает успешный отчёт с нулём сьютов. `--only` принимает точные имена сьютов через запятую.

`--changed-files` принимает пути через запятую относительно корня репозитория. Для `tests/test_X.py` и `tools/X.py` выбираются сьюты, в имени которых после `test_` встречается `X`. Изменение `tools/swarm_lib.py`, `tools/merge.py` или пути без соответствия включает полный прогон. Для обязательного гейта запускай runner без фильтра.
