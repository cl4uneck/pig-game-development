# ЗР-07: замеры Unity и checks

Дата сводки: 2026-12-15. Статус: **замеры завершены**; [ЗР-07](https://github.com/cl4uneck/pig-game-development/issues/74). Сводка измерений и выбранных настроек для o-mac.

## Холодный импорт и Library

Источник: [PR #524, раздел «Замеры ЗР-07»](https://github.com/cl4uneck/pig-game-development/pull/524); опубликован до слияния 2026-12-13. SHA проекта `a5c57b5b8d0dda97455de0b665d01b39276d3c8f`, lead-mac, Apple M4 Pro, 24 ГБ, macOS, Unity `6000.3.30f1`, CLI `1.3.0`. Пустой URP-проект с пакетами C1, без игрового контента; глобальный кэш пакетов UPM прогрет. Первое открытие со скачиванием пакетов не измерено.

Перед каждым прогоном удаляли `game/Library`, выполняли `unity open <путь к game> --batchmode --until-ready --timeout 1500 --format json`; время — `data.ready.elapsedSeconds`. Затем `unity close --if-saved` и `du -sh game/Library`. Путь здесь обозначает абсолютный путь к проекту.

| Прогон | Импорт, с | Library, КБ по таблице источника |
| --- | ---: | ---: |
| 1 | 41 | 2 403 752 |
| 2 | 37 | 2 403 500 |
| 3 | 38 | 2 403 472 |
| Медиана | 38 | 2 403 500 |

Источник одновременно приводит округление 2,3 ГБ и значения в КБ; точное соглашение об единицах и байтовый вывод не сохранены, поэтому пересчёт в байты ненадёжен. Эти цифры характеризуют только указанный пустой проект и тёплый UPM-кэш. Они полезны для предварительной оценки места на отдельную `Library`, но не определяют число worktree или необходимость общего кэша для проекта с контентом.

## GitHub Actions: checks

Источник: [PR #1130](https://github.com/cl4uneck/pig-game-development/pull/1130), [run 49393922449](https://github.com/cl4uneck/pig-game-development/actions/runs/49393922449), событие `pull_request`, SHA `682e73b548c89df3d3901c2f9b413714f5312f35`, 2026-12-14 UTC. Три попытки одного run на одной голове завершились `success`; `unity-scope` и `unity-gate` были `skipped`. Получали `gh run view 49393922449 --repo cl4uneck/pig-game-development --json databaseId,headSha,headBranch,status,conclusion,attempt,event,workflowName,jobs,url,createdAt,updatedAt`, а также `gh api repos/cl4uneck/pig-game-development/actions/runs/49393922449/attempts/<номер>` и `/attempts/<номер>/jobs`; timing — `gh api repos/cl4uneck/pig-game-development/actions/runs/49393922449/timing` после каждой попытки. Повторные попытки выполнены через `gh run rerun 49393922449 --repo cl4uneck/pig-game-development`.

В таблице длительность workflow вычислена как `updated_at - run_started_at`, а job — `completed_at - started_at`; это интервалы по меткам API, не сумма времени jobs и не ожидание с момента создания PR. Секунды — результат вычитания, не отдельные сырые поля API. Timing API вернул `run_duration_ms` 57000, 65000, 67000 соответственно.

| Попытка | `run_started_at` UTC | `updated_at` UTC | Workflow, с | diff, с | python, с | dotnet, с |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 1 | 21:11:57 | 21:12:54 | 57 | 6 | 53 | 51 |
| 2 | 21:51:14 | 21:52:19 | 65 | 6 | 41 | 58 |
| 3 | 21:53:39 | 21:54:46 | 67 | 6 | 59 | 47 |
| Медиана | — | — | 65 | 6 | 53 | 51 |

Jobs пересекаются во времени, поэтому их длительности нельзя складывать как wall time. Timing API возвращал `billable.UBUNTU.total_ms = 0` после каждой попытки; в последнем ответе агрегат за 12 job runs также равен 0. Это значение API при ненулевых интервалах jobs не доказывает стоимость, тариф, остаток бесплатной квоты или месячный бюджет. Медиана 65 с относится только к этому составу `checks`, а не к CI с работающим Unity-gate.

## Локальный Unity-gate на o-mac

15.12.2026, Apple M4 Pro, 24 ГиБ, macOS 27.0.1, Unity 6000.3.30f1 arm64, CLI 1.3.0, Win64 Mono. Все попытки стартовали с чистого `5de832ee253a7b4888701c96331311091918a56a`. На машине оставались фоновые приложения. Один редактор занимал оба слота через внешнюю эксклюзивную резервацию. Поэтому гейт не запрашивал второй слот. Перед каждым стартом проверяли SHA и чистоту дерева, между прогонами сохраняли одинаковые изменения Unity отдельно от Git и возвращали исходные настройки URP и проекта. Локальную `Library` сохраняли.

Команда из корня worktree для каждого каталога отчёта (`n` принимает значения `warmup`, `1`, `2`, `3`, `4`).

```sh
python3 tools/unity_slot.py run --exclusive --project-path "$PWD/game" --timeout 60 -- \
  python3 tools/checks/unity_gate.py --no-slot --report-dir "Reports/zr07/$n"
```

По `gate.json` берём `duration_s` всего гейта и отдельных этапов в секундах. Время ожидания внешнего слота исключено. Каждый полный тёплый прогон завершился с `pass`, кодом 0, EditMode 74/74, PlayMode 4/4 и успешной сборкой.

| Каталог | Старт UTC | recompile | EditMode | PlayMode | build | Весь гейт |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 2 | 19:16:54 | 39,179 | 96,109 | 13,342 | 19,254 | 167,960 |
| 3 | 19:19:42 | 38,208 | 96,353 | 13,381 | 19,451 | 167,479 |
| 4 | 19:22:30 | 30,536 | 93,108 | 13,126 | 19,283 | 156,140 |
| Медиана | — | 38,208 | 96,109 | 13,342 | 19,283 | 167,479 |

Вне медианы остались холодный прогрев с полной сборкой (255,534 с, код 0) и прерванная попытка 1 (34,676 с, код гейта 1). В ней `recompile --strict` вернул 6 (`COMMAND_FAILED`, некорректный ответ Pipeline, в логе `ObjectDisposedException`). После `status --until-ready` с кодом 12 и подтверждения отсутствия редактора начали новую попытку. Медиана характеризует успешный прогон, время восстановления после сбоя в неё не входит.

До прогрева `memory_pressure -Q` показывал 51 %, на диске было 87 ГиБ свободно. При импорте давление выросло с 1 до 2, `sysctl vm.swapusage` показал рост общего объёма с 6144 до 7168 МиБ. Свободные 968 МиБ в уже выделенном swap не задавали предел расширения. Перед попытками 2–4 уровень давления был 1, доля свободной памяти 55/55/56 %, свободно 83 ГиБ диска, занято 6678 МиБ swap. Размер `Library` по `du -sk` составлял 2 673 008 / 2 842 196 / 2 885 328 КиБ. За серию счётчик Swapouts в `vm_stat` остался на 15 936 224.

## Выбор настроек

Параметры записаны в [tools/versions.json](../../../tools/versions.json) как рекомендации для планирования. Исполнение гейта и workflow не меняется.

- По [ADR-020](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-020-local-unity-gate.md) проверяем каждую голову PR с изменениями `game/**` или `sim/**` локально. Дополнительный полный прогон на интегрированной голове проводим перед шлюзом майлстоуна, если для неё ещё нет результата. Это экономит около трёх минут на каждом повторе одной головы.
- На o-mac держим до двух активных worktree с отдельными локальными `Library` по числу слотов. При наблюдаемом максимуме это около 5,5 ГиБ на два кэша без сборок. Первый импорт и сборку выполняем по одному с эксклюзивной резервацией. Время и расход памяти двух одновременных сборок здесь не проверяли.
- Оставляем штатные 900 с ожидания слота и блокировки гейта. Этого хватает на три последовательных прогона по 255,534 с с запасом. Для внешней резервации в серии хватило 60 с при свободной очереди. Длину очереди под нагрузкой не измеряли.
- Дополнительные прогоны Unity оставляем локальными, платное превышение не разрешаем ([ADR-007](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-007-repo-and-collaboration.md)).

## Стоимость Actions: проверка 16.12.2026

На `d0d49839ea81476264978ba93fe143ae9c67edde` проверены `.github/workflows/*.yml`: все пять объявленных jobs в `checks.yml` и `main-checks.yml` используют стандартный GitHub-hosted `ubuntu-latest`; других workflow с `runs-on` нет. `checks` запускает три jobs на PR, `main-checks` — gate на push в main и report-failure только при ошибке. Unity-gate локальный по ADR-020. Команда `gh api repos/cl4uneck/pig-game-development --jq '{visibility,private,default_branch}'` вернула `public`, `false`, `main`. [GitHub Docs: Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) подтверждает: стандартные GitHub-hosted runners в публичных репозиториях бесплатны и не расходуют включённый compute; larger runners платные даже в публичных. Выбранный и действующий вариант — стандартные hosted runners без изменений настроек.

Для воспроизведения: `gh run list -R cl4uneck/pig-game-development --workflow checks --limit 12 --json databaseId,status,conclusion,headSha,createdAt,url`, затем `gh api 'repos/cl4uneck/pig-game-development/actions/runs/<run_id>/jobs?per_page=100'`. Ниже интервалы `completed_at - started_at` успешных jobs, секунды; все указали `ubuntu-latest`. Это время job, включая её шаги, не ожидание в очереди и не списание.

| Run, 15.12.2026 UTC | SHA головы | diff | python | dotnet | Сумма округлённых jobs, мин |
| --- | --- | ---: | ---: | ---: | ---: |
| [49673884760](https://github.com/cl4uneck/pig-game-development/actions/runs/49673884760) | `0238dc77270035f7e9fe65e6f0115b62765564f1` | 4 | 62 | 46 | 4 |
| [49673139199](https://github.com/cl4uneck/pig-game-development/actions/runs/49673139199) | `5717b916b66310d0c1b9a6dc27b270a1549808f0` | 4 | 56 | 42 | 3 |
| [49664214781](https://github.com/cl4uneck/pig-game-development/actions/runs/49664214781) | `290f72a074c639d4ae4cbaeb22d85ea4b0e8f297` | 5 | 60 | 46 | 3 |

Медиана суммы округлённых jobs — 3 мин; консервативный пример из PR #1235 — 4 мин × 450 попыток = 1800 мин/мес. `python3 tools/ci_cost.py --minutes-per-run 4 --prs-per-month 450 --visibility public` вернул код 0: `1800` минут, `$0.00/month`, `PASS` для compute этих стандартных runners. Параметр `--prs-per-month` используется здесь как число попыток, включая повторы, а не как измеренное число PR. Ранее приведённые 2000 минут и экстраполяция 3429 минут — сценарий для частного репозитория, а не ограничение compute публичного development. Поле `actions_monthly_minutes_scenario: 2000` в `tools/versions.json` — исторический сценарий, не фактическая квота этого репозитория.

Расчёт не равен фактическому billing всего аккаунта и не учитывает другие репозитории, платные runners или storage. `main-checks` загружает `Reports/check.json` как artifact и использует npm cache; отдельный срок хранения в workflow не задан. По GitHub Docs artifacts делят лимит хранения с GitHub Packages, cache имеет отдельный лимит на репозиторий; хранение и превышения нужно проверять отдельно. Фактические расходы аккаунта и потребление storage здесь не проверены, поэтому совокупный счёт меньше $1 не доказан. При смене видимости development на private, типа runner, тарифа либо состава workflow заново проверить настройки, текущую документацию GitHub, расход аккаунта и storage, затем пересчитать бюджет до принятия решения.
