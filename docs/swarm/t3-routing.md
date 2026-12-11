# Локальный селектор T3

`tools/t3_route.py` — read-only CLI на stdlib Python 3.10+. Он читает три локальных
JSON, печатает пригодный `target` для `delegate_task`, причины пропусков и требования
к исполнителю. Запуск делегата выполняет оркестратор с полученным target. Код 0 — выбор,
код 2 — структурированный отказ. Синтаксические ошибки аргументов обрабатывает argparse.

Это механизм исполнения **политики проекта**: выбранная модель должна подходить роли
по `AGENTS.md`. Для ревью PR правила GitHub и требование другого участника
проверяй отдельно в штатном процессе.

| Класс | Назначение | Порядок примера |
| --- | --- | --- |
| `standalone_runner` | Прогоны тестов/плейтестов, lint, поиск, логи | Packet → Qoder efficient/fast → Luna |
| `bounded_public_code` | Ограниченный код с проверяемой приёмкой | Packet → Qoder efficient/fast → Luna |
| `compact_review` | Малое read-only ревью | Kiro Sonnet draining → Sol 6.1 → Sol 6.2 |
| `final_review` | Финальное ревью умной моделью | Sol 6.2 high |

Плейтест/search/lint — роли runner, отдельные маршруты не нужны. Анализ видео требует
отдельного подходящего инструмента. Kiro разрешён только в компактном маршруте,
при положительном остатке; WARN требует чекпоинта после каждого шага. Для финального маршрута укажи
`review_level: "heavy"` у модели, допущенной к роли по `AGENTS.md`. Для обоих ревью обязателен `--author-model` (bare либо
`provider/model`); версии `5.5` и `5-5` считаются одной моделью.

## Подготовка входов

1. Создай каталог **вне Git**. Скопируй `docs/swarm/t3-routing.example.json` в него.
   Замени условные `local-*` на ID провайдеров этой машины; проверь модели, сроки,
   приоритет и допустимые scopes по политике проекта. Профиль контрибьютора не меняй.
2. В T3 вызови `orchestrator_capabilities`. Сохрани его JSON `structuredContent`
   как `capabilities.json` (допустим и объект с ключом `structuredContent`). Нужны
   `inheritedProviderInstanceId`, `providers[].providerInstanceId`, `driverKind`,
   оба разрешения запуска, `models[].id`, `options[].id/values`. Если краткий список
   не содержит модель, сделай точечный запрос capabilities для этого провайдера/модели
   по актуальной схеме инструмента и обнови локальный снимок, сохранив остальные
   провайдеры. Отсутствие модели не означает доступность; селектор её не угадывает.
3. Собери свежий `quota.json` командой ниже в локальном workspace с `orchestration/`.
   Отчёт содержит `checked_at`, `pools` со статусами и при наличии
   `remaining_credits`/`free_until_utc`. Храни рабочие профили и снимки вне Git.
   Перед делегированием подготовь бриф и вложения в пределах выбранного scope, исключив секреты.

macOS/Linux (замени пути на свои):

```sh
mkdir -p "$HOME/.local/state/pig-routing"
cp docs/swarm/t3-routing.example.json "$HOME/.local/state/pig-routing/profile.json"
# В workspace оркестрации:
python3 orchestration/quota_check.py --json > "$HOME/.local/state/pig-routing/quota.json"
# В репозитории разработки, после сохранения capabilities.json из T3:
python3 tools/t3_route.py --profile "$HOME/.local/state/pig-routing/profile.json" --capabilities "$HOME/.local/state/pig-routing/capabilities.json" --quota "$HOME/.local/state/pig-routing/quota.json" --task standalone_runner --input-scope sanitized
```

Windows PowerShell (Python Launcher, без сторонних пакетов):

```powershell
$inputsDir = Join-Path $env:LOCALAPPDATA 'pig-routing'
New-Item -ItemType Directory -Force $inputsDir
Copy-Item docs/swarm/t3-routing.example.json "$inputsDir/profile.json"
# В workspace оркестрации; UTF-8 подходит и для Windows PowerShell 5:
py -3 orchestration/quota_check.py --json | Out-File -Encoding utf8 "$inputsDir/quota.json"
# В репозитории разработки:
py -3 tools/t3_route.py --profile "$inputsDir/profile.json" --capabilities "$inputsDir/capabilities.json" --quota "$inputsDir/quota.json" --task compact_review --author-model codex/gpt-6.1-sol
```

Проверь `python3 --version` / `py -3 --version` (>=3.10). В старой установке укажи
конкретный интерпретатор. Сохраняй только JSON, без Markdown fences и текста чата.

## Проверки и настройка

Кандидаты перечислены в `candidates`, порядок по классу — в `routes`. Машина без
локального `quota_check.py` может сформировать тот же JSON из проверенных квот
своих провайдеров. Используй `pool` каждого кандидата как ключ в `pools` и время
замера с часовым поясом в `checked_at`. Непроверенные пулы пропускай. Например,
для машины с одним доступным Codex запиши `{"checked_at": "<время замера>", "pools": {"codex": {"status": "OK"}}}`
после проверки лимита в T3.

`--prefer NAME`
поднимает только имя из текущего маршрута, не отменяя проверок. `--codex-only`
фильтрует строго по `driverKind=codex`, а не ID аккаунта. Default scope — `private`;
Packet доступен для public/sanitized. Определяй scope по брифу, вложениям
и файлам, доступным делегату. Для работы в приватном checkout выбирай `private`.
Пулы Packet, Qoder, Kiro и модель Luna пропускаются при финальном ревью.

Все статусы кроме OK отклоняются; WARN допускается только с `allow_warn: true`.
Packet, Qoder и Kiro сверяются с квотой своего пула. Нулевые/отрицательные credits отклоняются. Для пробных и draining пулов в примере
задан `fresh_quota_seconds: 900`: старые и будущие снимки отклоняются. Не удаляй это
поле для исчерпываемого пула. ISO-даты требуют часовой пояс; на границе `now >= expiry`
кандидат закрывается. `free_until_utc` и `trial_end` из квоты добавляют верхние границы.
Для даты `trial_end` граница — начало дня UTC. Для Qoder опирайся на свежий статус
доступа и остаток, если источник его возвращает. `local_credits_used` отражает расход.
В примере Packet остаётся доступен при WARN до 16 декабря, 00:00 UTC.
Для Qoder верхняя граница — 20 декабря UTC, для расходования остатка Kiro —
1 января UTC. `--prefer` соблюдает те же границы.
`--now` служит воспроизводимым тестам, в рабочей сессии используй реальные часы.

Для текущего provider ID проверяется `canRunChildTask`, для внешнего —
`canRunCrossProviderChildTask`. Модель и каждая опция должны присутствовать в живой
схеме. Codex использует `reasoningEffort` и `serviceTier: default`; Qoder efficient/fast
только `mode: auto`, Kiro `mode: semantic_reviewer`, Packet без опций. Значения выше
high и платный serviceTier отвергаются. Успешный выбор не заменяет проверку роли,
квот перед запуском и обязательную независимую приёмку по `AGENTS.md`.
