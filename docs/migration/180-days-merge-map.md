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
| `.github/ISSUE_TEMPLATE/task.yml` | не переносится: версия `main` | 22 строки: поля задачи игры | вне шагов карточки (охранный PR) |
| `.github/pull_request_template.md` | не переносится: версия `main` | 27 строк: пункты про гейт игры `tools/check` | вне шагов карточки (охранный PR) |
| `.github/scripts/main_audit.py` | не переносится: версия `main` | 58 строк | сверить с каноном |
| `.github/workflows/main-audit.yml` | не переносится: версия `main` | 19 строк | сверить с каноном |
| `AGENTS.md` | не переносится: версия `main` | Раздел «Unity» (Editor 6000.3.30f1, запреты `unity auth/license/terms`, правила `.meta`/GUID), раскладка `sim/ content/ game/ assets/ tools/`, «Что считается готово» через `tools/check`, список команд | шаг 7 (`AGENTS.md` игры, охранный PR); часть про Unity уже покрывает скилл `unity-safe-edit` |
| `CLAUDE.md` | не переносится: версия `main` | 11 байт: ссылка на AGENTS.md | канон роя |
| `README.md` | не переносится: версия `main` | Состояние репозитория на 9.12.2026, таблица гейтов, «Первые команды» (`tools/check`, `tools/env-check`) | отдельный README-PR (README не охранный, но в зоне владения запрещён этим заданием) |
| `docs/team/humans.txt` | не переносится: версия `main` | Версия без логинов (комментарий про `/accept`); в `main` логины `o-e-lytvynskyi`, `cl4uneck`, `Serafym-lab` | шаг 4: humans.txt остаётся как в `main` |
| `docs/team/machines.yaml` | не переносится: версия `main` | Версия без полей `steam_deck`, `coop_gate_b` и со старыми путями `tools/machine-inventory.*` | версия `main` новее (скилл `machine-inventory`), шаг 7 |
| `tools/install-agent-guards.py / .cmd / обёртка` | не переносится: версия `main` | 69 строк | сверить |
| `tools/lib/github.py` | не переносится: версия `main` | В версии `180-days` нет таймаута `TIMEOUT=300` и fake-ошибок `<key>.error`; в `main` есть оба | ничего, канон новее. `tools/github-bootstrap` работает с канонической библиотекой (`--dry-run` проверен) |
| `tools/merge, merge.cmd, merge.py` | не переносится: версия `main` | 210 строк против 1067 у main: упрощённая версия | ничего, канон полнее |

### Новые охранные файлы `180-days` (нет в `main`): в дерево не добавлены, брать из истории

SHA блоба на `2d23142`. Охранный PR берёт файл командой `git show 2d23142:<путь>`.

| Путь | SHA блоба | Что это | Следующий шаг |
|---|---|---|---|
| `.github/CODEOWNERS` | `e319681bb820` | Владельцы путей (`CODEOWNERS` входит в охранные пути; в `main` его нет) | шаг 4 (владельцы людей) / охранный PR |
| `.github/ISSUE_TEMPLATE/bug.yml` | `3b02162f5526` | Шаблон бага игры | вне шагов карточки (охранный PR) |
| `.github/ISSUE_TEMPLATE/probe.yml` | `ffeb9d7c160e` | Шаблон пробы (технический эксперимент) | вне шагов карточки (охранный PR) |
| `.github/scripts/lfs_usage_alarm.py` | `00452800a154` | Тревога по квоте LFS (читает `tools/lfs-usage`) | вне шагов карточки (охранный PR), вместе с `lfs-usage.yml` |
| `.github/workflows/checks.yml` | `dfe0d8662fc1` | CI: `tools/check --ci` на Linux. **Без него гейт игры в CI не работает** | вне шагов карточки (охранный PR): главный пункт |
| `.github/workflows/lfs-usage.yml` | `889f5bffaa69` | Ежедневная проверка квоты LFS | вне шагов карточки (охранный PR) |
| `tests/tools/test_guards.py` | `ced1ae3c61ab` | Тесты охраны `180-days` (под её `tools/merge`, хуки). Против канона не запустятся | не нужны: у канона свои `tests/test_guard_*.py` |
| `tests/tools/test_merge.py` | `960f0c503bf3` | Тесты упрощённого `tools/merge` | не нужны, см. выше |

## 3. `docs/**`

