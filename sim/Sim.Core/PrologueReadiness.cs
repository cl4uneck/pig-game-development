using System;
using System.Collections.Generic;

namespace Sim.Core
{
    public enum PrologueExercise
    {
        Touch,
        Push,
        Pry,
        Dig,
    }

    /// <summary>
    /// Tracks host-confirmed progress by pig for one prologue. The caller supplies the current
    /// controlled pigs at evaluation time and decides when to pass completion to RunFlow.
    /// </summary>
    public sealed class PrologueReadiness
    {
        [Flags]
        private enum Facts
        {
            Freed = 1 << 0,
            Fed = 1 << 1,
            Touch = 1 << 2,
            Push = 1 << 3,
            Pry = 1 << 4,
            Dig = 1 << 5,
            Required = Freed | Fed | Touch | Push | Pry | Dig,
        }

        private readonly Dictionary<int, Facts> _factsByPig = new Dictionary<int, Facts>();
        private bool _completionReported;

        /// <summary>Confirms that the pig is free, including when it starts free.</summary>
        public void ConfirmFreed(int pigId) => Confirm(pigId, Facts.Freed);

        public void ConfirmFeedingCompleted(int pigId) => Confirm(pigId, Facts.Fed);

        public void ConfirmExercise(int pigId, PrologueExercise exercise)
        {
            Facts fact = exercise switch
            {
                PrologueExercise.Touch => Facts.Touch,
                PrologueExercise.Push => Facts.Push,
                PrologueExercise.Pry => Facts.Pry,
                PrologueExercise.Dig => Facts.Dig,
                _ => throw new ArgumentOutOfRangeException(nameof(exercise)),
            };
            Confirm(pigId, fact);
        }

        /// <summary>
        /// Returns true once, on the first evaluation with a nonempty roster in which every
        /// controlled pig is ready. Evaluate again when confirmed facts or the roster change.
        /// </summary>
        public bool TryComplete(IReadOnlyList<int> activePigIds)
        {
            if (activePigIds == null) throw new ArgumentNullException(nameof(activePigIds));
            if (_completionReported || activePigIds.Count == 0) return false;

            for (int i = 0; i < activePigIds.Count; i++)
            {
                if (!_factsByPig.TryGetValue(activePigIds[i], out Facts facts) ||
                    (facts & Facts.Required) != Facts.Required)
                    return false;
            }

            _completionReported = true;
            return true;
        }

        private void Confirm(int pigId, Facts fact)
        {
            _factsByPig.TryGetValue(pigId, out Facts existing);
            _factsByPig[pigId] = existing | fact;
        }
    }
}
