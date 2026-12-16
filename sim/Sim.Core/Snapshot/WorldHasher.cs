using System;
using System.Buffers.Binary;

namespace Sim.Core.Snapshot
{
    /// <summary>
    /// Incremental FNV-1a 64 over a canonical little-endian encoding. Lists and strings are
    /// length-prefixed, so adjacent fields cannot shift into each other.
    /// </summary>
    internal struct WorldHasher
    {
        private ulong _hash;

        public static WorldHasher Start(string domain)
        {
            var hasher = new WorldHasher { _hash = StableHash.FnvOffsetBasis };
            hasher.Add(domain);
            return hasher;
        }

        public void Add(byte value)
        {
            Span<byte> b = stackalloc byte[1];
            b[0] = value;
            _hash = StableHash.Fnv1a64(b, _hash);
        }

        public void Add(int value)
        {
            Span<byte> b = stackalloc byte[4];
            BinaryPrimitives.WriteInt32LittleEndian(b, value);
            _hash = StableHash.Fnv1a64(b, _hash);
        }

        public void Add(long value)
        {
            Span<byte> b = stackalloc byte[8];
            BinaryPrimitives.WriteInt64LittleEndian(b, value);
            _hash = StableHash.Fnv1a64(b, _hash);
        }

        public void Add(ulong value)
        {
            Span<byte> b = stackalloc byte[8];
            BinaryPrimitives.WriteUInt64LittleEndian(b, value);
            _hash = StableHash.Fnv1a64(b, _hash);
        }

        /// <summary>Hashes the canonical bits: -0f and +0f hash the same.</summary>
        public void Add(float value) => Add(SnapshotRules.CanonicalBits(value));

        public void Add(string value) => Add(SnapshotRules.Utf8.GetBytes(value));

        public void Add(ReadOnlySpan<byte> bytes)
        {
            Add(bytes.Length);
            _hash = StableHash.Fnv1a64(bytes, _hash);
        }

        public ulong Finish() => StableHash.Mix64(_hash);
    }
}