| Путь | Решение | Что внутри | Следующий шаг |
|---|---|---|---|
| `docs/decisions/M0.md` | переносится как есть | Решения M0 по репозиторию игры, список шагов Oleksandr | шаг 7 (`M0.md`): привести к текущему порядку, сверить с реестром базы |
| `docs/team/costs-and-licenses.md` | переносится как есть | Расходы и лицензии (Claude, Codex, Unity, CI) | шаг 7 (`costs-and-licenses.md`) |
| `docs/team/unity-ticket.md` | переносится как есть | Текст тикета в Unity, адреса поддержки | шаг 7 (`unity-ticket.md`), текст даёт O |
| `docs/team/agreement-checklist.md` | переносится как есть | Темы договора о доходах (не юридическая консультация) | не в шагах 4–8, оставить как справку |
| `docs/art/refs/README.md` | переносится как есть | Правила референсов арта | — |
| `docs/team/humans.txt` | `main` (охранный) | См. раздел 2 | шаг 4 |
| `docs/team/machines.yaml` | `main` | См. раздел 2 | шаг 7 |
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
| `tools/machine-inventory.sh` | `4116578b5c33` | Дубль `.agents/skills/machine-inventory/scripts/machine-inventory.sh` | шаг 7 (слить с копией скилла `machine-inventory`) |
| `tools/machine-inventory.ps1` | `a57e60f85013` | Дубль скилла | шаг 7 |
| `tools/install-agent-guards*`, `tools/merge*`, `tools/lib/github.py` | см. раздел 2 | Канон | — |

В `main` остаются без изменений `tools/*.py` роя, `merge_policy.json`, `contracts`-пути, `swarm_*`.

## 5. `tests/**`

| Путь | Решение | Обоснование |
|---|---|---|
| `tests/tools/test_checks.py` | переименовывается в `tests/game_tools/test_checks.py` | Тесты гейта игры. Отдельный каталог не смешивает их с тестами роя при `discover -s tests`. Путь `FIXTURES` в файле обновлён. Запускается из `tools/check` (проверка `tools-tests`): 69 тестов |
| `tests/fixtures/**` | переименовывается в `tests/game_tools/fixtures/**` | Фикстуры `test_checks.py` |
| `tests/tools/test_guards.py`, `tests/tools/test_merge.py` | не переносятся | Тесты старой охраны, см. раздел 2. SHA в разделе 2 |
| `tests/*.py` роя | остаются как в `main` | 524 теста |

## 6. Что осталось сделать (нумерация шагов 0–8 — по карточке ЗР-01)

| Шаг карточки | Что есть в перенесённом | Осталось |
|---|---|---|
| 4: `humans.txt` | В `main` логины уже есть | Сверить с `gh api repos/cl4uneck/pig-game-development/collaborators`; правка только охранным PR |
| 5: `tools/github-bootstrap` и «опубликовать и доказать» 1.2–1.5 | Скрипт перенесён, `--dry-run` работает с канонической `tools/lib/github.py` | **Не запускать как есть, режим применения заблокирован в самом скрипте (код возврата 3).** Причины: `REPO_SETTINGS` ставит `allow_merge_commit: False` (сломает слияние PR с меткой `history-import`: `tools/merge` сливает их merge-коммитом) и `has_projects: True`, а `ensure_project` создаёт Project «180 DAYS» (решение команды 10.12.2026: доски Projects нет, см. `tools/swarm_github_setup.py`). Что нужно до запуска: убрать настройки слияния и доску либо заменить скрипт на `tools/swarm_github_setup.py`; метки свести с `tools/swarm_labels.json` (см. раздел 7). Затем 1.2–1.5 по Х-4 |
| 6: toolkit C-00 | `tools/check`, `env-check`, `versions.json` (это инструментарий игры, не toolkit) | `migrate_toolkit.py --check`; сверить `tools/versions.json` с реальными версиями на машинах |
| 7: `M0.md`, `costs-and-licenses.md`, `AGENTS.md`, `unity-ticket.md`, `machines.yaml` + `tools/machine-inventory.*` | Первые три документа и `unity-ticket.md` перенесены без правок; `machines.yaml` и опись остаются версией `main` и скилла | Правки по расхождениям из раздела 7; влить раздел «Unity» и «готово» в канонический `AGENTS.md` охранным PR; номер `#3719513` и текст тикета даёт L; слить `machines.yaml` с копией скилла без дублей |
| 8: сверка карточек toolkit | — | GD-01…14, ALL-01…06, L-04…L-20, PROD-*, C-07 с протоколом встречи |
| вне шагов карточки: CI гейта игры | `tools/check --ci` работает локально | Текст карточки не относит CI (`checks.yml`, `lfs-usage.yml`, `lfs_usage_alarm.py`, шаблоны) ни к одному шагу. Отдельный охранный PR; в нём же `local_gates` в `tools/merge_policy.json` += гейт игры `tools/check --ci` (иначе `tools/merge` его не запускает: сейчас там только `python3 -m unittest discover -s tests`) |
| LFS | `.gitattributes` направляет бинарные форматы в LFS | Проверить, что LFS включён на GitHub и есть квота (`tools/lfs-usage`) |
| `.gitattributes` | Для четырёх перенесённых `.cmd` добавлены построчные `eol=crlf` (в `180-days` у них был CRLF; в индексе LF) | Глобальные `* text=auto eol=lf`, `*.cmd text eol=crlf` по-прежнему не перенесены: затронули бы охранные `tools/merge.cmd`, `tools/install-agent-guards.cmd`; отдельный охранный PR |

