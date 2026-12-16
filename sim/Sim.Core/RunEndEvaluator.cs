using System;
using System.Collections.Generic;

namespace Sim.Core
{
    public enum RunParticipant
    {
        Npc = 0,
        Alive = 1,
        Dead = 2,
        Eliminated = 3
    }

    public enum RunEndReason
    {
        Escaped = 0,
        Abandoned = 1,
        AllDead = 2
    }

    public readonly struct RunEndResult
    {
        /// <summary>Persist this value for the next evaluation of the same run.</summary>
        public RunEndReason? Reason { get; }

        /// <summary>One-shot RunEnded event, true only on entering the terminal state.</summary>
        public bool RunEnded { get; }

        internal RunEndResult(RunEndReason? reason, bool runEnded)
        {
            Reason = reason;
            RunEnded = runEnded;
        }
    }

    /// <summary>Pure transitions for killtest-spec R21 and R24.</summary>
    public static class RunEndEvaluator
    {
        public static bool IsEliminated(RunParticipant participant, int freeSiblingCount)
        {
            ValidatePool(freeSiblingCount);
            return participant == RunParticipant.Eliminated ||
                (participant == RunParticipant.Dead && freeSiblingCount == 0);
        }

        /// <summary>
        /// Pass one entry per player, including eliminated players. NPC entries are ignored.
        /// The free pool is supplied separately. Only an accepted abandon_run vote counts.
        /// </summary>
        public static RunEndResult Evaluate(
            IReadOnlyList<RunParticipant> participants,
            int freeSiblingCount,
            bool escaped = false,
            bool abandonRunAccepted = false,
            RunEndReason? previousReason = null)
        {
            if (participants == null)
            {
                throw new ArgumentNullException(nameof(participants));
            }
            ValidatePool(freeSiblingCount);
            if (previousReason.HasValue)
            {
                return new RunEndResult(previousReason, false);
            }

            // Same-tick priority: escape, then accepted abandonment, then exhaustion of the litter.
            if (escaped)
            {
                return new RunEndResult(RunEndReason.Escaped, true);
            }
            if (abandonRunAccepted)
            {
                return new RunEndResult(RunEndReason.Abandoned, true);
            }
            if (freeSiblingCount > 0)
            {
                return default;
            }

            bool hasPlayer = false;
            for (int i = 0; i < participants.Count; i++)
            {
                RunParticipant participant = participants[i];
                if (participant == RunParticipant.Npc)
                {
                    continue;
                }
                if (!IsEliminated(participant, freeSiblingCount))
                {
                    return default;
                }
                hasPlayer = true;
            }
            return hasPlayer ? new RunEndResult(RunEndReason.AllDead, true) : default;
        }

        private static void ValidatePool(int freeSiblingCount)
        {
            if (freeSiblingCount < 0)
            {
                throw new ArgumentOutOfRangeException(nameof(freeSiblingCount));
            }
        }
    }
}
