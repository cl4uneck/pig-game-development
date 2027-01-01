# Решение по способу показа глифов управления (2.19+, Б23)

- **Задача:** `#127` (`2.19+`, [readiness-review.md:179])
- **Статус:** реализация локального провайдера и шва расширения без Steamworks API (до возврата к Steam по `ЗР-04`).
- **Выбор (Б23):**
  1. Основной интерфейс — `IControlGlyphProvider` (`game/Assets/UI/Runtime/ControlGlyphs/ControlGlyphTypes.cs`). Весь UI (`M3UiLocalization`, `ControlGlyphPromptView`, `ControlGlyphBadge`, `ControlGlyphPromptHost`) работает только через него и токены `{input:<action>}` (`L-12`).
  2. Текущая реализация — `LocalControlGlyphProvider` (`ControlGlyphCatalog.cs`): покрывает `KeyboardMouse`, `Xbox`, `PlayStation`, `SteamDeck`, все канонические токены из `content/loc/actions.json`, а также `ui_up/down/left/right`, `move`, `snout`, `ping`, `confirm`, `cancel`. Для каждого глифа заданы безопасная подпись, метаданные символа, форма значка (смысл не опирается только на цвет), текст для доступности и `SpriteKey` вида `glyph/<device>/<button>`.
  3. **Без зависимости от Steamworks API:** `PigGame.UI.asmdef` не ссылается на `com.rlabrecque.steamworks.net`. После `ЗР-04` адаптер Steam Input API подключается как реализация `IControlGlyphProvider` без правок экранов.
  4. **Задел под CC0-атлас (Kenney Input Prompts):** `SpriteKey` уже задан для каждого устройства и действия; подключение текстурного атласа выполняется после проверки лицензии по `ADR-005`.
  5. **Детекция устройства:** `ControlGlyphDeviceDetector` использует Unity Input System (`activeInputHandler: 1`) с чистой функцией `TryClassify(layout, name, product, manufacturer, out family)` и трекером `ControlGlyphDeviceTracker` с детерминированным override для тестов и превью.
  6. **Жизненный цикл:** `ControlGlyphPromptView` отписывается на `DetachFromPanelEvent` / `Dispose()`, `ControlGlyphPromptHost` — в `OnDisable()` / `OnDestroy()`.
- **Оставшийся физический шаг (`Refs #127`):** реальные скриншоты на Steam Deck и PS-геймпаде выполняет C (`readiness-review.md:179`).
