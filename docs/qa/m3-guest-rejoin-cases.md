# M3: возврат гостя и завершение сетевой сессии
## Кто подключился вместо пира 7

14 декабря 2026 · [#1117](https://github.com/cl4uneck/pig-game-development/issues/1117) · оракул для 2.1.3, не сетевой прогон. Сверены [ADR-002 и предложение ЗР-03](https://github.com/cl4uneck/pig-game-base/blob/790f5a4323d8aaafa627f623c28dec38ac8070f7/decisions/adr/ADR-002-coop-networking.md) и [контракт v1](https://github.com/cl4uneck/pig-game-base/blob/790f5a4323d8aaafa627f623c28dec38ac8070f7/architecture/netcode-contract-v1.md). Узнавание по SteamID относится только к Steam.

До проверки R1/R2 сопоставить две записи хоста в одном забеге: **до разрыва** подтверждённый гость → пир 7 → P10 и **после допуска** подтверждённый гость → пир 9. Сравнивать гостей независимо от результата назначения: выдача P10 не доказывает, кто вернулся. Если нет хотя бы одной проверенной привязки, итог узнавания — **OPEN**.

| Путь | Тот же гость | Другой гость | Недоказуемо — OPEN |
|---|---|---|---|
| direct | Стенд заранее задаёт 7→G, 9→G: проверять только логику R1/R2 | Стенд задаёт 7→G, 9→D: проверить отсутствие автоматического возврата за G | Реальный direct не задаёт устойчивой привязки. Совпадение или смена IP, порта, номера пира ничего не решает |
| Relay (предложение) | Если хост подтвердил одного и того же игрока UGS на обоих соединениях и его прежнюю связь с P10, проверять R1/R2 | Хост подтвердил разных игроков UGS: у нового нет права возврата за G | Код сессии, успешный анонимный вход или заявление клиента без проверки хостом недостаточны. ЗР-03 не задаёт привязку игрока к пирам и P10 |

Кэшированный токен может восстановить анонимного игрока. После потери токена несвязанный аккаунт так не восстановить: сама потеря не доказывает смену гостя. Подтверждённый новый аккаунт — другой игрок для оракула, даже если тестер тот же. `testSessionId`, `testerSlot`, `attemptId` служат для сверки журналов, не для узнавания.

**Синтетические трассы для обоих путей** (для Relay результат сравнения задан условно, без UGS). Начало: 100 — G управляет P10 через 7; 101 — P10→0; 102 — ввод 7 отклонён.

- **Совпадение:** 110 — подтверждён G на 9. Только живая и свободная P10 возвращается без выбора (R1), с новой историей и подтверждением ввода 112 на тике 113. Если на 105 P10 погибла или занята пиром 8, на 110 открыть выбор (R2-dead / R2-busy), не воскрешать P10 и не отбирать её у 8.
- **Несовпадение:** 110 — подтверждён D на 9, P10 жива и свободна. Назначение P10 как возврат без выбора — **FAIL**. Обычный выбор свободной P10 новым гостем допустим и не считается R1. Выбор другой свиньи не доказывает R2 для G.
- **Нет связи 9 с игроком:** те же тики, но есть только успешное соединение. Не засчитывать ни совпадение, ни подмену. Узнавание остаётся **OPEN**; выдача мёртвой или занятой P10 всё равно **FAIL** по контракту.
Дата: 13 декабря 2026. Задача: `M3-GUEST-REJOIN-CASES`, [#444](https://github.com/cl4uneck/pig-game-development/issues/444).
Статус: **синтетические QA-сценарии, не результаты сетевого прогона и не закрытие M3**.
Все идентификаторы вымышлены. Меняется только этот документ; реализация, транспорт и контракт не меняются.

## Источники и границы

Снимок `pig-game-base`: `e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9`:

- [Сетевой контракт v1](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/architecture/netcode-contract-v1.md) и [числа v1](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/architecture/netcode-contract-v1.json).
- [РА-9: возврат, выбор и пустой пул](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/production/roadmap/meeting-2026-12-09/README.md#ра-9-кооп-212a).
- [ADR-002: одобрение, идентичность и отсутствие миграции хоста](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/decisions/adr/ADR-002-coop-networking.md).
- [Фикстуры первого подключения](m3-first-join-scoring-fixtures.md): возврат после начала игры не исправляет исход первой попытки и не добавляется к доле её успеха.

Контракт v1 принят агентом, оспорим по Р34. До Steam разработка и автотесты используют **Unity Transport напрямую, localhost/LAN, IP и порт**. Поэтому основные трассы ниже — `direct`; код сессии не нужен. Предложение Relay для внешнего M3 ещё ждёт подтверждения `ACCEPT`; его нельзя выдавать за утверждённый механизм узнавания гостя.

**Идентичность гостя — открытая граница.** ADR-002 задаёт SteamID для Steam. Прямой транспорт в контракте не задаёт устойчивый ID вернувшегося гостя и его привязку к новому `controllerPeerId`. В сценариях тестовый стенд явно сопоставляет вымышленного гостя `G` с прежним пиром 7 и новым пиром 9; это условие фикстуры, не предлагаемая аутентификация. IP, порт, `testerSlot`, `attemptId` и номер пира не доказывают идентичность. Для реального direct-прогона до утверждения/проверки сопоставления итог узнавания — **OPEN**, а не PASS. При будущем Steam-прогоне нужны два соединения одного SteamID и отрицательная проверка другого SteamID. При Relay кэшированный анонимный вход может восстановить игрока (ADR-002), но привязка этого игрока к свинье и поведение после потери токена остаются открытыми.

## Общий порядок проверки

1. До разрыва сессия уже играет: хост H (пир 1), гость G (пир 7), свинья P10 жива, `controllerPeerId=7`. Зафиксировать `sessionId`, `testSessionId`, `gameVersion`, коммиты игры/базы, транспорт, профиль сети и журналы H/G. Для занятой P10 нужен ещё гость B (пир 8); максимум игроков не превышает 4.
2. Разорвать соединение G. На тике, когда хост обработал отключение, P10 получает `controllerPeerId=0` и ИИ. Задержку обнаружения разрыва контракт не задаёт; tick 101 ниже — управляемая инъекция стенда, не обещание обнаружения за один тик. Сохранить сообщение о смене и состояние до/после.
3. Доставить задержанный ввод пира 7 после освобождения и после нового назначения. Он не должен применяться: хост принимает ввод только текущего контроллера. Проверить журнал решения по команде и состояние свиньи; обычное движение ИИ само по себе не означает применение старого ввода.
4. Вернуть G как пир 9 с явно отмеченным условием узнавания. Проверить версию протокола и безопасный момент входа (отдельное ожидание до 10 с); это не 20-секундный таймер выбора. Контрольные тики сценариев отсчитываются после допуска в безопасном состоянии.
5. Любая смена контроллера идёт общим путём `IController` и начинает новую историю подтверждений. Ни очередь предсказания G до разрыва, ни подтверждения прежнего владельца не переносятся новому владельцу. Хост сообщает последнюю применённую команду **текущего** контроллера. Нужны первая новая команда и снимок с её подтверждением; одного `connect_result: ok` недостаточно.
6. Сохранить исходные журналы H/всех гостей, снимки на указанных тиках, сообщения назначения и видео интерфейса. Полный хэш К-снимка сравнивать только после независимого чтения одного полного контрольного снимка на том же тике; публичных округлённых сетевых данных недостаточно. Перемотка своей свиньи не должна менять мир, события и RNG. Фиксировать отсутствие такого побочного изменения отдельным сравнением снимков.

## Матрица сценариев

P20 — другая живая свободная свинья из того же помёта. Номера тиков и пиров — только значения фикстуры; 30 Гц и 20 с взяты из контракта (20 с = 600 тиков). Проверяется доступность на момент назначения, а не только на момент разрыва.

| ID | Подготовка и действия после старта | Контрольные тики и назначение | Ожидаемое свидетельство |
|---|---|---|---|
| R1 | Разрыв G; P10 остаётся живой NPC; вернуть того же G | 100: P10→7; 101: P10→0; 102: ввод 7 отвергнут; 110: P10→9 без выбора; 111: старый ввод отвергнут; 112: ввод 9 применён; 113: подтверждение 112 | Надёжная смена 7→0→9, нет экрана выбора; новая история h2 без подтверждений h0; снимок и журнал H/G согласованы |
| R2-dead | После разрыва P10 погибает; P20 свободна; G выбирает P20 | 101: P10→0; 105: смерть P10; 110: выбор; 115: P20→9; 116: ввод 7 отвергнут; 117/118: новая команда/подтверждение | P10 не оживает; карточки показывают параметры, вес и место; хост не подтверждает выбор; новая история P20; событие смерти и назначение доставлены |
| R2-busy | После разрыва B занимает живую P10; G не выбирает; P20 ближайшая свободная к игрокам | 105: P10→8; 110: открыт выбор G; 709: G ещё без свиньи; 710: истекли 600 тиков, P20→9; 711: ввод 7 отвергнут; 712/713: команда/подтверждение 9 | B остаётся владельцем P10, его история hb не сброшена возвратом G; выбор не раньше 20 с; автоназначена P20, а не занятая P10; h2 новая |
| R3 | После разрыва P10 занята B, все остальные свиньи мертвы либо заняты; G возвращается | 101: P10→0; 105: P10→8; 110: отказ G; 111: ввод 7 отвергнут | Нет назначения пиру 9, понятная причина «Нет свободных сиблингов», число свободных мест 0; B и его история сохранены; нет бесконечного выбора, новой свиньи или режима наблюдения |
| R4 | H выходит во время игры, G и B подключены | 100: последнее состояние; 110: выход H; 111: гости получили завершение; 112: локальный ввод заблокирован | Сессия завершена для обоих гостей, понятное сообщение «Хост вышел, сессия завершена» и доступный выход с экрана; нет миграции хоста или продолжения авторитетных тиков |

Для R2 дополнительно повторить гонку: выбранная P20 занята/погибла до фиксации назначения. Нельзя назначить двух владельцев или мёртвую свинью; при опустевшем пуле проверить исход R3. Конкретный повтор показа выбора при гонке контрактом не задан — OPEN, сохраняется фактический UX. Для R2-busy при изменении расстояний перед истечением таймера проверять ближайшую доступную на момент автоматического выбора; правило разрешения равных расстояний — OPEN.

R3 — отказ возвращающемуся подключению без доступного слота. Это не случай уже погибшего подключённого игрока: для него РА-9 задаёт выбывание до конца забега и «Журнал партии» с биркой, без наблюдения. При выключении хоста R4 не требуется фиктивная запись `controllerPeerId=0` в уже несуществующий авторитетный мир: освобождение проверяется R1–R3, завершение — журналами и интерфейсами гостей. Жёсткое падение/потерю связи хоста повторить отдельно; срок обнаружения и точный текст UI не определены, бессрочное ожидание не считать успешным исходом.

## Синтетические трассы

Следующие поля — **формат QA-фикстуры**, не новые игровые события/поля протокола. `history` — метка независимой истории подтверждений (реализация не обязана иметь такой ID); `ack=null` — в ней ещё нет подтверждённого ввода игрока. При переходе к ИИ тоже начинается новая история. `checkpoint` содержит tick последней применённой команды текущего контроллера в `ack`, а `input` — тик команды в `commandTick`. `accepted` — решение хоста; `peer` должен происходить из соединения, не доверяться полю клиентского пакета. `guest_outcome`/`local_input` — наблюдения клиента, их тики после выхода H служат только порядком стенда, не продолжением Sim.Core. Тексты `reason` — ожидаемый смысл, не утверждённые строки локализации.

```json
{
  "fixtureVersion": 1,
  "synthetic": true,
  "transport": "direct",
  "tickHz": 30,
  "choiceTicks": 600,
  "identity": {"status": "OPEN", "fixtureGuest": "G", "oldPeer": 7, "newPeer": 9, "mapping": "test-harness-only"},
  "cases": ["R1", "R2-dead", "R2-busy", "R3", "R4"]
}
```

```jsonl
{"case":"R1","tick":100,"event":"checkpoint","pig":"P10","alive":true,"owner":7,"history":"h0","ack":99}
{"case":"R1","tick":101,"event":"assign","pig":"P10","owner":0,"history":"h1","ack":null}
{"case":"R1","tick":102,"event":"input","pig":"P10","peer":7,"commandTick":100,"accepted":false}
{"case":"R1","tick":110,"event":"assign","pig":"P10","owner":9,"history":"h2","ack":null,"mode":"return"}
{"case":"R1","tick":111,"event":"input","pig":"P10","peer":7,"commandTick":100,"accepted":false}
{"case":"R1","tick":112,"event":"input","pig":"P10","peer":9,"commandTick":112,"accepted":true}
{"case":"R1","tick":113,"event":"checkpoint","pig":"P10","alive":true,"owner":9,"history":"h2","ack":112}
{"case":"R2-dead","tick":100,"event":"checkpoint","pig":"P10","alive":true,"owner":7,"history":"h0","ack":99}
{"case":"R2-dead","tick":100,"event":"checkpoint","pig":"P20","alive":true,"owner":0,"history":"p0","ack":null}
{"case":"R2-dead","tick":101,"event":"assign","pig":"P10","owner":0,"history":"h1","ack":null}
{"case":"R2-dead","tick":105,"event":"death","pig":"P10"}
{"case":"R2-dead","tick":110,"event":"choice_open","peer":9}
{"case":"R2-dead","tick":115,"event":"assign","pig":"P20","owner":9,"history":"h2","ack":null,"mode":"manual"}
{"case":"R2-dead","tick":116,"event":"input","pig":"P10","peer":7,"commandTick":100,"accepted":false}
{"case":"R2-dead","tick":117,"event":"input","pig":"P20","peer":9,"commandTick":117,"accepted":true}
{"case":"R2-dead","tick":118,"event":"checkpoint","pig":"P20","alive":true,"owner":9,"history":"h2","ack":117}
{"case":"R2-busy","tick":100,"event":"checkpoint","pig":"P10","alive":true,"owner":7,"history":"h0","ack":99}
{"case":"R2-busy","tick":100,"event":"checkpoint","pig":"P20","alive":true,"owner":0,"history":"p0","ack":null}
{"case":"R2-busy","tick":101,"event":"assign","pig":"P10","owner":0,"history":"h1","ack":null}
{"case":"R2-busy","tick":105,"event":"assign","pig":"P10","owner":8,"history":"hb","ack":null}
{"case":"R2-busy","tick":110,"event":"choice_open","peer":9}
{"case":"R2-busy","tick":709,"event":"waiting","peer":9,"assignedPig":null}
{"case":"R2-busy","tick":710,"event":"assign","pig":"P20","owner":9,"history":"h2","ack":null,"mode":"auto","nearestFreePig":"P20"}
{"case":"R2-busy","tick":711,"event":"input","pig":"P10","peer":7,"commandTick":100,"accepted":false}
{"case":"R2-busy","tick":712,"event":"input","pig":"P20","peer":9,"commandTick":712,"accepted":true}
{"case":"R2-busy","tick":713,"event":"checkpoint","pig":"P20","alive":true,"owner":9,"history":"h2","ack":712}
{"case":"R2-busy","tick":713,"event":"checkpoint","pig":"P10","alive":true,"owner":8,"history":"hb","ack":null}
{"case":"R3","tick":100,"event":"checkpoint","pig":"P10","alive":true,"owner":7,"history":"h0","ack":99}
{"case":"R3","tick":101,"event":"assign","pig":"P10","owner":0,"history":"h1","ack":null}
{"case":"R3","tick":105,"event":"assign","pig":"P10","owner":8,"history":"hb","ack":null}
{"case":"R3","tick":110,"event":"join_rejected","peer":9,"freeSlots":0,"reason":"no_free_siblings"}
{"case":"R3","tick":111,"event":"input","pig":"P10","peer":7,"commandTick":100,"accepted":false}
{"case":"R3","tick":112,"event":"checkpoint","pig":"P10","alive":true,"owner":8,"history":"hb","ack":null}
{"case":"R4","tick":100,"event":"checkpoint","pig":"P10","alive":true,"owner":7,"history":"h0","ack":99}
{"case":"R4","tick":110,"event":"host_exit","sessionEnded":true,"migration":false}
{"case":"R4","tick":111,"event":"guest_outcome","peer":7,"reason":"host_left_session_ended","canLeaveScreen":true}
{"case":"R4","tick":111,"event":"guest_outcome","peer":8,"reason":"host_left_session_ended","canLeaveScreen":true}
{"case":"R4","tick":112,"event":"local_input","peer":7,"accepted":false}
{"case":"R4","tick":112,"event":"local_input","peer":8,"accepted":false}
```

## Воспроизводимая проверка фикстуры

Из корня worktree выполнить команду ниже. Код 0 доказывает согласованность синтетики, а не работоспособность транспорта, узнавания G или UI. Проверяются JSON/JSONL, назначения, пустая новая история, запрет старого ввода, первое новое подтверждение, 600 тиков выбора, отказ при пустом пуле и исход обоих гостей после выхода H. Отрицательные мутации обязаны быть отклонены.

```bash
python3.12 -B - <<'PY'
import json
import re
from pathlib import Path
text = Path('docs/qa/m3-guest-rejoin-cases.md').read_text()
blocks = re.findall(r'^```python\n(.*?)^```$', text, re.M | re.S)
assert len(blocks) == 1
exec(compile(blocks[0], '<guest-rejoin-validator>', 'exec'))
PY
```

```python
import copy

def block(kind):
    found = re.findall(r'^```' + kind + r'\n(.*?)^```$', text, re.M | re.S)
    assert len(found) == 1, kind
    return found[0]

manifest = json.loads(block('json'))
events = [json.loads(line) for line in block('jsonl').splitlines() if line.strip()]
assert manifest['synthetic'] and manifest['transport'] == 'direct'
assert manifest['identity']['status'] == 'OPEN'
assert manifest['choiceTicks'] == 20 * manifest['tickHz'] == 600

def validate(rows):
    assert set(e['case'] for e in rows) == set(manifest['cases'])
    for case in manifest['cases']:
        own = [e for e in rows if e['case'] == case]
        assert [e['tick'] for e in own] == sorted(e['tick'] for e in own)
        state, histories, choice, ended = {}, set(), None, False
        for e in own:
            kind = e['event']
            assert not ended or kind in ('guest_outcome', 'local_input')
            if kind == 'checkpoint':
                pig = e['pig']
                current = (e['alive'], e['owner'], e['history'], e['ack'])
                if pig in state:
                    assert state[pig] == current
                else:
                    state[pig] = current
                    histories.add(e['history'])
            elif kind == 'assign':
                alive, owner, history, ack = state[e['pig']]
                assert alive and owner != e['owner']
                assert e['history'] not in histories and e['ack'] is None
                if e['owner'] != 0:
                    assert owner == 0  # Нельзя отобрать занятую свинью.
                    assert all(s[1] != e['owner'] for s in state.values())
                histories.add(e['history'])
                state[e['pig']] = (alive, e['owner'], e['history'], None)
                if e.get('mode') == 'auto':
                    assert e['tick'] - choice == manifest['choiceTicks']
                    assert e['pig'] == e['nearestFreePig']
            elif kind == 'death':
                _, owner, history, ack = state[e['pig']]
                assert owner == 0
                state[e['pig']] = (False, owner, history, ack)
            elif kind == 'input':
                alive, owner, history, ack = state[e['pig']]
                assert e['accepted'] == (alive and owner == e['peer'] and owner != 0)
                if e['accepted']:
                    assert e['commandTick'] == e['tick']
                    state[e['pig']] = (alive, owner, history, e['commandTick'])
            elif kind == 'choice_open':
                choice = e['tick']
            elif kind == 'waiting':
                assert e['tick'] - choice < manifest['choiceTicks']
                assert e['assignedPig'] is None
                assert all(s[1] != e['peer'] for s in state.values())
            elif kind == 'join_rejected':
                assert e['freeSlots'] == 0 and e['reason'] == 'no_free_siblings'
                assert not any(s[0] and s[1] == 0 for s in state.values())
                assert all(s[1] != e['peer'] for s in state.values())
            elif kind == 'host_exit':
                assert e['sessionEnded'] and not e['migration']
                ended = True
            elif kind == 'guest_outcome':
                assert ended and e['reason'] == 'host_left_session_ended'
                assert e['canLeaveScreen']
            elif kind == 'local_input':
                assert ended and not e['accepted']
            else:
                raise AssertionError(kind)
        if case != 'R4':
            assert any(e['event'] == 'assign' and e['owner'] == 0 for e in own)
            assert any(e['event'] == 'input' and e['peer'] == 7
                       and not e['accepted'] for e in own)
        if case in ('R1', 'R2-dead', 'R2-busy'):
            grants = [e for e in own if e['event'] == 'assign' and e['owner'] == 9]
            assert len(grants) == 1
            grant = grants[0]
            assert grant['pig'] == ('P10' if case == 'R1' else 'P20')
            assert grant['mode'] == {'R1': 'return', 'R2-dead': 'manual',
                                     'R2-busy': 'auto'}[case]
            ack = [e for e in own if e['event'] == 'checkpoint' and e['owner'] == 9]
            assert len(ack) == 1 and ack[0]['ack'] > grant['tick']
            if case == 'R1':
                assert not any(e['event'] == 'choice_open' for e in own)
        if case == 'R3':
            assert sum(e['event'] == 'join_rejected' for e in own) == 1
        if case == 'R4':
            for kind in ('guest_outcome', 'local_input'):
                assert sorted(e['peer'] for e in own if e['event'] == kind) == [7, 8]

validate(events)
for target, field, value in [
    (('R1', 'input', 111), 'accepted', True),
    (('R1', 'assign', 110), 'ack', 99),
    (('R1', 'assign', 110), 'history', 'h0'),
    (('R2-busy', 'assign', 710), 'tick', 709),
    (('R3', 'join_rejected', 110), 'freeSlots', 1),
    (('R4', 'host_exit', 110), 'migration', True),
]:
    bad = copy.deepcopy(events)
    row = next(e for e in bad if (e['case'], e['event'], e['tick']) == target)
    row[field] = value
    try:
        validate(bad)
    except AssertionError:
        continue
    raise AssertionError(('mutation accepted', target, field))
print(f'JSON/JSONL OK: {len(manifest["cases"])} cases, {len(events)} events; 6 bad mutations rejected')
```

## Как сдавать реальный прогон

Для каждого случая записать PASS / FAIL / OPEN и ссылки на обезличенные артефакты, фактические контрольные тики, назначения/подтверждения и наблюдения интерфейса. Ожидаемые трассы выше не заменять выдуманными «реальными» журналами. PASS контроллера возможен в изолированном стенде с явным сопоставлением G; сквозной PASS возврата direct и Relay пока заблокирован открытым механизмом идентичности. Открыты также формат wire-подтверждений/защита от устаревшей истории, таймаут обнаружения разрыва, обработка гонки выбора и конечный экран завершения. Проверять поведение по смыслу, не объявляя вспомогательные имена полей игровым API.

В отчёте оставить только локальные псевдонимы, тики, источник сопоставления (стенд или проверка хоста) и результат сравнения. Не публиковать реальные идентификаторы игроков, пиров и сессий, адреса, коды входа, токены или сырые журналы.
