using System;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core.Snapshot;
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

    private static SimWorldState ControlledWorld(RngStreams streams, out ControllerAssignments assignments,
        long tick = 1)
    {
        var world = new SimWorldState(tick, streams);
        assignments = new ControllerAssignments(world);
        world.AddPig(new PigSnapshot(1, Inside, Vector3.Zero, 10));
        world.AddPig(new PigSnapshot(2, Inside, Vector3.Zero, 20));
        assignments.Bind(1, new Controller(0, ControllerKind.Local));
        assignments.Bind(2, new Controller(1, ControllerKind.Remote));
        return world;
    }

    private static FarmBoundaryCrossing Exit(RngStreams streams, out ControllerAssignments assignments,
        long tick = 1)
    {
        var world = ControlledWorld(streams, out assignments, tick);
        return Exit(new EscapeAttemptCommit(streams), world, assignments);
    }

    private sealed record Controller(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }

    private static FarmBoundaryCrossing Exit(EscapeAttemptCommit commit, SimWorldState world,
        ControllerAssignments assignments) => new(commit, Point(0, -1), Point(0, 1), world, assignments);

    [Fact]
    public void ReservedSiblingCannotEscapeUntilAutomaticChangeActuallyApplies()
    {
        var streams = new RngStreams(4);
        var world = new SimWorldState(600, streams);
        world.AddPig(new PigSnapshot(1, Inside, Vector3.Zero, 0));
        var assignments = new ControllerAssignments(world);
        var ai = new Controller(8, ControllerKind.Ai);
        var guest = new Controller(8, ControllerKind.Remote);
        assignments.Bind(1, ai);
        var litter = new LitterRelayState(new[] { new SiblingSeed(1, 12) }, 123);
        var lifecycle = new PlayerLifecycle(litter, new SafeJoinGate(), new DeathClipTimeline(), assignments,
            (_, peer) => peer == 0 ? ai : guest);
        var player = lifecycle.Register(90, 0);
        lifecycle.RequestJoin(90, 0);
        lifecycle.ResolveJoins(0, JoinUnsafeFlags.None);
        var positions = new Dictionary<int, Vector3> { [1] = Inside };
        Assert.True(assignments.TryScheduleControllerChange(601, 1, 0, ai));
        lifecycle.AdvanceChoices(600, positions);
        var pig = litter.Siblings[0];
        Assert.Equal(90UL, pig.ControllerPeerId);
        Assert.Equal(601, assignments.BeginTick());
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, player.State);
        Assert.Null(player.PigId);
        Assert.Same(ai, assignments.GetController(1));
        Assert.Equal(0UL, world.Capture().Pigs[0].ControllerPeerId);
        var commit = new EscapeAttemptCommit(streams);
        var exit = Exit(commit, world, assignments);
        var day = StartDay();
        var before = streams.ExportState();
        var hash = world.Capture().ComputeWorldHash();
        Assert.Null(exit.Observe(day, pig, 601, Inside, Outside));
        lifecycle.AdvanceChoices(601, positions);
        Assert.Equal(PlayerLifecycleState.Controlling, player.State);
        Assert.Equal(1, player.PigId);
        Assert.Same(ai, assignments.GetController(1));
        Assert.Null(exit.Observe(day, pig, 601, Inside, Outside));
        Assert.Equal((RunFlowState.StageDay, 0), (day.State, day.Wariness));
        Assert.Empty(commit.CommittedAttemptIds);
        Assert.Equal(before, streams.ExportState());
        Assert.Equal(hash, world.Capture().ComputeWorldHash());

        Assert.Equal(602, assignments.BeginTick());
        Assert.Same(guest, assignments.GetController(1));
        Assert.Equal(90UL, world.Capture().Pigs[0].ControllerPeerId);
        Assert.Null(exit.Observe(day, pig, 601, Inside, Outside));
        Assert.Equal(before, streams.ExportState());
        var first = exit.Observe(day, pig, 602, Inside, Outside)!;
        Assert.Equal(EscapeAttemptOutcome.Returned, first.Attempt?.Outcome);
        Assert.Equal(1, first.Snapshot.Wariness);
        Assert.Single(commit.CommittedAttemptIds);
    }

    [Theory]
    [InlineData(0, ControllerKind.Remote, 1)]
    [InlineData(11, ControllerKind.Remote, 1)]
    [InlineData(10, ControllerKind.Ai, 1)]
    [InlineData(10, null, 1)]
    [InlineData(10, ControllerKind.Remote, 0)]
    [InlineData(10, ControllerKind.Remote, 2)]
    [InlineData(null, null, 1)]
    public void UnconfirmedControlCannotRollOrArmAnExit(int? peer, ControllerKind? kind, long tick)
    {
        var streams = new RngStreams(4);
        var world = new SimWorldState(1, streams);
        var assignments = new ControllerAssignments(world);
        if (peer.HasValue) world.AddPig(new PigSnapshot(1, Inside, Vector3.Zero, (ulong)peer.Value));
        if (kind.HasValue) assignments.Bind(1, new Controller(0, kind.Value));
        var pig = Litter().Siblings[0];
        var commit = new EscapeAttemptCommit(streams);
        var exit = Exit(commit, world, assignments);
        var day = StartDay();
        var before = streams.ExportState();
        Assert.Null(exit.Observe(day, pig, tick, Inside, Vector3.Zero));
        Assert.Null(exit.Observe(day, pig, tick, Inside, Outside));

        if (!peer.HasValue) world.AddPig(new PigSnapshot(1, Inside, Vector3.Zero, 10));
        world.ChangeController(1, 10);
        assignments.Bind(1, new Controller(0, ControllerKind.Remote));
        while (world.Tick < tick + 1) assignments.BeginTick();
        Assert.Null(exit.Observe(day, pig, tick + 1, Vector3.Zero, Outside));
        Assert.Empty(commit.CommittedAttemptIds);
        Assert.Equal(before, streams.ExportState());
    }

    [Fact]
    public void NewPlayerDoesNotInheritThePreviousPlayersApproach()
    {
        var streams = new RngStreams(4);
        var before = streams.ExportState();
        var exit = Exit(streams, out var assignments);
        var litter = Litter();
        var pig = litter.Siblings[0];
        var day = StartDay();
        Assert.Null(exit.Observe(day, pig, 1, Inside, Vector3.Zero));
        Assert.True(litter.DisconnectPlayer(10));
        litter.JoinPlayer(30, 1);
        Assert.True(litter.TrySelectSibling(30, 1));
        Assert.True(assignments.TryScheduleControllerChange(2, 1, 30, new Controller(0, ControllerKind.Remote)));
        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), Vector3.Zero, Outside));
        Assert.Equal(before, streams.ExportState());
        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), Outside, Inside));
        Assert.Equal(EscapeAttemptOutcome.Returned,
            exit.Observe(day, pig, assignments.BeginTick(), Inside, Outside)?.Attempt?.Outcome);
    }

    [Theory]
    [InlineData(ControllerKind.Local)]
    [InlineData(ControllerKind.Remote)]
    [InlineData(ControllerKind.Bot)]
    public void AppliedPlayerOrTestBotCanCrossButRestoreDropsOldContact(ControllerKind kind)
    {
        var streams = new RngStreams(4);
        var world = new SimWorldState(1, streams);
        world.AddPig(new PigSnapshot(1, Inside, Vector3.Zero, 10));
        var assignments = new ControllerAssignments(world);
        var controller = new Controller(0, kind);
        assignments.Bind(1, controller);
        var pig = Litter().Siblings[0];
        var commit = new EscapeAttemptCommit(streams);
        var exit = Exit(commit, world, assignments);
        var day = StartDay();
        var before = streams.ExportState();
        Assert.Null(exit.Observe(day, pig, 1, Inside, Vector3.Zero));
        world.Apply(world.Capture());
        assignments.Bind(1, controller);
        assignments.BeginTick();
        Assert.Null(exit.Observe(day, pig, 2, Vector3.Zero, Outside));
        Assert.Equal(before, streams.ExportState());
        Assert.Empty(commit.CommittedAttemptIds);
        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), Outside, Inside));
        var first = exit.Observe(day, pig, assignments.BeginTick(), Inside, Outside);
        Assert.Equal(EscapeAttemptOutcome.Returned, first?.Attempt?.Outcome);
    }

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
        var result = Exit(streams, out _).Observe(StartDay(), Litter().Siblings[0], 1, Point(x0, z0), Point(x1, z1));
        Assert.Null(result);
        Assert.Equal(before, streams.ExportState());
    }

    [Fact]
    public void LongStepCrossesRotatedExitBetweenSamples()
    {
        var streams = new RngStreams(4);
        var world = ControlledWorld(streams, out var assignments);
        var exit = new FarmBoundaryCrossing(new EscapeAttemptCommit(streams),
            Point(4, 3), Point(6, 5), world, assignments);
        var result = exit.Observe(StartDay(), Litter().Siblings[0], 1,
            new Vector3(-95, 1, 24), new Vector3(105, 2, -16));
        Assert.Equal(EscapeAttemptOutcome.Returned, result?.Attempt?.Outcome);
        Assert.Equal(RunFlowState.EscapeAttempt, result?.BoundaryStep?.Snapshot.State);
    }

    [Fact]
    public void ContactOnlyContinuesFromInsideAndOnlyForSamePig()
    {
        var exit = Exit(new RngStreams(4), out var assignments);
        var day = StartDay();
        var litter = Litter();
        litter.JoinPlayer(20, 0);
        Assert.True(litter.TrySelectSibling(20, 2));
        var pig = litter.Siblings[0];
        var other = litter.Siblings[1];
        var line = Vector3.Zero;
        Assert.Null(exit.Observe(day, pig, 1, Inside, line));
        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), line, line));
        Assert.Null(exit.Observe(day, other, 2, Outside, line));
        Assert.Null(exit.Observe(day, other, assignments.BeginTick(), line, Outside));
        var first = exit.Observe(day, pig, 3, line, Outside)!;
        Assert.Equal(EscapeAttemptOutcome.Returned, first.Attempt?.Outcome);
        Assert.True(exit.Observe(first.Snapshot, pig, 3, line, Outside)?.IsDuplicate);
        Assert.Null(exit.Observe(first.Snapshot, pig, assignments.BeginTick(), Outside, line));
        Assert.Null(exit.Observe(first.Snapshot, pig, assignments.BeginTick(), line, Outside));
    }

    [Theory]
    [InlineData(2)]
    [InlineData(-2)]
    public void TouchLineExtensionPastPostThenExitLeavesEscapeStreamUntouched(float extensionZ)
    {
        var streams = new RngStreams(4);
        var before = streams.ExportState();
        var exit = Exit(streams, out var assignments);
        var day = StartDay();
        var pig = Litter().Siblings[0];
        var extensionPoint = Point(0, extensionZ);
        var outsidePoint = Point(1, extensionZ);

        Assert.Null(exit.Observe(day, pig, 1, Inside, extensionPoint));
        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), extensionPoint, outsidePoint));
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
        var exit = Exit(streams, out var assignments);
        var pig = Litter().Siblings[0];
        var day = StartDay();
        var fence = Point(0, z);

        Assert.Null(exit.Observe(day, pig, 1, Inside, fence));
        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), fence, Vector3.Zero));
        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), Vector3.Zero, Outside));
        Assert.Equal(before, streams.ExportState());

        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), Outside, Inside));
        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), Inside, Point(0, 0.5f)));
        Assert.Null(exit.Observe(day, pig, assignments.BeginTick(), Point(0, 0.5f), Vector3.Zero));
        var crossing = exit.Observe(day, pig, assignments.BeginTick(), Vector3.Zero, Outside);
        Assert.Equal(EscapeAttemptOutcome.Returned, crossing?.Attempt?.Outcome);
    }

    [Fact]
    public void NpcAndDeadSiblingDoNotRoll()
    {
        var streams = new RngStreams(4);
        var before = streams.ExportState();
        var exit = Exit(streams, out var assignments);
        var litter = Litter();
        Assert.Null(exit.Observe(StartDay(), litter.Siblings[1], 1, Inside, Outside));
        litter.ReportPigDeath(1, assignments.BeginTick());
        Assert.Null(exit.Observe(StartDay(), litter.Siblings[0], assignments.BeginTick(), Inside, Outside));
        Assert.Equal(before, streams.ExportState());
    }

    [Fact]
    public void SameStepThroughOverlappingExitsRollsOnlyOnce()
    {
        var streams = new RngStreams(4);
        var commit = new EscapeAttemptCommit(streams);
        var world = ControlledWorld(streams, out var assignments, 7);
        var left = new FarmBoundaryCrossing(commit, Point(0, -2), Point(0, 1), world, assignments);
        var right = new FarmBoundaryCrossing(commit, Point(0, -1), Point(0, 2), world, assignments);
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
        var exit = Exit(new RngStreams(4), out _, 7);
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
        var exit = Exit(streams, out var assignments);
        var pig = Litter().Siblings[0];
        var first = exit.Observe(StartDay(), pig, 1, Inside, Outside)!;
        Assert.Equal(state, first.Snapshot.State);
        var before = streams.ExportState();
        Assert.Null(exit.Observe(first.Snapshot, pig, assignments.BeginTick(), Outside, Inside));
        var next = exit.Observe(first.Snapshot, pig, assignments.BeginTick(), Inside, Outside)!;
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
            var exit = Exit(streams, out var assignments, 0);
            long current = 0;
            var pig = Litter().Siblings[0];
            var snapshot = StartDay();
            int attempts = 0;
            EscapeAttemptCommitResult? Move(long tick, Vector3 from, Vector3 to)
            {
                while (current < tick) current = assignments.BeginTick();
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
        var streams = new RngStreams(4);
        var commit = new EscapeAttemptCommit(streams);
        var world = ControlledWorld(streams, out var assignments);
        Assert.Throws<ArgumentException>(() =>
            new FarmBoundaryCrossing(commit, Inside, Inside + Vector3.UnitY, world, assignments));
        Assert.Throws<ArgumentException>(() =>
            new FarmBoundaryCrossing(commit, Inside, Point(float.NaN, 0), world, assignments));
        var exit = Exit(commit, world, assignments);
        Assert.Throws<ArgumentOutOfRangeException>(() => exit.Observe(StartDay(), Litter().Siblings[0],
            -1, Inside, Outside));
        Assert.Throws<ArgumentException>(() => exit.Observe(StartDay(), Litter().Siblings[0],
            1, Inside, Point(float.PositiveInfinity, 0)));
    }
}
