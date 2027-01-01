using System.Collections;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;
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

                view.SetPrompt("Hold {input:snout_hold} and press {input:interact}");
                view.BindTracker(tracker);
                host.Root.Add(view);
                yield return Frames();

                AssertBadgeState(view, ControlDeviceFamily.KeyboardMouse, "RMB", "E");

                tracker.SetOverride(ControlDeviceFamily.Xbox);
                yield return Frames();
                AssertBadgeState(view, ControlDeviceFamily.Xbox, "LT", "X");

                tracker.SetOverride(ControlDeviceFamily.PlayStation);
                yield return Frames();
                AssertBadgeState(view, ControlDeviceFamily.PlayStation, "L2", "Square");

                tracker.SetOverride(ControlDeviceFamily.SteamDeck);
                yield return Frames();
                AssertBadgeState(view, ControlDeviceFamily.SteamDeck, "L2", "X");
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
                    Assert.IsNotNull(promptHost.PromptView);
                    Assert.AreEqual("A", promptHost.PromptView.Badges[0].LabelText);
                    Assert.AreEqual("B", promptHost.PromptView.Badges[1].LabelText);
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
                "glyph.prompt,Hold {input:snout_hold} then press {input:interact},Держи {input:snout_hold} и нажми {input:interact}\n");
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
