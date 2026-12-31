using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;
using UnityEngine.UIElements;

namespace Pig.UI.M3.Tests
{
    [Serializable]
    public sealed class LayoutCase
    {
        public string scenario, locale; public int width, height, overflows, otherIssues, checkedElements;
        public List<M3LayoutIssue> issues = new List<M3LayoutIssue>();
    }

    [Serializable]
    public sealed class LayoutMatrixReport
    {
        public string task = "126/2.19"; public int cases, totalOverflows, totalOtherIssues;
        public List<LayoutCase> results = new List<LayoutCase>();
    }

    public class M3LayoutTests
    {
        static readonly Vector2Int[] Resolutions =
        {
            new Vector2Int(1920, 1080), new Vector2Int(1280, 800), new Vector2Int(1280, 720), new Vector2Int(2560, 1440),
        };
        static readonly M3Locale[] Locales = { M3Locale.En, M3Locale.Ru, M3Locale.Pseudo };
        static readonly string[] Scenarios =
        {
            "pause_default", "pause_host_confirm", "pause_guest_confirm", "sibling_cards", "sibling_empty", "captions_active",
        };

        static IEnumerator Frames(int n = 3) { for (int i = 0; i < n; i++) yield return null; }

        static VisualElement Build(M3PanelHost host, string scenario, M3UiLocalization loc)
        {
            const M3LocalPauseController.SessionRole Host = M3LocalPauseController.SessionRole.Host;
            const M3LocalPauseController.SessionRole Guest = M3LocalPauseController.SessionRole.Guest;
            switch (scenario)
            {
                case "pause_default":
                case "captions_active":
                {
                    var t = host.Show("local-pause.uxml");
                    loc.Bind(t);
                    new M3LocalPauseController(t, loc).Open(true, Host);
                    if (scenario == "captions_active")
                    {
                        // The longest approved caption in a locale, with a direction icon.
                        var cap = new M3SoundCaptionsController(t, loc, () => 0);
                        cap.Post("a11y.sub.sfx.worker.alarm", M3Direction8.NE);
                    }
                    return t;
                }
                case "pause_host_confirm":
                case "pause_guest_confirm":
                {
                    var t = host.Show("local-pause.uxml");
                    loc.Bind(t);
                    var c = new M3LocalPauseController(t, loc);
                    c.Open(true, scenario == "pause_host_confirm" ? Host : Guest);
                    c.RequestLeave();
                    return t;
                }
                default:
                {
                    var t = host.Show("sibling-selection.uxml");
                    var c = new M3SiblingSelectionController(t, loc);
                    var cards = new List<M3SiblingCard>();
                    if (scenario == "sibling_cards")
                    {
                        cards.Add(new M3SiblingCard { id = "a", nameKey = "breed.landrace.name", weightKg = 42, locationKey = "ui_m3.sibling.fixture_location", traitKey = "ui_m3.sibling.fixture_trait" });
                        cards.Add(new M3SiblingCard { id = "b", nameKey = "breed.landrace.name", weightKg = 118, locationKey = "ui_m3.sibling.fixture_location", traitKey = "ui_m3.sibling.fixture_trait" });
                    }
                    c.Show(cards, 14);
                    return t;
                }
            }
        }

