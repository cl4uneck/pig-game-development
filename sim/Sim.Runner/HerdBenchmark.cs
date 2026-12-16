using System;
using System.Diagnostics;
using System.Numerics;
using Sim.Core;
using Sim.Core.Herd;

namespace Sim.Runner;

internal sealed class HerdBenchmark
{
    internal const int PigCount = 100;
    private const int GroupCount = 5;
    private readonly HerdSimulation _herd;
    private readonly Vector3[] _players = [new(12, 0, 10), new(30, 0, 30)];

    private HerdBenchmark(ulong seed)
    {
        var grid = new int[48, 40];
        for (int z = 0; z < 40; z++)
            if (z % 8 is < 3 or > 5) grid[22, z] = -1;
        _herd = new HerdSimulation(new GridWorldQuery(grid), HerdTunables.Default);
        Pcg32 rng = RngStreams.Create(seed, "herd.bench");
        for (int id = 0; id < PigCount; id++)
        {
            int group = id % GroupCount;
            var position = new Vector3(1 + rng.NextFloat01() * 6, 0, group * 8 + 1 + rng.NextFloat01() * 6);
            _herd.AddPig(position, group, rng.NextInt(1000), 0);
        }
        for (int group = 0; group < GroupCount; group++)
            if (!_herd.SetGroupGoal(group, new Vector3(46.5f, 0, group * 8 + 4.5f)))
                throw new InvalidOperationException("Unreachable benchmark goal");
    }

    public static void WarmUp() => Measure(0, 1, 60 * SimTick.Hz);

    public static SampledRun Measure(ulong seed, int repeatIndex, int ticks)
    {
        var world = new HerdBenchmark(seed);
        StateHash initial = world.Checkpoint();
        var samples = new long[ticks];

        long runStart = Stopwatch.GetTimestamp();
        for (int i = 0; i < samples.Length; i++)
        {
            long tickStart = Stopwatch.GetTimestamp();
            world._herd.Step(world._players, nearRadius: 8);
            samples[i] = Stopwatch.GetTimestamp() - tickStart;
        }
        long elapsed = Stopwatch.GetTimestamp() - runStart;

        return new SampledRun(seed, repeatIndex, ticks, [initial, world.Checkpoint()],
            samples, elapsed, Performance.Calculate(samples, elapsed));
    }

    private StateHash Checkpoint() => StateHash.Create((int)_herd.Tick, _herd.StateHash());
}
