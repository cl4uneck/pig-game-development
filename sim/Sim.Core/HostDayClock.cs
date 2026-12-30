using System;
using System.Buffers.Binary;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Outcome of one <see cref="HostDayClock.Step"/> call.</summary>
    public readonly struct HostDayClockStepResult
    {
        public PauseDecision PauseDecision { get; }
        public long AdvancedTicks { get; }
        public long TotalTicks { get; }
        public long ElapsedDayTicks { get; }
        public DayPhaseState DayPhaseState { get; }
        public RunFlowSnapshot Flow { get; }
        public IReadOnlyList<DayPhaseEdge> Edges { get; }
        public IReadOnlyList<RunFlowStep> FlowSteps { get; }
        public VoteSnapshot? VoteSnapshot { get; }

        public DayPhase Phase => DayPhaseState.Phase;
        public long? TicksUntilNextBoundary => DayPhaseState.TicksUntilNextBoundary;
        public bool CanSleep => DayPhaseState.CanSleep;

        internal HostDayClockStepResult(
            PauseDecision pauseDecision,
            long advancedTicks,
            long totalTicks,
            long elapsedDayTicks,
            DayPhaseState dayPhaseState,
            RunFlowSnapshot flow,
            IReadOnlyList<DayPhaseEdge> edges,
            IReadOnlyList<RunFlowStep> flowSteps,
            VoteSnapshot? voteSnapshot)
        {
            PauseDecision = pauseDecision;
            AdvancedTicks = advancedTicks;
            TotalTicks = totalTicks;
            ElapsedDayTicks = elapsedDayTicks;
            DayPhaseState = dayPhaseState;
            Flow = flow;
            Edges = edges;
            FlowSteps = flowSteps;
            VoteSnapshot = voteSnapshot;
        }
    }

    /// <summary>
    /// Host-authoritative day and timer coordinator (R13-R17, R27, killtest-spec section 10).
    /// Connects <see cref="PausePolicy"/>, <see cref="SimTick"/>, <see cref="DayPhaseClock"/>,
    /// <see cref="DayPhaseDriver"/>, <see cref="RunFlow"/>, and an optional active <see cref="CoopVoteSession"/>.
    /// Elapsed day ticks are tracked separately from total simulation ticks.
    /// </summary>
    public sealed class HostDayClock
    {
        public SimTick SimTick { get; }
        public DayPhaseClock PhaseClock { get; }
        public CoopVoteSession? VoteSession { get; }
        public RunFlowSnapshot Flow { get; private set; }

        public long TotalTicks => SimTick.Current;
        public long ElapsedDayTicks { get; private set; }
        private (int Generation, int Stage, string ForkId, string BranchId)? _lockedFork;
        public DayPhaseState DayPhaseState => PhaseClock.GetState(ElapsedDayTicks);
        public DayPhase Phase => DayPhaseState.Phase;
        public long? TicksUntilNextBoundary => DayPhaseState.TicksUntilNextBoundary;
        public bool CanSleep => DayPhaseState.CanSleep;

        public HostDayClock(
            DayPhaseClock phaseClock,
            SimTick? simTick = null,
            RunFlowSnapshot? initialFlow = null,
            CoopVoteSession? voteSession = null,
            long initialElapsedDayTicks = 0)
        {
            PhaseClock = phaseClock ?? throw new ArgumentNullException(nameof(phaseClock));
            if (initialElapsedDayTicks < 0)
                throw new ArgumentOutOfRangeException(nameof(initialElapsedDayTicks));

            SimTick = simTick ?? new SimTick();
            Flow = initialFlow ?? RunFlow.Start();
            VoteSession = voteSession;

            var dayState = PhaseClock.GetState(initialElapsedDayTicks);
            if (Flow.Day > 0 && Flow.Phase != dayState.Phase)
            {
                throw new ArgumentException(
                    $"Initial elapsed day ticks ({initialElapsedDayTicks}) is in phase {dayState.Phase}, which does not match RunFlow phase {Flow.Phase}.",
                    nameof(initialElapsedDayTicks));
            }

            ElapsedDayTicks = initialElapsedDayTicks;
        }

        public static bool IsDayClockRunningState(RunFlowState state) =>
            state == RunFlowState.StageDay ||
            state == RunFlowState.ForkVote ||
            state == RunFlowState.DeathTag;

        /// <summary>
        /// Evaluates <see cref="PausePolicy"/> at the current host tick and advances <see cref="SimTick"/>,
        /// <see cref="CoopVoteSession"/>, and (during <see cref="RunFlowState.StageDay"/>,
        /// <see cref="RunFlowState.ForkVote"/>, or <see cref="RunFlowState.DeathTag"/>) day ticks and
        /// <see cref="DayPhaseDriver"/> boundaries.
        /// Skipped paused ticks are never accumulated or replayed when unpaused.
        /// </summary>
        public HostDayClockStepResult Step(PlayMode mode, bool overlayOpen, long ticks = 1)
        {
            if (!Enum.IsDefined(typeof(PlayMode), mode))
                throw new ArgumentOutOfRangeException(nameof(mode));
            if (ticks < 0)
                throw new ArgumentOutOfRangeException(nameof(ticks));

            var pause = PausePolicy.Decide(new PauseInput(SimTick.Current, mode, overlayOpen));
            if (!pause.ShouldAdvanceTick || ticks == 0)
            {
                return new HostDayClockStepResult(
                    pause,
                    0,
                    TotalTicks,
                    ElapsedDayTicks,
                    DayPhaseState,
                    Flow,
                    Array.Empty<DayPhaseEdge>(),
                    Array.Empty<RunFlowStep>(),
                    VoteSession?.GetSnapshot());
            }

            _ = checked(SimTick.Current + ticks);
            bool dayRunning = IsDayClockRunningState(Flow.State);
            long nextDayTicks = dayRunning ? checked(ElapsedDayTicks + ticks) : ElapsedDayTicks;

            for (long i = 0; i < ticks; i++)
            {
                SimTick.Advance();
            }

            VoteSnapshot? voteSnapshot = VoteSession != null ? VoteSession.Step(SimTick.Current) : null;

            IReadOnlyList<DayPhaseEdge> edges;
            IReadOnlyList<RunFlowStep> flowSteps;
            if (dayRunning)
            {
                long fromDayTicks = ElapsedDayTicks;
                ElapsedDayTicks = nextDayTicks;
                var driverResult = DayPhaseDriver.Step(PhaseClock, Flow, fromDayTicks, ElapsedDayTicks);
                Flow = driverResult.Snapshot;
                edges = driverResult.Edges;
                flowSteps = driverResult.Steps;
            }
            else
            {
                edges = Array.Empty<DayPhaseEdge>();
                flowSteps = Array.Empty<RunFlowStep>();
            }

            return new HostDayClockStepResult(
                pause,
                ticks,
                TotalTicks,
                ElapsedDayTicks,
                DayPhaseState,
                Flow,
                edges,
                flowSteps,
                voteSnapshot);
        }

        /// <summary>
        /// Applies a non-time <see cref="RunFlowInput"/> to the host flow state.
        /// Resets <see cref="ElapsedDayTicks"/> to zero on <see cref="RunFlowInputKind.SaveWritten"/>,
        /// <see cref="RunFlowInputKind.PrologueCompleted"/>, and new-litter transitions; preserves it on
        /// <see cref="RunFlowInputKind.SaveFailed"/> so sleep remains available.
        /// </summary>
        public RunFlowStep Apply(RunFlowInput input)
        {
            if (input.Kind == RunFlowInputKind.PhaseBoundary)
                throw new ArgumentException("Phase boundaries are driven by HostDayClock.Step.", nameof(input));

            var step = RunFlow.Apply(Flow, input);
            if (!step.Accepted) return step;

            Flow = step.Snapshot;
            if (_lockedFork.HasValue &&
                (Flow.Generation != _lockedFork.Value.Generation || Flow.Stage != _lockedFork.Value.Stage))
            {
                _lockedFork = null;
            }
            if (input.Kind == RunFlowInputKind.SaveWritten ||
                input.Kind == RunFlowInputKind.PrologueCompleted ||
                (input.Kind == RunFlowInputKind.LegacyRecorded && input.Flag))
            {
                ElapsedDayTicks = 0;
            }

            return step;
        }

        internal string? GetLockedForkBranch(int generation, int stage, string forkId)
        {
            if (!_lockedFork.HasValue) return null;
            var locked = _lockedFork.Value;
            if (locked.Generation != generation || locked.Stage != stage) return null;
            return string.Equals(locked.ForkId, forkId, StringComparison.Ordinal) ? locked.BranchId : null;
        }

        internal void LockForkBranch(int generation, int stage, string forkId, string branchId)
        {
            if (generation != Flow.Generation || stage != Flow.Stage)
                throw new InvalidOperationException("Cannot lock a fork branch for a different generation or stage.");
            if (string.IsNullOrEmpty(forkId))
                throw new ArgumentException("Fork id must not be empty.", nameof(forkId));
            if (string.IsNullOrEmpty(branchId))
                throw new ArgumentException("Branch id must not be empty.", nameof(branchId));

            if (_lockedFork.HasValue)
            {
                var locked = _lockedFork.Value;
                if (locked.Generation == generation && locked.Stage == stage &&
                    string.Equals(locked.ForkId, forkId, StringComparison.Ordinal))
                {
                    if (!string.Equals(locked.BranchId, branchId, StringComparison.Ordinal))
                        throw new InvalidOperationException($"Fork '{forkId}' is already locked to '{locked.BranchId}'.");
                    return;
                }
            }

            _lockedFork = (generation, stage, forkId, branchId);
        }

        /// <summary>Platform-stable FNV-1a 64-bit hash of the clock, flow, phase, and optional vote state.</summary>
        public ulong ComputeHash()
        {
            Span<byte> buf = stackalloc byte[8];
            ulong hash = Flow.ComputeHash();

            BinaryPrimitives.WriteInt64LittleEndian(buf, TotalTicks);
            hash = StableHash.Fnv1a64(buf, hash);

            BinaryPrimitives.WriteInt64LittleEndian(buf, ElapsedDayTicks);
            hash = StableHash.Fnv1a64(buf, hash);

            var dayState = DayPhaseState;
            BinaryPrimitives.WriteInt32LittleEndian(buf, (int)dayState.Phase);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), dayState.CanSleep ? 1 : 0);
            hash = StableHash.Fnv1a64(buf, hash);

            BinaryPrimitives.WriteInt64LittleEndian(buf, dayState.TicksUntilNextBoundary ?? -1L);
            hash = StableHash.Fnv1a64(buf, hash);

            if (VoteSession != null)
            {
                VoteSnapshot v = VoteSession.GetSnapshot();
                buf[0] = 1;
                buf[1] = (byte)v.Status;
                buf[2] = (byte)v.CountdownMode;
                buf[3] = (byte)v.Proposal.Category;
                BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), v.RemainingCountdownTicks);
                hash = StableHash.Fnv1a64(buf, hash);

                BinaryPrimitives.WriteInt32LittleEndian(buf, v.EligibleCount);
                BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), v.VotingPoolCount);
                hash = StableHash.Fnv1a64(buf, hash);

                BinaryPrimitives.WriteInt32LittleEndian(buf, v.YesCount);
                BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), v.NoCount);
                hash = StableHash.Fnv1a64(buf, hash);

                BinaryPrimitives.WriteInt32LittleEndian(buf, v.SilentCount);
                BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), v.AbstainedCount);
                hash = StableHash.Fnv1a64(buf, hash);

                BinaryPrimitives.WriteInt64LittleEndian(buf, v.OpenedAtTick);
                hash = StableHash.Fnv1a64(buf, hash);

                ulong targetHash = StableHash.Fnv1a64(v.Proposal.TargetId ?? string.Empty);
                BinaryPrimitives.WriteUInt64LittleEndian(buf, targetHash);
                hash = StableHash.Fnv1a64(buf, hash);
            }
            else
            {
                buf[0] = 0;
                hash = StableHash.Fnv1a64(buf.Slice(0, 1), hash);
            }

            if (_lockedFork.HasValue)
            {
                var locked = _lockedFork.Value;
                buf[0] = 1;
                buf[1] = 0;
                buf[2] = 0;
                buf[3] = 0;
                BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), locked.Generation);
                hash = StableHash.Fnv1a64(buf, hash);
                BinaryPrimitives.WriteInt32LittleEndian(buf, locked.Stage);
                BinaryPrimitives.WriteUInt32LittleEndian(buf.Slice(4), 0);
                hash = StableHash.Fnv1a64(buf, hash);
                BinaryPrimitives.WriteUInt64LittleEndian(buf, StableHash.Fnv1a64(locked.ForkId));
                hash = StableHash.Fnv1a64(buf, hash);
                BinaryPrimitives.WriteUInt64LittleEndian(buf, StableHash.Fnv1a64(locked.BranchId));
                hash = StableHash.Fnv1a64(buf, hash);
            }
            else
            {
                buf[0] = 0;
                hash = StableHash.Fnv1a64(buf.Slice(0, 1), hash);
            }

            return hash;
        }
    }
}
