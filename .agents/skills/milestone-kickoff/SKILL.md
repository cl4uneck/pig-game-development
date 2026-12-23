---
name: milestone-kickoff
description: Одноразовый ритуал подготовки перед стартом майлстоуна в pig-game-development.
---

# Skill: `milestone-kickoff`

Выполняется **один раз** менеджером (`orchestrator`) перед началом нового майлстоуна (`M0`–`M6`).

Веди обязательный лог сессии по §7 `AGENTS.md`. После идентификации используй `init` один раз, при завершении — `finish` и `publish` без PR.

## Порядок действий
1. Проверь онбординг: `python tools/contributor.py check <handle>`. Если профиля нет — выполни онбординг по первой секции `AGENTS.md` и создай профиль через `tools/contributor.py ensure <handle>`.
2. Проверь опись машины: `python3 .agents/skills/machine-inventory/scripts/merge_inventory.py --check` (Windows: `py -3 …`). Код `1` — один раз выполни скилл `machine-inventory`.
3. Проверь клиентские запреты: `tools/install-agent-guards --check` (macOS/Linux), `tools\install-agent-guards.cmd --check` (Windows). Не прошла — `tools/install-agent-guards` (Windows: `tools\install-agent-guards.cmd`) и повтор.
4. Check the accepted project policy and available capacity. Never prepare a task worktree before assignment.
5. Прочитай один раз: `library.md` (включая **таблицу шаблонов**), `skills.md` и `subagents.md`.
6. Check the relevant design decisions and implementation requirements in the knowledge base.
   - `python tools/kb_lookup.py index`
   - `python tools/kb_lookup.py search "<M#|Р#>" --section decisions`
7. Follow [Flow startup](../flow/SKILL.md). Confirm the active assignment before preparing a task worktree. Run `python3 tools/worktree_guard.py check` before editing.
8. Use the shared session initialized under AGENTS §7. Never create a second log for the same session.
9. По желанию запусти таймер активной работы командой `python tools/timer.py start --task <M#-T#> --label orchestrator`.
