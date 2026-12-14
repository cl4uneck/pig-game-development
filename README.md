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
| `o-e-lytvynskyi` | 260 / 233 / 187 | M0, M2, swarm | 23h 20m | 70% | `anthropic/claude-sonnet-5-5` (`medium`) | $338.29+ (100/260) | [o-e-lytvynskyi.json](logs/contributors/o-e-lytvynskyi.json) |
| `cl4uneck` | 76 / 72 / 72 | M0, audit, feedback-proposal, skills-roles, swarm | 5h 22m | 16% | `openai/gpt-6.1-terra` (`medium`) | н/д | [cl4uneck.json](logs/contributors/cl4uneck.json) |
| `Serafym-lab` | 122 / 115 / 108 | M0, M2, swarm | 4h 43m | 14% | `openai/gpt-6.2-sol` (`high`) | $1.45+ (1/122) | [Serafym-lab.json](logs/contributors/Serafym-lab.json) |

## 2. Использованные скиллы, субагенты и тулзы

| Категория | Название | Происхождение | Использований | Контрибьюторов | Последнее использование |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `tool` | `git` | `external` | 172 | 3 | 2026-12-14 |
| `tool` | `gh` | `external` | 132 | 3 | 2026-12-14 |
| `subagent` | `pr-reviewer` | `home` | 113 | 3 | 2026-12-14 |
| `tool` | `Bash` | `external` | 82 | 1 | 2026-12-12 |
| `skill` | `continue-work` | `home` | 71 | 2 | 2026-12-14 |
| `subagent` | `code-reviewer` | `home` | 67 | 3 | 2026-12-12 |
| `skill` | `pig-game-project` | `external` | 58 | 1 | 2026-12-14 |
| `subagent` | `researcher` | `home` | 52 | 3 | 2026-12-14 |
| `tool` | `Read` | `external` | 52 | 1 | 2026-12-12 |
| `subagent` | `build-runner` | `home` | 50 | 3 | 2026-12-14 |
| `tool` | `Edit` | `external` | 37 | 1 | 2026-12-12 |
| `tool` | `Write` | `external` | 37 | 1 | 2026-12-10 |
| `tool` | `python3` | `external` | 37 | 2 | 2026-12-14 |
| `skill` | `parallel-qa-run` | `home` | 33 | 2 | 2026-12-14 |
| `tool` | `parallel_test_runner.py` | `home` | 33 | 3 | 2026-12-14 |
| `tool` | `swarm_queue.py` | `home` | 30 | 2 | 2026-12-14 |
| `skill` | `orchestration-audit` | `home` | 28 | 2 | 2026-12-14 |
| `subagent` | `tool-engineer` | `home` | 27 | 1 | 2026-12-14 |
| `tool` | `unittest` | `external` | 26 | 3 | 2026-12-14 |
| `subagent` | `gameplay-programmer` | `home` | 25 | 3 | 2026-12-14 |
| `tool` | `swarm_claim.py` | `home` | 25 | 2 | 2026-12-14 |
| `tool` | `rg` | `external` | 24 | 2 | 2026-12-14 |
| `skill` | `workflow-authoring` | `external` | 22 | 1 | 2026-12-11 |
| `subagent` | `game-designer` | `home` | 22 | 3 | 2026-12-14 |
| `tool` | `log_session.py` | `home` | 21 | 3 | 2026-12-14 |
| `subagent` | `library-supervisor` | `home` | 20 | 3 | 2026-12-14 |
| `subagent` | `qa-tester` | `home` | 18 | 3 | 2026-12-14 |
| `tool` | `parallel_test_runner` | `external` | 16 | 2 | 2026-12-14 |
| `tool` | `tools/merge --dry-run` | `external` | 16 | 1 | 2026-12-11 |
| `subagent` | `tech-writer` | `external` | 15 | 1 | 2026-12-12 |
| `tool` | `dotnet` | `external` | 15 | 2 | 2026-12-14 |
| `tool` | `supervisor_sync.py` | `home` | 15 | 3 | 2026-12-14 |
| `tool` | `t3_limits.py` | `home` | 15 | 1 | 2026-12-14 |
| `subagent` | `tooling` | `external` | 14 | 2 | 2026-12-12 |
| `tool` | `python` | `external` | 9 | 2 | 2026-12-13 |
| `tool` | `unity_meta_check.py` | `home` | 9 | 2 | 2026-12-14 |
| `skill` | `library-maintenance` | `home` | 8 | 2 | 2026-12-14 |
| `tool` | `swarm_claim` | `external` | 8 | 2 | 2026-12-14 |
| `tool` | `swarm_seed.py` | `home` | 8 | 1 | 2026-12-14 |
| `tool` | `WebSearch` | `external` | 7 | 1 | 2026-12-12 |
| `tool` | `tools/supervisor_sync.py` | `home` | 7 | 1 | 2026-12-14 |
| `skill` | `unity-safe-edit` | `home` | 6 | 1 | 2026-12-14 |
| `subagent` | `debugger` | `home` | 6 | 3 | 2026-12-11 |
| `tool` | `check.py` | `external` | 6 | 1 | 2026-12-14 |
| `tool` | `jq` | `external` | 6 | 2 | 2026-12-14 |
| `tool` | `tools/swarm_claim.py` | `home` | 6 | 1 | 2026-12-14 |
| `subagent` | `operational-worker` | `external` | 5 | 1 | 2026-12-14 |
| `tool` | `Python` | `external` | 5 | 1 | 2026-12-11 |
| `tool` | `install-agent-guards` | `home` | 5 | 2 | 2026-12-14 |
| `skill` | `task-delegation` | `home` | 4 | 2 | 2026-12-11 |
| `tool` | `Python 3` | `external` | 4 | 1 | 2026-12-11 |
| `tool` | `check` | `external` | 4 | 1 | 2026-12-14 |
| `tool` | `curl` | `external` | 4 | 2 | 2026-12-12 |
| `tool` | `t3_limits` | `external` | 4 | 1 | 2026-12-14 |
| `tool` | `tools/log_session.py` | `home` | 4 | 1 | 2026-12-14 |
| `tool` | `tools/parallel_test_runner.py` | `home` | 4 | 1 | 2026-12-14 |
| `skill` | `localization` | `home` | 3 | 2 | 2026-12-14 |
| `skill` | `model-prop` | `home` | 3 | 1 | 2026-12-14 |
| `skill` | `t3-delegation` | `external` | 3 | 1 | 2026-12-14 |
| `subagent` | `tools-engineer` | `external` | 3 | 1 | 2026-12-13 |
| `tool` | `bash` | `external` | 3 | 2 | 2026-12-11 |
| `tool` | `gh api` | `external` | 3 | 1 | 2026-12-14 |
| `tool` | `merge_inventory.py` | `external` | 3 | 1 | 2026-12-14 |
| `tool` | `ps` | `external` | 3 | 1 | 2026-12-14 |
| `tool` | `python3.12` | `external` | 3 | 1 | 2026-12-11 |
| `tool` | `swarm_queue` | `external` | 3 | 1 | 2026-12-14 |
| `tool` | `tools/t3_limits.py` | `home` | 3 | 1 | 2026-12-14 |
| `tool` | `unity_gate.py` | `external` | 3 | 1 | 2026-12-14 |
| `skill` | `machine-inventory` | `home` | 2 | 2 | 2026-12-12 |
| `skill` | `t3-hand-in-pr` | `external` | 2 | 1 | 2026-12-14 |
| `subagent` | `0` | `external` | 2 | 1 | 2026-12-14 |
| `subagent` | `netcode-programmer` | `home` | 2 | 2 | 2026-12-14 |
| `subagent` | `recorder` | `external` | 2 | 1 | 2026-12-14 |
| `subagent` | `standalone_runner` | `external` | 2 | 1 | 2026-12-14 |
| `subagent` | `tools-programmer` | `external` | 2 | 1 | 2026-12-10 |
| `tool` | `WebFetch` | `external` | 2 | 1 | 2026-12-10 |
| `tool` | `blender` | `external` | 2 | 1 | 2026-12-14 |
| `tool` | `cmp` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `exec_command` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `grep` | `external` | 2 | 1 | 2026-12-12 |
| `tool` | `log_session` | `external` | 2 | 2 | 2026-12-14 |
| `tool` | `merge.py` | `external` | 2 | 2 | 2026-12-11 |
| `tool` | `pull_request_read` | `external` | 2 | 2 | 2026-12-14 |
| `tool` | `pytest` | `external` | 2 | 2 | 2026-12-14 |
| `tool` | `supervisor_sync` | `external` | 2 | 1 | 2026-12-14 |
| `tool` | `swarm_seed` | `external` | 2 | 1 | 2026-12-14 |
| `tool` | `sysctl` | `external` | 2 | 1 | 2026-12-14 |
| `tool` | `tools/swarm_queue.py` | `home` | 2 | 1 | 2026-12-14 |
| `tool` | `unity` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `unity_meta_check` | `external` | 2 | 2 | 2026-12-14 |
| `tool` | `unity_slots.py` | `external` | 2 | 1 | 2026-12-14 |
| `skill` | `checkpoint-handoff` | `home` | 1 | 1 | 2026-12-09 |
| `skill` | `continue-work:home` | `external` | 1 | 1 | 2026-12-11 |
| `skill` | `milestone-kickoff` | `home` | 1 | 1 | 2026-12-09 |
| `skill` | `skill-creator` | `external` | 1 | 1 | 2026-12-14 |
| `skill` | `t3-checkpoint-handoff` | `external` | 1 | 1 | 2026-12-12 |
| `subagent` | `1 test worker: startup guards/inventory checks; no nested agents` | `external` | 1 | 1 | 2026-12-14 |
| `subagent` | `3d-artist` | `home` | 1 | 1 | 2026-12-14 |
| `subagent` | `implementation` | `external` | 1 | 1 | 2026-12-12 |
| `subagent` | `integrator` | `external` | 1 | 1 | 2026-12-14 |
| `subagent` | `level-designer` | `external` | 1 | 1 | 2026-12-14 |
| `subagent` | `tech-artist` | `home` | 1 | 1 | 2026-12-14 |
| `subagent` | `technical-writer` | `external` | 1 | 1 | 2026-12-10 |
| `subagent` | `ui-ux-programmer` | `home` | 1 | 1 | 2026-12-14 |
| `subagent` | `worker` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `Blender` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Python 3.12.16` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Python 3.9.6` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Unity CLI` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `actionlint` | `external` | 1 | 1 | 2026-12-13 |
| `tool` | `check_all.sh` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `comment_on_issue` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `depth` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `df` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `functions.exec` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `gh pr view` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `gh run` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `git fetch` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `glb_lint.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `gltf_validate.js` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `guard_bash` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `install-agent-guards --check; swarm_claim.py heartbeat 74; t3_limits.py --api never (оба модели); vm_stat; sysctl vm.swapusage; pgrep; unity-slot status; git status/rev-parse` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `lint_content.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `log_trim.py` | `home` | 1 | 1 | 2026-12-14 |
| `tool` | `lsof` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `m3_fork.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `machine-inventory` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `main_audit.py` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `memory_pressure` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `merge-queue` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `merge_inventory` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `merge_inventory:home` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `migrate_toolkit` | `external` | 1 | 1 | 2026-12-13 |
| `tool` | `migrate_toolkit.py` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `mine` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `next; log_session.py add-task` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `npm` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `parallel_test_runner:home` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `quota_check` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `read_issue` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `review-queue` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `run_gate` | `external` | 1 | 1 | 2026-12-13 |
| `tool` | `run_gate.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `set_issue_state` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `shasum` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `sips` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `stop_gate` | `external` | 1 | 1 | 2026-12-13 |
| `tool` | `swarm_github_setup.py` | `home` | 1 | 1 | 2026-12-09 |
| `tool` | `swarm_lib.emit_event` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `swarm_queue.py snapshot` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `swarm_stats.py` | `home` | 1 | 1 | 2026-12-11 |
| `tool` | `t3_limits --api never; GitHub read; git status/rev-parse; df/ps; log_session.py add-task` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `t3_route.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `t3_thread_read` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `timer` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `timer.py` | `home` | 1 | 1 | 2026-12-09 |
| `tool` | `tools/check` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `tools/checks/unity_gate.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `tools/install-agent-guards` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `tools/install-agent-guards.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `tools/log_trim.py` | `home` | 1 | 1 | 2026-12-14 |
| `tool` | `tools/merge` | `home` | 1 | 1 | 2026-12-11 |
| `tool` | `tools/recount/m3_fork.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `tools/timer.py` | `home` | 1 | 1 | 2026-12-10 |
| `tool` | `tools/unity_meta_check.py` | `home` | 1 | 1 | 2026-12-14 |
| `tool` | `tools/unity_slot.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `unity_meta_check:home` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `unity_slot.py` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `uv` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `vm_stat` | `external` | 1 | 1 | 2026-12-14 |
| `tool` | `web` | `external` | 1 | 1 | 2026-12-10 |
| `tool` | `whoami.py` | `external` | 1 | 1 | 2026-12-12 |
| `tool` | `worktree_guard.py` | `home` | 1 | 1 | 2026-12-12 |
| `tool` | `write_stdin` | `external` | 1 | 1 | 2026-12-11 |

