using System;
using System.Collections.Generic;
using UnityEngine.InputSystem;

namespace Pig.UI.M3
{
    /// <summary>
    /// Default local control glyph catalog (zero Steamworks dependency, blocker B23 / roadmap 2.19+).
    /// Only display bindings present in the project action asset. L-12 tokens alone do not assign controls.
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
            "attack",
            "snout",
            "ping",
            "confirm",
            "cancel",
        };

        public static IReadOnlyList<string> KnownActions => CoreActionList;

        // Key the artwork by physical control, not by action. A binding override must not
        // change the label without also changing the symbol, shape, tooltip and sprite.
        static readonly Dictionary<ControlDeviceFamily, Dictionary<string, GlyphEntry>> Catalog =
            new Dictionary<ControlDeviceFamily, Dictionary<string, GlyphEntry>>
            {
                {
                    ControlDeviceFamily.KeyboardMouse,
                    new Dictionary<string, GlyphEntry>(StringComparer.OrdinalIgnoreCase)
                    {
                        { "WASD", new GlyphEntry("WASD", "WASD", ControlGlyphShape.WideKey, "WASD keys", "wasd") },
                        { "<Keyboard>/e", new GlyphEntry("E", "E", ControlGlyphShape.KeyCap, "E key", "e") },
                        { "<Mouse>/leftButton", new GlyphEntry("LMB", "LMB", ControlGlyphShape.MouseButton, "Left mouse button", "mouse_left") },
                        { "<Keyboard>/leftShift", new GlyphEntry("Left Shift", "LShift", ControlGlyphShape.WideKey, "Left Shift key", "left_shift") },
                        { "<Keyboard>/c", new GlyphEntry("C", "C", ControlGlyphShape.KeyCap, "C key", "c") },
                        { "<Keyboard>/enter", new GlyphEntry("Enter", "Enter", ControlGlyphShape.WideKey, "Enter key", "enter") },
                        { "<Keyboard>/escape", new GlyphEntry("Esc", "Esc", ControlGlyphShape.WideKey, "Escape key", "esc") },
                        { "<Keyboard>/w", new GlyphEntry("W", "W", ControlGlyphShape.KeyCap, "W key", "w") },
                        { "<Keyboard>/s", new GlyphEntry("S", "S", ControlGlyphShape.KeyCap, "S key", "s") },
                        { "<Keyboard>/a", new GlyphEntry("A", "A", ControlGlyphShape.KeyCap, "A key", "a") },
                        { "<Keyboard>/d", new GlyphEntry("D", "D", ControlGlyphShape.KeyCap, "D key", "d") },
                    }
                },
                {
                    ControlDeviceFamily.Xbox,
                    new Dictionary<string, GlyphEntry>(StringComparer.OrdinalIgnoreCase)
                    {
                        { "<Gamepad>/leftStick", new GlyphEntry("LS", "LS", ControlGlyphShape.StickRing, "Left stick", "ls") },
                        { "<Gamepad>/buttonWest", new GlyphEntry("X", "X", ControlGlyphShape.FaceCircle, "X button", "x") },
                        { "<Gamepad>/buttonNorth", new GlyphEntry("Y", "Y", ControlGlyphShape.FaceCircle, "Y button", "y") },
                        { "<Gamepad>/leftStickPress", new GlyphEntry("LS Click", "LS Click", ControlGlyphShape.StickRing, "Left stick press", "ls_press") },
                        { "<Gamepad>/buttonEast", new GlyphEntry("B", "B", ControlGlyphShape.FaceCircle, "B button", "b") },
                        { "<Gamepad>/buttonSouth", new GlyphEntry("A", "A", ControlGlyphShape.FaceCircle, "A button", "a") },
                        { "<Gamepad>/dpad/up", new GlyphEntry("D-pad Up", "D-Up", ControlGlyphShape.DpadCross, "D-pad Up", "dpad_up") },
                        { "<Gamepad>/dpad/down", new GlyphEntry("D-pad Down", "D-Down", ControlGlyphShape.DpadCross, "D-pad Down", "dpad_down") },
                        { "<Gamepad>/dpad/left", new GlyphEntry("D-pad Left", "D-Left", ControlGlyphShape.DpadCross, "D-pad Left", "dpad_left") },
                        { "<Gamepad>/dpad/right", new GlyphEntry("D-pad Right", "D-Right", ControlGlyphShape.DpadCross, "D-pad Right", "dpad_right") },
                    }
                },
                {
                    ControlDeviceFamily.PlayStation,
                    new Dictionary<string, GlyphEntry>(StringComparer.OrdinalIgnoreCase)
                    {
                        { "<Gamepad>/leftStick", new GlyphEntry("L-Stick", "L", ControlGlyphShape.StickRing, "Left stick", "lstick") },
                        { "<Gamepad>/buttonWest", new GlyphEntry("Square", "\u25a1", ControlGlyphShape.FaceCircle, "Square button", "square") },
                        { "<Gamepad>/buttonNorth", new GlyphEntry("Triangle", "\u25b3", ControlGlyphShape.FaceCircle, "Triangle button", "triangle") },
                        { "<Gamepad>/leftStickPress", new GlyphEntry("L3", "L3", ControlGlyphShape.StickRing, "L3 stick press", "l3") },
                        { "<Gamepad>/buttonEast", new GlyphEntry("Circle", "\u25cb", ControlGlyphShape.FaceCircle, "Circle button", "circle") },
                        { "<Gamepad>/buttonSouth", new GlyphEntry("Cross", "\u00d7", ControlGlyphShape.FaceCircle, "Cross button", "cross") },
                        { "<Gamepad>/dpad/up", new GlyphEntry("Up", "\u2191", ControlGlyphShape.DpadCross, "Directional Up", "dpad_up") },
                        { "<Gamepad>/dpad/down", new GlyphEntry("Down", "\u2193", ControlGlyphShape.DpadCross, "Directional Down", "dpad_down") },
                        { "<Gamepad>/dpad/left", new GlyphEntry("Left", "\u2190", ControlGlyphShape.DpadCross, "Directional Left", "dpad_left") },
                        { "<Gamepad>/dpad/right", new GlyphEntry("Right", "\u2192", ControlGlyphShape.DpadCross, "Directional Right", "dpad_right") },
                    }
                },
                {
                    ControlDeviceFamily.SteamDeck,
                    new Dictionary<string, GlyphEntry>(StringComparer.OrdinalIgnoreCase)
                    {
                        { "<Gamepad>/leftStick", new GlyphEntry("L-Stick", "LS", ControlGlyphShape.StickRing, "Steam Deck left stick", "lstick") },
                        { "<Gamepad>/buttonWest", new GlyphEntry("X", "X", ControlGlyphShape.FaceCircle, "Steam Deck X button", "x") },
                        { "<Gamepad>/buttonNorth", new GlyphEntry("Y", "Y", ControlGlyphShape.FaceCircle, "Steam Deck Y button", "y") },
                        { "<Gamepad>/leftStickPress", new GlyphEntry("LS Click", "LS Click", ControlGlyphShape.StickRing, "Steam Deck left stick press", "ls_press") },
                        { "<Gamepad>/buttonEast", new GlyphEntry("B", "B", ControlGlyphShape.FaceCircle, "Steam Deck B button", "b") },
                        { "<Gamepad>/buttonSouth", new GlyphEntry("A", "A", ControlGlyphShape.FaceCircle, "Steam Deck A button", "a") },
                        { "<Gamepad>/dpad/up", new GlyphEntry("D-Up", "D-Up", ControlGlyphShape.DpadCross, "Steam Deck D-pad Up", "dpad_up") },
                        { "<Gamepad>/dpad/down", new GlyphEntry("D-Down", "D-Down", ControlGlyphShape.DpadCross, "Steam Deck D-pad Down", "dpad_down") },
                        { "<Gamepad>/dpad/left", new GlyphEntry("D-Left", "D-Left", ControlGlyphShape.DpadCross, "Steam Deck D-pad Left", "dpad_left") },
                        { "<Gamepad>/dpad/right", new GlyphEntry("D-Right", "D-Right", ControlGlyphShape.DpadCross, "Steam Deck D-pad Right", "dpad_right") },
                    }
                },
            };

        public string ProviderId => DefaultProviderId;

        public bool TryResolve(string actionId, ControlDeviceFamily deviceFamily, out ControlGlyphDescriptor glyph)
        {
            glyph = null;
            if (string.IsNullOrWhiteSpace(actionId)) return false;

            var normalized = actionId.Trim();
            if (!Catalog.TryGetValue(deviceFamily, out var table)) return false;
            var control = FindControl(normalized.ToLowerInvariant(), deviceFamily == ControlDeviceFamily.KeyboardMouse, table);
            if (control == null || !table.TryGetValue(control, out var entry)) return false;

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

        static string FindControl(string token, bool keyboard, Dictionary<string, GlyphEntry> table)
        {
            string actionPath;
            string direction = null;
            switch (token)
            {
                case "move": actionPath = "Player/Move"; break;
                case "attack": actionPath = "Player/Attack"; break;
                case "interact": actionPath = "Player/Interact"; break;
                case "crouch": actionPath = "Player/Crouch"; break;
                case "sprint": actionPath = "Player/Sprint"; break;
                case "confirm": case "ui_submit": actionPath = "UI/Submit"; break;
                case "cancel": case "ui_cancel": actionPath = "UI/Cancel"; break;
                case "ui_up": case "ui_down": case "ui_left": case "ui_right":
                    actionPath = "UI/Navigate";
                    direction = token.Substring(3);
                    break;
                default: return null;
            }

            var action = InputSystem.actions?.FindAction(actionPath);
            if (action == null) return null;
            if (keyboard && token == "move") return HasWasdComposite(action) ? "WASD" : null;
            foreach (var binding in action.bindings)
            {
                var path = binding.effectivePath;
                if (string.IsNullOrEmpty(path)) continue;
                if (direction != null)
                {
                    if (!keyboard && path == "<Gamepad>/dpad") return path + "/" + direction;
                    if (!binding.isPartOfComposite || binding.name != direction) continue;
                }
                // UI actions use Input System usages rather than literal control paths.
                if (path == "*/{Submit}") return keyboard ? "<Keyboard>/enter" : "<Gamepad>/buttonSouth";
                if (path == "*/{Cancel}") return keyboard ? "<Keyboard>/escape" : "<Gamepad>/buttonEast";
                if (table.ContainsKey(path)) return path;
            }
            return null;
        }

        static bool HasWasdComposite(InputAction action)
        {
            // Arrow keys are alternate parts of the same composite. Only advertise
            // WASD when all four keys still map to their original directions.
            bool up = false, left = false, down = false, right = false;
            foreach (var binding in action.bindings)
            {
                if (!binding.isPartOfComposite)
                {
                    up = left = down = right = false;
                    continue;
                }
                switch (binding.name)
                {
                    case "up": up |= binding.effectivePath == "<Keyboard>/w"; break;
                    case "left": left |= binding.effectivePath == "<Keyboard>/a"; break;
                    case "down": down |= binding.effectivePath == "<Keyboard>/s"; break;
                    case "right": right |= binding.effectivePath == "<Keyboard>/d"; break;
                }
                if (up && left && down && right) return true;
            }
            return false;
        }

        public ControlGlyphDescriptor Resolve(string actionId, ControlDeviceFamily deviceFamily)
        {
            return TryResolve(actionId, deviceFamily, out var glyph)
                ? glyph
                : ControlGlyphDescriptor.CreateFallback(actionId, deviceFamily);
        }
    }
}
