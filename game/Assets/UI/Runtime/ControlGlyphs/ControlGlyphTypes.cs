using System;

namespace Pig.UI.M3
{
    /// <summary>
    /// Supported control glyph device families (roadmap 2.19+, blocker B23).
    /// </summary>
    public enum ControlDeviceFamily
    {
        KeyboardMouse = 0,
        Xbox = 1,
        PlayStation = 2,
        SteamDeck = 3
    }

    /// <summary>
    /// Visual silhouette class for a control glyph badge so meaning never relies on color alone.
    /// </summary>
    public enum ControlGlyphShape
    {
        KeyCap = 0,
        WideKey = 1,
        MouseButton = 2,
        FaceCircle = 3,
        BumperPill = 4,
        TriggerTab = 5,
        DpadCross = 6,
        StickRing = 7,
        SystemOval = 8,
        FallbackBox = 9
    }

    /// <summary>
    /// Immutable glyph descriptor resolved for an action token and target device family.
    /// Carries safe badge text, compact visual symbol metadata, shape class, accessible text,
    /// and a sprite key seam for future CC0 prompt packs (e.g. Kenney Input Prompts) or Steam Input icons.
    /// </summary>
    public sealed class ControlGlyphDescriptor
    {
        public string ActionId { get; }
        public ControlDeviceFamily DeviceFamily { get; }
        public string Label { get; }
        public string Symbol { get; }
        public ControlGlyphShape Shape { get; }
        public string AccessibleText { get; }
        public string SpriteKey { get; }
        public bool IsFallback { get; }

        public ControlGlyphDescriptor(
            string actionId,
            ControlDeviceFamily deviceFamily,
            string label,
            string symbol,
            ControlGlyphShape shape,
            string accessibleText,
            string spriteKey,
            bool isFallback = false)
        {
            ActionId = actionId ?? string.Empty;
            DeviceFamily = deviceFamily;
            Label = string.IsNullOrEmpty(label) ? "?" : label;
            Symbol = string.IsNullOrEmpty(symbol) ? Label : symbol;
            Shape = shape;
            AccessibleText = string.IsNullOrEmpty(accessibleText) ? Label : accessibleText;
            SpriteKey = spriteKey ?? string.Empty;
            IsFallback = isFallback;
        }

        public static ControlGlyphDescriptor CreateFallback(string actionId, ControlDeviceFamily deviceFamily)
        {
            var normalized = string.IsNullOrWhiteSpace(actionId) ? "?" : actionId.Trim();
            var deviceSlug = deviceFamily.ToString().ToLowerInvariant();
            return new ControlGlyphDescriptor(
                normalized,
                deviceFamily,
                normalized,
                normalized,
                ControlGlyphShape.FallbackBox,
                normalized == "?" ? "Unbound action" : $"Unbound action {normalized}",
                $"glyph/{deviceSlug}/fallback",
                isFallback: true);
        }
    }

    /// <summary>
    /// Seam for resolving control glyph descriptors for logical input actions.
    /// LocalControlGlyphProvider is the default zero-Steamworks implementation.
    /// A Steam Input API adapter may implement this interface after ZR-04 returns to Steam.
    /// </summary>
    public interface IControlGlyphProvider
    {
        string ProviderId { get; }
        bool TryResolve(string actionId, ControlDeviceFamily deviceFamily, out ControlGlyphDescriptor glyph);
        ControlGlyphDescriptor Resolve(string actionId, ControlDeviceFamily deviceFamily);
    }
}
