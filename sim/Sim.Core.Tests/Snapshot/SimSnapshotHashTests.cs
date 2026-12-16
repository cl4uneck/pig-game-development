using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests.Snapshot;

public sealed class SimSnapshotHashTests
{
    private static readonly SimEvent[] BaseEvents =
    [
        new(SimEventKind.DoorChanged, 3, "door.open"),
        new(SimEventKind.PigCaught, 11, "caught.farmer"),
    ];

    /// <summary>Every field of every pig, through every way it can change: large steps, one ULP, sign flips.</summary>
    [Fact]
    public void ChangingAnyFieldOfAnyPigChangesTheHash()
    {
        var pigs = Pigs();
        ulong baseline = Create(pigs).ComputeWorldHash();
        var seen = new HashSet<ulong> { baseline };
        int variants = 0;

        for (int i = 0; i < pigs.Length; i++)
        {
            var pig = pigs[i];
            foreach (int id in new[] { pig.Id + 1000, pig.Id - 1000, ~pig.Id })
                Check(i, new PigSnapshot(id, pig.Position, pig.Velocity, pig.ControllerPeerId));
            foreach (ulong peer in new[] { pig.ControllerPeerId + 1, pig.ControllerPeerId ^ (1UL << 63), 0UL, ulong.MaxValue })
            {
                if (peer != pig.ControllerPeerId)
                    Check(i, new PigSnapshot(pig.Id, pig.Position, pig.Velocity, peer));
            }

            for (int component = 0; component < 3; component++)
            {
                foreach (var change in FloatChanges())
                {
                    Check(i, new PigSnapshot(pig.Id, change(pig.Position, component), pig.Velocity, pig.ControllerPeerId));
                    Check(i, new PigSnapshot(pig.Id, pig.Position, change(pig.Velocity, component), pig.ControllerPeerId));
                }
            }
        }

        Assert.True(variants >= 2 * (3 + 3 + 3 * 2 * FloatChanges().Length));

        void Check(int index, PigSnapshot changed)
        {
            var modified = pigs.ToArray();
            modified[index] = changed;
            // Confirmed input follows the pig, so an ID change alters only the ID field.
            var confirmed = Confirmed.Select(c => c.PigId == pigs[index].Id ? (changed.Id, c.InputTick) : c);
            ulong hash = new SimSnapshot(10, modified, BaseEvents, confirmed, Sections()).ComputeWorldHash();
            Assert.NotEqual(baseline, hash);
            Assert.True(seen.Add(hash), $"Hash collision for {changed.Id} {changed.Position} {changed.Velocity}");
            variants++;
        }
    }

    [Fact]
    public void ChangingConfirmedInputTickChangesTheHash()
    {
        ulong baseline = Create(Pigs()).ComputeWorldHash();
        Assert.NotEqual(baseline, new SimSnapshot(10, Pigs(), BaseEvents, [], Sections()).ComputeWorldHash());
        Assert.NotEqual(baseline, new SimSnapshot(10, Pigs(), BaseEvents, [(10, 9L)], Sections()).ComputeWorldHash());
        Assert.NotEqual(baseline, new SimSnapshot(10, Pigs(), BaseEvents, [(11, 8L)], Sections()).ComputeWorldHash());
        Assert.NotEqual(
            new SimSnapshot(10, Pigs(), BaseEvents, [(10, 8L)], Sections()).ComputeWorldHash(),
            new SimSnapshot(10, Pigs(), BaseEvents, [(11, 8L)], Sections()).ComputeWorldHash());
    }

