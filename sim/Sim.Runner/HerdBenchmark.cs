using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Diagnostics;
using System.Numerics;
using Sim.Core;

namespace Sim.Runner;

internal sealed class HerdBenchmark
{
    internal const int PigCount = 100;
    private const float NeighborRadius = 3.0f;
    private const float SeparationRadius = 1.0f;
    private const float SpeedLimit = 3.0f;
    private const float TickSeconds = (float)SimTick.SecondsPerTick;

    private readonly SimTick _tick = new();
    private readonly Dictionary<(int X, int Y), int> _cellHeads = new(PigCount);
    private readonly int[] _nextInCell = new int[PigCount];
    private Pig[] _pigs = new Pig[PigCount];
    private Pig[] _next = new Pig[PigCount];

    private readonly record struct Pig(Vector2 Position, Vector2 Velocity);

    private HerdBenchmark(ulong seed)
    {
        Pcg32 rng = RngStreams.Create(seed, "herd.bench");
        for (int id = 0; id < PigCount; id++)
        {
            var position = new Vector2(rng.NextFloat01() * 24 - 12, rng.NextFloat01() * 24 - 12);
            var velocity = new Vector2(rng.NextFloat01() * 2 - 1, rng.NextFloat01() * 2 - 1);
            _pigs[id] = new Pig(position, velocity);
        }
    }

    public static void WarmUp() => Measure(0, 1, 128);

    public static SampledRun Measure(ulong seed, int repeatIndex, int ticks)
    {
        var world = new HerdBenchmark(seed);
        StateHash initial = world.Checkpoint();
        var samples = new long[ticks];

        long runStart = Stopwatch.GetTimestamp();
        for (int i = 0; i < samples.Length; i++)
        {
            long tickStart = Stopwatch.GetTimestamp();
            world.Step();
            samples[i] = Stopwatch.GetTimestamp() - tickStart;
        }
        long elapsed = Stopwatch.GetTimestamp() - runStart;

        return new SampledRun(seed, repeatIndex, ticks, [initial, world.Checkpoint()],
            samples, elapsed, Performance.Calculate(samples, elapsed));
    }

    private void Step()
    {
        _cellHeads.Clear();
        for (int id = 0; id < PigCount; id++)
        {
            var cell = CellOf(_pigs[id].Position);
            _nextInCell[id] = _cellHeads.GetValueOrDefault(cell, -1);
            _cellHeads[cell] = id;
        }

        // Every pig reads the previous tick, so updates cannot affect later neighbors in this tick.
        for (int id = 0; id < PigCount; id++)
            _next[id] = Move(id);

        (_pigs, _next) = (_next, _pigs);
        _tick.Advance();
    }

    private Pig Move(int id)
    {
        Pig pig = _pigs[id];
        var cell = CellOf(pig.Position);
        Vector2 cohesion = Vector2.Zero;
        Vector2 alignment = Vector2.Zero;
        Vector2 separation = Vector2.Zero;
        int neighbors = 0;

        for (int y = cell.Y - 1; y <= cell.Y + 1; y++)
        for (int x = cell.X - 1; x <= cell.X + 1; x++)
        {
            for (int other = _cellHeads.GetValueOrDefault((x, y), -1); other >= 0; other = _nextInCell[other])
            {
                if (other == id)
                    continue;
                Pig neighbor = _pigs[other];
                Vector2 offset = neighbor.Position - pig.Position;
                float squaredDistance = offset.LengthSquared();
                if (squaredDistance >= NeighborRadius * NeighborRadius)
                    continue;
                cohesion += offset;
                alignment += neighbor.Velocity - pig.Velocity;
                if (squaredDistance < SeparationRadius * SeparationRadius)
                    separation -= offset * (1 - squaredDistance / (SeparationRadius * SeparationRadius));
                neighbors++;
            }
        }

        Vector2 pen = Vector2.Clamp(pig.Position, new Vector2(-10), new Vector2(10));
        Vector2 steering = (pen - pig.Position) * 2 + separation * 4;
        if (neighbors > 0)
            steering += (cohesion * 0.6f + alignment) / neighbors;

        Vector2 velocity = pig.Velocity + steering * TickSeconds;
        if (velocity.LengthSquared() > SpeedLimit * SpeedLimit)
            velocity *= SpeedLimit / velocity.Length();

        return new Pig(pig.Position + velocity * TickSeconds, velocity);
    }

    private static (int X, int Y) CellOf(Vector2 position) =>
        ((int)MathF.Floor(position.X / NeighborRadius), (int)MathF.Floor(position.Y / NeighborRadius));

    private StateHash Checkpoint()
    {
        Span<byte> bytes = stackalloc byte[16];
        BinaryPrimitives.WriteInt64LittleEndian(bytes, _tick.Current);
        ulong hash = StableHash.Fnv1a64(bytes[..sizeof(long)]);
        foreach (Pig pig in _pigs)
        {
            BinaryPrimitives.WriteSingleLittleEndian(bytes, pig.Position.X);
            BinaryPrimitives.WriteSingleLittleEndian(bytes[4..], pig.Position.Y);
            BinaryPrimitives.WriteSingleLittleEndian(bytes[8..], pig.Velocity.X);
            BinaryPrimitives.WriteSingleLittleEndian(bytes[12..], pig.Velocity.Y);
            hash = StableHash.Fnv1a64(bytes, hash);
        }
        return StateHash.Create((int)_tick.Current, hash);
    }
}
