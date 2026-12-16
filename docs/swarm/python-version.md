# Минимальная версия Python и выбор интерпретатора

Задача `#185` (`SI-PYTHON`), 13.12.2026. Касается `tools/parallel_test_runner.py` и всех прогонов гейта на macOS.

## Минимальная рабочая версия

**Python 3.12** — нижняя граница всего гейта, не только отдельного сьюта.

| Источник | Требование |
| :--- | :--- |
| `tools/versions.json` | `python`: `expected` `3.12`, `match` `min`, `required_for` `all`, `ci` |
| `tools/checks/versions_manifest.py` | `"python": ("3.12", "min")` |
| `tools/check.py`, `tools/env-check.py`, `tools/lfs-usage.py` | отказ при `sys.version_info < (3, 12)` с текстом `Python 3.12+ required` (обёртки `.sh`/`.cmd` и `WrapperTest` в `tests/game_tools/test_checks.py` проверяют тот же текст) |
| `.github/workflows/checks.yml` | `setup-python` с `python-version: "3.x"` → актуальный `3.x`, то есть выше границы |

Граница 3.12, а не 3.10, потому что `tools/check.py` входит в прогон и отказывает ниже 3.12: на 3.10 или 3.11 полный гейт `--full-gate` красный даже когда сам runner запускается. Отдельные модули (`tools/swarm_lib.py`, `tools/swarm_seed.py`) рассчитаны на 3.10+, но это не меняет минимума гейта.

## Почему нужен ранний отказ

На macOS `/usr/bin/python3` — это Python 3.9.6. До `#185` `python3 tools/parallel_test_runner.py --full-gate` успевал запустить все сьюты и падал поздно, внутри `tests/test_worktree_guard.py`: `tools/worktree_guard.py` вызывает `Path.write_text(..., newline="\n")`, а `newline=` появился в 3.10. Отчёт при этом выглядел как отказ теста, а не как неподходящая среда.

Сам `tools/parallel_test_runner.py` намеренно остаётся читаемым Python 3.9 (`from __future__ import annotations`, без 3.10-синтаксиса на уровне модуля), иначе 3.9 не доходит до проверки версии, а падает на `SyntaxError` или `TypeError` аннотаций.

## Поведение `tools/parallel_test_runner.py`

1. **`sys.version_info >= (3, 12)`** — обычный запуск, без лишних подпроцессов.
2. **Ниже 3.12, автовыбор разрешён** — ищется поддерживаемый интерпретатор и runner перезапускается на нём ровно один раз:
   - `PIG_PYTHON` (проверяется на версию; устаревший путь пропускается, а не используется вслепую);
   - `PATH`: `python3.15` … `python3.12` (от новой к старой), затем `python3`;
   - стандартные каталоги macOS: `~/.local/bin`, `/opt/homebrew/bin`, `/usr/local/bin`.
   Уведомление идёт в `stderr`, чтобы `stdout` оставался чистым JSON-отчётом. Реэкзек получает `PIG_NO_AUTO_PYTHON=1` — второй старый интерпретатор даёт ранний отказ вместо цикла перезапусков.
3. **Ниже 3.12 и поддерживаемый интерпретатор не найден, либо включён `PIG_NO_AUTO_PYTHON=1` / флаг `--no-auto-python`** — немедленный отказ (до discovery и до первого воркера, на macOS замер занял ~0,05 с) с кодом `2`: текст с текущей версией, требованием `>= 3.12` и командами `python3.12 tools/parallel_test_runner.py …` / `PIG_PYTHON=/path/to/python3.12` идёт в `stderr`, а в `stdout` — валидный JSON `"ok": false`, `"error": "unsupported_python"`, `"suites_total": 0` (`ensure_ascii=True`, безопасно для `cp1251` на Windows).

Регрессия — в `tests/test_worktree_guard.py`: класс `TestRunnerPythonGuard` (мок версии `(3, 9, 6)`, порядок кандидатов, реэкзек и код возврата, ранний отказ; проходит и на Windows/Linux CI, где 3.9 нет) и `TestSystemPythonOnMacOS` (живая проверка на реальном системном `python3`, только macOS; вложенные прогоны помечены `PIG_WORKTREE_GUARD_NESTED`, чтобы не зациклить себя).

## Путь `tools/merge`

`#185` перечислял `tools/merge`, `tools/merge.cmd`, `tools/merge.py` в зоне файлов. Эти пути **сняты ADR-017 от 12.12.2026**: локальный гейт `tools/merge` больше не существует, слияние идёт `gh pr merge` после ревью агента другого участника. Поэтому минимум Python зафиксирован только на пути runner'а; восстанавливать `tools/merge` не нужно.
