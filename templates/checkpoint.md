# Чекпоинт сессии

- **Дата / время:** `YYYY-MM-DD HH:MM`
- **Контрибьютор:** `<handle>`
- **Майлстоун / задача:** `M# / M#-T#`
- **Issue / ID задачи роадмапы:** `cl4uneck/pig-game-development#<N>` / `<ID>`
- **Машина:** `<метка из docs/team/machines.yaml>`
- **Flow assignment** — task ID, holder, current fence, last acknowledged update and any pending operation
- **PR (если открыт):** `<URL или none>`
- **Worktree:** `<path>`
- **Ветка / `HEAD` SHA:** `<branch>` @ `<full-sha>`
- **Состояние дерева:** `clean` / `dirty (перечислить файлы)` / `unpushed commits: N`
- **Причина паузы:** `quota` / `handoff` / `end-of-session` / `blocked` / `transfer`

## 1. Выполнено и проверено
- [x] Пункт 1 (подтверждение: команда и код возврата)

## 2. В процессе / не проверено
- [ ] Пункт 2 (текущий статус)

## 3. Активные / завершённые субагенты
- `<role>` (`<model>`, `<effort>`): `<статус>`

## 4. Точный следующий шаг для возобновления
1. Что сделать первым при продолжении.

---
Use the [handoff skill](../.agents/skills/checkpoint-handoff/SKILL.md) and verify the coordinator response before resuming. Keep local paths and unpublished details out of shared requests.
