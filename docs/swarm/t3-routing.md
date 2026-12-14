# Локальный селектор T3

`tools/t3_route.py` — read-only CLI на stdlib Python 3.10+. Он читает три локальных
JSON, печатает пригодный `target` для `delegate_task`, причины пропусков и требования
к исполнителю. Запуск делегата выполняет оркестратор с полученным target. Код 0 — выбор,
код 2 — структурированный отказ. Синтаксические ошибки аргументов обрабатывает argparse.

Это механизм исполнения **политики проекта**: выбранная модель должна подходить роли
по `AGENTS.md` §5. Формальное ревью PR выполняет агент другого участника
по §8 п. 4 на любой модели, допустимой для роли по §5.
Маршруты `compact_review` и `final_review` ниже относятся к необязательным
внутренним ревью. Для роли `3d-artist` маршрут `3d_model` требует точную пару
`codex / gpt-6.3-astra` на `high` и при её недоступности возвращает отказ.
Обе версии Astra доступны и в других классах задач.
Порядок провайдеров — по личным инструкциям участника (§5 п. 5); проверка квот
оркестратора и исполнителя — по §9 п. 8.

| Класс | Назначение | Порядок примера |
| --- | --- | --- |
| `standalone_runner` | Прогоны тестов/плейтестов, lint, поиск, логи | DeepSeek V4 Flash → V4.1 Flash Free → Qoder efficient/fast → Luna |
| `bounded_public_code` | Ограниченный код с проверяемой приёмкой | DeepSeek V4 Flash → V4.1 Flash Free → Qoder efficient/fast → Sol 6.1 medium |
| `3d_model` | Создание и доработка 3D-моделей в Blender | `codex / gpt-6.3-astra` (`high`) |
| `compact_review` | Малое внутреннее read-only ревью | Kiro Sonnet medium draining → Terra 6.1 medium → Astra 6.3 high |
| `final_review` | Финальное внутреннее ревью | Astra 6.3 high → Terra 6.1 medium |

