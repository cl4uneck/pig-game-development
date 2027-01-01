using System.Collections.Generic;
using NUnit.Framework;
using UnityEngine.InputSystem;
using UnityEditor;

namespace Pig.UI.M3.Tests
{
    public class ControlGlyphEditModeTests
    {
        sealed class StubSteamInputProvider : IControlGlyphProvider
        {
            public string ProviderId => "steam-input-stub";

            public bool TryResolve(string actionId, ControlDeviceFamily deviceFamily, out ControlGlyphDescriptor glyph)
            {
                if (actionId == "interact")
                {
                    glyph = new ControlGlyphDescriptor(
                        actionId,
                        deviceFamily,
                        "STEAM_ACT",
                        "S",
                        ControlGlyphShape.FaceCircle,
                        "Steam Input Interact",
                        $"steam/{deviceFamily.ToString().ToLowerInvariant()}/interact");
                    return true;
                }
                glyph = null;
                return false;
            }

            public ControlGlyphDescriptor Resolve(string actionId, ControlDeviceFamily deviceFamily)
            {
                return TryResolve(actionId, deviceFamily, out var glyph)
                    ? glyph
                    : LocalControlGlyphProvider.Default.Resolve(actionId, deviceFamily);
            }
        }

        static readonly ControlDeviceFamily[] AllDevices =
        {
            ControlDeviceFamily.KeyboardMouse,
            ControlDeviceFamily.Xbox,
            ControlDeviceFamily.PlayStation,
            ControlDeviceFamily.SteamDeck,
        };

        [TestCase("move", "WASD", "LS", "L-Stick", "L-Stick")]
        [TestCase("attack", "LMB", "X", "Square", "X")]
        [TestCase("interact", "E", "Y", "Triangle", "Y")]
        [TestCase("crouch", "C", "B", "Circle", "B")]
        [TestCase("sprint", "Left Shift", "LS Click", "L3", "LS Click")]
        [TestCase("ui_submit", "Enter", "A", "Cross", "A")]
        [TestCase("confirm", "Enter", "A", "Cross", "A")]
        [TestCase("ui_cancel", "Esc", "B", "Circle", "B")]
        [TestCase("cancel", "Esc", "B", "Circle", "B")]
        [TestCase("ui_up", "W", "D-pad Up", "Up", "D-Up")]
        [TestCase("ui_down", "S", "D-pad Down", "Down", "D-Down")]
        [TestCase("ui_left", "A", "D-pad Left", "Left", "D-Left")]
        [TestCase("ui_right", "D", "D-pad Right", "Right", "D-Right")]
        public void Catalog_ResolvesProjectBindings(string token, string keyboard, string xbox, string ps, string deck)
        {
            Assert.AreSame(AssetDatabase.LoadAssetAtPath<InputActionAsset>("Assets/InputSystem_Actions.inputactions"),
                InputSystem.actions);
            var expected = new[] { keyboard, xbox, ps, deck };
            for (int i = 0; i < AllDevices.Length; i++)
            {
                var device = AllDevices[i];
                Assert.IsTrue(LocalControlGlyphProvider.Default.TryResolve(token, device, out var glyph), $"{token}/{device}");
                Assert.IsFalse(glyph.IsFallback);
                Assert.AreEqual(expected[i], glyph.Label, $"{token}/{device}");
                Assert.AreEqual(device, glyph.DeviceFamily);
                Assert.IsNotEmpty(glyph.Symbol);
                Assert.IsNotEmpty(glyph.AccessibleText);
                StringAssert.StartsWith($"glyph/{device.ToString().ToLowerInvariant()}/", glyph.SpriteKey);
            }
        }

        [TestCase("snout")]
        [TestCase("snout_push")]
        [TestCase("snout_hold")]
        [TestCase("snout_dig")]
        [TestCase("ping")]
        [TestCase("pause")]
        [TestCase("vote_yes")]
        [TestCase("vote_no")]
        public void Catalog_TokensWithoutActionsNeverSuggestButtons(string token)
        {
            CollectionAssert.Contains(LocalControlGlyphProvider.KnownActions, token);
            foreach (var device in AllDevices)
            {
                Assert.IsFalse(LocalControlGlyphProvider.Default.TryResolve(token, device, out _));
                var glyph = LocalControlGlyphProvider.Default.Resolve(token, device);
                Assert.IsTrue(glyph.IsFallback);
                Assert.AreEqual("?", glyph.Label);
                Assert.AreEqual(token, glyph.ActionId);
            }
        }

