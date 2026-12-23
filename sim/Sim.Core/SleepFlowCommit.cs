using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;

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

        public bool Changed =>
            Status == SleepFlowCommitStatus.NightWriteRequested ||
            Status == SleepFlowCommitStatus.SaveConfirmed ||
            Status == SleepFlowCommitStatus.SaveRetryAllowed;

        internal SleepFlowCommitResult(SleepFlowCommitStatus status, RunFlowSnapshot snapshot,
            RunFlowStep? step, NightSave? save)
        {
            Status = status;
            Snapshot = snapshot;
            Step = step;
            Save = save;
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
        private sealed class TransitionCommitState
        {
            public readonly ConditionalWeakTable<SleepSession, object> ConsumedSessions =
                new ConditionalWeakTable<SleepSession, object>();
            public SleepSession? PendingSession;
            public int PendingDay = -1;
            public long PendingAttempt;
            public SleepSession? LastSession;
            public int LastDay = -1;
        }

        private static readonly ConditionalWeakTable<NightSaveTransition, TransitionCommitState> TransitionStates =
            new ConditionalWeakTable<NightSaveTransition, TransitionCommitState>();

        private static readonly object ConsumedMarker = new object();

        /// <summary>
        /// Feeds SleepAccepted to RunFlow when the session has accepted sleep, days match and RunFlow allows it,
        /// and stages the night save with the session's elapsed day ticks.
        /// <paramref name="fatigue"/> is the current-day participant fatigue in stable slot order,
        /// before sleep recovery (the same values <see cref="NightSaveTransition.TrySleep"/> takes).
        /// In coop pass the passed sleep vote; solo ignores it.
        /// When <see cref="NightSaveTransition.TrySleep"/> refuses after <see cref="RunFlow"/> allows the transition,
        /// <see cref="SleepFlowCommitResult.Step"/> is null because no flow transition was committed.
        /// A session confirmed by <see cref="CompleteWrite"/> with success cannot be accepted again on any day;
        /// after a failed write the same session may be retried on the same day.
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

            TransitionCommitState state = TransitionStates.GetOrCreateValue(night);
            if (state.ConsumedSessions.TryGetValue(session, out _))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Duplicate, snapshot, null, null);
            if (state.LastSession != null && ReferenceEquals(state.LastSession, session) && state.LastDay != snapshot.Day)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Duplicate, snapshot, null, null);

            var step = RunFlow.Apply(snapshot, RunFlowInput.SleepAccepted());
            if (!step.Accepted)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, step, null);

            // Commit the save only after RunFlow allowed the transition; a refusal stages nothing.
            if (!night.TrySleep(session.ElapsedDayTicks, fatigue, vote))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, null, null);

            state.PendingSession = session;
            state.PendingDay = snapshot.Day;
            state.PendingAttempt = night.Pending!.Attempt;
            state.LastSession = session;
            state.LastDay = snapshot.Day;

            return new SleepFlowCommitResult(SleepFlowCommitStatus.NightWriteRequested, step.Snapshot, step, night.Pending);
        }

        /// <summary>
        /// Reports the host's write result for the pending attempt: success feeds SaveWritten
        /// (NightWrite -> StageDay, day + 1), failure feeds SaveFailed (same day, retry allowed).
        /// Late or unmatched attempt IDs leave the flow and the save untouched.
        /// Pending day must equal <c>snapshot.Day + 1</c> and <c>night.Day</c> must match <c>snapshot.Day</c>.
        /// </summary>
        public static SleepFlowCommitResult CompleteWrite(RunFlowSnapshot snapshot, NightSaveTransition night,
            long attempt, bool success)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (night == null) throw new ArgumentNullException(nameof(night));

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

            var step = RunFlow.Apply(snapshot, input);
            if (!step.Accepted || !night.CompleteWrite(attempt, success))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, step, null);

            TransitionCommitState state = TransitionStates.GetOrCreateValue(night);
            if (state.PendingAttempt == attempt && state.PendingDay == snapshot.Day)
            {
                if (success && state.PendingSession != null)
                {
                    state.ConsumedSessions.GetValue(state.PendingSession, _ => ConsumedMarker);
                }
                state.PendingSession = null;
                state.PendingDay = -1;
                state.PendingAttempt = 0;
            }

            return success
                ? new SleepFlowCommitResult(SleepFlowCommitStatus.SaveConfirmed, step.Snapshot, step, night.Confirmed)
                : new SleepFlowCommitResult(SleepFlowCommitStatus.SaveRetryAllowed, step.Snapshot, step, null);
        }
    }
}
