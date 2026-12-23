using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using System.Threading;

namespace Sim.Core
{
    /// <summary>What one sleep/night-save host step did to the run flow and the staged save.</summary>
    public enum SleepFlowCommitStatus
    {
        /// <summary>Sleep accepted and RunSave staged: RunFlow is in NightWrite, next day is not confirmed yet.</summary>
        NightWriteRequested = 0,
        /// <summary>Write confirmed: RunFlow started the next day in Feeding.</summary>
        SaveConfirmed = 1,
        /// <summary>Write failed: RunFlow kept the same day in FreeTime and allows a retry.</summary>
        SaveRetryAllowed = 2,
        /// <summary>Event refused by RunFlow, SleepSession or NightSaveTransition; nothing changed.</summary>
        Rejected = 3,
        /// <summary>Repeated, late or unmatched event; nothing changed.</summary>
        Duplicate = 4
    }

    /// <summary>
    /// Unique write operation token issued by <see cref="SleepFlowCommit.AcceptSleep"/>.
    /// Prevents late callbacks from an earlier <see cref="NightSaveTransition"/> instance
    /// (whose <see cref="NightSave.Attempt"/> restarts at 1) from confirming a newer night's write.
    /// </summary>
    public readonly struct SleepWriteAttempt : IEquatable<SleepWriteAttempt>
    {
        public long Attempt { get; }
        public long OperationId { get; }

        internal SleepWriteAttempt(long attempt, long operationId)
        {
            Attempt = attempt;
            OperationId = operationId;
        }

        public bool Equals(SleepWriteAttempt other) =>
            Attempt == other.Attempt && OperationId == other.OperationId;

        public override bool Equals(object? obj) => obj is SleepWriteAttempt other && Equals(other);

        public override int GetHashCode() => HashCode.Combine(Attempt, OperationId);

        public static bool operator ==(SleepWriteAttempt left, SleepWriteAttempt right) => left.Equals(right);

        public static bool operator !=(SleepWriteAttempt left, SleepWriteAttempt right) => !left.Equals(right);
    }

    /// <summary>Outcome of one pipeline step: the snapshot to keep, the RunFlow answer and the staged save.</summary>
    public sealed class SleepFlowCommitResult
    {
        public SleepFlowCommitStatus Status { get; }

        /// <summary>RunFlow snapshot to keep: the new one when changed, otherwise the input instance.</summary>
        public RunFlowSnapshot Snapshot { get; }

        /// <summary>RunFlow's answer when the event was fed to it; null when it was not.</summary>
        public RunFlowStep? Step { get; }

        /// <summary>RunSave staged on NightWrite or confirmed on SaveWritten; null on failure or unchanged state.</summary>
        public NightSave? Save { get; }

        /// <summary>Unique token for the staged write when <see cref="Status"/> is <see cref="SleepFlowCommitStatus.NightWriteRequested"/>.</summary>
        public SleepWriteAttempt? WriteAttempt { get; }

        public bool Changed =>
            Status == SleepFlowCommitStatus.NightWriteRequested ||
            Status == SleepFlowCommitStatus.SaveConfirmed ||
            Status == SleepFlowCommitStatus.SaveRetryAllowed;

        internal SleepFlowCommitResult(SleepFlowCommitStatus status, RunFlowSnapshot snapshot,
            RunFlowStep? step, NightSave? save, SleepWriteAttempt? writeAttempt = null)
        {
            Status = status;
            Snapshot = snapshot;
            Step = step;
            Save = save;
            WriteAttempt = writeAttempt;
        }
    }

    /// <summary>
    /// R14-R17. One host pipeline for the accepted sleep and the night RunSave:
    /// <see cref="SleepSession"/> asleep + allowed <see cref="RunFlow"/> moment + <see cref="NightSaveTransition"/>
    /// staging move StageDay(FreeTime) -> NightWrite; the write result moves NightWrite -> StageDay(day + 1)
    /// on success or keeps the same day with NightSaveRetryAllowed on failure. After a failure call
    /// <see cref="AcceptSleep"/> again with the same session and fatigue values: a fresh write attempt is staged
    /// at the frozen sleep ticks without advancing the day or ticking the session.
    /// </summary>
    public static class SleepFlowCommit
    {
        private sealed class SessionCommitState
        {
            public readonly int OriginDay;
            public bool Confirmed;

