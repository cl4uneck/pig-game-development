# Среда C на c-win, 16 декабря 2026

Проверка профиля member пройдена: `py -3 tools/env-check.py --role member --write docs/team/env/c-win.json` вернула код 0. Результат сохранён в [c-win.json](c-win.json): `ok: true`, `missing_or_mismatched: []`, `human_pending: []`.

Обязательные инструменты обнаружены и соответствуют требованиям. Unity preflight подтвердил вход, активную лицензию и принятие условий для Unity Editor 6000.3.30f1; `human_steps.unity.ready` и `terms` имеют значение `true`.

Необязательные Blender, Claude Code и Codex CLI не обнаружены в PATH; на результат профиля member это не влияет. Данные учётной записи и лицензии в отчёт не включены.

## Шаг 0 для Windows

По описи от 14 декабря 2026: Windows 10, сборка 19045.6466; winget 1.30.320; тома C и D используют NTFS. Требование инструкции Windows для блочного клонирования Dev Drive и unity-worktree-cow (сборка 26100) не выполнено. Проверки описи и защитных правил тогда прошли с кодом 0 (`merge_inventory.py --check` и `tools/install-agent-guards.py --check`).
