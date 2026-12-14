using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>One crossing of a day-phase boundary at an exact tick since the start of the day.</summary>
    public readonly struct DayPhaseEdge : IEquatable<DayPhaseEdge>
    {
        public long Tick { get; }
        public DayPhase From { get; }
        public DayPhase To { get; }

        public DayPhaseEdge(long tick, DayPhase from, DayPhase to)
        {
            Tick = tick;
            From = from;
            To = to;
        }

        public bool Equals(DayPhaseEdge other) => Tick == other.Tick && From == other.From && To == other.To;
        public override bool Equals(object obj) => obj is DayPhaseEdge other && Equals(other);
        public override int GetHashCode() => unchecked((int)StableHash.Mix64(StableHash.Mix64(StableHash.Mix64((ulong)Tick) ^ (ulong)(int)From) ^ (ulong)(int)To));
    }

    /// <summary>Pure rule listing ordered phase transitions inside a tick interval (from, to] of one day.</summary>
    public static class DayPhaseEdges
    {
        /// <summary>
        /// Returns the boundaries b with <paramref name="fromExclusive"/> &lt; b &lt;= <paramref name="toInclusive"/>,
        /// in tick order. Equal ticks give an empty list; a boundary at the left end was already reported.
        /// </summary>
        /// <exception cref="ArgumentOutOfRangeException">A tick is negative, or the interval runs backwards.</exception>
        public static IReadOnlyList<DayPhaseEdge> Collect(DayPhaseClock clock, long fromExclusive, long toInclusive)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            if (fromExclusive < 0) throw new ArgumentOutOfRangeException(nameof(fromExclusive));
            if (toInclusive < fromExclusive) throw new ArgumentOutOfRangeException(nameof(toInclusive));

            var edges = new List<DayPhaseEdge>(4);
            if (toInclusive == fromExclusive) return edges;

            var state = clock.GetState(0);
            long tick = 0;
            while (state.TicksUntilNextBoundary is long until)
            {
                tick += until; // exact boundary tick: the new phase starts here
                if (tick > toInclusive) break;
                var next = clock.GetState(tick);
                if (tick > fromExclusive) edges.Add(new DayPhaseEdge(tick, state.Phase, next.Phase));
                state = next;
            }

            return edges;
        }
    }
}
