using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;

namespace Sim.Core.Tests.Contracts;

internal class SnapshotFixture : ISimSnapshot
{
    private readonly Dictionary<int, long?> _confirmedInputTicks;

    public SnapshotFixture(
        long tick,
        IEnumerable<PigSnapshot> pigs,
        IEnumerable<SimEvent>? events = null,
        Dictionary<int, long?>? confirmedInputTicks = null)
    {
        Tick = tick;
        Pigs = Array.AsReadOnly(pigs.OrderBy(pig => pig.Id).ToArray());
        Events = Array.AsReadOnly(events?.ToArray() ?? Array.Empty<SimEvent>());
        _confirmedInputTicks = confirmedInputTicks == null
            ? Pigs.ToDictionary(pig => pig.Id, _ => (long?)null)
            : new Dictionary<int, long?>(confirmedInputTicks);
    }

    public long Tick { get; }
    public IReadOnlyList<PigSnapshot> Pigs { get; }
    public IReadOnlyList<SimEvent> Events { get; }

    public long? GetConfirmedInputTick(int pigId) => _confirmedInputTicks[pigId];

    public virtual ulong ComputeWorldHash() => HashWorld(includeVelocity: true);

    protected ulong HashWorld(bool includeVelocity)
    {
        using var buffer = new MemoryStream();
        using var writer = new BinaryWriter(buffer);
        writer.Write(Tick);
        writer.Write(Pigs.Count);
        foreach (var pig in Pigs)
        {
            writer.Write(pig.Id);
            WriteVector(pig.Position);
            if (includeVelocity) WriteVector(pig.Velocity);
            writer.Write(pig.ControllerPeerId);
        }

        return StableHash.Fnv1a64(buffer.ToArray());

        void WriteVector(Vector3 value)
        {
            writer.Write(value.X);
            writer.Write(value.Y);
            writer.Write(value.Z);
        }
    }
}

internal sealed class MissingVelocitySnapshot(long tick, IEnumerable<PigSnapshot> pigs)
    : SnapshotFixture(tick, pigs)
{
    public override ulong ComputeWorldHash() => HashWorld(includeVelocity: false);
}

internal class PigPredictionFixture : ISimPigPrediction
{
    private readonly RngStreams _streams = new(42);

    public uint DrawSharedHerdValue() => _streams.Get("herd").NextUInt();

    public virtual PigSnapshot ReplayOwnedPig(
        ISimSnapshot snapshot, int pigId, long throughTick, IReadOnlyList<SimCommand> commands)
    {
        var pig = snapshot.Pigs.Single(candidate => candidate.Id == pigId);
        var position = pig.Position;
        var velocity = pig.Velocity;
        int nextCommand = 0;
        for (long tick = snapshot.Tick; tick < throughTick;)
        {
            tick++;
            while (nextCommand < commands.Count && commands[nextCommand].Tick == tick)
            {
                velocity = new Vector3(commands[nextCommand++].Arg0, 0, 0);
            }

            position += velocity;
        }

        return new PigSnapshot(pigId, position, velocity, pig.ControllerPeerId);
    }
}

internal sealed class SharedRngPrediction : PigPredictionFixture
{
    public override PigSnapshot ReplayOwnedPig(
        ISimSnapshot snapshot, int pigId, long throughTick, IReadOnlyList<SimCommand> commands)
    {
        DrawSharedHerdValue();
        return base.ReplayOwnedPig(snapshot, pigId, throughTick, commands);
    }
}
