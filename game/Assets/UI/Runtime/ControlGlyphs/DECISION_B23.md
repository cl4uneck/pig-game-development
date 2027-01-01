# Решение по способу показа глифов управления (2.19+, Б23)

- **Задача:** `#127` (`2.19+`, [readiness-review.md:179])
- **Статус:** реализация локального провайдера и шва расширения без Steamworks API (до возврата к Steam по `ЗР-04`).
- **Выбор (Б23):**
  1. Основной интерфейс — `IControlGlyphProvider` (`game/Assets/UI/Runtime/ControlGlyphs/ControlGlyphTypes.cs`). Весь UI (`M3UiLocalization`, `ControlGlyphPromptView`, `ControlGlyphBadge`, `ControlGlyphPromptHost`) работает только через него и токены `{input:<action>}` (`L-12`).
  2. `LocalControlGlyphProvider` читает `effectivePath` из `InputSystem.actions` при каждом разрешении токена. По пути контрола и семейству устройства выбираются подпись, символ, форма, текст для доступности и `SpriteKey`. В `Player` действие `Interact` использует E и северную кнопку (Y, Triangle, Y), `Attack` — левую кнопку мыши и западную кнопку (X, Square, X), `Crouch` — C и восточную кнопку, `Sprint` — левый Shift и нажатие левого стика. Для `Move` и `UI/Navigate` показывается один доступный вариант. `confirm` и `cancel` используют назначения `UI/Submit` и `UI/Cancel`.
     Список `content/loc/actions.json` задаёт имена токенов. У `snout`, `snout_push`, `snout_hold`, `snout_dig`, `ping`, `vote_yes`, `vote_no` и `pause` нет назначений в текущей карте. Для них, отключённых и неподдерживаемых назначений выводится `?` с признаком `IsFallback`. Действия пятачка не связаны с `Attack`.
  3. **Без зависимости от Steamworks API:** `PigGame.UI.asmdef` не ссылается на `com.rlabrecque.steamworks.net`. После `ЗР-04` адаптер Steam Input API подключается как реализация `IControlGlyphProvider` без правок экранов.
  4. **Задел под CC0-атлас (Kenney Input Prompts):** `SpriteKey` задан для каждого поддерживаемого контрола; подключение текстурного атласа выполняется после проверки лицензии по `ADR-005`.
  5. **Детекция устройства:** `ControlGlyphDeviceDetector` использует Unity Input System (`activeInputHandler: 1`) с чистой функцией `TryClassify(layout, name, product, manufacturer, out family)` и трекером `ControlGlyphDeviceTracker` с детерминированным override для тестов и превью.
  6. **Жизненный цикл:** `ControlGlyphPromptView` отписывается на `DetachFromPanelEvent` / `Dispose()`, `ControlGlyphPromptHost` подписывает свой трекер при подключении к панели, отписывает в `OnDisable()` и освобождает при замене или уничтожении. Подписками переданного извне трекера управляет его владелец.
- **Оставшийся физический шаг (`Refs #127`):** реальные скриншоты на Steam Deck и PS-геймпаде выполняет C (`readiness-review.md:179`).
