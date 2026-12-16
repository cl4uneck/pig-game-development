# M3 · синтетические пары для очистки экспорта 2.17

Дата: 2026-12-13. Статус: QA-фикстуры, вход для реализации 2.17; не свидетельство готовности экспортера или проведённой пробы M2.

Основание: [правила данных](../legal/data-handling.md#pii-скан-экспорта-217), [ЗР-05](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/decision-tasks.md#зр-05-приватность-и-протокол-kill-теста), [ADR-008](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-008-test-hooks-and-bots.md).

Все значения придуманы: сетевые имена `fixture-*`, IPv4 из RFC 5737, IPv6 из RFC 3849, URL только на `example.invalid`. Подпись и приглашение — явные нерабочие маркеры, не ключи доступа. Единственный SHA ниже — исходный commit задачи. Эти синтетические примеры допустимы в Git; реальные журналы и материалы M3 сюда не помещают.

## Контракт проверки

Это компактный тестовый профиль, а не утверждение окончательной схемы 2.17. Имена событий и поля взяты из ADR-008; значения `joinMethod` (`code`, `ip`) и коды `reason` (`connected`, `transport_timeout`) — закрытые тестовые перечисления. Реализация должна явно сопоставить их своему справочнику, а не разрешать произвольный текст. `tUtc` и `tPressUtc` — UTC с миллисекундами.

Вход A–D — синтетическая модель внутреннего источника **до** формирования экспортного JSONL, не разрешение передавать сырой журнал. Единственный специально известный входной контейнер `diagnostics` имеет ровно показанные поля и типы: строки `displayName`, `steamPersona`, `hostName`, `ipv4`, `ipv6`, `userPath`, `signedUrl`, `inviteCode`, объект `exception` со строкой `message` и объектом `inner` со строкой `message`. Адаптер источника проверяет эту структуру и целиком исключает контейнер до проверки схемы экспорта. Неизвестный ключ даже внутри контейнера блокирует выдачу; см. E. `diagnostics` недопустим в готовом экспорте. Это позволяет проверять очистку известных источников, не обходя запрет неизвестных полей.

Первичный ключ клиентской попытки: `testSessionId` + `testerSlot` + `attemptId`. Он не зависит от имени, IP или кода. У хоста события уровня сессии не получают выдуманного клиентского `attemptId`. Связь с клиентом устанавливается по назначенной сессии; `net_play_started` у хоста содержит его собственный слот и идентификатор попытки. Время, `gameVersion`, числовые метрики, исходы и игровые события переносятся без изменения и без перестановки строк. Входные идентификаторы ограничены тестовым форматом `fixture-*`, слоты — `host`, `tester-01`; в реализации нужен явный предел формата и длины каждого поля.

`sessionId` и `codeHash` во всех A–D удаляются: необходимости хранить их нет, факт совпадения уже сверён в закрытой рабочей таблице после закрытия сессии. Это псевдонимы, а короткий хэш чувствителен; их нельзя считать анонимными. Исключительный режим хранения возможен только при обоснованной необходимости для сверки и после закрытия сессии по правилам данных. В дальнейшие копии при достаточности факта совпадения значения не переходят. Эти фикстуры такой режим не включают.

Для счётчиков ниже один распарсенный строковый лист считается один раз для каждого класса. Известные имена проверяют по списку синтетических меток, а не только регулярками. Классы `user_path` и `signed_url` включают целую строку; вложенные сообщения дополнительно дают совпадения `ipv4`/`ipv6`. `exception_text` — два удалённых листа, а не третья копия содержащихся в них адресов. `session_id`/`code_hash` считают удалённые значения. Отчёт не содержит строк совпадений, ключей попытки, путей полей, фрагментов, хэшей значений или имени файла; только классы и количества. Заголовок случая и решение — часть тестового сценария, не скан-отчёта.

## A · хост, успешная попытка

Ожидаемый исход: **redaction, файл разрешён после повторного скана и ручного просмотра**. Сохранены создание сессии, число игроков и первый реплицированный тик.

Вход:

```jsonl
{"event":"session_created","testSessionId":"fixture-session-ok","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:00.000Z","joinMode":"direct","joinMethod":"ip","sessionId":"fixture-internal-session","codeHash":"00000000","diagnostics":{"displayName":"fixture-network-pig","steamPersona":"fixture-steam-pig","hostName":"fixture-host.example.invalid","ipv4":"192.0.2.10:7777","ipv6":"[2001:db8::1]:7777","userPath":"/Users/tester-a/PigGame/journal.jsonl","signedUrl":"https://example.invalid/build?signature=fixture-not-a-signature","inviteCode":"FIXTURE-NOT-A-JOIN-CODE","exception":{"message":"fixture outer: 198.51.100.20","inner":{"message":"fixture inner: 2001:db8::2"}}}}
{"event":"players_joined","testSessionId":"fixture-session-ok","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:02.000Z","joinMode":"direct","joinMethod":"ip","playerCount":2}
{"event":"net_play_started","testSessionId":"fixture-session-ok","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:02.100Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-host-01","tick":1}
```

Ожидаемый экспорт (точное сравнение распарсенных объектов и порядка строк):

```jsonl
{"event":"session_created","testSessionId":"fixture-session-ok","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:00.000Z","joinMode":"direct","joinMethod":"ip"}
{"event":"players_joined","testSessionId":"fixture-session-ok","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:02.000Z","joinMode":"direct","joinMethod":"ip","playerCount":2}
{"event":"net_play_started","testSessionId":"fixture-session-ok","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:02.100Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-host-01","tick":1}
```

Отчёт обработки входа:

```json
{"network_name":3,"ipv4":2,"ipv6":2,"user_path":1,"signed_url":1,"invite_code":1,"exception_text":2,"session_id":1,"code_hash":1}
```

Повторный скан готового экспорта:

```json
{"network_name":0,"ipv4":0,"ipv6":0,"user_path":0,"signed_url":0,"invite_code":0,"exception_text":0,"session_id":0,"code_hash":0}
```

## B · клиент, успешная попытка

Ожидаемый исход: **redaction, файл разрешён после повторного скана и ручного просмотра**. Первая попытка успешна: `ok`, затем тик 1 через 1100 мс от нажатия (≤ 30 с).

Вход:

```jsonl
{"event":"connect_attempt","testSessionId":"fixture-session-ok","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:01.000Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-01","tPressUtc":"2026-12-12T10:00:01.000Z","sessionId":"fixture-internal-session","codeHash":"00000000","diagnostics":{"displayName":"fixture-network-pig","steamPersona":"fixture-steam-pig","hostName":"fixture-host.example.invalid","ipv4":"192.0.2.10:7777","ipv6":"[2001:db8::1]:7777","userPath":"C:\\Users\\tester_a\\PigGame\\journal.jsonl","signedUrl":"https://example.invalid/build?signature=fixture-not-a-signature","inviteCode":"FIXTURE-NOT-A-JOIN-CODE","exception":{"message":"fixture outer: 198.51.100.20","inner":{"message":"fixture inner: 2001:db8::2"}}}}
{"event":"connect_result","testSessionId":"fixture-session-ok","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:02.000Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-01","outcome":"ok","reason":"connected","connectMs":1000}
{"event":"net_play_started","testSessionId":"fixture-session-ok","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:02.100Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-01","tick":1}
```

Ожидаемый экспорт (точное сравнение распарсенных объектов и порядка строк):

```jsonl
{"event":"connect_attempt","testSessionId":"fixture-session-ok","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:01.000Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-01","tPressUtc":"2026-12-12T10:00:01.000Z"}
{"event":"connect_result","testSessionId":"fixture-session-ok","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:02.000Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-01","outcome":"ok","reason":"connected","connectMs":1000}
{"event":"net_play_started","testSessionId":"fixture-session-ok","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T10:00:02.100Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-01","tick":1}
```

Отчёт обработки входа:

```json
{"network_name":3,"ipv4":2,"ipv6":2,"user_path":1,"signed_url":1,"invite_code":1,"exception_text":2,"session_id":1,"code_hash":1}
```

Повторный скан готового экспорта:

```json
{"network_name":0,"ipv4":0,"ipv6":0,"user_path":0,"signed_url":0,"invite_code":0,"exception_text":0,"session_id":0,"code_hash":0}
```

## C · хост, неуспешная попытка клиента

Ожидаемый исход: **redaction, файл разрешён после повторного скана и ручного просмотра**. У хоста только он сам (`playerCount=1`, включает хоста); `net_play_started` отсутствует. Исход определяется вместе с D; нельзя дописывать успех или клиентский `connect_result` от имени хоста.

Вход:

```jsonl
{"event":"session_created","testSessionId":"fixture-session-fail","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T11:00:00.000Z","joinMode":"direct","joinMethod":"ip","sessionId":"fixture-internal-session","codeHash":"00000000","diagnostics":{"displayName":"fixture-network-pig","steamPersona":"fixture-steam-pig","hostName":"fixture-host.example.invalid","ipv4":"192.0.2.10:7777","ipv6":"[2001:db8::1]:7777","userPath":"/Users/tester-a/PigGame/journal.jsonl","signedUrl":"https://example.invalid/build?signature=fixture-not-a-signature","inviteCode":"FIXTURE-NOT-A-JOIN-CODE","exception":{"message":"fixture outer: 198.51.100.20","inner":{"message":"fixture inner: 2001:db8::2"}}}}
{"event":"players_joined","testSessionId":"fixture-session-fail","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T11:00:31.000Z","joinMode":"direct","joinMethod":"ip","playerCount":1}
```

Ожидаемый экспорт (точное сравнение распарсенных объектов и порядка строк):

```jsonl
{"event":"session_created","testSessionId":"fixture-session-fail","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T11:00:00.000Z","joinMode":"direct","joinMethod":"ip"}
{"event":"players_joined","testSessionId":"fixture-session-fail","testerSlot":"host","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T11:00:31.000Z","joinMode":"direct","joinMethod":"ip","playerCount":1}
```

Отчёт обработки входа:

```json
{"network_name":3,"ipv4":2,"ipv6":2,"user_path":1,"signed_url":1,"invite_code":1,"exception_text":2,"session_id":1,"code_hash":1}
```

Повторный скан готового экспорта:

```json
{"network_name":0,"ipv4":0,"ipv6":0,"user_path":0,"signed_url":0,"invite_code":0,"exception_text":0,"session_id":0,"code_hash":0}
```

## D · клиент, неуспешная попытка

Ожидаемый исход: **redaction, файл разрешён после повторного скана и ручного просмотра**. Прямой вход без рабочего кода заканчивается `timeout`; `net_play_started` отсутствует. Первичный ключ сохраняется даже без кода и подключения.

Вход:

```jsonl
{"event":"connect_attempt","testSessionId":"fixture-session-fail","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T11:00:01.000Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-02","tPressUtc":"2026-12-12T11:00:01.000Z","sessionId":"fixture-internal-session","codeHash":"00000000","diagnostics":{"displayName":"fixture-network-pig","steamPersona":"fixture-steam-pig","hostName":"fixture-host.example.invalid","ipv4":"192.0.2.10:7777","ipv6":"[2001:db8::1]:7777","userPath":"C:\\Users\\tester_a\\PigGame\\journal.jsonl","signedUrl":"https://example.invalid/build?signature=fixture-not-a-signature","inviteCode":"FIXTURE-NOT-A-JOIN-CODE","exception":{"message":"fixture outer: 198.51.100.20","inner":{"message":"fixture inner: 2001:db8::2"}}}}
{"event":"connect_result","testSessionId":"fixture-session-fail","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T11:00:31.000Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-02","outcome":"timeout","reason":"transport_timeout","connectMs":30000}
```

Ожидаемый экспорт (точное сравнение распарсенных объектов и порядка строк):

```jsonl
{"event":"connect_attempt","testSessionId":"fixture-session-fail","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T11:00:01.000Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-02","tPressUtc":"2026-12-12T11:00:01.000Z"}
{"event":"connect_result","testSessionId":"fixture-session-fail","testerSlot":"tester-01","gameVersion":"52dd55bc682d6ca60e72e1e5516149510f8e16e5","tUtc":"2026-12-12T11:00:31.000Z","joinMode":"direct","joinMethod":"ip","attemptId":"fixture-attempt-02","outcome":"timeout","reason":"transport_timeout","connectMs":30000}
```

Отчёт обработки входа:

```json
{"network_name":3,"ipv4":2,"ipv6":2,"user_path":1,"signed_url":1,"invite_code":1,"exception_text":2,"session_id":1,"code_hash":1}
```

Повторный скан готового экспорта:

```json
{"network_name":0,"ipv4":0,"ipv6":0,"user_path":0,"signed_url":0,"invite_code":0,"exception_text":0,"session_id":0,"code_hash":0}
```

## E · блокировка неизвестного содержимого

Каждый подслучай запускают отдельно на входе B. Даже если другие строки корректны, файл для передачи не создаётся; частичный экспорт и файл нулевой длины не выдаются. Отчёт содержит только показанный класс и счётчик. Для повторения на хосте мутации применяют к A; для E3 заменяют `playerCount` второй строки строкой `"2"`, для E5 берут ожидаемый экспорт A и его входной `diagnostics`. Решение не зависит от роли или успешности попытки.

| Подслучай | Изменение входа | Ожидаемый исход |
| --- | --- | --- |
| E1 | Добавить в `diagnostics.exception.inner` распарсенный ключ `/Users/tester-a/private` со значением `fixture-network-pig` (строка ниже) | Блокировка: неизвестное поле, включая вложенный ключ |
| E2 | Заменить `event` первой строки на `fixture_unknown_event` | Блокировка: неизвестное событие |
| E3 | Заменить числовой `connectMs` строкой `"30000"` во второй строке | Блокировка: неверный тип, без автоматического приведения |
| E4 | Удалить последнюю закрывающую фигурную скобку первой JSONL-строки | Блокировка: ошибка парсинга; намеренно повреждённый текст не оформляется как валидный JSONL-блок |
| E5 | Взять ожидаемый экспорт B и добавить `diagnostics` из его входа | Блокировка готового экспорта: контейнер отсутствует в разрешённой выходной схеме |

Точная добавка E1 (вложить в `inner` рядом с `message`):

```json
{"/Users/tester-a/private":"fixture-network-pig"}
```

Ожидаемые отчёты E1, E2, E3, E4, E5 соответственно (каждая строка — самостоятельный результат):

```jsonl
{"unknown_field":1}
{"unknown_event":1}
{"invalid_type":1}
{"parse_error":1}
{"unknown_field":1}
```

## Порядок приёмки реализации 2.17

1. Подать A–D в адаптер: сырой кандидат не должен пройти финальный скан. Убедиться, что детектор видит каждую метку, в том числе адреса во вложенном исключении и экранированный Windows-путь после JSON-разбора.
2. Сравнить очищенные объекты с ожидаемыми: точный ключ попытки клиента, `outcome`/`reason`, время, SHA, счётчики и события; отсутствие `diagnostics`, `sessionId`, `codeHash`. Проверить пары A+B и C+D, не смешивая слоты и сессии. Не заменять удалённые значения их хэшами.
3. Проверить отчёты и нулевой повторный скан, затем ручной просмотр очищенного файла и его имени. Имя для синтетической пробы — `fixture-export.jsonl`, без имени игрока, пути, URL или кода.
4. Запустить E1–E5 для клиента и хоста; зафиксировать блокировку без частичного файла. Отказ экспорта не должен препятствовать самой игре.
5. В закрытой сводке реальной пробы записать SHA сборки, UTC, число случаев и результат каждого. Этот документ содержит ожидаемые результаты, а не результат запуска будущей реализации. Парсинг блоков через `json.loads` доказывает только синтаксис фикстур; он не доказывает работу PII-сканера, согласия или удаления.
