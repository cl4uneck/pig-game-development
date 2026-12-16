# Стадия 1 — исследовательский список звуков

Проверка страниц и лицензий: 2026-12-16. Это кандидаты по описанию, не утверждённые на слух звуки. Пакеты Kenney проверены по индексированным страницам источника (сам сайт ограничил доступ); проверить лицензию и конкретный файл повторно перед загрузкой. Freesound — только CC0; Pixabay — [Content License](https://pixabay.com/service/license-summary/), запрет самостоятельного распространения.

Граница: десять событий принятой [таблицы 2.18/M3](https://github.com/cl4uneck/pig-game-base/blob/main/art-audio/m2-audio-stub-coverage.md) и текущего `game/Assets/Audio/stub-m2.json`; полный состав банка стадии 1 ещё не определён ([ADR-013](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-013-ui-toolkit-and-audio-mix.md)). Критичные сигналы должны остаться различимыми; для роликов смерти исключить реалистичный визг. Пакет или отдельный звук — кандидат на слой, не гарантия завершённого ролика. Требуется прослушивание и выбор, особенно голоса поросят — S.

## Черновики

Каждый `draft` соответствует форме `assets/provenance.schema.json`, но **не является записью об имеющемся ассете**. Путь `DRAFT-*`, 64 нуля в `sha256`, время `created_utc` и `ai_generated: false` — синтаксические заполнители, не факты о файле или способе создания. До импорта после kill-критерия выбрать конкретный файл, повторно проверить лицензию и происхождение/AI, указать реальный путь, SHA-256 содержимого и время создания, затем добавить запись в реестр. Никаких аудиофайлов не загружено и банк не изменён. Поле `author` — автор источника; `author_agent` — составитель черновика.

```json shortlist
[
  {
    "id": "alarm",
    "candidate": "Random Alarm",
    "author": "JeremayJimenez",
    "license_checked": "2026-12-16",
    "events": [
      "worker.alarm",
      "worker.shout"
    ],
    "note": "Сигнал тревоги; для окрика лишь импульс, без разборчивых слов.",
    "draft": {
      "path": "assets/audio/DRAFT-alarm.wav",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
      "tool": "JeremayJimenez",
      "source_url": "https://pixabay.com/sound-effects/film-special-effects-random-alarm-police_car_light-319318/",
      "license": "Pixabay",
      "attribution": "JeremayJimenez",
      "ai_generated": false,
      "created_utc": "2026-12-16T00:00:00Z",
      "author_agent": "codex"
    }
  },
  {
    "id": "steps",
    "candidate": "Footsteps on hard floor",
    "author": "OxidVideos",
    "license_checked": "2026-12-16",
    "events": [
      "worker.near",
      "worker.passage"
    ],
    "note": "Кандидат шагов; оценить направление и приближение, без голоса при проходе.",
    "draft": {
      "path": "assets/audio/DRAFT-steps.wav",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
      "tool": "OxidVideos",
      "source_url": "https://pixabay.com/sound-effects/film-special-effects-footsteps-on-hard-floor-356919/",
      "license": "Pixabay",
      "attribution": "OxidVideos",
      "ai_generated": false,
      "created_utc": "2026-12-16T00:00:00Z",
      "author_agent": "codex"
    }
  },
  {
    "id": "vote",
    "candidate": "Interface Sounds",
    "author": "Kenney",
    "license_checked": "2026-12-16",
    "events": [
      "vote.open",
      "vote.result"
    ],
    "note": "Пакет интерфейсных сигналов; отдельные клипы ещё не выбраны.",
    "draft": {
      "path": "assets/audio/DRAFT-vote.wav",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
      "tool": "Kenney",
      "source_url": "https://kenney.nl/assets/interface-sounds",
      "license": "CC0-1.0",
      "attribution": "Kenney",
      "ai_generated": false,
      "created_utc": "2026-12-16T00:00:00Z",
      "author_agent": "codex"
    }
  },
  {
    "id": "voices",
    "candidate": "Large crowd from above",
    "author": "eguobyte",
    "license_checked": "2026-12-16",
    "events": [
      "worker.conversation_occluded"
    ],
    "note": "Большая толпа — только исследовательский кандидат: проверить, можно ли сделать неразборчивое бормотание малого числа людей; иначе заменить.",
    "draft": {
      "path": "assets/audio/DRAFT-voices.wav",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
      "tool": "eguobyte",
      "source_url": "https://freesound.org/people/eguobyte/sounds/360699/",
      "license": "CC0-1.0",
      "attribution": "eguobyte",
      "ai_generated": false,
      "created_utc": "2026-12-16T00:00:00Z",
      "author_agent": "codex"
    }
  },
  {
    "id": "impact",
    "candidate": "Impact Sounds",
    "author": "Kenney",
    "license_checked": "2026-12-16",
    "events": [
      "death_clip.electric_fence",
      "death_clip.stampede",
      "death_clip.fight"
    ],
    "note": "Пакет ударов — кандидат на бытовой удар/штамп, не полный звуковой ряд роликов; остальные слои подобрать после kill-критерия.",
    "draft": {
      "path": "assets/audio/DRAFT-impact.wav",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
      "tool": "Kenney",
      "source_url": "https://kenney.nl/assets/impact-sounds",
      "license": "CC0-1.0",
      "attribution": "Kenney",
      "ai_generated": false,
      "created_utc": "2026-12-16T00:00:00Z",
      "author_agent": "codex"
    }
  }
]
```
