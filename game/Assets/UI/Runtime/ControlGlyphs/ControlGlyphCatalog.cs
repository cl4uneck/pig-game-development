using System;
using System.Collections.Generic;

namespace Pig.UI.M3
{
    /// <summary>
    /// Default local control glyph catalog (zero Steamworks dependency, blocker B23 / roadmap 2.19+).
    /// Covers all canonical L-12 tokens from content/loc/actions.json plus directional UI and core gameplay tokens.
    /// Sprite keys follow glyph/&lt;device&gt;/&lt;button&gt; so CC0 sprite packs (Kenney Input Prompts) can attach later.
    /// </summary>
    public sealed class LocalControlGlyphProvider : IControlGlyphProvider
    {
        readonly struct GlyphEntry
        {
            public readonly string Label;
            public readonly string Symbol;
            public readonly ControlGlyphShape Shape;
            public readonly string AccessibleText;
            public readonly string SpriteSlug;

            public GlyphEntry(string label, string symbol, ControlGlyphShape shape, string accessibleText, string spriteSlug)
            {
                Label = label;
                Symbol = symbol;
                Shape = shape;
                AccessibleText = accessibleText;
                SpriteSlug = spriteSlug;
            }
        }

        public const string DefaultProviderId = "local-default";

        public static readonly LocalControlGlyphProvider Default = new LocalControlGlyphProvider();

        static readonly string[] CoreActionList =
        {
            // Canonical L-12 tokens (content/loc/actions.json)
            "snout_push",
            "snout_hold",
            "snout_dig",
            "interact",
            "sprint",
            "crouch",
            "vote_yes",
            "vote_no",
            "pause",
            "ui_submit",
            "ui_cancel",
            // Directional UI tokens (used by M3UiLocalization)
            "ui_up",
            "ui_down",
            "ui_left",
            "ui_right",
            // Core gameplay / prompt tokens
            "move",
            "snout",
            "ping",
            "confirm",
            "cancel",
        };

        public static IReadOnlyList<string> KnownActions => CoreActionList;

