#nullable enable

using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.IO;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// Canonical next-morning state stored inside <see cref="SimWorldState"/> private state
    /// so <see cref="RunSaveSnapshot"/> preserves day, phase and post-sleep fatigue deterministically.
    /// Excludes write-attempt numbers so hashes stay invariant across write retries.
    /// </summary>
    public sealed class NightSaveStateSnapshot
    {
        public const string SectionKey = "night.save.v1";

        public int Day { get; }
        public DayPhase Phase { get; }
        public IReadOnlyList<double> Fatigue { get; }

        public NightSaveStateSnapshot(int day, DayPhase phase, IReadOnlyList<double> fatigue)
        {
            if (day < 0 || day > RunScoringCalculator.MaxFarmDays) throw new ArgumentOutOfRangeException(nameof(day));
            if (!Enum.IsDefined(typeof(DayPhase), phase)) throw new ArgumentOutOfRangeException(nameof(phase));
            if (fatigue == null) throw new ArgumentNullException(nameof(fatigue));
            if (fatigue.Count == 0) throw new ArgumentException("At least one participant is required.", nameof(fatigue));

            var copy = new double[fatigue.Count];
            for (int i = 0; i < copy.Length; i++)
            {
                double value = fatigue[i];
                if (double.IsNaN(value) || double.IsInfinity(value) ||
                    value < PigFatigueModel.MinFatigue || value > PigFatigueModel.MaxFatigue)
                {
                    throw new ArgumentOutOfRangeException(nameof(fatigue));
                }
                copy[i] = NormalizeZero(value);
            }

            Day = day;
            Phase = phase;
            Fatigue = Array.AsReadOnly(copy);
        }

        internal static NightSaveStateSnapshot FromNightSave(NightSave save)
        {
            if (save == null) throw new ArgumentNullException(nameof(save));
            return new NightSaveStateSnapshot(save.Day, save.Phase, save.Fatigue);
        }

        /// <summary>Matches <see cref="NightSave.ComputeHash"/> over day, phase, and participant fatigue.</summary>
        public ulong ComputeHash()
        {
            Span<byte> bytes = stackalloc byte[8];
            BinaryPrimitives.WriteInt32LittleEndian(bytes, Day);
            BinaryPrimitives.WriteInt32LittleEndian(bytes.Slice(4), (int)Phase);
            ulong hash = StableHash.Fnv1a64(bytes);
            foreach (double value in Fatigue)
            {
                BinaryPrimitives.WriteInt64LittleEndian(bytes, BitConverter.DoubleToInt64Bits(value));
                hash = StableHash.Fnv1a64(bytes, hash);
            }
            return hash;
        }

        public void StoreIn(SimWorldState world)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            world.SetPrivateState(SectionKey, CanonicalBytes());
        }

        public static NightSaveStateSnapshot Restore(SimSnapshot snapshot)
        {
            if (!TryRestore(snapshot, out NightSaveStateSnapshot? restored) || restored == null)
                throw new FormatException("Missing or malformed night save snapshot.");
            return restored;
        }

        public static bool TryRestore(SimSnapshot snapshot, out NightSaveStateSnapshot? state)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            state = null;

            foreach (SimStateSection section in snapshot.PrivateState)
            {
                if (!string.Equals(section.Key, SectionKey, StringComparison.Ordinal)) continue;

                byte[] raw = section.Data.ToArray();
                try
                {
                    using var stream = new MemoryStream(raw, writable: false);
                    using var reader = new BinaryReader(stream, SnapshotRules.Utf8);
                    int day = reader.ReadInt32();
                    var phase = (DayPhase)reader.ReadInt32();
                    int count = reader.ReadInt32();
                    if (count <= 0 || count > (raw.Length - stream.Position) / sizeof(double))
                        return false;

                    var fatigue = new double[count];
                    for (int i = 0; i < count; i++)
                        fatigue[i] = BitConverter.Int64BitsToDouble(reader.ReadInt64());

                    if (stream.Position != stream.Length)
                        return false;

                    var candidate = new NightSaveStateSnapshot(day, phase, fatigue);
                    if (!section.Data.Span.SequenceEqual(candidate.CanonicalBytes()))
                        return false;

                    state = candidate;
                    return true;
                }
                catch (Exception error) when (error is ArgumentException || error is IOException)
                {
                    return false;
                }
            }

            return false;
        }

        private byte[] CanonicalBytes()
        {
            using var stream = new MemoryStream();
            using (var writer = new BinaryWriter(stream, SnapshotRules.Utf8))
            {
                writer.Write(Day);
                writer.Write((int)Phase);
                writer.Write(Fatigue.Count);
                for (int i = 0; i < Fatigue.Count; i++)
                    writer.Write(BitConverter.DoubleToInt64Bits(Fatigue[i]));
            }
            return stream.ToArray();
        }

        private static double NormalizeZero(double value) => value == 0.0 ? 0.0 : value;
    }

    /// <summary>Slot and envelope metadata for a <see cref="RunSaveFileSlots"/> write.</summary>
    public sealed class RunSaveStoreContext
    {
        public string FarmId { get; }
        public int RunOrdinal { get; }
        public string LayoutDescriptor { get; }
        public string ContentVersion { get; }
        public string GameVersion { get; }
        public string CreatedUtc { get; }
        public bool IsHost { get; }

        public RunSaveStoreContext(
            string farmId,
            int runOrdinal,
            string layoutDescriptor,
            string contentVersion,
            string gameVersion,
            string createdUtc,
            bool isHost = true)
        {
            FarmId = farmId ?? string.Empty;
            RunOrdinal = runOrdinal;
            LayoutDescriptor = layoutDescriptor ?? throw new ArgumentNullException(nameof(layoutDescriptor));
            ContentVersion = contentVersion ?? throw new ArgumentNullException(nameof(contentVersion));
            GameVersion = gameVersion ?? throw new ArgumentNullException(nameof(gameVersion));
            CreatedUtc = createdUtc ?? throw new ArgumentNullException(nameof(createdUtc));
            IsHost = isHost;
        }

        public RunSaveStoreContext WithCreatedUtc(string createdUtc) =>
            new RunSaveStoreContext(FarmId, RunOrdinal, LayoutDescriptor, ContentVersion, GameVersion, createdUtc, IsHost);

        public RunSaveStoreContext WithIsHost(bool isHost) =>
            new RunSaveStoreContext(FarmId, RunOrdinal, LayoutDescriptor, ContentVersion, GameVersion, CreatedUtc, isHost);

        internal void ValidateEnvelopeMetadata()
        {
            if (string.IsNullOrWhiteSpace(LayoutDescriptor))
                throw new ArgumentException("RunSave layout descriptor is required.", nameof(LayoutDescriptor));
            if (string.IsNullOrEmpty(ContentVersion) || string.IsNullOrEmpty(GameVersion) || string.IsNullOrEmpty(CreatedUtc))
                throw new ArgumentException("ContentVersion, GameVersion, and CreatedUtc must be non-empty.");
        }
    }

    public sealed class NightSaveStoreResult
    {
        public bool SleepAccepted { get; }
        public long Attempt { get; }
        public bool WriteSucceeded { get; }
        public bool NightConfirmed { get; }
        public bool CompleteWriteAccepted { get; }
        public bool FatigueRecovered { get; }
        public bool DuplicateAttempt { get; }
        public NightSave? ConfirmedSave { get; }
        public SaveOperationResult<SaveEnvelope>? SaveResult { get; }
        public ulong WorldHash { get; }

        internal NightSaveStoreResult(
            bool sleepAccepted,
            long attempt,
            bool writeSucceeded,
            bool nightConfirmed,
            bool completeWriteAccepted,
            bool fatigueRecovered,
            bool duplicateAttempt,
            NightSave? confirmedSave,
            SaveOperationResult<SaveEnvelope>? saveResult,
            ulong worldHash)
        {
            SleepAccepted = sleepAccepted;
            Attempt = attempt;
            WriteSucceeded = writeSucceeded;
            NightConfirmed = nightConfirmed;
            CompleteWriteAccepted = completeWriteAccepted;
            FatigueRecovered = fatigueRecovered;
            DuplicateAttempt = duplicateAttempt;
            ConfirmedSave = confirmedSave;
            SaveResult = saveResult;
            WorldHash = worldHash;
        }
    }

    /// <summary>
    /// R15, R16 bridge connecting <see cref="NightSaveTransition"/>, <see cref="RunSaveFileSlots"/>
    /// (<see cref="SaveFileStore"/>), <see cref="SimWorldState"/>, and participant fatigue recovery.
    /// Only a successful disk write changes the world and participant fatigue. Standalone writes
    /// complete the transition here. For a night staged by RunFlow, use CommitFlowWrite instead.
    /// </summary>
    public sealed class NightSaveStoreBridge
    {
        public const string SectionKey = NightSaveStateSnapshot.SectionKey;

        private long _lastProcessedAttempt;
        private readonly Func<SimSnapshot, bool>? _validateRunState;

        public NightSaveTransition Transition { get; }
        public RunSaveFileSlots Slots { get; }
        public SimWorldState World { get; }
        public double SleepRecovery { get; }

        /// <param name="validateRunState">Additional owner check for existing and staged snapshots.
        /// Required when either contains escape history. The caller stages a projected morning
        /// on a separate world. The bridge also validates the format, RNG and run progression.</param>
        public NightSaveStoreBridge(
            NightSaveTransition transition,
            RunSaveFileSlots slots,
            SimWorldState world,
            double sleepRecovery = PigFatigueModel.SleepRecovery,
            Func<SimSnapshot, bool>? validateRunState = null)
        {
            Transition = transition ?? throw new ArgumentNullException(nameof(transition));
            Slots = slots ?? throw new ArgumentNullException(nameof(slots));
            World = world ?? throw new ArgumentNullException(nameof(world));
            if (double.IsNaN(sleepRecovery) || double.IsInfinity(sleepRecovery) || sleepRecovery < 0.0)
            {
                throw new ArgumentOutOfRangeException(nameof(sleepRecovery), sleepRecovery,
                    "Sleep recovery must be finite and non-negative.");
            }
            SleepRecovery = sleepRecovery;
            _validateRunState = validateRunState;
        }

        public NightSaveStoreResult TrySleepAndStore(
            long elapsedTicks,
            IList<double> participantFatigue,
            RunSaveStoreContext context,
            VoteSnapshot? vote = null,
            bool wantsSleep = true)
        {
            ValidateWriteInputs(participantFatigue, context);

            if (RunScoringCalculator.IsDayLimitReached(Transition.Day)) return RejectedSleep();
            double[] snapshot = CopyFatigue(participantFatigue);
            if (!Transition.TrySleep(elapsedTicks, snapshot, vote, wantsSleep))
                return RejectedSleep();

            long attempt = Transition.Pending!.Attempt;
            return CommitPendingCore(attempt, participantFatigue, null, context);
        }

        public NightSaveStoreResult TrySleepAndStore(
            long elapsedTicks,
            IReadOnlyList<PigExertion> participants,
            RunSaveStoreContext context,
            VoteSnapshot? vote = null,
            bool wantsSleep = true)
        {
            if (participants == null) throw new ArgumentNullException(nameof(participants));
            if (context == null) throw new ArgumentNullException(nameof(context));
            context.ValidateEnvelopeMetadata();

            if (RunScoringCalculator.IsDayLimitReached(Transition.Day)) return RejectedSleep();
            double[] snapshot = ExtractFatigue(participants);
            if (!Transition.TrySleep(elapsedTicks, snapshot, vote, wantsSleep))
                return RejectedSleep();

            long attempt = Transition.Pending!.Attempt;
            return CommitPendingCore(attempt, null, participants, context);
        }

        /// <summary>
        /// For an accepted sleep in NightWrite. The synchronous owner must consume Pending via its
        /// own CompleteWrite and keep the returned flow snapshot. Do not complete the receipt again.
        /// A stale attempt never calls the owner. Invalid flow bindings are rejected before I/O.
        /// </summary>
        public NightSaveStoreResult CommitFlowWrite(long attempt, IList<double> participantFatigue,
            RunSaveStoreContext context, RunFlowSnapshot flow, Action<long, bool> completeWrite)
        {
            if (flow == null) throw new ArgumentNullException(nameof(flow));
            if (completeWrite == null) throw new ArgumentNullException(nameof(completeWrite));
            ValidateWriteInputs(participantFatigue, context);
            return CommitPendingCore(attempt, participantFatigue, null, context, flow: flow, completeWrite: completeWrite);
        }

        private static void ValidateWriteInputs(IList<double> participantFatigue, RunSaveStoreContext context)
        {
            if (participantFatigue == null) throw new ArgumentNullException(nameof(participantFatigue));
            if (context == null) throw new ArgumentNullException(nameof(context));
            if (IsReadOnlyList(participantFatigue))
                throw new ArgumentException("Participant fatigue list must be writable.", nameof(participantFatigue));
            context.ValidateEnvelopeMetadata();
        }

        public NightSaveStoreResult CommitPendingWrite(
            long attempt,
            IList<double> participantFatigue,
            RunSaveStoreContext context)
        {
            ValidateWriteInputs(participantFatigue, context);

            return CommitPendingCore(attempt, participantFatigue, null, context);
        }

        public NightSaveStoreResult CommitPendingWrite(
            long attempt,
            IReadOnlyList<PigExertion> participants,
            RunSaveStoreContext context)
        {
            if (participants == null) throw new ArgumentNullException(nameof(participants));
            if (context == null) throw new ArgumentNullException(nameof(context));
            ValidateParticipants(participants);
            context.ValidateEnvelopeMetadata();

            return CommitPendingCore(attempt, null, participants, context);
        }

        public NightSaveStoreResult CommitPendingWrite(long attempt, RunSaveStoreContext context)
        {
            if (context == null) throw new ArgumentNullException(nameof(context));
            context.ValidateEnvelopeMetadata();

            return CommitPendingCore(attempt, null, null, context);
        }

        private NightSaveStoreResult CommitPendingCore(
            long attempt,
            IList<double>? fatigueList,
            IReadOnlyList<PigExertion>? pigs,
            RunSaveStoreContext context,
            RunFlowSnapshot? flow = null,
            Action<long, bool>? completeWrite = null)
        {
            NightSave? pending = Transition.Pending;
            bool isDuplicate = (attempt > 0 && attempt <= _lastProcessedAttempt) ||
                (Transition.Confirmed != null && Transition.Confirmed.Attempt == attempt);

            if (isDuplicate || pending == null || pending.Attempt != attempt)
            {
                return new NightSaveStoreResult(
                    sleepAccepted: false,
                    attempt: attempt,
                    writeSucceeded: false,
                    nightConfirmed: false,
                    completeWriteAccepted: false,
                    fatigueRecovered: false,
                    duplicateAttempt: isDuplicate,
                    confirmedSave: Transition.Confirmed,
                    saveResult: null,
                    worldHash: World.Capture().ComputeWorldHash());
            }

            if (flow != null && (flow.State != RunFlowState.NightWrite || flow.Day != Transition.Day ||
                flow.Phase != DayPhase.FreeTime))
                throw new ArgumentException("Expected this day's pending NightWrite.", nameof(flow));

            if (fatigueList != null && fatigueList.Count != pending.Fatigue.Count)
            {
                throw new ArgumentException(
                    $"Expected {pending.Fatigue.Count} fatigue entries, got {fatigueList.Count}.",
                    nameof(fatigueList));
            }
            if (pigs != null)
            {
                if (pigs.Count != pending.Fatigue.Count)
                {
                    throw new ArgumentException(
                        $"Expected {pending.Fatigue.Count} participants, got {pigs.Count}.",
                        nameof(pigs));
                }

                for (int i = 0; i < pigs.Count; i++)
                {
                    if (pigs[i].Fatigue < pending.Fatigue[i])
                    {
                        throw new ArgumentException(
                            $"Participant {i} has fatigue {pigs[i].Fatigue}, which is below pending target {pending.Fatigue[i]}.",
                            nameof(pigs));
                    }
                }
            }

            var writeResult = StoreMorning(pending, context, flow, out var nextNightState);
            _lastProcessedAttempt = attempt;
            if (completeWrite == null)
                Transition.CompleteWrite(attempt, writeResult.IsSuccess);
            else
                completeWrite(attempt, writeResult.IsSuccess);

            if (Transition.Pending != null || (Transition.Confirmed == pending) != writeResult.IsSuccess)
                throw new InvalidOperationException("The write owner did not complete the pending night.");

            if (!writeResult.IsSuccess)
            {
                return new NightSaveStoreResult(
                    sleepAccepted: true,
                    attempt: attempt,
                    writeSucceeded: false,
                    nightConfirmed: false,
                    completeWriteAccepted: true,
                    fatigueRecovered: false,
                    duplicateAttempt: false,
                    confirmedSave: Transition.Confirmed,
                    saveResult: writeResult,
                    worldHash: World.Capture().ComputeWorldHash());
            }

            nextNightState!.StoreIn(World);

            bool recoveredParticipants = false;
            if (fatigueList != null)
            {
                for (int i = 0; i < fatigueList.Count; i++)
                    fatigueList[i] = pending.Fatigue[i];
                recoveredParticipants = true;
            }
            if (pigs != null)
            {
                for (int i = 0; i < pigs.Count; i++)
                {
                    PigExertion pig = pigs[i];
                    double target = pending.Fatigue[i];
                    double expectedWithDefault = Math.Max(PigFatigueModel.MinFatigue, pig.Fatigue - SleepRecovery);
                    double recoveryToApply = expectedWithDefault == target
                        ? SleepRecovery
                        : pig.Fatigue - target;
                    pig.ApplySleep(recoveryToApply);
                }
                recoveredParticipants = true;
            }

            return new NightSaveStoreResult(
                sleepAccepted: true,
                attempt: attempt,
                writeSucceeded: true,
                nightConfirmed: true,
                completeWriteAccepted: true,
                fatigueRecovered: recoveredParticipants,
                duplicateAttempt: false,
                confirmedSave: Transition.Confirmed,
                saveResult: writeResult,
                worldHash: World.Capture().ComputeWorldHash());
        }

        private SaveOperationResult<SaveEnvelope> StoreMorning(NightSave pending, RunSaveStoreContext context,
            RunFlowSnapshot? writing, out NightSaveStateSnapshot? morning)
        {
            morning = null;
            if (RunScoringCalculator.IsDayLimitReached(Transition.Day) || pending.Day != Transition.Day + 1)
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.InvariantViolation,
                    "Cannot save a morning beyond the farm day limit.");

            var existing = Slots.Read(context.FarmId, context.RunOrdinal);
            bool create = existing.ErrorCode == SaveErrorCode.FileNotFound;
            EscapeRunSnapshot? previous = null;
            if (!create)
            {
                if (!existing.IsSuccess) return existing;
                var validation = ValidateSlot(existing.Value, context, out previous);
                if (!validation.IsSuccess) return validation;
            }

            // Check the source before replacing v1, so a stale transition cannot mask
            // a newer morning even when the destination slot does not yet exist.
            var source = World.Capture();
            if (!TryReadPriorNight(source, out _))
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.InvariantViolation,
                    "The source night is invalid or ahead of this transition.");
            morning = NightSaveStateSnapshot.FromNightSave(pending);
            var stagedWorld = EmptyWorld();
            stagedWorld.Apply(source);
            morning.StoreIn(stagedWorld);
            var envelope = RunSaveSnapshot.Create(stagedWorld, context.LayoutDescriptor,
                context.ContentVersion, context.GameVersion, context.CreatedUtc);
            if (!TryReadRun(envelope, stagedWorld.Capture(), morning, out var staged) ||
                !PreservesProgress(previous, staged, writing))
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.InvariantViolation,
                    "The staged run state does not preserve the run or match the morning.");
            return create
                ? Slots.Create(context.FarmId, context.RunOrdinal, envelope, context.IsHost)
                : Slots.Overwrite(context.FarmId, context.RunOrdinal, envelope, context.IsHost);
        }

        private SaveOperationResult<SaveEnvelope> ValidateSlot(SaveEnvelope envelope, RunSaveStoreContext context,
            out EscapeRunSnapshot? previous)
        {
            previous = null;
            // A valid checksum does not imply that the payload or its night section can be loaded.
            var scratch = EmptyWorld();
            var restored = RunSaveSnapshot.Restore(envelope, scratch);
            if (!restored.IsSuccess)
                return SaveOperationResult<SaveEnvelope>.Failure(restored.ErrorCode, restored.ErrorMessage);
            if (envelope.ContentVersion != context.ContentVersion)
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.MissingContentCompatibility,
                    "Migrate the existing RunSave content before replacing it.");

            var snapshot = scratch.Capture();
            if (!TryReadPriorNight(snapshot, out var night))
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.InvariantViolation,
                    "The slot night is invalid or already at or beyond the requested morning.");
            if (!TryReadRun(envelope, snapshot, night, out previous))
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.InvariantViolation,
                    "The existing run state cannot be restored.");
            return SaveOperationResult<SaveEnvelope>.Success(envelope);
        }

        private bool TryReadPriorNight(SimSnapshot snapshot, out NightSaveStateSnapshot? night)
        {
            night = null;
            // Stage-boundary saves need not contain a night section. Check every version
            // even if a valid v1 was found first.
            foreach (var section in snapshot.PrivateState)
            {
                if (!section.Key.StartsWith("night.save.", StringComparison.Ordinal)) continue;
                if (section.Key != SectionKey || !NightSaveStateSnapshot.TryRestore(snapshot, out night) ||
                    night!.Phase != DayPhase.Feeding || night.Day < 1 || night.Day > Transition.Day)
                    return false;
            }
            return true;
        }

        private bool TryReadRun(SaveEnvelope envelope, SimSnapshot snapshot, NightSaveStateSnapshot? night,
            out EscapeRunSnapshot? run)
        {
            run = null;
            foreach (var section in snapshot.PrivateState)
            {
                if (!section.Key.StartsWith("escape.run.", StringComparison.Ordinal)) continue;
                if (section.Key != EscapeRunSnapshot.SectionKey || _validateRunState == null || World.Rng == null)
                    return false;

                // The format owner checks canonical IDs and the minimum RNG draws in a scratch world.
                var restored = EscapeRunSnapshot.RestoreRunSave(envelope, EmptyWorld());
                if (!restored.IsSuccess) return false;
                run = restored.Value.Run;
                var flow = run.Flow;
                if (flow.State != RunFlowState.StageDay) return false;
                // A stage boundary without a night may legitimately be in a later phase.
                if (night == null ? flow.Day > Transition.Day : flow.Day != night.Day || flow.Phase != night.Phase)
                    return false;
            }

            try
            {
                return _validateRunState == null || _validateRunState(snapshot);
            }
            catch (FormatException)
            {
                // Section decoders may throw on non-canonical data. Keep the old slot intact.
                return false;
            }
        }

        private static bool PreservesProgress(EscapeRunSnapshot? previous, EscapeRunSnapshot? staged,
            RunFlowSnapshot? writing)
        {
            if (staged == null) return previous == null && (writing == null || writing.Wariness == 0);
            if (writing != null)
            {
                var projected = RunFlow.Apply(writing, RunFlowInput.SaveWritten());
                if (!projected.Accepted || !projected.Snapshot.Serialize().AsSpan().SequenceEqual(staged.Flow.Serialize()))
                    return false;
            }
            if (previous == null) return true;

            // A valid standalone snapshot could still discard accepted crossings from this slot.
            var before = previous.Flow;
            var after = staged.Flow;
            int added = staged.CommittedAttemptIds.Count - previous.CommittedAttemptIds.Count;
            return before.Generation == after.Generation && before.KillTestNotCounted == after.KillTestNotCounted &&
                after.Stage >= before.Stage && after.Wariness >= before.Wariness &&
                after.Wariness - before.Wariness <= added &&
                new HashSet<long>(staged.CommittedAttemptIds).IsSupersetOf(previous.CommittedAttemptIds);
        }

        private NightSaveStoreResult RejectedSleep() =>
            new NightSaveStoreResult(
                sleepAccepted: false,
                attempt: 0,
                writeSucceeded: false,
                nightConfirmed: false,
                completeWriteAccepted: false,
                fatigueRecovered: false,
                duplicateAttempt: false,
                confirmedSave: Transition.Confirmed,
                saveResult: null,
                worldHash: World.Capture().ComputeWorldHash());

        private SimWorldState EmptyWorld() =>
            new SimWorldState(rng: World.Rng == null ? null : new RngStreams(World.Rng.RunSeed));

        private static bool IsReadOnlyList(IList<double> values) =>
            values is System.Collections.IList nonGeneric ? nonGeneric.IsReadOnly : values.IsReadOnly;

        private static double[] CopyFatigue(IList<double> values)
        {
            var copy = new double[values.Count];
            for (int i = 0; i < copy.Length; i++)
                copy[i] = values[i];
            return copy;
        }

        private static double[] ExtractFatigue(IReadOnlyList<PigExertion> participants)
        {
            ValidateParticipants(participants);
            var copy = new double[participants.Count];
            for (int i = 0; i < copy.Length; i++)
                copy[i] = participants[i].Fatigue;
            return copy;
        }

        private static void ValidateParticipants(IReadOnlyList<PigExertion> participants)
        {
            for (int i = 0; i < participants.Count; i++)
            {
                if (participants[i] == null)
                    throw new ArgumentException($"Participant at index {i} is null.", nameof(participants));
            }
        }
    }
}
