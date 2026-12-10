# Карта слияния раскладок: `180-days` → `pig-game-development`

Задача ЗР-01 / A1 (шаги 2–3), `cl4uneck/pig-game-development#19`. Источник: локальный репозиторий `~/work/180-days`, HEAD `2d23142940b72481e98223bb01a3611cd9a1f879` (2 коммита: `dcf7d58`, `2d23142`). История подтянута слиянием несвязанных историй (`git merge --allow-unrelated-histories`), оба коммита лежат в ветке. Решение команды от 10.12.2026: охрана роя в `pig-game-development` каноническая; охранные пути относительно `origin/main` не изменены ни на байт.

Проверка секретов до переноса: оба коммита просмотрены (`git log --stat`, `git grep` по истории на токены, ключи, `.ulf`/`.alf`, `Unity_lic`, `.env`, приватные ключи, пароли). Файлов лицензий и ключей нет. Совпадения только текстовые: упоминания `GH_TOKEN: ${{ github.token }}` в workflow, `CLAUDE_CODE_OAUTH_TOKEN` как имя секрета в документах, правила `.gitignore`, код `no_secrets.py`. Адреса в тексте: `compliance@unity3d.com`, `legal@unity3d.com`, `legal_notices@unity3d.com` (публичные адреса Unity в `unity-ticket.md`) и `test@example.invalid` в тестах. В метаданных коммитов указан e-mail автора (обычные git-метаданные). Бинарных файлов больше 1 МБ нет. LFS: один объект, `assets/source/palette/palette-16.png` (указатель 128 байт, объект 852 байта, sha256 `9d3f92d7…`); остальные бинарные форматы `.gitattributes` направляет в LFS.

## 1. Верхнеуровневые пути

| Путь | Решение | Обоснование |
|---|---|---|
| `sim/**` (Sim.Core, Sim.Core.Tests, `sim/Sim.sln`, props) | переносится как есть | Уникальный код симуляции. 37 тестов проходят (`dotnet test`) |
| `content/**` | переносится как есть | Схемы и данные контента, их проверяет `ContentTests` |
| `game/README.md` | переносится как есть | Проекта Unity ещё нет, карточка ЗР-0x создаст его |
| `assets/**` (`licenses/allowlist.json`, `provenance.*`, `source/palette/palette-16.png`) | переносится как есть | PNG остаётся LFS-указателем, объект загружается при пуше |
| `vendor/`, `Reports/` | не переносятся | В `180-days` пустой `vendor/` не в git, `Reports/` в `.gitignore` (выход гейта) |
| `global.json`, `dotnet-tools.json` | переносятся как есть | Версия .NET SDK и локальные инструменты |
| `.editorconfig` | переносится как есть | Нет в `main` |
| `CREDITS.md`, `THIRD_PARTY_NOTICES.md` | переносятся как есть | Генерируются `tools/check --fix-credits` |
| `.gitignore` | сливается | Версия `main` плюс все строки из `180-days` (Unity `game/`, .NET `bin/ obj/`, `/Reports/`, секреты `*.ulf *.alf config.vdf .env`, ОС и редакторы) |
| `.gitattributes` | сливается частично | Нет в `main`. Перенесены правила Unity и LFS. **Не перенесены** `* text=auto eol=lf`, `*.cmd text eol=crlf`, `*.bat text eol=crlf`: они перенормализуют охранные `tools/merge.cmd` и `tools/install-agent-guards.cmd` (в `main` они хранятся с CRLF), то есть изменили бы охранные файлы. Нужен отдельный охранный PR |
| `AGENTS.md`, `CLAUDE.md` (корень) | не переносятся: канон роя | См. раздел 2 |
| `README.md` | не переносится: версия `main` | См. раздел 2 |
| `docs/**` | см. раздел 3 | |
| `tools/**` | см. раздел 4 | |
| `tests/**` | см. раздел 5 | |
| `.claude/**`, `.codex/**`, `.githooks/**`, `.github/**` | не переносятся: канон роя | См. раздел 2 |

## 2. Охранные и общие файлы с совпадающим путём: версия `main` побеждает

Файлы `180-days` целиком остаются в истории (SHA блоба `2d23142:<путь>`); следующий охранный PR берёт из них нужное: `git show 2d23142:<путь>`. Размер диффа: `+` строки только у `180-days`, `-` строки только у `main` (числа ориентировочные, для оценки объёма).

