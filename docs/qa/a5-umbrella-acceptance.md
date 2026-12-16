# Сводная приёмка зонтика A5 (`cl4uneck/pig-game-development#31`, критерий 1.11d)

- **Задача / Issue:** `A5` — [cl4uneck/pig-game-development#31](https://github.com/cl4uneck/pig-game-development/issues/31)
- **Майлстоун:** `M1b`, `track:A`, `prio:1`, `adr017-recheck`
- **Проверенный базовый `HEAD`:** `815888b511938c6e859ee336800d8f4ee60bb681` (merge `dev#467`)
- **Дата сверки:** 2026-12-13
- **Роль исполнителя:** `qa-tester` / инженер приёмки, `c-win`, сессия `2026-12-13_cl4uneck_swarm_0245`

Документ — только сверка критериев зонтика: собственной реализации A5 нет (так записано в «Заметках» задачи). Зонтик закрывает подзадачи и проверяет их критерии вместе.

## 1. Состав зонтика и зависимости

| Задача / ID | Issue | Состояние | PR / доказательство | Содержание |
| --- | --- | --- | --- | --- |
| `ЗР-01.1` | [#184](https://github.com/cl4uneck/pig-game-development/issues/184) | закрыта (слито ранее) | PR [#157](https://github.com/cl4uneck/pig-game-development/pull/157) | Перенос кода игры, `humans.txt`, история |
| `A5.1` | [#29](https://github.com/cl4uneck/pig-game-development/issues/29) | закрыта | PR [#467](https://github.com/cl4uneck/pig-game-development/pull/467), merge `815888b511938c6e859ee336800d8f4ee60bb681` | Workflow `main-checks`, issue `main-red`, снятие двойного запуска |
| `A5.2` | [#30](https://github.com/cl4uneck/pig-game-development/issues/30) | закрыта как `not planned` по ADR-017 | [комментарий о пересмотре](https://github.com/cl4uneck/pig-game-development/issues/30#issuecomment-7663388058) | `tools/merge`: проверка `checks` по имени и свежая база для `contract-change` |

Зависимость `A5` от `A5.2` снята: часть про `tools/merge` и `contract-change` отменена [ADR-017](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-017-swarm-simplification.md) от 12.12.2026 (см. раздел 4).

## 2. Таблица соответствия критериям 1.11d

Источник требований — [роадмапа, строка 1.11d](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/README.md) и [план параллельной работы, строка A5](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/parallel-plan.md), с учётом ADR-017.

| Критерий | Требование 1.11d | Статус | Подтверждение и ссылки |
| --- | --- | --- | --- |
| **C1. `main-checks` на push в `main`** | На push в `main` запускается workflow `main-checks`, который выполняет `tools/check --ci` | Выполнено | `.github/workflows/main-checks.yml`: триггер `on: push: branches: [main]`, джоба `main-checks / gate` с шагом `run: tools/check --ci` ([файл в `main`](https://github.com/cl4uneck/pig-game-development/blob/815888b511938c6e859ee336800d8f4ee60bb681/.github/workflows/main-checks.yml)). Живой прогон на слитом SHA — раздел 3. |
| **C2. Красный `main` заводит issue `main-red`** | При падении `main-checks` создаётся issue с меткой `fix-main` (одна на SHA) | Реализовано и проверено кодом; живое падение — открытое ограничение | Джоба `main-checks / report failure`: `needs: check`, условие `failure() && needs.check.result == 'failure'`, `concurrency: group: main-red-${{ github.sha }}`, дедупликация по точному заголовку `main-red: <SHA>` через `gh api … labels=fix-main`, затем `gh issue create --label fix-main`. В успешном прогоне (раздел 3) эта джоба осталась в состоянии `skipped` — **живое падение на `main` с автосозданием issue не наблюдалось** (см. раздел 5, п. 1). |
| **C3. Двойной запуск (push + pull_request) убран** | Один и тот же прогон не должен запускаться дважды на одно изменение | Выполнено | Разделение триггеров: `checks.yml` — только `on: pull_request: branches: [main]`, `main-checks.yml` — только `on: push: branches: [main]`. Пересечения по событию нет, поэтому один коммит даёт ровно один прогон каждого workflow. Проверено на живых прогонах (раздел 3): на merge-коммит `815888b` пришёл **один** `main-checks` и **ни одного** лишнего `checks` от `push`. |
| **C4. Минуты на прогон замерены (< $1)** | Замерить стоимость прогона `main-checks`; критерий 1.11 — меньше $1 | Выполнено | Прогон [`49050085406`](https://github.com/cl4uneck/pig-game-development/actions/runs/49050085406): длительность workflow `43 с` (`run_duration_ms = 43000` из `gh api …/timing`), из них гейт `tools/check --ci` — `25.0 с` суммарно по 10 проверкам (раздел 3.2). Публичный репозиторий: минуты Actions не тарифицируются, фактическая стоимость **$0.00** — существенно ниже порога $1. |
| **C5. `tools/merge`: `checks` по имени и свежая база `contract-change`** | `tools/merge` требует проверку `checks` по имени, а для метки `contract-change` — базу, равную текущему `main` | Отменено ADR-017 | ADR-017 от 12.12.2026 упразднил `tools/merge` (`tools/merge.py` больше нет в репозитории) и прежний гейт `contract-change`. Слияние — `gh pr merge --match-head-commit <SHA>`; защиту проверенного SHA даёт флаг `--match-head-commit`, актуальность базы — отсутствие конфликтов. Задача `A5.2` (#30) закрыта как `not planned` по этой причине ([комментарий](https://github.com/cl4uneck/pig-game-development/issues/30#issuecomment-7663388058)). Критерий снят, а не выполнен — это ожидаемый итог `adr017-recheck`. |

## 3. Подтверждённые живые прогоны (GitHub Actions)

Все данные получены через `gh run list` / `gh run view` / `gh api …/timing` и разбор артефакта `check-<sha>`.

### 3.1. Прогон `main-checks` на `main`

- Run [`49050085406`](https://github.com/cl4uneck/pig-game-development/actions/runs/49050085406) — `main-checks`, событие `push`, ветка `main`, общий итог **`success`**.
- SHA головы: `815888b511938c6e859ee336800d8f4ee60bb681` (merge-коммит PR #467).
- Начало `2026-12-13T01:15:17Z`, конец `2026-12-13T01:16:00Z` → **43 с**.
- Джобы:
  - `main-checks / gate` — **`success`** ([job `150876812744`](https://github.com/cl4uneck/pig-game-development/actions/runs/49050085406/job/150876812744)), все шаги `success`, включая `Run the full CI gate`.
  - `main-checks / report failure` — `skipped` ([job `150877029548`](https://github.com/cl4uneck/pig-game-development/actions/runs/49050085406/job/150877029548)): корректно не сработала, потому что гейт зелёный.

### 3.2. Содержимое гейта `tools/check --ci` (артефакт `check-815888b…`)

Артефакт `check-815888b511938c6e859ee336800d8f4ee60bb681` (1095 байт), `check.json`: `ok: true`, `ci: true`, `branch: main`, `dirty: false`, `head = 815888b511938c6e859ee336800d8f4ee60bb681`, `tool_versions`: Python `3.15.2`, git `2.56.1`, git-lfs `3.8.1`, dotnet `10.0.405`.

| Проверка | Статус | Длительность |
| --- | --- | --- |
| `sim-boundary` | pass | 0.829 с |
| `case-collisions` | pass | 0.021 с |
| `unity-meta-pairs` | skipped (`game/Assets` пока отсутствует — Unity-проекта ещё нет) | 0.001 с |
| `lfs-pointers` | pass | 0.018 с |
| `provenance` | pass | 0.009 с |
| `versions-manifest` | pass | 0.002 с |
| `no-secrets` | pass | 0.621 с |
| `lfs-usage` | pass | 0.033 с |
| `tools-tests` | pass | 13.639 с |
| `dotnet-test` | pass | 9.832 с |
| **Итого гейт** | **pass** | **25.005 с** |

### 3.3. Отсутствие двойного запуска (критерий C3)

`gh run list --limit 12` на момент сверки: на merge-коммит `815888b` приходится ровно один прогон `main-checks` (`49050085406`). Прогоны `checks` в том же окне — только от события `pull_request` (другие SHA, головы PR), от `push` в `main` `checks` не запускается. То есть схема триггеров даёт один прогон на изменение, без дублей.

## 4. Влияние ADR-017 (`adr017-recheck`)

Метка `adr017-recheck` на `#31` требовала пересмотреть задачу после ADR-017 ([base#42](https://github.com/cl4uneck/pig-game-base/pull/42), [dev#330](https://github.com/cl4uneck/pig-game-development/pull/330)). Итог пересмотра:

1. **Отменено (не выполнено — снято):** `tools/merge` как скрипт, проверка `checks` по именам, гейт «свежая база для PR с меткой `contract-change`», классы K0–K4. Задача `A5.2` (#30) закрыта как `not planned`.
2. **Осталось и реализовано:** проверка `main` после пуша (`main-checks`), автосоздание `main-red` при красном `main`, отсутствие двойного запуска. Это и есть действующая часть 1.11d; реализация — PR [#467](https://github.com/cl4uneck/pig-game-development/pull/467).
3. **Замена отменённому:** защита проверенного SHA в правилах слияния (`gh pr merge --match-head-commit <SHA>`, `AGENTS.md` §8 п. 5) и отсутствие конфликтов; проверки на голове PR не красные. Серверной защиты ветки нет (ADR-007).

## 5. Открытые ограничения (честная фиксация)

1. **Живое падение `main` с автосозданием `main-red` не наблюдалось.** Реализация и логика дедупликации проверены чтением `.github/workflows/main-checks.yml`, но фактического прогона `main-checks` с итогом `failure` и появившейся issue `main-red: <SHA>` в этой сессии нет. Проверять «вживую» это можно только временным ломающим коммитом прямо в `main`, что нарушает запрет пуша в `main` (§3 п. 2) и не оправдано ради приёмки. Поэтому критерий C2 закрыт как **реализованный по коду**, а живое подтверждение — задача `fix-main` / следующий реальный красный `main`. Это ограничение **не блокирует** закрытие зонтика: действие C2 входит в правила и в код, а его живой триггер — естественное событие, а не что-то, что агент обязан вызвать искусственно.
2. **`unity-meta-pairs` в режиме `skipped`** — ожидаемо: файлов `game/Assets` в `main` пока нет. Не дефект `main-checks`.
3. **Стоимость $0,00** подтверждена для текущего публичного репозитория и текущей длительности (43 с). При включении GitHub Pro / обязательных проверок ADR-007 предполагает пересмотр расхода (Р35); тогда замер надо повторить.
4. **Источник расхождения роадмапы и плана** (A3 / 1.11c как резерв) на приёмку не влияет: `A3` — `prio 3`, зависимость `A5` от него не требуется планом.

## 6. Вывод

С учётом ADR-017 критерии зонтика `A5` (1.11d) выполнены:

- C1 (`main-checks` на push в `main`) — выполнено, живой прогон [`49050085406`](https://github.com/cl4uneck/pig-game-development/actions/runs/49050085406) `success`;
- C2 (`main-red` при красном `main`) — реализовано и проверено по коду, живое падение — открытое ограничение (раздел 5 п. 1);
- C3 (нет двойного запуска) — выполнено, подтверждено схемой триггеров и живыми прогонами;
- C4 (минуты замерены, < $1) — выполнено: 43 с / 25,0 с гейта, $0,00;
- C5 (`tools/merge`, `contract-change`) — снят ADR-017 (`A5.2` = `not planned`).

Зонтик `#31` можно закрыть.
