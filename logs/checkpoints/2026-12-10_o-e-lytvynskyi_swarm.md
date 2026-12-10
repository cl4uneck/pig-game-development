# Чекпоинт сессии

- **Дата / время:** `2026-12-10 03:15` (EET)
- **Контрибьютор:** `o-e-lytvynskyi`
- **Майлстоун / задача:** `swarm / подготовка роя агентов (дизайн, правила, скилл, тулзы, очередь)`
- **Issue / ID задачи роадмапы:** `cl4uneck/pig-game-development#5…#9` / `SW-0a…SW-0e`
- **Машина:** `lead-mac`
- **Состояние клейма:** `n/a` (первая установка: тулзы клейма ещё не на `main`)
- **PR (если открыт):** `cl4uneck/pig-game-base#3` (перенос исследований), `#4` (дизайн роя), `#5` (охрана базы); PR первой установки в `pig-game-development` — ветка `meta/swarm-bootstrap`
- **Worktree:** `~/work/project-pig/worktrees/pig-dev-swarm-bootstrap` (основной), `pig-base-migration`, `pig-base-swarm`, `pig-base-guards`. Worktree `pig-dev-swarm-tools` и `pig-dev-swarm-guard` — исходные ветки, объединены в `meta/swarm-bootstrap`
- **Ветка / `HEAD` SHA:** `meta/swarm-bootstrap` (development); `chore/research-migration`, `docs/swarm-design` (поверх миграции), `chore/agent-guards` (base) — актуальные SHA см. `git log -1` каждой ветки на GitHub
- **Состояние дерева:** `dirty` — в worktree работают субагенты, оркестратор коммитит по мере приёмки
- **Причина паузы:** `end-of-session` (чекпоинт обновляется после каждого результата)

## 1. Выполнено и проверено
- [x] Перенос research → base с историей (`chore/research-migration`); правка `AGENTS.md` базы вынесена в охранный PR
- [x] Дизайн роя `pig-game-base/production/swarm/README.md`, ADR-016, пометки ADR-007, строки реестра, опись шагов человека (`docs/swarm-design`)
- [x] Тулзы роя с тестами: `swarm_lib`, `swarm_claim`, `swarm_queue`, `swarm_seed`, `swarm_github_setup`, `swarm_stats`, лог сессии v2, `supervisor_sync`
- [x] Скилл `continue-work`; перенос `heavy-research`; `skills.md`, `library.md`, `subagents.md`, шаблоны
- [x] Охрана `main`: `tools/merge` (K0–K4, `--bootstrap`), хук, запреты Claude/Codex, `pre-push`, аудит, установщик — в development и копии в base
- [x] Три независимых ревью `code-reviewer` (Opus 5.5, high): тулзы роя (3 P0, 11 P1 — закрыты), охрана (2 P0, 13 P1 — закрыты), повторное по охране (0 P0, 7 P1 — правки идут)
- [x] GitHub: 41 метка в обоих репозиториях; 143 issue очереди (#5–#147) из `production/swarm/queue-seed-2026-12-10.json`; `swarm_queue.py check` — 0 проблем
- [x] Клейм проверен на живом GitHub на тестовом issue #148 (закрыт, ветка-замок удалена)
- [x] На машине L установлен новый `~/work/project-pig/tools/pig-sync.sh` (старый — `pig-sync.sh.bak-2026-12-10`)

## 2. В процессе / не проверено
- [ ] Правки по повторному ревью: хук и аудит; `tools/merge` (серверное время пуша, гейты, перечитывание ревью перед слиянием, липкая метка `human-gate`)
- [ ] Сведение правил одобрения очереди и `tools/merge` в одну реализацию; зелёный полный прогон в `meta/swarm-bootstrap`
- [ ] PR первой установки в `pig-game-development`; обновить описания PR базы
- [ ] Лог сессии (`tools/log_session.py`), итоговый отчёт
- [ ] `~/work/project-pig/CLAUDE.md` и `statusLine` в `~/.claude/settings.json` — после слияния (задача `SW-2-L`)
- [ ] Доска Projects: у токена нет scope `project` (задачи `H-SW-3`, `SW-3`)
- [ ] Архивация `project-pig-research` — после слияния PR переноса (задача `SW-1`)
- [ ] Не проверено на живом GitHub: `tools/merge` (первое слияние), `main-audit`, хук в Claude Code и Codex, машины S и C

## 3. Активные / завершённые субагенты
- завершены: 27 запусков (исследование, тулзы, правила, перенос, правки по ревью — `claude-sonnet-5-5`; три ревью — `claude-opus-5-5`, `high`)
- активны: сведение очереди и `tools/merge`, правки хука и аудита (`claude-sonnet-5-5`, `medium`)

## 4. Точный следующий шаг для возобновления
1. `git fetch` в обоих репозиториях; `git status` в worktree `pig-dev-swarm-bootstrap` и `pig-base-guards` — закоммитить принятое.
2. Полный прогон: `PIG_BASE_PATH=../pig-base-guards python3 -m unittest discover -s tests` в `pig-dev-swarm-bootstrap` — должен быть зелёным.
3. Открыть PR `meta/swarm-bootstrap` (`Closes #7`, `Closes #8`, метка `guard-change`), перевести #7 и #8 в `status:in-review`.
4. Отчёты ревью лежали в scratchpad сессии (не в git): при потере источник истины — `pig-game-base/production/swarm/README.md` и `AGENTS.md` ветки `meta/swarm-bootstrap`.

---
*В рое чекпоинт публикуется комментарием в issue: `tools/swarm_claim.py checkpoint`; рабочая ветка пушится до публикации. Состояние задачи — ветка на GitHub плюс последний чекпоинт в issue.*
