using System;
using System.Collections.Generic;

namespace Sim.Core.Snapshot
{
    /// <summary>
    /// One tick of pig movement. The host and the predicting client run the same implementation
    /// (ADR-002 §6). It must be a pure function of its arguments: no world state, no shared RNG.
    /// </summary>
    public interface IPigMotion
    {
        /// <param name="commands">This pig's commands for <paramref name="tick"/>, in CommandQueue.Order.</param>
        /// <returns>The pig after the tick. ID and controller are kept by the caller.</returns>
        PigSnapshot Step(PigSnapshot pig, long tick, ReadOnlySpan<SimCommand> commands);
    }

    /// <summary>
    /// Client prediction of its own pig: replays unconfirmed commands from the authoritative
    /// snapshot through <see cref="IPigMotion"/>. Reads the snapshot only and owns no RNG, so the
    /// authoritative world, its events and the shared RNG streams stay untouched.
    /// </summary>
    public sealed class SimPigPrediction : ISimPigPrediction
    {
        private readonly IPigMotion _motion;

        public SimPigPrediction(IPigMotion motion)
        {
            _motion = motion ?? throw new ArgumentNullException(nameof(motion));
        }

        public PigSnapshot ReplayOwnedPig(
            ISimSnapshot snapshot, int pigId, long throughTick, IReadOnlyList<SimCommand> commands)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (commands == null) throw new ArgumentNullException(nameof(commands));
            if (throughTick < snapshot.Tick)
                throw new ArgumentOutOfRangeException(nameof(throughTick), throughTick,
                    $"Replay cannot end before the snapshot tick {snapshot.Tick}.");

            var pig = FindPig(snapshot, pigId);
            var ordered = new SimCommand[commands.Count];
            for (int i = 0; i < ordered.Length; i++)
            {
                var command = commands[i];
                if (command.Tick <= snapshot.Tick || command.Tick > throughTick)
                    throw new ArgumentException(
                        $"Command {command} lies outside ({snapshot.Tick}, {throughTick}].", nameof(commands));
                if (i > 0 && CommandQueue.Order.Compare(ordered[i - 1], command) >= 0)
                    throw new ArgumentException("Commands must be unique and in CommandQueue.Order.", nameof(commands));
                ordered[i] = command;
            }

            int next = 0;
            // Compare before incrementing: throughTick may be long.MaxValue.
            for (long tick = snapshot.Tick; tick < throughTick;)
            {
                tick++;
                int first = next;
                while (next < ordered.Length && ordered[next].Tick == tick) next++;
                var stepped = _motion.Step(pig, tick, new ReadOnlySpan<SimCommand>(ordered, first, next - first));
                if (!SnapshotRules.IsFinite(stepped.Position) || !SnapshotRules.IsFinite(stepped.Velocity))
                    throw new InvalidOperationException($"Pig motion produced non-finite state at tick {tick}.");
                pig = new PigSnapshot(pig.Id, stepped.Position, stepped.Velocity, pig.ControllerPeerId);
            }

            return pig;
        }

        private static PigSnapshot FindPig(ISimSnapshot snapshot, int pigId)
        {
            if (snapshot is SimSnapshot concrete)
            {
                int index = concrete.IndexOf(pigId);
                if (index >= 0) return concrete.Pigs[index];
            }
            else
            {
                foreach (var pig in snapshot.Pigs)
                {
                    if (pig.Id == pigId) return pig;
                }
            }
            throw new KeyNotFoundException($"No pig {pigId} in snapshot at tick {snapshot.Tick}.");
        }
    }
}