            public SessionCommitState(int originDay)
            {
                OriginDay = originDay;
            }
        }

        private sealed class TransitionCommitState
        {
            public SleepSession? PendingSession;
            public NightSave? PendingSave;
            public int PendingDay = -1;
            public long PendingAttempt;
            public long PendingOperationId;
        }

        // Session origin day and confirmation survive NightSaveTransition recreation and intervening attempts.
        private static readonly ConditionalWeakTable<SleepSession, SessionCommitState> SessionStates =
            new ConditionalWeakTable<SleepSession, SessionCommitState>();

        private static readonly ConditionalWeakTable<NightSaveTransition, TransitionCommitState> TransitionStates =
            new ConditionalWeakTable<NightSaveTransition, TransitionCommitState>();

        // Purely for callback correlation; never hashed or serialized into RunFlow or NightSave.
        private static long _nextOperationId;

        /// <summary>
        /// Feeds SleepAccepted to RunFlow when the session has accepted sleep, days match and RunFlow allows it,
        /// and stages the night save with the session's elapsed day ticks.
        /// <paramref name="fatigue"/> is the current-day participant fatigue in stable slot order,
        /// before sleep recovery (the same values <see cref="NightSaveTransition.TrySleep"/> takes).
        /// In coop pass the passed sleep vote; solo ignores it.
        /// When <see cref="NightSaveTransition.TrySleep"/> refuses after <see cref="RunFlow"/> allows the transition,
        /// <see cref="SleepFlowCommitResult.Step"/> is null because no flow transition was committed.
        /// Each accepted session is permanently bound to its origin day across all <see cref="NightSaveTransition"/>
        /// instances: after a failed write it may be retried only on that same day, and once confirmed it cannot be
        /// accepted again on any day.
        /// </summary>
        public static SleepFlowCommitResult AcceptSleep(RunFlowSnapshot snapshot, NightSaveTransition night,
            SleepSession session, IReadOnlyList<double> fatigue, VoteSnapshot? vote = null)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (night == null) throw new ArgumentNullException(nameof(night));
            if (session == null) throw new ArgumentNullException(nameof(session));
            if (fatigue == null) throw new ArgumentNullException(nameof(fatigue));

            if (session.Status != SleepSessionStatus.Asleep)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, null, null);

