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

| Контрибьютор | Записей задач / завершено / уникальных `task_id` | Майлстоуны | Активное время агентов | Доля времени | Основная модель (`effort`) | Расчётная стоимость API | Профиль |
| :--- | :---: | :--- | :---: | :---: | :--- | :---: | :--- |
| `o-e-lytvynskyi` | 178 / 167 / 128 | M0, M2, swarm | 23h 5m | 70% | `anthropic/claude-sonnet-5-5` (`medium`) | $338.29+ (100/178) | [o-e-lytvynskyi.json](logs/contributors/o-e-lytvynskyi.json) |
| `cl4uneck` | 74 / 72 / 72 | M0, audit, swarm | 5h 22m | 16% | `openai/gpt-6.1-terra` (`medium`) | н/д | [cl4uneck.json](logs/contributors/cl4uneck.json) |
| `Serafym-lab` | 110 / 106 / 100 | M0, M2, swarm | 4h 43m | 14% | `openai/gpt-6.2-sol` (`high`) | $1.45+ (1/110) | [Serafym-lab.json](logs/contributors/Serafym-lab.json) |

## 2. Использованные скиллы, субагенты и тулзы

| Категория | Название | Происхождение | Использований | Контрибьюторов | Последнее использование |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `tool` | `git` | `external` | 147 | 3 | 2026-12-13 |
| `subagent` | `pr-reviewer` | `home` | 108 | 3 | 2026-12-12 |
| `tool` | `gh` | `external` | 94 | 3 | 2026-12-13 |
| `tool` | `Bash` | `external` | 82 | 1 | 2026-12-12 |
| `subagent` | `code-reviewer` | `home` | 67 | 3 | 2026-12-12 |
| `tool` | `Read` | `external` | 52 | 1 | 2026-12-12 |
| `skill` | `pig-game-project` | `external` | 49 | 1 | 2026-12-13 |
| `subagent` | `researcher` | `home` | 46 | 2 | 2026-12-12 |
| `tool` | `Edit` | `external` | 37 | 1 | 2026-12-12 |
| `tool` | `Write` | `external` | 37 | 1 | 2026-12-10 |
| `tool` | `python3` | `external` | 34 | 2 | 2026-12-12 |
| `subagent` | `build-runner` | `home` | 30 | 3 | 2026-12-13 |
| `tool` | `unittest` | `external` | 25 | 3 | 2026-12-13 |
| `skill` | `orchestration-audit` | `external` | 22 | 1 | 2026-12-13 |
| `skill` | `workflow-authoring` | `external` | 22 | 1 | 2026-12-11 |
| `tool` | `rg` | `external` | 22 | 2 | 2026-12-12 |
| `subagent` | `tool-engineer` | `external` | 21 | 1 | 2026-12-12 |
| `tool` | `parallel_test_runner.py` | `home` | 21 | 3 | 2026-12-14 |
| `subagent` | `game-designer` | `home` | 17 | 3 | 2026-12-12 |
| `tool` | `tools/merge --dry-run` | `external` | 16 | 1 | 2026-12-11 |
| `subagent` | `tech-writer` | `external` | 15 | 1 | 2026-12-12 |
| `subagent` | `tooling` | `external` | 14 | 2 | 2026-12-12 |
| `tool` | `supervisor_sync.py` | `home` | 12 | 3 | 2026-12-14 |
| `subagent` | `gameplay-programmer` | `home` | 9 | 2 | 2026-12-12 |
| `tool` | `python` | `external` | 9 | 2 | 2026-12-13 |
| `tool` | `parallel_test_runner` | `external` | 8 | 2 | 2026-12-13 |
| `subagent` | `library-supervisor` | `home` | 7 | 3 | 2026-12-14 |
| `tool` | `WebSearch` | `external` | 7 | 1 | 2026-12-12 |
| `subagent` | `debugger` | `home` | 6 | 3 | 2026-12-11 |
| `subagent` | `qa-tester` | `home` | 6 | 2 | 2026-12-12 |
| `tool` | `log_session.py` | `home` | 6 | 3 | 2026-12-11 |
| `skill` | `parallel-qa-run` | `home` | 5 | 1 | 2026-12-13 |
| `tool` | `Python` | `external` | 5 | 1 | 2026-12-11 |
| `tool` | `tools/supervisor_sync.py` | `home` | 5 | 1 | 2026-12-11 |
| `skill` | `continue-work` | `home` | 4 | 2 | 2026-12-11 |
| `skill` | `task-delegation` | `home` | 4 | 2 | 2026-12-11 |
| `tool` | `Python 3` | `external` | 4 | 1 | 2026-12-11 |
| `tool` | `curl` | `external` | 4 | 2 | 2026-12-12 |
| `tool` | `swarm_claim.py` | `home` | 4 | 2 | 2026-12-14 |
| `subagent` | `tools-engineer` | `external` | 3 | 1 | 2026-12-13 |
| `tool` | `bash` | `external` | 3 | 2 | 2026-12-11 |
| `tool` | `jq` | `external` | 3 | 1 | 2026-12-11 |
| `tool` | `python3.12` | `external` | 3 | 1 | 2026-12-11 |
| `tool` | `swarm_queue.py` | `home` | 3 | 2 | 2026-12-11 |
| `tool` | `tools/parallel_test_runner.py` | `home` | 3 | 1 | 2026-12-10 |
| `skill` | `machine-inventory` | `home` | 2 | 2 | 2026-12-12 |
| `subagent` | `tools-programmer` | `external` | 2 | 1 | 2026-12-10 |
| `tool` | `WebFetch` | `external` | 2 | 1 | 2026-12-10 |
| `tool` | `cmp` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `exec_command` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `grep` | `external` | 2 | 1 | 2026-12-12 |
| `tool` | `install-agent-guards` | `external` | 2 | 2 | 2026-12-11 |
| `tool` | `merge.py` | `external` | 2 | 2 | 2026-12-11 |
| `tool` | `swarm_claim` | `external` | 2 | 2 | 2026-12-13 |
| `tool` | `swarm_seed.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `t3_limits.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `tools/log_session.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `tools/swarm_claim.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `unity` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `unity_meta_check.py` | `home` | 2 | 2 | 2026-12-11 |
| `skill` | `checkpoint-handoff` | `home` | 1 | 1 | 2026-12-09 |
| `skill` | `continue-work:home` | `external` | 1 | 1 | 2026-12-11 |
| `skill` | `library-maintenance` | `home` | 1 | 1 | 2026-12-14 |
| `skill` | `milestone-kickoff` | `home` | 1 | 1 | 2026-12-09 |
| `skill` | `t3-checkpoint-handoff` | `external` | 1 | 1 | 2026-12-12 |
| `skill` | `t3-delegation` | `external` | 1 | 1 | 2026-12-12 |
| `subagent` | `implementation` | `external` | 1 | 1 | 2026-12-12 |
| `subagent` | `technical-writer` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `Blender` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Python 3.12.16` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Python 3.9.6` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `actionlint` | `external` | 1 | 1 | 2026-12-13 |
| `tool` | `blender` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `check_all.sh` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `functions.exec` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `guard_bash` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `log_session` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `main_audit.py` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `merge_inventory` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `merge_inventory.py` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `merge_inventory:home` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `migrate_toolkit` | `external` | 1 | 1 | 2026-12-13 |
| `tool` | `migrate_toolkit.py` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `npm` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `parallel_test_runner:home` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `pull_request_read` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `pytest` | `external` | 1 | 1 | 2026-12-12 |
| `tool` | `quota_check` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `run_gate` | `external` | 1 | 1 | 2026-12-13 |
| `tool` | `sips` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `stop_gate` | `external` | 1 | 1 | 2026-12-13 |
| `tool` | `swarm_github_setup.py` | `home` | 1 | 1 | 2026-12-09 |
| `tool` | `swarm_seed` | `external` | 1 | 1 | 2026-12-12 |
| `tool` | `swarm_stats.py` | `home` | 1 | 1 | 2026-12-11 |
| `tool` | `t3_limits` | `external` | 1 | 1 | 2026-12-11 |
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
| `tool` | `whoami.py` | `external` | 1 | 1 | 2026-12-12 |
| `tool` | `worktree_guard.py` | `home` | 1 | 1 | 2026-12-12 |
| `tool` | `write_stdin` | `external` | 1 | 1 | 2026-12-11 |

