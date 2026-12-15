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
## 📊 Статистика проекта

> Снимок `2026-12-15` · период `2026-12-09 — 2026-12-14` · сессий `79` · автосборка `tools/supervisor_sync.py`

| Сессии | Задачи (уник. / всего) | Активное время | Слито в рое | Цикл claim → merge | API-эквивалент (оценка) |
| --- | --- | --- | --- | --- | --- |
| 79 | 371 / 486 · готово 91% | 33h 28m | 71 · возвраты 28% | 43m · p90 22h 18m | ~$339.74+ (101/486) |

### 👥 Команда и вклад

| Контрибьютор | Сессии | Задачи (уник. / готово) | Активное время | Доля | Рой (слито / ревью / возвраты) | Основная модель | Профиль |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `o-e-lytvynskyi` | 37 | 208 / 256 | 23h 22m | `███████░░░` 70% | 43 / 34 / 14 | claude-sonnet-5.5 | [JSON](logs/contributors/o-e-lytvynskyi.json) |
| `cl4uneck` | 23 | 72 / 72 | 5h 22m | `██░░░░░░░░` 16% | 8 / 56 / 4 | gpt-6.2-sol | [JSON](logs/contributors/cl4uneck.json) |
| `Serafym-lab` | 19 | 108 / 115 | 4h 43m | `█░░░░░░░░░` 14% | 18 / 41 / 11 | gpt-6.2-sol | [JSON](logs/contributors/Serafym-lab.json) |

Доля считается от измеренного времени всех агентов. Уникальные задачи учитываются после завершения. Слияния без профиля в таблице — 2.

### 🎯 Майлстоуны

| Майлстоун | Сессии | Задачи (готово / всего) | Активное время | Доля | Ведущая модель |
| --- | --- | --- | --- | --- | --- |
| swarm | 64 | 417 / 453 | 28h 10m | `████████░░` 84% | claude-sonnet-5.5 |
| M0 | 6 | 16 / 18 | 4h 52m | `█░░░░░░░░░` 15% | claude-opus-5.5 |
| audit | 1 | 1 / 1 | 24m | `░░░░░░░░░░` 1% | gpt-6.3-astra |
| M2 | 4 | 2 / 3 | н/д | н/д | gpt-6.1-sol |
| feedback-proposal | 1 | 0 / 1 | н/д | н/д | gpt-6.3-astra |
| skills-roles | 1 | 0 / 1 | н/д | н/д | gpt-6.2-sol |
| M1b | 2 | 7 / 9 | н/д | н/д | gpt-6.3-astra |

### 🐝 Поток роя и качество

| Показатель | Значение | Детали |
| --- | --- | --- |
| События роя | 2230 | Клеймы 412 · слияния 71 · ревью 132 |
| Возвраты | 43 | 28% открытых PR |
| claim → PR | Медиана 9m | p90 35m · n = 51 |
| PR → 1-е ревью | Медиана 1h 55m | p90 21h 54m · n = 36 |
| ревью → merge | Медиана 4s | p90 54m · n = 62 |
| claim → merge | Медиана 43m | p90 22h 18m · n = 63 |
| needs-human | 6 | 97% слияний без эскалации |
| Конкуренция | Перехваты 4 | Проиграно гонок 28 · очищено stale 212 · групп трений 35 |
| Параллельные тесты | 80/81 (99%) | 2566/2568 наборов пройдено · no-fail-fast 80/81 |
| Остановки сессий | 74 | done 55 · queue-empty 9 · quota 9 · needs-human-only 1 |

### 🤖 Модели, роли и расход токенов

#### Топ моделей

