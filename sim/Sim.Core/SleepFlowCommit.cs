#nullable enable
using System;
using System.Buffers.Binary;
using System.Collections.Generic;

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
        /// <summary>
        /// Event refused because preconditions or state invariants failed (wrong flow state, day mismatch,
        /// invalid/mismatched fatigue, invalid/mismatched coop vote, mismatched schedule, occupied pending save,
        /// or day limit reached); nothing changed.
        /// </summary>
        Rejected = 3,
        /// <summary>
        /// Repeated, late, stale, or unmatched event/token for an already staged, completed, or superseded write;
        /// nothing changed.
        /// </summary>
        Duplicate = 4
    }

    /// <summary>
    /// Unique write operation token issued by <see cref="SleepFlowCommit"/>.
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

        public override int GetHashCode()
        {
            Span<byte> buf = stackalloc byte[16];
            BinaryPrimitives.WriteInt64LittleEndian(buf, Attempt);
            BinaryPrimitives.WriteInt64LittleEndian(buf.Slice(8), OperationId);
            ulong mixed = StableHash.Mix64(StableHash.Fnv1a64(buf));
            return unchecked((int)(mixed ^ (mixed >> 32)));
        }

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

    /// <summary>Deterministic run origin (generation, stage, day) used to bind sleep requests and completed nights.</summary>
    public readonly struct SleepRunOrigin : IEquatable<SleepRunOrigin>
    {
        public int Generation { get; }
        public int Stage { get; }
        public int Day { get; }

        public SleepRunOrigin(int generation, int stage, int day)
        {
            Generation = generation;
            Stage = stage;
            Day = day;
        }

        public static SleepRunOrigin From(RunFlowSnapshot snapshot) =>
            new SleepRunOrigin(snapshot.Generation, snapshot.Stage, snapshot.Day);

        public bool Equals(SleepRunOrigin other) =>
            Generation == other.Generation && Stage == other.Stage && Day == other.Day;

        public override bool Equals(object? obj) => obj is SleepRunOrigin other && Equals(other);

        public override int GetHashCode()
        {
            Span<byte> buf = stackalloc byte[12];
            BinaryPrimitives.WriteInt32LittleEndian(buf, Generation);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), Stage);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(8), Day);
            ulong mixed = StableHash.Mix64(StableHash.Fnv1a64(buf));
            return unchecked((int)(mixed ^ (mixed >> 32)));
        }

        public static bool operator ==(SleepRunOrigin left, SleepRunOrigin right) => left.Equals(right);

        public static bool operator !=(SleepRunOrigin left, SleepRunOrigin right) => !left.Equals(right);
    }

    /// <summary>Deterministic identity of a serialized <see cref="RunFlowSnapshot"/> state.</summary>
    public readonly struct SleepFlowStateKey : IEquatable<SleepFlowStateKey>
    {
        public int Generation { get; }
        public int Stage { get; }
        public int Day { get; }
        public RunFlowState State { get; }
        public DayPhase Phase { get; }
        public ulong Hash { get; }

        public SleepFlowStateKey(int generation, int stage, int day, RunFlowState state, DayPhase phase, ulong hash)
        {
            Generation = generation;
            Stage = stage;
            Day = day;
            State = state;
            Phase = phase;
            Hash = hash;
        }

        public static SleepFlowStateKey From(RunFlowSnapshot snapshot) =>
            new SleepFlowStateKey(snapshot.Generation, snapshot.Stage, snapshot.Day,
                snapshot.State, snapshot.Phase, snapshot.ComputeHash());

        public bool Equals(SleepFlowStateKey other) =>
            Generation == other.Generation &&
            Stage == other.Stage &&
            Day == other.Day &&
            State == other.State &&
            Phase == other.Phase &&
            Hash == other.Hash;

        public override bool Equals(object? obj) => obj is SleepFlowStateKey other && Equals(other);

        public override int GetHashCode()
        {
            ulong mixed = StableHash.Mix64(Hash);
            return unchecked((int)(mixed ^ (mixed >> 32)));
        }

        public static bool operator ==(SleepFlowStateKey left, SleepFlowStateKey right) => left.Equals(right);

        public static bool operator !=(SleepFlowStateKey left, SleepFlowStateKey right) => !left.Equals(right);
    }

    /// <summary>Immutable snapshot of the passed coop sleep vote bound to a write attempt and its retries.</summary>
    public readonly struct SleepVoteBinding : IEquatable<SleepVoteBinding>
    {
        public VoteStatus Status { get; }
        public VoteCategory Category { get; }
        public string TargetId { get; }
        public int EligibleCount { get; }
        public int VotingPoolCount { get; }
        public int YesCount { get; }
        public int NoCount { get; }
        public int SilentCount { get; }
        public int AbstainedCount { get; }
        public long OpenedAtTick { get; }

        public SleepVoteBinding(VoteSnapshot vote)
        {
            Status = vote.Status;
            Category = vote.Proposal.Category;
            TargetId = vote.Proposal.TargetId ?? string.Empty;
            EligibleCount = vote.EligibleCount;
            VotingPoolCount = vote.VotingPoolCount;
            YesCount = vote.YesCount;
            NoCount = vote.NoCount;
            SilentCount = vote.SilentCount;
            AbstainedCount = vote.AbstainedCount;
            OpenedAtTick = vote.OpenedAtTick;
        }

        public bool Equals(SleepVoteBinding other) =>
            Status == other.Status &&
            Category == other.Category &&
            string.Equals(TargetId, other.TargetId, StringComparison.Ordinal) &&
            EligibleCount == other.EligibleCount &&
            VotingPoolCount == other.VotingPoolCount &&
            YesCount == other.YesCount &&
            NoCount == other.NoCount &&
            SilentCount == other.SilentCount &&
            AbstainedCount == other.AbstainedCount &&
            OpenedAtTick == other.OpenedAtTick;

        public override bool Equals(object? obj) => obj is SleepVoteBinding other && Equals(other);

        public override int GetHashCode()
        {
            Span<byte> buf = stackalloc byte[8];
            ulong hash = StableHash.FnvOffsetBasis;
            BinaryPrimitives.WriteInt32LittleEndian(buf, (int)Status);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), (int)Category);
            hash = StableHash.Fnv1a64(buf, hash);
            BinaryPrimitives.WriteInt32LittleEndian(buf, EligibleCount);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), VotingPoolCount);
            hash = StableHash.Fnv1a64(buf, hash);
            BinaryPrimitives.WriteInt32LittleEndian(buf, YesCount);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), NoCount);
            hash = StableHash.Fnv1a64(buf, hash);
            BinaryPrimitives.WriteInt32LittleEndian(buf, SilentCount);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), AbstainedCount);
            hash = StableHash.Fnv1a64(buf, hash);
            BinaryPrimitives.WriteInt64LittleEndian(buf, OpenedAtTick);
            hash = StableHash.Fnv1a64(buf, hash);
            ulong targetHash = StableHash.Fnv1a64(TargetId ?? string.Empty);
            BinaryPrimitives.WriteUInt64LittleEndian(buf, targetHash);
            hash = StableHash.Fnv1a64(buf, hash);
            ulong mixed = StableHash.Mix64(hash);
            return unchecked((int)(mixed ^ (mixed >> 32)));
        }

        public static bool operator ==(SleepVoteBinding left, SleepVoteBinding right) => left.Equals(right);

        public static bool operator !=(SleepVoteBinding left, SleepVoteBinding right) => !left.Equals(right);
    }

    /// <summary>Serializable in-memory snapshot of one <see cref="SleepFlowCommit"/> instance.</summary>
    public sealed class SleepFlowCommitState
    {
        public long NextOperationId { get; }
        public SleepPendingWriteState? ActiveWrite { get; }
        public SleepRetryWriteState? RetryState { get; }
        public IReadOnlyList<SleepRunOrigin> CompletedOrigins { get; }

        internal SleepFlowCommitState(
            long nextOperationId,
            SleepPendingWriteState? activeWrite,
            SleepRetryWriteState? retryState,
            SleepRunOrigin[] completedOrigins)
        {
            NextOperationId = nextOperationId;
            ActiveWrite = activeWrite;
            RetryState = retryState;
            CompletedOrigins = Array.AsReadOnly(completedOrigins);
        }
    }

    /// <summary>Captured state of an in-flight night write awaiting <see cref="SleepFlowCommit.CompleteWrite"/>.</summary>
    public sealed class SleepPendingWriteState
    {
        public SleepRunOrigin Origin { get; }
        public SleepFlowStateKey Writing { get; }
        public long OperationId { get; }
        public long Attempt { get; }
        public int PendingDay { get; }
        public ulong PendingHash { get; }
        public IReadOnlyList<double> Fatigue { get; }
        public double Recovery { get; }
        public SleepVoteBinding? Vote { get; }
        public long ElapsedDayTicks { get; }
        public bool FromHostGate { get; }

        internal SleepPendingWriteState(
            SleepRunOrigin origin,
            SleepFlowStateKey writing,
            long operationId,
            long attempt,
            int pendingDay,
            ulong pendingHash,
            double[] fatigue,
            double recovery,
            SleepVoteBinding? vote,
            long elapsedDayTicks,
            bool fromHostGate)
        {
            Origin = origin;
            Writing = writing;
            OperationId = operationId;
            Attempt = attempt;
            PendingDay = pendingDay;
            PendingHash = pendingHash;
            Fatigue = Array.AsReadOnly(fatigue);
            Recovery = recovery;
            Vote = vote;
            ElapsedDayTicks = elapsedDayTicks;
            FromHostGate = fromHostGate;
        }
    }

    /// <summary>Captured state of a failed night write eligible for retry from <see cref="RetryFrom"/>.</summary>
    public sealed class SleepRetryWriteState
    {
        public SleepRunOrigin Origin { get; }
        public SleepFlowStateKey RetryFrom { get; }
        public IReadOnlyList<double> Fatigue { get; }
        public double Recovery { get; }
        public SleepVoteBinding? Vote { get; }
        public long ElapsedDayTicks { get; }
        public bool FromHostGate { get; }

        internal SleepRetryWriteState(
            SleepRunOrigin origin,
            SleepFlowStateKey retryFrom,
            double[] fatigue,
            double recovery,
            SleepVoteBinding? vote,
            long elapsedDayTicks,
            bool fromHostGate)
        {
            Origin = origin;
            RetryFrom = retryFrom;
            Fatigue = Array.AsReadOnly(fatigue);
            Recovery = recovery;
            Vote = vote;
            ElapsedDayTicks = elapsedDayTicks;
            FromHostGate = fromHostGate;
        }
    }

    /// <summary>
    /// R14-R17. Deterministic per-run host pipeline connecting accepted sleep to night RunSave staging
    /// and write completion. Keep one instance per run (or save/restore via <see cref="CaptureState"/> /
    /// <see cref="Restore"/>). Supports both:
    /// <list type="bullet">
    /// <item><description>Standalone path: <see cref="RunFlowSnapshot"/> + <see cref="SleepSession"/> + <see cref="NightSaveTransition"/>.</description></item>
    /// <item><description>Host gate path: <see cref="HostDayClock"/> + <see cref="SleepEligibilityGate"/> + <see cref="NightSaveTransition"/>
    /// (accepting a clock already moved into <see cref="RunFlowState.NightWrite"/> by
    /// <see cref="SleepEligibilityGate.TryConsumeSleepDecision"/> without re-applying <see cref="RunFlowInput.SleepAccepted"/>,
    /// and resetting <see cref="HostDayClock.ElapsedDayTicks"/> to 0 on <see cref="RunFlowInput.SaveWritten"/>).</description></item>
    /// </list>
    /// All state matching uses deterministic value keys (<see cref="SleepRunOrigin"/>, <see cref="SleepFlowStateKey"/>,
    /// operation token, and pending save hash) so <see cref="RunFlowSnapshot.Deserialize"/> round-trips work identically.
    /// </summary>
    public sealed class SleepFlowCommit
    {
        private sealed class SessionCommitRecord
        {
            public readonly SleepRunOrigin Origin;
            public readonly double[] Fatigue;
            public readonly double Recovery;
            public readonly SleepVoteBinding? Vote;
            public bool RetryOpen;
            public SleepFlowStateKey RetryFrom;

            public SessionCommitRecord(SleepRunOrigin origin, double[] fatigue, double recovery, SleepVoteBinding? vote)
            {
                Origin = origin;
                Fatigue = fatigue;
                Recovery = recovery;
                Vote = vote;
            }
        }

        private sealed class ActiveWriteRecord
        {
            public readonly SleepRunOrigin Origin;
            public readonly SleepFlowStateKey Writing;
            public readonly long OperationId;
            public readonly long Attempt;
            public readonly int PendingDay;
            public readonly ulong PendingHash;
            public readonly double[] Fatigue;
            public readonly double Recovery;
            public readonly SleepVoteBinding? Vote;
            public readonly long ElapsedDayTicks;
            public readonly bool FromHostGate;
            public readonly SessionCommitRecord? SessionRecord;

            public ActiveWriteRecord(
                SleepRunOrigin origin,
                SleepFlowStateKey writing,
                long operationId,
                long attempt,
                int pendingDay,
                ulong pendingHash,
                double[] fatigue,
                double recovery,
                SleepVoteBinding? vote,
                long elapsedDayTicks,
                bool fromHostGate,
                SessionCommitRecord? sessionRecord)
            {
                Origin = origin;
                Writing = writing;
                OperationId = operationId;
                Attempt = attempt;
                PendingDay = pendingDay;
                PendingHash = pendingHash;
                Fatigue = fatigue;
                Recovery = recovery;
                Vote = vote;
                ElapsedDayTicks = elapsedDayTicks;
                FromHostGate = fromHostGate;
                SessionRecord = sessionRecord;
            }

            public SleepPendingWriteState ToSnapshot() =>
                new SleepPendingWriteState(Origin, Writing, OperationId, Attempt, PendingDay, PendingHash,
                    CopyArray(Fatigue), Recovery, Vote, ElapsedDayTicks, FromHostGate);
        }

        private sealed class RetryRecord
        {
            public readonly SleepRunOrigin Origin;
            public readonly SleepFlowStateKey RetryFrom;
            public readonly double[] Fatigue;
            public readonly double Recovery;
            public readonly SleepVoteBinding? Vote;
            public readonly long ElapsedDayTicks;
            public readonly bool FromHostGate;

            public RetryRecord(
                SleepRunOrigin origin,
                SleepFlowStateKey retryFrom,
                double[] fatigue,
                double recovery,
                SleepVoteBinding? vote,
                long elapsedDayTicks,
                bool fromHostGate)
            {
                Origin = origin;
                RetryFrom = retryFrom;
                Fatigue = fatigue;
                Recovery = recovery;
                Vote = vote;
                ElapsedDayTicks = elapsedDayTicks;
                FromHostGate = fromHostGate;
            }

            public SleepRetryWriteState ToSnapshot() =>
                new SleepRetryWriteState(Origin, RetryFrom, CopyArray(Fatigue), Recovery, Vote,
                    ElapsedDayTicks, FromHostGate);
        }

        private readonly Dictionary<SleepSession, SessionCommitRecord> _sessionRecords =
            new Dictionary<SleepSession, SessionCommitRecord>();
        private readonly HashSet<SleepRunOrigin> _completedOrigins = new HashSet<SleepRunOrigin>();

        private long _nextOperationId;
        private ActiveWriteRecord? _activeWrite;
        private RetryRecord? _retryState;

        public SleepFlowCommit()
        {
        }

        /// <summary>
        /// Captures the deterministic commit state (pending write, retry info, completed origins, operation counter).
        /// Note: <see cref="SleepSession"/> has no serializable ID, so after restore a repeated completed day is
        /// protected by <c>_completedOrigins</c>, while a retry within the same day is bound through <c>_retryState</c>.
        /// </summary>
        public SleepFlowCommitState CaptureState()
        {
            var completed = new SleepRunOrigin[_completedOrigins.Count];
            int i = 0;
            foreach (SleepRunOrigin origin in _completedOrigins)
            {
                completed[i++] = origin;
            }
            Array.Sort(completed, CompareOrigins);

            return new SleepFlowCommitState(
                _nextOperationId,
                _activeWrite?.ToSnapshot(),
                _retryState?.ToSnapshot(),
                completed);
        }

        /// <summary>
        /// Restores a <see cref="SleepFlowCommit"/> instance from a previously captured <see cref="SleepFlowCommitState"/>.
        /// Note: <see cref="SleepSession"/> has no serializable ID, so in-memory session records are not restored;
        /// completed days remain protected by <c>_completedOrigins</c> and same-day retries are validated via <c>_retryState</c>.
        /// </summary>
        public static SleepFlowCommit Restore(SleepFlowCommitState state)
        {
            if (state == null) throw new ArgumentNullException(nameof(state));
            if (state.NextOperationId < 0) throw new ArgumentOutOfRangeException(nameof(state));

            var commit = new SleepFlowCommit
            {
                _nextOperationId = state.NextOperationId
            };

            if (state.CompletedOrigins != null)
            {
                for (int i = 0; i < state.CompletedOrigins.Count; i++)
                {
                    commit._completedOrigins.Add(state.CompletedOrigins[i]);
                }
            }

            if (state.ActiveWrite != null)
            {
                var aw = state.ActiveWrite;
                commit._activeWrite = new ActiveWriteRecord(
                    aw.Origin,
                    aw.Writing,
                    aw.OperationId,
                    aw.Attempt,
                    aw.PendingDay,
                    aw.PendingHash,
                    CopyList(aw.Fatigue),
                    aw.Recovery,
                    aw.Vote,
                    aw.ElapsedDayTicks,
                    aw.FromHostGate,
                    sessionRecord: null);
            }

            if (state.RetryState != null)
            {
                var rs = state.RetryState;
                commit._retryState = new RetryRecord(
                    rs.Origin,
                    rs.RetryFrom,
                    CopyList(rs.Fatigue),
                    rs.Recovery,
                    rs.Vote,
                    rs.ElapsedDayTicks,
                    rs.FromHostGate);
            }

            return commit;
        }

        /// <summary>
        /// Standalone path: feeds SleepAccepted to RunFlow when <paramref name="session"/> has accepted sleep,
        /// days/clocks/recovery/mode match, participant <paramref name="fatigue"/> matches pre-sleep values
        /// (preventing double subtraction of recovery), and coop <paramref name="vote"/> matches the session,
        /// then stages the night save with the session's elapsed day ticks.
        /// </summary>
        public SleepFlowCommitResult AcceptSleep(RunFlowSnapshot snapshot, NightSaveTransition night,
            SleepSession session, IReadOnlyList<double> fatigue, VoteSnapshot? vote = null)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            return AcceptWithSession(snapshot, clock: null, night, session, fatigue, vote);
        }

        /// <summary>
        /// Host-clock + <see cref="SleepSession"/> path: validates identically to the snapshot overload and applies
        /// <see cref="RunFlowInput.SleepAccepted"/> through <paramref name="clock"/> only after staging succeeds.
        /// </summary>
        public SleepFlowCommitResult AcceptSleep(HostDayClock clock, NightSaveTransition night,
            SleepSession session, IReadOnlyList<double> fatigue, VoteSnapshot? vote = null)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            return AcceptWithSession(clock.Flow, clock, night, session, fatigue, vote);
        }

        /// <summary>
        /// Host-clock + <see cref="SleepEligibilityGate"/> path (#1445 -&gt; #1444):
        /// <list type="bullet">
        /// <item><description>When <paramref name="clock"/> is already in <see cref="RunFlowState.NightWrite"/>
        /// (transitioned by <see cref="SleepEligibilityGate.TryConsumeSleepDecision"/>), stages the night save
        /// WITHOUT calling <see cref="RunFlowInput.SleepAccepted"/> again.</description></item>
        /// <item><description>When <paramref name="clock"/> is in <see cref="RunFlowState.StageDay"/> after a failed
        /// write, accepts a retry only from the exact returned snapshot with matching fatigue, recovery, vote,
        /// elapsed day ticks and schedule, then applies <see cref="RunFlowInput.SleepAccepted"/> to <paramref name="clock"/>
        /// and stages the retry.</description></item>
        /// </list>
        /// </summary>
        public SleepFlowCommitResult AcceptSleep(HostDayClock clock, NightSaveTransition night,
            IReadOnlyList<double> fatigue, VoteSnapshot? vote = null)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            if (night == null) throw new ArgumentNullException(nameof(night));
            if (fatigue == null) throw new ArgumentNullException(nameof(fatigue));

            RunFlowSnapshot snapshot = clock.Flow;
            SleepRunOrigin origin = SleepRunOrigin.From(snapshot);
            SleepFlowStateKey flowKey = SleepFlowStateKey.From(snapshot);

            if (snapshot.State == RunFlowState.NightWrite)
            {
                if (_completedOrigins.Contains(origin))
                    return RejectResult(SleepFlowCommitStatus.Duplicate, snapshot);

                if (_activeWrite != null)
                    return RejectResult(
                        _activeWrite.Origin.Equals(origin) ? SleepFlowCommitStatus.Duplicate : SleepFlowCommitStatus.Rejected,
                        snapshot);

                if (snapshot.Phase != DayPhase.FreeTime || !clock.CanSleep ||
                    snapshot.Day == int.MaxValue || RunScoringCalculator.IsDayLimitReached(snapshot.Day) ||
                    night.Day != snapshot.Day || night.Pending != null ||
                    !night.Clock.HasSameSchedule(clock.PhaseClock))
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                if (!TryValidateFatigue(fatigue, out double[] values))
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                SleepVoteBinding? voteBinding = null;
                if (night.IsCoop)
                {
                    if (!IsValidCoopSleepVote(vote))
                        return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);
                    voteBinding = new SleepVoteBinding(vote!.Value);
                }

                if (!night.TrySleep(clock.ElapsedDayTicks, values, vote))
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                NightSave pending = night.Pending!;
                long operationId = checked(++_nextOperationId);
                var writeAttempt = new SleepWriteAttempt(pending.Attempt, operationId);
                _retryState = null;
                _activeWrite = new ActiveWriteRecord(
                    origin,
                    flowKey,
                    operationId,
                    pending.Attempt,
                    pending.Day,
                    pending.ComputeHash(),
                    values,
                    night.Recovery,
                    voteBinding,
                    clock.ElapsedDayTicks,
                    fromHostGate: true,
                    sessionRecord: null);

                return new SleepFlowCommitResult(SleepFlowCommitStatus.NightWriteRequested, snapshot, null, pending, writeAttempt);
            }

            if (snapshot.State == RunFlowState.StageDay)
            {
                if (_completedOrigins.Contains(origin))
                    return RejectResult(SleepFlowCommitStatus.Duplicate, snapshot);

                if (_activeWrite != null)
                    return RejectResult(
                        _activeWrite.Origin.Equals(origin) ? SleepFlowCommitStatus.Duplicate : SleepFlowCommitStatus.Rejected,
                        snapshot);

                RetryRecord? retry = _retryState;
                if (retry == null || !retry.FromHostGate ||
                    !retry.Origin.Equals(origin) || !retry.RetryFrom.Equals(flowKey))
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                if (snapshot.Phase != DayPhase.FreeTime || !clock.CanSleep ||
                    snapshot.Day == int.MaxValue || RunScoringCalculator.IsDayLimitReached(snapshot.Day) ||
                    night.Day != snapshot.Day || night.Pending != null ||
                    night.Recovery != retry.Recovery ||
                    !night.Clock.HasSameSchedule(clock.PhaseClock) ||
                    clock.ElapsedDayTicks != retry.ElapsedDayTicks)
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                if (!TryValidateFatigue(fatigue, out _) || !AreFatigueEqual(retry.Fatigue, fatigue))
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                SleepVoteBinding? voteBinding = null;
                if (night.IsCoop != retry.Vote.HasValue)
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);
                if (night.IsCoop)
                {
                    if (!IsValidCoopSleepVote(vote))
                        return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);
                    voteBinding = new SleepVoteBinding(vote!.Value);
                    if (!retry.Vote.HasValue || !retry.Vote.Value.Equals(voteBinding.Value))
                        return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);
                }

                var pureStep = RunFlow.Apply(snapshot, RunFlowInput.SleepAccepted());
                if (!pureStep.Accepted)
                    return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, pureStep, null);

                if (!night.TrySleep(clock.ElapsedDayTicks, retry.Fatigue, vote))
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                var appliedStep = clock.Apply(RunFlowInput.SleepAccepted());
                NightSave pending = night.Pending!;
                long operationId = checked(++_nextOperationId);
                var writeAttempt = new SleepWriteAttempt(pending.Attempt, operationId);
                _retryState = null;
                _activeWrite = new ActiveWriteRecord(
                    origin,
                    SleepFlowStateKey.From(appliedStep.Snapshot),
                    operationId,
                    pending.Attempt,
                    pending.Day,
                    pending.ComputeHash(),
                    retry.Fatigue,
                    night.Recovery,
                    voteBinding,
                    clock.ElapsedDayTicks,
                    fromHostGate: true,
                    sessionRecord: null);

                return new SleepFlowCommitResult(SleepFlowCommitStatus.NightWriteRequested, appliedStep.Snapshot, appliedStep, pending, writeAttempt);
            }

            return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);
        }

        /// <summary>
        /// Reports the host's write result for the exact write operation token returned by this instance.
        /// Returns <see cref="SleepFlowCommitStatus.Rejected"/> on invalid flow state, day limit reached, or day mismatch
        /// between <paramref name="snapshot"/>, <paramref name="night"/>, and an active pending save.
        /// Returns <see cref="SleepFlowCommitStatus.Duplicate"/> when there is no pending save or no matching active write
        /// for the token, flow state key, or pending save hash/day.
        /// </summary>
        public SleepFlowCommitResult CompleteWrite(RunFlowSnapshot snapshot, NightSaveTransition night,
            SleepWriteAttempt writeAttempt, bool success)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            return CompleteWriteCore(snapshot, clock: null, night, writeAttempt, success);
        }

        /// <summary>
        /// Reports the host's write result through <paramref name="clock"/>. On success calls
        /// <see cref="HostDayClock.Apply"/> with <see cref="RunFlowInput.SaveWritten"/> (resetting
        /// <see cref="HostDayClock.ElapsedDayTicks"/> to 0 and advancing to Day N+1 Feeding). On failure calls
        /// <see cref="RunFlowInput.SaveFailed"/> (keeping Day N FreeTime and preserving elapsed ticks for retry).
        /// </summary>
        public SleepFlowCommitResult CompleteWrite(HostDayClock clock, NightSaveTransition night,
            SleepWriteAttempt writeAttempt, bool success)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            return CompleteWriteCore(clock.Flow, clock, night, writeAttempt, success);
        }

        private SleepFlowCommitResult AcceptWithSession(
            RunFlowSnapshot snapshot,
            HostDayClock? clock,
            NightSaveTransition night,
            SleepSession session,
            IReadOnlyList<double> fatigue,
            VoteSnapshot? vote)
        {
            if (night == null) throw new ArgumentNullException(nameof(night));
            if (session == null) throw new ArgumentNullException(nameof(session));
            if (fatigue == null) throw new ArgumentNullException(nameof(fatigue));

            if (session.Status != SleepSessionStatus.Asleep)
                return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

            if (night.Recovery != session.Recovery ||
                night.Day != snapshot.Day ||
                snapshot.Day == int.MaxValue ||
                RunScoringCalculator.IsDayLimitReached(snapshot.Day) ||
                night.IsCoop != (session.Mode == SleepSessionMode.Online) ||
                !night.Clock.HasSameSchedule(session.DayClock) ||
                (clock != null && !night.Clock.HasSameSchedule(clock.PhaseClock)))
                return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

            SleepVoteBinding? voteBinding = null;
            if (night.IsCoop)
            {
                if (!IsValidCoopSleepVote(vote) ||
                    vote!.Value.YesCount != session.YesCount ||
                    vote.Value.VotingPoolCount != session.VotingPoolCount)
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);
                voteBinding = new SleepVoteBinding(vote.Value);
            }

            SleepRunOrigin origin = SleepRunOrigin.From(snapshot);
            SleepFlowStateKey flowKey = SleepFlowStateKey.From(snapshot);

            if (_activeWrite != null && !_activeWrite.Origin.Equals(origin))
                return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

            if (_sessionRecords.TryGetValue(session, out SessionCommitRecord? existingSession))
            {
                if (!existingSession.Origin.Equals(origin) ||
                    !existingSession.RetryOpen ||
                    !existingSession.RetryFrom.Equals(flowKey))
                    return RejectResult(SleepFlowCommitStatus.Duplicate, snapshot);

                if (existingSession.Recovery != night.Recovery ||
                    !TryValidateFatigue(fatigue, out _) ||
                    !AreFatigueEqual(existingSession.Fatigue, fatigue))
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                if (night.IsCoop != existingSession.Vote.HasValue)
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                if (night.IsCoop && (!existingSession.Vote.HasValue || !existingSession.Vote.Value.Equals(voteBinding!.Value)))
                    return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);
            }
            else
            {
                if (_completedOrigins.Contains(origin) ||
                    (_activeWrite != null && _activeWrite.Origin.Equals(origin)))
                    return RejectResult(SleepFlowCommitStatus.Duplicate, snapshot);

                if (_retryState != null && _retryState.Origin.Equals(origin))
                {
                    if (_retryState.FromHostGate)
                        return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                    if (!_retryState.RetryFrom.Equals(flowKey))
                        return RejectResult(SleepFlowCommitStatus.Duplicate, snapshot);

                    if (!HasSessionRecordForOrigin(origin))
                    {
                        if (_retryState.Recovery != night.Recovery ||
                            !TryValidateFatigue(fatigue, out _) ||
                            !AreFatigueEqual(_retryState.Fatigue, fatigue))
                            return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                        if (night.IsCoop != _retryState.Vote.HasValue)
                            return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

                        if (night.IsCoop && (!_retryState.Vote.HasValue || !_retryState.Vote.Value.Equals(voteBinding!.Value)))
                            return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);
                    }
                }
            }

            if (night.Pending != null)
                return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

            if (!TryValidateFatigueAgainstSession(fatigue, session, out double[] validatedValues))
                return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

            var pureStep = RunFlow.Apply(snapshot, RunFlowInput.SleepAccepted());
            if (!pureStep.Accepted)
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, pureStep, null);

            double[] values = existingSession?.Fatigue ?? validatedValues;
            if (!night.TrySleep(session.ElapsedDayTicks, values, vote))
                return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

            var appliedStep = clock == null ? pureStep : clock.Apply(RunFlowInput.SleepAccepted());
            NightSave pending = night.Pending!;
            long operationId = checked(++_nextOperationId);
            var writeAttempt = new SleepWriteAttempt(pending.Attempt, operationId);

            SessionCommitRecord sessionRecord = existingSession ??
                new SessionCommitRecord(origin, values, night.Recovery, voteBinding);
            sessionRecord.RetryOpen = false;
            _sessionRecords[session] = sessionRecord;

            _retryState = null;
            _activeWrite = new ActiveWriteRecord(
                origin,
                SleepFlowStateKey.From(appliedStep.Snapshot),
                operationId,
                pending.Attempt,
                pending.Day,
                pending.ComputeHash(),
                values,
                night.Recovery,
                voteBinding,
                session.ElapsedDayTicks,
                fromHostGate: false,
                sessionRecord: sessionRecord);

            return new SleepFlowCommitResult(SleepFlowCommitStatus.NightWriteRequested, appliedStep.Snapshot, appliedStep, pending, writeAttempt);
        }

        private SleepFlowCommitResult CompleteWriteCore(
            RunFlowSnapshot snapshot,
            HostDayClock? clock,
            NightSaveTransition night,
            SleepWriteAttempt writeAttempt,
            bool success)
        {
            if (night == null) throw new ArgumentNullException(nameof(night));

            var input = success ? RunFlowInput.SaveWritten() : RunFlowInput.SaveFailed();
            if (snapshot.State != RunFlowState.NightWrite)
            {
                var rejected = RunFlow.Apply(snapshot, input);
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, rejected, null);
            }

            if (snapshot.Day == int.MaxValue ||
                RunScoringCalculator.IsDayLimitReached(snapshot.Day))
                return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

            NightSave? pending = night.Pending;
            if (pending == null)
                return RejectResult(SleepFlowCommitStatus.Duplicate, snapshot);

            if (night.Day != snapshot.Day || pending.Day != snapshot.Day + 1)
                return RejectResult(SleepFlowCommitStatus.Rejected, snapshot);

            ActiveWriteRecord? active = _activeWrite;
            if (active == null ||
                pending.Attempt != writeAttempt.Attempt ||
                writeAttempt.OperationId != active.OperationId ||
                !active.Writing.Equals(SleepFlowStateKey.From(snapshot)) ||
                pending.Day != active.PendingDay ||
                pending.ComputeHash() != active.PendingHash)
                return RejectResult(SleepFlowCommitStatus.Duplicate, snapshot);

            var pureStep = RunFlow.Apply(snapshot, input);
            if (!pureStep.Accepted || !night.CompleteWrite(writeAttempt.Attempt, success))
                return new SleepFlowCommitResult(SleepFlowCommitStatus.Rejected, snapshot, pureStep, null);

            var appliedStep = clock == null ? pureStep : clock.Apply(input);
            _activeWrite = null;

            if (success)
            {
                _completedOrigins.Add(active.Origin);
                _retryState = null;
                if (active.SessionRecord != null)
                    active.SessionRecord.RetryOpen = false;
                return new SleepFlowCommitResult(SleepFlowCommitStatus.SaveConfirmed, appliedStep.Snapshot, appliedStep, night.Confirmed);
            }

            SleepFlowStateKey retryKey = SleepFlowStateKey.From(appliedStep.Snapshot);
            _retryState = new RetryRecord(
                active.Origin,
                retryKey,
                active.Fatigue,
                active.Recovery,
                active.Vote,
                active.ElapsedDayTicks,
                active.FromHostGate);
            if (active.SessionRecord != null)
            {
                active.SessionRecord.RetryOpen = true;
                active.SessionRecord.RetryFrom = retryKey;
            }
            return new SleepFlowCommitResult(SleepFlowCommitStatus.SaveRetryAllowed, appliedStep.Snapshot, appliedStep, null);
        }

        private bool HasSessionRecordForOrigin(SleepRunOrigin origin)
        {
            foreach (SessionCommitRecord record in _sessionRecords.Values)
            {
                if (record.Origin.Equals(origin))
                    return true;
            }
            return false;
        }

        private static bool IsValidCoopSleepVote(VoteSnapshot? vote) =>
            vote.HasValue &&
            vote.Value.Status == VoteStatus.Passed &&
            vote.Value.Proposal.Category == VoteCategory.IrreversibleSharedAction &&
            string.Equals(vote.Value.Proposal.TargetId, NightSaveTransition.SleepVoteTarget, StringComparison.Ordinal) &&
            vote.Value.YesCount >= 1 &&
            vote.Value.VotingPoolCount >= vote.Value.YesCount;

        private static bool TryValidateFatigue(IReadOnlyList<double> fatigue, out double[] copy)
        {
            if (fatigue.Count == 0)
            {
                copy = Array.Empty<double>();
                return false;
            }

            var values = new double[fatigue.Count];
            for (int i = 0; i < fatigue.Count; i++)
            {
                double value = fatigue[i];
                if (double.IsNaN(value) || double.IsInfinity(value) ||
                    value < PigFatigueModel.MinFatigue || value > PigFatigueModel.MaxFatigue)
                {
                    copy = Array.Empty<double>();
                    return false;
                }
                values[i] = value;
            }

            copy = values;
            return true;
        }

        private static bool TryValidateFatigueAgainstSession(
            IReadOnlyList<double> fatigue, SleepSession session, out double[] copy)
        {
            double[] expectedRecovered = session.GetRecoveredFatigueValues();
            if (fatigue.Count != expectedRecovered.Length || !TryValidateFatigue(fatigue, out double[] values))
            {
                copy = Array.Empty<double>();
                return false;
            }

            double recovery = session.Recovery;
            for (int i = 0; i < values.Length; i++)
            {
                double actualRecovered = Math.Max(PigFatigueModel.MinFatigue, values[i] - recovery);
                if (actualRecovered != expectedRecovered[i])
                {
                    copy = Array.Empty<double>();
                    return false;
                }
            }

            copy = values;
            return true;
        }

        private static bool AreFatigueEqual(double[] expected, IReadOnlyList<double> actual)
        {
            if (expected.Length != actual.Count) return false;
            for (int i = 0; i < expected.Length; i++)
            {
                if (expected[i] != actual[i]) return false;
            }
            return true;
        }

        private static double[] CopyArray(double[] source)
        {
            var copy = new double[source.Length];
            for (int i = 0; i < source.Length; i++) copy[i] = source[i];
            return copy;
        }

        private static double[] CopyList(IReadOnlyList<double> source)
        {
            var copy = new double[source.Count];
            for (int i = 0; i < source.Count; i++) copy[i] = source[i];
            return copy;
        }

        private static int CompareOrigins(SleepRunOrigin a, SleepRunOrigin b)
        {
            int c = a.Generation.CompareTo(b.Generation);
            if (c != 0) return c;
            c = a.Stage.CompareTo(b.Stage);
            if (c != 0) return c;
            return a.Day.CompareTo(b.Day);
        }

        private static SleepFlowCommitResult RejectResult(SleepFlowCommitStatus status, RunFlowSnapshot snapshot) =>
            new SleepFlowCommitResult(status, snapshot, null, null);
    }
}
