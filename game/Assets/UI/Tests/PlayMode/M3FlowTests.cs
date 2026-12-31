using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;
using UnityEngine.UIElements;

namespace Pig.UI.M3.Tests
{
    public class M3FlowTests
    {
        sealed class TickCounter : MonoBehaviour
        {
            public int Ticks; public float VoteTimer;
            void Update() { Ticks++; VoteTimer += Time.deltaTime; }
        }

        M3PanelHost _host;
        M3UiLocalization _loc;
        Fixture _fx;

        [SetUp] public void SetUp() { _host = new M3PanelHost(1920, 1080); _loc = M3UiLocalization.LoadFromRepository(); _fx = Fixture.Load(); }
        [TearDown] public void TearDown() { _host.Dispose(); Time.timeScale = 1f; }

        static void Send(VisualElement target, EventBase e) { e.target = target; target.SendEvent(e); e.Dispose(); }
        static VisualElement Focused(VisualElement root) => root.panel.focusController.focusedElement as VisualElement;
        static void Submit(VisualElement root) { var f = Focused(root); Send(f, NavigationSubmitEvent.GetPooled()); }
        static void Cancel(VisualElement root) { var f = Focused(root); Send(f, NavigationCancelEvent.GetPooled()); }
        static void Move(VisualElement root, NavigationMoveEvent.Direction d) { var f = Focused(root); Send(f, NavigationMoveEvent.GetPooled(d)); }

        void AssertVisibility(VisualElement tree, FixtureState s)
        {
            foreach (var n in s.visible) Assert.IsTrue(M3ScreenController.IsVisible(tree.Q(n)), "visible: " + n);
            foreach (var n in s.hidden) Assert.IsFalse(M3ScreenController.IsVisible(tree.Q(n)), "hidden: " + n);
        }

        IEnumerator Frames(int n = 2) { for (int i = 0; i < n; i++) yield return null; yield return new WaitForSecondsRealtime(0.1f); for (int i = 0; i < 2; i++) yield return null; }

        [UnityTest]
        public IEnumerator LocalPause_InitialFocusAndVisibilityMatchFixture()
        {
            var tree = _host.Show("local-pause.uxml");
            var c = new M3LocalPauseController(tree, _loc);
            _loc.Bind(tree);
            c.Open(true, M3LocalPauseController.SessionRole.Host);
            yield return Frames();
            var s = _fx.localPauseOverlay;
            Assert.AreEqual(s.initialFocus, c.FocusedName);
            AssertVisibility(tree, s);
        }

        [UnityTest]
        public IEnumerator LocalPause_LeaveConfirmation_FocusAndRoleNotices()
        {
            var s = _fx.localPauseOverlay;
            foreach (var role in new[] { M3LocalPauseController.SessionRole.Host, M3LocalPauseController.SessionRole.Guest })
            {
                var tree = _host.Show("local-pause.uxml");
                var c = new M3LocalPauseController(tree, _loc);
                c.Open(true, role);
                yield return Frames();
                // Navigate to "request-leave-session" with the keyboard and press submit.
                Move(tree, NavigationMoveEvent.Direction.Down);
                Move(tree, NavigationMoveEvent.Direction.Down);
                Assert.AreEqual("request-leave-session", c.FocusedName);
                Submit(tree);
                yield return Frames();
                Assert.IsTrue(c.IsConfirmingLeave);
                Assert.AreEqual(s.leaveConfirmation.initialFocus, c.FocusedName);
                string shown = role == M3LocalPauseController.SessionRole.Host ? s.leaveConfirmation.noticeByRole.host : s.leaveConfirmation.noticeByRole.guest;
                string other = role == M3LocalPauseController.SessionRole.Host ? s.leaveConfirmation.noticeByRole.guest : s.leaveConfirmation.noticeByRole.host;
                Assert.IsTrue(c.IsVisibleName(shown), shown);
                Assert.IsFalse(c.IsVisibleName(other), other);
                Assert.IsTrue(c.IsVisibleName("leave-session-confirmation"));
                Assert.IsFalse(c.IsVisibleName("pause-menu"));
                // Gamepad/keyboard cancel returns to the exact opener.
                Cancel(tree);
                yield return Frames();
                Assert.IsFalse(c.IsConfirmingLeave);
                Assert.AreEqual(s.leaveConfirmation.returnFocus, c.FocusedName);
                Assert.IsFalse(c.IsVisibleName("leave-session-confirmation"));
            }
        }

        [UnityTest]
        public IEnumerator LocalPause_NavigationIsCyclicAndSkipsHiddenButtons()
        {
            var tree = _host.Show("local-pause.uxml");
            var c = new M3LocalPauseController(tree, _loc);
            c.Open(true, M3LocalPauseController.SessionRole.Host);
            yield return Frames();
            Assert.AreEqual("resume-game", c.FocusedName);
            Move(tree, NavigationMoveEvent.Direction.Up);
            Assert.AreEqual("request-leave-session", c.FocusedName); // wraps
            Move(tree, NavigationMoveEvent.Direction.Down);
            Assert.AreEqual("resume-game", c.FocusedName);
            c.RequestLeave();
            yield return Frames();
            for (int i = 0; i < 4; i++)
            {
                Move(tree, NavigationMoveEvent.Direction.Next);
                Assert.That(c.FocusedName, Is.EqualTo("cancel-leave-session").Or.EqualTo("confirm-leave-session"));
            }
        }