    [Fact]
    public void TickEventsAndPrivateStateAreHashed()
    {
        ulong baseline = Create(Pigs()).ComputeWorldHash();
        var others = new[]
        {
            new SimSnapshot(11, Pigs(), BaseEvents, Confirmed, Sections()),
            new SimSnapshot(10, Pigs(), BaseEvents.Reverse(), Confirmed, Sections()),
            new SimSnapshot(10, Pigs(), BaseEvents.Take(1), Confirmed, Sections()),
            new SimSnapshot(10, Pigs(), [BaseEvents[0], new(SimEventKind.PigDied, 11, "caught.farmer")], Confirmed, Sections()),
            new SimSnapshot(10, Pigs(), [BaseEvents[0], new(SimEventKind.PigCaught, 12, "caught.farmer")], Confirmed, Sections()),
            new SimSnapshot(10, Pigs(), [BaseEvents[0], new(SimEventKind.PigCaught, 11, "caught.dog")], Confirmed, Sections()),
            new SimSnapshot(10, Pigs(), BaseEvents, Confirmed, []),
            new SimSnapshot(10, Pigs(), BaseEvents, Confirmed, [new("rng.herd", [1, 2, 3, 5])]),
            new SimSnapshot(10, Pigs(), BaseEvents, Confirmed, [new("rng.herd", [1, 2, 3]), new("rng.humans", [8])]),
            new SimSnapshot(10, Pigs(), BaseEvents, Confirmed, [new("rng.herd", [1, 2]), new("rng.humans", [3, 9])]),
            new SimSnapshot(10, Pigs(), BaseEvents, Confirmed, [new("rng.herd", [1, 2, 3]), new("rng.humanz", [9])]),
            new SimSnapshot(10, Pigs().Take(1), BaseEvents, Confirmed.Take(1), Sections()),
        };

        var hashes = others.Select(s => s.ComputeWorldHash()).Append(baseline).ToArray();
        Assert.Equal(hashes.Length, hashes.Distinct().Count());
    }

    [Fact]
    public void InputOrderOfPigsAndSectionsDoesNotChangeTheHash()
    {
        var a = Create(Pigs());
        var b = new SimSnapshot(10, Pigs().Reverse(), BaseEvents, Confirmed.Reverse(), Sections().Reverse());
        Assert.Equal(a.ComputeWorldHash(), b.ComputeWorldHash());
        Assert.Equal(new[] { 10, 11 }, b.Pigs.Select(p => p.Id));
        Assert.Equal(new[] { "rng.herd", "rng.humans" }, b.PrivateState.Select(s => s.Key));
    }

    [Fact]
    public void NegativeZeroHashesLikePositiveZero()
    {
        var positive = new PigSnapshot(1, new Vector3(0f, 2f, 0f), new Vector3(0f, 0f, 3f), 5);
        var negative = new PigSnapshot(1, new Vector3(-0f, 2f, -0f), new Vector3(-0f, -0f, 3f), 5);
        Assert.True(float.IsNegative(negative.Position.X));
        Assert.Equal(positive, negative);
        Assert.Equal(new SimSnapshot(1, [positive]).ComputeWorldHash(), new SimSnapshot(1, [negative]).ComputeWorldHash());
    }

