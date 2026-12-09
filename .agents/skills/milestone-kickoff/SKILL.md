---
name: milestone-kickoff
description: Одноразовый ритуал подготовки перед стартом майлстоуна в pig-game-development.
---

# Skill: `milestone-kickoff`

Выполняется **один раз** менеджером (`orchestrator`) перед началом нового майлстоуна (`M0`–`M6`).

## Порядок действий
1. Проверь онбординг: `python tools/contributor.py check <handle>`. Если профиля нет — выполни онбординг по первой секции `AGENTS.md` и создай профиль через `tools/contributor.py ensure <handle>`.
2. Проверь опись машины: `python3 .agents/skills/machine-inventory/scripts/merge_inventory.py --check` (Windows: `py -3 …`). Код `1` — один раз выполни скилл `machine-inventory`.
3. Проверь Git-изоляцию: `python tools/worktree_guard.py check`. Если ты не в `worktree` — создай отдельный `worktree` и рабочую ветку (пуш в `main` запрещён).
4. Прочитай один раз: `library.md` (включая **таблицу шаблонов**), `skills.md` и `subagents.md`.
5. Найди нужные решения в базе знаний без лишнего контекста:
   - `python tools/kb_lookup.py index`
   - `python tools/kb_lookup.py search "<M#|Р#>" --section decisions`
6. Проверь лимит параллельности: одновременно ведётся не более **3 майлстоунов** и не более **3 задач**.
7. Инициализируй файл сессии: `python tools/log_session.py init --contributor <handle> --milestone <M#> --branch <branch> --lead-model <model> --lead-effort <effort>`.
8. Запусти таймер активной работы: `python tools/timer.py start --task <M#-T#> --label lead`.
