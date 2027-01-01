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
        public void DefaultRules_MatchAudioBankStubM2()
        {
            var bankRules = M3SoundCaptionsController.LoadRulesFromRepository();
            Assert.AreEqual(4, bankRules.Count);
            foreach (var kv in bankRules)
            {
                Assert.IsTrue(M3SoundCaptionsController.TryGetDefaultRule(kv.Key, out var builtIn), kv.Key);
                Assert.AreEqual(kv.Value.Priority, builtIn.Priority, kv.Key + " priority");
                Assert.AreEqual(kv.Value.DedupeSeconds, builtIn.DedupeSeconds, 1e-6, kv.Key + " dedupe");
                if (kv.Key == M3SoundCaptionsController.WorkerAlarmKey)
                    Assert.AreEqual(M3SoundCaptionsController.AlarmHoldSeconds, builtIn.HoldSeconds, 1e-6, kv.Key + " hold (ZR-20.7)");
                else
                    Assert.AreEqual(kv.Value.HoldSeconds, builtIn.HoldSeconds, 1e-6, kv.Key + " hold");
                Assert.AreEqual(kv.Value.UsesDirection, builtIn.UsesDirection, kv.Key + " direction");
            }
            Assert.IsFalse(bankRules.ContainsKey("a11y.sub.sfx.feeding.signal"));
            Assert.IsFalse(M3SoundCaptionsController.IsGameplayCritical("a11y.sub.sfx.feeding.signal"));
        }

        [Test]
        public void Deduplicates_AndHigherPriorityWins_AndExpires()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerNearKey, M3Direction8.W));
            Assert.AreEqual("dir-w", c.CurrentIconKind);
            _now += 0.5;
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerNearKey, M3Direction8.W)); // dedup: still the same caption
            Assert.IsTrue(c.Post(M3SoundCaptionsController.VoteOpenKey));                   // high preempts normal
            Assert.AreEqual(M3SoundCaptionsController.VoteOpenKey, c.CurrentKey);
            Assert.AreEqual("vote-open", c.CurrentIconKind);
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerNearKey));                // normal waits behind high (not shown immediately)
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerAlarmKey));               // high queues behind active high (does not displace)
            Assert.AreEqual(M3SoundCaptionsController.VoteOpenKey, c.CurrentKey);
            _now += 2.0 + 0.05;                                                             // vote.open hold (2.0s) expires -> alarm pops first
            c.Tick();
            Assert.IsTrue(c.IsShowing);
            Assert.AreEqual(M3SoundCaptionsController.WorkerAlarmKey, c.CurrentKey);
            Assert.AreEqual("alarm", c.CurrentIconKind);
            _now += 2.5 + 0.05;                                                             // alarm hold (2.5s) expires -> stale normal dropped
            c.Tick();
            Assert.IsFalse(c.IsShowing);
            Assert.IsTrue(c.Post(M3SoundCaptionsController.VoteOpenKey));
        }

        [Test]
        public void RepeatingAlarmEverySecond_ReappearsAfterDedupeWindow_InsteadOfStarving()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));                // t = 100, shown (_lastShown = 100, expires 102.5)
            _now += 1.0;
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));                // t = 101, dedup (must not refresh _lastShown)
            _now += 1.0;
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));                // t = 102, still active within 2.5s hold (dedup)
            _now += 0.6;
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerAlarmKey));               // t = 102.6, expired; inside 3s dedupe from 100
            Assert.IsFalse(c.IsShowing);
            _now += 0.4;                                                                    // t = 103 (>= 100 + 3.0)
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));                // must reappear!
            Assert.IsTrue(c.IsShowing);
            Assert.AreEqual(M3SoundCaptionsController.WorkerAlarmKey, c.CurrentKey);
            _now += 1.0;
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));                // t = 104, dedup
            _now += 1.6;
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerAlarmKey));               // t = 105.6, expired; inside 3s dedupe from 103
            _now += 0.4;
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));                // t = 106, reappears again!
            Assert.IsTrue(c.IsShowing);
        }

        [Test]
        public void SuppressedRepeatAfterClear_DoesNotExtendDedupeWindow()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));                // t = 100
            _now += 1.0;
            c.Clear();
            Assert.IsFalse(c.IsShowing);
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerAlarmKey));               // t = 101, suppressed
            _now += 1.5;
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerAlarmKey));               // t = 102.5, still suppressed; must not extend window
            _now += 0.6;                                                                    // t = 103.1 (>= 100 + 3.0)
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));
            Assert.IsTrue(c.IsShowing);
        }

        [Test]
        public void HighPrioritySignalsQueue_AlarmBeforeVotes_AndNormalDropsAfter500ms()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post(M3SoundCaptionsController.VoteOpenKey));                   // t = 100..102
            _now += 0.1;
            Assert.IsFalse(c.Post(M3SoundCaptionsController.VoteResultKey, voteOutcome: M3VoteOutcome.Passed)); // queued (rank 1, seq 0)
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerAlarmKey));               // queued (rank 0, beats vote.result)
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerNearKey, M3Direction8.E));// queued (normal, deadline 100.6)
            Assert.AreEqual(3, c.QueuedCount);

            _now += 2.0;                                                                    // t = 102.1: vote.open ended at 102.0; alarm runs 102..104.5
            c.Tick();
            Assert.IsTrue(c.IsShowing);
            Assert.AreEqual(M3SoundCaptionsController.WorkerAlarmKey, c.CurrentKey);

            _now += 2.0;                                                                    // t = 104.1: alarm hold is 2.5s (still active until 104.5)
            c.Tick();
            Assert.IsTrue(c.IsShowing);
            Assert.AreEqual(M3SoundCaptionsController.WorkerAlarmKey, c.CurrentKey);

            _now += 0.5;                                                                    // t = 104.6: alarm ended at 104.5; vote.result runs 104.5..107.0
            c.Tick();
            Assert.IsTrue(c.IsShowing);
            Assert.AreEqual(M3SoundCaptionsController.VoteResultKey, c.CurrentKey);
            Assert.AreEqual(M3VoteOutcome.Passed, c.CurrentVoteOutcome);
            Assert.AreEqual("vote-passed", c.CurrentIconKind);

            _now += 2.0;                                                                    // t = 106.6: vote.result hold is 2.5s (ends 107.0)
            c.Tick();
            Assert.IsTrue(c.IsShowing);
            _now += 0.5;                                                                    // t = 107.1: expired; stale worker.near was dropped
            c.Tick();
            Assert.IsFalse(c.IsShowing);
            Assert.AreEqual(0, c.QueuedCount);
        }

        [Test]
        public void DroppedNormalWaitingBehindHigh_DoesNotPoisonDedup()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));                // t = 100..102
            _now += 0.2;
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerNearKey, M3Direction8.W));// queued at 100.2, deadline 100.7
            _now += 0.6;                                                                    // t = 100.8: normal dropped
            c.Tick();
            Assert.AreEqual(0, c.QueuedCount);
            c.Clear();
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerNearKey, M3Direction8.W)); // must show immediately; not poisoned
            Assert.AreEqual(M3SoundCaptionsController.WorkerNearKey, c.CurrentKey);
        }

        [Test]
        public void VoteOpenAndVoteResult_PreemptWorkerNear()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerNearKey, M3Direction8.W));
            Assert.IsTrue(c.Post(M3SoundCaptionsController.VoteOpenKey));
            Assert.AreEqual(M3SoundCaptionsController.VoteOpenKey, c.CurrentKey);

            c.Clear();
            _now += M3SoundCaptionsController.DedupSeconds + 0.1;
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerNearKey, M3Direction8.E));
            Assert.IsTrue(c.Post(M3SoundCaptionsController.VoteResultKey, voteOutcome: M3VoteOutcome.Rejected));
            Assert.AreEqual(M3SoundCaptionsController.VoteResultKey, c.CurrentKey);
            Assert.AreEqual(M3VoteOutcome.Rejected, c.CurrentVoteOutcome);
            Assert.AreEqual("vote-rejected", c.CurrentIconKind);
        }

        [Test]
        public void VoteResultOutcomes_ShowDistinctIconsAndPreserveOutcomeThroughQueue()
        {
            var c = Make(out var loc);
            var text = c.Bar.Q<Label>("caption-text");

            Assert.IsTrue(c.Post(M3SoundCaptionsController.VoteResultKey, voteOutcome: M3VoteOutcome.Passed));
            Assert.AreEqual(M3VoteOutcome.Passed, c.CurrentVoteOutcome);
            Assert.AreEqual("vote-passed", c.CurrentIconKind);
            Assert.IsTrue(c.Icon.ClassListContains("m3-caption-icon-vote-passed"));
            Assert.IsFalse(c.Icon.ClassListContains("m3-caption-icon-vote-rejected"));
            Assert.AreEqual(loc.Get(M3SoundCaptionsController.VoteResultKey), text.text);

            // Same-key high with zero dedupe updates outcome and icon in place.
            Assert.IsTrue(c.Post(M3SoundCaptionsController.VoteResultKey, voteOutcome: M3VoteOutcome.Rejected));
            Assert.AreEqual(M3VoteOutcome.Rejected, c.CurrentVoteOutcome);
            Assert.AreEqual("vote-rejected", c.CurrentIconKind);
            Assert.IsTrue(c.Icon.ClassListContains("m3-caption-icon-vote-rejected"));
            Assert.IsFalse(c.Icon.ClassListContains("m3-caption-icon-vote-passed"));

            // Outcome must survive queueing behind worker.alarm.
            c.Clear();
            _now += 5.0;
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));
            Assert.IsFalse(c.Post(M3SoundCaptionsController.VoteResultKey, voteOutcome: M3VoteOutcome.Rejected));
            _now += 2.1;
            c.Tick();
            Assert.AreEqual(M3SoundCaptionsController.WorkerAlarmKey, c.CurrentKey);
            _now += 0.5;
            c.Tick();
            Assert.AreEqual(M3SoundCaptionsController.VoteResultKey, c.CurrentKey);
            Assert.AreEqual(M3VoteOutcome.Rejected, c.CurrentVoteOutcome);
            Assert.AreEqual("vote-rejected", c.CurrentIconKind);
            Assert.IsTrue(c.Icon.ClassListContains("m3-caption-icon-vote-rejected"));
        }

        [Test]
        public void VoteOpen_ZeroDedupe_AllowsImmediateRepeatAfterClear()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post(M3SoundCaptionsController.VoteOpenKey));
            Assert.AreEqual("vote-open", c.CurrentIconKind);
            c.Clear();
            Assert.IsTrue(c.Post(M3SoundCaptionsController.VoteOpenKey));
            Assert.IsTrue(c.IsShowing);
        }

        [Test]
        public void DisablingCaptions_ClearsActiveAndQueued_AndDoesNotShowAfterReenable()
        {
            var c = Make(out _);
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));
            Assert.IsFalse(c.Post(M3SoundCaptionsController.VoteOpenKey));
            Assert.AreEqual(1, c.QueuedCount);

            c.Enabled = false;
            Assert.IsFalse(c.IsShowing);
            Assert.AreEqual(0, c.QueuedCount);
            Assert.IsNull(c.CurrentKey);
            Assert.IsTrue(c.Bar.ClassListContains(M3ScreenController.HiddenClass));

            _now += 2.1;
            c.Tick();
            Assert.IsFalse(c.IsShowing);
            Assert.AreEqual(0, c.QueuedCount);
            Assert.IsNull(c.CurrentKey);

            _now += 0.5;
            c.Tick();
            Assert.IsFalse(c.IsShowing);
            Assert.AreEqual(0, c.QueuedCount);
            Assert.IsNull(c.CurrentKey);

            c.Enabled = true;
            c.Tick();
            Assert.IsFalse(c.IsShowing);
            Assert.AreEqual(0, c.QueuedCount);
            Assert.IsNull(c.CurrentKey);
        }

        [Test]
        public void WorkerAlarm_Holds2500ms_SoWorkerNearAt1700msExpiresBeforeBandFrees()
        {
            var c = Make(out _);
            _now = 0.0;
            Assert.IsTrue(c.Post(M3SoundCaptionsController.WorkerAlarmKey));
            Assert.AreEqual(M3SoundCaptionsController.WorkerAlarmKey, c.CurrentKey);

            _now = 1.7;
            Assert.IsFalse(c.Post(M3SoundCaptionsController.WorkerNearKey, M3Direction8.W));
            Assert.AreEqual(1, c.QueuedCount);

            _now = 2.0;
            c.Tick();
            Assert.IsTrue(c.IsShowing);
            Assert.AreEqual(M3SoundCaptionsController.WorkerAlarmKey, c.CurrentKey);

            _now = 2.2;
            c.Tick();
            Assert.IsTrue(c.IsShowing);
            Assert.AreEqual(M3SoundCaptionsController.WorkerAlarmKey, c.CurrentKey);

            _now = 2.5;
            c.Tick();
            Assert.IsFalse(c.IsShowing);
            Assert.IsNull(c.CurrentKey);
            Assert.AreEqual(0, c.QueuedCount);
        }
    }
}