## 3. Журнал задач и запусков

| Дата | Майлстоун | Задача | Статус | Контрибьютор | Модель (`effort`) | Активное время | Использовано (скиллы / роли / тулзы) | API-стоимость |
| :--- | :---: | :--- | :---: | :--- | :--- | :---: | :--- | :---: |
| 2026-12-14 | swarm | `SW-SYNC-LOGS-O` Проверить worktrees, доопубликовать логи o-e-lytvynskyi и пересобрать README | `done` | `o-e-lytvynskyi` | `claude-opus-5-5` (`medium`) | 0m | library-maintenance, library-supervisor, supervisor_sync.py, parallel_test_runner.py, swarm_claim.py | н/д |
| 2026-12-13 | swarm | `ЗР-01.11` Финальное закрытие C-00 | `completed` | `Serafym-lab` | `gpt-6.2-sol` (`high`) | 0m | pig-game-project*, parallel-qa-run, orchestration-audit*, build-runner, run_gate*, stop_gate*, parallel_test_runner*, migrate_toolkit* | н/д |
| 2026-12-13 | M2 | `M5-TRANSITION-500-VERIFY-revision` PR 755: исправления по ревью | `done` | `Serafym-lab` | `gpt-6.1-sol` (`medium`) | 0m | pig-game-project*, parallel-qa-run, build-runner, git*, gh*, unittest*, parallel_test_runner* | н/д |
| 2026-12-13 | M2 | `M4-HERD-LEADER-LOSS-RECOUNT` Пересчёт JSONL случаев потери лидера стада | `in_review` | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 0m | pig-game-project*, parallel-qa-run, build-runner, python*, git*, gh* | н/д |
| 2026-12-13 | swarm | `AUD-REQUIRED-CHECKS` Обязательная проверка ссылок для pig-game-base | `partial` | `Serafym-lab` | `gpt-6.2-sol` (`high`) | 0m | pig-game-project*, parallel-qa-run, orchestration-audit*, tools-engineer*, git*, swarm_claim*, parallel_test_runner*, actionlint* | н/д |
| 2026-12-13 | swarm | `ANALYTICS-01` Система проектной аналитики разработки 180 DAYS | `done` | `cl4uneck` | `antigravity/gemini-4-neon` (`high`) | 0m | — | н/д |
| 2026-12-13 | M2 | `2.20.2-revision` PR #746: исправлены возвраты fact_lint | `done` | `Serafym-lab` | `gpt-6.1-sol` (`medium`) | 0m | build-runner | н/д |
| 2026-12-12 | swarm | `ЗР-01` Шаг 7: M0.md, costs-and-licenses.md, сверка machines.yaml | `done` | `o-e-lytvynskyi` | `anthropic/claude-sonnet-5-5` (`medium`) | 1m | tech-writer*, Bash* | $0.39 |
| 2026-12-12 | swarm | `ЗР-01` Внутреннее ревью шага 7 | `done` | `o-e-lytvynskyi` | `anthropic/claude-opus-5-5` (`medium`) | 7m | code-reviewer, Bash* | $1.21 |
| 2026-12-12 | swarm | `ЗР-01` Seed остатка ЗР-01 и сверка критериев #19 | `done` | `o-e-lytvynskyi` | `anthropic/claude-sonnet-5-5` (`medium`) | 7m | researcher, Bash*, gh*, swarm_seed* | $0.45 |
| 2026-12-12 | swarm | `revision-187` SI-07 #187: ревью 2 — merge main + 3 P1 | `done` | `o-e-lytvynskyi` | `anthropic/claude-opus-5-5` (`medium`) | 15m | tooling*, Bash*, Read* | $1.98 |
| 2026-12-12 | swarm | `review-base-34` Ревью base#34 SW-6-S | `done` | `o-e-lytvynskyi` | `anthropic/claude-opus-5-5` (`medium`) | 1m | pr-reviewer, gh*, git*, grep* | $1.09 |
| 2026-12-12 | swarm | `review-base-33` Ревью base#33 FU-pin-toolchain | `done` | `o-e-lytvynskyi` | `anthropic/claude-opus-5-5` (`medium`) | 1m | pr-reviewer, gh*, git*, rg*, curl* | $1.51 |
| 2026-12-12 | swarm | `impl-256` SI-TESTS-NO-BYTECODE: проверка | `done` | `o-e-lytvynskyi` | `anthropic/claude-sonnet-5-5` (`medium`) | 1m | tooling*, Bash* | $0.15 |
| 2026-12-12 | swarm | `ZR-05-review` Ревью PR dev#288 (ЗР-05) | `done` | `cl4uneck` | `google/gemini-4-hydrogen` (`high`) | 3m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-T3-ROUTING-revision-191` Закрыть четыре P1 по PR #191 | `completed` | `Serafym-lab` | `codex/gpt-6.2-sol` (`medium`) | 3m | pig-game-project*, orchestration-audit*, tools-engineer*, git*, gh*, python3*, pytest* | н/д |
| 2026-12-12 | swarm | `SW-T3-ROUTING-review` Повторное ревью PR dev#191 (SW-T3-ROUTING) | `done` | `cl4uneck` | `openai/gpt-6.2-sol` (`high`) | 5m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-T3-ROUTING` Fix dev#191 P1 | `completed` | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 3m | pig-game-project*, gameplay-programmer, parallel_test_runner.py, supervisor_sync.py | н/д |
| 2026-12-12 | swarm | `SW-SYNC-review` Ревью K0 PR dev#266 (SW-SYNC) | `done` | `cl4uneck` | `openai/gpt-6.1-terra` (`medium`) | 2m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-REVIEW-base35` PR review base35 | `completed` | `cl4uneck` | `openai/gpt-6.2-sol` (`high`) | 0m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-REVIEW-33-266` PR review 33-266 | `completed` | `cl4uneck` | `openai/gpt-6.1-terra` (`medium`) | 0m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-REVIEW-30-22` Review amended PR descriptions 30 and 22 | `completed` | `cl4uneck` | `openai/gpt-6.3-astra` (`high`) | 1m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-REVIEW-280-36` Review K3 audit | `completed` | `cl4uneck` | `openai/gpt-6.3-astra` (`high`) | 0m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-REVIEW-254` Review amended PR descriptions 254 | `completed` | `cl4uneck` | `openai/gpt-6.3-astra` (`high`) | 2m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-REVIEW-253-282` PR review 253-282 | `completed` | `cl4uneck` | `openai/gpt-6.2-sol` (`high`) | 0m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-REVIEW-187` PR review 187 | `completed` | `cl4uneck` | `openai/gpt-6.2-sol` (`high`) | 0m | pr-reviewer | н/д |
| 2026-12-12 | swarm | `SW-REV-247-2` PR review 247 | `completed` | `cl4uneck` | `openai/gpt-6-luna` (`medium`) | 0m | library-supervisor | н/д |
| 2026-12-12 | swarm | `SW-REV-247` Review fixes 247 | `completed` | `cl4uneck` | `deepseek/deepseek-v4-1-flash-1017` (`high`) | 0m | library-supervisor | н/д |
| 2026-12-12 | swarm | `SW-REV-230` Review fixes 230 | `completed` | `cl4uneck` | `deepseek/deepseek-v4-1-flash-1017` (`high`) | 0m | library-supervisor | н/д |
| 2026-12-12 | swarm | `SW-REV-229-1` PR review 229 | `completed` | `cl4uneck` | `openai/gpt-6.1-terra` (`medium`) | 0m | build-runner | н/д |