## 3. Журнал задач и запусков

| Дата | Майлстоун | Задача | Статус | Контрибьютор | Модель (`effort`) | Активное время | Использовано (скиллы / роли / тулзы) | API-стоимость |
| :--- | :---: | :--- | :---: | :--- | :--- | :---: | :--- | :---: |
| 2026-12-14 | swarm | `ЗР-15.1-qa-526` Приёмка #526: обе ветки развилки | `done` | `o-e-lytvynskyi` | `gpt-6.1-terra` (`medium`) | 0m | continue-work, parallel-qa-run, qa-tester, dotnet*, tools/recount/m3_fork.py*, gh* | н/д |
| 2026-12-14 | swarm | `ЗР-07` Preflight ЗР-07: доказательства и eligibility без нагрузок | `preflight` | `o-e-lytvynskyi` | `Codex Luna medium` (`medium`) | 0m | continue-work, build-runner, t3_limits --api never; GitHub read; git status/rev-parse; df/ps; log_session.py add-task* | н/д |
| 2026-12-14 | swarm | `ЗР-07` Бесплатный cloud checks замер, attempt 1 и один rerun | `in_progress` | `o-e-lytvynskyi` | `gpt-6-luna` (`medium`) | 0m | build-runner, gh*, swarm_claim.py, log_session.py | н/д |
| 2026-12-14 | swarm | `ЗР-07` ЗР-07: preflight локального Unity-гейта — NO-GO | `no_go` | `o-e-lytvynskyi` | `gpt-6-luna` (`medium`) | 0m | continue-work, unity-safe-edit, build-runner, install-agent-guards --check; swarm_claim.py heartbeat 74; t3_limits.py --api never (оба модели); vm_stat; sysctl vm.swapusage; pgrep; unity-slot status; git status/rev-parse* | н/д |
| 2026-12-14 | swarm | `ЗР-07` Частичные замеры Unity и CI | `in_review` | `o-e-lytvynskyi` | `gpt-6.1-terra` (`medium`) | 0m | build-runner | н/д |
| 2026-12-14 | swarm | `unblock-after-1130` Разблокировка очереди после merge #1130 | `completed` | `o-e-lytvynskyi` | `Codex Luna low` (`low`) | 0m | continue-work, library-supervisor, swarm_queue.py, log_session.py | н/д |
| 2026-12-14 | swarm | `swarm-event-reconcile-74-220045` Сверка и перенос исторического swarm_event | `completed` | `o-e-lytvynskyi` | `gpt-6.1-terra` (`medium`) | 0m | library-maintenance, library-supervisor, swarm_lib.emit_event*, log_session.py, t3_limits.py | н/д |
| 2026-12-14 | swarm | `revision-113-credits-f79f812` Повторный конфликт #113 после #1018: пересборка титров PR #1110 | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`high`) | 0m | continue-work, parallel-qa-run, unity-safe-edit, gameplay-programmer, git*, gh*, swarm_claim.py, parallel_test_runner.py, unity_gate.py*, unity_meta_check.py, tools/check*, supervisor_sync.py, dotnet* | н/д |
| 2026-12-14 | swarm | `revision-113-128` Проверка возвратов и клеймы #113, #128 | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`medium`) | 0m | continue-work, operational-worker*, swarm_claim.py, swarm_queue.py, gh* | н/д |
| 2026-12-14 | swarm | `revision-1097-c2` PR #1128: не принимать ведущий ноль в schemaVersion | `completed` | `o-e-lytvynskyi` | `openai/gpt-6.3-astra` (`high`) | 0m | gameplay-programmer | н/д |
| 2026-12-14 | swarm | `review-1138` Ревью PR #1138 (2.20, #129) | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`high`) | 0m | continue-work, localization, pr-reviewer, gh*, swarm_queue.py, t3_limits.py, unittest*, check.py* | н/д |
| 2026-12-14 | swarm | `review-1114` Ревью B11 #1114 для #1105 | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`medium`) | 0m | continue-work, pr-reviewer, gh* | н/д |
| 2026-12-14 | swarm | `review-1113` Ревью модели коопа #1113 для #1106 | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`high`) | 0m | continue-work, pr-reviewer, gh* | н/д |
| 2026-12-14 | swarm | `queue-review` Проверка очереди и roadmap | `done` | `o-e-lytvynskyi` | `gpt-6.1-terra` (`medium`) | 0m | continue-work, library-maintenance, library-supervisor, t3_limits*, swarm_queue*, git* | н/д |
| 2026-12-14 | swarm | `queue-post-1128-2110` Срез очереди после #1128 и слияний | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`medium`) | 0m | continue-work, operational-worker*, swarm_queue.py, gh*, t3_limits.py, unity_slots.py*, log_session.py | н/д |
| 2026-12-14 | swarm | `queue-post-1122` Срез очереди после пяти сдач и готовность A6b | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`medium`) | 0m | continue-work, operational-worker*, swarm_queue.py, gh*, jq*, git* | н/д |
| 2026-12-14 | swarm | `queue-post-1112` Сверка очереди после #1112 и готовности рабочих деревьев | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`medium`) | 0m | operational-worker*, swarm_queue.py, gh*, git*, ps* | н/д |
| 2026-12-14 | swarm | `queue-after-merge-1122-2059` Очередь после пяти слияний, приёмка #526 и #1033 | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`medium`) | 0m | continue-work, operational-worker*, swarm_queue.py, gh*, jq* | н/д |
| 2026-12-14 | swarm | `qa-1113-solo-g3` Воспроизведение расхождения соло G3 в #1113 по критерию #1106 | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`high`) | 0m | continue-work, parallel-qa-run, qa-tester, git*, gh*, python3*, log_session.py | н/д |
| 2026-12-14 | swarm | `library-supervisor-standalone-runner` Обновить очередь после слияния PR #1141 | `completed` | `o-e-lytvynskyi` | `gpt-6-luna` (`low`) | 5m | continue-work, 1 test worker: startup guards/inventory checks; no nested agents*, library-supervisor, t3_limits.py, swarm_queue.py, log_session.py, install-agent-guards, machine-inventory* | н/д |
| 2026-12-14 | swarm | `ZR-07-ACTIONS-EVIDENCE-74` Read-only сбор доказательств GitHub Actions для ЗР-07 / #74 | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`medium`) | 0m | continue-work, gh api*, t3_limits.py | н/д |
| 2026-12-14 | swarm | `ZR-07-ACTIONS-EVIDENCE-74` Сверка attempt 2 и заключительный rerun #74 | `completed` | `o-e-lytvynskyi` | `gpt-6-luna` (`medium`) | 0m | build-runner, t3_limits.py, gh api*, gh run*, log_session.py | н/д |
| 2026-12-14 | swarm | `SWARM-QUEUE-SNAPSHOT` Read-only снимок штатной очереди | `completed` | `o-e-lytvynskyi` | `Codex Luna` (`low`) | 0m | 0*, library-supervisor, swarm_queue.py snapshot*, mine*, review-queue*, merge-queue*, check*, depth*, next; log_session.py add-task* | н/д |
| 2026-12-14 | swarm | `SWARM-QUEUE-2026-12-15` Standalone queue review after merges #1139 and #1140 | `completed` | `o-e-lytvynskyi` | `gpt-6-luna` (`low`) | 5m | library-maintenance, continue-work, library-supervisor, tools/t3_limits.py, tools/swarm_queue.py, tools/log_session.py | н/д |
| 2026-12-14 | swarm | `SW-ZONES-FU` Изоляция live_cache на каждую карточку в unblock --apply | `partial` | `Serafym-lab` | `gpt-6.1-sol` (`medium`) | 0m | pig-game-project*, parallel-qa-run, orchestration-audit, gameplay-programmer, parallel_test_runner* | н/д |
| 2026-12-14 | swarm | `SW-ZONES-FU` Изоляция live_cache на каждую карточку в unblock --apply | `completed` | `Serafym-lab` | `gpt-6.1-sol` (`medium`) | 0m | pig-game-project*, parallel-qa-run, orchestration-audit, gameplay-programmer, parallel_test_runner* | н/д |
| 2026-12-14 | swarm | `SW-ZONES-FU` Изоляция live_cache на каждую карточку в unblock --apply | `completed` | `Serafym-lab` | `gpt-6.1-sol` (`medium`) | 0m | pig-game-project*, parallel-qa-run, orchestration-audit, gameplay-programmer, parallel_test_runner* | н/д |
| 2026-12-14 | swarm | `SW-SYNC-LOGS-S` Проверить worktrees, доопубликовать логи Serafym-lab и пересобрать README | `done` | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 0m | library-maintenance, library-supervisor, supervisor_sync.py, parallel_test_runner.py, swarm_claim.py, log_session.py | н/д |
| 2026-12-14 | swarm | `SW-SYNC-LOGS-O` Проверить worktrees, доопубликовать логи o-e-lytvynskyi и пересобрать README | `done` | `o-e-lytvynskyi` | `claude-opus-5-5` (`medium`) | 0m | library-maintenance, library-supervisor, supervisor_sync.py, parallel_test_runner.py, swarm_claim.py | н/д |
| 2026-12-14 | swarm | `SW-SLICE-c88f25` Проверка и нарезка #1115–1120 | `completed` | `o-e-lytvynskyi` | `gpt-6.3-astra` (`medium`) | 0m | continue-work, build-runner, swarm_seed.py, swarm_claim.py, swarm_queue.py | н/д |

