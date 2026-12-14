using System;
using System.Text;

namespace Sim.Core
{
    /// <summary>
    /// Platform-stable hashing. Never use string.GetHashCode for anything persisted or seeded:
    /// it is randomised per process on .NET Core.
    /// </summary>
    public static class StableHash
    {
        public const ulong FnvOffsetBasis = 14695981039346656037UL;
        public const ulong FnvPrime = 1099511628211UL;

        public static ulong Fnv1a64(ReadOnlySpan<byte> data, ulong hash = FnvOffsetBasis)
        {
            unchecked
            {
                foreach (byte b in data)
                {
                    hash ^= b;
                    hash *= FnvPrime;
                }
            }
            return hash;
        }

        public static ulong Fnv1a64(string text) => Fnv1a64(Encoding.UTF8.GetBytes(text));

        /// <summary>SplitMix64 finaliser: spreads FNV output over all 64 bits.</summary>
        public static ulong Mix64(ulong z)
        {
            unchecked
            {
                z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9UL;
                z = (z ^ (z >> 27)) * 0x94D049BB133111EBUL;
                return z ^ (z >> 31);
            }
        }

        /// <summary>Stream seed = Mix64(FNV-1a 64 over runSeed as 8 little-endian bytes, then UTF-8 of the name).</summary>
        public static ulong StreamSeed(ulong runSeed, string streamName)
        {
            if (streamName == null) throw new ArgumentNullException(nameof(streamName));
            Span<byte> seedBytes = stackalloc byte[8];
            for (int i = 0; i < 8; i++) seedBytes[i] = (byte)(runSeed >> (8 * i));
            ulong h = Fnv1a64(seedBytes);
            h = Fnv1a64(Encoding.UTF8.GetBytes(streamName), h);
            return Mix64(h);
        }
    }
}