        [UnityTest]
        public IEnumerator LocalPause_CancelClosesAndRaisesResume()
        {
            var tree = _host.Show("local-pause.uxml");
            var c = new M3LocalPauseController(tree, _loc);
            int resumed = 0;
            c.ResumeRequested += () => resumed++;
            c.Open(false, M3LocalPauseController.SessionRole.Host);
            yield return Frames();
            Assert.IsFalse(c.IsVisibleName("pause-online-notice"));
            Cancel(tree);
            Assert.IsFalse(c.IsOpen);
            Assert.AreEqual(1, resumed);
        }

        [UnityTest]
        public IEnumerator LocalPause_OnlinePauseDoesNotStopTimeOrTimers()
        {
            Time.timeScale = 1f;
            var counter = new GameObject("ticks").AddComponent<TickCounter>();
            var tree = _host.Show("local-pause.uxml");
            var c = new M3LocalPauseController(tree, _loc);
            c.Open(true, M3LocalPauseController.SessionRole.Guest);
            Assert.IsFalse(c.BlocksSimulation);
            Assert.IsFalse(c.CastsVote);
            Assert.IsTrue(_fx.localPauseOverlay.hostTickContinues && _fx.localPauseOverlay.voteTimersContinue && !_fx.localPauseOverlay.castsVote);
            int t0 = counter.Ticks; float v0 = counter.VoteTimer;
            yield return Frames(10);
            Assert.AreEqual(1f, Time.timeScale);
            Assert.GreaterOrEqual(counter.Ticks - t0, 9);
            Assert.Greater(counter.VoteTimer, v0);
            c.Close();
            Assert.AreEqual(1f, Time.timeScale);
            Object.Destroy(counter.gameObject);
        }

        [UnityTest]
        public IEnumerator Sibling_CardsAndEmptyStateMatchFixture()
        {
            var s = _fx.siblingAvailable;
            var tree = _host.Show("sibling-selection.uxml");
            var c = new M3SiblingSelectionController(tree, _loc);
            string chosen = null;
            c.SiblingChosen += id => chosen = id;
            var cards = new List<M3SiblingCard>();
            foreach (var f in s.siblings) cards.Add(new M3SiblingCard { id = f.id, nameKey = f.nameKey, weightKg = f.weightKg, locationKey = f.locationKey, traitKey = f.traitKey });
            c.Show(cards, s.secondsRemaining);
            yield return Frames();
            Assert.AreEqual(s.initialFocus, c.FocusedName);
            AssertVisibility(tree, s);
            Assert.AreEqual("Landrace", tree.Q<Label>("sibling-name").text);
            Assert.AreEqual("Weight: 42 kg", tree.Q<Label>("sibling-weight").text);
            Assert.AreEqual("Location: Feed yard", tree.Q<Label>("sibling-location").text);
            Assert.AreEqual("Trait: Quiet", tree.Q<Label>("sibling-trait").text);
            Assert.AreEqual("Auto-select in 14 s", tree.Q<Label>("sibling-countdown").text);
            Submit(tree);
            Assert.AreEqual("fixture-pig-01", chosen);

            var e = _fx.siblingPoolEmpty;
            c.Show(new List<M3SiblingCard>(), 0);
            yield return Frames();
            Assert.AreEqual(e.initialFocus, c.FocusedName);
            AssertVisibility(tree, e);
        }

        [UnityTest]
        public IEnumerator Captions_OnOff_Directions_Priority_And_Latency()
        {
            var tree = _host.Show("local-pause.uxml");
            double now = 10;
            var cap = new M3SoundCaptionsController(tree, _loc, () => now);
            yield return Frames();
            cap.Enabled = false;
            Assert.IsFalse(cap.Post("a11y.sub.sfx.worker.alarm", M3Direction8.N));
            Assert.IsFalse(M3ScreenController.IsVisible(cap.Bar));
            cap.Enabled = true;
            var sw = Stopwatch.StartNew();
            Assert.IsTrue(cap.Post("a11y.sub.sfx.worker.alarm", M3Direction8.SW));
            sw.Stop();
            yield return Frames();
            Assert.LessOrEqual(sw.Elapsed.TotalMilliseconds, M3SoundCaptionsController.MaxShowLatencyMs);
            Assert.LessOrEqual(cap.LastShowLatencyMs, M3SoundCaptionsController.MaxShowLatencyMs);
            Assert.AreEqual(M3Direction4.W, cap.CurrentDirection);
            Assert.AreEqual("[Alarm! Someone spotted you]", tree.Q<Label>("caption-text").text);
            Assert.IsTrue(M3ScreenController.IsVisible(cap.Bar));
            Assert.IsFalse(cap.Post(M3SoundCaptionsController.VoteOpenKey)); // high queues behind active alarm (not lost)
            now += 2.1; cap.Tick();
            Assert.IsTrue(M3ScreenController.IsVisible(cap.Bar));
            Assert.AreEqual(M3SoundCaptionsController.WorkerAlarmKey, cap.CurrentKey); // alarm hold is 2.5s (ZR-20.7)
            now += 0.5; cap.Tick();
            Assert.IsTrue(M3ScreenController.IsVisible(cap.Bar));
            Assert.AreEqual(M3SoundCaptionsController.VoteOpenKey, cap.CurrentKey);
            Assert.AreEqual("[Vote started]", tree.Q<Label>("caption-text").text);
            now += 2.1; cap.Tick();
            Assert.IsFalse(M3ScreenController.IsVisible(cap.Bar));
        }
    }
}
