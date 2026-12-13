using System;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Sdk;

namespace Sim.Core.Tests.Snapshot;

/// <summary>
/// The K-snapshot v1 contract tests (Contracts/SnapshotContractTests, Contracts/ControllerContractTests)
/// with the same scenarios and assertions, run on the Sim.Core implementation instead of the fixtures.
/// </summary>
public sealed class SnapshotImplementationContractTests
{
    [Fact]
    public void WorldHashIncludesEveryPigField()
    {
        var pigs = Pigs();
        ulong originalHash = new SimSnapshot(10, pigs).ComputeWorldHash();
        Vector3[] axes = [Vector3.UnitX, Vector3.UnitY, Vector3.UnitZ];
        for (int i = 0; i < pigs.Length; i++)
        {
            var pig = pigs[i];
            AssertDifferent(new PigSnapshot(pig.Id + 100, pig.Position, pig.Velocity, pig.ControllerPeerId));
            AssertDifferent(new PigSnapshot(pig.Id, pig.Position, pig.Velocity, pig.ControllerPeerId + 1));
            foreach (var axis in axes)
            {
                AssertDifferent(new PigSnapshot(pig.Id, pig.Position + axis, pig.Velocity, pig.ControllerPeerId));
                AssertDifferent(new PigSnapshot(pig.Id, pig.Position, pig.Velocity + axis, pig.ControllerPeerId));
            }

            void AssertDifferent(PigSnapshot changed)
            {
                var modified = pigs.ToArray();
                modified[i] = changed;
                Assert.NotEqual(originalHash, new SimSnapshot(10, modified).ComputeWorldHash());
            }
        }
    }

    [Fact]
    public void WorldHashRepeatsAtTheSameCheckpoint()
    {
        var baseline = new SimSnapshot(10, Pigs());
        for (int repeat = 0; repeat < 10; repeat++)
        {
            var equivalent = new SimSnapshot(10, Pigs().Reverse());
            Assert.Equal(baseline.ComputeWorldHash(), equivalent.ComputeWorldHash());
            Assert.Equal(baseline.Pigs, equivalent.Pigs);
        }
    }

    [Fact]
    public void ReplayOwnedPigPreservesSharedRng()
    {
        AssertReplayIsIsolated(shared => new KinematicMotion());
    }

    [Fact]
    public void ReplayIsolationCheckRejectsMotionThatDrawsSharedRng()
    {
        Assert.Throws<EqualException>(() => AssertReplayIsIsolated(shared => new SharedRngMotion(shared)));
    }

    [Fact]
    public void EventsAreTickLocalAndRepeatableInEmissionOrder()
    {
        SimEvent[] events =
        [
            new(SimEventKind.DoorChanged, 3, "door.open"),
            new(SimEventKind.AlarmChanged, 4, "alarm.raised"),
            new(SimEventKind.PigDied, SnapshotTestWorld.OtherPig, "death.caught"),
            new(SimEventKind.VoteChanged, 6, "vote.passed"),
        ];
        SimEvent[] expected = events.ToArray();
        var world = new SnapshotTestWorld();

        var snapshot = world.Advance(events);
        Assert.Equal(1, snapshot.Tick);
        Assert.Equal(expected, snapshot.Events);
        ulong hash = snapshot.ComputeWorldHash();

        events[0] = new SimEvent(SimEventKind.DoorChanged, 3, "door.closed");
        Assert.Empty(world.Advance().Events);
        Assert.Equal(expected, snapshot.Events);
        Assert.Equal(hash, snapshot.ComputeWorldHash());
    }

    [Fact]
    public void ConfirmedInputTickTracksAppliedInputPerPig()
    {
        var world = new SnapshotTestWorld();
        var initial = world.Capture();
        var first = world.Advance();
        var second = world.Advance();

        Assert.Null(initial.GetConfirmedInputTick(SnapshotTestWorld.OwnedPig));
        Assert.Equal(1L, first.GetConfirmedInputTick(SnapshotTestWorld.OwnedPig));
        Assert.Null(first.GetConfirmedInputTick(SnapshotTestWorld.OtherPig));
        Assert.Equal(1L, second.GetConfirmedInputTick(SnapshotTestWorld.OwnedPig));
        Assert.Equal(2L, second.GetConfirmedInputTick(SnapshotTestWorld.OtherPig));
    }

    [Fact]
    public void ControllerCommandsUseTheRequestedTickAndSlot()
    {
        var world = new SnapshotTestWorld();
        var queue = new CommandQueue();
        world.Assignments.BeginTick();
        world.Assignments.CollectCommands(queue);
        var drained = new System.Collections.Generic.List<SimCommand>();
        queue.DrainThrough(1, drained);
        Assert.Equal(new SimCommand(1, 0, sequence: 0, kind: 1, arg0: 1), Assert.Single(drained));
    }