        [UnityTest]
        public IEnumerator FullMatrix_LocalesByResolutions_HasZeroOverflows()
        {
            var report = new LayoutMatrixReport();
            var loc = M3UiLocalization.LoadFromRepository();
            foreach (var res in Resolutions)
            {
                using (var host = new M3PanelHost(res.x, res.y))
                {
                    yield return Frames();
                    foreach (var locale in Locales)
                        foreach (var scenario in Scenarios)
                        {
                            loc.Locale = locale;
                            var tree = Build(host, scenario, loc);
                            yield return Frames();
                            Assert.AreEqual(res.x, host.Root.worldBound.width, 1f, "panel width");
                            Assert.AreEqual(res.y, host.Root.worldBound.height, 1f, "panel height");
                            var r = M3LayoutOverflowDetector.Analyze(host.Root);
                            report.results.Add(new LayoutCase { scenario = scenario, locale = locale.ToString(), width = res.x, height = res.y,
                                overflows = r.overflows, otherIssues = r.otherIssues, checkedElements = r.checkedElements, issues = r.issues });
                            Assert.Greater(r.checkedElements, 5, $"{scenario}/{locale}/{res.x}x{res.y}: layout did not run");
                            if (res.x == 1920 && res.y == 1080)
                                tree.Query<TextElement>().ForEach(e =>
                                {
                                    if (M3ScreenController.IsVisible(e) && !string.IsNullOrEmpty(e.text))
                                        Assert.GreaterOrEqual(e.resolvedStyle.fontSize, 17f, $"{scenario}/{e.name} font size");
                                });
                        }
                }
            }
            report.cases = report.results.Count;
            foreach (var c in report.results) { report.totalOverflows += c.overflows; report.totalOtherIssues += c.otherIssues; }
            WriteReport(report);
            Assert.AreEqual(Resolutions.Length * Locales.Length * Scenarios.Length, report.cases);
            var failures = new List<string>();
            foreach (var c in report.results)
                foreach (var i in c.issues) failures.Add($"{c.scenario}/{c.locale}/{c.width}x{c.height}: {i.kind} {i.element} {i.detail}");
            Assert.AreEqual(0, report.totalOverflows, "overflows == 0\n" + string.Join("\n", failures));
            Assert.AreEqual(0, report.totalOtherIssues, "layout issues\n" + string.Join("\n", failures));
        }

        [UnityTest]
        public IEnumerator Detector_CatchesDeliberateOverflow_RedTest()
        {
            using (var host = new M3PanelHost(1280, 720))
            {
                yield return Frames();
                host.Root.Clear();
                const string overflowFixture = "Unbreakable_overflowing_text_string_that_does_not_fit";
                const string offscreenFixture = "off-screen";
                var narrow = new VisualElement { name = "narrow-box" };
                narrow.style.width = 80; narrow.style.height = 40; narrow.style.overflow = Overflow.Visible;
                var label = new Label(overflowFixture) { name = "long-label" };
                label.style.width = 80; label.style.whiteSpace = WhiteSpace.NoWrap;
                narrow.Add(label);
                host.Root.Add(narrow);
                var offscreen = new Button { text = offscreenFixture, name = "offscreen-button" };
                offscreen.style.position = Position.Absolute;
                offscreen.style.left = 1280 - 10; offscreen.style.top = 10; offscreen.style.width = 200;
                host.Root.Add(offscreen);
                yield return Frames();
                var r = M3LayoutOverflowDetector.Analyze(host.Root);
                Assert.Greater(r.overflows, 0, $"detector must catch the broken layout; checked={r.checkedElements} other={r.otherIssues} root={host.Root.worldBound} label={label.worldBound}/{label.resolvedStyle.display}");
                Assert.IsTrue(r.issues.Exists(i => i.kind == "text_overflow" && i.element == "long-label"), "text overflow");
                Assert.IsTrue(r.issues.Exists(i => i.kind == "viewport_overflow" && i.element == "offscreen-button"), "viewport overflow");
            }
        }

        static void WriteReport(LayoutMatrixReport report)
        {
            var json = JsonUtility.ToJson(report, true);
            File.WriteAllText(Path.Combine(Application.temporaryCachePath, "layout_report.json"), json);
            try
            {
                const string dir = "/private/tmp/proof-126";
                if (Directory.Exists(dir) || Directory.CreateDirectory(dir).Exists) File.WriteAllText(Path.Combine(dir, "layout_report.json"), json);
            }
            catch (Exception) { /* optional location */ }
        }
    }
}
