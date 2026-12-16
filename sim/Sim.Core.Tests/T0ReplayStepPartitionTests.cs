using System;
using System.Collections.Generic;
using System.Linq;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests
{
    public class T0ReplayStepPartitionTests
    {
        private const ulong Seed = 42;
        private static readonly int[] Checkpoints =
            { 0, 9, 10, 11, 19, 20, 21, 3599, 3600, 3601, 4499, 4500, 4501, 9000 };
        private static readonly int[][] Partitions =
            { new[] { 1 }, new[] { 2, 7, 31, 113 }, new[] { int.MaxValue } };
        private readonly ITestOutputHelper _output;

        public T0ReplayStepPartitionTests(ITestOutputHelper output) => _output = output;

        [Theory]
        [InlineData(SiblingModel.Accumulator)]
        [InlineData(SiblingModel.FullSimulation)]
        public void SameJournalReplaysAcrossStepPartitions(SiblingModel model)
        {
            var config = new T0Config(siblings: 7, model: model);
            T0Session source = T0Content.Session(Seed, config);
            T0World initial = source.Load(T0Content.StageId);
            LayoutDescriptor descriptor = source.Layout!;
            var journal = Journal(initial);
            Snapshot[] baseline = Replay(descriptor, config, journal, Partitions[0]);

            foreach (int[] partition in Partitions.Skip(1))
            {
                Snapshot[] replay = Replay(descriptor, config, journal, partition);
                for (int i = 0; i < Checkpoints.Length; i++)
                {
                    Assert.Equal(baseline[i].Hash, replay[i].Hash);
                    AssertOutcomesEqual(baseline[i], replay[i]);
                }
            }

            // MoveTo is pending at 9 and takes effect on the final tick of Step(... -> 10).
            Assert.False(At(baseline, 9).Pigs[0].Moving);
            Assert.Equal(0L, At(baseline, 9).Pigs[0].Moved);
            Assert.True(At(baseline, 10).Pigs[0].Moving);
            Assert.True(At(baseline, 10).Pigs[0].Moved > 0);
            Assert.True(At(baseline, 19).Pigs[0].Moving);
            Assert.False(At(baseline, 20).Pigs[0].Moving);
            Assert.True(At(baseline, 21).Pigs[0].Moving);
            Assert.Equal(At(baseline, 19).Pigs[0].Moved, At(baseline, 20).Pigs[0].Moved);

            T0KeyPoint feeder = initial.Map.Feeders[0];
            var arrived = At(baseline, 3599).Pigs[0];
            Assert.Equal((feeder.X, feeder.Z), (arrived.X, arrived.Z));
            Assert.False(arrived.Moving);
            Assert.Equal(0, arrived.Meals);
            Assert.Equal(arrived.Weight + config.FeedGainKg, At(baseline, 3600).Pigs[0].Weight);
            Assert.Equal(1, At(baseline, 3600).Pigs[0].Meals);
            Assert.Equal(1, At(baseline, 3601).Pigs[0].Meals);
            Assert.Equal(At(baseline, 3600).Rejected + 1, At(baseline, 3601).Rejected);
            Assert.Equal(1, At(baseline, 4499).Pigs[0].Meals);
            Assert.Equal(2, At(baseline, 4500).Pigs[0].Meals);
            Assert.Contains(feeder.Id, At(baseline, 4500).Route);
            Assert.True(At(baseline, 9000).Escaped);
            Assert.Equal(0, At(baseline, 9000).Unreachable);
        }

        [Theory]
        [InlineData(SiblingModel.Accumulator)]
        [InlineData(SiblingModel.FullSimulation)]
        public void MovingEffectiveCommandOneTickIsDetectedAtExpectedCheckpoints(SiblingModel model)
        {
            var config = new T0Config(siblings: 7, model: model);
            T0Session source = T0Content.Session(Seed, config);
            T0World initial = source.Load(T0Content.StageId);
            var journal = Journal(initial);
            var changed = journal.ToArray();
            var first = changed[0];
            changed[0] = (first.Tick + 1, first.Kind, first.X, first.Z);
            Snapshot[] baseline = Replay(source.Layout!, config, journal, Partitions[0]);
            Snapshot[] shifted = Replay(source.Layout!, config, changed, Partitions[2]);
            int hashDifference = Array.FindIndex(Checkpoints,
                tick => At(baseline, tick).Hash != At(shifted, tick).Hash);
            int movementDifference = Array.FindIndex(Checkpoints,
                tick => At(baseline, tick).Pigs[0].Moved != At(shifted, tick).Pigs[0].Moved);
            Assert.True(hashDifference >= 0, "Changed journal must change a checkpoint hash.");
            Assert.True(movementDifference >= 0, "Changed MoveTo tick must change movement.");
            _output.WriteLine($"Negative control: seed={Seed}, model={model}, MoveTo 10 -> 11, " +
                $"first hash difference tick={Checkpoints[hashDifference]}, " +
                $"first movement difference tick={Checkpoints[movementDifference]}");
            // Pending command timestamps belong to the hash before execution.
            Assert.Equal(0, Checkpoints[hashDifference]);
            Assert.Equal(10, Checkpoints[movementDifference]);
            Assert.False(At(shifted, 10).Pigs[0].Moving);
            Assert.True(At(shifted, 11).Pigs[0].Moving);
        }

        private static (long Tick, int Kind, int X, int Z)[] Journal(T0World world)
        {
            T0KeyPoint feeder = world.Map.Feeders[0];
            T0KeyPoint exit = world.Map.Exits[0];
            return new[]
            {
                (10L, T0CommandKind.MoveTo, feeder.X, feeder.Z),
                (20L, T0CommandKind.Stop, 0, 0),
                (21L, T0CommandKind.MoveTo, feeder.X, feeder.Z),
                (3600L, T0CommandKind.Eat, 0, 0),
                (3601L, T0CommandKind.Eat, 0, 0),
                (4500L, T0CommandKind.Eat, 0, 0),
                (4501L, T0CommandKind.MoveTo, exit.X, exit.Z)
            };
        }

        private Snapshot[] Replay(LayoutDescriptor descriptor, T0Config config,
            IEnumerable<(long Tick, int Kind, int X, int Z)> journal, int[] partition)
        {
            var session = new T0Session(new[] { T0Content.Stage }, config);
            T0World world = session.Load(descriptor);
            Assert.Equal(Seed, session.Seed);
            Assert.Equal(StableHash.Mix64(StableHash.Fnv1a64(descriptor.CanonicalBytes())), world.Map.LayoutHash);
            foreach (var command in journal)
                Assert.True(session.Input(1, command.Tick,
                    new[] { (command.Kind, command.X, command.Z) }));

            var snapshots = new List<Snapshot>();
            int stepIndex = 0;
            foreach (int checkpoint in Checkpoints)
            {
                while (world.Tick < checkpoint)
                {
                    int n = (int)Math.Min(checkpoint - world.Tick, partition[stepIndex++ % partition.Length]);
                    Assert.Equal(world.Tick + n, session.Step(n));
                }
                snapshots.Add(new Snapshot(world));
            }
            _output.WriteLine($"seed={Seed}, model={config.Model}, step pattern=[{string.Join(",", partition)}], " +
                $"checkpoints=[{string.Join(",", Checkpoints)}], hashes=[{string.Join(",", snapshots.Select(s => s.Hash.ToString("x16")))}]");
            return snapshots.ToArray();
        }

        private static Snapshot At(Snapshot[] snapshots, int tick) => snapshots[Array.IndexOf(Checkpoints, tick)];

        private static void AssertOutcomesEqual(Snapshot expected, Snapshot actual)
        {
            Assert.Equal(expected.Tick, actual.Tick);
            Assert.Equal(expected.Pigs, actual.Pigs);
            Assert.Equal(expected.Route, actual.Route);
            Assert.Equal(expected.Escaped, actual.Escaped);
            Assert.Equal(expected.Unreachable, actual.Unreachable);
            Assert.Equal(expected.Rejected, actual.Rejected);
            Assert.Equal(expected.Applied, actual.Applied);
        }

        private sealed class Snapshot
        {
            public ulong Hash { get; }
            public long Tick { get; }
            public (int Slot, int X, int Z, float Weight, int Meals, long NextEat,
                long Moved, bool Moving, int PathRemaining)[] Pigs { get; }
            public string[] Route { get; }
            public bool Escaped { get; }
            public int Unreachable { get; }
            public int Rejected { get; }
            public long Applied { get; }

            public Snapshot(T0World world)
            {
                Hash = world.StateHash();
                Tick = world.Tick;
                Pigs = world.Pigs.Select(p => (p.Slot, p.X, p.Z, p.WeightKg, p.Meals,
                    p.NextEatTick, p.MovedMm, p.IsMoving, p.PathRemaining)).ToArray();
                Route = world.Route.ToArray();
                Escaped = world.Escaped;
                Unreachable = world.UnreachableGoals;
                Rejected = world.RejectedCommands;
                Applied = world.CommandsApplied;
            }
        }
    }
}
