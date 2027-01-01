using System.Collections;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;
using UnityEngine.UIElements;

namespace Pig.UI.M3.Tests
{
    public class ControlGlyphPlayModeTests
    {
        static readonly ControlDeviceFamily[] AllDevices =
        {
            ControlDeviceFamily.KeyboardMouse,
            ControlDeviceFamily.Xbox,
            ControlDeviceFamily.PlayStation,
            ControlDeviceFamily.SteamDeck,
        };

        static IEnumerator Frames(int count = 3)
        {
            for (int i = 0; i < count; i++) yield return null;
        }

        [UnityTest]
        public IEnumerator PromptView_LiveDeviceSwitch_UpdatesBadgesAndClassesAcrossAllDevices()
        {
            using (var host = new M3PanelHost(1280, 800))
            using (var tracker = new ControlGlyphDeviceTracker(ControlDeviceFamily.KeyboardMouse, subscribeToInputSystem: false))
            using (var view = new ControlGlyphPromptView())
            {
                ApplyM3Theme(host.Root);

                view.SetPrompt("Hold {input:sprint} and press {input:interact}");
                view.BindTracker(tracker);
                host.Root.Add(view);
                yield return Frames();

                AssertBadgeState(view, ControlDeviceFamily.KeyboardMouse, "Left Shift", "E");

                tracker.SetOverride(ControlDeviceFamily.Xbox);
                yield return Frames();
                AssertBadgeState(view, ControlDeviceFamily.Xbox, "LS Click", "Y");

                tracker.SetOverride(ControlDeviceFamily.PlayStation);
                yield return Frames();
                AssertBadgeState(view, ControlDeviceFamily.PlayStation, "L3", "Triangle");

                tracker.SetOverride(ControlDeviceFamily.SteamDeck);
                yield return Frames();
                AssertBadgeState(view, ControlDeviceFamily.SteamDeck, "LS Click", "Y");
            }
        }

        [UnityTest]
        public IEnumerator PromptHost_DefaultTracker_FollowsInputOnlyWhileEnabled()
        {
            using (var panel = new M3PanelHost(1280, 800))
            {
                var go = new GameObject("DefaultGlyphHost");
                Gamepad pad = null;
                Keyboard keyboard = null;
                // Batch mode has no focused Game view. Route the virtual devices to
                // the player while keeping the project's real InputSystem.actions.
                var settings = InputSystem.settings;
                var background = settings.backgroundBehavior;
#if UNITY_EDITOR
                var editorInput = settings.editorInputBehaviorInPlayMode;
#endif
                try
                {
                    settings.backgroundBehavior = InputSettings.BackgroundBehavior.IgnoreFocus;
#if UNITY_EDITOR
                    settings.editorInputBehaviorInPlayMode = InputSettings.EditorInputBehaviorInPlayMode.AllDeviceInputAlwaysGoesToGameView;
#endif
                    pad = InputSystem.AddDevice<Gamepad>();
                    keyboard = InputSystem.AddDevice<Keyboard>();
                    var host = go.AddComponent<ControlGlyphPromptHost>();
                    host.Initialize(panel.Document, "{input:interact} {input:crouch}");
                    var tracker = host.Tracker;
                    Assert.IsTrue(tracker.IsSubscribed);
                    AssertBadgeState(host.PromptView, ControlDeviceFamily.KeyboardMouse, "E", "C");

                    InputSystem.QueueStateEvent(pad, new GamepadState().WithButton(GamepadButton.North));
                    InputSystem.Update();
                    AssertBadgeState(host.PromptView, ControlDeviceFamily.Xbox, "Y", "B");

                    host.enabled = false;
                    Assert.IsFalse(tracker.IsSubscribed);
                    Assert.IsNull(host.PromptView);
                    Assert.IsNull(panel.Root.Q<ControlGlyphPromptView>());
                    InputSystem.QueueStateEvent(keyboard, new KeyboardState(Key.C));
                    InputSystem.Update();
                    Assert.AreEqual(ControlDeviceFamily.Xbox, tracker.CurrentDevice);

                    host.enabled = true;
                    Assert.IsTrue(tracker.IsSubscribed);
                    AssertBadgeState(host.PromptView, ControlDeviceFamily.Xbox, "Y", "B");
                    InputSystem.QueueStateEvent(keyboard, new KeyboardState(Key.E));
                    InputSystem.Update();
                    AssertBadgeState(host.PromptView, ControlDeviceFamily.KeyboardMouse, "E", "C");

                    host.Initialize(panel.Document, "{input:interact}");
                    Assert.IsFalse(tracker.IsSubscribed);
                    Assert.IsFalse(tracker.NotifyDeviceActivity(pad), "Replaced tracker must be disposed");
                    var replacement = host.Tracker;
                    Assert.IsTrue(replacement.IsSubscribed);
                    InputSystem.QueueStateEvent(pad, new GamepadState().WithButton(GamepadButton.East));
                    InputSystem.Update();
                    Assert.AreEqual("Y", host.PromptView.PlainText);
                    InputSystem.RemoveDevice(pad);
                    Assert.AreEqual("E", host.PromptView.PlainText);

                    Object.Destroy(host);
                    yield return null;
                    Assert.IsFalse(replacement.IsSubscribed);
                    Assert.IsFalse(replacement.NotifyDeviceActivity(keyboard));
                    Assert.IsNull(panel.Root.Q<ControlGlyphPromptView>());
                }
                finally
                {
                    Object.Destroy(go);
                    if (pad != null && pad.added) InputSystem.RemoveDevice(pad);
                    if (keyboard != null && keyboard.added) InputSystem.RemoveDevice(keyboard);
#if UNITY_EDITOR
                    settings.editorInputBehaviorInPlayMode = editorInput;
#endif
                    settings.backgroundBehavior = background;
                }
            }
        }

