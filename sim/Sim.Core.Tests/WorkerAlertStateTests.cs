using System;
using System.Numerics;
using Xunit;

namespace Sim.Core.Tests;

public class WorkerAlertStateTests
{
    private static readonly Vector3 Sound = new(3, 0, 7);
    private static readonly Vector3 FirstSight = new(8, 0, 12);
    private static readonly Vector3 LastSight = new(9, 0, 13);

    [Fact]
    public void Fsm01And02_OnlyLocalSoundLeavesPatrolAndSetsTarget()
    {
        var worker = new WorkerAlertState(suspicionTicks: 2, alertTicks: 3);
        var stageNoise = new StageNoiseCounter(20m);
        stageNoise.AddNoise(25m);

        worker.Advance();
        AssertState(worker, WorkerAlertPhase.Patrol, null, 0);

        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound));
        AssertState(worker, WorkerAlertPhase.Suspicion, Sound, 2);
    }

    [Fact]
    public void Fsm03And04_ConfirmedContactRaisesAlertAndTracksLatestVisiblePoint()
    {
        var worker = new WorkerAlertState(suspicionTicks: 2, alertTicks: 3);
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Seen, FirstSight));
        AssertState(worker, WorkerAlertPhase.Suspicion, FirstSight, 2);

        worker.Advance(new WorkerStimulus(WorkerStimulusKind.ConfirmedSight, FirstSight));
        AssertState(worker, WorkerAlertPhase.Alert, FirstSight, 3);

        worker.Advance(new WorkerStimulus(WorkerStimulusKind.ConfirmedSight, LastSight));
        AssertState(worker, WorkerAlertPhase.Alert, LastSight, 3);

        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound));
        AssertState(worker, WorkerAlertPhase.Alert, LastSight, 2);

        worker.Advance();
        AssertState(worker, WorkerAlertPhase.Alert, LastSight, 1);
        worker.Advance(reachedPatrolRoute: true);
        AssertState(worker, WorkerAlertPhase.Reset, null, 0);
        worker.Advance();
        AssertState(worker, WorkerAlertPhase.Reset, null, 0);
        worker.Advance(reachedPatrolRoute: true);
        AssertState(worker, WorkerAlertPhase.Patrol, null, 0);
    }

    [Fact]
    public void ContinuousHeardWithoutConfirmedSight_ResetsAlertAfter120Ticks()
    {
        const int alertTicks = 120;
        var worker = new WorkerAlertState(suspicionTicks: 2, alertTicks: alertTicks);
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.ConfirmedSight, FirstSight));
        AssertState(worker, WorkerAlertPhase.Alert, FirstSight, alertTicks);

        for (int tick = 1; tick < alertTicks; tick++)
        {
            worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound), reachedPatrolRoute: true);
            AssertState(worker, WorkerAlertPhase.Alert, FirstSight, alertTicks - tick);
        }

        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound), reachedPatrolRoute: true);
        AssertState(worker, WorkerAlertPhase.Reset, null, 0);
    }

    [Fact]
    public void HeardVsSeen_InPatrolSuspicionAndAlert_RespectsLoSTimerRules()
    {
        var worker = new WorkerAlertState(suspicionTicks: 2, alertTicks: 3);

        // Patrol -> Heard enters Suspicion; repeated Heard refreshes Suspicion.
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound));
        AssertState(worker, WorkerAlertPhase.Suspicion, Sound, 2);
        worker.Advance();
        AssertState(worker, WorkerAlertPhase.Suspicion, Sound, 1);
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, LastSight));
        AssertState(worker, WorkerAlertPhase.Suspicion, LastSight, 2);

        // ConfirmedSight enters Alert; Heard does not move Target or extend timer.
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.ConfirmedSight, FirstSight));
        AssertState(worker, WorkerAlertPhase.Alert, FirstSight, 3);
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound));
        AssertState(worker, WorkerAlertPhase.Alert, FirstSight, 2);

        // Seen during Alert still updates Target and refreshes the Alert window.
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Seen, LastSight));
        AssertState(worker, WorkerAlertPhase.Alert, LastSight, 3);

        // Continuous Heard expires Alert to Reset without moving Target.
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound));
        AssertState(worker, WorkerAlertPhase.Alert, LastSight, 2);
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound));
        AssertState(worker, WorkerAlertPhase.Alert, LastSight, 1);
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound));
        AssertState(worker, WorkerAlertPhase.Reset, null, 0);

        // A subsequent Heard in Reset enters Suspicion, not Alert.
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound), reachedPatrolRoute: true);
        AssertState(worker, WorkerAlertPhase.Suspicion, Sound, 2);
    }

    [Fact]
    public void Fsm05_QuietWindowExpiresAndSoundInterruptsReturnToRoute()
    {
        var worker = new WorkerAlertState(suspicionTicks: 2, alertTicks: 3);
        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Sound));
        worker.Advance();
        AssertState(worker, WorkerAlertPhase.Suspicion, Sound, 1);

        worker.Advance();
        AssertState(worker, WorkerAlertPhase.Reset, null, 0);

        worker.Advance(new WorkerStimulus(WorkerStimulusKind.Heard, Vector3.Zero), reachedPatrolRoute: true);
        AssertState(worker, WorkerAlertPhase.Suspicion, Vector3.Zero, 2);
    }

    [Theory]
    [InlineData(WorkerStimulusKind.Heard, WorkerAlertPhase.Suspicion, 2)]
    [InlineData(WorkerStimulusKind.ConfirmedSight, WorkerAlertPhase.Alert, 3)]
    public void Fsm08_GuestDepartureAndStageThresholdDoNotChangeReaction(
        WorkerStimulusKind stimulus, WorkerAlertPhase phase, int window)
    {
        var party = new LitterRelayState(new[] { new SiblingSeed(1, 12), new SiblingSeed(2, 12) }, 123);
        party.JoinPlayer(1, 0);
        party.JoinPlayer(2, 0);
        Assert.True(party.TrySelectSibling(1, 1));
        Assert.True(party.TrySelectSibling(2, 2));

        var stageNoise = new StageNoiseCounter(20m);
        decimal? crossed = null;
        stageNoise.NoiseThresholdCrossed += threshold => crossed = threshold;
        var worker = new WorkerAlertState(suspicionTicks: 2, alertTicks: 3);
        worker.Advance(new WorkerStimulus(stimulus, FirstSight));
        AssertState(worker, phase, FirstSight, window);

        Assert.True(party.DisconnectPlayer(2));
        stageNoise.AddNoise(25m);
        Assert.Equal(20m, crossed);
        worker.Advance();
        AssertState(worker, phase, FirstSight, window - 1);
    }

    [Fact]
    public void WindowsMustAllowAtLeastOneQuietTick()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => new WorkerAlertState(0, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => new WorkerAlertState(1, -1));
    }

    private static void AssertState(WorkerAlertState worker, WorkerAlertPhase phase, Vector3? target, int remaining)
    {
        Assert.Equal((phase, target, remaining), (worker.Phase, worker.Target, worker.RemainingTicks));
    }
}
