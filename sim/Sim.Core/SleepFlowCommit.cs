using System;
using System.Collections.Generic;
using System.Linq;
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
            public readonly (int Generation, int Stage, int Day) Origin;
            public readonly double[] Fatigue;
            // Only a failed write opens another attempt, on its returned FreeTime snapshot.
            public RunFlowSnapshot? RetryFrom;

            public SessionCommitState(RunFlowSnapshot snapshot, double[] fatigue)
            {
                Origin = (snapshot.Generation, snapshot.Stage, snapshot.Day);
                Fatigue = fatigue;
            }
        }

        private sealed class TransitionCommitState
        {
            public bool LocalAttemptsUnique;
            public SessionCommitState? Session;
            public NightSave? Pending;
            public RunFlowSnapshot? Writing;
            public long OperationId;

            public TransitionCommitState(bool localAttemptsUnique) => LocalAttemptsUnique = localAttemptsUnique;
        }

        // Host calls are serialized. Weak identity keys keep correlation local to live objects
        // without changing the snapshots, serialized run data or replay hashes.
        private static readonly ConditionalWeakTable<SleepSession, SessionCommitState> SessionStates =
            new ConditionalWeakTable<SleepSession, SessionCommitState>();

        private static readonly ConditionalWeakTable<NightSaveTransition, TransitionCommitState> TransitionStates =
            new ConditionalWeakTable<NightSaveTransition, TransitionCommitState>();

        private sealed class SleepRequest
        {
            // Null once this snapshot has been consumed.
            public TransitionCommitState? RetryOwner;
        }

        // A retry gets a new FreeTime snapshot. Consuming the old one prevents a second
        // request even if both the transition and the sleep session are replaced.
        private static readonly ConditionalWeakTable<RunFlowSnapshot, SleepRequest> Requests =
            new ConditionalWeakTable<RunFlowSnapshot, SleepRequest>();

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
        /// Each accepted session is permanently bound to its generation, stage and day across all <see cref="NightSaveTransition"/>
        /// instances: after a failed write it may be retried only from the returned snapshot with identical fatigue, and once confirmed it cannot be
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

            if (night.Day != snapshot.Day || snapshot.Day == int.MaxValue ||
                night.IsCoop != (session.Mode == SleepSessionMode.Online) ||
                (night.IsCoop && vote?.Proposal.Category != VoteCategory.IrreversibleSharedAction))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, null, null);

            if (SessionStates.TryGetValue(session, out SessionCommitState? existingSession) &&
                (existingSession.Origin != (snapshot.Generation, snapshot.Stage, snapshot.Day) ||
                 !ReferenceEquals(existingSession.RetryFrom, snapshot)))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Duplicate, snapshot, null, null);

            if (existingSession != null && !existingSession.Fatigue.SequenceEqual(fatigue))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, null, null);

            if (Requests.TryGetValue(snapshot, out SleepRequest? request) && request.RetryOwner == null)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Duplicate, snapshot, null, null);

            var step = RunFlow.Apply(snapshot, RunFlowInput.SleepAccepted());
            if (!step.Accepted)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, step, null);

            // Commit the save only after RunFlow allowed the transition; a refusal stages nothing.
            // Stage from the same private copy used to validate future retries.
            var values = existingSession?.Fatigue ?? fatigue.ToArray();
            if (!night.TrySleep(session.ElapsedDayTicks, values, vote))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, null, null);

            NightSave pending = night.Pending!;
            long operationId = Interlocked.Increment(ref _nextOperationId);
            var writeAttempt = new SleepWriteAttempt(pending.Attempt, operationId);
            // A new transition on a retry or later day restarts at 1. Its local IDs
            // can collide with earlier writes, so only the operation token is safe.
            var state = TransitionStates.GetValue(night, _ =>
                new TransitionCommitState(snapshot.Day == 1 && request == null));
            if (request != null && !ReferenceEquals(request.RetryOwner, state))
            {
                // Even switching back to the original instance cannot restore uniqueness.
                request.RetryOwner!.LocalAttemptsUnique = false;
                state.LocalAttemptsUnique = false;
            }
            Requests.GetOrCreateValue(snapshot).RetryOwner = null;
            state.Session = SessionStates.GetValue(session, _ => new SessionCommitState(snapshot, values));
            state.Session.RetryFrom = null;
            state.Pending = pending;
            state.Writing = step.Snapshot;
            state.OperationId = operationId;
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

            return CompleteWriteCore(snapshot, night, writeAttempt.Attempt, writeAttempt.OperationId, success);
        }

        /// <summary>
        /// Reports the host's write result for the pending attempt on <paramref name="night"/>: success feeds SaveWritten
        /// (NightWrite -> StageDay, day + 1), failure feeds SaveFailed (same day, retry allowed).
        /// Late or unmatched attempt IDs leave the flow and the save untouched.
        /// Pending day must equal <c>snapshot.Day + 1</c> and <c>night.Day</c> must match <c>snapshot.Day</c>.
        /// Local attempt numbers are valid only on the original transition maintained since day one.
        /// After replacing the transition (including on retry), pass
        /// <see cref="SleepFlowCommitResult.WriteAttempt"/> to
        /// <see cref="CompleteWrite(RunFlowSnapshot, NightSaveTransition, SleepWriteAttempt, bool)"/>.
        /// </summary>
        public static SleepFlowCommitResult CompleteWrite(RunFlowSnapshot snapshot, NightSaveTransition night,
            long attempt, bool success)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (night == null) throw new ArgumentNullException(nameof(night));

            return CompleteWriteCore(snapshot, night, attempt, operationId: null, success);
        }

        private static SleepFlowCommitResult CompleteWriteCore(RunFlowSnapshot snapshot, NightSaveTransition night,
            long attempt, long? operationId, bool success)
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

            if (!TransitionStates.TryGetValue(night, out var state) || state.Session == null ||
                !ReferenceEquals(state.Pending, pending) || !ReferenceEquals(state.Writing, snapshot) ||
                (operationId.HasValue ? operationId.Value != state.OperationId : !state.LocalAttemptsUnique))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Duplicate, snapshot, null, null);

            var step = RunFlow.Apply(snapshot, input);
            if (!step.Accepted || !night.CompleteWrite(attempt, success))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, step, null);

            if (!success)
            {
                state.Session.RetryFrom = step.Snapshot;
                Requests.Add(step.Snapshot, new SleepRequest { RetryOwner = state });
            }
            state.Session = null;
            state.Pending = null;
            state.Writing = null;
            state.OperationId = 0;

            return success
                ? new SleepFlowCommitResult(SleepFlowCommitStatus.SaveConfirmed, step.Snapshot, step, night.Confirmed)
                : new SleepFlowCommitResult(SleepFlowCommitStatus.SaveRetryAllowed, step.Snapshot, step, null);
        }
    }
}
