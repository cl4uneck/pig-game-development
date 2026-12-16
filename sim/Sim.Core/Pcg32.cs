using System;

namespace Sim.Core
{
    /// <summary>PCG32 (XSH RR, O'Neill 2014). Deterministic on every platform; no System.Random.</summary>
    public sealed class Pcg32
    {
        private const ulong Multiplier = 6364136223846793005UL;
        private ulong _state;
        private readonly ulong _inc;

        public Pcg32(ulong initState, ulong initSeq)
        {
            unchecked
            {
                _state = 0;
                _inc = (initSeq << 1) | 1UL;
                NextUInt();
                _state += initState;
                NextUInt();
            }
        }

        /// <summary>Internal generator state; together with the stream it fully defines the next outputs.</summary>
        public ulong State => _state;

        /// <summary>Restores a state previously read from <see cref="State"/> (snapshot apply).</summary>
        internal void Restore(ulong state) => _state = state;

        public uint NextUInt()
        {
            unchecked
            {
                ulong old = _state;
                _state = old * Multiplier + _inc;
                uint xorshifted = (uint)(((old >> 18) ^ old) >> 27);
                int rot = (int)(old >> 59);
                return (xorshifted >> rot) | (xorshifted << ((-rot) & 31));
            }
        }

        /// <summary>Uniform in [0, maxExclusive) without modulo bias.</summary>
        public int NextInt(int maxExclusive)
        {
            if (maxExclusive <= 0) throw new ArgumentOutOfRangeException(nameof(maxExclusive));
            uint bound = (uint)maxExclusive;
            uint threshold = unchecked((uint)-bound) % bound;
            while (true)
            {
                uint r = NextUInt();
                if (r >= threshold) return (int)(r % bound);
            }
        }

        /// <summary>Uniform in [0, 1) with 24 bits of precision.</summary>
        public float NextFloat01() => (NextUInt() >> 8) * (1.0f / 16777216.0f);
    }
}
