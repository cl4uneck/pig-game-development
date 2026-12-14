using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class DayPhaseDriverTests
{
    private static DayPhaseClock Canonical() =>
        new DayPhaseClock(90 * SimTick.Hz, 90 * SimTick.Hz, 240 * SimTick.Hz, 90 * SimTick.Hz);

    private static RunFlowSnapshot DayOne()
    {
        var s = RunFlow.Start();
        s = RunFlow.Apply(s, RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(s, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    private static long End(DayPhaseClock c)
    {
        long t = 0;
        while (c.GetState(t).TicksUntilNextBoundary is long u) t += u;
        return t;
    }

    [Fact]
    public void StepAcrossFreeTimeBoundary_GivesExactlyOnePhaseBoundary()
    {
        var clock = Canonical();
        long end = End(clock);
        // Walk to Cleaning first so FreeTime is the next legal phase.
        var s = DayPhaseDriver.Step(clock, DayOne(), 0, end - 1).Snapshot;
        Assert.Equal(DayPhase.Cleaning, s.Phase);

        var r = DayPhaseDriver.Step(clock, s, end - 1, end);
        var edge = Assert.Single(r.Edges);
        Assert.Equal(new DayPhaseEdge(end, DayPhase.Cleaning, DayPhase.FreeTime), edge);
        Assert.Equal(DayPhase.FreeTime, r.Snapshot.Phase);
        Assert.Contains(RunFlowOutput.PhaseChanged, r.Steps[0].Outputs);
    }

    [Fact]
    public void StepJustBeforeBoundary_GivesNone()
    {
        var clock = Canonical();
        long end = End(clock);
        var s = DayPhaseDriver.Step(clock, DayOne(), 0, end - 2).Snapshot;
        var r = DayPhaseDriver.Step(clock, s, end - 2, end - 1);
        Assert.Empty(r.Edges);
        Assert.Empty(r.Steps);
        Assert.Same(s, r.Snapshot);
    }

    [Fact]
    public void WholeDayInOneStep_GivesFourBoundariesInPhaseOrder()
    {
        var clock = Canonical();
        var r = DayPhaseDriver.Step(clock, DayOne(), 0, End(clock));
        Assert.Equal(15300, End(clock));
        Assert.Equal(
            new[] { DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning, DayPhase.FreeTime },
            r.Edges.Select(e => e.To).ToArray());
        Assert.All(r.Steps, st => Assert.True(st.Accepted));
        Assert.Equal(DayPhase.FreeTime, r.Snapshot.Phase);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(7)]
    [InlineData(300)]
    public void SplitIntoSubsteps_GivesSameHashAndEdges(int chunk)
    {
        var clock = Canonical();
        long end = End(clock) + 100; // also run past the last boundary
        var whole = DayPhaseDriver.Step(clock, DayOne(), 0, end);

        var snap = DayOne();
        var edges = new List<DayPhaseEdge>();
        for (long from = 0; from < end; from += chunk)
        {
            var r = DayPhaseDriver.Step(clock, snap, from, Math.Min(end, from + chunk));
            snap = r.Snapshot;
            edges.AddRange(r.Edges);
        }

        Assert.Equal(whole.Snapshot.ComputeHash(), snap.ComputeHash());
        Assert.Equal(whole.Edges.ToArray(), edges.ToArray());
    }

    [Fact]
    public void OutsideStageDay_RunFlowAnswerIsKeptAndStateUnchanged()
    {
        var clock = Canonical();
        var generation = RunFlow.Start();
        var r = DayPhaseDriver.Step(clock, generation, 0, End(clock));
        Assert.Equal(4, r.Edges.Count);
        Assert.All(r.Steps, st => Assert.Equal(RunFlowRejection.NotAllowedInState, st.Rejection));
        Assert.Same(generation, r.Snapshot);

        var closed = RunFlow.Apply(DayOne(), RunFlowInput.HostExited()).Snapshot;
        var rc = DayPhaseDriver.Step(clock, closed, 0, End(clock));
        Assert.All(rc.Steps, st => Assert.Equal(RunFlowRejection.Terminal, st.Rejection));
        Assert.Equal(closed.ComputeHash(), rc.Snapshot.ComputeHash());

        var night = RunFlow.Apply(
            DayPhaseDriver.Step(clock, DayOne(), 0, End(clock)).Snapshot, RunFlowInput.SleepAccepted()).Snapshot;
        Assert.Equal(RunFlowState.NightWrite, night.State);
        var rn = DayPhaseDriver.Step(clock, night, 0, End(clock));
        Assert.Same(night, rn.Snapshot);
    }

    [Fact]
    public void InvalidArguments_Throw()
    {
        var clock = Canonical();
        Assert.Throws<ArgumentNullException>(() => DayPhaseDriver.Step(null!, DayOne(), 0, 1));
        Assert.Throws<ArgumentNullException>(() => DayPhaseDriver.Step(clock, null!, 0, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => DayPhaseDriver.Step(clock, DayOne(), 5, 4));
    }
}
