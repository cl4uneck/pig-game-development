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
    /// Create fresh readiness, cord and commit instances for each run. Pass only controlled pigs,
    /// excluding NPCs. Let this instance consume the one-shot readiness result.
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
            return TryCommit(snapshot, activePigIds, null);
        }

        /// <summary>
        /// Commits through the host day clock so entering day 1 resets elapsed day ticks without
        /// advancing any tick. The clock's current flow snapshot is used.
        /// </summary>
        public PrologueFlowCommitResult TryCommit(HostDayClock clock, IReadOnlyList<int> activePigIds)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            return TryCommit(clock.Flow, activePigIds, clock);
        }

        private PrologueFlowCommitResult TryCommit(
            RunFlowSnapshot snapshot, IReadOnlyList<int> activePigIds, HostDayClock? clock)
        {
            if (activePigIds == null) throw new ArgumentNullException(nameof(activePigIds));
            if (_committed || snapshot.State != RunFlowState.Prologue || !TryCompleteRoster(activePigIds))
                return new PrologueFlowCommitResult(snapshot, null, false);

            var input = RunFlowInput.PrologueCompleted();
            var step = clock == null ? RunFlow.Apply(snapshot, input) : clock.Apply(input);
            _committed = step.Accepted;
            return new PrologueFlowCommitResult(step.Snapshot, step, step.Accepted);
        }

        private bool TryCompleteRoster(IReadOnlyList<int> activePigIds)
        {
            // A live controller list can change between passes. Check both conditions for the
            // same pigs and consume readiness only after every one has feeding access.
            int count = activePigIds.Count;
            if (count == 0) return false;
            var roster = new int[count];
            for (int i = 0; i < count; i++)
            {
                int pigId = activePigIds[i];
                if (!_cord.HasFeedingAccess(pigId)) return false;
                roster[i] = pigId;
            }
            return _readiness.TryComplete(roster);
        }
    }
}
