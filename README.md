# Pig Game Development (**180 DAYS**)

Репозиторий разработки кооперативной 3D-игры **180 DAYS** на Unity.

- **Правила оркестрации (точка входа для агентов):** [AGENTS.md](AGENTS.md)
- **Библиотека-навигатор и таблица шаблонов:** [library.md](library.md)
- **Команда гейм-студии (субагенты):** [subagents.md](subagents.md)
- **Скиллы и встроенные тулзы:** [skills.md](skills.md)
- **База знаний проекта:** [cl4uneck/pig-game-base](https://github.com/cl4uneck/pig-game-base)
- **Исследования, ADR и роадмапа:** живут в `pig-game-base` (`research/`, `decisions/adr/`, `production/roadmap/`); репозиторий `project-pig-research` выведен из работы 10 декабря 2026.
- **Локальная раскладка:** два репозитория лежат рядом в `~/work/project-pig/` (`pig-game-development/`, `pig-game-base/`); на этом построены относительные пути в `library.md` и `tools/kb_lookup.py`.

> Секция статистики ниже поддерживается **`library-supervisor`** и пересобирается автоматически скриптом `tools/supervisor_sync.py` из по-сессионных логов `logs/sessions/`. Не редактируйте таблицы вручную.

---

<!-- STATS:START -->
## 1. Профили контрибьюторов

| Контрибьютор | Задачи | Майлстоуны | Активное время агентов | Доля времени | Основная модель (`effort`) | Расчётная стоимость API | Профиль |
| :--- | :---: | :--- | :---: | :---: | :--- | :---: | :--- |
| `o-e-lytvynskyi` | 142 | M0, swarm | 20h 8m | 84% | `anthropic/claude-sonnet-5-5` (`medium`) | $275.63 | [o-e-lytvynskyi.json](logs/contributors/o-e-lytvynskyi.json) |
| `Serafym-lab` | 52 | M0, swarm | 2h 7m | 9% | `openai/gpt-6.2-sol` (`high`) | $0.00 | [Serafym-lab.json](logs/contributors/Serafym-lab.json) |
| `cl4uneck` | 20 | swarm | 1h 41m | 7% | `openai/gpt-6.1-terra` (`medium`) | $0.00 | [cl4uneck.json](logs/contributors/cl4uneck.json) |

## 2. Использованные скиллы, субагенты и тулзы

| Категория | Название | Происхождение | Использований | Контрибьюторов | Последнее использование |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `tool` | `git` | `external` | 127 | 3 | 2026-12-11 |
| `tool` | `gh` | `external` | 82 | 3 | 2026-12-11 |
| `tool` | `Bash` | `external` | 56 | 1 | 2026-12-10 |
| `subagent` | `code-reviewer` | `home` | 49 | 3 | 2026-12-11 |
| `tool` | `Read` | `external` | 41 | 1 | 2026-12-10 |
| `subagent` | `pr-reviewer` | `home` | 40 | 3 | 2026-12-11 |
| `subagent` | `researcher` | `home` | 38 | 2 | 2026-12-11 |
| `tool` | `Write` | `external` | 37 | 1 | 2026-12-10 |
| `tool` | `Edit` | `external` | 35 | 1 | 2026-12-10 |
| `skill` | `pig-game-project` | `external` | 34 | 1 | 2026-12-11 |
| `tool` | `python3` | `external` | 29 | 2 | 2026-12-11 |
| `tool` | `unittest` | `external` | 24 | 3 | 2026-12-11 |
| `skill` | `workflow-authoring` | `external` | 22 | 1 | 2026-12-11 |
| `tool` | `rg` | `external` | 20 | 2 | 2026-12-11 |
| `skill` | `orchestration-audit` | `external` | 19 | 1 | 2026-12-11 |
| `subagent` | `build-runner` | `home` | 18 | 2 | 2026-12-11 |
| `subagent` | `tool-engineer` | `external` | 18 | 1 | 2026-12-10 |
| `tool` | `tools/merge --dry-run` | `external` | 16 | 1 | 2026-12-11 |
| `subagent` | `tech-writer` | `external` | 13 | 1 | 2026-12-10 |
| `subagent` | `game-designer` | `home` | 11 | 2 | 2026-12-11 |
| `tool` | `parallel_test_runner.py` | `home` | 10 | 2 | 2026-12-11 |
| `subagent` | `tooling` | `external` | 8 | 2 | 2026-12-11 |
| `tool` | `python` | `external` | 8 | 1 | 2026-12-11 |
| `tool` | `WebSearch` | `external` | 6 | 1 | 2026-12-10 |
| `subagent` | `debugger` | `home` | 5 | 2 | 2026-12-11 |
| `tool` | `log_session.py` | `home` | 5 | 3 | 2026-12-11 |
| `tool` | `supervisor_sync.py` | `home` | 5 | 2 | 2026-12-11 |
| `tool` | `tools/supervisor_sync.py` | `home` | 5 | 1 | 2026-12-11 |
| `tool` | `Python 3` | `external` | 4 | 1 | 2026-12-11 |
| `skill` | `continue-work` | `home` | 3 | 1 | 2026-12-11 |
| `skill` | `task-delegation` | `home` | 3 | 2 | 2026-12-11 |
| `tool` | `Python` | `external` | 3 | 1 | 2026-12-11 |
| `tool` | `bash` | `external` | 3 | 2 | 2026-12-11 |
| `tool` | `curl` | `external` | 3 | 2 | 2026-12-11 |
| `tool` | `python3.12` | `external` | 3 | 1 | 2026-12-11 |
| `tool` | `swarm_queue.py` | `home` | 3 | 2 | 2026-12-11 |
| `tool` | `tools/parallel_test_runner.py` | `home` | 3 | 1 | 2026-12-10 |
| `subagent` | `qa-tester` | `home` | 2 | 1 | 2026-12-11 |
| `subagent` | `tools-programmer` | `external` | 2 | 1 | 2026-12-10 |
| `tool` | `WebFetch` | `external` | 2 | 1 | 2026-12-10 |
| `tool` | `cmp` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `install-agent-guards` | `external` | 2 | 2 | 2026-12-11 |
| `tool` | `merge.py` | `external` | 2 | 2 | 2026-12-11 |
| `tool` | `swarm_claim.py` | `home` | 2 | 2 | 2026-12-11 |
| `tool` | `tools/log_session.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `tools/swarm_claim.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `unity` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `unity_meta_check.py` | `home` | 2 | 2 | 2026-12-11 |
| `skill` | `checkpoint-handoff` | `home` | 1 | 1 | 2026-12-09 |
| `skill` | `continue-work:home` | `external` | 1 | 1 | 2026-12-11 |
| `skill` | `machine-inventory` | `home` | 1 | 1 | 2026-12-10 |
| `skill` | `milestone-kickoff` | `home` | 1 | 1 | 2026-12-09 |
| `subagent` | `library-supervisor` | `home` | 1 | 1 | 2026-12-09 |
| `subagent` | `technical-writer` | `external` | 1 | 1 | 2026-12-10 |
| `subagent` | `tools-engineer` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Blender` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Python 3.12.16` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Python 3.9.6` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `blender` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `check_all.sh` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `exec_command` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `grep` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `guard_bash` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `jq` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `log_session` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `main_audit.py` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `merge_inventory` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `merge_inventory.py` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `merge_inventory:home` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `migrate_toolkit.py` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `npm` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `parallel_test_runner` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `parallel_test_runner:home` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `pull_request_read` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `quota_check` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `sips` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `swarm_claim` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `swarm_github_setup.py` | `home` | 1 | 1 | 2026-12-09 |
| `tool` | `swarm_seed.py` | `home` | 1 | 1 | 2026-12-09 |
| `tool` | `swarm_stats.py` | `home` | 1 | 1 | 2026-12-11 |
| `tool` | `t3_limits` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `t3_limits.py` | `home` | 1 | 1 | 2026-12-09 |
| `tool` | `t3_thread_read` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `timer` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `timer.py` | `home` | 1 | 1 | 2026-12-09 |
| `tool` | `tools/install-agent-guards` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `tools/merge` | `home` | 1 | 1 | 2026-12-11 |
| `tool` | `tools/t3_limits.py` | `home` | 1 | 1 | 2026-12-10 |
| `tool` | `tools/timer.py` | `home` | 1 | 1 | 2026-12-10 |
| `tool` | `unity_meta_check:home` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `uv` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `web` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `write_stdin` | `external` | 1 | 1 | 2026-12-11 |

## 3. Журнал задач и запусков

| Дата | Майлстоун | Задача | Контрибьютор | Модель (`effort`) | Активное время | Использовано (скиллы / роли / тулзы) | API-стоимость |
| :--- | :---: | :--- | :--- | :--- | :---: | :--- | :---: |
| 2026-12-11 | swarm | `ЗР-23-REVIEW` Internal code-reviewer for ЗР-23 (#111) | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 1m | pig-game-project*, code-reviewer, git*, gh*, rg*, Python* | $0.00 |
| 2026-12-11 | swarm | `ЗР-23-RECHECK` Internal delta recheck for ЗР-23 (#111) | `Serafym-lab` | `openai/gpt-6.2-sol` (`low`) | 15s | code-reviewer, git* | $0.00 |
| 2026-12-11 | swarm | `ЗР-23-FIX` Fix internal review 2xP1+P2 for ЗР-23 (#111) | `Serafym-lab` | `openai/gpt-6.1-sol` (`low`) | 50s | researcher, git*, python3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-23` [ЗР-23] Мощность агентов против объёма 1.0 (issue #111) | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 3m | pig-game-project*, orchestration-audit*, researcher, git*, python3*, swarm_stats.py | $0.00 |
| 2026-12-11 | swarm | `ЗР-17-REVIEW` Internal code-reviewer for ЗР-17 (#108) | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 50s | pig-game-project*, code-reviewer, git*, gh*, rg*, Python 3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-17-RECHECK` Internal delta recheck for ЗР-17 (#108) | `Serafym-lab` | `openai/gpt-6.2-sol` (`low`) | 25s | code-reviewer, git* | $0.00 |
| 2026-12-11 | swarm | `ЗР-17-FIX` Fix internal review P1+P2 for ЗР-17 (#108) | `Serafym-lab` | `openai/gpt-6.1-sol` (`low`) | 45s | qa-tester, git*, python3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-17` [ЗР-17] Пороги критериев M3 (issue #108) | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 4m | pig-game-project*, orchestration-audit*, qa-tester, git*, python3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-12-REVIEW` Internal code-reviewer for ЗР-12 (#103) | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 1m | pig-game-project*, code-reviewer, git*, gh*, rg*, python3*, cmp* | $0.00 |
| 2026-12-11 | swarm | `ЗР-12-RECHECK` Internal delta recheck for ЗР-12 (#103) | `Serafym-lab` | `openai/gpt-6.2-sol` (`low`) | 25s | code-reviewer, git* | $0.00 |
| 2026-12-11 | swarm | `ЗР-12-FIX` Fix internal review 2xP1+P2 for ЗР-12 (#103) | `Serafym-lab` | `openai/gpt-6.1-sol` (`low`) | 1m | game-designer, git*, python3*, cmp* | $0.00 |
| 2026-12-11 | swarm | `ЗР-12` [ЗР-12] Что прокачивается у породы (issue #103) | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 4m | pig-game-project*, orchestration-audit*, game-designer, git*, python3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-09-REVIEW` Internal code-reviewer for ЗР-09 (#100) | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 35s | pig-game-project*, code-reviewer, git*, gh*, rg*, Python 3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-09-RECHECK` Internal delta recheck for ЗР-09 (#100) | `Serafym-lab` | `openai/gpt-6.2-sol` (`low`) | 15s | code-reviewer, git* | $0.00 |
| 2026-12-11 | swarm | `ЗР-09-FIX` Fix internal review 2xP1+P2 for ЗР-09 (#100) | `Serafym-lab` | `openai/gpt-6.1-sol` (`low`) | 40s | game-designer, git*, python3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-09` [ЗР-09] Уровни: вариации модулей и микс в ADR-004 (issue #100) | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 4m | pig-game-project*, orchestration-audit*, game-designer, git*, python3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-08-review-base-6` Повторное ревью pig-game-base#6 (ЗР-08) | `cl4uneck` | `openai/gpt-6.2-sol` (`high`) | 2m | pr-reviewer, git*, gh*, merge.py* | $0.00 |
| 2026-12-11 | swarm | `ЗР-03-review-base-9` Повторное ревью pig-game-base#9 (ЗР-03) | `cl4uneck` | `openai/gpt-6.2-sol` (`high`) | 5m | pr-reviewer, git*, gh*, log_session.py | $0.00 |
| 2026-12-11 | swarm | `ЗР-01-review-base-7` Повторное ревью pig-game-base#7 (ЗР-01) | `cl4uneck` | `openai/gpt-6.2-sol` (`high`) | 6m | pr-reviewer, git*, gh*, log_session.py | $0.00 |
| 2026-12-11 | swarm | `SW-T3-ROUTING-REVIEW` Независимая проверка исправлений #191 | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 55s | pig-game-project*, code-reviewer, git*, gh*, rg*, python3.12*, quota_check* | $0.00 |
| 2026-12-11 | swarm | `SW-T3-ROUTING-PUBLISH` Тесты и публикация финального SHA #191 | `Serafym-lab` | `openai/gpt-6.2-sol` (`high`) | 1m | continue-work, git*, gh*, parallel_test_runner.py, swarm_claim.py | $0.00 |
| 2026-12-11 | swarm | `SW-T3-ROUTING-KIRO-TEST` Проверка фиксированных требований Kiro | `Serafym-lab` | `openai/gpt-6.2-sol` (`high`) | 24s | git*, python3.12*, unittest* | $0.00 |
| 2026-12-11 | swarm | `SW-T3-ROUTING` Правки по ревью #191 | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 5m | pig-game-project*, tools-engineer*, exec_command*, write_stdin*, parallel_test_runner.py, unity_meta_check.py | $0.00 |
| 2026-12-11 | swarm | `SW-REVIEWS-OPENROUTER` Внутренние кросс-семейные ревью (Batch A, B, #247, #227 delta) и #182 COUNTER | `cl4uneck` | `openrouter/meta/muse-ember-1.1:free` (`default`) | 5m | code-reviewer, git*, gh*, python*, unittest* | $0.00 |
| 2026-12-11 | swarm | `SW-QUOTA-WEEKLY-IMPL` Реализация #213 + закрытие COUNTER/P1 #194/#239/#240 | `cl4uneck` | `openai/gpt-6.2-sol` (`medium`) | 7m | build-runner, git*, gh*, python*, unittest* | $0.00 |
| 2026-12-11 | swarm | `SW-QUOTA-WEEKLY` Внутреннее ревью предложения по недельной квоте | `cl4uneck` | `openai/gpt-6.1-terra` (`medium`) | 0m | code-reviewer | $0.00 |
| 2026-12-11 | swarm | `SW-PR-REVIEW-IMPL` Реализация #212 + вариант C #182/#248/#249 | `cl4uneck` | `openai/gpt-6.2-sol` (`medium`) | 6m | build-runner, git*, gh*, python*, unittest* | $0.00 |
| 2026-12-11 | swarm | `SW-PARALLEL-TESTS` Реализация #228/#229 + закрытие COUNTER/P1 | `cl4uneck` | `openai/gpt-6.2-sol` (`medium`) | 11m | build-runner, git*, gh*, python*, unittest* | $0.00 |
| 2026-12-11 | swarm | `SW-ORCH-PURE-MANAGER` Реализация #247 (оркестратор — всего лишь менеджер) | `cl4uneck` | `openai/gpt-6.1-terra` (`medium`) | 3m | build-runner, git*, gh*, python*, unittest* | $0.00 |
| 2026-12-11 | swarm | `SW-ORCH-PROVIDER-LAST` Реализация #230/#231 + закрытие COUNTER | `cl4uneck` | `openai/gpt-6.1-terra` (`medium`) | 3m | build-runner, git*, gh*, python*, unittest* | $0.00 |

## 4. Рой

| Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | claim → слияние (медиана) | Токенов на слитую задачу | API-стоимость на слитую задачу |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Serafym-lab` | 10 | 3 | 14 | 3 | 0 | 38m | 0 | $0.00 |
| `cl4uneck` | 9 | 1 | 3 | 1 | 0 | 1h 15m | 0 | $0.00 |
| `o-e-lytvynskyi` | 23 | 10 | 10 | 2 | 0 | 29h 23m | 6 821 438 | $27.56 |
| `serafym-lab` | 0 | 2 | 0 | 0 | 0 | — | — | — |
| `unknown` | 0 | 0 | 1 | 5 | 0 | — | — | — |

---

## Общая сводка проекта

- **Всего сессий / выполнено задач:** `23` сессий / `214` задач
- **Активных майлстоунов:** `2` (M0, swarm) *(лимит параллельности: до 3 майлстоунов, до 3 тасков)*
- **Суммарное активное время работы агентов:** `23h 57m` *(среднее на задачу: `6m`)*
- **Суммарная расчётная стоимость по API (эквивалент):** `$275.63` *(средняя стоимость задачи: `$1.29`; тарифы: `tools/pricing.json`)*
- **Самые популярные модели и `effort`:** `anthropic/claude-sonnet-5-5` (`medium`) — 75 (35%, 10h 11m); `anthropic/claude-opus-5-5` (`high`) — 27 (13%, 3h 47m); `openai/gpt-6.2-sol` (`high`) — 17 (8%, 43m); `openai/gpt-6.2-sol` (`medium`) — 16 (7%, 1h 4m); `anthropic/claude-opus-5-5` (`default`) — 16 (7%, 1h 53m)
- **Вклад контрибьюторов (время / API-$):** `o-e-lytvynskyi`: 20h 8m / $275.63; `Serafym-lab`: 2h 7m / $0.00; `cl4uneck`: 1h 41m / $0.00
- **Использованные ресурсы (`home` vs `external`):** скиллов `9` (`4` external), субагентов `14` (`6` external), тулзов `70` (`52` external)
- **Параллельные тесты (без `fail-fast`):** 19/19 задач (100% параллельно), сьютов пройдено 443/443
- **Рой:** событий `347`, слито задач `16`, claim → слияние: медиана `11h 45m` / p90 `36h 49m`, проиграно гонок `0`, перехватов `0`, возвратов `11`

### Расход токенов (внизу, по контрибьюторам и итого)

- **`o-e-lytvynskyi`:** Input `66 007 712` · Cached `60 210 118` (`91%` cache hit) · Output `2 206 665` · **Total `68 214 377`** *(accuracy: `mixed (exact+est.)`)*
- **`Serafym-lab`:** Input `0` · Cached `0` (`0%` cache hit) · Output `0` · **Total `0`** *(accuracy: `n/a`)*
- **`cl4uneck`:** Input `0` · Cached `0` (`0%` cache hit) · Output `0` · **Total `0`** *(accuracy: `n/a`)*
- **Итого по проекту:** Input **`66 007 712`** · Cached **`60 210 118`** (`91%` cache hit) · Output **`2 206 665`** · **Total `68 214 377`**
<!-- STATS:END -->