    [Fact]
    public void ControllerChangeTakesEffectBeforeInputAtTheScheduledTick()
    {
        var world = new SnapshotTestWorld();
        IControllerAssignments assignments = world.Assignments;
        const int pig = SnapshotTestWorld.OwnedPig;
        var bot = new Contracts.FixedController(ControllerKind.Bot, 0, 2, 3);
        var remote = new Contracts.FixedController(ControllerKind.Remote, 0, 4, 4);
        var ai = new Contracts.FixedController(ControllerKind.Ai, 0, 0);

        Assert.True(assignments.TryScheduleControllerChange(3, pig, 7, bot));
        Assert.True(assignments.TryScheduleControllerChange(4, pig, 9, remote));
        Assert.True(assignments.TryScheduleControllerChange(5, pig, 0, ai));
        Assert.False(assignments.TryScheduleControllerChange(3, pig, 9, remote));
        Assert.False(assignments.TryScheduleControllerChange(2, pig, 9,
            new Contracts.FixedController(ControllerKind.Remote, 1, 4, 2)));
        Assert.False(assignments.TryScheduleControllerChange(1, -1, 9, remote));

        var playerSnapshot = world.Advance();
        Assert.Equal(ControllerKind.Local, assignments.GetController(pig).Kind);
        AssertPig(playerSnapshot, x: 1, peer: 7, confirmed: 1);
        Assert.False(assignments.TryScheduleControllerChange(1, pig, 0, ai));
        AssertPig(world.Advance(), x: 1, peer: 7, confirmed: 1);

        var botSnapshot = world.Advance();
        Assert.Same(bot, assignments.GetController(pig));
        AssertPig(botSnapshot, x: 3, peer: 7, confirmed: 3);

        var remoteSnapshot = world.Advance();
        Assert.Same(remote, assignments.GetController(pig));
        AssertPig(remoteSnapshot, x: 7, peer: 9, confirmed: 4);

        var aiSnapshot = world.Advance();
        Assert.Same(ai, assignments.GetController(pig));
        AssertPig(aiSnapshot, x: 7, peer: 0, confirmed: null);
        Assert.Equal(8UL, aiSnapshot.Pigs[1].ControllerPeerId);
        Assert.Equal(10, aiSnapshot.Pigs[1].Position.X);
        AssertPig(playerSnapshot, x: 1, peer: 7, confirmed: 1);

        static void AssertPig(ISimSnapshot snapshot, float x, ulong peer, long? confirmed)
        {
            Assert.Equal(pig, snapshot.Pigs[0].Id);
            Assert.Equal(x, snapshot.Pigs[0].Position.X);
            Assert.Equal(peer, snapshot.Pigs[0].ControllerPeerId);
            Assert.Equal(confirmed, snapshot.GetConfirmedInputTick(pig));
        }
    }

    private static void AssertReplayIsIsolated(Func<RngStreams, IPigMotion> createMotion)
    {
        var pigs = Pigs();
        var owned = pigs[0];
        var alarm = new SimEvent(SimEventKind.AlarmChanged, 4, "alarm.raised");
        var shared = new RngStreams(42);
        var control = new RngStreams(42);
        var snapshot = new SimSnapshot(10, pigs, [alarm], [(owned.Id, 10L)]);
        ISimPigPrediction prediction = new SimPigPrediction(createMotion(shared));
        SimCommand[] commands = [new(11, 0, 0, 1, 2), new(13, 0, 1, 1, 5)];
        ulong hash = snapshot.ComputeWorldHash();
        Assert.Equal(control.Get("herd").NextUInt(), shared.Get("herd").NextUInt());

        var predicted = prediction.ReplayOwnedPig(snapshot, owned.Id, 13, commands);
        Assert.Equal(owned.Position + new Vector3(9, 0, 0), predicted.Position);
        Assert.Equal(new Vector3(5, 0, 0), predicted.Velocity);
        Assert.Equal(owned.Id, predicted.Id);
        Assert.Equal(owned.ControllerPeerId, predicted.ControllerPeerId);
        Assert.Equal(predicted, prediction.ReplayOwnedPig(snapshot, owned.Id, 13, commands));
        Assert.Equal(owned, prediction.ReplayOwnedPig(snapshot, owned.Id, snapshot.Tick, []));
        Assert.Equal(pigs, snapshot.Pigs);
        Assert.Equal(alarm, Assert.Single(snapshot.Events));
        Assert.Equal(10L, snapshot.GetConfirmedInputTick(owned.Id));
        Assert.Equal(hash, snapshot.ComputeWorldHash());
        Assert.Equal(
            Enumerable.Range(0, 8).Select(_ => control.Get("herd").NextUInt()).ToArray(),
            Enumerable.Range(0, 8).Select(_ => shared.Get("herd").NextUInt()).ToArray());
    }

    internal static PigSnapshot[] Pigs() =>
    [
        new(10, new Vector3(2, 3, 5), new Vector3(7, 11, 13), 7),
        new(11, new Vector3(17, 19, 23), new Vector3(29, 31, 37), 0),
    ];
}
