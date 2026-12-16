using System;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Sdk;

namespace Sim.Core.Tests.Contracts;

public sealed class SnapshotContractTests
{
    // To run the ordinary contract assertions directly on the broken doubles, set
    // PIG_GAME_SNAPSHOT_MUTANT to missing-velocity or shared-rng and filter by the matching test.
    [Fact]
    public void WorldHashIncludesEveryPigField()
    {
        Func<PigSnapshot[], ISimSnapshot> create =
            Environment.GetEnvironmentVariable("PIG_GAME_SNAPSHOT_MUTANT") == "missing-velocity"
                ? pigs => new MissingVelocitySnapshot(10, pigs)
                : pigs => new SnapshotFixture(10, pigs);

        AssertWorldHashCoversPigState(create);
    }

    [Fact]
    public void WorldHashContractRejectsMissingVelocity()
    {
        Assert.Throws<NotEqualException>(() =>
            AssertWorldHashCoversPigState(pigs => new MissingVelocitySnapshot(10, pigs)));
    }

    [Fact]
    public void WorldHashRepeatsAtTheSameCheckpoint()
    {
        var baseline = new SnapshotFixture(10, Pigs());
        for (int repeat = 0; repeat < 10; repeat++)
        {
            var equivalent = new SnapshotFixture(10, Pigs().Reverse());
            Assert.Equal(baseline.ComputeWorldHash(), equivalent.ComputeWorldHash());
        }
    }

    [Fact]
    public void ReplayOwnedPigPreservesSharedRng()
    {
        PigPredictionFixture prediction =
            Environment.GetEnvironmentVariable("PIG_GAME_SNAPSHOT_MUTANT") == "shared-rng"
                ? new SharedRngPrediction()
                : new PigPredictionFixture();

        AssertReplayIsIsolated(prediction);
    }

    [Fact]
    public void ReplayContractRejectsSharedRngConsumption()
    {
        Assert.Throws<EqualException>(() => AssertReplayIsIsolated(new SharedRngPrediction()));
    }

    [Fact]
    public void EventsAreTickLocalAndRepeatableInEmissionOrder()
    {
        SimEvent[] events =
        [
            new(SimEventKind.DoorChanged, 3, "door.open"),
            new(SimEventKind.AlarmChanged, 4, "alarm.raised"),
            new(SimEventKind.PigDied, ControllerFixture.OtherPig, "death.caught"),
            new(SimEventKind.VoteChanged, 6, "vote.passed"),
        ];
        SimEvent[] expected = events.ToArray();
        var world = new ControllerFixture();

        var snapshot = world.Advance(events);
        Assert.Equal(1, snapshot.Tick);
        Assert.Equal(expected, snapshot.Events);

        events[0] = new SimEvent(SimEventKind.DoorChanged, 3, "door.closed");
        Assert.Empty(world.Advance().Events);
        Assert.Equal(expected, snapshot.Events);
    }

    [Fact]
    public void ConfirmedInputTickTracksAppliedInputPerPig()
    {
        var world = new ControllerFixture();
        var initial = world.Capture();
        var first = world.Advance();
        var second = world.Advance();

        Assert.Null(initial.GetConfirmedInputTick(ControllerFixture.OwnedPig));
        Assert.Equal(1L, first.GetConfirmedInputTick(ControllerFixture.OwnedPig));
        Assert.Null(first.GetConfirmedInputTick(ControllerFixture.OtherPig));
        Assert.Equal(1L, second.GetConfirmedInputTick(ControllerFixture.OwnedPig));
        Assert.Equal(2L, second.GetConfirmedInputTick(ControllerFixture.OtherPig));
    }

    private static void AssertWorldHashCoversPigState(Func<PigSnapshot[], ISimSnapshot> create)
    {
        var pigs = Pigs();
        ulong originalHash = create(pigs).ComputeWorldHash();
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
                Assert.NotEqual(originalHash, create(modified).ComputeWorldHash());
            }
        }
    }

    private static void AssertReplayIsIsolated(PigPredictionFixture world)
    {
        var pigs = Pigs();
        var owned = pigs[0];
        var alarm = new SimEvent(SimEventKind.AlarmChanged, 4, "alarm.raised");
        ISimSnapshot snapshot = new SnapshotFixture(10, pigs, [alarm]);
        ISimPigPrediction prediction = world;
        SimCommand[] commands = [new(11, 0, 0, 1, 2), new(13, 0, 1, 1, 5)];
        var control = new PigPredictionFixture();
        ulong hash = snapshot.ComputeWorldHash();
        Assert.Equal(control.DrawSharedHerdValue(), world.DrawSharedHerdValue());

        var predicted = prediction.ReplayOwnedPig(snapshot, owned.Id, 13, commands);
        Assert.Equal(owned.Position + new Vector3(9, 0, 0), predicted.Position);
        Assert.Equal(new Vector3(5, 0, 0), predicted.Velocity);
        Assert.Equal(owned.Id, predicted.Id);
        Assert.Equal(owned.ControllerPeerId, predicted.ControllerPeerId);
        Assert.Equal(predicted, prediction.ReplayOwnedPig(snapshot, owned.Id, 13, commands));
        Assert.Equal(owned, prediction.ReplayOwnedPig(snapshot, owned.Id, snapshot.Tick, []));
        Assert.Equal(pigs, snapshot.Pigs);
        Assert.Equal(alarm, Assert.Single(snapshot.Events));
        Assert.Equal(hash, snapshot.ComputeWorldHash());
        Assert.Equal(
            Enumerable.Range(0, 8).Select(_ => control.DrawSharedHerdValue()).ToArray(),
            Enumerable.Range(0, 8).Select(_ => world.DrawSharedHerdValue()).ToArray());
    }

    private static PigSnapshot[] Pigs() =>
    [
        new(10, new Vector3(2, 3, 5), new Vector3(7, 11, 13), 7),
        new(11, new Vector3(17, 19, 23), new Vector3(29, 31, 37), 0),
    ];
}
