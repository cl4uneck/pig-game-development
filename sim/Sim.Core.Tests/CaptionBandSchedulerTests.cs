using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class CaptionBandSchedulerTests
{
    private static List<(int T, CaptionBandEventKind K, CaptionClass C)> Shape(CaptionBandScheduler s)
        => s.Log.Select(e => (e.TimeMs, e.Kind, e.Class)).ToList();

    private static void AssertShown(CaptionBandScheduler s, params (int T, CaptionClass C)[] expected)
    {
        var shown = s.Log.Where(e => e.Kind == CaptionBandEventKind.Shown).Select(e => (e.TimeMs, e.Class)).ToList();
        Assert.Equal(expected.ToList(), shown);
    }

    [Fact]
    public void ScenarioA_Alarm_RepeatInWindowIgnored_NewShowAfterWindow()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.Alarm, 0);
        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.Alarm, 1000).Kind);
        Assert.True(s.Frame(2499).Visible);
        Assert.False(s.Frame(2500).Visible); // timer was not restarted by the repeat
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.Alarm, 3100).Kind);
        Assert.True(s.Frame(5599).Visible);
        Assert.False(s.Frame(5600).Visible);
        AssertShown(s, (0, CaptionClass.Alarm), (3100, CaptionClass.Alarm));
    }

    [Fact]
    public void ScenarioB_WorkerNear_Hold2000_Fade150_RepeatInWindowIgnored()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.WorkerNear, 0);
        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.WorkerNear, 1000).Kind);
        var holding = s.Frame(1999);
        Assert.True(holding.Visible);
        Assert.False(holding.Fading);
        var fading = s.Frame(2100);
        Assert.True(fading.Visible);
        Assert.True(fading.Fading);
        Assert.False(s.Frame(2150).Visible);
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.WorkerNear, 3100).Kind);
        Assert.True(s.Frame(5099).Visible);
        AssertShown(s, (0, CaptionClass.WorkerNear), (3100, CaptionClass.WorkerNear));
    }

    [Fact]
    public void ScenarioC_Votes_OneCaptionPerOpen_ResultHold2500()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.VoteOpen, 0);
        Assert.True(s.Frame(1999).Visible);
        Assert.False(s.Frame(2000).Visible);
        s.Submit(CaptionClass.VoteResult, 2100);
        Assert.True(s.Frame(4599).Visible);
        Assert.False(s.Frame(4600).Visible);
        s.Submit(CaptionClass.VoteOpen, 5000);
        AssertShown(s, (0, CaptionClass.VoteOpen), (2100, CaptionClass.VoteResult), (5000, CaptionClass.VoteOpen));
    }

    [Fact]
    public void ScenarioD_AlarmPreemptsNormal_StaleWorkerNeverShown_VoteWaitsForAlarm()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.WorkerNear, 0);
        s.Submit(CaptionClass.Alarm, 500);
        Assert.Contains(s.Log, e => e.Kind == CaptionBandEventKind.Preempted && e.TimeMs == 500 && e.Class == CaptionClass.WorkerNear);
        Assert.Equal(CaptionClass.Alarm, s.Frame(501).Class);

        // worker_near while the alarm holds the band: never displaces it, never shown stale.
        s.Submit(CaptionClass.WorkerNear, 1000);
        Assert.Equal(CaptionClass.Alarm, s.Frame(1000).Class);

        Assert.Equal(CaptionBandEventKind.Queued, s.Submit(CaptionClass.VoteOpen, 1500).Kind);
        Assert.Equal(CaptionBandEventKind.Deduplicated, s.Submit(CaptionClass.Alarm, 2000).Kind);
        Assert.Equal(CaptionClass.Alarm, s.Frame(2999).Class); // repeat did not restart the alarm
        var vote = s.Frame(3000);
        Assert.Equal(CaptionClass.VoteOpen, vote.Class);
        Assert.Equal(3000, vote.StartedAtMs);
        AssertShown(s, (0, CaptionClass.WorkerNear), (500, CaptionClass.Alarm), (3000, CaptionClass.VoteOpen));
        Assert.False(s.Frame(5000).Visible);
    }

    [Fact]
    public void Normal_WaitingOnHigh_IsDiscardedAfter500_NotShownLater()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.Alarm, 0);
        Assert.Equal(CaptionBandEventKind.Queued, s.Submit(CaptionClass.WorkerNear, 1000).Kind);
        Assert.True(s.Frame(1499).Visible);
        Assert.Equal(CaptionClass.Alarm, s.Frame(1600).Class);
        Assert.Contains(s.Log, e => e.Kind == CaptionBandEventKind.Dropped && e.TimeMs == 1500 && e.Class == CaptionClass.WorkerNear);
        Assert.False(s.Frame(2500).Visible); // no stale worker_near after the alarm ends
        AssertShown(s, (0, CaptionClass.Alarm));
    }

    [Fact]
    public void Normal_WaitingOnHigh_ShowsIfBandFreesWithin500()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.VoteOpen, 0);
        s.Submit(CaptionClass.WorkerNear, 1600);
        var f = s.Frame(2000);
        Assert.Equal(CaptionClass.WorkerNear, f.Class);
        Assert.Equal(2000, f.StartedAtMs);
    }

    [Fact]
    public void High_DoesNotPreemptHigh_AlarmGoesFirstAmongWaiting()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.VoteResult, 0);
        s.Submit(CaptionClass.VoteOpen, 100);
        s.Submit(CaptionClass.Alarm, 200);
        Assert.Equal(CaptionClass.VoteResult, s.Frame(2499).Class);
        Assert.Equal(CaptionClass.Alarm, s.Frame(2500).Class);
        Assert.Equal(CaptionClass.VoteOpen, s.Frame(5000).Class);
        AssertShown(s, (0, CaptionClass.VoteResult), (2500, CaptionClass.Alarm), (5000, CaptionClass.VoteOpen));
    }

    [Fact]
    public void SameClassHigh_WithoutWindow_RestartsTimer_NoSecondCaption()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.VoteOpen, 0);
        Assert.Equal(CaptionBandEventKind.Restarted, s.Submit(CaptionClass.VoteOpen, 1000).Kind);
        Assert.True(s.Frame(2999).Visible);
        Assert.False(s.Frame(3000).Visible);
        AssertShown(s, (0, CaptionClass.VoteOpen));
    }

    [Fact]
    public void TimeGoingBackwards_Throws()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.Alarm, 100);
        Assert.Throws<System.ArgumentException>(() => s.Submit(CaptionClass.Alarm, 99));
    }

    private static ulong RunExample()
    {
        var s = new CaptionBandScheduler();
        s.Submit(CaptionClass.WorkerNear, 0);
        s.Submit(CaptionClass.Alarm, 500);
        s.Submit(CaptionClass.WorkerNear, 1000);
        s.Submit(CaptionClass.VoteOpen, 1500);
        s.Submit(CaptionClass.Alarm, 2000);
        s.Frame(6000);
        return s.Digest();
    }

    [Fact]
    public void SameInputs_GiveSameLogAndDigest()
    {
        Assert.Equal(RunExample(), RunExample());
    }

    [Fact]
    public void Digest_WithNegativeTimeMs_IsInvariantAcrossCultures()
    {
        static ulong RunInCulture(string cultureName)
        {
            var previous = CultureInfo.CurrentCulture;
            try
            {
                CultureInfo.CurrentCulture = CultureInfo.GetCultureInfo(cultureName);
                var s = new CaptionBandScheduler();
                s.Submit(CaptionClass.WorkerNear, -5000);
                s.Submit(CaptionClass.Alarm, -4500);
                s.Submit(CaptionClass.VoteOpen, -1000);
                s.Frame(-1);
                return s.Digest();
            }
            finally
            {
                CultureInfo.CurrentCulture = previous;
            }
        }

        ulong enUs = RunInCulture("en-US");
        Assert.Equal(enUs, RunInCulture("sv-SE"));
        Assert.Equal(enUs, RunInCulture("fa-IR"));
        Assert.Equal(enUs, RunInCulture("ar-SA"));
    }

    [Fact]
    public void HoldAndDeadline_NearIntMaxValue_DoNotOverflowOrExpireEarly()
    {
        var s = new CaptionBandScheduler();
        int start = int.MaxValue - 100;
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.VoteOpen, start).Kind);
        Assert.Equal(CaptionBandEventKind.Queued, s.Submit(CaptionClass.WorkerNear, start + 10).Kind);
        Assert.Equal(CaptionBandEventKind.Restarted, s.Submit(CaptionClass.VoteOpen, start + 50).Kind);

        var frame = s.Frame(int.MaxValue);
        Assert.True(frame.Visible);
        Assert.Equal(CaptionClass.VoteOpen, frame.Class);
        Assert.False(frame.Fading);
        Assert.Equal(int.MaxValue, frame.HoldEndMs);
        Assert.DoesNotContain(s.Log, e => e.Kind == CaptionBandEventKind.Expired);
        Assert.DoesNotContain(s.Log, e => e.Kind == CaptionBandEventKind.Dropped);
    }

    [Fact]
    public void DedupeWindow_FromNegativeToPositiveTimeMs_DoesNotOverflow()
    {
        var s = new CaptionBandScheduler();
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.Alarm, -1000).Kind);
        Assert.Equal(CaptionBandEventKind.Shown, s.Submit(CaptionClass.Alarm, int.MaxValue - 100).Kind);
    }
}
