# Примеры проверки звукового банка

Запускай из корня репозитория. Перечень — JSON-массив уникальных идентификаторов игровых событий. Ключи `event-map` связывают события с идентификаторами звуков и клипами. `--loc` принимает один или несколько CSV с колонками `key,en,ru`. `--provenance` указывает реестр JSONL, по умолчанию используется `assets/provenance.jsonl` из репозитория.

```powershell
py -3 -B tools/audio/coverage.py --required tools/audio/examples/required.json --bank tools/audio/examples/bank-green.json --loc tools/audio/examples/loc-green.csv --provenance tools/audio/examples/provenance.jsonl
py -3 -B tools/audio/coverage.py --required tools/audio/examples/required.json --bank tools/audio/examples/bank-red.json --loc tools/audio/examples/loc-red.csv --provenance tools/audio/examples/provenance.jsonl
```

В зелёном примере все семь событий связаны с клипом. В красном удалена привязка `death_clip.fight` и в английский субтитр тревоги добавлена цифра. `example.outside_scope` показывает, что счётчик и проверки привязок ограничены входным перечнем. Три идентификатора `death_clip.*` и классы критичных сигналов взяты из спецификации M2. Остальные идентификаторы и запись о клипе синтетические.

`--clips-dir` дополнительно проверяет наличие файла по значению `clip` в указанном каталоге. Примеры проверяют ссылки на клип и запись происхождения без аудиофайлов. Проверка хэшей и лицензий реестра выполняется гейтом происхождения ассетов.

Код выхода 0 означает успешную проверку, 1 — ошибки покрытия или привязок, 2 — ошибки входных данных. Процент показывает, для скольких требуемых событий есть запись в `event-map`. Ошибка клипа, происхождения или субтитра в существующей записи даёт код 1 при любом проценте покрытия.
