# Чекпоинт сессии

- **Дата / время:** `2026-12-10 02:35` (EET)
- **Контрибьютор:** `o-e-lytvynskyi`
- **Майлстоун / задача:** `swarm / подготовка роя агентов (дизайн, правила, скилл, тулзы, очередь)`
- **Issue / ID задачи роадмапы:** `n/a` (очередь создаётся этой сессией; служебные задачи `SW-0a…SW-0e`)
- **Машина:** `lead-mac`
- **Состояние клейма:** `n/a`
- **PR (если открыт):** `ещё не открыты; ветки запушены`
- **Worktree:** `~/work/project-pig/worktrees/pig-dev-swarm-tools` (основной), `pig-dev-swarm-guard`, `pig-base-migration`, `pig-base-swarm`, `pig-base-guards`
- **Ветка / `HEAD` SHA:** `meta/swarm-tools`, `meta/swarm-guard` (development); `chore/research-migration`, `docs/swarm-design` (поверх миграции), `chore/agent-guards` (base) — актуальные SHA см. `git log -1` каждой ветки на GitHub
- **Состояние дерева:** `dirty` — в worktree работают субагенты, оркестратор коммитит по мере приёмки
- **Причина паузы:** `end-of-session` (чекпоинт обновляется после каждого результата)

## 1. Выполнено и проверено
- [x] Раскладка переезда research → base; перенос с историей (`chore/research-migration`, прирост `.git` ~3 МБ, 0 битых ссылок по `checklinks.py`)
- [x] Дизайн роя `pig-game-base/production/swarm/README.md`, ADR-016, пометки ADR-007, строки реестра (`docs/swarm-design`)
- [x] `AGENTS.md` под рой (`meta/swarm-guard`); `subagents.md`, шаблоны, скиллы `checkpoint-handoff`/`task-delegation`/`milestone-kickoff`/`library-maintenance` (`meta/swarm-tools`)
- [x] Тулзы с тестами: `swarm_lib`, `swarm_claim` (48 тестов), `swarm_github_setup` (16), `swarm_stats` + лог v2 + `supervisor_sync` (весь набор 109, зелёный)
- [x] Охрана `main`: `tools/merge` (K0–K4), запреты Claude/Codex, `pre-push`, аудит, `install-agent-guards` (81 тест) — в development и минимальный набор в base (`chore/agent-guards`)
- [x] Метки применены в оба репозитория: `python3 tools/swarm_github_setup.py labels --apply` (41 метка, повторный запуск — без изменений)

## 2. В процессе / не проверено
- [ ] `tools/swarm_queue.py`, `tools/swarm_seed.py` (субагенты пишут)
- [ ] Скилл `continue-work`
- [ ] Опись шагов человека и правка роадмапы (`production/swarm/human-steps.md`, `production/roadmap/**`)
- [ ] Сведение стартовой очереди `production/swarm/queue-seed-2026-12-10.json`, затем `swarm_seed.py apply`
- [ ] Независимое ревью (`code-reviewer`, Opus 5.5 high) охраны и тулзов; правки по P0/P1
- [ ] `skills.md`, `library.md`, перенос скилла `heavy-research`, `README.md` development (вхождения `project-pig-research`)
- [ ] PR во всех ветках; локальные `~/work/project-pig/CLAUDE.md` и `tools/pig-sync.sh`
- [ ] Доска Projects: у токена нет scope `project` (задачи `H-SW-3`, `SW-3`)
- [ ] Архивация `project-pig-research` — после слияния PR переноса (задача `SW-1`)

## 3. Активные / завершённые субагенты
- завершены: 3× `researcher`, `build-runner` (перенос), 2× тулзы, правила, статистика, ADR, охрана (все `claude-sonnet-5-5`, `medium`)
- активны: `swarm_queue`, `swarm_seed`, скилл, опись шагов человека, сведение очереди (`claude-sonnet-5-5`, `medium`); `code-reviewer` (`claude-opus-5-5`, `high`)

## 4. Точный следующий шаг для возобновления
1. `git fetch` в обоих репозиториях; `git status` в пяти worktree — закоммитить принятое, не трогая файлы незавершённых субагентов.
2. Довести пункты раздела 2 по порядку приоритета: ревью и правки → скилл → очередь (`swarm_seed.py validate`, `plan`, `apply`) → PR → лог сессии (`tools/log_session.py`) → итоговый отчёт.
3. Спецификации и выжимки оркестратора лежали в scratchpad сессии (не в git): при потере — источник истины это `pig-game-base/production/swarm/README.md` и `AGENTS.md` ветки `meta/swarm-guard`.

---
*В рое чекпоинт публикуется комментарием в issue: `tools/swarm_claim.py checkpoint`; рабочая ветка пушится до публикации. Состояние задачи — ветка на GitHub плюс последний чекпоинт в issue.*
