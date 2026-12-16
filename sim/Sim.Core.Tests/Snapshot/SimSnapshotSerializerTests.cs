using System;
using System.Buffers.Binary;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests.Snapshot;

public sealed class SimSnapshotSerializerTests
{
    /// <summary>Acceptance: snapshot → serialization → apply to a fresh world gives the same hash.</summary>
    [Fact]
    public void SnapshotSerializeApplyRoundTripKeepsTheHash()
    {
        var source = BusyWorld();
        var snapshot = source.Capture();
        ulong hash = snapshot.ComputeWorldHash();
        byte[] bytes = SimSnapshotSerializer.Serialize(snapshot);

        var restored = new SimWorldState(tick: 999);
        restored.AddPig(new PigSnapshot(99, Vector3.One, Vector3.One, 1));
        restored.SetPrivateState("stale", [7]);
        restored.Apply(SimSnapshotSerializer.Deserialize(bytes));
        var again = restored.Capture();

        Assert.Equal(hash, again.ComputeWorldHash());
        Assert.Equal(snapshot.Tick, again.Tick);
        Assert.Equal(snapshot.Pigs, again.Pigs);
        Assert.Equal(snapshot.Events, again.Events);
        foreach (var pig in snapshot.Pigs)
            Assert.Equal(snapshot.GetConfirmedInputTick(pig.Id), again.GetConfirmedInputTick(pig.Id));
        Assert.Equal(
            snapshot.PrivateState.Select(s => (s.Key, s.Data.ToArray())),
            again.PrivateState.Select(s => (s.Key, s.Data.ToArray())));
        Assert.Equal(bytes, SimSnapshotSerializer.Serialize(again));
    }

    [Fact]
    public void AppliedWorldContinuesLikeTheOriginal()
    {
        var original = BusyWorld();
        var copy = new SimWorldState();
        copy.Apply(SimSnapshotSerializer.Deserialize(SimSnapshotSerializer.Serialize(original.Capture())));

        foreach (var world in new[] { original, copy })
        {
            world.BeginTick();
            world.SetKinematics(10, new Vector3(4, 4, 4), Vector3.UnitY);
            world.ConfirmInput(10, world.Tick);
            world.Emit(new SimEvent(SimEventKind.AlarmChanged, 2, "alarm.raised"));
        }

        Assert.Equal(original.Capture().ComputeWorldHash(), copy.Capture().ComputeWorldHash());
    }

    [Fact]
    public void SerializationIsLosslessForFloatBits()
    {
        var negativeZero = new PigSnapshot(1, new Vector3(-0f, float.Epsilon, float.MaxValue), new Vector3(-float.MaxValue, -0f, 1e-30f), 3);
        var snapshot = new SimSnapshot(4, [negativeZero]);
        var back = SimSnapshotSerializer.Deserialize(SimSnapshotSerializer.Serialize(snapshot)).Pigs[0];

        Assert.True(float.IsNegative(back.Position.X));
        Assert.True(float.IsNegative(back.Velocity.Y));
        Assert.Equal(BitConverter.SingleToInt32Bits(float.Epsilon), BitConverter.SingleToInt32Bits(back.Position.Y));
        Assert.Equal(negativeZero, back);
    }

    [Fact]
    public void EmptySnapshotRoundTrips()
    {
        var empty = new SimSnapshot(0, []);
        byte[] bytes = SimSnapshotSerializer.Serialize(empty);
        Assert.Equal(4 + 2 + 8 + 4 + 4 + 4, bytes.Length);
        Assert.Equal(empty.ComputeWorldHash(), SimSnapshotSerializer.Deserialize(bytes).ComputeWorldHash());
    }

