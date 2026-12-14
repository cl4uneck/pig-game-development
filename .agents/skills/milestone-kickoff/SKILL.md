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
4. Проверь Git-изоляцию: `python tools/worktree_guard.py check`. Если ты не в `worktree` — создай отдельный `worktree` и рабочую ветку (ручной пуш в `main` запрещён).
5. Прочитай один раз: `library.md` (включая **таблицу шаблонов**), `skills.md` и `subagents.md`.
6. Найди нужные решения в базе знаний без лишнего контекста:
   - `python tools/kb_lookup.py index`
   - `python tools/kb_lookup.py search "<M#|Р#>" --section decisions`
7. Проверь лимит параллельности (`AGENTS.md` раздел 4): не более 3 майлстоунов на весь рой (на время демо предел снят: калибровка №2, `docs/swarm/calibration.md`), задачи и открытые PR участника — без предела (калибровка №1). Рабочий цикл роя — скилл `continue-work` («продолжи работу»).
8. Инициализируй файл сессии: `python tools/log_session.py init --contributor <handle> --milestone <M#> --branch <branch> --lead-model <model> --lead-effort <effort>`.
9. По желанию запусти таймер активной работы командой `python tools/timer.py start --task <M#-T#> --label orchestrator`.
