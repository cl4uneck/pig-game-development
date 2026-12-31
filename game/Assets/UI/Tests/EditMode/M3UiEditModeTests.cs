using System.Collections.Generic;
using System.IO;
using System.Text.RegularExpressions;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.UIElements;

namespace Pig.UI.M3.Tests
{
    public class M3LocalizationTests
    {
        [Test]
        public void ParseCsv_HandlesQuotesCommasAndCrLf()
        {
            var rows = M3UiLocalization.ParseCsv("key,en,ru\r\na.b,\"Hello, \"\"you\"\"\",Привет\r\n");
            Assert.AreEqual(2, rows.Count);
            Assert.AreEqual("Hello, \"you\"", rows[1][1]);
        }

        [Test]
        public void EnRuPseudo_ReturnDistinctDeterministicStrings()
        {
            var loc = M3UiLocalization.LoadFromRepository();
            Assert.IsTrue(loc.Has("ui_m3.pause.resume"));
            loc.Locale = M3Locale.En; Assert.AreEqual("Resume game", loc.Get("ui_m3.pause.resume"));
            loc.Locale = M3Locale.Ru; Assert.AreEqual("Вернуться в игру", loc.Get("ui_m3.pause.resume"));
            loc.Locale = M3Locale.Pseudo;
            var a = loc.Get("ui_m3.pause.resume");
            Assert.AreEqual(a, loc.Get("ui_m3.pause.resume"));
            StringAssert.StartsWith("[", a);
            StringAssert.EndsWith("]", a);
        }

        [Test]
        public void Pseudo_ExpandsAtLeast35Percent_AndKeepsPlaceholders()
        {
            foreach (var src in new[] { "Resume game", "Weight: {weight} kg", "Choose {input:ui_submit}" })
            {
                var p = M3UiLocalization.Pseudo(src);
                Assert.GreaterOrEqual(p.Length, src.Length * 1.35, src);
                foreach (Match m in Regex.Matches(src, @"\{[^}]+\}")) StringAssert.Contains(m.Value, p);
            }
        }

        [Test]
        public void InputTokens_ResolveByDevice_WithoutSteamworks()
        {
            var loc = M3UiLocalization.LoadFromRepository();
            Assert.AreEqual("Back to game Esc", loc.Get("ui_m3.pause.input_hint"));
            loc.InputDevice = M3InputDevice.Gamepad;
            Assert.AreEqual("Back to game B", loc.Get("ui_m3.pause.input_hint"));
            Assert.AreEqual("Choose A", loc.Get("ui_m3.sibling.input_hint"));
            loc.Locale = M3Locale.Ru;
            Assert.AreEqual("Выбрать A", loc.Get("ui_m3.sibling.input_hint"));
        }

        [Test]
        public void VariablesAreSubstituted()
        {
            var loc = M3UiLocalization.LoadFromRepository();
            Assert.AreEqual("Auto-select in 14 s", loc.Get("ui_m3.sibling.countdown", new Dictionary<string, string> { { "seconds", "14" } }));
        }

        [TestCase("local-pause.uxml")]
        [TestCase("sibling-selection.uxml")]
        public void EveryUxmlTextKeyResolves(string file)
        {
            var loc = M3UiLocalization.LoadFromRepository();
            var xml = File.ReadAllText(Path.Combine(Application.dataPath, "UI", "M3", file));
            foreach (Match m in Regex.Matches(xml, "text=\"([^\"]+)\""))
                Assert.IsTrue(loc.Has(m.Groups[1].Value), m.Groups[1].Value);
        }

        [Test]
        public void Bind_ReplacesKeysAndSurvivesLocaleSwitch()
        {
            var loc = M3UiLocalization.LoadFromRepository();
            var root = new VisualElement();
            var b = new Button { text = "ui_m3.pause.resume" };
            root.Add(b);
            loc.Bind(root);
            Assert.AreEqual("Resume game", b.text);
            loc.Locale = M3Locale.Ru; loc.Bind(root);
            Assert.AreEqual("Вернуться в игру", b.text);
        }
    }

    public class M3SoundCaptionsLogicTests
    {
        double _now;
        M3SoundCaptionsController Make(out M3UiLocalization loc)
        {
            loc = M3UiLocalization.LoadFromRepository();
            _now = 100;
            return new M3SoundCaptionsController(new VisualElement(), loc, () => _now);
        }

