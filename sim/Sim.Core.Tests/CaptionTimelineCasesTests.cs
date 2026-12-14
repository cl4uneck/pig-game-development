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

    [Fact(Skip = OpenBoundary + "event exactly at 3000 ms")]
    public void B_Open_EventExactlyAt3000() { }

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

    [Fact(Skip = OpenBoundary + "text of the rejected vote result is not defined by the source")]
    public void C_Open_VoteResultRejectedText() { }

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

    [Fact(Skip = OpenBoundary + "simultaneous events in one frame and normal exactly at the 500 ms wait deadline")]
    public void D_Open_SimultaneousAndDeadlineBoundary() { }

    [Fact(Skip = OpenBoundary + "queued vote_open vs the 100 ms first-frame limit; dedupe count for queued events")]
    public void D_Open_QueuedVoteFirstFrameLimit() { }
}