        static readonly Dictionary<ControlDeviceFamily, Dictionary<string, GlyphEntry>> Catalog =
            new Dictionary<ControlDeviceFamily, Dictionary<string, GlyphEntry>>
            {
                {
                    ControlDeviceFamily.KeyboardMouse,
                    new Dictionary<string, GlyphEntry>(StringComparer.OrdinalIgnoreCase)
                    {
                        { "move", new GlyphEntry("WASD", "WASD", ControlGlyphShape.WideKey, "WASD keys", "wasd") },
                        { "interact", new GlyphEntry("E", "E", ControlGlyphShape.KeyCap, "E key", "e") },
                        { "snout", new GlyphEntry("LMB", "LMB", ControlGlyphShape.MouseButton, "Left mouse button", "mouse_left") },
                        { "snout_push", new GlyphEntry("LMB", "LMB", ControlGlyphShape.MouseButton, "Left mouse button", "mouse_left") },
                        { "snout_hold", new GlyphEntry("RMB", "RMB", ControlGlyphShape.MouseButton, "Right mouse button", "mouse_right") },
                        { "snout_dig", new GlyphEntry("F", "F", ControlGlyphShape.KeyCap, "F key", "f") },
                        { "sprint", new GlyphEntry("Shift", "Shift", ControlGlyphShape.WideKey, "Shift key", "shift") },
                        { "crouch", new GlyphEntry("Ctrl", "Ctrl", ControlGlyphShape.WideKey, "Control key", "ctrl") },
                        { "ping", new GlyphEntry("Q", "Q", ControlGlyphShape.KeyCap, "Q key", "q") },
                        { "vote_yes", new GlyphEntry("Y", "Y", ControlGlyphShape.KeyCap, "Y key", "y") },
                        { "vote_no", new GlyphEntry("N", "N", ControlGlyphShape.KeyCap, "N key", "n") },
                        { "pause", new GlyphEntry("Esc", "Esc", ControlGlyphShape.WideKey, "Escape key", "esc") },
                        { "ui_submit", new GlyphEntry("Enter", "Enter", ControlGlyphShape.WideKey, "Enter key", "enter") },
                        { "confirm", new GlyphEntry("Enter", "Enter", ControlGlyphShape.WideKey, "Enter key", "enter") },
                        { "ui_cancel", new GlyphEntry("Esc", "Esc", ControlGlyphShape.WideKey, "Escape key", "esc") },
                        { "cancel", new GlyphEntry("Esc", "Esc", ControlGlyphShape.WideKey, "Escape key", "esc") },
                        { "ui_up", new GlyphEntry("W", "W", ControlGlyphShape.KeyCap, "W key", "w") },
                        { "ui_down", new GlyphEntry("S", "S", ControlGlyphShape.KeyCap, "S key", "s") },
                        { "ui_left", new GlyphEntry("A", "A", ControlGlyphShape.KeyCap, "A key", "a") },
                        { "ui_right", new GlyphEntry("D", "D", ControlGlyphShape.KeyCap, "D key", "d") },
                    }
                },
                {
                    ControlDeviceFamily.Xbox,
                    new Dictionary<string, GlyphEntry>(StringComparer.OrdinalIgnoreCase)
                    {
                        { "move", new GlyphEntry("LS", "LS", ControlGlyphShape.StickRing, "Left stick", "ls") },
                        { "interact", new GlyphEntry("X", "X", ControlGlyphShape.FaceCircle, "X button", "x") },
                        { "snout", new GlyphEntry("RT", "RT", ControlGlyphShape.TriggerTab, "Right trigger", "rt") },
                        { "snout_push", new GlyphEntry("RT", "RT", ControlGlyphShape.TriggerTab, "Right trigger", "rt") },
                        { "snout_hold", new GlyphEntry("LT", "LT", ControlGlyphShape.TriggerTab, "Left trigger", "lt") },
                        { "snout_dig", new GlyphEntry("RB", "RB", ControlGlyphShape.BumperPill, "Right bumper", "rb") },
                        { "sprint", new GlyphEntry("LS Click", "LS", ControlGlyphShape.StickRing, "Left stick press", "ls_press") },
                        { "crouch", new GlyphEntry("B", "B", ControlGlyphShape.FaceCircle, "B button", "b") },
                        { "ping", new GlyphEntry("LB", "LB", ControlGlyphShape.BumperPill, "Left bumper", "lb") },
                        { "vote_yes", new GlyphEntry("D-pad Up", "D-Up", ControlGlyphShape.DpadCross, "D-pad Up", "dpad_up") },
                        { "vote_no", new GlyphEntry("D-pad Down", "D-Down", ControlGlyphShape.DpadCross, "D-pad Down", "dpad_down") },
                        { "pause", new GlyphEntry("Menu", "Menu", ControlGlyphShape.SystemOval, "Menu button", "menu") },
                        { "ui_submit", new GlyphEntry("A", "A", ControlGlyphShape.FaceCircle, "A button", "a") },
                        { "confirm", new GlyphEntry("A", "A", ControlGlyphShape.FaceCircle, "A button", "a") },
                        { "ui_cancel", new GlyphEntry("B", "B", ControlGlyphShape.FaceCircle, "B button", "b") },
                        { "cancel", new GlyphEntry("B", "B", ControlGlyphShape.FaceCircle, "B button", "b") },
                        { "ui_up", new GlyphEntry("D-pad Up", "D-Up", ControlGlyphShape.DpadCross, "D-pad Up", "dpad_up") },
                        { "ui_down", new GlyphEntry("D-pad Down", "D-Down", ControlGlyphShape.DpadCross, "D-pad Down", "dpad_down") },
                        { "ui_left", new GlyphEntry("D-pad Left", "D-Left", ControlGlyphShape.DpadCross, "D-pad Left", "dpad_left") },
                        { "ui_right", new GlyphEntry("D-pad Right", "D-Right", ControlGlyphShape.DpadCross, "D-pad Right", "dpad_right") },
                    }
                },
                {
                    ControlDeviceFamily.PlayStation,
                    new Dictionary<string, GlyphEntry>(StringComparer.OrdinalIgnoreCase)
                    {
                        { "move", new GlyphEntry("L-Stick", "L", ControlGlyphShape.StickRing, "Left stick", "lstick") },
                        { "interact", new GlyphEntry("Square", "\u25a1", ControlGlyphShape.FaceCircle, "Square button", "square") },
                        { "snout", new GlyphEntry("R2", "R2", ControlGlyphShape.TriggerTab, "R2 trigger", "r2") },
                        { "snout_push", new GlyphEntry("R2", "R2", ControlGlyphShape.TriggerTab, "R2 trigger", "r2") },
                        { "snout_hold", new GlyphEntry("L2", "L2", ControlGlyphShape.TriggerTab, "L2 trigger", "l2") },
                        { "snout_dig", new GlyphEntry("R1", "R1", ControlGlyphShape.BumperPill, "R1 bumper", "r1") },
                        { "sprint", new GlyphEntry("L3", "L3", ControlGlyphShape.StickRing, "L3 stick press", "l3") },
                        { "crouch", new GlyphEntry("Circle", "\u25cb", ControlGlyphShape.FaceCircle, "Circle button", "circle") },
                        { "ping", new GlyphEntry("L1", "L1", ControlGlyphShape.BumperPill, "L1 bumper", "l1") },
                        { "vote_yes", new GlyphEntry("Up", "\u2191", ControlGlyphShape.DpadCross, "Directional Up", "dpad_up") },
                        { "vote_no", new GlyphEntry("Down", "\u2193", ControlGlyphShape.DpadCross, "Directional Down", "dpad_down") },
                        { "pause", new GlyphEntry("Options", "Options", ControlGlyphShape.SystemOval, "Options button", "options") },
                        { "ui_submit", new GlyphEntry("Cross", "\u00d7", ControlGlyphShape.FaceCircle, "Cross button", "cross") },
                        { "confirm", new GlyphEntry("Cross", "\u00d7", ControlGlyphShape.FaceCircle, "Cross button", "cross") },
                        { "ui_cancel", new GlyphEntry("Circle", "\u25cb", ControlGlyphShape.FaceCircle, "Circle button", "circle") },
                        { "cancel", new GlyphEntry("Circle", "\u25cb", ControlGlyphShape.FaceCircle, "Circle button", "circle") },
                        { "ui_up", new GlyphEntry("Up", "\u2191", ControlGlyphShape.DpadCross, "Directional Up", "dpad_up") },
                        { "ui_down", new GlyphEntry("Down", "\u2193", ControlGlyphShape.DpadCross, "Directional Down", "dpad_down") },
                        { "ui_left", new GlyphEntry("Left", "\u2190", ControlGlyphShape.DpadCross, "Directional Left", "dpad_left") },
                        { "ui_right", new GlyphEntry("Right", "\u2192", ControlGlyphShape.DpadCross, "Directional Right", "dpad_right") },
                    }
                },
                {
                    ControlDeviceFamily.SteamDeck,
                    new Dictionary<string, GlyphEntry>(StringComparer.OrdinalIgnoreCase)
                    {
                        { "move", new GlyphEntry("L-Stick", "LS", ControlGlyphShape.StickRing, "Steam Deck left stick", "lstick") },
                        { "interact", new GlyphEntry("X", "X", ControlGlyphShape.FaceCircle, "Steam Deck X button", "x") },
                        { "snout", new GlyphEntry("R2", "R2", ControlGlyphShape.TriggerTab, "Steam Deck R2 trigger", "r2") },
                        { "snout_push", new GlyphEntry("R2", "R2", ControlGlyphShape.TriggerTab, "Steam Deck R2 trigger", "r2") },
                        { "snout_hold", new GlyphEntry("L2", "L2", ControlGlyphShape.TriggerTab, "Steam Deck L2 trigger", "l2") },
                        { "snout_dig", new GlyphEntry("R1", "R1", ControlGlyphShape.BumperPill, "Steam Deck R1 bumper", "r1") },
                        { "sprint", new GlyphEntry("L4", "L4", ControlGlyphShape.BumperPill, "Steam Deck L4 grip", "l4") },
                        { "crouch", new GlyphEntry("B", "B", ControlGlyphShape.FaceCircle, "Steam Deck B button", "b") },
                        { "ping", new GlyphEntry("L1", "L1", ControlGlyphShape.BumperPill, "Steam Deck L1 bumper", "l1") },
                        { "vote_yes", new GlyphEntry("D-Up", "D-Up", ControlGlyphShape.DpadCross, "Steam Deck D-pad Up", "dpad_up") },
                        { "vote_no", new GlyphEntry("D-Down", "D-Down", ControlGlyphShape.DpadCross, "Steam Deck D-pad Down", "dpad_down") },
                        { "pause", new GlyphEntry("Menu", "Menu", ControlGlyphShape.SystemOval, "Steam Deck Menu button", "menu") },
                        { "ui_submit", new GlyphEntry("A", "A", ControlGlyphShape.FaceCircle, "Steam Deck A button", "a") },
                        { "confirm", new GlyphEntry("A", "A", ControlGlyphShape.FaceCircle, "Steam Deck A button", "a") },
                        { "ui_cancel", new GlyphEntry("B", "B", ControlGlyphShape.FaceCircle, "Steam Deck B button", "b") },
                        { "cancel", new GlyphEntry("B", "B", ControlGlyphShape.FaceCircle, "Steam Deck B button", "b") },
                        { "ui_up", new GlyphEntry("D-Up", "D-Up", ControlGlyphShape.DpadCross, "Steam Deck D-pad Up", "dpad_up") },
                        { "ui_down", new GlyphEntry("D-Down", "D-Down", ControlGlyphShape.DpadCross, "Steam Deck D-pad Down", "dpad_down") },
                        { "ui_left", new GlyphEntry("D-Left", "D-Left", ControlGlyphShape.DpadCross, "Steam Deck D-pad Left", "dpad_left") },
                        { "ui_right", new GlyphEntry("D-Right", "D-Right", ControlGlyphShape.DpadCross, "Steam Deck D-pad Right", "dpad_right") },
                    }
                },
            };

        public string ProviderId => DefaultProviderId;

        public bool TryResolve(string actionId, ControlDeviceFamily deviceFamily, out ControlGlyphDescriptor glyph)
        {
            glyph = null;
            if (string.IsNullOrWhiteSpace(actionId)) return false;

            var normalized = actionId.Trim();
            if (!Catalog.TryGetValue(deviceFamily, out var table) &&
                !Catalog.TryGetValue(ControlDeviceFamily.KeyboardMouse, out table))
            {
                return false;
            }

            if (!table.TryGetValue(normalized, out var entry)) return false;

            var deviceSlug = deviceFamily.ToString().ToLowerInvariant();
            glyph = new ControlGlyphDescriptor(
                normalized,
                deviceFamily,
                entry.Label,
                entry.Symbol,
                entry.Shape,
                entry.AccessibleText,
                $"glyph/{deviceSlug}/{entry.SpriteSlug}",
                isFallback: false);
            return true;
        }

        public ControlGlyphDescriptor Resolve(string actionId, ControlDeviceFamily deviceFamily)
        {
            return TryResolve(actionId, deviceFamily, out var glyph)
                ? glyph
                : ControlGlyphDescriptor.CreateFallback(actionId, deviceFamily);
        }
    }
}