## 7. Расхождения перенесённых документов с каноном (правки — шаг 7, сами документы в этом PR не правятся)

| Файл:строки | Что расходится | Куда уйдёт правка |
|---|---|---|
| `docs/decisions/M0.md:11, :24, :28, :30–34` | 0.0: «репозиторий только локальный», `~/work/180-days`, организацию создаёт другой участник, `git -C ~/work/180-days remote add/push`, запуск `tools/github-bootstrap <org>/<repo>` (в каноне скрипт вне `--dry-run` заблокирован, код 3: раздел 6, шаг 5), имена `180-days-game`/`180-days`. Факт: код в `cl4uneck/pig-game-development`, хостинг — личный аккаунт `cl4uneck` (ЗР-01, шаг 0) | `M0.md`: 0.0 закрыт участником C, ссылка на протокол встречи 9.12.2026 (шаг 7) |
| `docs/decisions/M0.md:37` | «только squash-слияние», `tools/github-bootstrap` включает squash. В каноне PR с меткой `history-import` сливаются merge-коммитом (`tools/merge`); настройки репозитория ставит `tools/swarm_github_setup.py` | `M0.md` (шаг 7) |
| `docs/decisions/M0.md:47` | ADR-007: поток «PR → ревью другого вендора → `accepted` → `tools/merge`». По `AGENTS.md` §8 (п. 1, 4): ревью делает `pr-reviewer` — сессия другого участника на другой модели (по возможности другого вендора), `accepted` ставит только человек из `humans.txt` и только для класса K4; сливает любой из трёх `tools/merge` | `M0.md` (шаг 7) |
| `docs/decisions/M0.md:101–102` | Ссылки на `tools/machine-inventory.sh/.ps1`, которых нет (в скилле `machine-inventory`); владельцы `<S|C>` вместо `<S\|L\|C>` | `M0.md` / `machines.yaml` (шаг 7) |
| `docs/team/costs-and-licenses.md:7, :14, :33–41` | Раздел «Ревью другого вендора»: `claude-code-action` с `CLAUDE_CODE_OAUTH_TOKEN` в CI, Codex «Automatic review», серая зона токена L. В рое ревьюят агенты участников (`pr-reviewer`, `AGENTS.md` §8 п. 4), без токена в CI | `costs-and-licenses.md` (шаг 7), заодно принятый риск лицензии Unity (РА-1) |
| `game/README.md:28–29` | `--output-dir /Users/<user>/work/180-days` и `--project-path …/180-days/game`: репозиторий теперь `pig-game-development`, а рабочие копии — worktree | `game/README.md` с карточкой создания проекта Unity (вне шагов 4–8) |
| `tools/github-bootstrap.py:LABELS` против `tools/swarm_labels.json` | Нет в каноне: `agent:claude`, `agent:codex`, `blocked` (в каноне `status:blocked`), `main-audit`, `type:bug`, `type:probe`, `found-after-green`, `lfs-usage`. Есть в обоих: `accepted`, `needs-human`, `type:task` (цвет и описание разные) | Свести метки с каноном при замене скрипта на `tools/swarm_github_setup.py` (шаг 5) |
| `docs/team/humans.txt:2` (охранный) | Упоминает метку `accepted` для K4: совпадает с каноном | — |