## 4. Рой

| Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | claim → слияние (медиана) | Токенов на слитую задачу | API-стоимость на слитую задачу |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Serafym-lab` | 77 | 13 | 41 | 9 | 0 | 2h 7m | 68 603 | $0.11 |
| `cl4uneck` | 19 | 8 | 23 | 6 | 0 | 4h 47m | 0 | $0.00 |
| `o-e-lytvynskyi` | 70 | 13 | 34 | 8 | 0 | 12h 51m | 5 514 068 | $26.02 |
| `serafym-lab` | 0 | 3 | 0 | 2 | 0 | — | — | — |
| `unknown` | 0 | 0 | 1 | 12 | 0 | — | — | — |

---

## Общая сводка проекта

- **Снимок на:** `2026-12-14` *(цифры ниже считаются по `logs/sessions/*.json` на эту дату)*
- **Сессий / записей задач (попыток) / завершённых записей / уникальных `task_id` завершённых:** `56` / `362` / `345` / `283` *(завершённая запись: статус `done`, `completed` или `complete`; уникальный `task_id`: ревью и доработки с отдельным id считаются отдельно, одна задача в нескольких сессиях и у нескольких участников считается один раз; статусы записей: done 297, completed 47, in_progress 9, in_review 3, cancelled 2, partial 2, declined 1, complete 1)*
- **Активных майлстоунов:** `4` (M0, M2, audit, swarm) *(лимиты параллельности по `tools/swarm_config.json`: майлстоуны: без предела (снят); таски на участника: без предела (снят); до 6 субагентов на сессию; открытые PR на участника: без предела (снят); см. `docs/swarm/calibration.md`)*
- **Суммарное активное время работы агентов:** `33h 11m` *(среднее на завершённую запись: `5m` по 308 записям с измеренным временем из 345)*
- **Суммарная расчётная стоимость по API (эквивалент, только запуски с известной стоимостью):** `$339.74` *(средняя стоимость запуска с известной стоимостью: `$3.36`; стоимость известна у `101` из `362` запусков (`28%`): точных `21`, оценочных `80`, нет данных `261`; тарифы: `tools/pricing.json`)*
- **Самые популярные модели и `effort`:** `anthropic/claude-sonnet-5-5` (`medium`) — 85 (23%, 10h 45m); `openai/gpt-6.2-sol` (`high`) — 47 (13%, 2h 10m); `anthropic/claude-opus-5-5` (`high`) — 42 (12%, 5h 36m); `openai/gpt-6.2-sol` (`medium`) — 23 (6%, 2h 5m); `openai/gpt-6.1-terra` (`medium`) — 20 (6%, 35m)
- **Вклад контрибьюторов (время / API-$):** `o-e-lytvynskyi`: 23h 5m / $338.29+ (100/178); `cl4uneck`: 5h 22m / н/д; `Serafym-lab`: 4h 43m / $1.45+ (1/110)
- **Использованные ресурсы (`home` vs `external`):** скиллов `13` (`6` external), субагентов `16` (`7` external), тулзов `79` (`60` external)
- **Параллельные тесты (без `fail-fast`):** 50/50 задач (100% параллельно), сьютов пройдено 1153/1155
- **Рой:** событий `1008`, слито задач `37`, claim → слияние: медиана `3h 27m` / p90 `36h 32m`, проиграно гонок `2`, перехватов `0`, возвратов `37`

### Расход токенов (внизу, по контрибьюторам и итого)

- **`o-e-lytvynskyi`:** Input `69 089 711` · Cached `60 210 118` (`87%` cache hit) · Output `2 593 176` · **Total `71 682 887`** *(accuracy: `mixed (exact+est.)`)*
- **`cl4uneck`:** Input `0` · Cached `0` (`0%` cache hit) · Output `0` · **Total `0`** *(accuracy: `estimated`)*
- **`Serafym-lab`:** Input `885 549` · Cached `828 032` (`94%` cache hit) · Output `6 289` · **Total `891 838`** *(accuracy: `estimated`)*
- **Итого по проекту:** Input **`69 975 260`** · Cached **`61 038 150`** (`87%` cache hit) · Output **`2 599 465`** · **Total `72 574 725`**
<!-- STATS:END -->