        [TestCase("interact", ControlDeviceFamily.Xbox, "Y", "Y button", "y", ControlGlyphShape.FaceCircle)]
        [TestCase("interact", ControlDeviceFamily.PlayStation, "\u25b3", "Triangle button", "triangle", ControlGlyphShape.FaceCircle)]
        [TestCase("interact", ControlDeviceFamily.SteamDeck, "Y", "Steam Deck Y button", "y", ControlGlyphShape.FaceCircle)]
        [TestCase("crouch", ControlDeviceFamily.KeyboardMouse, "C", "C key", "c", ControlGlyphShape.KeyCap)]
        [TestCase("sprint", ControlDeviceFamily.SteamDeck, "LS Click", "Steam Deck left stick press", "ls_press", ControlGlyphShape.StickRing)]
        public void Catalog_MatchesMetadata(string token, ControlDeviceFamily device, string symbol, string accessible,
            string sprite, ControlGlyphShape shape)
        {
            var glyph = LocalControlGlyphProvider.Default.Resolve(token, device);
            Assert.AreEqual(symbol, glyph.Symbol);
            Assert.AreEqual(accessible, glyph.AccessibleText);
            Assert.AreEqual($"glyph/{device.ToString().ToLowerInvariant()}/{sprite}", glyph.SpriteKey);
            Assert.AreEqual(shape, glyph.Shape);
        }

        [Test]
        public void Catalog_UsesEffectiveBindingIncludingDisabledOverride()
        {
            var action = InputSystem.actions.FindAction("Player/Interact", true);
            int index = action.GetBindingIndex(path: "<Gamepad>/buttonNorth");
            Assert.GreaterOrEqual(index, 0);
            var original = action.bindings[index];
            try
            {
                action.ApplyBindingOverride(index, "<Gamepad>/buttonWest");
                var glyph = LocalControlGlyphProvider.Default.Resolve("interact", ControlDeviceFamily.PlayStation);
                Assert.AreEqual("Square", glyph.Label);
                Assert.AreEqual("glyph/playstation/square", glyph.SpriteKey);
                action.ApplyBindingOverride(index, string.Empty);
                Assert.IsFalse(LocalControlGlyphProvider.Default.TryResolve("interact", ControlDeviceFamily.Xbox, out _));
            }
            finally
            {
                action.ApplyBindingOverride(index, original);
            }
        }

        [TestCase(null)]
        [TestCase("")]
        [TestCase("   ")]
        [TestCase("nonexistent_action")]
        public void Catalog_UnknownAction_FallsBackSafelyWithoutThrowing(string actionId)
        {
            var provider = LocalControlGlyphProvider.Default;
            Assert.IsFalse(provider.TryResolve(actionId, ControlDeviceFamily.Xbox, out _));

            var glyph = provider.Resolve(actionId, ControlDeviceFamily.Xbox);
            Assert.IsNotNull(glyph);
            Assert.IsTrue(glyph.IsFallback);
            Assert.AreEqual(ControlGlyphShape.FallbackBox, glyph.Shape);
            Assert.IsNotEmpty(glyph.Label);
            Assert.IsNotEmpty(glyph.AccessibleText);
        }

        [Test]
        public void Formatter_SubstitutesMultipleTokens_AndPreservesVars()
        {
            const string template = "Hold {input:sprint}, then press {input:interact} ({seconds} s)";
            Assert.AreEqual(
                "Hold Left Shift, then press E ({seconds} s)",
                ControlGlyphFormatter.FormatPlainText(template, ControlDeviceFamily.KeyboardMouse));
            Assert.AreEqual(
                "Hold LS Click, then press Y ({seconds} s)",
                ControlGlyphFormatter.FormatPlainText(template, ControlDeviceFamily.Xbox));
            Assert.AreEqual(
                "Hold L3, then press Triangle ({seconds} s)",
                ControlGlyphFormatter.FormatPlainText(template, ControlDeviceFamily.PlayStation));
            Assert.AreEqual(
                "Hold LS Click, then press Y ({seconds} s)",
                ControlGlyphFormatter.FormatPlainText(template, ControlDeviceFamily.SteamDeck));
        }

        [Test]
        public void Formatter_TokenizesIntoTextAndActionSegments()
        {
            var segments = ControlGlyphFormatter.Tokenize("Press {input:interact} or {input:ui_cancel}!");
            Assert.AreEqual(5, segments.Count);
            Assert.AreEqual(ControlPromptSegmentKind.Text, segments[0].Kind);
            Assert.AreEqual("Press ", segments[0].Value);
            Assert.AreEqual(ControlPromptSegmentKind.InputAction, segments[1].Kind);
            Assert.AreEqual("interact", segments[1].Value);
            Assert.AreEqual(ControlPromptSegmentKind.Text, segments[2].Kind);
            Assert.AreEqual(" or ", segments[2].Value);
            Assert.AreEqual(ControlPromptSegmentKind.InputAction, segments[3].Kind);
            Assert.AreEqual("ui_cancel", segments[3].Value);
            Assert.AreEqual(ControlPromptSegmentKind.Text, segments[4].Kind);
            Assert.AreEqual("!", segments[4].Value);
        }

