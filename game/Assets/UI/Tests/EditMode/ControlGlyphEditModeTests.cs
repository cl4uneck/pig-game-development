using System;
using System.Collections.Generic;
using NUnit.Framework;
using UnityEngine.UIElements;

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

        static readonly string[] CoreActions =
        {
            "snout_push", "snout_hold", "snout_dig", "interact", "sprint",
            "crouch", "vote_yes", "vote_no", "pause", "ui_submit", "ui_cancel",
            "ui_up", "ui_down", "ui_left", "ui_right",
            "move", "snout", "ping", "confirm", "cancel",
        };

        [Test]
        public void Catalog_CoversEveryCoreAction_AcrossAllFourDevices_WithDistinctDescriptors()
        {
            var provider = LocalControlGlyphProvider.Default;
            foreach (var action in CoreActions)
            {
                var spriteKeys = new HashSet<string>(StringComparer.Ordinal);
                var deviceFamilies = new HashSet<ControlDeviceFamily>();
                foreach (var device in AllDevices)
                {
                    Assert.IsTrue(provider.TryResolve(action, device, out var glyph), $"{action}/{device}");
                    Assert.IsFalse(glyph.IsFallback, $"{action}/{device} must not be fallback");
                    Assert.IsNotEmpty(glyph.Label, $"{action}/{device} label");
                    Assert.IsNotEmpty(glyph.Symbol, $"{action}/{device} symbol");
                    Assert.IsNotEmpty(glyph.AccessibleText, $"{action}/{device} accessible text");
                    Assert.IsNotEmpty(glyph.SpriteKey, $"{action}/{device} sprite key");
                    Assert.AreEqual(device, glyph.DeviceFamily, $"{action}/{device} family");
                    Assert.IsTrue(spriteKeys.Add(glyph.SpriteKey), $"{action}: duplicate sprite key {glyph.SpriteKey}");
                    Assert.IsTrue(deviceFamilies.Add(glyph.DeviceFamily), $"{action}: duplicate device family");
                }
            }
        }

        [Test]
        public void Catalog_LabelsReflectDeviceConventions()
        {
            var provider = LocalControlGlyphProvider.Default;
            Assert.AreEqual("E", provider.Resolve("interact", ControlDeviceFamily.KeyboardMouse).Label);
            Assert.AreEqual("X", provider.Resolve("interact", ControlDeviceFamily.Xbox).Label);
            Assert.AreEqual("Square", provider.Resolve("interact", ControlDeviceFamily.PlayStation).Label);
            Assert.AreEqual("X", provider.Resolve("interact", ControlDeviceFamily.SteamDeck).Label);

            Assert.AreEqual("LMB", provider.Resolve("snout_push", ControlDeviceFamily.KeyboardMouse).Label);
            Assert.AreEqual("RT", provider.Resolve("snout_push", ControlDeviceFamily.Xbox).Label);
            Assert.AreEqual("R2", provider.Resolve("snout_push", ControlDeviceFamily.PlayStation).Label);
            Assert.AreEqual("R2", provider.Resolve("snout_push", ControlDeviceFamily.SteamDeck).Label);

            Assert.AreEqual("Shift", provider.Resolve("sprint", ControlDeviceFamily.KeyboardMouse).Label);
            Assert.AreEqual("LS Click", provider.Resolve("sprint", ControlDeviceFamily.Xbox).Label);
            Assert.AreEqual("L3", provider.Resolve("sprint", ControlDeviceFamily.PlayStation).Label);
            Assert.AreEqual("L4", provider.Resolve("sprint", ControlDeviceFamily.SteamDeck).Label);

            Assert.AreEqual("Enter", provider.Resolve("ui_submit", ControlDeviceFamily.KeyboardMouse).Label);
            Assert.AreEqual("A", provider.Resolve("ui_submit", ControlDeviceFamily.Xbox).Label);
            Assert.AreEqual("Cross", provider.Resolve("ui_submit", ControlDeviceFamily.PlayStation).Label);
            Assert.AreEqual("A", provider.Resolve("ui_submit", ControlDeviceFamily.SteamDeck).Label);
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
            const string template = "Hold {input:snout_hold}, then press {input:interact} ({seconds} s)";
            Assert.AreEqual(
                "Hold RMB, then press E ({seconds} s)",
                ControlGlyphFormatter.FormatPlainText(template, ControlDeviceFamily.KeyboardMouse));
            Assert.AreEqual(
                "Hold LT, then press X ({seconds} s)",
                ControlGlyphFormatter.FormatPlainText(template, ControlDeviceFamily.Xbox));
            Assert.AreEqual(
                "Hold L2, then press Square ({seconds} s)",
                ControlGlyphFormatter.FormatPlainText(template, ControlDeviceFamily.PlayStation));
            Assert.AreEqual(
                "Hold L2, then press X ({seconds} s)",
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
