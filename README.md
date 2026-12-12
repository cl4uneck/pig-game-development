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
| `o-e-lytvynskyi` | 151 | M0, swarm | 21h 27m | 79% | `anthropic/claude-sonnet-5-5` (`medium`) | $309.23 | [o-e-lytvynskyi.json](logs/contributors/o-e-lytvynskyi.json) |
| `Serafym-lab` | 90 | M0, swarm | 4h 3m | 15% | `openai/gpt-6.2-sol` (`high`) | $1.45 | [Serafym-lab.json](logs/contributors/Serafym-lab.json) |
| `cl4uneck` | 20 | swarm | 1h 41m | 6% | `openai/gpt-6.1-terra` (`medium`) | $0.00 | [cl4uneck.json](logs/contributors/cl4uneck.json) |

## 2. Использованные скиллы, субагенты и тулзы

| Категория | Название | Происхождение | Использований | Контрибьюторов | Последнее использование |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `tool` | `git` | `external` | 132 | 3 | 2026-12-12 |
| `tool` | `gh` | `external` | 87 | 3 | 2026-12-12 |
| `subagent` | `pr-reviewer` | `home` | 66 | 3 | 2026-12-12 |
| `tool` | `Bash` | `external` | 59 | 1 | 2026-12-12 |
| `subagent` | `code-reviewer` | `home` | 56 | 3 | 2026-12-12 |
| `subagent` | `researcher` | `home` | 43 | 2 | 2026-12-12 |
| `tool` | `Read` | `external` | 42 | 1 | 2026-12-12 |
| `tool` | `Write` | `external` | 37 | 1 | 2026-12-10 |
| `tool` | `Edit` | `external` | 35 | 1 | 2026-12-10 |
| `skill` | `pig-game-project` | `external` | 34 | 1 | 2026-12-11 |
| `tool` | `python3` | `external` | 29 | 2 | 2026-12-11 |
| `tool` | `unittest` | `external` | 24 | 3 | 2026-12-11 |
| `skill` | `workflow-authoring` | `external` | 22 | 1 | 2026-12-11 |
| `subagent` | `build-runner` | `home` | 22 | 3 | 2026-12-12 |
| `tool` | `rg` | `external` | 21 | 2 | 2026-12-12 |
| `skill` | `orchestration-audit` | `external` | 19 | 1 | 2026-12-11 |
| `subagent` | `tool-engineer` | `external` | 18 | 1 | 2026-12-10 |
| `tool` | `tools/merge --dry-run` | `external` | 16 | 1 | 2026-12-11 |
| `subagent` | `tech-writer` | `external` | 13 | 1 | 2026-12-10 |
| `subagent` | `game-designer` | `home` | 12 | 2 | 2026-12-11 |
| `tool` | `parallel_test_runner.py` | `home` | 11 | 2 | 2026-12-11 |
| `subagent` | `tooling` | `external` | 10 | 2 | 2026-12-12 |
| `tool` | `python` | `external` | 8 | 1 | 2026-12-11 |
| `tool` | `WebSearch` | `external` | 6 | 1 | 2026-12-10 |
| `tool` | `log_session.py` | `home` | 6 | 3 | 2026-12-11 |
| `subagent` | `debugger` | `home` | 5 | 2 | 2026-12-11 |
| `tool` | `supervisor_sync.py` | `home` | 5 | 2 | 2026-12-11 |
| `tool` | `tools/supervisor_sync.py` | `home` | 5 | 1 | 2026-12-11 |
| `skill` | `continue-work` | `home` | 4 | 2 | 2026-12-11 |
| `tool` | `Python 3` | `external` | 4 | 1 | 2026-12-11 |
| `tool` | `curl` | `external` | 4 | 2 | 2026-12-12 |
| `skill` | `task-delegation` | `home` | 3 | 2 | 2026-12-11 |
| `tool` | `Python` | `external` | 3 | 1 | 2026-12-11 |
| `tool` | `bash` | `external` | 3 | 2 | 2026-12-11 |
| `tool` | `python3.12` | `external` | 3 | 1 | 2026-12-11 |
| `tool` | `swarm_claim.py` | `home` | 3 | 2 | 2026-12-11 |
| `tool` | `swarm_queue.py` | `home` | 3 | 2 | 2026-12-11 |
| `tool` | `tools/parallel_test_runner.py` | `home` | 3 | 1 | 2026-12-10 |
| `subagent` | `library-supervisor` | `home` | 2 | 2 | 2026-12-11 |
| `subagent` | `qa-tester` | `home` | 2 | 1 | 2026-12-11 |
| `subagent` | `tools-programmer` | `external` | 2 | 1 | 2026-12-10 |
| `tool` | `WebFetch` | `external` | 2 | 1 | 2026-12-10 |
| `tool` | `cmp` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `grep` | `external` | 2 | 1 | 2026-12-12 |
| `tool` | `install-agent-guards` | `external` | 2 | 2 | 2026-12-11 |
| `tool` | `merge.py` | `external` | 2 | 2 | 2026-12-11 |
| `tool` | `swarm_seed.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `t3_limits.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `tools/log_session.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `tools/swarm_claim.py` | `home` | 2 | 1 | 2026-12-10 |
| `tool` | `unity` | `external` | 2 | 1 | 2026-12-11 |
| `tool` | `unity_meta_check.py` | `home` | 2 | 2 | 2026-12-11 |
| `skill` | `checkpoint-handoff` | `home` | 1 | 1 | 2026-12-09 |
| `skill` | `continue-work:home` | `external` | 1 | 1 | 2026-12-11 |
| `skill` | `machine-inventory` | `home` | 1 | 1 | 2026-12-10 |
| `skill` | `milestone-kickoff` | `home` | 1 | 1 | 2026-12-09 |
| `subagent` | `implementation` | `external` | 1 | 1 | 2026-12-12 |
| `subagent` | `technical-writer` | `external` | 1 | 1 | 2026-12-10 |
| `subagent` | `tools-engineer` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Blender` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Python 3.12.16` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `Python 3.9.6` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `blender` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `check_all.sh` | `external` | 1 | 1 | 2026-12-11 |
| `tool` | `exec_command` | `external` | 1 | 1 | 2026-12-11 |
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
| `tool` | `write_stdin` | `external` | 1 | 1 | 2026-12-11 |

## 3. Журнал задач и запусков

| Дата | Майлстоун | Задача | Контрибьютор | Модель (`effort`) | Активное время | Использовано (скиллы / роли / тулзы) | API-стоимость |
| :--- | :---: | :--- | :--- | :--- | :---: | :--- | :---: |
| 2026-12-12 | swarm | `revision-187` SI-07 #187: ревью 2 — merge main + 3 P1 | `o-e-lytvynskyi` | `anthropic/claude-opus-5-5` (`medium`) | 15m | tooling*, Bash*, Read* | $1.98 |
| 2026-12-12 | swarm | `review-base-34` Ревью base#34 SW-6-S | `o-e-lytvynskyi` | `anthropic/claude-opus-5-5` (`medium`) | 1m | pr-reviewer, gh*, git*, grep* | $1.09 |
| 2026-12-12 | swarm | `review-base-33` Ревью base#33 FU-pin-toolchain | `o-e-lytvynskyi` | `anthropic/claude-opus-5-5` (`medium`) | 1m | pr-reviewer, gh*, git*, rg*, curl* | $1.51 |
| 2026-12-12 | swarm | `impl-256` SI-TESTS-NO-BYTECODE: проверка | `o-e-lytvynskyi` | `anthropic/claude-sonnet-5-5` (`medium`) | 1m | tooling*, Bash* | $0.15 |
| 2026-12-12 | swarm | `SW-RETRO-PREP` Prepare SW-RETRO #164 draft & frictions triage | `Serafym-lab` | `opencode/deepseek-v4.1-flash-free` (`high`) | 3m | researcher | $0.00 |
| 2026-12-12 | swarm | `SW-AUDIT-PRS` Audit open PRs, base#26, SW-RETRO, worktrees | `Serafym-lab` | `opencode/deepseek-v4.1-flash-free` (`high`) | 2m | researcher | $0.00 |
| 2026-12-12 | swarm | `SI-04-review` Internal code-review #173 SI-04 | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 2m | code-reviewer | $0.00 |
| 2026-12-12 | swarm | `SI-04` Execute #173 SI-04 research & proposal | `Serafym-lab` | `openai/gpt-6.1-terra` (`high`) | 4m | researcher | $0.00 |
| 2026-12-12 | swarm | `PR-253` PR Re-review dev#253 (K1 SW-FEWER-TASKS) | `Serafym-lab` | `openai/gpt-6.2-sol` (`high`) | 4m | pr-reviewer | $0.00 |
| 2026-12-12 | swarm | `PR-252-r2` PR Re-review dev#252 (K1 SW-ORCH-PURE-MANAGER r2) | `Serafym-lab` | `openai/gpt-6.2-sol` (`high`) | 2m | pr-reviewer | $0.00 |
| 2026-12-12 | swarm | `PR-251-r2` PR Re-review dev#251 (K3 SW-ORCH-PURE-MANAGER r2) | `Serafym-lab` | `openai/gpt-6.2-sol` (`high`) | 2m | pr-reviewer | $0.00 |
| 2026-12-12 | swarm | `PR-251` PR Review dev#251 (K3 SW-ORCH-PURE-MANAGER) | `Serafym-lab` | `openai/gpt-6.2-sol` (`high`) | 3m | pr-reviewer | $0.00 |
| 2026-12-12 | swarm | `PR-238` PR Re-review dev#238 (K3 SW-ORCH-PROVIDER-LAST) | `Serafym-lab` | `openai/gpt-6.2-sol` (`high`) | 3m | pr-reviewer | $0.00 |
| 2026-12-12 | swarm | `PR-214` PR Review dev#214 (K3 SW-MERGE-SUBAGENT) | `Serafym-lab` | `openai/gpt-6.2-sol` (`high`) | 2m | pr-reviewer | $0.00 |
| 2026-12-12 | swarm | `269-review` Internal code-review #269 K3 fix (Kiro) | `Serafym-lab` | `anthropic/claude-sonnet-5.5` (`default`) | 3m | code-reviewer | $0.00 |
| 2026-12-12 | swarm | `269-research` Root-cause analysis main-audit #269 K0-log | `Serafym-lab` | `mistral/zai-glm-5-3-flash-vibe-free` (`high`) | 2m | researcher | $0.00 |
| 2026-12-12 | swarm | `269-no-wf` Remove workflow edit in #269: load merge_policy via before ref API | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 2m | implementation* | $0.00 |
| 2026-12-12 | swarm | `269` Implement #269 K3 fix-main for main-audit K0-log | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 6m | build-runner | $0.00 |
| 2026-12-11 | swarm | `ЗР-23-REVIEW` Internal code-reviewer for ЗР-23 (#111) | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 1m | pig-game-project*, code-reviewer, git*, gh*, rg*, Python* | $0.00 |
| 2026-12-11 | swarm | `ЗР-23-RECHECK` Internal delta recheck for ЗР-23 (#111) | `Serafym-lab` | `openai/gpt-6.2-sol` (`low`) | 15s | code-reviewer, git* | $0.00 |
| 2026-12-11 | swarm | `ЗР-23-FIX` Fix internal review 2xP1+P2 for ЗР-23 (#111) | `Serafym-lab` | `openai/gpt-6.1-sol` (`low`) | 50s | researcher, git*, python3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-23` [ЗР-23] Мощность агентов против объёма 1.0 (issue #111) | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 3m | pig-game-project*, orchestration-audit*, researcher, git*, python3*, swarm_stats.py | $0.00 |
| 2026-12-11 | swarm | `ЗР-17-REVIEW` Internal code-reviewer for ЗР-17 (#108) | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 50s | pig-game-project*, code-reviewer, git*, gh*, rg*, Python 3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-17-RECHECK` Internal delta recheck for ЗР-17 (#108) | `Serafym-lab` | `openai/gpt-6.2-sol` (`low`) | 25s | code-reviewer, git* | $0.00 |
| 2026-12-11 | swarm | `ЗР-17-FIX` Fix internal review P1+P2 for ЗР-17 (#108) | `Serafym-lab` | `openai/gpt-6.1-sol` (`low`) | 45s | qa-tester, git*, python3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-17` [ЗР-17] Пороги критериев M3 (issue #108) | `Serafym-lab` | `openai/gpt-6.1-sol` (`medium`) | 4m | pig-game-project*, orchestration-audit*, qa-tester, git*, python3* | $0.00 |
| 2026-12-11 | swarm | `ЗР-12-rev` Revision base#26 (ЗР-12) | `Serafym-lab` | `mistral-vibe/zai-glm-5-3-flash-vibe-free` (`high`) | 1m | game-designer | $0.00 |
| 2026-12-11 | swarm | `ЗР-12-REVIEW` Internal code-reviewer for ЗР-12 (#103) | `Serafym-lab` | `openai/gpt-6.2-sol` (`medium`) | 1m | pig-game-project*, code-reviewer, git*, gh*, rg*, python3*, cmp* | $0.00 |
| 2026-12-11 | swarm | `ЗР-12-RECHECK` Internal delta recheck for ЗР-12 (#103) | `Serafym-lab` | `openai/gpt-6.2-sol` (`low`) | 25s | code-reviewer, git* | $0.00 |
| 2026-12-11 | swarm | `ЗР-12-FIX` Fix internal review 2xP1+P2 for ЗР-12 (#103) | `Serafym-lab` | `openai/gpt-6.1-sol` (`low`) | 1m | game-designer, git*, python3*, cmp* | $0.00 |

## 4. Рой

| Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | claim → слияние (медиана) | Токенов на слитую задачу | API-стоимость на слитую задачу |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Serafym-lab` | 17 | 7 | 29 | 3 | 0 | 1h 6m | 127 405 | $0.21 |
| `cl4uneck` | 9 | 4 | 3 | 4 | 0 | 2h 31m | 0 | $0.00 |
| `o-e-lytvynskyi` | 29 | 10 | 26 | 2 | 0 | 29h 23m | 6 900 536 | $30.92 |
| `serafym-lab` | 0 | 2 | 0 | 0 | 0 | — | — | — |
| `unknown` | 0 | 0 | 1 | 9 | 0 | — | — | — |

---

## Общая сводка проекта

- **Всего сессий / выполнено задач:** `28` сессий / `261` задач
- **Активных майлстоунов:** `2` (M0, swarm) *(лимит параллельности: до 3 майлстоунов, до 3 тасков)*
- **Суммарное активное время работы агентов:** `27h 13m` *(среднее на задачу: `6m`)*
- **Суммарная расчётная стоимость по API (эквивалент):** `$310.67` *(средняя стоимость задачи: `$1.19`; тарифы: `tools/pricing.json`)*
- **Самые популярные модели и `effort`:** `anthropic/claude-sonnet-5-5` (`medium`) — 77 (30%, 10h 15m); `openai/gpt-6.2-sol` (`high`) — 32 (12%, 1h 21m); `anthropic/claude-opus-5-5` (`high`) — 31 (12%, 4h 45m); `openai/gpt-6.2-sol` (`medium`) — 18 (7%, 1h 13m); `anthropic/claude-opus-5-5` (`default`) — 16 (6%, 1h 53m)
- **Вклад контрибьюторов (время / API-$):** `o-e-lytvynskyi`: 21h 27m / $309.23; `Serafym-lab`: 4h 3m / $1.45; `cl4uneck`: 1h 41m / $0.00
- **Использованные ресурсы (`home` vs `external`):** скиллов `9` (`4` external), субагентов `15` (`7` external), тулзов `70` (`52` external)
- **Параллельные тесты (без `fail-fast`):** 25/25 задач (100% параллельно), сьютов пройдено 608/609
- **Рой:** событий `472`, слито задач `23`, claim → слияние: медиана `2h 2m` / p90 `36h 49m`, проиграно гонок `0`, перехватов `0`, возвратов `18`

### Расход токенов (внизу, по контрибьюторам и итого)

- **`o-e-lytvynskyi`:** Input `66 412 182` · Cached `60 210 118` (`91%` cache hit) · Output `2 593 176` · **Total `69 005 358`** *(accuracy: `mixed (exact+est.)`)*
- **`Serafym-lab`:** Input `885 549` · Cached `828 032` (`94%` cache hit) · Output `6 289` · **Total `891 838`** *(accuracy: `estimated`)*
- **`cl4uneck`:** Input `0` · Cached `0` (`0%` cache hit) · Output `0` · **Total `0`** *(accuracy: `n/a`)*
- **Итого по проекту:** Input **`67 297 731`** · Cached **`61 038 150`** (`91%` cache hit) · Output **`2 599 465`** · **Total `69 897 196`**
<!-- STATS:END -->
