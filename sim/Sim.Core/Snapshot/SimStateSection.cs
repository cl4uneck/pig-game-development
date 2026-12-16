using System;

namespace Sim.Core.Snapshot
{
    /// <summary>
    /// A named block of host-only simulation state (shared RNG streams, herd AI, hidden noise
    /// counter, ...), already encoded by its owning subsystem. The snapshot hashes and serializes
    /// the bytes as given and never interprets them.
    /// </summary>
    public readonly struct SimStateSection
    {
        private readonly byte[]? _data;

        /// <summary>Stable, non-empty section key, for example "rng.herd". Sections are ordered by ordinal key.</summary>
        public string Key { get; }

        public ReadOnlyMemory<byte> Data => _data;

        /// <summary>Copies <paramref name="data"/>; later changes to the source do not reach the section.</summary>
        public SimStateSection(string key, ReadOnlySpan<byte> data)
        {
            SnapshotRules.RequireStableCode(key, nameof(key));
            Key = key;
            _data = data.ToArray();
        }

        internal ReadOnlySpan<byte> Span => _data;
    }
}
