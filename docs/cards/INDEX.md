# Индекс карточек людей

Файл генерирует `tools/cards/check_cards.py --index`. Руками не правьте: правьте карточки и `coverage.json`.

**Начните с C-00** (Перенести инструментарий в репозиторий игры, [`00-bootstrap.md`](00-bootstrap.md)): без неё входы остальных карточек не найдутся в репозитории игры.

## Все карточки

| ID | Карточка | Ведёт | Майлстоун | Файл |
|---|---|---|---|---|
| C-00 | Перенести инструментарий в репозиторий игры | C (исполнитель, токен C до L-20) | M1a, сразу после 1.2, первой из всех карточек | [`00-bootstrap.md`](00-bootstrap.md) |
| ALL-01 | Решение 0.6: CC0 как запасной путь, `gore_level`, чувствительность | S предлагает | M0 (0.6) | [`ALL-decisions.md`](ALL-decisions.md) |
| ALL-02 | Таблица делегирования приёмки и «принято с замечаниями» | C предлагает (харнесс) | M1b, до первого дайджеста | [`ALL-decisions.md`](ALL-decisions.md) |
| ALL-03 | Голосовой чат и пауза в онлайне | O предлагает (сеть) | M2 | [`ALL-decisions.md`](ALL-decisions.md) |
| ALL-04 | Референсы стиля (0.8) | S через агента | M0 (0.8), до старта 2.5 | [`ALL-decisions.md`](ALL-decisions.md) |
| ALL-05 | Захват движений участников для людей (FreeMoCap) | O предлагает (лицензии) | M2 (если 2.14 не проходит пробу качества), иначе до M4 | [`ALL-decisions.md`](ALL-decisions.md) |
| ALL-06 | Приёмку ставит только человек: машинный аккаунт агентов (предложение C5) | C предлагает (харнесс) | M1a, до L-20 и PROD-C1 | [`ALL-decisions.md`](ALL-decisions.md) |
| C-01 | Аккаунты и машины для сессий через Steam | C | M1a–M1b (1.7, 1.14) | [`C-coop-qa.md`](C-coop-qa.md) |
| C-02 | Сессия уровня T3 на двух машинах (повторяется) | C | M1b (1.14), M2 (2.1), M3 | [`C-coop-qa.md`](C-coop-qa.md) |
| C-03 | Шлюз B: четыре игрока через Steam | C | M4 | [`C-coop-qa.md`](C-coop-qa.md) |
| C-04 | Сессии через SDR в разных регионах | C | M5 | [`C-coop-qa.md`](C-coop-qa.md) |
| C-05 | Локальные снимки и видео на GPU автора PR | C | M1b | [`C-coop-qa.md`](C-coop-qa.md) |
| C-06 | Проверка на Steam Deck и геймпадах | C (или владелец Deck из L-16) | M2 (2.19, геймпады), M4 (Deck), M6 | [`C-coop-qa.md`](C-coop-qa.md) |
| C-07 | Внешние люди: тестеры, носители английского, четвёртый игрок | C | M2 (набор), M3, M4, M5 | [`C-coop-qa.md`](C-coop-qa.md) |
| L-01 | Тикет Unity (0.3) и правило по умолчанию | O | M0 (0.3) | [`L-steam-legal.md`](L-steam-legal.md) |
| L-02 | Оба вендора агентов и условия Codex | O | M0 | [`L-steam-legal.md`](L-steam-legal.md) |
| L-03 | Правки ADR-005 и ADR-007: сгенерированные ассеты и шейдер | O | M1b (1.13) | [`L-steam-legal.md`](L-steam-legal.md) |
| L-04 | Стек UI и звук без AudioMixer (ADR-013) | O | M2, до 2.18 и 2.19 | [`L-steam-legal.md`](L-steam-legal.md) |
| L-05 | Номера задач и ADR без столкновений | O | M1a, до разбора бэклога M2 | [`L-steam-legal.md`](L-steam-legal.md) |
| L-06 | Next Fest, страница «Скоро» и бриф трейлера | O | M0 | [`L-steam-legal.md`](L-steam-legal.md) |
| L-07 | Анкета контента Steam и рейтинг для Германии (2.9) | O | M2 (2.9, черновик), M5 (до «Скоро») | [`L-steam-legal.md`](L-steam-legal.md) |
| L-08 | Онбординг Steamworks: соглашение, налог, банк, взнос | O (или юридический владелец аккаунта Steamworks (по 0.4)) | M2, первая неделя (2.11), если выбран свой AppID | [`L-steam-legal.md`](L-steam-legal.md) |
| L-09 | Сборочный аккаунт, Steam Guard и секреты релиза | O | M4 (сборки в закрытую ветку) | [`L-steam-legal.md`](L-steam-legal.md) |
| L-10 | Проверки Valve с запасом: магазин, Playtest, сборка, Deck | O | M5 (Playtest, пробный прогон), M6 | [`L-steam-legal.md`](L-steam-legal.md) |
| L-11 | Перед релизом: 5 минут через клиент, Cloud, Release App | O | M5 (Cloud), M6 (релиз) | [`L-steam-legal.md`](L-steam-legal.md) |
| L-12 | Steam Input: глифы, токены, экранная клавиатура | O | M2, до 2.19 | [`L-steam-legal.md`](L-steam-legal.md) |
| L-13 | Юрист без бюджета | O | M4 (поиск), M6 (ответы) | [`L-steam-legal.md`](L-steam-legal.md) |
| L-14 | Мощность агентов и порядок урезания объёма | O | M0–M2 (порядок урезания), выход M2 (проекция) | [`L-steam-legal.md`](L-steam-legal.md) |
| L-15 | M2: ядро и производство | O | M1b, до старта M2 | [`L-steam-legal.md`](L-steam-legal.md) |
| L-16 | Steam Deck и эталонный ПК (0.7) | O | M0 (0.7) | [`L-steam-legal.md`](L-steam-legal.md) |
| L-17 | Лицензии кода и SDK: THIRD_PARTY_NOTICES | O | M1b–M2 | [`L-steam-legal.md`](L-steam-legal.md) |
| L-18 | Решение 0.5: как сборка kill-теста попадает к тестерам | O предлагает | M0 (0.5) | [`L-steam-legal.md`](L-steam-legal.md) |
| L-19 | Решение 0.4b: договор участников | O предлагает | M0 (0.4b) | [`L-steam-legal.md`](L-steam-legal.md) |
| L-20 | Машинный аккаунт агентов и список людей для приёмки | O | M1a, до PROD-C1 (`tools/merge`) | [`L-steam-legal.md`](L-steam-legal.md) |
| NR-10 | Нарративная библия игры | S | M2, недели 2–3 (до NR-01 и до 2.7; неделя 1 — только NR-00 и GD-01, чтобы S уложился в 5 ч, PROD-S1) | [`S-narrative.md`](S-narrative.md) |
| NR-01 | Тон-гайд, рубрика и глоссарий | S | M2, до старта титров 2.7 (NR-15) | [`S-narrative.md`](S-narrative.md) |
| NR-11 | Пролог «Пуповина»: сценарий и подсказки | S | M2 (сценарий), M3 (тексты и ролик) | [`S-narrative.md`](S-narrative.md) |
| NR-05 | Формат событий и катсцен (Р2) | S | M3, сразу после kill-теста | [`S-narrative.md`](S-narrative.md) |
| NR-12 | Пачка событий стадии N (повторяется) | S | M4 (стадия 1), M5 (стадия 2), M6 (стадии 3–4) | [`S-narrative.md`](S-narrative.md) |
| NR-13 | Развилки, концовки и бирка | S | M3 (1 развилка и бирка), M4 (стадия 1: 3–5 развилок, 2–3 концовки), M5, M6 | [`S-narrative.md`](S-narrative.md) |
| NR-07 | Журнал знаний: факты без выдумок | S | M4 (стадия 1), M5 (стадия 2), M6 (стадии 3–4) | [`S-narrative.md`](S-narrative.md) |
| NR-14 | Тексты черт, способностей, пород и хряка | S | M3 (1 черта и 1 способность), M4 (8–12), M5 (15–20), M6 (25–35) | [`S-narrative.md`](S-narrative.md) |
| NR-15 | Титры роликов смерти | S | M2 (3 причины 2.7), M4 (все причины) | [`S-narrative.md`](S-narrative.md) |
| NR-03 | Сборка текстов kill-теста | S | M3 | [`S-narrative.md`](S-narrative.md) |
| NR-09 | Тексты магазина, ачивки, Rich Presence и раскрытие ИИ | S (тон) | M5 (черновик и пробный прогон магазина), M6 (финал) | [`S-narrative.md`](S-narrative.md) |
| NR-16 | Название игры (Р29) | S предлагает | M3–M4, до L-06 (из M2 перенесено ради нагрузки S, PROD-S1) | [`S-narrative.md`](S-narrative.md) |
| NR-17 | Катсцены стадии N (повторяется) | S | M4, M5, M6 | [`S-narrative.md`](S-narrative.md) |
| NR-18 | Тексты хаба, меню, настроек, журнала гостя и патч-ноутов (M4–M6) | S | M4–M6 | [`S-narrative.md`](S-narrative.md) |
| NR-19 | Субтитры звуков `gameplay_critical` | S | M4 | [`S-narrative.md`](S-narrative.md) |
| ANIM-S1 | Приёмка базовой свиньи (проба 2.6) | S | M2 | [`anim-acceptance-S.md`](anim-acceptance-S.md) |
| ANIM-S2 | Читаемость действий свиньи в kill-тесте (необязательно) | S | M3 | [`anim-acceptance-S.md`](anim-acceptance-S.md) |
| ANIM-S3 | Порода и серия роста (M4–M6) | S | M4 (3 породы), M5, M6 | [`anim-acceptance-S.md`](anim-acceptance-S.md) |
| ANIM-S4 | Работник (арт, M4) | S | M4 | [`anim-acceptance-S.md`](anim-acceptance-S.md) |
| ANIM-ALL1 | Тон роликов смерти (проба 2.7) | S ведёт голосование | M2 | [`anim-acceptance-S.md`](anim-acceptance-S.md) |
| ANIM-L1 | Чужие движения для людей: можно ли (Р26) | O готовит | M2 (если нужен запасной путь 2.6), иначе до M4 | [`anim-acceptance-S.md`](anim-acceptance-S.md) |
| ART-S1 | Палитра и стиль предметов (проба 2.5) | S | M2 (2.5) | [`art-acceptance-S.md`](art-acceptance-S.md) |
| ART-S2 | Свинья: породы, стадии, вес (проба 2.6 и новые породы) | S | M2 (2.6); породы 2–6 — M4 | [`art-acceptance-S.md`](art-acceptance-S.md) |
| ART-S3 | Люди и собаки (проба 2.14 «Персонажи-люди») | S | M2–M3 (2.14), ветеринар и собака — M4 | [`art-acceptance-S.md`](art-acceptance-S.md) |
| ART-S4 | Свет стадии N (повторяется) | S | M2 (2.5, свет пробы), M4 (стадия 1), M5–M6 (стадии 2–4) | [`art-acceptance-S.md`](art-acceptance-S.md) |
| ART-S5 | Кит модулей стадии N (повторяется) | S (золотые и ключевые модули) | M4 (стадия 1, срез кита в начале M4), M5–M6 (стадии 2–4) | [`art-acceptance-S.md`](art-acceptance-S.md) |
| AUI-C1 | Скачать звуки по списку агента | C (запасной — S) | M2 (2.18), затем M3–M6 | [`audio-ui.md`](audio-ui.md) |
| AUI-C2 | Выбрать звуки на слух до скачивания | C (шумы, звуки UI) | M2 (2.18), M3–M6 | [`audio-ui.md`](audio-ui.md) |
| AUI-S1 | Прослушать звуковой банк и принять его | S | M2 (2.18: 2 банка), M3 (заглушки), M4–M6 | [`audio-ui.md`](audio-ui.md) |
| AUI-S2 | Выбрать музыку | S | M4 (меню, хаб, стадия 1, погоня), M5, M6 | [`audio-ui.md`](audio-ui.md) |
| AUI-S3 | Принять экраны интерфейса и выбрать шрифт | S | M2 (2.19), M3–M6 | [`audio-ui.md`](audio-ui.md) |
| AUI-S4 | Принять иконки, бирку и иллюстрации журнала | S | M3 (бирка в серых болванках), M4–M6 | [`audio-ui.md`](audio-ui.md) |
| AUI-L1 | Лицензии звука и шрифтов, запрос во Freesound | O | M1b–M2, до первой партии AUI-C1 | [`audio-ui.md`](audio-ui.md) |
| AUI-ALL1 | Решения: субтитры для звуков, режим «Без звуков страдания», объём музыки | S предлагает, голосуют все трое (Р34) | M0 (0.6) или начало M2, до 2.18 | [`audio-ui.md`](audio-ui.md) |
| GD-00 | Шаблоны дизайн-решений и голосования | S, агент оформляет | M1a/M1b, до начала 2.2 | [`game-design.md`](game-design.md) |
| GD-01 | Срочные решения для сетевой пробы 2.1 и симуляции 2.2 | S предлагает, голосуют все трое | M2, первая неделя | [`game-design.md`](game-design.md) |
| GD-02 | Модель основного цикла: день, время, вес, тревога, смерть | S, голосуют все трое | M2, до середины | [`game-design.md`](game-design.md) |
| GD-03 | Очки, ранний побег, концовки и развилка kill-теста | S, голосуют все трое | M2, выход | [`game-design.md`](game-design.md) |
| GD-04 | Полосы баланса и рамки самостоятельности агентов | S предлагает полосы, C отвечает за бот-прогоны, голосуют все трое | M2 (v0), M3 (калибровка) | [`game-design.md`](game-design.md) |
| GD-05 | Спецификация kill-теста (выход 2.12) | S подписывает, все трое голосуют за пороги | M2, выход | [`game-design.md`](game-design.md) |
| GD-06 | Объём 1.0: ветки, породы, концовки | S предлагает, голосуют все трое | M3, выход (до старта M4) | [`game-design.md`](game-design.md) |
| GD-07 | Еженедельная приёмка пакета ревью | S | M2–M6 | [`game-design.md`](game-design.md) |
| GD-08 | Калибровка ботов по журналам тестеров | C, S утверждает новые полосы | M3, выход | [`game-design.md`](game-design.md) |
| GD-09 | Дизайн стадии N (шаблон для стадий 2–4) | S, голосуют все трое | M4 (стадия 2), M5 (стадии 3–4) | [`game-design.md`](game-design.md) |
| GD-10 | Доступность: минимум к M3 и полный список к M4 | C предлагает, S принимает | M2 (решение минимума), M3 (минимум в сборке), M4 (остальное) | [`game-design.md`](game-design.md) |
| GD-11 | Пятак: спецификация главного действия | S | M2, до выхода (часть 2.12b, нужно до M3) | [`game-design.md`](game-design.md) |
| GD-12 | Помёт, порода, прокачка и хряк | S | M2 (минимум для kill-теста), M4 (хряк и прокачка) | [`game-design.md`](game-design.md) |
| GD-13 | Память фермы и новая роль метки краской | S | M2 (1 контрмера для M3), M4 (память v1) | [`game-design.md`](game-design.md) |
| GD-14 | Ролики смерти и столп 4 | S | M2 (рамка), M4 (все причины) | [`game-design.md`](game-design.md) |
| GD-15 | Гость: что видит и что уносит | S | M4 (решение), M5 (журнал гостя) | [`game-design.md`](game-design.md) |
| NR-00 | Кто владеет текстами и на каком языке пишем | S предлагает, голосуют все трое | M2, первая неделя | [`narrative-loc.md`](narrative-loc.md) |
| NR-02 | Проба конвейера строк и катсцены: приёмка (3 PR) | O (техника), S смотрит ролик | M2 (новая проба, номер присваивается при слиянии в роадмапу) | [`narrative-loc.md`](narrative-loc.md) |
| NR-04 | Голос людей: решение | S предлагает, голосуют все трое | M3, до звука работника | [`narrative-loc.md`](narrative-loc.md) |
| NR-06 | Пакетная приёмка текстов (повторяется) | S | M3–M6 | [`narrative-loc.md`](narrative-loc.md) |
| NR-08 | Английский глазами носителя и решение по китайскому | C | M3 (набор волонтёров), M4–M6 (пакеты), M5 (китайский) | [`narrative-loc.md`](narrative-loc.md) |
| PROD-C1 | Харнесс-минимум до M2: перенести и довести готовый | C | M1b (задача 1.11), обязательно до старта 2.2 | [`production.md`](production.md) |
| PROD-C2 | Протокол плейтеста, журнал и согласие (kill-тест M3) | C | M2 (черновик протокола для C-07, шаг 0), M3 | [`production.md`](production.md) |
| PROD-C3 | Еженедельные метрики и стоп-правила (ADR-001) | C | M1b → весь проект | [`production.md`](production.md) |
| PROD-C4 | Discord и девлоги | C | M5 (закрытый), публично — вместе со страницей «Скоро» | [`production.md`](production.md) |
| PROD-L1 | Бэклог майлстоуна: принять граф задач | O | перед каждым M2…M6 | [`production.md`](production.md) |
| PROD-L2 | Приватность, согласие и журналы до первого внешнего тестера | O | M2 (черновик), до первого внешнего тестера M3 | [`production.md`](production.md) |
| PROD-L3 | Steamworks: ачивки, облако, ветки, релизные кнопки | O | M5–M6 | [`production.md`](production.md) |
| PROD-L4 | Страница Steam: загрузка ассетов, анкета, раскрытие ИИ | O (кабинет, анкета) | M5 (пробный пакет), M6 (страница «Скоро») | [`production.md`](production.md) |
| PROD-S1 | Единый дайджест приёмки дважды в неделю | S (дизайн, арт, анимация, звук, тексты) | M2 → M6 | [`production.md`](production.md) |
| PROD-S2 | Приёмка ассетов магазина и трейлера | S | M5 (пробный пакет), M6 (финал) | [`production.md`](production.md) |
| PROD-ALL1 | Голосование по новым ADR производства | O предлагает, голосуют S, O, C | M1a/M1b | [`production.md`](production.md) |