        [Test]
        public void ProviderSeam_AllowsFutureSteamInputOverride_InLocalizationAndPromptView()
        {
            var loc = M3UiLocalization.FromCsv("key,en,ru\ntest.prompt,Use {input:interact} or {input:ui_cancel},Жми {input:interact} или {input:ui_cancel}\n");
            loc.GlyphProvider = new StubSteamInputProvider();
            loc.ActiveDeviceFamily = ControlDeviceFamily.PlayStation;

            Assert.AreEqual("Use STEAM_ACT or Circle", loc.Get("test.prompt"));
            Assert.AreEqual("Use {input:interact} or {input:ui_cancel}", loc.GetPromptTemplate("test.prompt"));

            using (var view = new ControlGlyphPromptView())
            {
                view.SetLocalizedPrompt(loc, "test.prompt");
                Assert.AreEqual(2, view.Badges.Count);
                Assert.AreEqual("STEAM_ACT", view.Badges[0].LabelText);
                Assert.AreEqual("Circle", view.Badges[1].LabelText);
            }
        }

        [TestCase("Keyboard", "Keyboard", null, null, ControlDeviceFamily.KeyboardMouse, true)]
        [TestCase("Mouse", "Mouse", null, null, ControlDeviceFamily.KeyboardMouse, true)]
        [TestCase("XInputController", "XInputControllerWindows", "Xbox Wireless Controller", "Microsoft", ControlDeviceFamily.Xbox, true)]
        [TestCase("DualShockGamepad", "DualShockGamepadHID", "Wireless Controller", "Sony Interactive Entertainment", ControlDeviceFamily.PlayStation, true)]
        [TestCase("DualSenseGamepadHID", "DualSenseGamepadHID", "DualSense Wireless Controller", "Sony Interactive Entertainment", ControlDeviceFamily.PlayStation, true)]
        [TestCase("Gamepad", "SteamDeckController", "Steam Deck", "Valve", ControlDeviceFamily.SteamDeck, true)]
        [TestCase("Joystick", "Neptune", "Valve Neptune Controller", "Valve", ControlDeviceFamily.SteamDeck, true)]
        [TestCase("Gamepad", "GenericGamepad", "USB Gamepad", "Acme", ControlDeviceFamily.Xbox, true)]
        [TestCase("Accelerometer", "Accelerometer", "Sensor", "Unknown", ControlDeviceFamily.KeyboardMouse, false)]
        public void DeviceDetector_ClassifiesLayoutsAndVendors(
            string layout,
            string name,
            string product,
            string manufacturer,
            ControlDeviceFamily expectedFamily,
            bool expectedRecognized)
        {
            Assert.AreEqual(
                expectedRecognized,
                ControlGlyphDeviceDetector.TryClassify(layout, name, product, manufacturer, out var actual));
            Assert.AreEqual(expectedFamily, actual);
        }

        [Test]
        public void DeviceTracker_OverrideAndNotificationsAndDisposeWorkDeterministically()
        {
            var events = new List<ControlDeviceFamily>();
            using (var tracker = new ControlGlyphDeviceTracker(ControlDeviceFamily.KeyboardMouse, subscribeToInputSystem: false))
            {
                tracker.DeviceChanged += f => events.Add(f);
                Assert.IsTrue(tracker.NotifyDeviceActivity("DualSenseGamepadHID", "DualSense", "DualSense", "Sony"));
                Assert.AreEqual(ControlDeviceFamily.PlayStation, tracker.CurrentDevice);
                Assert.IsFalse(tracker.NotifyDeviceActivity("Accelerometer", "Sensor"));
                Assert.AreEqual(ControlDeviceFamily.PlayStation, tracker.CurrentDevice);

                tracker.SetOverride(ControlDeviceFamily.SteamDeck);
                Assert.AreEqual(ControlDeviceFamily.SteamDeck, tracker.CurrentDevice);
                Assert.IsTrue(tracker.NotifyDeviceActivity("XInputController", "Xbox"));
                // Override stays active until cleared.
                Assert.AreEqual(ControlDeviceFamily.SteamDeck, tracker.CurrentDevice);

                tracker.SetOverride(null);
                Assert.AreEqual(ControlDeviceFamily.Xbox, tracker.CurrentDevice);
                CollectionAssert.AreEqual(
                    new[] { ControlDeviceFamily.PlayStation, ControlDeviceFamily.SteamDeck, ControlDeviceFamily.Xbox },
                    events);

                tracker.Dispose();
                tracker.Dispose(); // idempotent
                Assert.IsFalse(tracker.NotifyDeviceActivity("Keyboard", "Keyboard"));
            }
        }
    }
}