## 4. Рой

| Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | claim → слияние (медиана) | Токенов на слитую задачу | API-стоимость на слитую задачу |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Serafym-lab` | 170 | 15 | 41 | 9 | 1 | 2h 7m | 59 456 | $0.10 |
| `alice` | 6 | 2 | 0 | 2 | 0 | 20h 59m | — | — |
| `bob` | 1 | 0 | 0 | 0 | 2 | — | — | — |
| `carol` | 1 | 0 | 0 | 0 | 1 | — | — | — |
| `cl4uneck` | 33 | 8 | 56 | 4 | 0 | 4h 36m | 0 | $0.00 |
| `o-e-lytvynskyi` | 190 | 43 | 34 | 14 | 0 | 32m | 1 667 044 | $7.87 |
| `serafym-lab` | 0 | 3 | 0 | 2 | 0 | — | — | — |
| `unknown` | 0 | 0 | 1 | 12 | 0 | — | — | — |

---

## Общая сводка проекта

- **Снимок на:** `2026-12-14` *(цифры ниже считаются по `logs/sessions/*.json` на эту дату)*
- **Сессий / записей задач (попыток) / завершённых записей / уникальных `task_id` завершённых:** `76` / `458` / `420` / `350` *(завершённая запись: статус `done`, `completed` или `complete`; уникальный `task_id`: ревью и доработки с отдельным id считаются отдельно, одна задача в нескольких сессиях и у нескольких участников считается один раз; статусы записей: done 309, completed 110, in_review 10, in_progress 10, partial 7, blocked 5, cancelled 2, declined 1, complete 1, skipped 1, preflight 1, no_go 1)*
- **Активных майлстоунов:** `6` (M0, M2, audit, feedback-proposal, skills-roles, swarm) *(лимиты параллельности по `tools/swarm_config.json`: майлстоуны: без предела (снят); таски на участника: без предела (снят); до 6 субагентов на сессию; открытые PR на участника: без предела (снят); см. `docs/swarm/calibration.md`)*
- **Суммарное активное время работы агентов:** `33h 26m` *(среднее на завершённую запись: `5m` по 312 записям с измеренным временем из 420)*
- **Суммарная расчётная стоимость по API (эквивалент, только запуски с известной стоимостью):** `$339.74` *(средняя стоимость запуска с известной стоимостью: `$3.36`; стоимость известна у `101` из `458` запусков (`22%`): точных `21`, оценочных `80`, нет данных `357`; тарифы: `tools/pricing.json`)*
- **Самые популярные модели и `effort`:** `anthropic/claude-sonnet-5-5` (`medium`) — 85 (19%, 10h 45m); `openai/gpt-6.2-sol` (`high`) — 47 (10%, 2h 10m); `anthropic/claude-opus-5-5` (`high`) — 42 (9%, 5h 36m); `gpt-6.3-astra` (`medium`) — 32 (7%, 0m); `openai/gpt-6.2-sol` (`medium`) — 24 (5%, 2h 5m)
- **Вклад контрибьюторов (время / API-$):** `o-e-lytvynskyi`: 23h 20m / $338.29+ (100/260); `cl4uneck`: 5h 22m / н/д; `Serafym-lab`: 4h 43m / $1.45+ (1/122)
- **Использованные ресурсы (`home` vs `external`):** скиллов `18` (`7` external), субагентов `28` (`14` external), тулзов `128` (`104` external)
- **Параллельные тесты (без `fail-fast`):** 76/77 задач (99% параллельно), сьютов пройдено 2370/2372
- **Рой:** событий `2184`, слито задач `71`, claim → слияние: медиана `43m` / p90 `22h 18m`, проиграно гонок `28`, перехватов `4`, возвратов `43`

### Расход токенов (внизу, по контрибьюторам и итого)

- **`o-e-lytvynskyi`:** Input `69 089 711` · Cached `60 210 118` (`87%` cache hit) · Output `2 593 176` · **Total `71 682 887`** *(accuracy: `mixed (exact+est.)`)*
- **`cl4uneck`:** Input `0` · Cached `0` (`0%` cache hit) · Output `0` · **Total `0`** *(accuracy: `estimated`)*
- **`Serafym-lab`:** Input `885 549` · Cached `828 032` (`94%` cache hit) · Output `6 289` · **Total `891 838`** *(accuracy: `estimated`)*
- **Итого по проекту:** Input **`69 975 260`** · Cached **`61 038 150`** (`87%` cache hit) · Output **`2 599 465`** · **Total `72 574 725`**
<!-- STATS:END -->