| Путь | Решение | Что уникального в `180-days` | Куда |
|---|---|---|---|
| `.claude/hooks/guard.sh` | не переносится: версия `main` | одна строка |   |
| `.claude/hooks/guard_bash.py` | не переносится: версия `main` | 34 строки против 496 у main: версия `180-days` старше и уже | ничего, канон богаче |
| `.claude/settings.json` | не переносится: версия `main` | 18 строк | сверить хуки с каноном |
| `.codex/rules/guards.rules` | не переносится: версия `main` | 2 строки | сверить |
| `.githooks/pre-push` | не переносится: версия `main` | 3 строки | сверить (`post-checkout`, `post-commit`, `post-merge` идентичны `main`) |
| `.github/ISSUE_TEMPLATE/config.yml` | не переносится: версия `main` | 1 строка | — |
| `.github/ISSUE_TEMPLATE/task.yml` | не переносится: версия `main` | 22 строки: поля задачи игры | шаги 6/8 |
| `.github/pull_request_template.md` | не переносится: версия `main` | 27 строк: пункты про гейт игры `tools/check` | шаг 6 (охранный PR) |
| `.github/scripts/main_audit.py` | не переносится: версия `main` | 58 строк | сверить с каноном |
| `.github/workflows/main-audit.yml` | не переносится: версия `main` | 19 строк | сверить с каноном |
| `AGENTS.md` | не переносится: версия `main` | Раздел «Unity» (Editor 6000.3.30f1, запреты `unity auth/license/terms`, правила `.meta`/GUID), раскладка `sim/ content/ game/ assets/ tools/`, «Что считается готово» через `tools/check`, список команд | шаг 7 (AGENTS.md репозитория игры, охранный PR); часть про Unity уже покрывает скилл `unity-safe-edit` |
| `CLAUDE.md` | не переносится: версия `main` | 11 байт: ссылка на AGENTS.md | канон роя |
| `README.md` | не переносится: версия `main` | Состояние репозитория на 9.12.2026, таблица гейтов, «Первые команды» (`tools/check`, `tools/env-check`) | отдельный README-PR (README не охранный, но в зоне владения запрещён этим заданием) |
| `docs/team/humans.txt` | не переносится: версия `main` | Версия без логинов (комментарий про `/accept`); в `main` логины `o-e-lytvynskyi`, `cl4uneck`, `Serafym-lab` | шаг 4: humans.txt остаётся как в `main` |
| `docs/team/machines.yaml` | не переносится: версия `main` | Версия без полей `steam_deck`, `coop_gate_b` и со старыми путями `tools/machine-inventory.*` | версия `main` новее (скилл `machine-inventory`), шаг 8 |
| `tools/install-agent-guards.py / .cmd / обёртка` | не переносится: версия `main` | 69 строк | сверить |
| `tools/lib/github.py` | не переносится: версия `main` | В версии `180-days` нет таймаута `TIMEOUT=300` и fake-ошибок `<key>.error`; в `main` есть оба | ничего, канон новее. `tools/github-bootstrap` работает с канонической библиотекой (`--dry-run` проверен) |
| `tools/merge, merge.cmd, merge.py` | не переносится: версия `main` | 210 строк против 1067 у main: упрощённая версия | ничего, канон полнее |

### Новые охранные файлы `180-days` (нет в `main`): в дерево не добавлены, брать из истории

SHA блоба на `2d23142`. Охранный PR берёт файл командой `git show 2d23142:<путь>`.

| Путь | SHA блоба | Что это | Следующий шаг |
|---|---|---|---|
| `.github/CODEOWNERS` | `e319681bb820` | Владельцы путей (`CODEOWNERS` входит в охранные пути; в `main` его нет) | шаг 4/6 |
| `.github/ISSUE_TEMPLATE/bug.yml` | `3b02162f5526` | Шаблон бага игры | шаг 6 |
| `.github/ISSUE_TEMPLATE/probe.yml` | `ffeb9d7c160e` | Шаблон пробы (технический эксперимент) | шаг 6 |
| `.github/scripts/lfs_usage_alarm.py` | `00452800a154` | Тревога по квоте LFS (читает `tools/lfs-usage`) | шаг 6, вместе с `lfs-usage.yml` |
| `.github/workflows/checks.yml` | `dfe0d8662fc1` | CI: `tools/check --ci` на Linux. **Без него гейт игры в CI не работает** | шаг 6 (охранный PR): главный пункт |
| `.github/workflows/lfs-usage.yml` | `889f5bffaa69` | Ежедневная проверка квоты LFS | шаг 6 |
| `tests/tools/test_guards.py` | `ced1ae3c61ab` | Тесты охраны `180-days` (под её `tools/merge`, хуки). Против канона не запустятся | не нужны: у канона свои `tests/test_guard_*.py` |
| `tests/tools/test_merge.py` | `960f0c503bf3` | Тесты упрощённого `tools/merge` | не нужны, см. выше |

## 3. `docs/**`