    [Theory]
    [InlineData(float.NaN)]
    [InlineData(float.PositiveInfinity)]
    [InlineData(float.NegativeInfinity)]
    public void NonFinitePigStateIsRejected(float bad)
    {
        var nanPayload = BitConverter.Int32BitsToSingle(0x7FC0_0001);
        foreach (var value in new[] { bad, float.IsNaN(bad) ? nanPayload : bad })
        {
            Assert.Throws<ArgumentException>(() => new SimSnapshot(1, [new PigSnapshot(1, new Vector3(0, value, 0), Vector3.Zero, 0)]));
            Assert.Throws<ArgumentException>(() => new SimSnapshot(1, [new PigSnapshot(1, Vector3.Zero, new Vector3(0, 0, value), 0)]));

            var world = new SimWorldState();
            Assert.Throws<ArgumentException>(() => world.AddPig(new PigSnapshot(1, new Vector3(value, 0, 0), Vector3.Zero, 0)));
            world.AddPig(new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 0));
            Assert.Throws<ArgumentException>(() => world.SetKinematics(1, Vector3.Zero, new Vector3(value, 0, 0)));
        }
    }

    [Fact]
    public void DefaultAndInvalidEventsAreRejected()
    {
        var pigs = Pigs();
        Assert.Throws<ArgumentException>(() => new SimSnapshot(1, pigs, [default(SimEvent)]));
        Assert.Throws<ArgumentException>(() => new SimSnapshot(1, pigs, [new SimEvent(SimEventKind.DoorChanged, 1, "")]));
        Assert.Throws<ArgumentException>(() => new SimSnapshot(1, pigs, [new SimEvent((SimEventKind)99, 1, "x")]));
        Assert.Throws<ArgumentException>(() => new SimSnapshot(1, pigs, [new SimEvent(SimEventKind.DoorChanged, 1, "bad\ud800")]));
        Assert.Throws<ArgumentException>(() => new SimWorldState().Emit(default));
    }

    [Fact]
    public void InvalidSnapshotShapesAreRejected()
    {
        var pig = new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 0);
        Assert.Throws<ArgumentOutOfRangeException>(() => new SimSnapshot(-1, [pig]));
        Assert.Throws<ArgumentException>(() => new SimSnapshot(1, [pig, pig]));
        Assert.Throws<ArgumentException>(() => new SimSnapshot(1, [pig], confirmedInputTicks: [(2, 1L)]));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SimSnapshot(1, [pig], confirmedInputTicks: [(1, 2L)]));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SimSnapshot(1, [pig], confirmedInputTicks: [(1, -1L)]));
        Assert.Throws<ArgumentException>(() => new SimSnapshot(1, [pig], confirmedInputTicks: [(1, 1L), (1, 0L)]));
        Assert.Throws<ArgumentException>(() => new SimSnapshot(1, [pig], privateState: [default(SimStateSection)]));
        Assert.Throws<ArgumentException>(() => new SimSnapshot(1, [pig], privateState: [new("a", [1]), new("a", [2])]));
        Assert.Throws<ArgumentNullException>(() => new SimStateSection(null!, [1]));
        Assert.Throws<KeyNotFoundException>(() => new SimSnapshot(1, [pig]).GetConfirmedInputTick(2));
    }

    [Fact]
    public void SnapshotIsIsolatedFromItsSources()
    {
        var pigs = Pigs();
        var events = BaseEvents.ToArray();
        byte[] rng = [1, 2, 3];
        var snapshot = new SimSnapshot(10, pigs, events, Confirmed, [new SimStateSection("rng.herd", rng)]);
        ulong hash = snapshot.ComputeWorldHash();

        pigs[0] = new PigSnapshot(10, Vector3.One, Vector3.One, 1);
        events[0] = new SimEvent(SimEventKind.AlarmChanged, 1, "alarm.raised");
        rng[0] = 42;

        Assert.Equal(hash, snapshot.ComputeWorldHash());
        Assert.Throws<NotSupportedException>(() => ((IList<PigSnapshot>)snapshot.Pigs)[0] = pigs[0]);
    }

    /// <summary>Pins format v1 of the hash: a change here is a K-snapshot contract change.</summary>
    [Fact]
    public void HashOfReferenceSnapshotIsPinned()
    {
        Assert.Equal(0x19ACC8CDDDD3197FUL, Create(Pigs()).ComputeWorldHash());
    }

    private static SimSnapshot Create(IEnumerable<PigSnapshot> pigs) =>
        new(10, pigs, BaseEvents, Confirmed, Sections());

    private static readonly (int PigId, long InputTick)[] Confirmed = [(10, 8L)];

    private static SimStateSection[] Sections() =>
        [new("rng.herd", [1, 2, 3]), new("rng.humans", [9])];

    private static Func<Vector3, int, Vector3>[] FloatChanges() =>
    [
        (v, c) => With(v, c, Get(v, c) + 1f),
        (v, c) => With(v, c, MathF.BitIncrement(Get(v, c))),
        (v, c) => With(v, c, MathF.BitDecrement(Get(v, c))),
        (v, c) => With(v, c, -Get(v, c)),
    ];

    private static float Get(Vector3 v, int c) => c switch { 0 => v.X, 1 => v.Y, _ => v.Z };

    private static Vector3 With(Vector3 v, int c, float value) => c switch
    {
        0 => new Vector3(value, v.Y, v.Z),
        1 => new Vector3(v.X, value, v.Z),
        _ => new Vector3(v.X, v.Y, value),
    };

    private static PigSnapshot[] Pigs() =>
    [
        new(10, new Vector3(2, 3, 5), new Vector3(7, 11, 13), 7),
        new(11, new Vector3(17, -19, 23), new Vector3(-29, 31, 0.5f), 0),
    ];
}
