using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class DayPhaseEdgesTests
{
    private static readonly DayPhase[] Order =
        { DayPhase.Feeding, DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning, DayPhase.FreeTime };

    private static DayPhaseClock Canonical() =>
        new DayPhaseClock(90 * SimTick.Hz, 90 * SimTick.Hz, 240 * SimTick.Hz, 90 * SimTick.Hz);

    // Reference: tick-by-tick pass using only GetState.
    private static List<DayPhaseEdge> StepWise(DayPhaseClock clock, long from, long to)
    {
        var list = new List<DayPhaseEdge>();
        for (long t = from + 1; t <= to; t++)
        {
            var before = clock.GetState(t - 1).Phase;
            var after = clock.GetState(t).Phase;
            if (before != after) list.Add(new DayPhaseEdge(t, before, after));
        }
        return list;
    }

    [Fact]
    public void OneStepAcrossAllFourBoundaries_ReturnsExactCanonicalEdges()
    {
        var edges = DayPhaseEdges.Collect(Canonical(), 0, 15300);

        Assert.Equal(new[]
        {
            new DayPhaseEdge(2700, DayPhase.Feeding, DayPhase.Inspection),
            new DayPhaseEdge(5400, DayPhase.Inspection, DayPhase.Freedom),
            new DayPhaseEdge(12600, DayPhase.Freedom, DayPhase.Cleaning),
            new DayPhaseEdge(15300, DayPhase.Cleaning, DayPhase.FreeTime),
        }, edges);
    }

    [Theory]
    [InlineData(1L, 1L, 1L, 1L)]
    [InlineData(1L, 2L, 3L, 5L)]
    [InlineData(7L, 1L, 13L, 2L)]
    [InlineData(2700L, 2700L, 7200L, 2700L)]
    public void OneStepMatchesStepWisePass_ForNonStandardPhaseLengths(long f, long i, long fr, long c)
    {
        var clock = new DayPhaseClock(f, i, fr, c);
        long end = f + i + fr + c;

        Assert.Equal(StepWise(clock, 0, end + 3), DayPhaseEdges.Collect(clock, 0, end + 3));
        Assert.Equal(4, DayPhaseEdges.Collect(clock, 0, end).Count);
    }

    [Fact]
    public void SplitIntervals_ConcatenateToTheSameEdgesAsOneStep()
    {
        var clock = new DayPhaseClock(3, 4, 5, 6);
        var all = DayPhaseEdges.Collect(clock, 0, 30);
        var parts = new List<DayPhaseEdge>();
        long prev = 0;
        foreach (long cut in new long[] { 3, 4, 10, 17, 18, 30 })
        {
            parts.AddRange(DayPhaseEdges.Collect(clock, prev, cut));
            prev = cut;
        }

        Assert.Equal(all, parts);
        Assert.Equal(Order.Length - 1, all.Count);
    }

    [Fact]
    public void EqualTicks_BoundaryOnLeftEnd_AndContinuationAfterCleanup_ProduceNoEvents()
    {
        var clock = Canonical();

        Assert.Empty(DayPhaseEdges.Collect(clock, 2700, 2700));
        Assert.Empty(DayPhaseEdges.Collect(clock, 0, 0));
        Assert.Empty(DayPhaseEdges.Collect(clock, 2700, 5399)); // boundary at left is not repeated
        Assert.Empty(DayPhaseEdges.Collect(clock, 15300, 20000)); // free time, nothing after cleanup
        Assert.Empty(DayPhaseEdges.Collect(clock, 15300, long.MaxValue));
        Assert.Single(DayPhaseEdges.Collect(clock, 2699, 2700)); // right end inclusive
    }

    [Fact]
    public void ReversedOrNegativeInterval_IsRejected()
    {
        var clock = Canonical();

        Assert.Throws<ArgumentOutOfRangeException>(() => DayPhaseEdges.Collect(clock, 10, 9));
        Assert.Throws<ArgumentOutOfRangeException>(() => DayPhaseEdges.Collect(clock, -1, 5));
        Assert.Throws<ArgumentNullException>(() => DayPhaseEdges.Collect(null!, 0, 1));
    }

    [Fact]
    public void RepeatedCall_IsDeterministic()
    {
        var clock = Canonical();

        Assert.Equal(DayPhaseEdges.Collect(clock, 100, 13000), DayPhaseEdges.Collect(clock, 100, 13000));
    }
}
