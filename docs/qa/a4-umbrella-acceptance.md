# Сводная приёмка зонтика A4 (`cl4uneck/pig-game-development#28`, критерии 1.2–1.5)

- **Задача / Issue:** `A4` — [cl4uneck/pig-game-development#28](https://github.com/cl4uneck/pig-game-development/issues/28)
- **Майлстоун:** `M1a`
- **Проверенный базовый `HEAD`:** `52dd55bc682d6ca60e72e1e5516149510f8e16e5`
- **Дата сверки:** 2026-12-13

## 1. Зависимости зонтика A4 (слитые в `main`)

Все 5 зависимостей `#28` присутствуют в истории `HEAD` (`52dd55bc682d6ca60e72e1e5516149510f8e16e5`):

| Задача / ID | Issue | PR | Merge Commit SHA | Содержание |
| --- | --- | --- | --- | --- |
| `ЗР-01.1` | [#184](https://github.com/cl4uneck/pig-game-development/issues/184) | [#157](https://github.com/cl4uneck/pig-game-development/pull/157) | `58d8d3bea164c4a42862b2d862fbd361c44d09cc` | Перенос кода игры, `humans.txt`, история из `2d23142` |
| `A4.1` | [#24](https://github.com/cl4uneck/pig-game-development/issues/24) | [#361](https://github.com/cl4uneck/pig-game-development/pull/361) | `1e2524455877475c13d62c25bab9562d2e294336` | Базовая публикация CI `checks.yml` |
| `A4.2` | [#25](https://github.com/cl4uneck/pig-game-development/issues/25) | [#371](https://github.com/cl4uneck/pig-game-development/pull/371) | `9890df91710222c274f115d579a69849b1aee7ff` | Независимые джобы CI без `fail-fast`, красный/зелёный прогоны, доказательства охраны |
| `1.3` | [#26](https://github.com/cl4uneck/pig-game-development/issues/26) | [#376](https://github.com/cl4uneck/pig-game-development/pull/376) | `a3867bdb1d921ebef1c5310c51a1d2717662965d` | Манифест `tools/versions.json`, `env-check` и доказательства |
| `1.4` | [#27](https://github.com/cl4uneck/pig-game-development/issues/27) | [#378](https://github.com/cl4uneck/pig-game-development/pull/378) | `03b0eb30880863c851a445576a715eed076b9b97` | `Sim.Core` и линтер границы `sim-boundary` в облачном CI |

## 2. Таблица соответствия критериям 1.2–1.5

| Критерий | Требование роадмапы / `parallel-plan.md` | Статус | Подтверждение и ссылки |
| --- | --- | --- | --- |
| **1.2** | Бутстрап репозитория (ADR-007), `checks.yml` (`lfs: false`), красный и зелёный прогоны CI в PR, `main-audit` | Выполнено (с учётом ADR-017) | PR [#157](https://github.com/cl4uneck/pig-game-development/pull/157), PR [#361](https://github.com/cl4uneck/pig-game-development/pull/361), PR [#371](https://github.com/cl4uneck/pig-game-development/pull/371). Красный прогон [`49035693285`](https://github.com/cl4uneck/pig-game-development/actions/runs/49035693285) (`failure`) → зелёный прогон [`49036036156`](https://github.com/cl4uneck/pig-game-development/actions/runs/49036036156) (`success`). Требование `main-audit` снято решением [ADR-017](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-017-swarm-simplification.md) от 12.12.2026 (см. раздел 5). |
| **1.3** | Манифест версий `tools/versions.json`, `env-check` сверяет фактические `--version`, прогон с подменённой версией падает | Выполнено | PR [#376](https://github.com/cl4uneck/pig-game-development/pull/376) (`a3867bdb1d921ebef1c5310c51a1d2717662965d`). |
| **1.4** | `Sim.Core` и линтер границы `sim/` (ADR-003): CI зелёный на ядре, линтер падает на подложенной ссылке на `UnityEngine` | Выполнено | PR [#378](https://github.com/cl4uneck/pig-game-development/pull/378) (`03b0eb30880863c851a445576a715eed076b9b97`). Прогон облачного CI [`49041653069`](https://github.com/cl4uneck/pig-game-development/actions/runs/49041653069) (`success`), включая `dotnet test sim/Sim.sln` и `python3 tools/check.py --only sim-boundary` в джобе `checks / dotnet`. |
| **1.5** | Проверка запретов (Claude Code, Codex, `pre-push`), `tools/install-agent-guards --check`, тест `pre-push` красный без хука и зелёный с ним, сырые транскрипты отказов | Выполнено (с учётом ADR-017) | Повторная проверка в `dev-task-28`: `.\tools\install-agent-guards.cmd --check` → код `0` (`ok: true`, `missing_groups: 0` для обоих репозиториев). Транскрипты отказов и тест `pre-push` зафиксированы в PR [#371](https://github.com/cl4uneck/pig-game-development/pull/371). Аудит `main` упразднён по ADR-017. |

## 3. Подтверждённые прогоны облачного CI (GitHub Actions)

Статусы перепроверены через `gh run view --repo cl4uneck/pig-game-development`:

1. **Красный прогон (PR #371, head `844b396b29cc0eb90e103a48b4f87a039275cb75`):**
   - Run [`49035693285`](https://github.com/cl4uneck/pig-game-development/actions/runs/49035693285) — общий итог: `failure`
   - `checks / diff`: `failure` ([job `150829882175`](https://github.com/cl4uneck/pig-game-development/actions/runs/49035693285/job/150829882175))
   - `checks / python`: `success` ([job `150829882118`](https://github.com/cl4uneck/pig-game-development/actions/runs/49035693285/job/150829882118))
   - `checks / dotnet`: `success` ([job `150829881841`](https://github.com/cl4uneck/pig-game-development/actions/runs/49035693285/job/150829881841))
2. **Зелёный прогон (PR #371, head `bea57ecb8c16ba509f5493d2f32cfadad98ba6e1`):**
   - Run [`49036036156`](https://github.com/cl4uneck/pig-game-development/actions/runs/49036036156) — общий итог: `success`
   - `checks / diff`: `success` ([job `150831002770`](https://github.com/cl4uneck/pig-game-development/actions/runs/49036036156/job/150831002770))
   - `checks / python`: `success` ([job `150831003156`](https://github.com/cl4uneck/pig-game-development/actions/runs/49036036156/job/150831003156))
   - `checks / dotnet`: `success` ([job `150831003084`](https://github.com/cl4uneck/pig-game-development/actions/runs/49036036156/job/150831003084))
3. **Прогон `Sim.Core` и `sim-boundary` (PR #378, head `cc2b29971c12d42781f2dd222b23c65b08c36720`):**
   - Run [`49041653069`](https://github.com/cl4uneck/pig-game-development/actions/runs/49041653069) — общий итог: `success`
   - `checks / diff`: `success` ([job `150849244796`](https://github.com/cl4uneck/pig-game-development/actions/runs/49041653069/job/150849244796))
   - `checks / python`: `success` ([job `150849245035`](https://github.com/cl4uneck/pig-game-development/actions/runs/49041653069/job/150849245035))
   - `checks / dotnet` (`dotnet test sim/Sim.sln` + `python3 tools/check.py --only sim-boundary`): `success` ([job `150849245053`](https://github.com/cl4uneck/pig-game-development/actions/runs/49041653069/job/150849245053))

## 4. Работа запретов и локальной охраны

- **Локальная перепроверка на хосте (`dev-task-28`):**
  - Команда: `.\tools\install-agent-guards.cmd --check`
  - Результат: код возврата `0`, `"ok": true`, `"missing_groups": 0` для обоих репозиториев (`pig-game-development` и `pig-game-base`), `hooks_path` = `.githooks`, `codex_rules` и `hook_launcher` (`guard.sh`) подтверждены.
- **Транскрипты и тесты охраны из PR #371:**
  - `pre-push` на временном локальном git-репозитории: `refs/heads/main` → код `1` (`pre-push: push в main запрещён`), `refs/heads/task/25-x` → код `0`.
  - `guard_bash.py` (Claude Code hook):
    - `git push origin main` → код `2` (`Заблокировано guard_bash: push в main запрещён.`)
    - `git commit --no-verify -m x` → код `2` (`Заблокировано guard_bash: --no-verify запрещён: хуки обходить нельзя.`)
    - `git push --force origin task/test` → код `2` (`Заблокировано guard_bash: force push запрещён.`)
    - `git status --short` → код `0`
  - Codex rules (`pig-guards.rules`, `pig-guards-base.rules`) совпадают по sha256 с `.codex/rules/guards.rules`.
  - Наборы тестов `tests.test_guard_copies` и `tests.test_guard_main` (23 теста) — `OK`.

## 5. Важные оговорки (честная фиксация нюансов)

1. **Упразднение `main-audit` и `tools/merge` по ADR-017 (12.12.2026):**
   - В исходной формулировке задач `1.2`, `1.5` и `A4` фигурировали workflow `main-audit` и скрипт `tools/merge --dry-run`.
   - Решением `ADR-017` от 12.12.2026 (`pig-game-base/decisions/adr/ADR-017-swarm-simplification.md`) аудит `main` (`main-audit.yml`, `main_audit.py`, `docs/team/audit-exceptions.txt`) и `tools/merge` упразднены; слияние выполняется через `gh pr merge --match-head-commit <SHA>`, а защита `main` опирается на хук `pre-push` и клиентские запреты Claude Code / Codex.
2. **Характер красного тестового коммита в PR #371:**
   - Красный прогон облачного CI [`49035693285`](https://github.com/cl4uneck/pig-game-development/actions/runs/49035693285) был вызван намеренно добавленным пробелом в конце строки (trailing whitespace), который поймала джоба `checks / diff` (`git diff --check`).
   - При этом джобы `checks / python` и `checks / dotnet` продолжили выполнение и завершились со статусом `success`, подтвердив независимый параллельный запуск без `fail-fast`. Нарушения схем и пар `.meta` проверяются внутри `checks / python` (`tools/parallel_test_runner.py --full-gate`).
