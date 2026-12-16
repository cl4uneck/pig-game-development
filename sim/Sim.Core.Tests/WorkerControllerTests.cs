using System.Collections.Generic;
using System.Numerics;
using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public class WorkerControllerTests
{
    private static readonly Vector3 Eye = new Vector3(.5f, 1, .5f);
    private static readonly Vector3 Pig = new Vector3(2.5f, .5f, .5f);
    private static readonly Vector3 Sound = new Vector3(1.5f, 0, .5f);

    private static IWorldQuery Open() => new GridWorldQuery(new[,] { { 0 }, { 0 }, { 0 } });
    private static IWorldQuery Walled() => new GridWorldQuery(new[,] { { 0 }, { -1 }, { 0 } });

    private static WorkerController Create() =>
        new WorkerController(
            new WorkerDutySchedule(new DayPhaseClock(100, 100, 100, 100), "feed", "inspect", "patrol", "clean", "idle"),
            new WorkerAlertState(3, 5), 4, 45);

    private static WorkerStepResult Step(WorkerController c, long tick, IWorldQuery world, bool pigPresent,
        Vector3? heard = null, bool reached = false)
    {
        var body = pigPresent ? new[] { Pig } : new Vector3[0];
        return c.Step(tick, world, Eye, Vector3.UnitX, body, Pig, heard, reached);
    }

    [Fact]
    public void NoStimulusFollowsScheduleGoalOfPhase()
    {
        var c = Create();
        var r = Step(c, 0, Open(), false);
        Assert.Equal(WorkerAlertPhase.Patrol, r.Phase);
        Assert.Equal("feed", r.ScheduleGoalId);
        Assert.True(r.FollowsSchedule);
        Assert.Equal("inspect", Step(c, 100, Open(), false).ScheduleGoalId);
    }

    [Fact]
    public void HeardWithoutLineOfSightGoesToSoundAsSuspicion()
    {
        var c = Create();
        var r = Step(c, 1, Walled(), true, Sound);
        Assert.False(r.SeesPig);
        Assert.Equal(WorkerAlertPhase.Suspicion, r.Phase);
        Assert.Equal(Sound, r.ReactionTarget);
    }

    [Fact]
    public void VisualContactGivesAlertAndOneEpisodePerContinuousContact()
    {
        var c = Create();
        var r = Step(c, 1, Open(), true);
        Assert.Equal(WorkerAlertPhase.Alert, r.Phase);
        Assert.Equal(Pig, r.ReactionTarget);
        Step(c, 2, Open(), true);
        Step(c, 3, Open(), true);
        Assert.Equal(1, c.ContactEpisodes);
        Step(c, 4, Walled(), true);
        Step(c, 5, Open(), true);
        Assert.Equal(2, c.ContactEpisodes);
    }

    [Fact]
    public void AfterContactLossReturnsToRouteWithoutGoalJump()
    {
        var c = Create();
        Step(c, 10, Open(), true);
        WorkerStepResult r = default;
        for (int t = 11; t <= 15; t++)
        {
            r = Step(c, t, Open(), false);
            Assert.Equal("feed", r.ScheduleGoalId);
        }
        Assert.Equal(WorkerAlertPhase.Reset, r.Phase);
        Assert.True(r.FollowsSchedule);
        r = Step(c, 16, Open(), false, null, true);
        Assert.Equal(WorkerAlertPhase.Patrol, r.Phase);
        Assert.Equal("feed", r.ScheduleGoalId);
    }

    [Fact]
    public void GuestLeavingDoesNotResetState()
    {
        var c = Create();
        Step(c, 1, Open(), true);
        // The guest's body points disappear from input; only quiet ticks count down.
        var r = Step(c, 2, Open(), false);
        Assert.Equal(WorkerAlertPhase.Alert, r.Phase);
        Assert.Equal(Pig, r.ReactionTarget);
    }

    [Fact]
    public void SameInputGivesSameChain()
    {
        IEnumerable<WorkerAlertPhase> Run()
        {
            var c = Create();
            for (long t = 0; t < 30; t++)
            {
                bool seen = t == 3 || t == 4;
                Vector3? heard = t == 12 ? Sound : (Vector3?)null;
                yield return Step(c, t, seen ? Open() : Walled(), true, heard, t > 25).Phase;
            }
        }
        var a = new List<WorkerAlertPhase>(Run());
        Assert.Equal(a, new List<WorkerAlertPhase>(Run()));
        Assert.Contains(WorkerAlertPhase.Alert, a);
        Assert.Contains(WorkerAlertPhase.Reset, a);
    }
}