        [UnityTest]
        public IEnumerator PromptHost_OnDisable_UnsubscribesAndClearsStateCleanly()
        {
            using (var host = new M3PanelHost(1280, 800))
            using (var tracker = new ControlGlyphDeviceTracker(ControlDeviceFamily.KeyboardMouse, subscribeToInputSystem: false))
            {
                var go = new GameObject("ControlGlyphPromptHostTest");
                try
                {
                    var promptHost = go.AddComponent<ControlGlyphPromptHost>();
                    promptHost.Initialize(host.Document, "Press {input:ui_submit} or {input:ui_cancel}", tracker);
                    yield return Frames();

                    Assert.IsTrue(promptHost.IsSubscribed);
                    Assert.IsFalse(tracker.IsSubscribed, "Caller controls external subscription");
                    Assert.IsNotNull(promptHost.PromptView);
                    Assert.AreEqual("Enter", promptHost.PromptView.Badges[0].LabelText);

                    tracker.SetOverride(ControlDeviceFamily.PlayStation);
                    yield return Frames();
                    Assert.AreEqual("Cross", promptHost.PromptView.Badges[0].LabelText);

                    go.SetActive(false);
                    yield return Frames();
                    Assert.IsFalse(promptHost.IsSubscribed);
                    Assert.IsNull(promptHost.PromptView);

                    // Changing device while disabled must not leak or throw.
                    tracker.SetOverride(ControlDeviceFamily.SteamDeck);
                    yield return Frames();
                    Assert.IsNull(promptHost.PromptView);

                    go.SetActive(true);
                    yield return Frames();
                    Assert.IsTrue(promptHost.IsSubscribed);
                    Assert.IsFalse(tracker.IsSubscribed, "Caller controls external subscription");
                    Assert.IsNotNull(promptHost.PromptView);
                    Assert.AreEqual("A", promptHost.PromptView.Badges[0].LabelText);
                    Assert.AreEqual("B", promptHost.PromptView.Badges[1].LabelText);

                    tracker.Subscribe();
                    promptHost.enabled = false;
                    Assert.IsTrue(tracker.IsSubscribed);
                    Object.Destroy(promptHost);
                    yield return null;
                    Assert.IsTrue(tracker.IsSubscribed);
                    Assert.IsTrue(tracker.NotifyDeviceActivity("Keyboard", "Keyboard"));
                }
                finally
                {
                    Object.Destroy(go);
                }
            }
        }

        [UnityTest]
        public IEnumerator PromptView_HasZeroLayoutIssues_AcrossDevicesAndLocales()
        {
            var loc = M3UiLocalization.FromCsv(
                "key,en,ru\n" +
                "glyph.prompt,Hold {input:sprint} then press {input:interact},Держи {input:sprint} и нажми {input:interact}\n");
            var locales = new[] { M3Locale.En, M3Locale.Ru, M3Locale.Pseudo };

            using (var host = new M3PanelHost(1920, 1080))
            {
                ApplyM3Theme(host.Root);
                var container = new VisualElement { name = "glyph-layout-container" };
                container.AddToClassList("m3-panel");
                host.Root.Add(container);

                foreach (var locale in locales)
                {
                    loc.Locale = locale;
                    foreach (var device in AllDevices)
                    {
                        container.Clear();
                        loc.ActiveDeviceFamily = device;
                        using (var view = new ControlGlyphPromptView())
                        {
                            view.SetLocalizedPrompt(loc, "glyph.prompt");
                            container.Add(view);
                            yield return Frames();

                            var report = M3LayoutOverflowDetector.Analyze(host.Root);
                            Assert.AreEqual(0, report.overflows, $"{locale}/{device} overflows");
                            Assert.AreEqual(0, report.otherIssues, $"{locale}/{device} other issues");
                            view.Query<TextElement>().ForEach(e =>
                            {
                                if (M3ScreenController.IsVisible(e) && !string.IsNullOrEmpty(e.text))
                                    Assert.GreaterOrEqual(e.resolvedStyle.fontSize, 17f, $"{locale}/{device}/{e.name} font size");
                            });
                        }
                    }
                }
            }
        }

        static void AssertBadgeState(ControlGlyphPromptView view, ControlDeviceFamily device, string expectedFirst, string expectedSecond)
        {
            Assert.AreEqual(device, view.ActiveDevice);
            Assert.AreEqual(2, view.Badges.Count);
            Assert.AreEqual(expectedFirst, view.Badges[0].LabelText);
            Assert.AreEqual(expectedSecond, view.Badges[1].LabelText);
            Assert.IsTrue(view.Badges[0].ClassListContains(ControlGlyphBadge.DeviceClass(device)));
            Assert.IsTrue(view.Badges[1].ClassListContains(ControlGlyphBadge.DeviceClass(device)));
        }

        static void ApplyM3Theme(VisualElement root)
        {
#if UNITY_EDITOR
            var sheet = UnityEditor.AssetDatabase.LoadAssetAtPath<StyleSheet>("Assets/UI/M3/theme.uss");
            if (sheet != null && !root.styleSheets.Contains(sheet))
                root.styleSheets.Add(sheet);
#endif
        }
    }
}
