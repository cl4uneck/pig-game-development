using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Scales A-D of the muted-caption protocol (pig-game-base testing/m3-muted-caption-timeline.md,
/// "Шкалы событий и кадров") as xUnit over CaptionBandScheduler and AudioCaptionBridge keys.
/// Video frames and clocks are not Sim.Core level. Open boundaries of the protocol are skipped with a reason.
/// </summary>
public class CaptionTimelineCasesTests
{
    private const string OpenBoundary = "Open protocol boundary (not a criterion): ";

    private static SubtitleCueEvent Cue(long tick, string key)
        => new SubtitleCueEvent(tick, 1, "cue", key, AudioBus.Sfx, true);

    // 30 Hz: tick * 1000 / 30 floor. Ticks used here are multiples of 3 for exact ms: 30 -> 1000, 93 -> 3100.
    private static CaptionBandEvent? Send(CaptionBandScheduler s, long tick, string key)
        => AudioCaptionBridge.Submit(s, Cue(tick, key));

    private static List<(int T, CaptionClass C)> Shown(CaptionBandScheduler s)
        => s.Log.Where(e => e.Kind == CaptionBandEventKind.Shown).Select(e => (e.TimeMs, e.Class)).ToList();

    private static int Count(CaptionBandScheduler s, CaptionBandEventKind kind, CaptionClass c)
        => s.Log.Count(e => e.Kind == kind && e.Class == c);

    // ---- A: alarm ----

    [Fact]
    public void A_Alarm_RepeatAt1000_NoSecondLine_NoTimerRestart()
    {
        var s = new CaptionBandScheduler();
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.Alarm, 0).Kind);
        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.Alarm, 1000).Kind);

        Assert.Equal(2500, s.Frame(1001).HoldEndMs);
        Assert.True(s.Frame(2499).Visible);
        Assert.False(s.Frame(2500).Visible);
        Assert.Equal(0, Count(s, CaptionBandEventKind.Restarted, CaptionClass.Alarm));
        Assert.Equal(new[] { (0, CaptionClass.Alarm) }, Shown(s));
    }

    [Fact]
    public void A_Alarm_At3100_NewShow_Hold2500()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.Alarm, 0);
        s.Submit(CaptionClass.Alarm, 1000);
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.Alarm, 3100).Kind);

        var f = s.Frame(3100);
        Assert.True(f.Visible);
        Assert.Equal(3100, f.StartedAtMs);
        Assert.Equal(5600, f.HoldEndMs);
        Assert.True(s.Frame(5599).Visible);
        Assert.False(s.Frame(5600).Visible);
        Assert.Equal(new[] { (0, CaptionClass.Alarm), (3100, CaptionClass.Alarm) }, Shown(s));
    }

    [Fact]
    public void A_Alarm_ViaBridgeKeys_SameTimeline()
    {
        var s = new CaptionBandScheduler();
        Assert.Equal(CaptionBandEventKind.Shown, Send(s, 0, AudioCaptionBridge.KeyWorkerAlarm)!.Value.Kind);
        Assert.Equal(CaptionBandEventKind.Deduplicated, Send(s, 30, AudioCaptionBridge.KeyWorkerAlarm)!.Value.Kind);
        Assert.Equal(CaptionBandEventKind.Shown, Send(s, 93, AudioCaptionBridge.KeyWorkerAlarm)!.Value.Kind);
        Assert.Equal(new[] { (0, CaptionClass.Alarm), (3100, CaptionClass.Alarm) }, Shown(s));
    }

    // ---- B: worker_near ----

    [Fact]
    public void B_WorkerNear_RepeatAt1000_NoSecondLine_NoExtension()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.WorkerNear, 0);
        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.WorkerNear, 1000).Kind);

        Assert.Equal(2000, s.Frame(1001).HoldEndMs);
        Assert.False(s.Frame(1999).Fading);
        Assert.True(s.Frame(1999).Visible);
        // The 150 ms exit follows the hold and is visual only.
        Assert.True(s.Frame(2000).Fading);
        Assert.False(s.Frame(2150).Visible);
        Assert.Equal(0, Count(s, CaptionBandEventKind.Restarted, CaptionClass.WorkerNear));
        Assert.Equal(new[] { (0, CaptionClass.WorkerNear) }, Shown(s));
    }

    [Fact]
    public void B_WorkerNear_At3100_NewShow_Hold2000()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.WorkerNear, 0);
        s.Submit(CaptionClass.WorkerNear, 1000);
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.WorkerNear, 3100).Kind);

        var f = s.Frame(3100);
        Assert.Equal(3100, f.StartedAtMs);
        Assert.Equal(5100, f.HoldEndMs);
        Assert.True(s.Frame(5099).Visible);
        Assert.False(s.Frame(5099).Fading);
        Assert.True(s.Frame(5100).Fading);
        Assert.Equal(new[] { (0, CaptionClass.WorkerNear), (3100, CaptionClass.WorkerNear) }, Shown(s));
    }

    [Fact]
    public void B_WorkerNear_ViaBridgeKeys_SameTimeline()
    {
        var s = new CaptionBandScheduler();
        Send(s, 0, AudioCaptionBridge.KeyWorkerNear);
        Assert.Equal(CaptionBandEventKind.Deduplicated, Send(s, 30, AudioCaptionBridge.KeyWorkerNear)!.Value.Kind);
        Assert.Equal(CaptionBandEventKind.Shown, Send(s, 93, AudioCaptionBridge.KeyWorkerNear)!.Value.Kind);
        Assert.Equal(new[] { (0, CaptionClass.WorkerNear), (3100, CaptionClass.WorkerNear) }, Shown(s));
    }

    [Fact]
    public void B_Open_EventExactlyAt3000()
    {
        // Proposal (dev#1115): the window [0, 3000) is not shifted by a repeat; an event exactly at
        // 3000 ms starts a new show with a full hold and fade.
        var s = new CaptionBandScheduler();
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.WorkerNear, 0).Kind);
        Assert.Equal(2000, s.Frame(1999).HoldEndMs); // hold [0, 2000), the repeat has not happened yet
        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.WorkerNear, 2999).Kind);

        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.WorkerNear, 3000).Kind);
        var f = s.Frame(3000);
        Assert.Equal(3000, f.StartedAtMs);
        Assert.Equal(5000, f.HoldEndMs);
        Assert.True(s.Frame(4999).Visible);
        Assert.False(s.Frame(4999).Fading);
        Assert.True(s.Frame(5099).Fading);
        Assert.False(s.Frame(5250).Visible);
        Assert.Equal(new[] { (0, CaptionClass.WorkerNear), (3000, CaptionClass.WorkerNear) }, Shown(s));
    }

    // ---- C: votes ----

    [Fact]
    public void C_VoteOpen_Then_VoteResult_AreSeparateShows()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.VoteOpen, 0);
        Assert.Equal(2000, s.Frame(1).HoldEndMs);
        Assert.False(s.Frame(2000).Visible);

        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.VoteResult, 2100).Kind);
        Assert.Equal(CaptionClass.VoteResult, s.Frame(2100).Class);
        Assert.Equal(4600, s.Frame(2100).HoldEndMs);
        Assert.True(s.Frame(4599).Visible);
        Assert.False(s.Frame(4600).Visible);
        Assert.Equal(new[] { (0, CaptionClass.VoteOpen), (2100, CaptionClass.VoteResult) }, Shown(s));
    }

    [Fact]
    public void C_VoteOpen_AfterReset_IsNewShow_NotMerged()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.VoteOpen, 0);
        s.Submit(CaptionClass.VoteResult, 2100);
        Assert.False(s.Frame(4600).Visible);

        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.VoteOpen, 5000).Kind);
        Assert.Equal(0, Count(s, CaptionBandEventKind.Deduplicated, CaptionClass.VoteOpen));
        Assert.Equal(2, Count(s, CaptionBandEventKind.Shown, CaptionClass.VoteOpen));
        Assert.Equal(7000, s.Frame(5000).HoldEndMs);
    }

    [Fact]
    public void C_Votes_ViaBridgeKeys_OneShowPerOpen()
    {
        var s = new CaptionBandScheduler();
        Send(s, 0, AudioCaptionBridge.KeyVoteOpen);
        Send(s, 63, AudioCaptionBridge.KeyVoteResult);   // 2100 ms
        Send(s, 150, AudioCaptionBridge.KeyVoteOpen);    // 5000 ms
        Assert.Equal(
            new[] { (0, CaptionClass.VoteOpen), (2100, CaptionClass.VoteResult), (5000, CaptionClass.VoteOpen) },
            Shown(s));
    }

    [Fact]
    public void C_Open_VoteResultRejectedText()
    {
        // The source defines no caption text for a rejected vote (recorded separately as an open
        // case, no reference is invented here). At the decision level an accepted and a rejected
        // result are the same signal: identical timeline, and Sim.Core stays text-free.
        var accepted = new CaptionBandScheduler();
        var rejected = new CaptionBandScheduler();
        accepted.Submit(CaptionClass.VoteOpen, 0);
        rejected.Submit(CaptionClass.VoteOpen, 0);
        accepted.Submit(CaptionClass.VoteResult, 2100);
        rejected.Submit(CaptionClass.VoteResult, 2100);

        Assert.Equal(accepted.Digest(), rejected.Digest());
        Assert.Equal(CaptionClass.VoteResult, rejected.Frame(2100).Class);
        Assert.Equal(4600, rejected.Frame(2100).HoldEndMs);
        Assert.True(rejected.Frame(4599).Visible);
        Assert.False(rejected.Frame(4600).Visible);

        // Window 0: a later result is a separate caption, not a merge with the previous one.
        Assert.Equal(CaptionBandEventKind.Shown, rejected.Submit(CaptionClass.VoteResult, 5000).Kind);
        Assert.Equal(0, Count(rejected, CaptionBandEventKind.Deduplicated, CaptionClass.VoteResult));
        Assert.Equal(new[] { (0, CaptionClass.VoteOpen), (2100, CaptionClass.VoteResult), (5000, CaptionClass.VoteResult) }, Shown(rejected));
    }

    // ---- D: priority, preemption, waiting ----

    [Fact]
    public void D_Alarm500_PreemptsWorkerNear_OneAlarmLine2500()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.WorkerNear, 0);
        Assert.Equal(CaptionClass.WorkerNear, s.Frame(499).Class);
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.Alarm, 500).Kind);

        Assert.Contains(s.Log, e => e.Kind == CaptionBandEventKind.Preempted && e.TimeMs == 500 && e.Class == CaptionClass.WorkerNear);
        var f = s.Frame(500);
        Assert.Equal(CaptionClass.Alarm, f.Class);
        Assert.Equal(3000, f.HoldEndMs);
        Assert.Equal(new[] { (0, CaptionClass.WorkerNear), (500, CaptionClass.Alarm) }, Shown(s));
    }

    [Fact]
    public void D_WorkerNear_At1000_InsideDedupeWindow_NeverShownStale()
    {
        // Literal D 1000: worker_near was accepted at 0, so the 3000 ms window suppresses it; the alarm stays.
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.WorkerNear, 0);
        s.Submit(CaptionClass.Alarm, 500);
        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.WorkerNear, 1000).Kind);
        Assert.Equal(CaptionClass.Alarm, s.Frame(1000).Class);
        Assert.Equal(CaptionClass.Alarm, s.Frame(2999).Class);
        Assert.False(s.Frame(3000).Visible);
        Assert.DoesNotContain(Shown(s), x => x.T > 500 && x.C == CaptionClass.WorkerNear);
    }

    [Fact]
    public void D_WorkerNear_WaitsAtMost500_ThenDropped_NoStaleShowAfterAlarm()
    {
        // worker_near outside the dedupe window while the band is held by high: waits, then is dropped.
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.Alarm, 0);
        Assert.Equal(CaptionBandEventKind.Queued, s.Submit(CaptionClass.WorkerNear, 1000).Kind);
        Assert.Equal(CaptionClass.Alarm, s.Frame(1499).Class);
        Assert.DoesNotContain(s.Log, e => e.Kind == CaptionBandEventKind.Dropped);

        Assert.Equal(CaptionClass.Alarm, s.Frame(1500).Class);
        var dropped = s.Log.Single(e => e.Kind == CaptionBandEventKind.Dropped);
        Assert.Equal(1500, dropped.TimeMs);
        Assert.Equal(CaptionClass.WorkerNear, dropped.Class);

        // After the alarm ends the band is empty: the dropped worker does not come back.
        Assert.False(s.Frame(2500).Visible);
        Assert.False(s.Frame(4000).Visible);
        Assert.Equal(new[] { (0, CaptionClass.Alarm) }, Shown(s));
    }

    [Fact]
    public void D_VoteOpen1500_DuringAlarm_Waits_ShownAtAlarmEnd_RepeatAlarm2000_NoDelay()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.WorkerNear, 0);
        s.Submit(CaptionClass.Alarm, 500);
        s.Submit(CaptionClass.WorkerNear, 1000);
        Assert.Equal(CaptionBandEventKind.Queued, s.Submit(CaptionClass.VoteOpen, 1500).Kind);
        Assert.Equal(CaptionClass.Alarm, s.Frame(1501).Class); // vote does not displace the alarm

        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.Alarm, 2000).Kind);
        Assert.Equal(CaptionClass.Alarm, s.Frame(2999).Class);
        Assert.Equal(3000, s.Frame(2999).HoldEndMs); // repeat did not postpone the end

        var f = s.Frame(3000);
        Assert.Equal(CaptionClass.VoteOpen, f.Class);
        Assert.Equal(3000, f.StartedAtMs);
        Assert.Equal(5000, f.HoldEndMs);
        Assert.Equal(
            new[] { (0, CaptionClass.WorkerNear), (500, CaptionClass.Alarm), (3000, CaptionClass.VoteOpen) },
            Shown(s));
    }

    [Fact]
    public void D_AmongWaitingHigh_AlarmGoesFirst_EvenIfVoteOpenQueuedEarlier()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.VoteResult, 0);                                   // other high holds the band
        Assert.Equal(CaptionBandEventKind.Queued, s.Submit(CaptionClass.VoteOpen, 100).Kind);
        Assert.Equal(CaptionBandEventKind.Queued, s.Submit(CaptionClass.Alarm, 200).Kind);

        Assert.Equal(CaptionClass.VoteResult, s.Frame(2499).Class);
        var f = s.Frame(2500);
        Assert.Equal(CaptionClass.Alarm, f.Class);
        Assert.Equal(5000, f.HoldEndMs);
        Assert.Equal(CaptionClass.VoteOpen, s.Frame(5000).Class);
        Assert.Equal(
            new[] { (0, CaptionClass.VoteResult), (2500, CaptionClass.Alarm), (5000, CaptionClass.VoteOpen) },
            Shown(s));
    }

    [Fact]
    public void D_Timeline_ViaBridgeKeys_SameOutcome()
    {
        var s = new CaptionBandScheduler();
        Send(s, 0, AudioCaptionBridge.KeyWorkerNear);
        Send(s, 15, AudioCaptionBridge.KeyWorkerAlarm);   // 500 ms
        Send(s, 30, AudioCaptionBridge.KeyWorkerNear);    // 1000 ms, inside dedupe window
        Send(s, 45, AudioCaptionBridge.KeyVoteOpen);      // 1500 ms
        Send(s, 60, AudioCaptionBridge.KeyWorkerAlarm);   // 2000 ms, deduplicated
        Assert.Equal(CaptionClass.Alarm, s.Frame(2999).Class);
        Assert.Equal(CaptionClass.VoteOpen, s.Frame(3000).Class);
        Assert.Equal(
            new[] { (0, CaptionClass.WorkerNear), (500, CaptionClass.Alarm), (3000, CaptionClass.VoteOpen) },
            Shown(s));
    }

    [Fact]
    public void D_Open_SimultaneousAndDeadlineBoundary()
    {
        // Proposal (dev#1115): on one timestamp the finished show ends first, then all arrivals are
        // collected and deduplicated, then one signal is chosen: alarm, other high by arrival, then
        // a current normal — so the vote never gets a spare frame before the alarm.
        var forward = new CaptionBandScheduler();
        var forwardEvents = forward.SubmitBatch(0, CaptionClass.VoteOpen, CaptionClass.Alarm);
        Assert.Equal(CaptionBandEventKind.Queued, forwardEvents[0].Kind);
        Assert.Equal(CaptionBandEventKind.Shown, forwardEvents[1].Kind);

        var reverse = new CaptionBandScheduler();
        var reverseEvents = reverse.SubmitBatch(0, CaptionClass.Alarm, CaptionClass.VoteOpen);
        Assert.Equal(CaptionBandEventKind.Shown, reverseEvents[0].Kind);
        Assert.Equal(CaptionBandEventKind.Queued, reverseEvents[1].Kind);

        // Both orders: alarm [0, 2500), vote_open [2500, 4500); no intermediate vote show at 0.
        foreach (var s in new[] { forward, reverse })
        {
            var f = s.Frame(0);
            Assert.Equal(CaptionClass.Alarm, f.Class);
            Assert.Equal(0, f.StartedAtMs);
            Assert.Equal(2500, f.HoldEndMs);
            Assert.Equal(CaptionClass.VoteOpen, s.Frame(2500).Class);
            Assert.Equal(4500, s.Frame(2500).HoldEndMs);
            Assert.Equal(new[] { (0, CaptionClass.Alarm), (2500, CaptionClass.VoteOpen) }, Shown(s));
        }

        // Normal exactly at the 500 ms deadline while the band frees: the last try succeeds.
        var frees = new CaptionBandScheduler();
        frees.Submit(CaptionClass.Alarm, 0);
        Assert.Equal(CaptionBandEventKind.Queued, frees.Submit(CaptionClass.WorkerNear, 2000).Kind);
        var f2 = frees.Frame(2500);
        Assert.Equal(CaptionClass.WorkerNear, f2.Class);
        Assert.Equal(2500, f2.StartedAtMs);
        Assert.Equal(4500, f2.HoldEndMs);
        Assert.True(frees.Frame(4500).Fading);
        Assert.Equal(new[] { (0, CaptionClass.Alarm), (2500, CaptionClass.WorkerNear) }, Shown(frees));
        Assert.DoesNotContain(frees.Log, e => e.Kind == CaptionBandEventKind.Dropped);

        // High arriving in the same frame: the normal's last try fails and it is dropped at once,
        // without returning after the high ends.
        var busy = new CaptionBandScheduler();
        busy.Submit(CaptionClass.Alarm, 0);
        Assert.Equal(CaptionBandEventKind.Queued, busy.Submit(CaptionClass.WorkerNear, 2000).Kind);
        var batch = busy.SubmitBatch(2500, CaptionClass.VoteOpen);
        Assert.Equal(CaptionBandEventKind.Shown, batch[0].Kind);
        var dropped = busy.Log.Single(e => e.Kind == CaptionBandEventKind.Dropped);
        Assert.Equal(2500, dropped.TimeMs);
        Assert.Equal(CaptionClass.WorkerNear, dropped.Class);
        Assert.Equal(CaptionClass.VoteOpen, busy.Frame(2500).Class);
        Assert.Equal(4500, busy.Frame(2500).HoldEndMs);
        busy.Frame(4600);
        busy.Frame(6000);
        Assert.DoesNotContain(Shown(busy), x => x.C == CaptionClass.WorkerNear);
        Assert.Equal(new[] { (0, CaptionClass.Alarm), (2500, CaptionClass.VoteOpen) }, Shown(busy));
    }

    [Fact]
    public void D_Open_QueuedVoteFirstFrameLimit()
    {
        // Proposal (dev#1115): the dedupe window of a waiting high counts from enqueueing, not from
        // the show; the expected >100 ms first-frame excess of a queued high is recorded as a
        // latency metric instead of being read as a pass.
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.VoteResult, 0);                                                 // [0, 2500)
        Assert.Equal(CaptionBandEventKind.Queued, s.Submit(CaptionClass.Alarm, 200).Kind);

        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.Alarm, 1000).Kind); // 800 < 3000 from enqueue

        Assert.Equal(CaptionClass.VoteResult, s.Frame(2499).Class);
        var f = s.Frame(2500);
        Assert.Equal(CaptionClass.Alarm, f.Class);
        Assert.Equal(2500, f.StartedAtMs);
        Assert.Equal(5000, f.HoldEndMs);

        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.Alarm, 3199).Kind); // 2999 < 3000
        Assert.Equal(5000, s.Frame(3199).HoldEndMs);                              // no extension inside the window
        Assert.Equal(CaptionBandEventKind.Restarted, s.Submit(CaptionClass.Alarm, 3200).Kind);    // exactly 3000 from enqueue
        Assert.Equal(5700, s.Frame(3200).HoldEndMs);   // counting from the show start it would have vanished at 5000

        // Latency metric: the queued alarm waited 2300 ms from event to first frame, over the
        // 100 ms limit; the gap from the band freeing to the frame is recorded separately as 0.
        var latency = Assert.Single(s.Latencies);
        Assert.Equal(CaptionClass.Alarm, latency.Class);
        Assert.Equal(200, latency.EventMs);
        Assert.Equal(2500, latency.ShownMs);
        Assert.Equal(2300, latency.WaitMs);
        Assert.Equal(0, latency.PostFreeMs);
        Assert.True(latency.WaitMs > 100);
    }
}