        [Test]
        public void Fold8To4_IsTotalAndStable()
        {
            Assert.AreEqual(M3Direction4.N, M3SoundCaptionsController.Fold(M3Direction8.N));
            Assert.AreEqual(M3Direction4.E, M3SoundCaptionsController.Fold(M3Direction8.NE));
            Assert.AreEqual(M3Direction4.E, M3SoundCaptionsController.Fold(M3Direction8.E));
            Assert.AreEqual(M3Direction4.S, M3SoundCaptionsController.Fold(M3Direction8.SE));
            Assert.AreEqual(M3Direction4.S, M3SoundCaptionsController.Fold(M3Direction8.S));
            Assert.AreEqual(M3Direction4.W, M3SoundCaptionsController.Fold(M3Direction8.SW));
            Assert.AreEqual(M3Direction4.W, M3SoundCaptionsController.Fold(M3Direction8.W));
            Assert.AreEqual(M3Direction4.N, M3SoundCaptionsController.Fold(M3Direction8.NW));
        }

        [Test]
        public void CaptionsOff_ShowsNothing_On_ShowsWithinLatencyBudget()
        {
            var c = Make(out _);
            c.Enabled = false;
            Assert.IsFalse(c.Post("a11y.sub.sfx.worker.alarm"));
            Assert.IsFalse(c.IsShowing);
            c.Enabled = true;
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.alarm", M3Direction8.NE));
            Assert.IsTrue(c.IsShowing);
            Assert.AreEqual(M3Direction4.E, c.CurrentDirection);
            Assert.LessOrEqual(c.LastShowLatencyMs, M3SoundCaptionsController.MaxShowLatencyMs);
        }

        [Test]
        public void NonGameplayCriticalKeys_AreRejected()
        {
            var c = Make(out _);
            Assert.IsFalse(c.Post("a11y.sub.sfx.feeding.signal"));
            Assert.IsFalse(c.Post("ui_m3.pause.title"));
        }

        [Test]
        public void Deduplicates_AndHigherPriorityWins_AndExpires()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.near", M3Direction8.W));
            _now += 0.5;
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.near", M3Direction8.W)); // dedup: still the same caption
            Assert.IsTrue(c.Post("a11y.sub.sfx.vote.open"));                   // higher priority (high) preempts normal
            Assert.AreEqual("a11y.sub.sfx.vote.open", c.CurrentKey);
            Assert.IsFalse(c.Post("a11y.sub.sfx.worker.near"));                // lower priority is dropped
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.alarm"));                // highest priority replaces
            Assert.AreEqual("a11y.sub.sfx.worker.alarm", c.CurrentKey);
            _now += M3SoundCaptionsController.DisplaySeconds + 0.1;
            c.Tick();
            Assert.IsFalse(c.IsShowing);
            Assert.IsTrue(c.Post("a11y.sub.sfx.vote.open"));
        }

        [Test]
        public void RepeatingAlarmEverySecond_ReappearsAfterClear_InsteadOfStarving()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.alarm"));                // t = 100, shown (_lastSeen = 100)
            _now += 1.0;
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.alarm"));                // t = 101, dedup (must not refresh _lastSeen)
            _now += 1.0;
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.alarm"));                // t = 102, re-displayed (_lastSeen = 102)
            _now += 1.0;                                                       // t = 103
            c.Clear();
            Assert.IsFalse(c.IsShowing);
            Assert.IsFalse(c.Post("a11y.sub.sfx.worker.alarm"));               // t = 103, inside 1.5s window from t=102; must not refresh _lastSeen
            _now += 1.0;                                                       // t = 104 (>= 102 + 1.5)
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.alarm"));
            Assert.IsTrue(c.IsShowing);
            Assert.AreEqual("a11y.sub.sfx.worker.alarm", c.CurrentKey);
        }

        [Test]
        public void DroppedByHigherPriority_DoesNotPoisonDedup()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.alarm"));
            _now += 0.1;
            Assert.IsFalse(c.Post("a11y.sub.sfx.vote.open"));                  // dropped while worker.alarm is active
            Assert.AreEqual("a11y.sub.sfx.worker.alarm", c.CurrentKey);
            _now += 0.1;
            c.Clear();
            Assert.IsTrue(c.Post("a11y.sub.sfx.vote.open"));                   // must show immediately; not poisoned by dropped post
            Assert.AreEqual("a11y.sub.sfx.vote.open", c.CurrentKey);
        }

        [Test]
        public void VoteOpenAndVoteResult_PreemptWorkerNear()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.near", M3Direction8.W));
            Assert.IsTrue(c.Post("a11y.sub.sfx.vote.open"));
            Assert.AreEqual("a11y.sub.sfx.vote.open", c.CurrentKey);

            c.Clear();
            _now += M3SoundCaptionsController.DedupSeconds + 0.1;
            Assert.IsTrue(c.Post("a11y.sub.sfx.worker.near", M3Direction8.E));
            Assert.IsTrue(c.Post("a11y.sub.sfx.vote.result.res"));
            Assert.AreEqual("a11y.sub.sfx.vote.result.res", c.CurrentKey);
        }
    }
}
