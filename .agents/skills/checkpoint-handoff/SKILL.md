---
name: checkpoint-handoff
description: Сохранение и возобновление состояния сессии при паузе, смене агента или лимите квоты.
---

# Skill: `checkpoint-handoff`

## Сохранение чекпоинта
1. Останови таймер: `python tools/timer.py stop --task <task> --label lead`.
2. Зафиксируй фактический `worktree`, ветку, полный `HEAD` SHA и `git status --short`.
3. Создай файл в `logs/checkpoints/<YYYY-MM-DD>_<handle>_<M#>.md` строго по шаблону `templates/checkpoint.md`.
4. Допиши выполненные прогоны в текущий файл `logs/sessions/*.json` через `tools/log_session.py`.

## Возобновление
1. Прочитай последний чекпоинт из `logs/checkpoints/`.
2. Проверь `python tools/worktree_guard.py check` и совпадение `HEAD` SHA.
3. Запусти `tools/timer.py start` и продолжи с пункта «Точный следующий шаг».