Плейтест/search/lint — роли runner, отдельные маршруты не нужны. Анализ видео требует
отдельного подходящего инструмента. Kiro разрешён только в компактном маршруте,
при положительном остатке; обязательны чекпоинт после каждого шага и read-only режим.
Luna разрешена только для `standalone_runner`, не для кода или внутренних ревью
(матрица ролей `AGENTS.md` §5). Для сложного финального ревью выбирай Heavy.
Пример сначала предлагает Astra 6.3 на `high`. Terra 6.1 подходит для задач
уровня Balanced. Если в профиле остались только модели слабее требуемого тира,
выбери подходящую Heavy-модель по §5 вручную.
Для обоих ревью обязателен `--author-model`. Принимаются bare ID, `provider/model`
и отображаемое имя с effort, например `OpenAI/GPT-6.3 Astra (high)` или
`Kiro/Claude Sonnet 5.5 medium`. Пунктуация версии, регистр, префикс и суффикс
усилия не меняют идентичность. Селектор пропускает модель автора в обоих маршрутах.
Для автора, работавшего в Qoder, возьми ID фактически использованной модели
из записи прогона. Режимы `efficient` и `fast`
не идентифицируют модель. Если модель неизвестна или селектор её не распознаёт,
внутреннее ревью возвращает `unknown_author_model` с объяснением.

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
python3 tools/t3_route.py --profile "$HOME/.local/state/pig-routing/profile.json" --capabilities "$HOME/.local/state/pig-routing/capabilities.json" --quota "$HOME/.local/state/pig-routing/quota.json" --task standalone_runner --input-scope sanitized --expected-seconds 300
```

Windows PowerShell (Python Launcher, без сторонних пакетов):

```powershell
$inputsDir = Join-Path $env:LOCALAPPDATA 'pig-routing'
New-Item -ItemType Directory -Force $inputsDir
Copy-Item docs/swarm/t3-routing.example.json "$inputsDir/profile.json"
# В workspace оркестрации; UTF-8 подходит и для Windows PowerShell 5:
py -3 orchestration/quota_check.py --json | Out-File -Encoding utf8 "$inputsDir/quota.json"
# В репозитории разработки:
py -3 tools/t3_route.py --profile "$inputsDir/profile.json" --capabilities "$inputsDir/capabilities.json" --quota "$inputsDir/quota.json" --task compact_review --author-model codex/gpt-6.1-sol --expected-seconds 300
```

Проверь `python3 --version` / `py -3 --version` (>=3.10). В старой установке укажи
конкретный интерпретатор. Сохраняй только JSON, без Markdown fences и текста чата.

## Проверки и настройка

Кандидаты перечислены в `candidates`, порядок по классу — в `routes`. Машина без
локального `quota_check.py` может сформировать тот же JSON из проверенных квот
своих провайдеров. Используй канонические ключи `codex`, `opencode_freeinference`, `qoder_cli`, `kiro_cli` в `pools` и время
замера с часовым поясом в `checked_at`. Непроверенные пулы пропускай. Например,
для машины с одним доступным Codex запиши `{"checked_at": "<время замера>", "pools": {"codex": {"status": "OK"}}}`
после проверки лимита в T3.

`--prefer NAME`
поднимает только имя из текущего маршрута, не отменяя проверок. `--codex-only`
фильтрует строго по `driverKind=codex`, а не ID аккаунта. Default scope — `private`;
`opencode_freeinference` доступен для public/sanitized при подтверждённой поддержке `high`. Определяй scope по брифу, вложениям
и файлам, доступным делегату. Для работы в приватном checkout выбирай `private`.
Пулы `opencode_freeinference`, Qoder, Kiro и модель Luna пропускаются при финальном ревью.

Все статусы кроме OK отклоняются; WARN допускается только с `allow_warn: true`.
`opencode_freeinference`, Qoder и Kiro сверяются с квотой своего пула, определённого по провайдеру,
модели и драйверу; `pool` из профиля не может подменить квоту. Нулевые/отрицательные
credits отклоняются. Для Kiro положительный остаток обязателен. Для каждого
пула, включая Codex, обязателен `checked_at` с часовым поясом. Селектор принимает
возраст снимка от 0 до 900 секунд включительно. Если у пула есть собственный
`checked_at`, к нему применяется тот же предел. При сборе файла сохраняй
время фактической проверки квоты. Если источник читает кэш или журнал прошлых
запусков, сохрани время исходного измерения в `pools.<pool>.checked_at`.
Пул без подтверждённого времени замера исключи из снимка.
`fresh_quota_seconds` может только уменьшить допустимый возраст.

Границы допуска в UTC исключительные: Qoder — `2026-12-20T00:00:00Z`,
Kiro — `2027-01-01T00:00:00Z`. `expires_at`, `free_until_utc` и `trial_end`
из входов могут сократить срок. Для `trial_end` граница — начало дня UTC.
Для кандидата со сроком допуска укажи верхнюю оценку времени от вызова селектора до завершения делегата. Включи оставшиеся проверки, отправку задания, ожидание запуска и исполнение. Если задержка делает оценку неактуальной, пересчитай её и заново вызови селектор перед делегированием. Если верхняя оценка неизвестна, пропусти кандидата со сроком допуска.
Передай эту положительную оценку в секундах через `--expected-seconds`.
Для любого кандидата с ограниченным сроком селектор требует эту оценку и
допускает запуск, только когда `now + expected_seconds < expiry` для каждой границы.
Если оценка отсутствует или запуск выйдет за отведённое время, селектор проверяет
следующего кандидата. Маршрут без ограничений срока может использоваться без оценки.
Для Qoder опирайся на свежий статус доступа и остаток, если источник его возвращает.
`local_credits_used` отражает расход. `--prefer` соблюдает те же границы.
`--now` служит воспроизводимым тестам, в рабочей сессии используй реальные часы.

Для текущего provider ID проверяется `canRunChildTask`, для внешнего —
`canRunCrossProviderChildTask`. Модель и каждая опция должны присутствовать в живой
схеме. Допуск моделей, ролей и настроек закреплён в коде; профиль задаёт порядок,
доступные scopes и более строгие ограничения. Codex допускает Luna low/medium
(только рутина), Sol 6.1 и Terra 6.1 для компактных задач, а также Astra 6.2
и 6.3. Для Astra 6.3 доступны `medium` и `high`, включая `final_review`.
Для всех моделей Codex действуют верхняя граница `high` и `serviceTier: default`.
Qoder efficient/fast допускает только `mode: auto`; Kiro Sonnet 5.5 — только
`mode: semantic_reviewer` и `effortLevel: medium` для компактного ревью.

Для `opencode_freeinference` (драйвер `opencode`) пример сначала проверяет
`freeinference/deepseek-v4-flash` (`flash`), затем `opencode/deepseek-v4.1-flash-free`
(`flash-free`). Обе модели доступны только для `standalone_runner` и `bounded_public_code`.
Единственная допустимая настройка — `{"variant": "high"}`. Если живая схема модели
не предлагает `high` для `variant`, селектор переходит к следующему кандидату
(`unsupported_option:variant`). Даже если схема предлагает `max`, он запрещён по §5.
У пула нет фиксированной даты отключения в коде. Сроки из профиля и квоты обязательны,
если заданы.

`requirements` из профиля игнорируются. Выход содержит только фиксированные
требования Kiro: `checkpoint_after_each_step`, `compact_read_only_review`.
Успешный выбор не заменяет проверку роли, квот перед запуском и обязательную
независимую приёмку по `AGENTS.md`.
