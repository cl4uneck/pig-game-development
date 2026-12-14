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

        /// <summary>
        /// For the same pending key, keeps the lexicographically smallest (Kind, Arg0, Arg1) payload.
        /// Returns true if the command is added or replaces a pending command.
        /// Duplicates, losing payloads, and commands for drained ticks return false.
        /// </summary>
        public bool TryEnqueue(SimCommand command)
        {
            if (command.Tick <= _lastDrainedTick) return false;
            if (_pending.Add(command)) return true;

            var payload = (command.Kind, command.Arg0, command.Arg1);
            if (!_pending.TryGetValue(command, out var existing) ||
                payload.CompareTo((existing.Kind, existing.Arg0, existing.Arg1)) >= 0)
            {
                return false;
            }

            _pending.Remove(existing);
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