    [Fact]
    public void TruncatedOrPaddedInputIsRejected()
    {
        byte[] bytes = SimSnapshotSerializer.Serialize(BusyWorld().Capture());
        for (int length = 0; length < bytes.Length; length++)
            Assert.Throws<FormatException>(() => SimSnapshotSerializer.Deserialize(bytes.AsSpan(0, length)));
        Assert.Throws<FormatException>(() => SimSnapshotSerializer.Deserialize(bytes.Append((byte)0).ToArray()));
    }

    [Fact]
    public void CorruptHeaderAndValuesAreRejected()
    {
        var pig = new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 0);
        byte[] bytes = SimSnapshotSerializer.Serialize(new SimSnapshot(2, [pig], confirmedInputTicks: [(1, 2L)]));
        const int pigStart = 4 + 2 + 8 + 4;

        AssertRejected(b => b[0] = (byte)'X');
        AssertRejected(b => BinaryPrimitives.WriteUInt16LittleEndian(b.AsSpan(4), 2));
        AssertRejected(b => BinaryPrimitives.WriteInt32LittleEndian(b.AsSpan(pigStart - 4), -1));
        AssertRejected(b => BinaryPrimitives.WriteInt32LittleEndian(b.AsSpan(pigStart - 4), int.MaxValue));
        AssertRejected(b => BinaryPrimitives.WriteInt32LittleEndian(b.AsSpan(pigStart + 4), 0x7FC0_0000));
        AssertRejected(b => BinaryPrimitives.WriteInt32LittleEndian(b.AsSpan(pigStart + 16), 0x7F80_0000));
        AssertRejected(b => b[pigStart + 36] = 2);
        AssertRejected(b => BinaryPrimitives.WriteInt64LittleEndian(b.AsSpan(pigStart + 37), 3));

        byte[] withEvent = SimSnapshotSerializer.Serialize(
            new SimSnapshot(2, [pig], [new SimEvent(SimEventKind.DoorChanged, 1, "d")]));
        int eventStart = pigStart + 37 + 4;
        var badKind = withEvent.ToArray();
        BinaryPrimitives.WriteInt32LittleEndian(badKind.AsSpan(eventStart), 77);
        Assert.Throws<FormatException>(() => SimSnapshotSerializer.Deserialize(badKind));
        var badUtf8 = withEvent.ToArray();
        badUtf8[eventStart + 12] = 0xFF;
        Assert.Throws<FormatException>(() => SimSnapshotSerializer.Deserialize(badUtf8));
        var emptyDetail = withEvent.Take(eventStart + 8).Concat(new byte[] { 0, 0, 0, 0 }).Concat(new byte[4]).ToArray();
        Assert.Throws<FormatException>(() => SimSnapshotSerializer.Deserialize(emptyDetail));

        void AssertRejected(Action<byte[]> corrupt)
        {
            var copy = bytes.ToArray();
            corrupt(copy);
            Assert.Throws<FormatException>(() => SimSnapshotSerializer.Deserialize(copy));
        }
    }

    private static SimWorldState BusyWorld()
    {
        var world = new SimWorldState(tick: 40);
        world.AddPig(new PigSnapshot(11, new Vector3(17, -19, 23), new Vector3(-29, 31, 0.5f), 0));
        world.AddPig(new PigSnapshot(10, new Vector3(-0f, 3, 5), new Vector3(7, 11, 13), 7));
        world.AddPig(new PigSnapshot(12, new Vector3(1e-20f, 0, 0), Vector3.Zero, ulong.MaxValue));
        world.BeginTick();
        world.ConfirmInput(10, 39);
        world.ConfirmInput(12, 41);
        world.Emit(new SimEvent(SimEventKind.PigDied, 11, "death.caught"));
        world.Emit(new SimEvent(SimEventKind.VoteChanged, 6, "vote.passed.ёлка"));
        world.SetPrivateState("rng.humans", [9, 8, 7]);
        world.SetPrivateState("rng.herd", Enumerable.Range(0, 300).Select(i => (byte)i).ToArray());
        world.SetPrivateState("noise", []);
        return world;
    }
}