            if (night.Day != snapshot.Day)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, null, null);

            if (SessionStates.TryGetValue(session, out SessionCommitState? existingSession) &&
                (existingSession.Confirmed || existingSession.OriginDay != snapshot.Day))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Duplicate, snapshot, null, null);

            var step = RunFlow.Apply(snapshot, RunFlowInput.SleepAccepted());
            if (!step.Accepted)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, step, null);

            // Commit the save only after RunFlow allowed the transition; a refusal stages nothing.
            if (!night.TrySleep(session.ElapsedDayTicks, fatigue, vote))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, null, null);

            NightSave pending = night.Pending!;
            long operationId = Interlocked.Increment(ref _nextOperationId);
            SessionStates.GetValue(session, _ => new SessionCommitState(snapshot.Day));

            TransitionCommitState state = TransitionStates.GetOrCreateValue(night);
            state.PendingSession = session;
            state.PendingSave = pending;
            state.PendingDay = snapshot.Day;
            state.PendingAttempt = pending.Attempt;
            state.PendingOperationId = operationId;

            var writeAttempt = new SleepWriteAttempt(pending.Attempt, operationId);
            return new SleepFlowCommitResult(SleepFlowCommitStatus.NightWriteRequested, step.Snapshot, step, pending, writeAttempt);
        }

        /// <summary>
        /// Reports the host's write result for the exact write operation token returned by <see cref="AcceptSleep"/>.
        /// Rejects late or colliding callbacks even when a new <see cref="NightSaveTransition"/> restarts
        /// <see cref="NightSave.Attempt"/> at 1.
        /// Pending day must equal <c>snapshot.Day + 1</c> and <c>night.Day</c> must match <c>snapshot.Day</c>.
        /// </summary>
        public static SleepFlowCommitResult CompleteWrite(RunFlowSnapshot snapshot, NightSaveTransition night,
            SleepWriteAttempt writeAttempt, bool success)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (night == null) throw new ArgumentNullException(nameof(night));

            return CompleteWriteCore(snapshot, night, writeAttempt.Attempt, writeAttempt.OperationId, requireOperationId: true, success);
        }

        /// <summary>
        /// Reports the host's write result for the pending attempt on <paramref name="night"/>: success feeds SaveWritten
        /// (NightWrite -> StageDay, day + 1), failure feeds SaveFailed (same day, retry allowed).
        /// Late or unmatched attempt IDs leave the flow and the save untouched.
        /// Pending day must equal <c>snapshot.Day + 1</c> and <c>night.Day</c> must match <c>snapshot.Day</c>.
        /// Callers that may recreate <see cref="NightSaveTransition"/> across nights should pass
        /// <see cref="SleepFlowCommitResult.WriteAttempt"/> to
        /// <see cref="CompleteWrite(RunFlowSnapshot, NightSaveTransition, SleepWriteAttempt, bool)"/>.
        /// </summary>
        public static SleepFlowCommitResult CompleteWrite(RunFlowSnapshot snapshot, NightSaveTransition night,
            long attempt, bool success)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (night == null) throw new ArgumentNullException(nameof(night));

            return CompleteWriteCore(snapshot, night, attempt, operationId: 0, requireOperationId: false, success);
        }

        private static SleepFlowCommitResult CompleteWriteCore(RunFlowSnapshot snapshot, NightSaveTransition night,
            long attempt, long operationId, bool requireOperationId, bool success)
        {
            var input = success ? RunFlowInput.SaveWritten() : RunFlowInput.SaveFailed();
            if (snapshot.State != RunFlowState.NightWrite)
            {
                var rejected = RunFlow.Apply(snapshot, input);
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, rejected, null);
            }

            NightSave? pending = night.Pending;
            if (pending == null || pending.Attempt != attempt)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Duplicate, snapshot, null, null);

            if (snapshot.Day == int.MaxValue || night.Day != snapshot.Day || pending.Day != snapshot.Day + 1)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, null, null);

            TransitionCommitState state = TransitionStates.GetOrCreateValue(night);
            if (requireOperationId)
            {
                if (operationId <= 0 ||
                    state.PendingOperationId != operationId ||
                    state.PendingAttempt != attempt ||
                    !ReferenceEquals(state.PendingSave, pending))
                {
                    return new SleepFlowCommitResult(SleepFlowCommitStatus.Duplicate, snapshot, null, null);
                }
            }
            else if (state.PendingOperationId != 0 &&
                     (state.PendingAttempt != attempt || !ReferenceEquals(state.PendingSave, pending)))
            {
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Duplicate, snapshot, null, null);
            }

            var step = RunFlow.Apply(snapshot, input);
            if (!step.Accepted || !night.CompleteWrite(attempt, success))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, step, null);

            if (state.PendingAttempt == attempt &&
                state.PendingDay == snapshot.Day &&
                ReferenceEquals(state.PendingSave, pending))
            {
                if (success && state.PendingSession != null)
                {
                    SessionStates.GetOrCreateValue(state.PendingSession).Confirmed = true;
                }
                state.PendingSession = null;
                state.PendingSave = null;
                state.PendingDay = -1;
                state.PendingAttempt = 0;
                state.PendingOperationId = 0;
            }

            return success
                ? new SleepFlowCommitResult(SleepFlowCommitStatus.SaveConfirmed, step.Snapshot, step, night.Confirmed)
                : new SleepFlowCommitResult(SleepFlowCommitStatus.SaveRetryAllowed, step.Snapshot, step, null);
        }
    }
}