| Модель | Запуски | Активное время | Доля | API-оценка |
| --- | --- | --- | --- | --- |
| `claude-sonnet-5.5` | 102 | 11h 51m | `████░░░░░░` 35% | ~$19.77+ (38/102) |
| `gpt-6.2-sol` | 91 | 4h 27m | `█░░░░░░░░░` 13% | ~$1.45+ (1/91) |
| `claude-opus-5.5` | 78 | 10h 3m | `███░░░░░░░` 30% | ~$318.49+ (61/78) |
| `gpt-6.3-astra` | 69 | 28m | `░░░░░░░░░░` 1% | н/д |
| `gpt-6.1-terra` | 46 | 39m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.1-sol` | 36 | 1h 28m | `░░░░░░░░░░` 4% | н/д |

#### Топ ролей субагентов

| Роль | Запуски | Активное время | Доля |
| --- | --- | --- | --- |
| `pr-reviewer` | 114 | 6h 16m | `██░░░░░░░░` 19% |
| `code-reviewer` | 64 | 3h 53m | `█░░░░░░░░░` 12% |
| `tool-engineer` | 55 | 6h 42m | `██░░░░░░░░` 20% |
| `researcher` | 53 | 3h 21m | `█░░░░░░░░░` 10% |
| `build-runner` | 49 | 2h 58m | `█░░░░░░░░░` 9% |
| `gameplay-programmer` | 27 | 1h 3m | `░░░░░░░░░░` 3% |

#### Расход токенов

| Контрибьютор | Input | Cached (hit %) | Output | Всего | API-оценка | Покрытие / точность |
| --- | --- | --- | --- | --- | --- | --- |
| `o-e-lytvynskyi` | 69 089 711 | 60 210 118 (95%) | 2 593 176 | 71 682 887 | ~$338.29+ (100/288) | 100/288 · смешанная |
| `cl4uneck` | н/д | н/д | н/д | н/д | н/д | н/д |
| `Serafym-lab` | 885 549 | 828 032 (94%) | 6 289 | 891 838 | ~$1.45+ (1/122) | 1/122 · оценка |
| **Итого** | 69 975 260 | 61 038 150 (95%) | 2 599 465 | 72 574 725 | ~$339.74+ (101/486) | 101/486 · смешанная |

Покрытие — запуски с данными / все запуски. Для токенов достаточно Input или Output, для hit % нужны Input и Cached. Знак `+` означает неполную оценку API.

### 🖥️ Парк машин

| Машина | ОС / Arch | CPU / RAM | Unity-слоты | Статус |
| --- | --- | --- | --- | --- |
| o-mac | macOS 27.0.1 / arm64 | Apple M4 Pro / 24 ГБ | 2 | Опись 2026-12-09 |
| s-mac | macOS 27.0.1 / arm64 | Apple M4 Pro / 24 ГБ | 2 | Опись 2026-12-11 |
| c-win | Windows 10 Домашняя / AMD64 | Intel Core i5-9400F / 16 ГБ | 1 | Опись 2026-12-13 |

<details><summary><b>🛠️ Реестр инструментов, скиллов и ролей</b> (123)</summary>

#### Скиллы

| Название | Источник | Использования | Участники | Последняя дата |
| --- | --- | --- | --- | --- |
| `continue-work` | `home` | 81 | 2 | 2026-12-14 |
| `pig-game-project` | `home` | 58 | 1 | 2026-12-14 |
| `parallel-qa-run` | `home` | 36 | 2 | 2026-12-14 |
| `orchestration-audit` | `home` | 28 | 2 | 2026-12-14 |
| `workflow-authoring` | `home` | 22 | 1 | 2026-12-11 |
| `library-maintenance` | `home` | 8 | 2 | 2026-12-14 |
| `unity-safe-edit` | `home` | 7 | 1 | 2026-12-14 |
| `task-delegation` | `home` | 4 | 2 | 2026-12-11 |
| `localization` | `home` | 3 | 2 | 2026-12-14 |
| `model-prop` | `home` | 3 | 1 | 2026-12-14 |
| `t3-delegation` | `external` | 3 | 1 | 2026-12-14 |
| `machine-inventory` | `home` | 2 | 2 | 2026-12-12 |
| `t3-hand-in-pr` | `external` | 2 | 1 | 2026-12-14 |
| `checkpoint-handoff` | `home` | 1 | 1 | 2026-12-09 |
| `milestone-kickoff` | `home` | 1 | 1 | 2026-12-09 |
| `skill-creator` | `external` | 1 | 1 | 2026-12-14 |
| `t3-checkpoint-handoff` | `external` | 1 | 1 | 2026-12-12 |

#### Субагенты

| Название | Источник | Использования | Участники | Последняя дата |
| --- | --- | --- | --- | --- |
| `pr-reviewer` | `home` | 114 | 3 | 2026-12-14 |
| `code-reviewer` | `home` | 67 | 3 | 2026-12-12 |
| `tool-engineer` | `home` | 55 | 2 | 2026-12-14 |
| `researcher` | `home` | 54 | 3 | 2026-12-14 |
| `build-runner` | `home` | 52 | 3 | 2026-12-14 |
| `gameplay-programmer` | `home` | 27 | 3 | 2026-12-14 |
| `game-designer` | `home` | 25 | 3 | 2026-12-14 |
| `qa-tester` | `home` | 22 | 3 | 2026-12-14 |
| `library-supervisor` | `home` | 21 | 3 | 2026-12-14 |
| `tech-writer` | `home` | 18 | 1 | 2026-12-14 |
| `debugger` | `home` | 6 | 3 | 2026-12-11 |
| `operational-worker` | `external` | 5 | 1 | 2026-12-14 |
| `level-designer` | `external` | 2 | 1 | 2026-12-14 |
| `netcode-programmer` | `home` | 2 | 2 | 2026-12-14 |
| `recorder` | `external` | 2 | 1 | 2026-12-14 |
| `standalone_runner` | `external` | 2 | 1 | 2026-12-14 |
| `3d-artist` | `home` | 1 | 1 | 2026-12-14 |
| `implementation` | `external` | 1 | 1 | 2026-12-12 |
| `integrator` | `external` | 1 | 1 | 2026-12-14 |
| `research` | `external` | 1 | 1 | 2026-12-14 |
| `tech-artist` | `home` | 1 | 1 | 2026-12-14 |
| `ui-ux-programmer` | `home` | 1 | 1 | 2026-12-14 |
| `worker` | `external` | 1 | 1 | 2026-12-14 |

#### Инструменты

| Название | Источник | Использования | Участники | Последняя дата |
| --- | --- | --- | --- | --- |
| `git` | `external` | 181 | 3 | 2026-12-14 |
| `gh` | `external` | 144 | 3 | 2026-12-14 |
| `bash` | `external` | 85 | 2 | 2026-12-12 |
| `python` | `external` | 61 | 3 | 2026-12-14 |
| `tools/parallel_test_runner.py` | `home` | 58 | 3 | 2026-12-14 |
| `read` | `external` | 52 | 1 | 2026-12-12 |
| `tools/swarm_claim.py` | `home` | 48 | 2 | 2026-12-14 |
| `tools/swarm_queue.py` | `home` | 42 | 2 | 2026-12-14 |
| `edit` | `external` | 37 | 1 | 2026-12-12 |
| `write` | `external` | 37 | 1 | 2026-12-10 |
| `tools/log_session.py` | `home` | 34 | 3 | 2026-12-14 |
| `tools/t3_limits.py` | `home` | 31 | 1 | 2026-12-14 |
| `rg` | `external` | 27 | 2 | 2026-12-14 |
| `tools/supervisor_sync.py` | `home` | 27 | 3 | 2026-12-14 |
| `unittest` | `external` | 26 | 3 | 2026-12-14 |
| `dotnet` | `external` | 19 | 2 | 2026-12-14 |
| `tools/merge` | `home` | 17 | 2 | 2026-12-11 |
| `tools/swarm_seed.py` | `home` | 16 | 1 | 2026-12-14 |
| `tools/check` | `home` | 15 | 1 | 2026-12-14 |
| `tools/unity_meta_check.py` | `home` | 15 | 2 | 2026-12-14 |
| `tools/install-agent-guards` | `home` | 13 | 2 | 2026-12-14 |
| `websearch` | `external` | 7 | 1 | 2026-12-12 |
| `jq` | `external` | 6 | 2 | 2026-12-14 |
| `merge_inventory.py` | `home` | 5 | 2 | 2026-12-14 |
| `curl` | `external` | 4 | 2 | 2026-12-12 |
| `tools/checks/unity_gate.py` | `home` | 4 | 1 | 2026-12-14 |
| `blender` | `external` | 3 | 2 | 2026-12-14 |
| `ps` | `external` | 3 | 1 | 2026-12-14 |
| `tools/timer.py` | `home` | 3 | 1 | 2026-12-11 |
| `unity` | `external` | 3 | 2 | 2026-12-14 |
| `cmp` | `external` | 2 | 1 | 2026-12-11 |
| `exec_command` | `external` | 2 | 1 | 2026-12-11 |
| `grep` | `external` | 2 | 1 | 2026-12-12 |
| `merge.py` | `external` | 2 | 2 | 2026-12-11 |
| `pull_request_read` | `external` | 2 | 2 | 2026-12-14 |
| `pytest` | `external` | 2 | 2 | 2026-12-14 |
| `read_issue` | `external` | 2 | 1 | 2026-12-14 |
| `sysctl` | `external` | 2 | 1 | 2026-12-14 |
| `tools/harness/run_gate.py` | `home` | 2 | 2 | 2026-12-14 |
| `tools/log_trim.py` | `home` | 2 | 1 | 2026-12-14 |
| `tools/migrate/migrate_toolkit.py` | `home` | 2 | 1 | 2026-12-13 |
| `tools/recount/m3_fork.py` | `home` | 2 | 1 | 2026-12-14 |
| `tools/unity_slot.py` | `home` | 2 | 1 | 2026-12-14 |
| `unity_slots.py` | `home` | 2 | 1 | 2026-12-14 |
| `webfetch` | `external` | 2 | 1 | 2026-12-10 |
| `actionlint` | `external` | 1 | 1 | 2026-12-13 |
| `apply_patch` | `external` | 1 | 1 | 2026-12-14 |
| `check_all.sh` | `external` | 1 | 1 | 2026-12-11 |
| `comment_on_issue` | `external` | 1 | 1 | 2026-12-14 |
| `depth` | `external` | 1 | 1 | 2026-12-14 |
| `df` | `external` | 1 | 1 | 2026-12-14 |
| `functions.exec` | `external` | 1 | 1 | 2026-12-10 |
| `guard_bash` | `external` | 1 | 1 | 2026-12-11 |
| `lsof` | `external` | 1 | 1 | 2026-12-14 |
| `machine-inventory` | `external` | 1 | 1 | 2026-12-14 |
| `main_audit.py` | `external` | 1 | 1 | 2026-12-10 |
| `memory_pressure` | `external` | 1 | 1 | 2026-12-14 |
| `merge-queue` | `external` | 1 | 1 | 2026-12-14 |
| `mine` | `external` | 1 | 1 | 2026-12-14 |
| `next` | `external` | 1 | 1 | 2026-12-14 |
| `nl` | `external` | 1 | 1 | 2026-12-14 |
| `npm` | `external` | 1 | 1 | 2026-12-11 |
| `quota_check` | `external` | 1 | 1 | 2026-12-11 |
| `review-queue` | `external` | 1 | 1 | 2026-12-14 |
| `set_issue_state` | `external` | 1 | 1 | 2026-12-14 |
| `shasum` | `external` | 1 | 1 | 2026-12-14 |
| `sips` | `external` | 1 | 1 | 2026-12-11 |
| `swarm_lib.emit_event` | `external` | 1 | 1 | 2026-12-14 |
| `system-readonly` | `external` | 1 | 1 | 2026-12-14 |
| `t3_thread_read` | `external` | 1 | 1 | 2026-12-10 |
| `tools/assets/checks/glb_lint.py` | `home` | 1 | 1 | 2026-12-14 |
| `tools/assets/checks/gltf_validate.js` | `home` | 1 | 1 | 2026-12-14 |
| `tools/content/lint_content.py` | `home` | 1 | 1 | 2026-12-14 |
| `tools/harness/stop_gate.py` | `home` | 1 | 1 | 2026-12-13 |
| `tools/swarm_github_setup.py` | `home` | 1 | 1 | 2026-12-09 |
| `tools/swarm_stats.py` | `home` | 1 | 1 | 2026-12-11 |
| `tools/t3_route.py` | `home` | 1 | 1 | 2026-12-14 |
| `tools/worktree_guard.py` | `home` | 1 | 1 | 2026-12-12 |
| `uv` | `external` | 1 | 1 | 2026-12-11 |
| `vm_stat` | `external` | 1 | 1 | 2026-12-14 |
| `web` | `external` | 1 | 1 | 2026-12-10 |
| `whoami.py` | `home` | 1 | 1 | 2026-12-12 |
| `write_stdin` | `external` | 1 | 1 | 2026-12-11 |

</details>

<details><summary><b>📋 Последние 30 задач и запусков</b> (из 486)</summary>

Внутри одной даты записи идут в обратном порядке чтения журналов. Время запуска в них не указано.

| Дата | Задача | Статус | Автор | Модель (effort) | Время | Ресурсы | API-оценка |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-14 | `SW-SYNC-LOGS-S` Проверить worktrees, доопубликовать логи Serafym-lab и пере… | ✅ `done` | Serafym-lab | `gpt-6.1-sol` (`medium`) | — | library-maintenance, library-supervisor, tools/supervisor_sync.py, tools/parallel_test_runner.py +2 | н/д |
| 2026-12-14 | `M2-QA-SOCKET-ROTATIONS` Инварианты поворота сокетов модулей M2 | ✅ `done` | Serafym-lab | `gpt-6.1-sol` (`high`) | — | pig-game-project, parallel-qa-run, qa-tester, dotnet +4 | н/д |
| 2026-12-14 | `A8` Недельные артефакты и независимый пересчёт #40 | ⚠️ `partial` | Serafym-lab | `gpt-6.1-sol` (`high`) | — | pig-game-project, parallel-qa-run, orchestration-audit, qa-tester +3 | н/д |
| 2026-12-14 | `SW-ZONES-FU` Изоляция live_cache на каждую карточку в unblock --apply | ✅ `done` | Serafym-lab | `gpt-6.1-sol` (`medium`) | — | pig-game-project, parallel-qa-run, orchestration-audit, gameplay-programmer +1 | н/д |
| 2026-12-14 | `SW-ZONES-FU` Изоляция live_cache на каждую карточку в unblock --apply | ✅ `done` | Serafym-lab | `gpt-6.1-sol` (`medium`) | — | pig-game-project, parallel-qa-run, orchestration-audit, gameplay-programmer +1 | н/д |
| 2026-12-14 | `SW-ZONES-FU` Изоляция live_cache на каждую карточку в unblock --apply | ⚠️ `partial` | Serafym-lab | `gpt-6.1-sol` (`medium`) | — | pig-game-project, parallel-qa-run, orchestration-audit, gameplay-programmer +1 | н/д |
| 2026-12-14 | `REVIEW-893` Review PR dev#893 | ✅ `done` | Serafym-lab | `gpt-6.1-sol` (`medium`) | — | pr-reviewer | н/д |
| 2026-12-14 | `M3-CONTENT-JOURNAL-WELDED-NOTICE` Двуязычная запись журнала о заваренном лазе перед G2 (#884) | ✅ `done` | Serafym-lab | `qoder/efficient` (`default`) | — | localization, game-designer | н/д |
| 2026-12-14 | `C5.2` Unity PlayMode gate on s-mac | ⚠️ `partial` | Serafym-lab | `gpt-6.2-sol` (`high`) | — | pig-game-project, orchestration-audit, netcode-programmer, unity +3 | н/д |
| 2026-12-14 | `FIX-MAIN-L1-BASE-POOL` Fix L1 base pool exclusions (#815) | ✅ `done` | Serafym-lab | `gpt-6.1-sol` (`medium`) | — | pig-game-project, gameplay-programmer, dotnet, tools/parallel_test_runner.py +1 | н/д |
| 2026-12-14 | `B6.1` Переиспользуемый контракт IWorldQuery на GridWorldQuery | ✅ `done` | Serafym-lab | `gpt-6.2-sol` (`medium`) | — | pig-game-project, parallel-qa-run, qa-tester | н/д |
| 2026-12-14 | `A7.1` CI npm ci: подтверждение полного выполнения #529 | ✅ `done` | Serafym-lab | `gpt-6.1-sol` (`medium`) | — | pig-game-project, build-runner, gh, git +2 | н/д |
| 2026-12-14 | `SW-SYNC-LOGS-O` Проверить worktrees, доопубликовать логи o-e-lytvynskyi и п… | ✅ `done` | o-e-lytvynskyi | `claude-opus-5.5` (`medium`) | — | library-maintenance, library-supervisor, tools/supervisor_sync.py, tools/parallel_test_runner.py +1 | н/д |
| 2026-12-14 | `SWARM-QUEUE-2026-12-15` Standalone queue review after merges #1139 and #1140 | ✅ `done` | o-e-lytvynskyi | `gpt-6-luna` (`low`) | 5m | library-maintenance, continue-work, library-supervisor, tools/t3_limits.py +2 | н/д |
| 2026-12-14 | `ЗР-15.1-qa-526` Приёмка #526: обе ветки развилки | ✅ `done` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | continue-work, parallel-qa-run, qa-tester, dotnet +2 | н/д |
| 2026-12-14 | `M3-QA-SAVE-ROUNDTRIP-HASH` QA приёмка #1033 | ⚠️ `blocked` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | continue-work, parallel-qa-run, qa-tester | н/д |
| 2026-12-14 | `M3-QA-SAVE-BROKEN-FILES` QA приёмка #1032 | ✅ `done` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | continue-work, parallel-qa-run, qa-tester | н/д |
| 2026-12-14 | `M3-CONTENT-MODULE-VARIATIONS` Проверка eligibility #711 | ⚠️ `blocked` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | continue-work, parallel-qa-run, level-designer | н/д |
| 2026-12-14 | `library-supervisor-standalone-runner` Обновить очередь после слияния PR #1141 | ✅ `done` | o-e-lytvynskyi | `gpt-6-luna` (`low`) | 5m | continue-work, library-supervisor, tools/t3_limits.py, tools/swarm_queue.py +3 | н/д |
| 2026-12-14 | `QA-1131-FOLLOWUP` Проверка основания follow-up сохранений | ✅ `done` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | continue-work, tool-engineer, git, gh +1 | н/д |
| 2026-12-14 | `QA-ACCEPT-1032-1033` Интеграционная приёмка #1032 и #1033 | ⚠️ `blocked` | o-e-lytvynskyi | `gpt-6.3-astra` (`medium`) | — | continue-work, parallel-qa-run, qa-tester, tools/t3_limits.py +2 | н/д |
| 2026-12-14 | `526` QA standalone_runner ЗР-15.1 | ⚠️ `blocked` | o-e-lytvynskyi | `gpt-6-luna` (`medium`) | — | continue-work, parallel-qa-run, qa-tester, tools/t3_limits.py +1 | н/д |
| 2026-12-14 | `ЗР-07` Частичные замеры Unity и CI | 🔄 `in_review` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | build-runner | н/д |
| 2026-12-14 | `swarm-event-reconcile-74-220045` Сверка и перенос исторического swarm_event | ✅ `done` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | library-maintenance, library-supervisor, swarm_lib.emit_event, tools/log_session.py +1 | н/д |
| 2026-12-14 | `queue-review` Проверка очереди и roadmap | ✅ `done` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | continue-work, library-maintenance, library-supervisor, tools/t3_limits.py +2 | н/д |
| 2026-12-14 | `SW-LOG-PATH-AUDIT-74` Сверка альтернативного журнала и восстановление NO-GO #74 | ✅ `done` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | continue-work, library-maintenance, library-supervisor, tools/t3_limits.py +2 | н/д |
| 2026-12-14 | `ЗР-07` ЗР-07: preflight локального Unity-гейта — NO-GO | ❌ `no_go` | o-e-lytvynskyi | `gpt-6-luna` (`medium`) | — | continue-work, unity-safe-edit, build-runner, tools/install-agent-guards | н/д |
| 2026-12-14 | `CONTINUE-WORK-2026-12-14` Операционный снимок continue-work | ✅ `done` | o-e-lytvynskyi | `gpt-6-luna` (`low`) | 3m | continue-work, library-supervisor, tools/t3_limits.py, tools/install-agent-guards +9 | н/д |
| 2026-12-14 | `M3-ART-MODULE-ALT-GREYBOX` Девять пар альтернативных серых модулей и коллизий | ✅ `done` | o-e-lytvynskyi | `gpt-6.3-astra` (`high`) | — | continue-work, model-prop, 3d-artist, tools/swarm_claim.py +7 | н/д |
| 2026-12-14 | `74` Read-only сбор доказательств ЗР-07: Library и Actions run 4… | ✅ `done` | o-e-lytvynskyi | `gpt-6-luna` (`medium`) | — | build-runner, gh, python | н/д |

</details>

<details><summary><b>📊 Полная аналитика: модели, роли, статусы, эффективность роя и трения</b></summary>

#### Все модели

| Модель | Запуски | Активное время | Доля | API-оценка |
| --- | --- | --- | --- | --- |
| `claude-sonnet-5.5` | 102 | 11h 51m | `████░░░░░░` 35% | ~$19.77+ (38/102) |
| `gpt-6.2-sol` | 91 | 4h 27m | `█░░░░░░░░░` 13% | ~$1.45+ (1/91) |
| `claude-opus-5.5` | 78 | 10h 3m | `███░░░░░░░` 30% | ~$318.49+ (61/78) |
| `gpt-6.3-astra` | 69 | 28m | `░░░░░░░░░░` 1% | н/д |
| `gpt-6.1-terra` | 46 | 39m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.1-sol` | 36 | 1h 28m | `░░░░░░░░░░` 4% | н/д |
| `gpt-6-luna` | 21 | 33m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.2-astra` | 10 | 23m | `░░░░░░░░░░` 1% | н/д |
| `mistral/zai-glm-5-3-flash-vibe-free` | 7 | 15m | `░░░░░░░░░░` 1% | н/д |
| `opencode/deepseek-v4.1-flash-free` | 6 | 15m | `░░░░░░░░░░` 1% | н/д |
| `deepseek-v4.1-flash-1017` | 5 | 29m | `░░░░░░░░░░` 1% | н/д |
| `gemini-4-hydrogen` | 5 | 12m | `░░░░░░░░░░` 1% | н/д |
| `claude-fable-5.2` | 3 | 1h 57m | `█░░░░░░░░░` 6% | н/д |
| `qoder/efficient` | 3 | 16m | `░░░░░░░░░░` 1% | н/д |
| `claude-haiku-5.5` | 2 | 33s | `░░░░░░░░░░` <1% | ~$0.04+ (1/2) |
| `gemini-4-neon` | 1 | н/д | н/д | н/д |
| `openrouter/meta/muse-ember-1.1:free` | 1 | 5m | `░░░░░░░░░░` <1% | н/д |

#### Все роли субагентов

| Роль | Запуски | Активное время | Доля |
| --- | --- | --- | --- |
| `pr-reviewer` | 114 | 6h 16m | `██░░░░░░░░` 19% |
| `code-reviewer` | 64 | 3h 53m | `█░░░░░░░░░` 12% |
| `tool-engineer` | 55 | 6h 42m | `██░░░░░░░░` 20% |
| `researcher` | 53 | 3h 21m | `█░░░░░░░░░` 10% |
| `build-runner` | 49 | 2h 58m | `█░░░░░░░░░` 9% |
| `gameplay-programmer` | 27 | 1h 3m | `░░░░░░░░░░` 3% |
| `game-designer` | 25 | 51m | `░░░░░░░░░░` 3% |
| `library-supervisor` | 21 | 20m | `░░░░░░░░░░` 1% |
| `qa-tester` | 21 | 23m | `░░░░░░░░░░` 1% |
| `tech-writer` | 18 | 1h 18m | `░░░░░░░░░░` 4% |
| `debugger` | 5 | 30m | `░░░░░░░░░░` 2% |
| `operational-worker` | 5 | н/д | н/д |
| `standalone_runner` | 3 | н/д | н/д |
| `level-designer` | 2 | н/д | н/д |
| `netcode-programmer` | 2 | н/д | н/д |
| `3d-artist` | 1 | н/д | н/д |
| `implementation` | 1 | 2m | `░░░░░░░░░░` <1% |
| `integrator` | 1 | н/д | н/д |
| `recorder` | 1 | н/д | н/д |
| `research` | 1 | н/д | н/д |
| `tech-artist` | 1 | н/д | н/д |
| `ui-ux-programmer` | 1 | н/д | н/д |

#### Статусы задач

| Статус | Записи | Доля |
| --- | --- | --- |
| done | 443 | 91% |
| in_review | 13 | 3% |
| in_progress | 10 | 2% |
| partial | 7 | 1% |
| blocked | 7 | 1% |
| cancelled | 2 | <1% |
| declined | 1 | <1% |
| skipped | 1 | <1% |
| preflight | 1 | <1% |
| no_go | 1 | <1% |

Уникальность считаем по завершённым `task_id` без учёта регистра. Ревью и доработки с отдельным ID считаются отдельно.

Среднее время на завершённую запись — `5m` (измерено 313/443).

Средняя стоимость запуска с известной стоимостью — `$3.36` (101/486, точных 21, оценочных 80). Тарифы в `tools/pricing.json`.

#### Эффективность роя

Токены и API за сессии роя делим на число слияний участника. В скобках указано покрытие запусков.

| Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | Медиана цикла | Токены / задачу | API / задачу |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `Serafym-lab` | 170 | 18 | 41 | 11 | 1 | 2h 7m | 49 547 (1/122) | ~$0.08+ (1/122) |
| `alice` | 6 | 2 | 0 | 2 | 0 | 20h 59m | н/д | н/д |
| `bob` | 1 | 0 | 0 | 0 | 2 | — | н/д | н/д |
| `carol` | 1 | 0 | 0 | 0 | 1 | — | н/д | н/д |
| `cl4uneck` | 37 | 8 | 56 | 4 | 0 | 4h 36m | н/д | н/д |
| `o-e-lytvynskyi` | 197 | 43 | 34 | 14 | 0 | 32m | 1 667 044 (100/287) | ~$7.87+ (100/287) |
| `unknown` | 0 | 0 | 1 | 12 | 0 | — | н/д | н/д |

#### Частые трения

| Тип | Где | События | Сессии | Минуты | Последний случай |
| --- | --- | --- | --- | --- | --- |
| rule | file_zone_conflict | 7 | 6 | 47 | #291: зона tools/swarm_queue.py блокирует #304 (prio 1) до слияния PR… |
| tool | tools/log_session.py | 5 | 5 | 15 | init создал неотслеживаемый JSON в основном checkout main и заблокиро… |
| skill | .agents/skills/continue-work/SKILL.md | 4 | 4 | 18 | шаг 1.8: log_session.py init из основного checkout кладёт лог в logs/… |
| env | tools/install-agent-guards | 2 | 2 | 4 | Codex subagents running install-agent-guards --check inside old-branc… |
| tool | tools/worktree_guard.py | 2 | 2 | 15 | Path.write_text(..., newline="\n") breaks macOS system python3 3.9.6… |
| tool | .claude/hooks/guard.sh | 2 | 1 | 8 | хук блокирует составную команду, где git push origin task/... стоит р… |
| tool | tools/merge | 2 | 2 | 7 | base#33: одобренный K0 не сливается из-за расхождения префикса модели… |
| env | tools/t3_limits.py | 2 | 2 | 6 | На Windows кеш T3 Code лежит в D:\т3коде\caches, а antigravity не пиш… |
| rule | tools/swarm_config.json | 1 | 1 | 30 | Пределы 5 PR и 3 клейма остановили взятие задач, когда ревьюить было… |
| tool | tests/test_merge.py | 1 | 1 | 21 | tools/merge --full-gate timed out at 1200s on Windows solely on test_… |

лимиты параллельности по `tools/swarm_config.json`: майлстоуны: без предела (снят); таски на участника: без предела (снят); до 6 субагентов на сессию; открытые PR на участника: без предела (снят); см. `docs/swarm/calibration.md`

</details>
<!-- STATS:END -->
