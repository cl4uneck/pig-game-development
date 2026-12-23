using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Outcome of one prologue-to-day commit attempt.</summary>
    public sealed class PrologueFlowCommitResult
    {
        /// <summary>Flow snapshot after the attempt; unchanged unless this call committed the prologue.</summary>
        public RunFlowSnapshot Snapshot { get; }

        /// <summary>The accepted RunFlow step that entered stage 1 day 1, or null when nothing changed.</summary>
        public RunFlowStep? Step { get; }

        /// <summary>True only on the call that applied PrologueCompleted.</summary>
        public bool Committed { get; }

        internal PrologueFlowCommitResult(RunFlowSnapshot snapshot, RunFlowStep? step, bool committed)
        {
            Snapshot = snapshot;
            Step = step;
            Committed = committed;
        }
    }

    /// <summary>
    /// Commits prologue "Пуповина" completion to RunFlow (R1, R4, R14). Readiness is evaluated through
    /// <see cref="PrologueReadiness.TryComplete"/> for the current active pigs, and every active pig
    /// must have feeding access in <see cref="PrologueCord"/>. The first ready evaluation while the
    /// flow is in Prologue applies <see cref="RunFlowInput.PrologueCompleted"/> exactly once, entering
    /// stage 1 day 1 Feeding. Repeated calls are idempotent and never advance the day clock.
    /// Feeding access stays owned by the cord before and after the transition.
    /// Each instance is scoped to a single run; create a new instance for a new run.
    /// </summary>
    public sealed class PrologueFlowCommit
    {
        private readonly PrologueReadiness _readiness;
        private readonly PrologueCord _cord;
        private bool _committed;

        public PrologueFlowCommit(PrologueReadiness readiness, PrologueCord cord)
        {
            _readiness = readiness ?? throw new ArgumentNullException(nameof(readiness));
            _cord = cord ?? throw new ArgumentNullException(nameof(cord));
        }

        public bool IsCommitted => _committed;

        /// <summary>Feeding access stays governed by <see cref="PrologueCord.HasFeedingAccess"/>.</summary>
        public bool HasFeedingAccess(int pigId) => _cord.HasFeedingAccess(pigId);

        /// <summary>Commits against an immutable run flow snapshot.</summary>
        public PrologueFlowCommitResult TryCommit(RunFlowSnapshot snapshot, IReadOnlyList<int> activePigIds)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (activePigIds == null) throw new ArgumentNullException(nameof(activePigIds));

            if (_committed || snapshot.State != RunFlowState.Prologue)
                return new PrologueFlowCommitResult(snapshot, null, false);

            if (!AllHaveFeedingAccess(activePigIds) || !_readiness.TryComplete(activePigIds))
                return new PrologueFlowCommitResult(snapshot, null, false);

            var step = RunFlow.Apply(snapshot, RunFlowInput.PrologueCompleted());
            if (!step.Accepted)
                return new PrologueFlowCommitResult(snapshot, step, false);

            _committed = true;
            return new PrologueFlowCommitResult(step.Snapshot, step, true);
        }

        /// <summary>
        /// Commits through the host day clock so entering day 1 resets elapsed day ticks without
        /// advancing any tick. The clock's current flow snapshot is used.
        /// </summary>
        public PrologueFlowCommitResult TryCommit(HostDayClock clock, IReadOnlyList<int> activePigIds)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            if (activePigIds == null) throw new ArgumentNullException(nameof(activePigIds));

            if (_committed || clock.Flow.State != RunFlowState.Prologue)
                return new PrologueFlowCommitResult(clock.Flow, null, false);

            if (!AllHaveFeedingAccess(activePigIds) || !_readiness.TryComplete(activePigIds))
                return new PrologueFlowCommitResult(clock.Flow, null, false);

            var step = clock.Apply(RunFlowInput.PrologueCompleted());
            if (!step.Accepted)
                return new PrologueFlowCommitResult(clock.Flow, step, false);

            _committed = true;
            return new PrologueFlowCommitResult(step.Snapshot, step, true);
        }

        private bool AllHaveFeedingAccess(IReadOnlyList<int> activePigIds)
        {
            for (int i = 0; i < activePigIds.Count; i++)
            {
                if (!_cord.HasFeedingAccess(activePigIds[i]))
                    return false;
            }
            return true;
        }
    }
}
