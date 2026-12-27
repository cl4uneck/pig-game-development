using System;
using System.Buffers.Binary;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Host run states from killtest-spec section 4 ("Забег (хост)").</summary>
    public enum RunFlowState
    {
        Generation = 0,
        GenerationError = 1,
        Prologue = 2,
        StageDay = 3,
        NightWrite = 4,
        ForkVote = 5,
        EscapeAttempt = 6,
        Ending = 7,
        DeathTag = 8,
        RunEnded = 9,
        SessionClosed = 10
    }

    /// <summary>Facts reported by other Sim.Core classes or the host; the flow only guards transitions.</summary>
    public enum RunFlowInputKind
    {
        LayoutAccepted = 0,
        LayoutRejectedAll = 1,
        ReserveWithoutCountermeasure = 2,
        PrologueCompleted = 3,
        PhaseBoundary = 4,
        SleepAccepted = 5,
        SaveWritten = 6,
        SaveFailed = 7,
        ForkZoneGathered = 8,
        VoteResolved = 9,
        StageTransition = 10,
        FarmBoundaryCrossed = 11,
        EscapeResolved = 12,
        DeathResolved = 13,
        GroupEndingAccepted = 14,
        EndingCompleted = 15,
        AbandonRunAccepted = 16,
        AllPigsDeadPoolEmpty = 17,
        LegacyRecorded = 18,
        HostExited = 19
    }

    public enum RunFlowOutput
    {
        GenerationFailed = 0,
        KillTestNotCounted = 1,
        PrologueStarted = 2,
        DayStarted = 3,
        PhaseChanged = 4,
        NightSaveRequested = 5,
        NightSaveConfirmed = 6,
        NightSaveRetryAllowed = 7,
        ForkVoteStarted = 8,
        ForkActionApplied = 9,
        ForkVoteCancelled = 10,
        StageAdvanced = 11,
        EscapeAttemptStarted = 12,
        EndingStarted = 13,
        PigDeathTagged = 14,
        WarinessRaised = 15,
        DayResumed = 16,
        RunEnded = 17,
        FarmMemoryRecordRequested = 18,
        NewLitterStarted = 19,
        SessionClosed = 20
    }

    public enum RunFlowRejection
    {
        None = 0,
        NotAllowedInState = 1,
        Terminal = 2,
        SleepBeforeCleaningEnds = 3,
        PhaseOutOfOrder = 4,
        StageTransitionWithoutVote = 5
    }

    public readonly struct RunFlowInput
    {
        public RunFlowInputKind Kind { get; }

        /// <summary>New phase for PhaseBoundary.</summary>
        public DayPhase Phase { get; }

        /// <summary>Result of EscapeResolved, computed elsewhere (RunScoringCalculator owns odds and points).</summary>
        public EscapeAttemptOutcome Escape { get; }

        /// <summary>VoteResolved: countdown passed. StageTransition: requested by an accepted vote.
        /// LegacyRecorded: start the next litter instead of leaving.</summary>
        public bool Flag { get; }

        private RunFlowInput(RunFlowInputKind kind, DayPhase phase = DayPhase.Feeding,
            EscapeAttemptOutcome escape = EscapeAttemptOutcome.Escaped, bool flag = false)
        {
            Kind = kind;
            Phase = phase;
            Escape = escape;
            Flag = flag;
        }

        public static RunFlowInput LayoutAccepted() => new RunFlowInput(RunFlowInputKind.LayoutAccepted);
        public static RunFlowInput LayoutRejectedAll() => new RunFlowInput(RunFlowInputKind.LayoutRejectedAll);
        public static RunFlowInput ReserveWithoutCountermeasure() =>
            new RunFlowInput(RunFlowInputKind.ReserveWithoutCountermeasure);
        public static RunFlowInput PrologueCompleted() => new RunFlowInput(RunFlowInputKind.PrologueCompleted);
        public static RunFlowInput PhaseBoundary(DayPhase next) =>
            new RunFlowInput(RunFlowInputKind.PhaseBoundary, phase: next);
        public static RunFlowInput SleepAccepted() => new RunFlowInput(RunFlowInputKind.SleepAccepted);
        public static RunFlowInput SaveWritten() => new RunFlowInput(RunFlowInputKind.SaveWritten);
        public static RunFlowInput SaveFailed() => new RunFlowInput(RunFlowInputKind.SaveFailed);
        public static RunFlowInput ForkZoneGathered() => new RunFlowInput(RunFlowInputKind.ForkZoneGathered);
        public static RunFlowInput VoteResolved(bool passed) =>
            new RunFlowInput(RunFlowInputKind.VoteResolved, flag: passed);
        public static RunFlowInput StageTransition(bool byVote) =>
            new RunFlowInput(RunFlowInputKind.StageTransition, flag: byVote);
        public static RunFlowInput FarmBoundaryCrossed() => new RunFlowInput(RunFlowInputKind.FarmBoundaryCrossed);
        public static RunFlowInput EscapeResolved(EscapeAttemptOutcome outcome) =>
            new RunFlowInput(RunFlowInputKind.EscapeResolved, escape: outcome);
        public static RunFlowInput DeathResolved() => new RunFlowInput(RunFlowInputKind.DeathResolved);
        public static RunFlowInput GroupEndingAccepted() => new RunFlowInput(RunFlowInputKind.GroupEndingAccepted);
        public static RunFlowInput EndingCompleted() => new RunFlowInput(RunFlowInputKind.EndingCompleted);
        public static RunFlowInput AbandonRunAccepted() => new RunFlowInput(RunFlowInputKind.AbandonRunAccepted);
        public static RunFlowInput AllPigsDeadPoolEmpty() => new RunFlowInput(RunFlowInputKind.AllPigsDeadPoolEmpty);
        public static RunFlowInput LegacyRecorded(bool continueLineage) =>
            new RunFlowInput(RunFlowInputKind.LegacyRecorded, flag: continueLineage);
        public static RunFlowInput HostExited() => new RunFlowInput(RunFlowInputKind.HostExited);
    }

    /// <summary>Immutable run flow state. Every transition returns a new instance.</summary>
    public sealed class RunFlowSnapshot
    {
        public const int SerializedSize = 4 * 7 + 3;
        public const byte LayoutVersion = 1;

        public RunFlowState State { get; }

        /// <summary>Litter generation, 1 for the first run of a session.</summary>
        public int Generation { get; }

        /// <summary>0 before the prologue ends, then 1-based.</summary>
        public int Stage { get; }

        /// <summary>0 before the prologue ends, then 1-based.</summary>
        public int Day { get; }

        public DayPhase Phase { get; }

        /// <summary>Raised by every failed escape that returned the pig (R30).</summary>
        public int Wariness { get; }

        /// <summary>R33: reserve layout without countermeasure; the kill-test scenario is not counted.</summary>
        public bool KillTestNotCounted { get; }

        /// <summary>True when Ending was entered through an accepted group_ending vote.</summary>
        public bool GroupEnding { get; }

        public RunEndReason? EndReason { get; }

        internal RunFlowSnapshot(RunFlowState state, int generation, int stage, int day, DayPhase phase,
            int wariness, bool killTestNotCounted, bool groupEnding, RunEndReason? endReason,
            RunFlowSnapshot? previous = null)
        {
            _votePath = new VotePath(state, previous?._votePath);
            State = state;
            Generation = generation;
            Stage = stage;
            Day = day;
            Phase = phase;
            Wariness = wariness;
            KillTestNotCounted = killTestNotCounted;
            GroupEnding = groupEnding;
            EndReason = endReason;
        }

        // Host-only ancestry, never serialized. Keep small links, not earlier snapshots.
        // A new run, restore, stage change or accepted sleep starts a new vote context.
        private sealed class VotePath
        {
            internal readonly VotePath? Previous;
            internal readonly RunFlowState State;

            internal VotePath(RunFlowState state, VotePath? previous)
            {
                State = state;
                Previous = previous;
            }
        }

        private readonly VotePath _votePath;

        internal bool IsVoteContinuationOf(RunFlowSnapshot earlier, RunFlowInputKind action)
        {
            // A batch may cross multiple phases or leave and re-enter StageDay between polls.
            for (VotePath? cursor = _votePath; cursor != null; cursor = cursor.Previous)
            {
                if (action == RunFlowInputKind.GroupEndingAccepted && cursor.State != RunFlowState.StageDay)
                    return false;
                if (ReferenceEquals(cursor, earlier._votePath)) return true;
            }
            return false;
        }

        internal RunFlowSnapshot With(RunFlowState state, int? stage = null, int? day = null,
            DayPhase? phase = null, int? wariness = null, bool? groupEnding = null,
            RunEndReason? endReason = null)
        {
            bool continues = RunFlow.IsGameState(State) && RunFlow.IsGameState(state)
                && state != RunFlowState.NightWrite
                && (State == RunFlowState.Prologue || (!stage.HasValue && !day.HasValue));
            return new RunFlowSnapshot(state, Generation, stage ?? Stage, day ?? Day, phase ?? Phase,
                wariness ?? Wariness, KillTestNotCounted, groupEnding ?? GroupEnding, endReason ?? EndReason,
                continues ? this : null);
        }

        /// <summary>Fixed little-endian layout, independent of platform and process.</summary>
        public byte[] Serialize()
        {
            var bytes = new byte[SerializedSize];
            var span = bytes.AsSpan();
            BinaryPrimitives.WriteInt32LittleEndian(span, (int)State);
            BinaryPrimitives.WriteInt32LittleEndian(span.Slice(4), Generation);
            BinaryPrimitives.WriteInt32LittleEndian(span.Slice(8), Stage);
            BinaryPrimitives.WriteInt32LittleEndian(span.Slice(12), Day);
            BinaryPrimitives.WriteInt32LittleEndian(span.Slice(16), (int)Phase);
            BinaryPrimitives.WriteInt32LittleEndian(span.Slice(20), Wariness);
            BinaryPrimitives.WriteInt32LittleEndian(span.Slice(24), EndReason.HasValue ? (int)EndReason.Value : -1);
            bytes[28] = KillTestNotCounted ? (byte)1 : (byte)0;
            bytes[29] = GroupEnding ? (byte)1 : (byte)0;
            bytes[30] = LayoutVersion;
            return bytes;
        }

        /// <summary>
        /// Reads the fixed layout written by <see cref="Serialize"/>. Truncated bytes, unknown
        /// discriminants and states unreachable through <see cref="RunFlow"/> throw <see cref="FormatException"/>.
        /// </summary>
        public static RunFlowSnapshot Deserialize(ReadOnlySpan<byte> data)
        {
            if (data.Length != SerializedSize)
                throw new FormatException($"RunFlow snapshot must be {SerializedSize} bytes, got {data.Length}.");
            if (data[30] != LayoutVersion)
                throw new FormatException($"Unsupported RunFlow snapshot layout version {data[30]}.");
            if (data[28] > 1 || data[29] > 1)
                throw new FormatException("RunFlow snapshot flags must be 0 or 1.");

            int stateValue = BinaryPrimitives.ReadInt32LittleEndian(data);
            if (stateValue < 0 || stateValue > (int)RunFlowState.SessionClosed)
                throw new FormatException($"Unknown RunFlow state {stateValue}.");
            int generation = BinaryPrimitives.ReadInt32LittleEndian(data.Slice(4));
            int stage = BinaryPrimitives.ReadInt32LittleEndian(data.Slice(8));
            int day = BinaryPrimitives.ReadInt32LittleEndian(data.Slice(12));
            int phaseValue = BinaryPrimitives.ReadInt32LittleEndian(data.Slice(16));
            if (phaseValue < 0 || phaseValue > (int)DayPhase.FreeTime)
                throw new FormatException($"Unknown day phase {phaseValue}.");
            int wariness = BinaryPrimitives.ReadInt32LittleEndian(data.Slice(20));
            int endReasonValue = BinaryPrimitives.ReadInt32LittleEndian(data.Slice(24));

            RunEndReason? endReason = null;
            if (endReasonValue != -1)
            {
                if (endReasonValue < 0 || endReasonValue > (int)RunEndReason.AllDead)
                    throw new FormatException($"Unknown run end reason {endReasonValue}.");
                endReason = (RunEndReason)endReasonValue;
            }

            var state = (RunFlowState)stateValue;
            var phase = (DayPhase)phaseValue;
            bool killTestNotCounted = data[28] == 1;
            bool groupEnding = data[29] == 1;
            ValidateSerialized(state, generation, stage, day, phase, wariness, killTestNotCounted, groupEnding, endReason);
            return new RunFlowSnapshot(state, generation, stage, day, phase, wariness, killTestNotCounted,
                groupEnding, endReason);
        }

        private static void ValidateSerialized(RunFlowState state, int generation, int stage, int day,
            DayPhase phase, int wariness, bool killTestNotCounted, bool groupEnding, RunEndReason? endReason)
        {
            if (generation < 1)
                throw new FormatException($"RunFlow generation must be at least 1, got {generation}.");
            if (wariness < 0)
                throw new FormatException($"RunFlow wariness must not be negative, got {wariness}.");
            if (stage < 0)
                throw new FormatException($"RunFlow stage must not be negative, got {stage}.");
            if (day < 0)
                throw new FormatException($"RunFlow day must not be negative, got {day}.");

            // Stage and day start together after the prologue; a half-started day is unreachable.
            if (stage == 0 || day == 0)
            {
                if (stage != 0 || day != 0)
                    throw new FormatException($"RunFlow stage {stage} and day {day} must both be zero or positive.");
                // The prologue can be interrupted before the first day, but no pig can escape yet.
                if (state != RunFlowState.Generation && state != RunFlowState.GenerationError &&
                    state != RunFlowState.Prologue && state != RunFlowState.RunEnded &&
                    state != RunFlowState.SessionClosed)
                    throw new FormatException($"RunFlow state {state} requires a started day.");
                if (phase != DayPhase.Feeding || wariness != 0 || groupEnding)
                    throw new FormatException($"RunFlow state {state} has impossible fields before day one.");
                if (endReason == RunEndReason.Escaped ||
                    (state == RunFlowState.RunEnded && !endReason.HasValue) ||
                    (state != RunFlowState.RunEnded && state != RunFlowState.SessionClosed && endReason.HasValue))
                    throw new FormatException($"Invalid end reason for {state} before day one.");
                if ((state == RunFlowState.Generation || state == RunFlowState.GenerationError) && killTestNotCounted)
                    throw new FormatException("KillTestNotCounted is only set after a reserve layout is accepted.");
                return;
            }

            if (state == RunFlowState.Generation || state == RunFlowState.GenerationError || state == RunFlowState.Prologue)
                throw new FormatException($"RunFlow state {state} cannot have stage {stage}.");
            if (stage > RunScoringCalculator.MaxStage)
                throw new FormatException($"RunFlow stage {stage} is outside 1..{RunScoringCalculator.MaxStage}.");
            if (day > RunScoringCalculator.MaxFarmDays)
                throw new FormatException($"RunFlow day {day} is outside 1..{RunScoringCalculator.MaxFarmDays}.");

            if (state == RunFlowState.NightWrite &&
                (phase != DayPhase.FreeTime || RunScoringCalculator.IsDayLimitReached(day)))
                throw new FormatException("NightWrite requires FreeTime and a valid next day.");

            switch (state)
            {
                case RunFlowState.StageDay:
                case RunFlowState.NightWrite:
                case RunFlowState.ForkVote:
                case RunFlowState.EscapeAttempt:
                case RunFlowState.DeathTag:
                    if (endReason.HasValue || groupEnding)
                        throw new FormatException($"RunFlow state {state} cannot carry ending fields.");
                    break;
                case RunFlowState.Ending:
                    if (endReason.HasValue)
                        throw new FormatException("RunFlow Ending cannot carry an end reason.");
                    break;
                case RunFlowState.RunEnded:
                    if (!endReason.HasValue)
                        throw new FormatException("RunFlow RunEnded requires an end reason.");
                    // Abandonment and pool exhaustion preserve the vote flag when interrupting Ending.
                    break;
            }
        }

        public ulong ComputeHash() => StableHash.Fnv1a64(Serialize());
    }

    public readonly struct RunFlowStep
    {
        public bool Accepted => Rejection == RunFlowRejection.None;
        public RunFlowRejection Rejection { get; }

        /// <summary>The new state, or the unchanged input instance when rejected.</summary>
        public RunFlowSnapshot Snapshot { get; }

        public IReadOnlyList<RunFlowOutput> Outputs { get; }

        internal RunFlowStep(RunFlowSnapshot snapshot, RunFlowRejection rejection, RunFlowOutput[] outputs)
        {
            Snapshot = snapshot;
            Rejection = rejection;
            Outputs = Array.AsReadOnly(outputs);
        }
    }

    /// <summary>
    /// Pure deterministic host run state machine (killtest-spec section 4; R1-R3, R13-R16, R22, R24-R26,
    /// R28-R30, R33). It does not run L1, votes, saves or escape odds: callers feed their results as inputs.
    /// </summary>
    public static class RunFlow
    {
        public static RunFlowSnapshot Start(int generation = 1)
        {
            if (generation < 1) throw new ArgumentOutOfRangeException(nameof(generation));
            return new RunFlowSnapshot(RunFlowState.Generation, generation, 0, 0, DayPhase.Feeding, 0,
                false, false, null);
        }

        /// <summary>States where abandon_run and "all pigs dead, pool empty" end the run.</summary>
        public static bool IsGameState(RunFlowState state) =>
            state >= RunFlowState.Prologue && state <= RunFlowState.DeathTag;

        public static RunFlowStep Apply(RunFlowSnapshot snapshot, RunFlowInput input)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            var s = snapshot;

            if (s.State == RunFlowState.SessionClosed) return Reject(s, RunFlowRejection.Terminal);

            // Global rows first: host exit closes any open state (R22).
            switch (input.Kind)
            {
                case RunFlowInputKind.HostExited:
                    return Accept(s.With(RunFlowState.SessionClosed), RunFlowOutput.SessionClosed);
                case RunFlowInputKind.AbandonRunAccepted:
                    return IsGameState(s.State)
                        ? EndRun(s, RunEndReason.Abandoned)
                        : Reject(s, RunFlowRejection.NotAllowedInState);
                case RunFlowInputKind.AllPigsDeadPoolEmpty:
                    return IsGameState(s.State)
                        ? EndRun(s, RunEndReason.AllDead)
                        : Reject(s, RunFlowRejection.NotAllowedInState);
                case RunFlowInputKind.StageTransition:
                    // R25: a stage changes only through an accepted stage vote, never by time.
                    if (!input.Flag) return Reject(s, RunFlowRejection.StageTransitionWithoutVote);
                    return s.State == RunFlowState.StageDay && s.Stage < RunScoringCalculator.MaxStage
                        ? Accept(s.With(RunFlowState.StageDay, stage: checked(s.Stage + 1)),
                            RunFlowOutput.StageAdvanced)
                        : Reject(s, RunFlowRejection.NotAllowedInState);
            }

            switch (s.State)
            {
                case RunFlowState.Generation:
                    return FromGeneration(s, input);
                case RunFlowState.Prologue:
                    return input.Kind == RunFlowInputKind.PrologueCompleted
                        ? Accept(s.With(RunFlowState.StageDay, stage: 1, day: 1, phase: DayPhase.Feeding),
                            RunFlowOutput.DayStarted)
                        : Reject(s, RunFlowRejection.NotAllowedInState);
                case RunFlowState.StageDay:
                    return FromStageDay(s, input);
                case RunFlowState.NightWrite:
                    if (input.Kind == RunFlowInputKind.SaveWritten)
                        return Accept(s.With(RunFlowState.StageDay, day: checked(s.Day + 1), phase: DayPhase.Feeding),
                            RunFlowOutput.NightSaveConfirmed, RunFlowOutput.DayStarted);
                    if (input.Kind == RunFlowInputKind.SaveFailed)
                        return Accept(s.With(RunFlowState.StageDay), RunFlowOutput.NightSaveRetryAllowed);
                    return Reject(s, RunFlowRejection.NotAllowedInState);
                case RunFlowState.ForkVote:
                    if (input.Kind == RunFlowInputKind.PhaseBoundary)
                        return NextPhase(s, input.Phase);
                    if (input.Kind == RunFlowInputKind.VoteResolved)
                        return Accept(s.With(RunFlowState.StageDay),
                            input.Flag ? RunFlowOutput.ForkActionApplied : RunFlowOutput.ForkVoteCancelled);
                    return Reject(s, RunFlowRejection.NotAllowedInState);
                case RunFlowState.EscapeAttempt:
                    return input.Kind == RunFlowInputKind.EscapeResolved
                        ? FromEscape(s, input.Escape)
                        : Reject(s, RunFlowRejection.NotAllowedInState);
                case RunFlowState.Ending:
                    return input.Kind == RunFlowInputKind.EndingCompleted
                        ? EndRun(s, RunEndReason.Escaped)
                        : Reject(s, RunFlowRejection.NotAllowedInState);
                case RunFlowState.DeathTag:
                    // Co-op: the death clip is local (R34), the group day clock keeps running (R13).
                    if (input.Kind == RunFlowInputKind.PhaseBoundary)
                        return NextPhase(s, input.Phase);
                    return input.Kind == RunFlowInputKind.DeathResolved
                        ? Accept(s.With(RunFlowState.StageDay), RunFlowOutput.DayResumed)
                        : Reject(s, RunFlowRejection.NotAllowedInState);
                case RunFlowState.RunEnded:
                    if (input.Kind != RunFlowInputKind.LegacyRecorded)
                        return Reject(s, RunFlowRejection.NotAllowedInState);
                    return input.Flag
                        ? Accept(Start(checked(s.Generation + 1)), RunFlowOutput.NewLitterStarted)
                        : Accept(s.With(RunFlowState.SessionClosed), RunFlowOutput.SessionClosed);
                default:
                    // GenerationError waits for host exit only (ADR-004).
                    return Reject(s, RunFlowRejection.NotAllowedInState);
            }
        }

        private static RunFlowStep FromGeneration(RunFlowSnapshot s, RunFlowInput input)
        {
            switch (input.Kind)
            {
                case RunFlowInputKind.LayoutAccepted:
                    return Accept(s.With(RunFlowState.Prologue), RunFlowOutput.PrologueStarted);
                case RunFlowInputKind.LayoutRejectedAll:
                    return Accept(s.With(RunFlowState.GenerationError), RunFlowOutput.GenerationFailed);
                case RunFlowInputKind.ReserveWithoutCountermeasure:
                    var reserve = new RunFlowSnapshot(RunFlowState.Prologue, s.Generation, s.Stage, s.Day, s.Phase,
                        s.Wariness, killTestNotCounted: true, s.GroupEnding, s.EndReason);
                    return Accept(reserve, RunFlowOutput.KillTestNotCounted, RunFlowOutput.PrologueStarted);
                default:
                    return Reject(s, RunFlowRejection.NotAllowedInState);
            }
        }

        private static RunFlowStep FromStageDay(RunFlowSnapshot s, RunFlowInput input)
        {
            switch (input.Kind)
            {
                case RunFlowInputKind.PhaseBoundary:
                    return NextPhase(s, input.Phase);
                case RunFlowInputKind.SleepAccepted:
                    // R14: lying down is allowed only after cleaning, i.e. in free time.
                    if (RunScoringCalculator.IsDayLimitReached(s.Day))
                        return Reject(s, RunFlowRejection.NotAllowedInState);
                    return s.Phase == DayPhase.FreeTime
                        ? Accept(s.With(RunFlowState.NightWrite), RunFlowOutput.NightSaveRequested)
                        : Reject(s, RunFlowRejection.SleepBeforeCleaningEnds);
                case RunFlowInputKind.ForkZoneGathered:
                    return Accept(s.With(RunFlowState.ForkVote), RunFlowOutput.ForkVoteStarted);
                case RunFlowInputKind.FarmBoundaryCrossed:
                    return Accept(s.With(RunFlowState.EscapeAttempt), RunFlowOutput.EscapeAttemptStarted);
                case RunFlowInputKind.GroupEndingAccepted:
                    return Accept(s.With(RunFlowState.Ending, groupEnding: true), RunFlowOutput.EndingStarted);
                default:
                    return Reject(s, RunFlowRejection.NotAllowedInState);
            }
        }

        private static RunFlowStep FromEscape(RunFlowSnapshot s, EscapeAttemptOutcome outcome)
        {
            switch (outcome)
            {
                case EscapeAttemptOutcome.Escaped:
                    return Accept(s.With(RunFlowState.Ending), RunFlowOutput.EndingStarted);
                case EscapeAttemptOutcome.Died:
                    return Accept(s.With(RunFlowState.DeathTag), RunFlowOutput.PigDeathTagged);
                case EscapeAttemptOutcome.Returned:
                    return Accept(s.With(RunFlowState.StageDay, wariness: checked(s.Wariness + 1)),
                        RunFlowOutput.WarinessRaised);
                default:
                    throw new ArgumentOutOfRangeException(nameof(outcome));
            }
        }

        private static RunFlowStep NextPhase(RunFlowSnapshot s, DayPhase next)
        {
            // R13: phases advance one by one; free time has no time boundary (the day ends by sleep, R14).
            if (s.Phase == DayPhase.FreeTime || next != s.Phase + 1)
                return Reject(s, RunFlowRejection.PhaseOutOfOrder);
            return Accept(s.With(s.State, phase: next), RunFlowOutput.PhaseChanged);
        }

        private static RunFlowStep EndRun(RunFlowSnapshot s, RunEndReason reason) =>
            Accept(s.With(RunFlowState.RunEnded, endReason: reason),
                RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested);

        private static RunFlowStep Accept(RunFlowSnapshot next, params RunFlowOutput[] outputs) =>
            new RunFlowStep(next, RunFlowRejection.None, outputs);

        private static RunFlowStep Reject(RunFlowSnapshot s, RunFlowRejection reason) =>
            new RunFlowStep(s, reason, Array.Empty<RunFlowOutput>());
    }
}
