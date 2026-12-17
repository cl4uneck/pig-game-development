# Среда S: s-mac, 2026-12-13; повторная проверка 2026-12-14

Статус: **базовый env-check пройден; полный setup подтверждён частично**.
Задача: [1.8.1 / #79](https://github.com/cl4uneck/pig-game-development/issues/79).
Исходный коммит разработки: `d6d814d82d7b0936a7c7508f2a41215182bbf042`.

## Повторная проверка 2026-12-14

В worktree задачи от `origin/main` `861a8c6`:

| Команда | Код | Результат |
| --- | --- | --- |
| `tools/env-check --write <tmp>/s-mac.json` | 0 | Вывод побайтно совпадает с `docs/team/env/s-mac.json`: `ok: true`, `missing_or_mismatched: []`, `human_pending: []`, `human_steps.unity.ready: true` |
| `tools/env-check --role full` | 1 | `claude-code`, `codex` отсутствуют в PATH (как в `s-mac-lead.json`) |
| `unity doctor --format json` | 0 | `auth.loggedIn: true`, `sessionState: stale` (как 2026-12-13; человеческий шаг `H-1.9-S`, #83) |

Критерий #79 (`env-check` с кодом 0 и JSON в `docs/team/env/s-mac.json`) выполнен.
Свежесть Unity-сессии и полный профиль `full` этим не подтверждаются и остаются
в [H-1.9-S / #83](https://github.com/cl4uneck/pig-game-development/issues/83) и
ограничениях ниже.

## Область и метод

В `docs/team/machines.yaml` на этом коммите у участника S зарегистрирована
только `s-mac`. Вторая машина S не заявлена; результаты Windows не приписываются
этому Mac. Ранее отчётов в `docs/team/env/` не было.

Проверки выполнены в worktree задачи без запуска редактора, установки программ,
изменения глобальных конфигов, входа в аккаунты, активации лицензии или принятия
условий. Основа: `production/setup/README.md`, `production/setup/macos.md`,
`production/swarm/human-steps.md` в `pig-game-base` и `tools/versions.json`
репозитория разработки. Последний определяет требования конкретного env-check.

## Доказательства

| Команда | Код | Результат |
| --- | --- | --- |
| `tools/env-check --write docs/team/env/s-mac.json` | 0 | Штатный профиль `member`: обязательные версии совпали, `human_pending: []` |
| `tools/env-check --role full --write docs/team/env/s-mac-lead.json` | 1 | Дополнительные требования полного набора не пройдены: `claude-code`, `codex` отсутствуют в PATH |
| `unity doctor --format json` | 0 | Проверки pass/info, но `auth.sessionState: stale` при `loggedIn: true` |
| `unity editors verify 6000.3.30f1 --format json` | 0 | Editor и четыре модуля имеют статус `ok` |
| `unity editors modules 6000.3.30f1 --format json` | 0 | Установлены `linux-il2cpp`, `linux-mono`, `mac-il2cpp`, `windows-mono` |
| `dotnet --list-sdks` | 0 | SDK `10.0.405` |
| `dotnet tool list --global` | 0 | `csharp-ls 0.28.0` |
| `arch -x86_64 /usr/bin/true` | 0 | Rosetta запускает x86_64 |
| `tools/install-agent-guards --check` (основной checkout) | 0 | Охранные правила, хуки и LFS настроены |
| `python3 .agents/skills/machine-inventory/scripts/merge_inventory.py --check` (основной checkout) | 0 | Опись `s-mac` уже собрана 2026-12-11 |
| `git diff --check` | 0 | Нет ошибок пробелов |
| `python3 tools/supervisor_sync.py --dry-run --check-links` | 0 | `policy_violations: []`, `link_issues: []` |

Машинные отчёты: [member](s-mac.json), [lead](s-mac-lead.json),
[дополнительные проверки setup](s-mac-setup.json). Первые два — прямой вывод
`tools/env-check`, без редактирования результата. В setup-отчёте из `doctor`
оставлены только поля диагностики: без `recentLog` и данных аккаунта.

macOS `27.0.1 (26A434)`, arm64, 24 ГиБ RAM; свободно около 70 ГиБ.
Unity CLI `1.3.0`, Editor `6000.3.30f1`, changeset `2fdaaa454674`;
Blender `5.2.5`, T3 Code `0.1.16`, Git LFS `3.8.1`, gh `2.106.0`.
Unity Hub.app в `/Applications` отсутствует; setup предписывает CLI без Hub.

## Ограничения и продолжение

- `claude` и `codex` не найдены в PATH и стандартных местах установки
  (`~/.local/bin`, `~/.claude/local`, `/opt/homebrew/bin`, `/usr/local/bin`;
  каталог `~/.nvm/versions/node` отсутствует). Это не доказывает отсутствие
  встроенных runtime T3. Для полного setup нужны проверяемые самостоятельные
  CLI и проверка их авторизации; в рамках зоны документов они не устанавливались.
- `preflight`, который вызывает env-check, возвращает `auth/license/active/terms:
  true`, однако `doctor` одновременно сообщает `stale`. Поэтому код 0 профиля
  `member` не служит доказательством свежего OAuth или успешного запуска Editor.
  Повторный вход при необходимости выполняет владелец, затем нужно повторить
  диагностику. Команды входа/лицензии/условий здесь не выполнялись.
- `python3` в текущем PATH — системный `3.9.6`; wrapper `tools/env-check`
  корректно нашёл Python `3.12.16`. Для прямых скриптов с требованием 3.12+
  следует явно выбирать подходящий интерпретатор.
- Активны Command Line Tools; наличие полного Xcode отдельно не проверялось.
  macOS IL2CPP этим отчётом
  не подтверждается. CLI-only проверки не подтверждают Screen Recording,
  Local Network, запуск GUI, рендер, сборки, питание и поведение блокировки экрана.
  Такие smoke-тесты из setup не запускались: у задачи `unity_editor: false`.
- `infra/macos/Brewfile` в репозитории отсутствует; `brew bundle check`
  по черновому пути из setup не запускался. Наличие Homebrew и применение
  Brewfile этим отчётом не подтверждаются.

PR ссылается на задачу через `Refs`, не закрывает её автоматически. Критерий
`env-check exit 0` для `member` выполнен; заявлять полный setup ведущего и
проверенную свежесть Unity-сессии по этим данным нельзя.