## Покрытие пунктов обзора

Каждый пункт обзора, где работает человек, и каждая дисциплина раздела 6а закрыты хотя бы одной карточкой (обзор: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/readiness-review.md`). У дисциплины карточка засчитывается, только если её название или цель говорит об этой дисциплине.

| Пункт | Источник | Кто | Что | Карточки |
|---|---|---|---|---|
| Б1 | readiness-review §3 | C | Харнесс: манифест, «готово», Stop-хуки | PROD-C1 |
| Б2 | readiness-review §3 | O | Агенты в Unity на Personal, тикет 0.3 | L-01 |
| Б3 | readiness-review §3 | O | Сгенерированные ассеты, .meta, LFS | L-03 |
| Б4 | readiness-review §3 | S, O | Формат спеки и рамки самостоятельности | GD-00, GD-04 |
| Б5 | readiness-review §3 | S | 5 кооп-вопросов до 2.2 | GD-01 |
| Б6 | readiness-review §3 | C | Локальные снимки на GPU автора PR | C-05 |
| Б7 | readiness-review §3 | S | Конвейер строк, NR-00 | NR-00, NR-02 |
| Б8 | readiness-review §3 | O | Стек UI | L-04 |
| Б9 | readiness-review §3 | S | Числовая модель цикла и спека kill-теста | GD-02, GD-05, GD-11 |
| Б10 | readiness-review §3 | O | Шейдер палитры URP HLSL | L-03 |
| Б11 | readiness-review §3 | O | Звук без AudioMixer, «готово» звука | L-04, AUI-ALL1 |
| Б12 | readiness-review §3 | S | Объём 1.0: ветки, Р10 и Р21, сиблинг, концовки | GD-06, GD-12 |
| Б13 | readiness-review §3 | O | Провайдер Codex, оба вендора | L-02 |
| Б14 | readiness-review §3 | O | Столкновения номеров задач и ADR | L-05 |
| Б15 | readiness-review §3 | O | Next Fest и «Скоро» | L-06 |
| Б16 | readiness-review §3 | O, C | Steam Deck и эталонный ПК | L-16, C-06 |
| Б17 | readiness-review §3 | O | Приватность до первого внешнего тестера | PROD-L2 |
| Б18 | readiness-review §3 | O, C | Мощность агентов против объёма 1.0 | L-14, PROD-C3 |
| Б19 | readiness-review §3 | C, O | Кооп-QA через Steam: T3, шлюз B, SDR | C-01, C-02, C-03, C-04, C-07 |
| Б20 | readiness-review §3 | O | Анкета контента и рейтинг Германии | L-07, GD-14 |
| Б21 | readiness-review §3 | O | Ручные шаги Steamworks | L-08, L-09, L-10, L-11, PROD-L3 |
| Б22 | readiness-review §3 | O, C | M2: ядро и производство | L-15 |
| Б23 | readiness-review §3 | O | Steam Input | L-12, C-06 |
| 0.4+ | readiness-review §4 | O | Оба вендора хотя бы на одной машине | L-02 |
| 0.6+ | readiness-review §4 | все | CC0 запасной путь, без звуков страдания, субтитры | ALL-01, AUI-ALL1 |
| 0.7+ | readiness-review §4 | O | Steam Deck и эталонный ПК | L-16 |
| 0.8+ | readiness-review §4 | S | Референсы стиля | ALL-04 |
| 1.11+ | readiness-review §4 | C | Манифест, dod, Stop-хуки, локальные GPU-проверки | PROD-C1, C-05 |
| 1.12+ | readiness-review §4 | C | Метрики, учёт лимитов | PROD-C3 |
| 1.16 | readiness-review §4 | O | Бэклог как код | PROD-L1 |
| 1.17 | readiness-review §4 | S | Дайджест приёмки | PROD-S1 |
| 1.19 | readiness-review §4 | S | Дизайн как данные | GD-00 |
| 2.5+ | readiness-review §4 | S | Стиль в URP, приёмка | ART-S1 |
| 2.6+ | readiness-review §4 | S | Свинья: облик и клипы | ART-S2, ANIM-S1 |
| 2.7+ | readiness-review §4 | все | Ролики смерти: тон, титры | ANIM-ALL1, NR-15, GD-14 |
| 2.12a | readiness-review §4 | S | 5 кооп-вопросов | GD-01 |
| 2.12b | readiness-review §4 | S | Цикл, тревога, очки, развилка, NR-00, NR-01, ролики в коопе | GD-02, GD-03, GD-05, NR-00, NR-01, GD-14 |
| 2.14+ | readiness-review §4 | S | Персонажи-люди, проба качества, лестница запасных путей | ART-S3, ANIM-S4, ANIM-L1, ALL-05 |
| 2.15 | readiness-review §4 | S | Модель цикла на Python | GD-02 |
| 2.17 | readiness-review §4 | O | Сбои, журнал, PII-скан, приватность | PROD-L2 |
| 2.18+ | readiness-review §4 | C, S | Звук: банки, выбор на слух | AUI-C1, AUI-C2, AUI-S1, AUI-S2 |
| 2.19+ | readiness-review §4 | S, C | UI, шрифты, Steam Input, минимум доступности | AUI-S3, L-12, C-06, GD-10 |
| 2.20 | readiness-review §4 | O, S | Тексты и катсцена: проба конвейера | NR-02 |
| 2.21 | readiness-review §4 | S | Калибровка визуального QA по вердиктам S | PROD-S1 |
| 2.22 | readiness-review §4 | S | 5 модулей по брифу, приёмка | GD-07 |
| 1.7/1.14+ | readiness-review §4 | C, O | Карточки сессий через Steam | C-01, C-02 |
| 1.13/1.18+ | readiness-review §4 | O | deps_notices: лицензии кода | L-17 |
| 2.9+ | readiness-review §4 | O | Анкета контента из DeathClipSpec, рейтинг Германии | L-07 |
| NR-00+ | readiness-review §4 | S, C | Ответственный за английский тон (назначен по NR-00), носители из тестеров M3 | NR-00, NR-08, C-07 |
| M4-versions | readiness-review §4 | C | Версии и патчи, приём обращений | PROD-C4 |
| ADR-012+ | readiness-review §4 | O | Секреты релиза | L-09 |
| Cloud | readiness-review §4 | O | Auto-Cloud, проверка на 2 машинах, ачивки и Rich Presence | PROD-L3, L-11, NR-09 |
| 2.12-sibling-join | roadmap 2.12 | S | Кто выбирает сиблинга при подключении | GD-01 |
| 2.12-no-siblings | roadmap 2.12 | S | Что если сиблингов нет | GD-01 |
| 2.12-majority | roadmap 2.12 | S | Большинство вдвоём | GD-01 |
| 2.12-vote | roadmap 2.12 | S | Что решаем голосованием | GD-01 |
| 2.12-early-escape | roadmap 2.12 | S | Ранний побег и одинаковые очки против множителя | GD-03 |
| 2.12-motivation | roadmap 2.12 | S | Мотивация пройти весь путь | GD-03 |
| 2.12-time | roadmap 2.12 | S | Что двигает время, порядок дня | GD-02 |
| 2.12-death-loss | roadmap 2.12 | S | Что теряется при смерти, рост сиблингов | GD-02 |
| 2.12-breed-progress | roadmap 2.12 | S | Что прокачивается у породы | GD-12 |
| 2.12-litter | roadmap 2.12 | S | Один помёт или разные опоросы | GD-12 |
| 2.12-farm-memory | roadmap 2.12 | S | Память фермы | GD-13 |
| 2.12-crowd | roadmap 2.12 | S | Что такое толпа | GD-01 |
| 2.12-paint-mark | roadmap 2.12 | S | Роль метки краской | GD-13 |
| 2.12-forks | roadmap 2.12 | S | Список развилок | GD-03, GD-09, NR-13 |
| 2.12-death-pillar4 | roadmap 2.12 | S | Ролики смерти и столп 4 | GD-14, ANIM-ALL1 |
| 2.12-snout | roadmap 2.12 | S | Спека пятака (критик полноты) | GD-11 |
| 2.12-guest | roadmap 2.12 | S | Сторона гостя, журнал гостя (критик полноты) | GD-15 |
| delegation | readiness-review §5 | все | Таблица делегирования, «принято с замечаниями», запасной путь после 3-й итерации | ALL-02 |
| first-pass | readiness-review §5 | C | Замер доли приёмки с первого раза в M2 | ALL-02, PROD-C3 |
| §7-L-freesound | readiness-review §7 | O | Письмо во Freesound | AUI-L1 |
| §7-C-protocol | readiness-review §7 | C | Протокол kill-теста, проверка Stop-хука под T3 | PROD-C2, PROD-C1 |
| Q1 | readiness-review §8 | O | LFS для сгенерированного | L-03 |
| Q2 | readiness-review §8 | все | CC0 вопреки Р26 | ALL-01 |
| Q3 | readiness-review §8 | S | Ветки Свиноматка и Хряк | GD-06 |
| Q4 | readiness-review §8 | S | Р10 и Р21, толпа в одиночке | GD-01, GD-12 |
| Q5 | readiness-review §8 | S | Исходный язык, кто судит английский | NR-00 |
| Q6 | readiness-review §8 | S | Голоса людей | NR-04 |
| Q7 | readiness-review §8 | все | Режим чувствительности, субтитры звуков | ALL-01, AUI-ALL1 |
| Q8 | readiness-review §8 | O | Голосовой чат, пауза в онлайне | ALL-03 |
| Q9 | readiness-review §8 | O | Есть ли Steam Deck | L-16 |
| Q10 | readiness-review §8 | O | Когда «Скоро» | L-06 |
| Q11 | readiness-review §8 | все | Рамки автономии и выборочная приёмка C | GD-04, ALL-02 |
| Q12 | readiness-review §8 | O | Условия Codex на тарифе ChatGPT; лицензии KIT-ML и Mixamo | L-02, ANIM-L1 |
| Q13 | readiness-review §8 | O, C | Внешние люди без бюджета | L-13, C-07 |
| Q14 | readiness-review §8 | O | Отказ от Next Fest в июне 2027 | L-06 |
| Q15 | readiness-review §8 | O | Steam Input | L-12 |
| Q16 | readiness-review §8 | все | Захват движений участников | ALL-05 |
| Q17 | readiness-review §8 | все | Делегирование приёмки C | ALL-02 |
| Q18 | readiness-review §8 | все | Порядок урезания объёма | L-14 |
| narr-bible | plan.json toolkit-tasks: бэклог S | S | Нарративная библия | NR-10 |
| narr-tone | plan.json toolkit-tasks: бэклог S | S | Тон-гайд | NR-01 |
| narr-prologue | plan.json toolkit-tasks: бэклог S | S | Пролог | NR-11 |
| narr-events | plan.json toolkit-tasks: бэклог S | S | События | NR-05, NR-12 |
| narr-forks-endings | plan.json toolkit-tasks: бэклог S | S | Развилки и концовки | NR-13 |
| narr-journal | plan.json toolkit-tasks: бэклог S | S | Журнал | NR-07 |
| narr-traits | plan.json toolkit-tasks: бэклог S | S | Тексты черт | NR-14 |
| narr-death-captions | plan.json toolkit-tasks: бэклог S | S | Титры смерти | NR-15 |
| narr-store | plan.json toolkit-tasks: бэклог S | S | Текст магазина | NR-09 |
| 6a-a11y | readiness-review §6а | S, C | Доступность: минимум M3 | GD-10, AUI-ALL1, NR-19 |
| 6a-release-steamworks | readiness-review §6а | O | Релиз: ручные шаги и live ops | L-08, L-09, L-10, L-11, PROD-L3, PROD-C4 |
| §9-cards | readiness-review §9 | S, O, C | Осталось построить: арт и анимация, ADR-007 для O, локальные GPU-проверки, замер на Deck | ART-S1, ART-S2, ART-S3, ANIM-S1, ANIM-S3, ANIM-S4, L-03, C-05, C-06, ART-S4, ART-S5 |
| 6a-3d | readiness-review §6а | S | 3D-модели и окружение: спека, сборка в Blender, лист на 16 ассетов, модули пачками по 10 | ART-S1, ART-S2, ART-S3, ART-S5 |
| 6a-anim | readiness-review §6а | S | Анимация: риги, клипы, ролики смерти, люди из CC0 и мокапа | ANIM-S1, ANIM-S2, ANIM-S3, ANIM-S4, ANIM-ALL1, ANIM-L1, ALL-05 |
| 6a-design | readiness-review §6а | S | Геймдизайн и уровни: модель цикла, полосы баланса, стадии | GD-00, GD-01, GD-02, GD-03, GD-04, GD-05, GD-06, GD-07, GD-09, GD-11, GD-12, GD-13, GD-15 |
| 6a-story | readiness-review §6а | S | Сюжет и тексты: библия, тон, события, катсцены, концовки | NR-10, NR-01, NR-11, NR-05, NR-12, NR-13, NR-07, NR-14, NR-15, NR-17 |
| 6a-loc | readiness-review §6а | S, C | Локализация: конвейер строк, пакетная приёмка, английский и китайский | NR-02, NR-06, NR-08, NR-00, NR-04, NR-18 |
| 6a-audio | readiness-review §6а | S, C, O | Звук и музыка: CC0-банки, анализ, прослушивание | AUI-C1, AUI-C2, AUI-S1, AUI-S2, AUI-L1 |
| 6a-ui | readiness-review §6а | S | UI/UX и 2D: экраны, шрифт, иконки, бирка, тексты интерфейса | AUI-S3, AUI-S4, NR-18, L-12 |
| 6a-vfx | readiness-review §6а | S | VFX, материалы, свет: свет стадии, контраст, проверка по метрикам | ART-S4 |
| 6a-code | readiness-review §6а | O, C | Код и архитектура: стек, бэклог как граф задач, перенос инструментов | L-04, PROD-L1, C-00 |
| 6a-harness | readiness-review §6а | C, S | Харнесс и процесс: «готово», приёмка только человеком, дайджест, метрики | PROD-C1, C-00, ALL-06, L-20, PROD-S1, PROD-C3, ALL-02 |
| 6a-qa | readiness-review §6а | C, S | QA, боты, производительность: локальные GPU-проверки, Deck, калибровка ботов | C-05, C-06, GD-08, L-16 |
| 6a-marketing | readiness-review §6а | O, S, C | Релиз и маркетинг: Next Fest, «Скоро», страница, трейлер, девлоги | L-06, PROD-L4, PROD-S2, PROD-C4, NR-09, NR-16 |
| 6a-legal | readiness-review §6а | O | Юридическое и лицензии: юрист, лицензии кода и звука, договор участников | L-13, L-17, AUI-L1, L-03, L-19, PROD-L2 |
| 6a-coop-qa | readiness-review §6а | C | Кооп-QA по сети: сессии на двух машинах, четыре игрока, SDR, внешние люди | C-01, C-02, C-03, C-04, C-07 |
| C5-human-accept | toolkit-critic-cards (workflow 3) | O, C, все | Приёмку ставит только человек: машинный аккаунт агентов, people.json, accept_check.py, голосование по ADR-007 | ALL-06, L-20, PROD-C1 |
| C6-bootstrap | toolkit-critic-cards (workflow 3) | C | Первая карточка: перенос инструментария в репозиторий игры и migrate_toolkit.py --check | C-00 |
| R29-title | toolkit-critic-cards (workflow 3) | S, O | Название игры (Р29): поиск совпадений и голосование | NR-16 |
| 0.5 | toolkit-critic-cards (workflow 3) | O | Решение 0.5: как сборка kill-теста попадает к тестерам | L-18 |
| 0.4b | toolkit-critic-cards (workflow 3) | O | Решение 0.4b: договор участников | L-19 |
| narr-cutscenes | toolkit-critic-cards (workflow 3) | S | Катсцены стадий (Р2), по шаблону событий | NR-17 |
| narr-ui-texts | toolkit-critic-cards (workflow 3) | S | Тексты хаба, меню, настроек, журнала гостя и патч-ноутов | NR-18 |
| narr-subtitles | toolkit-critic-cards (workflow 3) | S | Субтитры звуков gameplay_critical | NR-19 |
| §9-lighting | readiness-review §9 | S | Свет стадии: контраст и проверка по метрикам | ART-S4 |
| §9-module-kit | readiness-review §9 | S | Кит модулей стадии пачками по 10 | ART-S5 |
