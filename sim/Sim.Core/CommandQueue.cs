using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Commands ordered by (Tick, PlayerSlot, Sequence) regardless of arrival order,
    /// so the same command log always replays in the same order.
    /// </summary>
    public sealed class CommandQueue
    {
        private sealed class OrderComparer : IComparer<SimCommand>
        {
            public int Compare(SimCommand a, SimCommand b)
            {
                int c = a.Tick.CompareTo(b.Tick);
                if (c != 0) return c;
                c = a.PlayerSlot.CompareTo(b.PlayerSlot);
                return c != 0 ? c : a.Sequence.CompareTo(b.Sequence);
            }
        }

        public static readonly IComparer<SimCommand> Order = new OrderComparer();

        private readonly SortedSet<SimCommand> _pending = new SortedSet<SimCommand>(Order);
        private long _lastDrainedTick = -1;

        public int Count => _pending.Count;

        /// <summary>False when the tick was already drained or the (tick, slot, sequence) key is taken.</summary>
        public bool TryEnqueue(SimCommand command)
        {
            if (command.Tick <= _lastDrainedTick) return false;
            return _pending.Add(command);
        }

        /// <summary>Moves every command with Tick &lt;= tick into output, in canonical order.</summary>
        public int DrainThrough(long tick, List<SimCommand> output)
        {
            int moved = 0;
            while (_pending.Count > 0)
            {
                SimCommand first = _pending.Min;
                if (first.Tick > tick) break;
                _pending.Remove(first);
                output.Add(first);
                moved++;
            }
            if (tick > _lastDrainedTick) _lastDrainedTick = tick;
            return moved;
        }
    }
}
