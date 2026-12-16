using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Sim.Core.Tests.Contracts;
using Xunit;

namespace Sim.Core.Tests.Snapshot;

/// <summary>Restoring a snapshot: shared RNG, controller bindings and the tick range of prediction.</summary>
public sealed class SimWorldStateApplyTests
{
    [Fact]
    public void WorldHashCoversSharedRngState()
    {
        var rng = new RngStreams(42);
        var world = new SimWorldState(rng: rng);
        world.AddPig(new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 7));
        var fresh = new SimWorldState(rng: new RngStreams(42));
        fresh.AddPig(new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 7));
        rng.Get("herd");
        ulong untouched = world.Capture().ComputeWorldHash();
        Assert.Equal(fresh.Capture().ComputeWorldHash(), untouched);

        rng.Get("herd").NextUInt();
        Assert.NotEqual(untouched, world.Capture().ComputeWorldHash());
    }

    [Fact]
    public void ApplyRestoresSharedRngInPlace()
    {
        var rng = new RngStreams(42);
        var world = new SimWorldState(rng: rng);
        var herd = rng.Get("herd");
        herd.NextUInt();
        var checkpoint = world.Capture();
        uint[] expected = Enumerable.Range(0, 4).Select(_ => herd.NextUInt()).ToArray();
        rng.Get("ai.humans").NextUInt();

        world.Apply(checkpoint);

        Assert.Equal(expected, Enumerable.Range(0, 4).Select(_ => herd.NextUInt()).ToArray());
        Assert.Equal(RngStreams.Create(42, "ai.humans").NextUInt(), rng.Get("ai.humans").NextUInt());
        world.Apply(checkpoint);
        Assert.Equal(checkpoint.ComputeWorldHash(), world.Capture().ComputeWorldHash());
    }

    [Fact]
    public void ApplyRestoresSharedRngIntoAnotherWorld()
    {
        var source = new SimWorldState(rng: new RngStreams(42));
        source.Rng!.Get("herd").NextUInt();
        var checkpoint = SimSnapshotSerializer.Deserialize(SimSnapshotSerializer.Serialize(source.Capture()));

        var replica = new SimWorldState(rng: new RngStreams(42));
        replica.Apply(checkpoint);

        Assert.Equal(source.Rng.Get("herd").NextUInt(), replica.Rng!.Get("herd").NextUInt());
        Assert.Equal(source.Capture().ComputeWorldHash(), replica.Capture().ComputeWorldHash());
    }

    [Fact]
    public void ApplyRejectsRngStateOfAnotherRunAndKeepsTheWorld()
    {
        var other = new SimWorldState(rng: new RngStreams(7));
        other.Rng!.Get("herd").NextUInt();
        var foreign = other.Capture();
        var world = new SimWorldState(5, new RngStreams(42));
        world.AddPig(new PigSnapshot(1, Vector3.One, Vector3.Zero, 3));
        ulong before = world.Capture().ComputeWorldHash();

        Assert.Throws<FormatException>(() => world.Apply(foreign));
        Assert.Equal(before, world.Capture().ComputeWorldHash());
    }

    [Fact]
    public void RngSectionKeyIsReservedWhenTheWorldOwnsRng()
    {
        var world = new SimWorldState(rng: new RngStreams(42));
        Assert.Throws<ArgumentException>(() => world.SetPrivateState(SimWorldState.RngSectionKey, new byte[] { 1 }));
        Assert.Throws<ArgumentException>(() => world.RemovePrivateState(SimWorldState.RngSectionKey));
    }

    [Fact]
    public void ApplyRejectsSnapshotWithoutRngForWorldWithRngAndKeepsTheWorld()
    {
        var snapshot = new SimWorldState().Capture();
        var world = new SimWorldState(5, new RngStreams(42));
        world.Rng!.Get("herd").NextUInt();
        ulong before = world.Capture().ComputeWorldHash();

        Assert.Throws<ArgumentException>(() => world.Apply(snapshot));
        Assert.Equal(before, world.Capture().ComputeWorldHash());
    }

    [Fact]
    public void ApplyRejectsRngSectionForWorldWithoutRng()
    {
        var source = new SimWorldState(rng: new RngStreams(42));
        var world = new SimWorldState(5);
        ulong before = world.Capture().ComputeWorldHash();

        Assert.Throws<ArgumentException>(() => world.Apply(source.Capture()));
        Assert.Equal(before, world.Capture().ComputeWorldHash());
        Assert.Throws<ArgumentException>(() => world.SetPrivateState(SimWorldState.RngSectionKey, new byte[] { 1 }));
    }

    [Fact]
    public void BeginTickRefusesToPassTheTickLimitAndKeepsEvents()
    {
        var world = new SimWorldState(long.MaxValue);
        world.Emit(new SimEvent(SimEventKind.DoorChanged, 3, "door.closed"));
        ulong before = world.Capture().ComputeWorldHash();

        Assert.Throws<InvalidOperationException>(() => world.BeginTick());
        Assert.Equal(long.MaxValue, world.Tick);
        Assert.Equal(before, world.Capture().ComputeWorldHash());
    }

    [Fact]
    public void ApplyDropsControllersAndScheduledChangesOfRemovedPigs()
    {
        var world = new SnapshotTestWorld();
        var onlyOwned = new SimSnapshot(0, [new PigSnapshot(SnapshotTestWorld.OwnedPig, Vector3.Zero, Vector3.Zero, 7)]);
        var ai = new FixedController(ControllerKind.Ai, 1, 0);
        Assert.True(world.Assignments.TryScheduleControllerChange(1, SnapshotTestWorld.OtherPig, 0, ai));

        world.State.Apply(onlyOwned);
        world.Assignments.Bind(SnapshotTestWorld.OwnedPig, new FixedController(ControllerKind.Local, 0, 1, 1));

        Assert.Throws<KeyNotFoundException>(() => world.Assignments.GetController(SnapshotTestWorld.OtherPig));
        Assert.False(world.Assignments.TryScheduleControllerChange(2, SnapshotTestWorld.OtherPig, 0, ai));
        var queue = new CommandQueue();
        Assert.Equal(1, world.Assignments.BeginTick());
        world.Assignments.CollectCommands(queue);
        var drained = new List<SimCommand>();
        queue.DrainThrough(1, drained);
        Assert.Equal(0, Assert.Single(drained).PlayerSlot);
        Assert.Equal(1, world.State.PigCount);
    }

    [Fact]
    public void ApplyRequiresRebindingEvenForKeptPigs()
    {
        var world = new SnapshotTestWorld();
        world.State.Apply(world.Capture());

        Assert.Throws<KeyNotFoundException>(() => world.Assignments.GetController(SnapshotTestWorld.OwnedPig));
        var queue = new CommandQueue();
        world.Assignments.BeginTick();
        world.Assignments.CollectCommands(queue);
        var drained = new List<SimCommand>();
        queue.DrainThrough(1, drained);
        Assert.Empty(drained);
    }

    [Fact]
    public void ReplayAtTheLastTickDoesNotOverflow()
    {
        var pig = new PigSnapshot(1, new Vector3(1, 2, 3), Vector3.UnitX, 7);
        var prediction = new SimPigPrediction(new ThrowingMotion());
        var last = new SimSnapshot(long.MaxValue, [pig]);
        Assert.Equal(pig, prediction.ReplayOwnedPig(last, pig.Id, long.MaxValue, []));

        var beforeLast = new SimSnapshot(long.MaxValue - 1, [pig]);
        var stepped = new SimPigPrediction(new KinematicMotion())
            .ReplayOwnedPig(beforeLast, pig.Id, long.MaxValue, [new SimCommand(long.MaxValue, 0, 0, 1, 2)]);
        Assert.Equal(new Vector3(3, 2, 3), stepped.Position);
    }

    private sealed class ThrowingMotion : IPigMotion
    {
        public PigSnapshot Step(PigSnapshot pig, long tick, ReadOnlySpan<SimCommand> commands) =>
            throw new InvalidOperationException($"Unexpected step at tick {tick}.");
    }
}
