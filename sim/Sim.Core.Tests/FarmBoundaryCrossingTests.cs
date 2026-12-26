using System;
using System.Numerics;
using Xunit;

namespace Sim.Core.Tests;

public class FarmBoundaryCrossingTests
{
    private static Vector3 Point(float x, float z) => new(x, 0, z);
    private static readonly Vector3 Inside = Point(-1, 0);
    private static readonly Vector3 Outside = Point(1, 0);

    private static RunFlowSnapshot StartDay()
    {
        var prologue = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(prologue, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    private static LitterRelayState Litter()
    {
        var litter = new LitterRelayState(new[] { new SiblingSeed(1, 5), new SiblingSeed(2, 5) }, 123);
        litter.JoinPlayer(10, 0);
        Assert.True(litter.TrySelectSibling(10, 1));
        return litter;
    }

    private static FarmBoundaryCrossing Exit(RngStreams streams) =>
        new(new EscapeAttemptCommit(streams), Point(0, -1), Point(0, 1));

    [Theory]
    [InlineData(-1, 0, 0, 0)]   // Touch only
    [InlineData(0, -2, 0, 2)]   // Along the boundary
    [InlineData(0, 0, 1, 0)]    // No evidence of approach from inside
    [InlineData(1, 0, 1, 0)]    // Stationary outside
    [InlineData(2, 0, 1, 0)]
    [InlineData(1, 0, -1, 0)]   // Inward
    [InlineData(-2, 0, -1, 0)]
    [InlineData(-1, 4, 1, 0)]   // Final position faces the exit but path misses
    [InlineData(-1, -2, 1, 0)]  // Grazes one post
    [InlineData(-1, 0, 1, 2)]   // Grazes the other
    public void NoPassageLeavesEscapeStreamUntouched(float x0, float z0, float x1, float z1)
    {
        var streams = new RngStreams(4);
        var before = streams.ExportState();
        var result = Exit(streams).Observe(StartDay(), Litter().Siblings[0], 1, Point(x0, z0), Point(x1, z1));
        Assert.Null(result);
        Assert.Equal(before, streams.ExportState());
    }

    [Fact]
    public void LongStepCrossesRotatedExitBetweenSamples()
    {
        var exit = new FarmBoundaryCrossing(new EscapeAttemptCommit(new RngStreams(4)),
            Point(4, 3), Point(6, 5));
        var result = exit.Observe(StartDay(), Litter().Siblings[0], 1,
            new Vector3(-95, 1, 24), new Vector3(105, 2, -16));
        Assert.Equal(EscapeAttemptOutcome.Returned, result?.Attempt?.Outcome);
        Assert.Equal(RunFlowState.EscapeAttempt, result?.BoundaryStep?.Snapshot.State);
    }

    [Fact]
    public void ContactOnlyContinuesFromInsideAndOnlyForSamePig()
    {
        var exit = Exit(new RngStreams(4));
        var day = StartDay();
        var litter = Litter();
        litter.JoinPlayer(20, 0);
        Assert.True(litter.TrySelectSibling(20, 2));
        var pig = litter.Siblings[0];
        var other = litter.Siblings[1];
        var line = Vector3.Zero;
        Assert.Null(exit.Observe(day, pig, 1, Inside, line));
        Assert.Null(exit.Observe(day, pig, 2, line, line));
        Assert.Null(exit.Observe(day, other, 2, Outside, line));
        Assert.Null(exit.Observe(day, other, 3, line, Outside));
        var first = exit.Observe(day, pig, 3, line, Outside)!;
        Assert.Equal(EscapeAttemptOutcome.Returned, first.Attempt?.Outcome);
        Assert.True(exit.Observe(first.Snapshot, pig, 3, line, Outside)?.IsDuplicate);
        Assert.Null(exit.Observe(first.Snapshot, pig, 4, Outside, line));
        Assert.Null(exit.Observe(first.Snapshot, pig, 5, line, Outside));
    }

    [Theory]
    [InlineData(2)]
    [InlineData(-2)]
    public void TouchLineExtensionPastPostThenExitLeavesEscapeStreamUntouched(float extensionZ)
    {
        var streams = new RngStreams(4);
        var before = streams.ExportState();
        var exit = Exit(streams);
        var day = StartDay();
        var pig = Litter().Siblings[0];
        var extensionPoint = Point(0, extensionZ);
        var outsidePoint = Point(1, extensionZ);

        Assert.Null(exit.Observe(day, pig, 1, Inside, extensionPoint));
        Assert.Null(exit.Observe(day, pig, 2, extensionPoint, outsidePoint));
        Assert.Equal(before, streams.ExportState());
    }

    [Theory]
    [InlineData(-2)]
    [InlineData(-1)]
    [InlineData(1)]
    [InlineData(2)]
    public void SlidingIntoOpeningFromPostOrFenceDoesNotCountAsAnInsideApproach(float z)
    {
        var streams = new RngStreams(4);
        var before = streams.ExportState();
        var exit = Exit(streams);
        var pig = Litter().Siblings[0];
        var day = StartDay();
        var fence = Point(0, z);

        Assert.Null(exit.Observe(day, pig, 1, Inside, fence));
        Assert.Null(exit.Observe(day, pig, 2, fence, Vector3.Zero));
        Assert.Null(exit.Observe(day, pig, 3, Vector3.Zero, Outside));
        Assert.Equal(before, streams.ExportState());

        Assert.Null(exit.Observe(day, pig, 4, Outside, Inside));
        Assert.Null(exit.Observe(day, pig, 5, Inside, Point(0, 0.5f)));
        Assert.Null(exit.Observe(day, pig, 6, Point(0, 0.5f), Vector3.Zero));
        var crossing = exit.Observe(day, pig, 7, Vector3.Zero, Outside);
        Assert.Equal(EscapeAttemptOutcome.Returned, crossing?.Attempt?.Outcome);
    }

    [Fact]
    public void NpcAndDeadSiblingDoNotRoll()
    {
        var streams = new RngStreams(4);
        var before = streams.ExportState();
        var exit = Exit(streams);
        var litter = Litter();
        Assert.Null(exit.Observe(StartDay(), litter.Siblings[1], 1, Inside, Outside));
        litter.ReportPigDeath(1, 2);
        Assert.Null(exit.Observe(StartDay(), litter.Siblings[0], 3, Inside, Outside));
        Assert.Equal(before, streams.ExportState());
    }

    [Fact]
    public void SameStepThroughOverlappingExitsRollsOnlyOnce()
    {
        var streams = new RngStreams(4);
        var commit = new EscapeAttemptCommit(streams);
        var left = new FarmBoundaryCrossing(commit, Point(0, -2), Point(0, 1));
        var right = new FarmBoundaryCrossing(commit, Point(0, -1), Point(0, 2));
        var pig = Litter().Siblings[0];

        var first = left.Observe(StartDay(), pig, 7, Inside, Outside)!;
        Assert.Equal(EscapeAttemptOutcome.Returned, first.Attempt?.Outcome);
        Assert.Equal(1, first.Snapshot.Wariness);
        var afterFirst = streams.ExportState();

        var duplicate = right.Observe(first.Snapshot, pig, 7, Inside, Outside)!;
        Assert.True(duplicate.IsDuplicate);
        Assert.Null(duplicate.Attempt);
        Assert.Same(first.Snapshot, duplicate.Snapshot);
        Assert.Equal(afterFirst, streams.ExportState());
    }

    [Fact]
    public void TwoPigsCrossingOnSameTickHaveDistinctAttempts()
    {
        var litter = Litter();
        litter.JoinPlayer(20, 0);
        Assert.True(litter.TrySelectSibling(20, 2));
        var exit = Exit(new RngStreams(4));
        var first = exit.Observe(StartDay(), litter.Siblings[0], 7, Inside, Outside)!;
        var second = exit.Observe(first.Snapshot, litter.Siblings[1], 7, Inside, Outside)!;
        Assert.Equal(EscapeAttemptOutcome.Escaped, second.Attempt?.Outcome);
        Assert.Equal(1, second.Attempt?.PreviousAlertLevel);
    }

    [Theory]
    [InlineData(1UL, RunFlowState.DeathTag)]
    [InlineData(2UL, RunFlowState.Ending)]
    public void NewCrossingCannotRollAfterDeathOrEscape(ulong seed, RunFlowState state)
    {
        var streams = new RngStreams(seed);
        var exit = Exit(streams);
        var pig = Litter().Siblings[0];
        var first = exit.Observe(StartDay(), pig, 1, Inside, Outside)!;
        Assert.Equal(state, first.Snapshot.State);
        var before = streams.ExportState();
        Assert.Null(exit.Observe(first.Snapshot, pig, 2, Outside, Inside));
        var next = exit.Observe(first.Snapshot, pig, 3, Inside, Outside)!;
        Assert.False(next.BoundaryStep?.Accepted);
        Assert.Null(next.Attempt);
        Assert.Same(first.Snapshot, next.Snapshot);
        Assert.Equal(before, streams.ExportState());
    }

    [Fact]
    public void TwoExitsWithRedeliveryAndOutsideTicksReplayIdentically()
    {
        Assert.Equal(Replay(), Replay());

        static ulong Replay()
        {
            var streams = new RngStreams(4);
            var expected = new RngStreams(4);
            var scoring = new RunScoringCalculator();
            var exit = Exit(streams);
            var pig = Litter().Siblings[0];
            var snapshot = StartDay();
            int attempts = 0;
            EscapeAttemptCommitResult? Move(long tick, Vector3 from, Vector3 to)
            {
                var step = exit.Observe(snapshot, pig, tick, from, to);
                if (step?.Attempt != null) attempts++;
                snapshot = step?.Snapshot ?? snapshot;
                return step;
            }

            var first = Move(1, Inside, Outside)!;
            Assert.Equal(scoring.ResolveEscapeAttempt(1, 0, expected), first.Attempt);
            Assert.Equal(EscapeAttemptOutcome.Returned, first.Attempt?.Outcome);
            Assert.True(Move(1, Inside, Outside)?.IsDuplicate);
            Assert.Null(Move(2, Outside, Point(5, 0)));
            Assert.Null(Move(3, Point(5, 0), Point(5, 0)));
            Assert.Null(Move(4, Point(5, 0), Inside));
            Assert.Equal(1, attempts);
            Assert.Equal(1, snapshot.Wariness);
            Assert.Equal(RunFlowState.StageDay, snapshot.State);
            Assert.Equal(expected.ExportState(), streams.ExportState());

            var second = Move(5, Inside, Outside)!;
            Assert.Equal(scoring.ResolveEscapeAttempt(1, 1, expected), second.Attempt);
            Assert.Equal(1, second.Attempt?.PreviousAlertLevel);
            Assert.Equal(RunFlowState.Ending, snapshot.State);
            Assert.Equal(2, attempts);
            Assert.Equal(expected.ExportState(), streams.ExportState());
            return StableHash.Fnv1a64(streams.ExportState(), snapshot.ComputeHash());
        }
    }

    [Fact]
    public void InvalidGeometryCannotCauseARoll()
    {
        var commit = new EscapeAttemptCommit(new RngStreams(4));
        Assert.Throws<ArgumentException>(() => new FarmBoundaryCrossing(commit, Inside, Inside + Vector3.UnitY));
        Assert.Throws<ArgumentException>(() => new FarmBoundaryCrossing(commit, Inside, Point(float.NaN, 0)));
        var exit = Exit(new RngStreams(4));
        Assert.Throws<ArgumentOutOfRangeException>(() => exit.Observe(StartDay(), Litter().Siblings[0],
            -1, Inside, Outside));
        Assert.Throws<ArgumentException>(() => exit.Observe(StartDay(), Litter().Siblings[0],
            1, Inside, Point(float.PositiveInfinity, 0)));
    }
}
