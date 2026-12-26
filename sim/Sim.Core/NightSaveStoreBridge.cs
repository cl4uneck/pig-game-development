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
            if (day < 0) throw new ArgumentOutOfRangeException(nameof(day));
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
    /// Writes to a staged copy of the world first; only on successful disk persistence does it
    /// commit the world night state, recover participant fatigue, and call
    /// <see cref="NightSaveTransition.CompleteWrite(long, bool)"/> with <c>true</c>.
    /// </summary>
    public sealed class NightSaveStoreBridge
    {
        public const string SectionKey = NightSaveStateSnapshot.SectionKey;

        private readonly HashSet<long> _processedAttempts = new HashSet<long>();

        public NightSaveTransition Transition { get; }
        public RunSaveFileSlots Slots { get; }
        public SimWorldState World { get; }
        public double SleepRecovery { get; }

        public NightSaveStoreBridge(
            NightSaveTransition transition,
            RunSaveFileSlots slots,
            SimWorldState world,
            double sleepRecovery = PigFatigueModel.SleepRecovery)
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
        }

        public NightSaveStoreResult TrySleepAndStore(
            long elapsedTicks,
            IList<double> participantFatigue,
            RunSaveStoreContext context,
            VoteSnapshot? vote = null,
            bool wantsSleep = true)
        {
            if (participantFatigue == null) throw new ArgumentNullException(nameof(participantFatigue));
            if (context == null) throw new ArgumentNullException(nameof(context));
            if (IsReadOnlyList(participantFatigue))
                throw new ArgumentException("Participant fatigue list must be writable.", nameof(participantFatigue));
            context.ValidateEnvelopeMetadata();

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

            double[] snapshot = ExtractFatigue(participants);
            if (!Transition.TrySleep(elapsedTicks, snapshot, vote, wantsSleep))
                return RejectedSleep();

            long attempt = Transition.Pending!.Attempt;
            return CommitPendingCore(attempt, null, participants, context);
        }

        public NightSaveStoreResult CommitPendingWrite(
            long attempt,
            IList<double> participantFatigue,
            RunSaveStoreContext context)
        {
            if (participantFatigue == null) throw new ArgumentNullException(nameof(participantFatigue));
            if (context == null) throw new ArgumentNullException(nameof(context));
            if (IsReadOnlyList(participantFatigue))
                throw new ArgumentException("Participant fatigue list must be writable.", nameof(participantFatigue));
            context.ValidateEnvelopeMetadata();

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
            RunSaveStoreContext context)
        {
            NightSave? pending = Transition.Pending;
            bool isDuplicate = _processedAttempts.Contains(attempt) ||
                (Transition.Confirmed != null && Transition.Confirmed.Attempt == attempt);

            if (isDuplicate || pending == null || pending.Attempt != attempt)
            {
                bool completeAccepted = Transition.CompleteWrite(attempt, false);
                return new NightSaveStoreResult(
                    sleepAccepted: false,
                    attempt: attempt,
                    writeSucceeded: false,
                    nightConfirmed: false,
                    completeWriteAccepted: completeAccepted,
                    fatigueRecovered: false,
                    duplicateAttempt: isDuplicate,
                    confirmedSave: Transition.Confirmed,
                    saveResult: null,
                    worldHash: World.Capture().ComputeWorldHash());
            }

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

            NightSaveStateSnapshot nextNightState = NightSaveStateSnapshot.FromNightSave(pending);
            SimWorldState stagedWorld = CloneWorld(World);
            nextNightState.StoreIn(stagedWorld);

            SaveEnvelope envelope = RunSaveSnapshot.Create(
                stagedWorld,
                context.LayoutDescriptor,
                context.ContentVersion,
                context.GameVersion,
                context.CreatedUtc);

            SaveOperationResult<SaveEnvelope> existing = Slots.Read(context.FarmId, context.RunOrdinal);
            SaveOperationResult<SaveEnvelope> writeResult;
            if (existing.ErrorCode == SaveErrorCode.FileNotFound)
            {
                writeResult = Slots.Create(context.FarmId, context.RunOrdinal, envelope, context.IsHost);
            }
            else if (!existing.IsSuccess)
            {
                writeResult = existing;
            }
            else if (existing.Value == null ||
                     existing.Value.Kind != SaveKind.RunSave ||
                     existing.Value.SchemaVersion != RunSaveSnapshot.SchemaVersion)
            {
                writeResult = SaveOperationResult<SaveEnvelope>.Failure(
                    existing.Value?.Kind == SaveKind.RunSave ? SaveErrorCode.InvalidVersion : SaveErrorCode.InvalidFormat,
                    "Existing save slot is not a compatible RunSave.");
            }
            else
            {
                writeResult = Slots.Overwrite(context.FarmId, context.RunOrdinal, envelope, context.IsHost);
            }

            _processedAttempts.Add(attempt);

            if (!writeResult.IsSuccess)
            {
                bool failedAccepted = Transition.CompleteWrite(attempt, false);
                return new NightSaveStoreResult(
                    sleepAccepted: true,
                    attempt: attempt,
                    writeSucceeded: false,
                    nightConfirmed: false,
                    completeWriteAccepted: failedAccepted,
                    fatigueRecovered: false,
                    duplicateAttempt: false,
                    confirmedSave: Transition.Confirmed,
                    saveResult: writeResult,
                    worldHash: World.Capture().ComputeWorldHash());
            }

            nextNightState.StoreIn(World);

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

            bool confirmedAccepted = Transition.CompleteWrite(attempt, true);
            return new NightSaveStoreResult(
                sleepAccepted: true,
                attempt: attempt,
                writeSucceeded: true,
                nightConfirmed: confirmedAccepted,
                completeWriteAccepted: confirmedAccepted,
                fatigueRecovered: recoveredParticipants,
                duplicateAttempt: false,
                confirmedSave: Transition.Confirmed,
                saveResult: writeResult,
                worldHash: World.Capture().ComputeWorldHash());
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

        private static SimWorldState CloneWorld(SimWorldState source)
        {
            RngStreams? rng = source.Rng != null ? new RngStreams(source.Rng.RunSeed) : null;
            var clone = new SimWorldState(source.Tick, rng);
            clone.Apply(source.Capture());
            return clone;
        }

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