| Путь | Решение | Что внутри | Следующий шаг |
|---|---|---|---|
| `docs/decisions/M0.md` | переносится как есть | Решения M0 по репозиторию игры, список шагов лида | шаг 5 (`M0.md`): привести к текущему порядку, сверить с реестром базы |
| `docs/team/costs-and-licenses.md` | переносится как есть | Расходы и лицензии (Claude, Codex, Unity, CI) | шаг 5 (`costs-and-licenses.md`) |
| `docs/team/unity-ticket.md` | переносится как есть | Текст тикета в Unity, адреса поддержки | шаг 7 (`unity-ticket.md`), отправляет человек |
| `docs/team/agreement-checklist.md` | переносится как есть | Темы договора о доходах (не юридическая консультация) | не в шагах 4–8, оставить как справку |
| `docs/art/refs/README.md` | переносится как есть | Правила референсов арта | — |
| `docs/team/humans.txt` | `main` (охранный) | См. раздел 2 | шаг 4 |
| `docs/team/machines.yaml` | `main` | См. раздел 2 | шаг 8 |
| `docs/team/audit-exceptions.txt` | `main` (охранный) | Нет в `180-days` | — |
| `docs/migration/**` | новое | Эта карта | — |

## 4. `tools/**`

Переносятся как есть (нет в `main`, не охранные): `tools/check`, `check.cmd`, `check.py`, `checks/**` (10 проверок: `sim-boundary`, `case-collisions`, `unity-meta-pairs`, `lfs-pointers`, `provenance`, `versions-manifest`, `no-secrets`, `lfs-usage`, `tools-tests`, `dotnet-test`), `env-check{,.cmd,.py}`, `github-bootstrap{,.cmd,.py}`, `lfs-usage{,.cmd,.py}`, `versions.json`, `assets/make_palette_png.py`.

Правки при переносе:
- В `check.py`, `env-check.py`, `github-bootstrap.py`, `lfs-usage.py` добавлено `sys.dont_write_bytecode = True` до прочих импортов: этого требует `tests/test_no_bytecode.py` канона.
- `checks/tools_tests.py` запускает `unittest` с `-B` и `PYTHONDONTWRITEBYTECODE=1` и ищет тесты в `tests/game_tools` (раньше `tests/tools`).

Не перенесены:

| Путь | SHA блоба | Причина | Следующий шаг |
|---|---|---|---|
| `tools/machine-inventory.sh` | `4116578b5c33` | Дубль `.agents/skills/machine-inventory/scripts/machine-inventory.sh` | шаг 8 (`machine-inventory` скиллом) |
| `tools/machine-inventory.ps1` | `a57e60f85013` | Дубль скилла | шаг 8 |
| `tools/install-agent-guards*`, `tools/merge*`, `tools/lib/github.py` | см. раздел 2 | Канон | — |

В `main` остаются без изменений `tools/*.py` роя, `merge_policy.json`, `contracts`-пути, `swarm_*`.

## 5. `tests/**`

| Путь | Решение | Обоснование |
|---|---|---|
| `tests/tools/test_checks.py` | переименовывается в `tests/game_tools/test_checks.py` | Тесты гейта игры. Отдельный каталог не смешивает их с тестами роя при `discover -s tests`. Путь `FIXTURES` в файле обновлён. Запускается из `tools/check` (проверка `tools-tests`): 69 тестов |
| `tests/fixtures/**` | переименовывается в `tests/game_tools/fixtures/**` | Фикстуры `test_checks.py` |
| `tests/tools/test_guards.py`, `tests/tools/test_merge.py` | не переносятся | Тесты старой охраны, см. раздел 2. SHA в разделе 2 |
| `tests/*.py` роя | остаются как в `main` | 524 теста |

## 6. Что осталось сделать (карточка ЗР-01)

| Шаг | Что есть в перенесённом | Осталось |
|---|---|---|
| 4: `humans.txt` | В `main` логины уже есть | Проверить список с владельцем, правка только охранным PR |
| 4: `tools/github-bootstrap` | Перенесён, `--dry-run` работает с канонической `tools/lib/github.py` | Запустить с `gh` под человеком (метки, настройки репозитория, борд); сверить метки с `tools/swarm_labels.json` |
| 5: toolkit | `tools/check`, `env-check`, `versions.json` | Сверить `tools/versions.json` с реальными версиями на машинах, решить, как toolkit живёт рядом с роем |
| 5: `M0.md`, `costs-and-licenses.md` | Перенесены без правок | Обновить под текущий порядок и после переезда исследований |
| 6: `tools/check` в CI | `tools/check` работает локально (все 10 проверок, `--ci`) | Добавить `checks.yml`, `lfs-usage.yml`, `lfs_usage_alarm.py` и шаблоны из раздела 2 охранным PR |
| 7: `AGENTS.md` | Текст `180-days` в истории | Влить раздел «Unity» и «готово» в канонический `AGENTS.md` охранным PR |
| 7: `unity-ticket.md` | Перенесён | Отправить тикет (человек) |
| 8: `machines.yaml` | В `main` без правок | Скилл `machine-inventory` на каждой машине |
| LFS | `.gitattributes` направляет бинарные форматы в LFS | Убедиться, что у репозитория на GitHub включён LFS и есть квота (`tools/lfs-usage`) |
