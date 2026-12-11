using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// One independent generator per subsystem ("herd", "ai.humans", "levelgen", ...).
    /// Seed of a stream = StableHash.StreamSeed(runSeed, name), so adding a stream never shifts others.
    /// </summary>
    public sealed class RngStreams
    {
        private readonly Dictionary<string, Pcg32> _streams = new Dictionary<string, Pcg32>(System.StringComparer.Ordinal);

        public ulong RunSeed { get; }

        public RngStreams(ulong runSeed) => RunSeed = runSeed;

        public Pcg32 Get(string streamName)
        {
            if (!_streams.TryGetValue(streamName, out Pcg32? rng))
            {
                rng = Create(RunSeed, streamName);
                _streams.Add(streamName, rng);
            }
            return rng;
        }

        public static Pcg32 Create(ulong runSeed, string streamName)
        {
            ulong seed = StableHash.StreamSeed(runSeed, streamName);
            // The second word picks the PCG stream (increment); derived, so it is just as stable.
            return new Pcg32(seed, StableHash.Mix64(seed ^ 0x9E3779B97F4A7C15UL));
        }
    }
}
