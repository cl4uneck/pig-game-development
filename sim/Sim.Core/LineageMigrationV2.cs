using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Globalization;
using System.IO;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;
using System.Xml;

namespace Sim.Core
{
    /// <summary>
    /// Unambiguous canonical event key (version, farmId, runId, pigId, outcomeKind) used by v1 -> v2 profile migration.
    /// Independent of FinalEventId.cs and encoded with explicit UTF-8 byte lengths to prevent concatenation collisions.
    /// </summary>
    public readonly struct MigrationEventKey : IEquatable<MigrationEventKey>
    {
        public const int CurrentVersion = 1;

        public int Version { get; }
        public string FarmId { get; }
        public string RunId { get; }
        public string PigId { get; }
        public string OutcomeKind { get; }

        public MigrationEventKey(int version, string farmId, string runId, string pigId, string outcomeKind)
        {
            if (version < 1) throw new ArgumentOutOfRangeException(nameof(version), "Event key version must be >= 1.");
            if (string.IsNullOrWhiteSpace(farmId)) throw new ArgumentException("FarmId must be non-empty.", nameof(farmId));
            if (string.IsNullOrWhiteSpace(runId)) throw new ArgumentException("RunId must be non-empty.", nameof(runId));
            if (string.IsNullOrWhiteSpace(pigId)) throw new ArgumentException("PigId must be non-empty.", nameof(pigId));
            if (string.IsNullOrWhiteSpace(outcomeKind)) throw new ArgumentException("OutcomeKind must be non-empty.", nameof(outcomeKind));

            Version = version;
            FarmId = farmId;
            RunId = runId;
            PigId = pigId;
            OutcomeKind = outcomeKind;
        }

        public static bool TryCreate(
            int version,
            string? farmId,
            string? runId,
            string? pigId,
            string? outcomeKind,
            out MigrationEventKey key)
        {
            if (version < 1
                || string.IsNullOrWhiteSpace(farmId)
                || string.IsNullOrWhiteSpace(runId)
                || string.IsNullOrWhiteSpace(pigId)
                || string.IsNullOrWhiteSpace(outcomeKind))
            {
                key = default;
                return false;
            }

            key = new MigrationEventKey(version, farmId!, runId!, pigId!, outcomeKind!);
            return true;
        }

        /// <summary>
        /// Canonical byte representation with version and 32-bit little-endian UTF-8 length prefixes for each field.
        /// </summary>
        public byte[] ToCanonicalBytes()
        {
            byte[] farmBytes = Encoding.UTF8.GetBytes(FarmId);
            byte[] runBytes = Encoding.UTF8.GetBytes(RunId);
            byte[] pigBytes = Encoding.UTF8.GetBytes(PigId);
            byte[] outcomeBytes = Encoding.UTF8.GetBytes(OutcomeKind);

            int total = 4 + (4 * 4) + farmBytes.Length + runBytes.Length + pigBytes.Length + outcomeBytes.Length;
            byte[] buffer = new byte[total];
            int offset = 0;

            WriteInt32LittleEndian(buffer, ref offset, Version);
            WriteLengthPrefixed(buffer, ref offset, farmBytes);
            WriteLengthPrefixed(buffer, ref offset, runBytes);
            WriteLengthPrefixed(buffer, ref offset, pigBytes);
            WriteLengthPrefixed(buffer, ref offset, outcomeBytes);
            return buffer;
        }

        /// <summary>
        /// Deterministic identifier derived from canonical length-prefixed UTF-8 bytes.
        /// </summary>
        public string ToCanonicalId()
        {
            ulong hash = StableHash.Mix64(StableHash.Fnv1a64(ToCanonicalBytes()));
            return string.Concat(
                "evt-v",
                Version.ToString(CultureInfo.InvariantCulture),
                "-",
                hash.ToString("x16", CultureInfo.InvariantCulture));
        }

        public bool SamePigSubject(MigrationEventKey other) =>
            Version == other.Version
            && string.Equals(FarmId, other.FarmId, StringComparison.Ordinal)
            && string.Equals(RunId, other.RunId, StringComparison.Ordinal)
            && string.Equals(PigId, other.PigId, StringComparison.Ordinal);

        public bool ConflictsWith(MigrationEventKey other) =>
            SamePigSubject(other) && !string.Equals(OutcomeKind, other.OutcomeKind, StringComparison.Ordinal);

        public bool Equals(MigrationEventKey other) =>
            Version == other.Version
            && string.Equals(FarmId, other.FarmId, StringComparison.Ordinal)
            && string.Equals(RunId, other.RunId, StringComparison.Ordinal)
            && string.Equals(PigId, other.PigId, StringComparison.Ordinal)
            && string.Equals(OutcomeKind, other.OutcomeKind, StringComparison.Ordinal);

        public override bool Equals(object? obj) => obj is MigrationEventKey other && Equals(other);

        public override int GetHashCode()
        {
            ulong hash = StableHash.Fnv1a64(ToCanonicalBytes());
            return unchecked((int)(hash ^ (hash >> 32)));
        }

        public override string ToString() => ToCanonicalId();

        private static void WriteInt32LittleEndian(byte[] buffer, ref int offset, int value)
        {
            buffer[offset++] = (byte)(value & 0xFF);
            buffer[offset++] = (byte)((value >> 8) & 0xFF);
            buffer[offset++] = (byte)((value >> 16) & 0xFF);
            buffer[offset++] = (byte)((value >> 24) & 0xFF);
        }

        private static void WriteLengthPrefixed(byte[] buffer, ref int offset, byte[] bytes)
        {
            WriteInt32LittleEndian(buffer, ref offset, bytes.Length);
            Buffer.BlockCopy(bytes, 0, buffer, offset, bytes.Length);
            offset += bytes.Length;
        }
    }

    public enum LegacyAwardStatus
    {
        Unknown = 0,
        ConfirmedAwarded = 1,
        NotAwarded = 2
    }

    public enum MigrationRecordStatus
    {
        CommittedLegacy = 0,
        LegacyUnresolved = 1
    }

    public enum LegacyTagReplayStatus
    {
        Replayable = 0,
        MissingReplayData = 1
    }

    public enum OutcomeRetryDecision
    {
        Allowed = 0,
        AlreadyCommitted = 1,
        BlockedByLegacyUnresolved = 2,
        ConflictingOutcome = 3,
        AlreadyFinalizedOrdinal = 4
    }

    /// <summary>
    /// Preserved score tag for a migrated historical outcome. Never fabricates missing §13.6 replay fields.
    /// </summary>
    public sealed class LegacyScoreTag
    {
        public int SavedScore { get; }
        public bool IsLegacy { get; }
        public LegacyTagReplayStatus ReplayStatus { get; }
        public string? ReplayError { get; }
        public int? FormulaVersion { get; }
        public string? CatalogVersion { get; }
        public int? Stage { get; }
        public string? BreedId { get; }
        public string? OutcomeKind { get; }

        public bool HasCompleteReplayFields =>
            ReplayStatus == LegacyTagReplayStatus.Replayable
            && FormulaVersion.HasValue
            && !string.IsNullOrEmpty(CatalogVersion)
            && Stage.HasValue
            && !string.IsNullOrEmpty(BreedId)
            && !string.IsNullOrEmpty(OutcomeKind);

        public LegacyScoreTag(
            int savedScore,
            bool isLegacy,
            LegacyTagReplayStatus replayStatus,
            string? replayError,
            int? formulaVersion = null,
            string? catalogVersion = null,
            int? stage = null,
            string? breedId = null,
            string? outcomeKind = null)
        {
            SavedScore = savedScore;
            IsLegacy = isLegacy;
            ReplayStatus = replayStatus;
            ReplayError = replayError;
            FormulaVersion = formulaVersion;
            CatalogVersion = catalogVersion;
            Stage = stage;
            BreedId = breedId;
            OutcomeKind = outcomeKind;
        }

        internal static LegacyScoreTag FromLegacyRecord(LegacyHistoryRecordV1 record, string? resolvedBreedId)
        {
            bool replayable = record.HasReplayData
                && record.FormulaVersion.HasValue
                && !string.IsNullOrWhiteSpace(record.CatalogVersion)
                && record.Stage.HasValue
                && !string.IsNullOrWhiteSpace(resolvedBreedId)
                && !string.IsNullOrWhiteSpace(record.OutcomeKind);

            return new LegacyScoreTag(
                savedScore: record.SavedScore,
                isLegacy: true,
                replayStatus: replayable ? LegacyTagReplayStatus.Replayable : LegacyTagReplayStatus.MissingReplayData,
                replayError: replayable ? null : "Legacy score tag lacks §13.6 replay inputs; saved score preserved without recalculation.",
                formulaVersion: replayable ? record.FormulaVersion : null,
                catalogVersion: replayable ? record.CatalogVersion : null,
                stage: record.Stage,
                breedId: resolvedBreedId,
                outcomeKind: record.OutcomeKind);
        }
    }

    /// <summary>
    /// Historical run/outcome record stored in a v1 profile.
    /// </summary>
    public sealed class LegacyHistoryRecordV1
    {
        public string? RecordId { get; }
        public string? FarmId { get; }
        public string? RunId { get; }
        public string? PigId { get; }
        public string? OutcomeKind { get; }
        public int? RunOrdinal { get; }
        public string? BreedId { get; }
        public int? Stage { get; }
        public int SavedScore { get; }
        public LegacyAwardStatus AwardStatus { get; }
        public bool HasReplayData { get; }
        public int? FormulaVersion { get; }
        public string? CatalogVersion { get; }

        public LegacyHistoryRecordV1(
            string? recordId,
            string? farmId,
            string? runId,
            string? pigId,
            string? outcomeKind,
            int? runOrdinal,
            string? breedId,
            int? stage,
            int savedScore,
            LegacyAwardStatus awardStatus,
            bool hasReplayData,
            int? formulaVersion = null,
            string? catalogVersion = null)
        {
            RecordId = recordId;
            FarmId = farmId;
            RunId = runId;
            PigId = pigId;
            OutcomeKind = outcomeKind;
            RunOrdinal = runOrdinal;
            BreedId = breedId;
            Stage = stage;
            SavedScore = savedScore;
            AwardStatus = awardStatus;
            HasReplayData = hasReplayData;
            FormulaVersion = formulaVersion;
            CatalogVersion = catalogVersion;
        }
    }

    /// <summary>
    /// Optional legacy farm memory block in a v1 profile. Missing fields default per ADR-006.
    /// </summary>
    public sealed class LegacyFarmMemoryV1
    {
        public int? LastCompletedRunOrdinal { get; }
        public IReadOnlyList<EscapeObservation> Observations { get; }
        public IReadOnlyList<CountermeasureWindow> Countermeasures { get; }
        public IReadOnlyList<AppliedCountermeasure> LastApplied { get; }

        public LegacyFarmMemoryV1(
            int? lastCompletedRunOrdinal = null,
            IEnumerable<EscapeObservation>? observations = null,
            IEnumerable<CountermeasureWindow>? countermeasures = null,
            IEnumerable<AppliedCountermeasure>? lastApplied = null)
        {
            LastCompletedRunOrdinal = lastCompletedRunOrdinal;
            Observations = observations != null ? new List<EscapeObservation>(observations) : new List<EscapeObservation>();
            Countermeasures = countermeasures != null ? new List<CountermeasureWindow>(countermeasures) : new List<CountermeasureWindow>();
            LastApplied = lastApplied != null ? new List<AppliedCountermeasure>(lastApplied) : new List<AppliedCountermeasure>();
        }
    }

    public sealed class LegacyActivePigV1
    {
        public string? PigId { get; }
        public string? BreedId { get; }
        public int Generation { get; }
        public int SiblingIndex { get; }

        public LegacyActivePigV1(string? pigId, string? breedId = null, int generation = 1, int siblingIndex = 0)
        {
            PigId = pigId;
            BreedId = breedId;
            Generation = generation;
            SiblingIndex = siblingIndex;
        }
    }

    public sealed class LegacyActiveRunV1
    {
        public string? SlotId { get; }
        public string? FarmId { get; }
        public string? RunId { get; }
        public int? RunOrdinal { get; }
        public ulong RunSeed { get; }
        public string? LayoutDescriptor { get; }
        public IReadOnlyList<LegacyActivePigV1> Pigs { get; }
        public IReadOnlyList<EscapeObservation> CurrentRunObservations { get; }
        public IReadOnlyList<CountermeasureWindow> ActiveCountermeasuresSnapshot { get; }
        public bool HasUnreconciledHistory { get; }

        public LegacyActiveRunV1(
            string? slotId,
            string? farmId,
            string? runId,
            int? runOrdinal,
            ulong runSeed,
            string? layoutDescriptor = null,
            IEnumerable<LegacyActivePigV1>? pigs = null,
            IEnumerable<EscapeObservation>? currentRunObservations = null,
            IEnumerable<CountermeasureWindow>? activeCountermeasuresSnapshot = null,
            bool hasUnreconciledHistory = false)
        {
            SlotId = slotId;
            FarmId = farmId;
            RunId = runId;
            RunOrdinal = runOrdinal;
            RunSeed = runSeed;
            LayoutDescriptor = layoutDescriptor;
            Pigs = pigs != null ? new List<LegacyActivePigV1>(pigs) : new List<LegacyActivePigV1>();
            CurrentRunObservations = currentRunObservations != null
                ? new List<EscapeObservation>(currentRunObservations)
                : new List<EscapeObservation>();
            ActiveCountermeasuresSnapshot = activeCountermeasuresSnapshot != null
                ? new List<CountermeasureWindow>(activeCountermeasuresSnapshot)
                : new List<CountermeasureWindow>();
            HasUnreconciledHistory = hasUnreconciledHistory;
        }
    }

    /// <summary>
    /// Version 1 host profile snapshot to be migrated deterministically to v2.
    /// </summary>
    public sealed class LegacyProfileV1
    {
        public int SchemaVersion { get; }
        public string? FarmId { get; }
        public string ActiveRunSlotId { get; }
        public int AggregatedScoreBalance { get; }
        public IReadOnlyList<DiscoveryKey> Discoveries { get; }
        public IReadOnlyList<LegacyHistoryRecordV1> History { get; }
        public LegacyFarmMemoryV1? FarmMemory { get; }
        public LegacyActiveRunV1? ActiveRun { get; }
        public LineageGraph? Lineage { get; }
        public IReadOnlyDictionary<string, int> BreedUpgrades { get; }

        public LegacyProfileV1(
            int schemaVersion,
            string? farmId,
            string activeRunSlotId,
            int aggregatedScoreBalance,
            IEnumerable<DiscoveryKey>? discoveries,
            IEnumerable<LegacyHistoryRecordV1>? history,
            LegacyFarmMemoryV1? farmMemory = null,
            LegacyActiveRunV1? activeRun = null,
            LineageGraph? lineage = null,
            IReadOnlyDictionary<string, int>? breedUpgrades = null)
        {
            SchemaVersion = schemaVersion;
            FarmId = farmId;
            ActiveRunSlotId = activeRunSlotId ?? string.Empty;
            AggregatedScoreBalance = aggregatedScoreBalance;
            Discoveries = discoveries != null ? new List<DiscoveryKey>(discoveries) : new List<DiscoveryKey>();
            History = history != null ? new List<LegacyHistoryRecordV1>(history) : new List<LegacyHistoryRecordV1>();
            FarmMemory = farmMemory;
            ActiveRun = activeRun;
            Lineage = lineage;
            BreedUpgrades = breedUpgrades != null
                ? new ReadOnlyDictionary<string, int>(new Dictionary<string, int>(breedUpgrades, StringComparer.Ordinal))
                : new ReadOnlyDictionary<string, int>(new Dictionary<string, int>(StringComparer.Ordinal));
        }
    }

    /// <summary>
    /// Migrated v2 history entry, either committed-legacy with an unambiguous event key or legacy-unresolved.
    /// </summary>
    public sealed class MigratedHistoryEntryV2
    {
        public string EntryId { get; }
        public MigrationRecordStatus Status { get; }
        public string StatusToken => Status == MigrationRecordStatus.CommittedLegacy ? "committed-legacy" : "legacy-unresolved";
        public bool IsCommitted => Status == MigrationRecordStatus.CommittedLegacy;
        public bool IsLegacy => true;
        public MigrationEventKey? EventKey { get; }
        public string? DeterministicEventId => EventKey?.ToCanonicalId();
        public string? FarmId { get; }
        public string? RunId { get; }
        public string? PigId { get; }
        public string? OutcomeKind { get; }
        public int? RunOrdinal { get; }
        public string? BreedId { get; }
        public LegacyScoreTag ScoreTag { get; }
        public string? UnresolvedReason { get; }

        internal MigratedHistoryEntryV2(
            string entryId,
            MigrationRecordStatus status,
            MigrationEventKey? eventKey,
            string? farmId,
            string? runId,
            string? pigId,
            string? outcomeKind,
            int? runOrdinal,
            string? breedId,
            LegacyScoreTag scoreTag,
            string? unresolvedReason)
        {
            EntryId = entryId;
            Status = status;
            EventKey = eventKey;
            FarmId = farmId;
            RunId = runId;
            PigId = pigId;
            OutcomeKind = outcomeKind;
            RunOrdinal = runOrdinal;
            BreedId = breedId;
            ScoreTag = scoreTag;
            UnresolvedReason = unresolvedReason;
        }
    }

    /// <summary>
    /// Blocks automatic replay of any outcome that could potentially correspond to an unresolved legacy record.
    /// Known non-empty fields constrain the match; missing fields act as wildcards so ambiguous retries are refused.
    /// </summary>
    public sealed class UnresolvedOutcomeBlocker
    {
        public string SourceEntryId { get; }
        public string? FarmId { get; }
        public string? RunId { get; }
        public string? PigId { get; }
        public string? OutcomeKind { get; }
        public int? RunOrdinal { get; }
        public string? BreedId { get; }
        public string Reason { get; }

        internal UnresolvedOutcomeBlocker(
            string sourceEntryId,
            string? farmId,
            string? runId,
            string? pigId,
            string? outcomeKind,
            int? runOrdinal,
            string? breedId,
            string reason)
        {
            SourceEntryId = sourceEntryId;
            FarmId = string.IsNullOrWhiteSpace(farmId) ? null : farmId;
            RunId = string.IsNullOrWhiteSpace(runId) ? null : runId;
            PigId = string.IsNullOrWhiteSpace(pigId) ? null : pigId;
            OutcomeKind = string.IsNullOrWhiteSpace(outcomeKind) ? null : outcomeKind;
            RunOrdinal = runOrdinal;
            BreedId = string.IsNullOrWhiteSpace(breedId) ? null : breedId;
            Reason = reason;
        }

        public bool PotentiallyMatches(
            string? farmId,
            string? runId,
            string? pigId,
            string? outcomeKind,
            int? runOrdinal = null,
            string? breedId = null)
        {
            return FieldCompatible(FarmId, farmId)
                && FieldCompatible(RunId, runId)
                && FieldCompatible(PigId, pigId)
                && FieldCompatible(OutcomeKind, outcomeKind)
                && (!RunOrdinal.HasValue || !runOrdinal.HasValue || RunOrdinal.Value == runOrdinal.Value)
                && FieldCompatible(BreedId, breedId);
        }

        private static bool FieldCompatible(string? blockerField, string? candidateField)
        {
            if (string.IsNullOrWhiteSpace(blockerField) || string.IsNullOrWhiteSpace(candidateField))
            {
                return true;
            }

            return string.Equals(blockerField, candidateField, StringComparison.Ordinal);
        }
    }

    public sealed class MigratedActivePigV2
    {
        public string PigId { get; }
        public string BreedId { get; }
        public int Generation { get; }
        public int SiblingIndex { get; }

        internal MigratedActivePigV2(string pigId, string breedId, int generation, int siblingIndex)
        {
            PigId = pigId;
            BreedId = breedId;
            Generation = generation;
            SiblingIndex = siblingIndex;
        }
    }

    public sealed class MigratedActiveRunV2
    {
        public string SlotId { get; }
        public string FarmId { get; }
        public string RunId { get; }
        public int RunOrdinal { get; }
        public ulong RunSeed { get; }
        public string LayoutDescriptor { get; }
        public IReadOnlyList<MigratedActivePigV2> Pigs { get; }
        public string PrimaryPigId { get; }
        public IReadOnlyList<EscapeObservation> CurrentRunObservations { get; }
        public IReadOnlyList<CountermeasureWindow> ActiveCountermeasuresSnapshot { get; }
        public bool HasUnreconciledHistory { get; }
        public bool BlocksAmbiguousRetry { get; }

        internal MigratedActiveRunV2(
            string slotId,
            string farmId,
            string runId,
            int runOrdinal,
            ulong runSeed,
            string layoutDescriptor,
            IReadOnlyList<MigratedActivePigV2> pigs,
            string primaryPigId,
            IReadOnlyList<EscapeObservation> currentRunObservations,
            IReadOnlyList<CountermeasureWindow> activeCountermeasuresSnapshot,
            bool hasUnreconciledHistory,
            bool blocksAmbiguousRetry)
        {
            SlotId = slotId;
            FarmId = farmId;
            RunId = runId;
            RunOrdinal = runOrdinal;
            RunSeed = runSeed;
            LayoutDescriptor = layoutDescriptor;
            Pigs = pigs;
            PrimaryPigId = primaryPigId;
            CurrentRunObservations = currentRunObservations;
            ActiveCountermeasuresSnapshot = activeCountermeasuresSnapshot;
            HasUnreconciledHistory = hasUnreconciledHistory;
            BlocksAmbiguousRetry = blocksAmbiguousRetry;
        }
    }

    public sealed class OutcomeRetryEvaluation
    {
        public OutcomeRetryDecision Decision { get; }
        public bool IsAllowed => Decision == OutcomeRetryDecision.Allowed;
        public int ScoreDelta { get; }
        public int XpDelta { get; }
        public MigratedHistoryEntryV2? MatchedEntry { get; }
        public UnresolvedOutcomeBlocker? BlockingEntry { get; }
        public string Reason { get; }

        internal OutcomeRetryEvaluation(
            OutcomeRetryDecision decision,
            string reason,
            MigratedHistoryEntryV2? matchedEntry = null,
            UnresolvedOutcomeBlocker? blockingEntry = null)
        {
            Decision = decision;
            ScoreDelta = 0;
            XpDelta = 0;
            MatchedEntry = matchedEntry;
            BlockingEntry = blockingEntry;
            Reason = reason;
        }
    }

    /// <summary>
    /// Version 2 host profile produced by deterministic v1 -> v2 migration.
    /// </summary>
    public sealed class MigratedProfileV2
    {
        public int SchemaVersion => LineageMigrationV2.TargetSchemaVersion;
        public string FarmId { get; }
        public string ActiveRunSlotId { get; }
        public int InitialScoreBalance { get; }
        public int SyntheticEventsGenerated => 0;
        public int MigrationScoreDelta => 0;
        public int MigrationXpDelta => 0;
        public IReadOnlyList<DiscoveryKey> Discoveries { get; }
        public IReadOnlyList<MigratedHistoryEntryV2> History { get; }
        public IReadOnlyList<UnresolvedOutcomeBlocker> UnresolvedBlockers { get; }
        public FarmMemoryState FarmMemory { get; }
        public MigratedActiveRunV2? ActiveRun { get; }
        public LineageGraph Lineage { get; }
        public IReadOnlyDictionary<string, int> BreedUpgrades { get; }

        private readonly HashSet<DiscoveryKey> _discoverySet;

        internal MigratedProfileV2(
            string farmId,
            string activeRunSlotId,
            int initialScoreBalance,
            IReadOnlyList<DiscoveryKey> discoveries,
            IReadOnlyList<MigratedHistoryEntryV2> history,
            IReadOnlyList<UnresolvedOutcomeBlocker> unresolvedBlockers,
            FarmMemoryState farmMemory,
            MigratedActiveRunV2? activeRun,
            LineageGraph lineage,
            IReadOnlyDictionary<string, int> breedUpgrades)
        {
            FarmId = farmId;
            ActiveRunSlotId = activeRunSlotId;
            InitialScoreBalance = initialScoreBalance;
            Discoveries = discoveries;
            History = history;
            UnresolvedBlockers = unresolvedBlockers;
            FarmMemory = farmMemory;
            ActiveRun = activeRun;
            Lineage = lineage;
            BreedUpgrades = breedUpgrades;
            _discoverySet = new HashSet<DiscoveryKey>(discoveries);
        }

        public bool HasDiscovery(DiscoveryKind kind, string breedId, string targetId) =>
            !string.IsNullOrWhiteSpace(breedId)
            && !string.IsNullOrWhiteSpace(targetId)
            && _discoverySet.Contains(new DiscoveryKey(kind, breedId, targetId));

        /// <summary>
        /// Evaluates net new XP (R6) for candidate discoveries against already-migrated set X[b].
        /// Existing discoveries always contribute 0 XP.
        /// </summary>
        public int EvaluateNewDiscoveriesXpDelta(IEnumerable<DiscoveryKey>? candidateDiscoveries)
        {
            if (candidateDiscoveries == null) return 0;

            var novel = new HashSet<DiscoveryKey>();
            foreach (DiscoveryKey key in candidateDiscoveries)
            {
                if (!_discoverySet.Contains(key))
                {
                    novel.Add(key);
                }
            }

            return novel.Count;
        }

        /// <summary>
        /// Checks whether an outcome can be newly awarded or is already committed, conflicting,
        /// blocked by a legacy-unresolved record, or covered by LastCompletedRunOrdinal.
        /// </summary>
        public OutcomeRetryEvaluation EvaluateOutcome(
            string farmId,
            string runId,
            string pigId,
            string outcomeKind,
            int? runOrdinal = null,
            string? breedId = null)
        {
            if (!MigrationEventKey.TryCreate(MigrationEventKey.CurrentVersion, farmId, runId, pigId, outcomeKind, out MigrationEventKey candidateKey))
            {
                return new OutcomeRetryEvaluation(
                    OutcomeRetryDecision.BlockedByLegacyUnresolved,
                    "Candidate outcome is missing required stable event identity fields.");
            }

            for (int i = 0; i < History.Count; i++)
            {
                MigratedHistoryEntryV2 entry = History[i];
                if (!entry.IsCommitted || !(entry.EventKey is MigrationEventKey existingKey)) continue;

                if (existingKey.Equals(candidateKey))
                {
                    return new OutcomeRetryEvaluation(
                        OutcomeRetryDecision.AlreadyCommitted,
                        "Outcome already committed in migrated legacy history.",
                        matchedEntry: entry);
                }

                if (existingKey.ConflictsWith(candidateKey))
                {
                    return new OutcomeRetryEvaluation(
                        OutcomeRetryDecision.ConflictingOutcome,
                        "Conflicting outcome for pig subject (" + farmId + ", " + runId + ", " + pigId + ").",
                        matchedEntry: entry);
                }
            }

            for (int i = 0; i < UnresolvedBlockers.Count; i++)
            {
                UnresolvedOutcomeBlocker blocker = UnresolvedBlockers[i];
                if (blocker.PotentiallyMatches(farmId, runId, pigId, outcomeKind, runOrdinal, breedId))
                {
                    return new OutcomeRetryEvaluation(
                        OutcomeRetryDecision.BlockedByLegacyUnresolved,
                        "Blocked by legacy-unresolved history entry '" + blocker.SourceEntryId + "': " + blocker.Reason,
                        blockingEntry: blocker);
                }
            }

            if (ActiveRun != null
                && ActiveRun.BlocksAmbiguousRetry
                && string.Equals(ActiveRun.FarmId, farmId, StringComparison.Ordinal)
                && string.Equals(ActiveRun.RunId, runId, StringComparison.Ordinal))
            {
                return new OutcomeRetryEvaluation(
                    OutcomeRetryDecision.BlockedByLegacyUnresolved,
                    "Active legacy run cannot be reconciled with prior awarded history.");
            }

            if (runOrdinal.HasValue && runOrdinal.Value <= FarmMemory.LastCompletedRunOrdinal)
            {
                return new OutcomeRetryEvaluation(
                    OutcomeRetryDecision.AlreadyFinalizedOrdinal,
                    "Run ordinal " + runOrdinal.Value + " is <= LastCompletedRunOrdinal (" + FarmMemory.LastCompletedRunOrdinal + ").");
            }

            return new OutcomeRetryEvaluation(OutcomeRetryDecision.Allowed, "Outcome is unambiguous and eligible.");
        }

        /// <summary>
        /// Explicitly resolves a legacy-unresolved history entry once unambiguous IDs are supplied.
        /// Never guesses IDs automatically.
        /// </summary>
        public bool TryResolveUnresolvedEntry(
            string entryId,
            string farmId,
            string runId,
            string pigId,
            string outcomeKind,
            out MigratedProfileV2 updated)
        {
            if (string.IsNullOrWhiteSpace(entryId)
                || !MigrationEventKey.TryCreate(MigrationEventKey.CurrentVersion, farmId, runId, pigId, outcomeKind, out MigrationEventKey resolvedKey))
            {
                updated = this;
                return false;
            }

            int targetIndex = -1;
            for (int i = 0; i < History.Count; i++)
            {
                if (string.Equals(History[i].EntryId, entryId, StringComparison.Ordinal))
                {
                    targetIndex = i;
                    break;
                }
            }

            if (targetIndex < 0 || History[targetIndex].IsCommitted)
            {
                updated = this;
                return false;
            }

            for (int i = 0; i < History.Count; i++)
            {
                if (i == targetIndex || !History[i].IsCommitted || !(History[i].EventKey is MigrationEventKey otherKey)) continue;
                if (otherKey.ConflictsWith(resolvedKey))
                {
                    updated = this;
                    return false;
                }
            }

            var nextHistory = new List<MigratedHistoryEntryV2>(History);
            MigratedHistoryEntryV2 existing = nextHistory[targetIndex];
            nextHistory[targetIndex] = new MigratedHistoryEntryV2(
                existing.EntryId,
                MigrationRecordStatus.CommittedLegacy,
                resolvedKey,
                farmId,
                runId,
                pigId,
                outcomeKind,
                existing.RunOrdinal,
                existing.BreedId,
                existing.ScoreTag,
                unresolvedReason: null);

            var nextBlockers = new List<UnresolvedOutcomeBlocker>();
            for (int i = 0; i < UnresolvedBlockers.Count; i++)
            {
                if (!string.Equals(UnresolvedBlockers[i].SourceEntryId, entryId, StringComparison.Ordinal))
                {
                    nextBlockers.Add(UnresolvedBlockers[i]);
                }
            }

            MigratedActiveRunV2? nextActiveRun = ActiveRun;
            if (ActiveRun != null)
            {
                bool stillBlocked = LineageMigrationV2.ShouldBlockActiveRun(
                    ActiveRun.HasUnreconciledHistory,
                    ActiveRun.FarmId,
                    ActiveRun.RunId,
                    ActiveRun.RunOrdinal,
                    nextBlockers);
                nextActiveRun = new MigratedActiveRunV2(
                    ActiveRun.SlotId,
                    ActiveRun.FarmId,
                    ActiveRun.RunId,
                    ActiveRun.RunOrdinal,
                    ActiveRun.RunSeed,
                    ActiveRun.LayoutDescriptor,
                    ActiveRun.Pigs,
                    ActiveRun.PrimaryPigId,
                    ActiveRun.CurrentRunObservations,
                    ActiveRun.ActiveCountermeasuresSnapshot,
                    ActiveRun.HasUnreconciledHistory,
                    stillBlocked);
            }

            updated = new MigratedProfileV2(
                FarmId,
                ActiveRunSlotId,
                InitialScoreBalance,
                Discoveries,
                nextHistory,
                nextBlockers,
                FarmMemory,
                nextActiveRun,
                Lineage,
                BreedUpgrades);
            return true;
        }
    }

    /// <summary>
    /// SaveMigrationPipeline step for HostMetaSave v1 -> v2 using DataContractJsonSerializer payloads.
    /// </summary>
    public sealed class LineageProfileMigrationStepV1ToV2 : ISaveMigrationStep
    {
        public SaveKind Kind => SaveKind.HostMetaSave;
        public int FromVersion => LineageMigrationV2.SourceSchemaVersion;
        public int ToVersion => LineageMigrationV2.TargetSchemaVersion;

        public SaveOperationResult<string> MigratePayload(
            string payload,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            IList<MigrationLogEntry> logs)
        {
            SaveOperationResult<LegacyProfileV1> parsed = LineageMigrationV2.DeserializeV1(payload);
            if (!parsed.IsSuccess)
            {
                return SaveOperationResult<string>.Failure(parsed.ErrorCode, parsed.ErrorMessage);
            }

            SaveOperationResult<MigratedProfileV2> migrated = LineageMigrationV2.Migrate(
                parsed.Value,
                catalog,
                fromContentVersion,
                toContentVersion);

            if (logs != null)
            {
                for (int i = 0; i < migrated.Logs.Count; i++)
                {
                    logs.Add(migrated.Logs[i]);
                }
            }

            if (!migrated.IsSuccess)
            {
                return SaveOperationResult<string>.Failure(migrated.ErrorCode, migrated.ErrorMessage);
            }

            return SaveOperationResult<string>.Success(LineageMigrationV2.SerializeV2(migrated.Value));
        }
    }

    /// <summary>
    /// Pure deterministic v1 -> v2 profile migration per design/m4-event-id-commit.md and ADR-006.
    /// </summary>
    public static class LineageMigrationV2
    {
        public const int SourceSchemaVersion = 1;
        public const int TargetSchemaVersion = 2;

        public static SaveMigrationPipeline CreatePipeline(string targetContentVersion)
        {
            var pipeline = new SaveMigrationPipeline(targetContentVersion);
            pipeline.SetTargetSchemaVersion(SaveKind.HostMetaSave, TargetSchemaVersion);
            pipeline.RegisterStep(new LineageProfileMigrationStepV1ToV2());
            return pipeline;
        }

        public static SaveOperationResult<MigratedProfileV2> Migrate(
            LegacyProfileV1 source,
            ContentAliasCatalog? catalog = null,
            string fromContentVersion = "c1",
            string toContentVersion = "c1")
        {
            if (source == null)
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(
                    SaveErrorCode.EmptyOrNullPayload,
                    "Legacy profile v1 is null.");
            }

            if (source.SchemaVersion != SourceSchemaVersion)
            {
                SaveErrorCode code = source.SchemaVersion > TargetSchemaVersion
                    ? SaveErrorCode.UnsupportedFutureSchemaVersion
                    : SaveErrorCode.InvalidVersion;
                return SaveOperationResult<MigratedProfileV2>.Failure(
                    code,
                    "Expected legacy profile schemaVersion 1, got " + source.SchemaVersion + ".");
            }

            if (source.AggregatedScoreBalance < 0)
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(
                    SaveErrorCode.InvariantViolation,
                    "AggregatedScoreBalance must be non-negative.");
            }

            LineageGraph lineage = source.Lineage ?? new LineageGraph(Array.Empty<LineageNode>(), Array.Empty<LineageEdge>());
            SaveOperationResult<bool> lineageCheck = lineage.ValidateInvariants();
            if (!lineageCheck.IsSuccess)
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(lineageCheck.ErrorCode, lineageCheck.ErrorMessage);
            }

            var logs = new List<MigrationLogEntry>();

            SaveOperationResult<FarmMemoryState> farmMemoryResult = MigrateFarmMemory(
                source.FarmMemory,
                catalog,
                fromContentVersion,
                toContentVersion,
                logs);
            if (!farmMemoryResult.IsSuccess)
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(farmMemoryResult.ErrorCode, farmMemoryResult.ErrorMessage, logs);
            }

            string farmId = ResolveStableFarmId(source);
            IReadOnlyList<DiscoveryKey> discoveries = MigrateDiscoveries(
                source.Discoveries,
                catalog,
                fromContentVersion,
                toContentVersion,
                logs);
            IReadOnlyDictionary<string, int> breedUpgrades = MigrateBreedUpgrades(
                source.BreedUpgrades,
                catalog,
                fromContentVersion,
                toContentVersion,
                logs);

            MigrateHistory(
                source.History,
                catalog,
                fromContentVersion,
                toContentVersion,
                logs,
                out IReadOnlyList<MigratedHistoryEntryV2> migratedHistory,
                out IReadOnlyList<UnresolvedOutcomeBlocker> blockers);

            MigratedActiveRunV2? activeRun = MigrateActiveRun(
                source.ActiveRun,
                farmId,
                farmMemoryResult.Value.LastCompletedRunOrdinal,
                blockers,
                catalog,
                fromContentVersion,
                toContentVersion,
                logs);

            var migrated = new MigratedProfileV2(
                farmId,
                source.ActiveRunSlotId,
                source.AggregatedScoreBalance,
                discoveries,
                migratedHistory,
                blockers,
                farmMemoryResult.Value,
                activeRun,
                lineage,
                breedUpgrades);

            return SaveOperationResult<MigratedProfileV2>.Success(migrated, logs);
        }

        /// <summary>
        /// Idempotent re-migration of an already migrated v2 profile. Reuses recorded IDs and preserves balance.
        /// </summary>
        public static SaveOperationResult<MigratedProfileV2> Migrate(
            MigratedProfileV2 source,
            ContentAliasCatalog? catalog = null,
            string fromContentVersion = "c2",
            string toContentVersion = "c2")
        {
            if (source == null)
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(
                    SaveErrorCode.EmptyOrNullPayload,
                    "Migrated profile v2 is null.");
            }

            SaveOperationResult<bool> lineageCheck = source.Lineage.ValidateInvariants();
            if (!lineageCheck.IsSuccess)
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(lineageCheck.ErrorCode, lineageCheck.ErrorMessage);
            }

            var logs = new List<MigrationLogEntry>();
            SaveOperationResult<FarmMemoryState> farmMemoryResult = MigrateFarmMemory(
                new LegacyFarmMemoryV1(
                    source.FarmMemory.LastCompletedRunOrdinal,
                    source.FarmMemory.Observations,
                    source.FarmMemory.Countermeasures,
                    source.FarmMemory.LastApplied),
                catalog,
                fromContentVersion,
                toContentVersion,
                logs);
            if (!farmMemoryResult.IsSuccess)
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(farmMemoryResult.ErrorCode, farmMemoryResult.ErrorMessage, logs);
            }

            IReadOnlyList<DiscoveryKey> discoveries = MigrateDiscoveries(
                source.Discoveries,
                catalog,
                fromContentVersion,
                toContentVersion,
                logs);
            IReadOnlyDictionary<string, int> breedUpgrades = MigrateBreedUpgrades(
                source.BreedUpgrades,
                catalog,
                fromContentVersion,
                toContentVersion,
                logs);

            MigratedActiveRunV2? activeRun = source.ActiveRun == null
                ? null
                : new MigratedActiveRunV2(
                    source.ActiveRun.SlotId,
                    source.ActiveRun.FarmId,
                    source.ActiveRun.RunId,
                    source.ActiveRun.RunOrdinal,
                    source.ActiveRun.RunSeed,
                    source.ActiveRun.LayoutDescriptor,
                    new List<MigratedActivePigV2>(source.ActiveRun.Pigs),
                    source.ActiveRun.PrimaryPigId,
                    new List<EscapeObservation>(source.ActiveRun.CurrentRunObservations),
                    new List<CountermeasureWindow>(source.ActiveRun.ActiveCountermeasuresSnapshot),
                    source.ActiveRun.HasUnreconciledHistory,
                    source.ActiveRun.BlocksAmbiguousRetry);

            var rerun = new MigratedProfileV2(
                source.FarmId,
                source.ActiveRunSlotId,
                source.InitialScoreBalance,
                discoveries,
                new List<MigratedHistoryEntryV2>(source.History),
                new List<UnresolvedOutcomeBlocker>(source.UnresolvedBlockers),
                farmMemoryResult.Value,
                activeRun,
                source.Lineage,
                breedUpgrades);

            return SaveOperationResult<MigratedProfileV2>.Success(rerun, logs);
        }

        internal static bool ShouldBlockActiveRun(
            bool hasUnreconciledHistory,
            string farmId,
            string runId,
            int runOrdinal,
            IReadOnlyList<UnresolvedOutcomeBlocker> blockers)
        {
            if (hasUnreconciledHistory) return true;

            for (int i = 0; i < blockers.Count; i++)
            {
                if (blockers[i].PotentiallyMatches(farmId, runId, pigId: null, outcomeKind: null, runOrdinal: runOrdinal))
                {
                    return true;
                }
            }

            return false;
        }

        private static SaveOperationResult<FarmMemoryState> MigrateFarmMemory(
            LegacyFarmMemoryV1? legacy,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            ICollection<MigrationLogEntry> logs)
        {
            if (legacy == null)
            {
                return SaveOperationResult<FarmMemoryState>.Success(FarmMemoryState.CreateDefault());
            }

            if (legacy.LastCompletedRunOrdinal.HasValue && legacy.LastCompletedRunOrdinal.Value < 0)
            {
                return SaveOperationResult<FarmMemoryState>.Failure(
                    SaveErrorCode.InvariantViolation,
                    "FarmMemory LastCompletedRunOrdinal must be >= 0.");
            }

            int lastCompletedOrdinal = legacy.LastCompletedRunOrdinal ?? 0;

            var observations = new List<EscapeObservation>();
            foreach (EscapeObservation obs in legacy.Observations)
            {
                if (obs == null) continue;
                if (TryResolveOptionalId("farmMemory.observations.escapeTag", obs.EscapeTag, catalog, fromContentVersion, toContentVersion, logs, out string resolvedTag))
                {
                    observations.Add(new EscapeObservation(resolvedTag, obs.ObservedRunOrdinal));
                }
            }

            var countermeasures = new List<CountermeasureWindow>();
            foreach (CountermeasureWindow cm in legacy.Countermeasures)
            {
                if (cm == null) continue;
                if (TryResolveOptionalId("farmMemory.countermeasures.id", cm.Id, catalog, fromContentVersion, toContentVersion, logs, out string resolvedId))
                {
                    countermeasures.Add(new CountermeasureWindow(resolvedId, cm.ActiveFromRunOrdinal, cm.ExpiresBeforeRunOrdinal));
                }
            }

            var lastApplied = new List<AppliedCountermeasure>();
            foreach (AppliedCountermeasure applied in legacy.LastApplied)
            {
                if (applied == null) continue;
                if (TryResolveOptionalId("farmMemory.lastApplied.id", applied.Id, catalog, fromContentVersion, toContentVersion, logs, out string resolvedId))
                {
                    lastApplied.Add(new AppliedCountermeasure(resolvedId, applied.RunOrdinal));
                }
            }

            return SaveOperationResult<FarmMemoryState>.Success(
                new FarmMemoryState(lastCompletedOrdinal, observations, countermeasures, lastApplied));
        }

        private static IReadOnlyList<DiscoveryKey> MigrateDiscoveries(
            IReadOnlyList<DiscoveryKey> sourceDiscoveries,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            ICollection<MigrationLogEntry> logs)
        {
            var seen = new HashSet<DiscoveryKey>();
            var result = new List<DiscoveryKey>();

            for (int i = 0; i < sourceDiscoveries.Count; i++)
            {
                DiscoveryKey d = sourceDiscoveries[i];
                if (!TryResolveOptionalId("discoveries.breedId", d.BreedId, catalog, fromContentVersion, toContentVersion, logs, out string resolvedBreed))
                {
                    continue;
                }

                string targetField = d.Kind == DiscoveryKind.Route ? "discoveries.routeId" : "discoveries.endingId";
                if (!TryResolveOptionalId(targetField, d.TargetId, catalog, fromContentVersion, toContentVersion, logs, out string resolvedTarget))
                {
                    continue;
                }

                var key = new DiscoveryKey(d.Kind, resolvedBreed, resolvedTarget);
                if (seen.Add(key))
                {
                    result.Add(key);
                }
            }

            result.Sort((a, b) =>
            {
                int cmp = string.CompareOrdinal(a.BreedId, b.BreedId);
                if (cmp != 0) return cmp;
                cmp = ((int)a.Kind).CompareTo((int)b.Kind);
                return cmp != 0 ? cmp : string.CompareOrdinal(a.TargetId, b.TargetId);
            });

            return result;
        }

        private static IReadOnlyDictionary<string, int> MigrateBreedUpgrades(
            IReadOnlyDictionary<string, int> sourceUpgrades,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            ICollection<MigrationLogEntry> logs)
        {
            var result = new Dictionary<string, int>(StringComparer.Ordinal);
            var keys = new List<string>(sourceUpgrades.Keys);
            keys.Sort(StringComparer.Ordinal);
            for (int i = 0; i < keys.Count; i++)
            {
                string breedKey = keys[i];
                int upgradeValue = sourceUpgrades[breedKey];
                if (!TryResolveOptionalId("breedUpgrades.breedId", breedKey, catalog, fromContentVersion, toContentVersion, logs, out string resolvedBreed))
                {
                    continue;
                }

                if (!result.TryGetValue(resolvedBreed, out int existing) || upgradeValue > existing)
                {
                    result[resolvedBreed] = upgradeValue;
                }
            }

            return new ReadOnlyDictionary<string, int>(result);
        }

        private static void MigrateHistory(
            IReadOnlyList<LegacyHistoryRecordV1> sourceHistory,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            ICollection<MigrationLogEntry> logs,
            out IReadOnlyList<MigratedHistoryEntryV2> entries,
            out IReadOnlyList<UnresolvedOutcomeBlocker> blockers)
        {
            var candidateKeys = new MigrationEventKey?[sourceHistory.Count];
            var candidateReasons = new string?[sourceHistory.Count];
            var resolvedBreeds = new string?[sourceHistory.Count];
            var subjectOutcomes = new Dictionary<string, HashSet<string>>(StringComparer.Ordinal);
            var keyScores = new Dictionary<MigrationEventKey, HashSet<int>>();

            for (int i = 0; i < sourceHistory.Count; i++)
            {
                LegacyHistoryRecordV1 rec = sourceHistory[i];
                if (rec == null)
                {
                    candidateReasons[i] = "Null legacy history record.";
                    continue;
                }

                if (!string.IsNullOrWhiteSpace(rec.BreedId))
                {
                    if (TryResolveOptionalId("history.breedId", rec.BreedId!, catalog, fromContentVersion, toContentVersion, logs, out string breed))
                    {
                        resolvedBreeds[i] = breed;
                    }
                    else
                    {
                        resolvedBreeds[i] = rec.BreedId;
                    }
                }

                if (rec.AwardStatus != LegacyAwardStatus.ConfirmedAwarded)
                {
                    candidateReasons[i] = "Award fact cannot be proven from legacy record (status=" + rec.AwardStatus + ").";
                    continue;
                }

                if (!MigrationEventKey.TryCreate(
                    MigrationEventKey.CurrentVersion,
                    rec.FarmId,
                    rec.RunId,
                    rec.PigId,
                    rec.OutcomeKind,
                    out MigrationEventKey key))
                {
                    candidateReasons[i] = "Missing one or more stable identity fields (farmId, runId, pigId, outcomeKind).";
                    continue;
                }

                candidateKeys[i] = key;

                string subjectKey = BuildLengthPrefixedKey(key.FarmId, key.RunId, key.PigId);
                if (!subjectOutcomes.TryGetValue(subjectKey, out HashSet<string> outcomes))
                {
                    outcomes = new HashSet<string>(StringComparer.Ordinal);
                    subjectOutcomes[subjectKey] = outcomes;
                }
                outcomes.Add(key.OutcomeKind);

                if (!keyScores.TryGetValue(key, out HashSet<int> scores))
                {
                    scores = new HashSet<int>();
                    keyScores[key] = scores;
                }
                scores.Add(rec.SavedScore);
            }

            var migratedEntries = new List<MigratedHistoryEntryV2>(sourceHistory.Count);
            var unresolvedBlockers = new List<UnresolvedOutcomeBlocker>();

            for (int i = 0; i < sourceHistory.Count; i++)
            {
                LegacyHistoryRecordV1 rec = sourceHistory[i]!;
                string entryId = !string.IsNullOrWhiteSpace(rec?.RecordId)
                    ? rec!.RecordId!
                    : "legacy-hist-" + i.ToString(CultureInfo.InvariantCulture);

                string? resolvedBreed = resolvedBreeds[i];
                LegacyScoreTag tag = rec != null
                    ? LegacyScoreTag.FromLegacyRecord(rec, resolvedBreed)
                    : new LegacyScoreTag(0, true, LegacyTagReplayStatus.MissingReplayData, "Empty legacy history entry.");

                MigrationEventKey? key = candidateKeys[i];
                string? reason = candidateReasons[i];

                if (key.HasValue)
                {
                    string subjectKey = BuildLengthPrefixedKey(key.Value.FarmId, key.Value.RunId, key.Value.PigId);
                    if (subjectOutcomes[subjectKey].Count > 1)
                    {
                        reason = "Conflicting historical outcomes for the same (farmId, runId, pigId).";
                        key = null;
                    }
                    else if (keyScores[key.Value].Count > 1)
                    {
                        reason = "Conflicting saved scores for the same event identity.";
                        key = null;
                    }
                }

                if (key.HasValue)
                {
                    migratedEntries.Add(new MigratedHistoryEntryV2(
                        entryId,
                        MigrationRecordStatus.CommittedLegacy,
                        key.Value,
                        key.Value.FarmId,
                        key.Value.RunId,
                        key.Value.PigId,
                        key.Value.OutcomeKind,
                        rec!.RunOrdinal,
                        resolvedBreed,
                        tag,
                        unresolvedReason: null));
                }
                else
                {
                    string unresolvedReason = reason ?? "Unable to correlate legacy record unambiguously.";
                    migratedEntries.Add(new MigratedHistoryEntryV2(
                        entryId,
                        MigrationRecordStatus.LegacyUnresolved,
                        eventKey: null,
                        rec?.FarmId,
                        rec?.RunId,
                        rec?.PigId,
                        rec?.OutcomeKind,
                        rec?.RunOrdinal,
                        resolvedBreed,
                        tag,
                        unresolvedReason));

                    unresolvedBlockers.Add(new UnresolvedOutcomeBlocker(
                        entryId,
                        rec?.FarmId,
                        rec?.RunId,
                        rec?.PigId,
                        rec?.OutcomeKind,
                        rec?.RunOrdinal,
                        resolvedBreed,
                        unresolvedReason));
                }
            }

            entries = migratedEntries;
            blockers = unresolvedBlockers;
        }

        private static MigratedActiveRunV2? MigrateActiveRun(
            LegacyActiveRunV1? sourceRun,
            string profileFarmId,
            int lastCompletedRunOrdinal,
            IReadOnlyList<UnresolvedOutcomeBlocker> blockers,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            ICollection<MigrationLogEntry> logs)
        {
            if (sourceRun == null) return null;

            string farmId = !string.IsNullOrWhiteSpace(sourceRun.FarmId) ? sourceRun.FarmId! : profileFarmId;
            int assignedOrdinal = sourceRun.RunOrdinal.HasValue && sourceRun.RunOrdinal.Value > 0
                ? sourceRun.RunOrdinal.Value
                : lastCompletedRunOrdinal + 1;

            string slotId = !string.IsNullOrWhiteSpace(sourceRun.SlotId) ? sourceRun.SlotId! : "slot-1";
            string runId = !string.IsNullOrWhiteSpace(sourceRun.RunId)
                ? sourceRun.RunId!
                : DeriveDeterministicId("run-legacy-" + assignedOrdinal.ToString(CultureInfo.InvariantCulture),
                    farmId,
                    assignedOrdinal.ToString(CultureInfo.InvariantCulture),
                    sourceRun.RunSeed.ToString(CultureInfo.InvariantCulture),
                    slotId);

            var pigs = new List<MigratedActivePigV2>();
            if (sourceRun.Pigs.Count == 0)
            {
                string defaultPigId = DeriveDeterministicId("pig-legacy-0", farmId, runId, "0", "0", "");
                pigs.Add(new MigratedActivePigV2(defaultPigId, string.Empty, 1, 0));
            }
            else
            {
                for (int i = 0; i < sourceRun.Pigs.Count; i++)
                {
                    LegacyActivePigV1 pig = sourceRun.Pigs[i];
                    string breedId = string.Empty;
                    if (!string.IsNullOrWhiteSpace(pig.BreedId))
                    {
                        breedId = TryResolveOptionalId("activeRun.pigs.breedId", pig.BreedId!, catalog, fromContentVersion, toContentVersion, logs, out string resolved)
                            ? resolved
                            : pig.BreedId!;
                    }

                    string pigId = !string.IsNullOrWhiteSpace(pig.PigId)
                        ? pig.PigId!
                        : DeriveDeterministicId(
                            "pig-legacy-" + i.ToString(CultureInfo.InvariantCulture),
                            farmId,
                            runId,
                            i.ToString(CultureInfo.InvariantCulture),
                            pig.SiblingIndex.ToString(CultureInfo.InvariantCulture),
                            breedId);

                    pigs.Add(new MigratedActivePigV2(pigId, breedId, pig.Generation > 0 ? pig.Generation : 1, pig.SiblingIndex));
                }
            }

            var observations = new List<EscapeObservation>();
            for (int i = 0; i < sourceRun.CurrentRunObservations.Count; i++)
            {
                EscapeObservation obs = sourceRun.CurrentRunObservations[i];
                if (obs != null && TryResolveOptionalId("activeRun.observations.escapeTag", obs.EscapeTag, catalog, fromContentVersion, toContentVersion, logs, out string resolvedTag))
                {
                    observations.Add(new EscapeObservation(resolvedTag, obs.ObservedRunOrdinal));
                }
            }

            var countermeasures = new List<CountermeasureWindow>();
            for (int i = 0; i < sourceRun.ActiveCountermeasuresSnapshot.Count; i++)
            {
                CountermeasureWindow cm = sourceRun.ActiveCountermeasuresSnapshot[i];
                if (cm != null && TryResolveOptionalId("activeRun.countermeasures.id", cm.Id, catalog, fromContentVersion, toContentVersion, logs, out string resolvedCm))
                {
                    countermeasures.Add(new CountermeasureWindow(resolvedCm, cm.ActiveFromRunOrdinal, cm.ExpiresBeforeRunOrdinal));
                }
            }

            bool blocked = ShouldBlockActiveRun(
                sourceRun.HasUnreconciledHistory,
                farmId,
                runId,
                assignedOrdinal,
                blockers);

            return new MigratedActiveRunV2(
                slotId,
                farmId,
                runId,
                assignedOrdinal,
                sourceRun.RunSeed,
                sourceRun.LayoutDescriptor ?? string.Empty,
                pigs,
                pigs[0].PigId,
                observations,
                countermeasures,
                sourceRun.HasUnreconciledHistory,
                blocked);
        }

        private static string ResolveStableFarmId(LegacyProfileV1 source)
        {
            if (!string.IsNullOrWhiteSpace(source.FarmId))
            {
                return source.FarmId!;
            }

            if (source.ActiveRun != null && !string.IsNullOrWhiteSpace(source.ActiveRun.FarmId))
            {
                return source.ActiveRun.FarmId!;
            }

            string seedBasis = source.ActiveRun != null
                ? source.ActiveRun.RunSeed.ToString(CultureInfo.InvariantCulture)
                : "0";
            string lineageHash = source.Lineage != null
                ? source.Lineage.ComputeCanonicalHash().ToString("x16", CultureInfo.InvariantCulture)
                : "0";

            return DeriveDeterministicId(
                "farm-legacy",
                source.ActiveRunSlotId,
                source.AggregatedScoreBalance.ToString(CultureInfo.InvariantCulture),
                seedBasis,
                lineageHash);
        }

        private static bool TryResolveOptionalId(
            string field,
            string id,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            ICollection<MigrationLogEntry> logs,
            out string resolvedId)
        {
            if (catalog == null)
            {
                resolvedId = id;
                return !string.IsNullOrEmpty(id);
            }

            return catalog.TryResolveId(
                SaveKind.HostMetaSave,
                field,
                fromContentVersion,
                toContentVersion,
                id,
                logs,
                out resolvedId);
        }

        private static string DeriveDeterministicId(string prefix, params string[] parts)
        {
            string canonical = BuildLengthPrefixedKey(parts);
            ulong hash = StableHash.Mix64(StableHash.Fnv1a64(canonical));
            return prefix + "-" + hash.ToString("x16", CultureInfo.InvariantCulture);
        }

        private static string BuildLengthPrefixedKey(params string[] parts)
        {
            var sb = new StringBuilder();
            for (int i = 0; i < parts.Length; i++)
            {
                string part = parts[i] ?? string.Empty;
                int byteLen = Encoding.UTF8.GetByteCount(part);
                if (i > 0) sb.Append('|');
                sb.Append(byteLen.ToString(CultureInfo.InvariantCulture)).Append(':').Append(part);
            }
            return sb.ToString();
        }

        public static string SerializeV1(LegacyProfileV1 profile)
        {
            if (profile == null) throw new ArgumentNullException(nameof(profile));

            var dto = new ProfileV1Dto
            {
                SchemaVersion = profile.SchemaVersion,
                FarmId = profile.FarmId,
                ActiveRunSlotId = profile.ActiveRunSlotId,
                AggregatedScoreBalance = profile.AggregatedScoreBalance,
                Discoveries = ToDiscoveryDtos(profile.Discoveries),
                History = ToHistoryV1Dtos(profile.History),
                FarmMemory = profile.FarmMemory == null ? null : ToFarmMemoryDto(
                    profile.FarmMemory.LastCompletedRunOrdinal,
                    profile.FarmMemory.Observations,
                    profile.FarmMemory.Countermeasures,
                    profile.FarmMemory.LastApplied),
                ActiveRun = profile.ActiveRun == null ? null : ToActiveRunV1Dto(profile.ActiveRun),
                Lineage = profile.Lineage == null ? null : ToLineageDto(profile.Lineage),
                BreedUpgrades = ToUpgradeDtos(profile.BreedUpgrades)
            };

            return WriteJson(dto);
        }

        public static SaveOperationResult<LegacyProfileV1> DeserializeV1(string json)
        {
            SaveOperationResult<ProfileV1Dto> dtoResult = ReadJson<ProfileV1Dto>(json, "LegacyProfileV1");
            if (!dtoResult.IsSuccess)
            {
                return SaveOperationResult<LegacyProfileV1>.Failure(dtoResult.ErrorCode, dtoResult.ErrorMessage);
            }

            ProfileV1Dto dto = dtoResult.Value;
            if (!TryReadDiscoveries(dto.Discoveries, out List<DiscoveryKey> discoveries, out string? error))
            {
                return SaveOperationResult<LegacyProfileV1>.Failure(SaveErrorCode.InvalidFormat, error!);
            }

            var history = new List<LegacyHistoryRecordV1>();
            if (dto.History != null)
            {
                foreach (HistoryV1Dto item in dto.History)
                {
                    if (item == null) continue;
                    history.Add(new LegacyHistoryRecordV1(
                        item.RecordId,
                        item.FarmId,
                        item.RunId,
                        item.PigId,
                        item.OutcomeKind,
                        item.RunOrdinal,
                        item.BreedId,
                        item.Stage,
                        item.SavedScore,
                        (LegacyAwardStatus)item.AwardStatus,
                        item.HasReplayData,
                        item.FormulaVersion,
                        item.CatalogVersion));
                }
            }

            if (!TryReadFarmMemory(dto.FarmMemory, out LegacyFarmMemoryV1? farmMemory, out error))
            {
                return SaveOperationResult<LegacyProfileV1>.Failure(SaveErrorCode.InvalidFormat, error!);
            }

            if (!TryReadActiveRunV1(dto.ActiveRun, out LegacyActiveRunV1? activeRun, out error))
            {
                return SaveOperationResult<LegacyProfileV1>.Failure(SaveErrorCode.InvalidFormat, error!);
            }

            LineageGraph? lineage = FromLineageDto(dto.Lineage);
            Dictionary<string, int> upgrades = FromUpgradeDtos(dto.BreedUpgrades);

            var profile = new LegacyProfileV1(
                dto.SchemaVersion,
                dto.FarmId,
                dto.ActiveRunSlotId ?? string.Empty,
                dto.AggregatedScoreBalance,
                discoveries,
                history,
                farmMemory,
                activeRun,
                lineage,
                upgrades);

            return SaveOperationResult<LegacyProfileV1>.Success(profile);
        }

        public static string SerializeV2(MigratedProfileV2 profile)
        {
            if (profile == null) throw new ArgumentNullException(nameof(profile));

            var historyDtos = new List<HistoryV2Dto>(profile.History.Count);
            for (int i = 0; i < profile.History.Count; i++)
            {
                MigratedHistoryEntryV2 h = profile.History[i];
                historyDtos.Add(new HistoryV2Dto
                {
                    EntryId = h.EntryId,
                    Status = (int)h.Status,
                    EventKeyVersion = h.EventKey?.Version,
                    FarmId = h.FarmId,
                    RunId = h.RunId,
                    PigId = h.PigId,
                    OutcomeKind = h.OutcomeKind,
                    RunOrdinal = h.RunOrdinal,
                    BreedId = h.BreedId,
                    UnresolvedReason = h.UnresolvedReason,
                    SavedScore = h.ScoreTag.SavedScore,
                    IsLegacy = h.ScoreTag.IsLegacy,
                    ReplayStatus = (int)h.ScoreTag.ReplayStatus,
                    ReplayError = h.ScoreTag.ReplayError,
                    FormulaVersion = h.ScoreTag.FormulaVersion,
                    CatalogVersion = h.ScoreTag.CatalogVersion,
                    Stage = h.ScoreTag.Stage
                });
            }

            var blockerDtos = new List<BlockerDto>(profile.UnresolvedBlockers.Count);
            for (int i = 0; i < profile.UnresolvedBlockers.Count; i++)
            {
                UnresolvedOutcomeBlocker b = profile.UnresolvedBlockers[i];
                blockerDtos.Add(new BlockerDto
                {
                    SourceEntryId = b.SourceEntryId,
                    FarmId = b.FarmId,
                    RunId = b.RunId,
                    PigId = b.PigId,
                    OutcomeKind = b.OutcomeKind,
                    RunOrdinal = b.RunOrdinal,
                    BreedId = b.BreedId,
                    Reason = b.Reason
                });
            }

            ActiveRunV2Dto? activeRunDto = null;
            if (profile.ActiveRun != null)
            {
                var pigDtos = new List<ActivePigDto>(profile.ActiveRun.Pigs.Count);
                for (int i = 0; i < profile.ActiveRun.Pigs.Count; i++)
                {
                    MigratedActivePigV2 p = profile.ActiveRun.Pigs[i];
                    pigDtos.Add(new ActivePigDto
                    {
                        PigId = p.PigId,
                        BreedId = p.BreedId,
                        Generation = p.Generation,
                        SiblingIndex = p.SiblingIndex
                    });
                }

                activeRunDto = new ActiveRunV2Dto
                {
                    SlotId = profile.ActiveRun.SlotId,
                    FarmId = profile.ActiveRun.FarmId,
                    RunId = profile.ActiveRun.RunId,
                    RunOrdinal = profile.ActiveRun.RunOrdinal,
                    RunSeed = profile.ActiveRun.RunSeed,
                    LayoutDescriptor = profile.ActiveRun.LayoutDescriptor,
                    Pigs = pigDtos,
                    PrimaryPigId = profile.ActiveRun.PrimaryPigId,
                    CurrentRunObservations = ToObservationDtos(profile.ActiveRun.CurrentRunObservations),
                    ActiveCountermeasuresSnapshot = ToCountermeasureDtos(profile.ActiveRun.ActiveCountermeasuresSnapshot),
                    HasUnreconciledHistory = profile.ActiveRun.HasUnreconciledHistory,
                    BlocksAmbiguousRetry = profile.ActiveRun.BlocksAmbiguousRetry
                };
            }

            var dto = new ProfileV2Dto
            {
                SchemaVersion = profile.SchemaVersion,
                FarmId = profile.FarmId,
                ActiveRunSlotId = profile.ActiveRunSlotId,
                InitialScoreBalance = profile.InitialScoreBalance,
                Discoveries = ToDiscoveryDtos(profile.Discoveries),
                History = historyDtos,
                UnresolvedBlockers = blockerDtos,
                FarmMemory = ToFarmMemoryDto(
                    profile.FarmMemory.LastCompletedRunOrdinal,
                    profile.FarmMemory.Observations,
                    profile.FarmMemory.Countermeasures,
                    profile.FarmMemory.LastApplied),
                ActiveRun = activeRunDto,
                Lineage = ToLineageDto(profile.Lineage),
                BreedUpgrades = ToUpgradeDtos(profile.BreedUpgrades)
            };

            return WriteJson(dto);
        }

        public static SaveOperationResult<MigratedProfileV2> DeserializeV2(string json)
        {
            SaveOperationResult<ProfileV2Dto> dtoResult = ReadJson<ProfileV2Dto>(json, "MigratedProfileV2");
            if (!dtoResult.IsSuccess)
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(dtoResult.ErrorCode, dtoResult.ErrorMessage);
            }

            ProfileV2Dto dto = dtoResult.Value;
            if (dto.SchemaVersion != TargetSchemaVersion)
            {
                SaveErrorCode code = dto.SchemaVersion > TargetSchemaVersion
                    ? SaveErrorCode.UnsupportedFutureSchemaVersion
                    : SaveErrorCode.InvalidVersion;
                return SaveOperationResult<MigratedProfileV2>.Failure(
                    code,
                    "Expected MigratedProfileV2 schemaVersion 2, got " + dto.SchemaVersion + ".");
            }

            if (string.IsNullOrWhiteSpace(dto.FarmId))
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(
                    SaveErrorCode.InvariantViolation,
                    "MigratedProfileV2 requires non-empty FarmId.");
            }

            if (!TryReadDiscoveries(dto.Discoveries, out List<DiscoveryKey> discoveries, out string? error))
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(SaveErrorCode.InvalidFormat, error!);
            }

            var history = new List<MigratedHistoryEntryV2>();
            if (dto.History != null)
            {
                foreach (HistoryV2Dto h in dto.History)
                {
                    if (h == null) continue;
                    var status = (MigrationRecordStatus)h.Status;
                    MigrationEventKey? eventKey = null;
                    if (status == MigrationRecordStatus.CommittedLegacy)
                    {
                        if (!MigrationEventKey.TryCreate(
                            h.EventKeyVersion ?? MigrationEventKey.CurrentVersion,
                            h.FarmId,
                            h.RunId,
                            h.PigId,
                            h.OutcomeKind,
                            out MigrationEventKey parsedKey))
                        {
                            return SaveOperationResult<MigratedProfileV2>.Failure(
                                SaveErrorCode.InvariantViolation,
                                "CommittedLegacy entry '" + h.EntryId + "' lacks valid MigrationEventKey.");
                        }
                        eventKey = parsedKey;
                    }

                    var tag = new LegacyScoreTag(
                        h.SavedScore,
                        h.IsLegacy,
                        (LegacyTagReplayStatus)h.ReplayStatus,
                        h.ReplayError,
                        h.FormulaVersion,
                        h.CatalogVersion,
                        h.Stage,
                        h.BreedId,
                        h.OutcomeKind);

                    history.Add(new MigratedHistoryEntryV2(
                        h.EntryId ?? string.Empty,
                        status,
                        eventKey,
                        h.FarmId,
                        h.RunId,
                        h.PigId,
                        h.OutcomeKind,
                        h.RunOrdinal,
                        h.BreedId,
                        tag,
                        h.UnresolvedReason));
                }
            }

            var blockers = new List<UnresolvedOutcomeBlocker>();
            if (dto.UnresolvedBlockers != null)
            {
                foreach (BlockerDto b in dto.UnresolvedBlockers)
                {
                    if (b == null) continue;
                    blockers.Add(new UnresolvedOutcomeBlocker(
                        b.SourceEntryId ?? string.Empty,
                        b.FarmId,
                        b.RunId,
                        b.PigId,
                        b.OutcomeKind,
                        b.RunOrdinal,
                        b.BreedId,
                        b.Reason ?? string.Empty));
                }
            }

            if (!TryReadFarmMemory(dto.FarmMemory, out LegacyFarmMemoryV1? fm, out error))
            {
                return SaveOperationResult<MigratedProfileV2>.Failure(SaveErrorCode.InvalidFormat, error!);
            }

            var farmMemory = fm != null
                ? new FarmMemoryState(fm.LastCompletedRunOrdinal ?? 0, fm.Observations, fm.Countermeasures, fm.LastApplied)
                : FarmMemoryState.CreateDefault();

            MigratedActiveRunV2? activeRun = null;
            if (dto.ActiveRun != null)
            {
                if (!TryReadObservations(dto.ActiveRun.CurrentRunObservations, out List<EscapeObservation> obs, out error)
                    || !TryReadCountermeasures(dto.ActiveRun.ActiveCountermeasuresSnapshot, out List<CountermeasureWindow> cms, out error))
                {
                    return SaveOperationResult<MigratedProfileV2>.Failure(SaveErrorCode.InvalidFormat, error!);
                }

                var pigs = new List<MigratedActivePigV2>();
                if (dto.ActiveRun.Pigs != null)
                {
                    foreach (ActivePigDto p in dto.ActiveRun.Pigs)
                    {
                        if (p == null) continue;
                        pigs.Add(new MigratedActivePigV2(
                            p.PigId ?? string.Empty,
                            p.BreedId ?? string.Empty,
                            p.Generation,
                            p.SiblingIndex));
                    }
                }

                activeRun = new MigratedActiveRunV2(
                    dto.ActiveRun.SlotId ?? string.Empty,
                    dto.ActiveRun.FarmId ?? string.Empty,
                    dto.ActiveRun.RunId ?? string.Empty,
                    dto.ActiveRun.RunOrdinal,
                    dto.ActiveRun.RunSeed,
                    dto.ActiveRun.LayoutDescriptor ?? string.Empty,
                    pigs,
                    dto.ActiveRun.PrimaryPigId ?? string.Empty,
                    obs,
                    cms,
                    dto.ActiveRun.HasUnreconciledHistory,
                    dto.ActiveRun.BlocksAmbiguousRetry);
            }

            LineageGraph lineage = FromLineageDto(dto.Lineage)
                ?? new LineageGraph(Array.Empty<LineageNode>(), Array.Empty<LineageEdge>());
            IReadOnlyDictionary<string, int> upgrades = new ReadOnlyDictionary<string, int>(FromUpgradeDtos(dto.BreedUpgrades));

            return SaveOperationResult<MigratedProfileV2>.Success(new MigratedProfileV2(
                dto.FarmId!,
                dto.ActiveRunSlotId ?? string.Empty,
                dto.InitialScoreBalance,
                discoveries,
                history,
                blockers,
                farmMemory,
                activeRun,
                lineage,
                upgrades));
        }

        private static string WriteJson<T>(T dto)
        {
            using var stream = new MemoryStream();
            new DataContractJsonSerializer(typeof(T)).WriteObject(stream, dto);
            return Encoding.UTF8.GetString(stream.ToArray());
        }

        private static SaveOperationResult<T> ReadJson<T>(string json, string typeName) where T : class
        {
            if (string.IsNullOrWhiteSpace(json) || !HasSingleJsonObject(json))
            {
                return SaveOperationResult<T>.Failure(SaveErrorCode.InvalidFormat, typeName + " payload must be a single JSON object.");
            }

            try
            {
                using var stream = new MemoryStream(Encoding.UTF8.GetBytes(json));
                var dto = (T?)new DataContractJsonSerializer(typeof(T)).ReadObject(stream);
                if (dto == null)
                {
                    return SaveOperationResult<T>.Failure(SaveErrorCode.InvalidFormat, "Failed to deserialize " + typeName + ".");
                }
                return SaveOperationResult<T>.Success(dto);
            }
            catch (Exception error) when (error is SerializationException || error is XmlException || error is DecoderFallbackException)
            {
                return SaveOperationResult<T>.Failure(SaveErrorCode.InvalidFormat, "Invalid " + typeName + " JSON: " + error.Message);
            }
        }

        private static bool HasSingleJsonObject(string payload)
        {
            ReadOnlySpan<char> json = payload.AsSpan().Trim(" \t\r\n".AsSpan());
            if (json.IsEmpty || json[0] != '{') return false;

            int depth = 1;
            bool inString = false;
            for (int i = 1; i < json.Length; i++)
            {
                char token = json[i];
                if (inString && token == '\\') i++;
                else if (token == '"') inString = !inString;
                else if (!inString && token == '{') depth++;
                else if (!inString && token == '}' && --depth == 0) return i == json.Length - 1;
            }
            return false;
        }

        private static List<DiscoveryDto> ToDiscoveryDtos(IReadOnlyList<DiscoveryKey> discoveries)
        {
            var list = new List<DiscoveryDto>(discoveries.Count);
            for (int i = 0; i < discoveries.Count; i++)
            {
                list.Add(new DiscoveryDto
                {
                    Kind = (int)discoveries[i].Kind,
                    BreedId = discoveries[i].BreedId,
                    TargetId = discoveries[i].TargetId
                });
            }
            return list;
        }

        private static List<HistoryV1Dto> ToHistoryV1Dtos(IReadOnlyList<LegacyHistoryRecordV1> history)
        {
            var list = new List<HistoryV1Dto>(history.Count);
            for (int i = 0; i < history.Count; i++)
            {
                LegacyHistoryRecordV1 h = history[i];
                list.Add(new HistoryV1Dto
                {
                    RecordId = h.RecordId,
                    FarmId = h.FarmId,
                    RunId = h.RunId,
                    PigId = h.PigId,
                    OutcomeKind = h.OutcomeKind,
                    RunOrdinal = h.RunOrdinal,
                    BreedId = h.BreedId,
                    Stage = h.Stage,
                    SavedScore = h.SavedScore,
                    AwardStatus = (int)h.AwardStatus,
                    HasReplayData = h.HasReplayData,
                    FormulaVersion = h.FormulaVersion,
                    CatalogVersion = h.CatalogVersion
                });
            }
            return list;
        }

        private static FarmMemoryDto ToFarmMemoryDto(
            int? lastCompletedRunOrdinal,
            IReadOnlyList<EscapeObservation> observations,
            IReadOnlyList<CountermeasureWindow> countermeasures,
            IReadOnlyList<AppliedCountermeasure> lastApplied)
        {
            var appliedDtos = new List<AppliedDto>(lastApplied.Count);
            for (int i = 0; i < lastApplied.Count; i++)
            {
                appliedDtos.Add(new AppliedDto { Id = lastApplied[i].Id, RunOrdinal = lastApplied[i].RunOrdinal });
            }

            return new FarmMemoryDto
            {
                LastCompletedRunOrdinal = lastCompletedRunOrdinal,
                Observations = ToObservationDtos(observations),
                Countermeasures = ToCountermeasureDtos(countermeasures),
                LastApplied = appliedDtos
            };
        }

        private static List<ObservationDto> ToObservationDtos(IReadOnlyList<EscapeObservation> items)
        {
            var list = new List<ObservationDto>(items.Count);
            for (int i = 0; i < items.Count; i++)
            {
                list.Add(new ObservationDto { EscapeTag = items[i].EscapeTag, ObservedRunOrdinal = items[i].ObservedRunOrdinal });
            }
            return list;
        }

        private static List<CountermeasureDto> ToCountermeasureDtos(IReadOnlyList<CountermeasureWindow> items)
        {
            var list = new List<CountermeasureDto>(items.Count);
            for (int i = 0; i < items.Count; i++)
            {
                list.Add(new CountermeasureDto
                {
                    Id = items[i].Id,
                    ActiveFromRunOrdinal = items[i].ActiveFromRunOrdinal,
                    ExpiresBeforeRunOrdinal = items[i].ExpiresBeforeRunOrdinal
                });
            }
            return list;
        }

        private static ActiveRunV1Dto ToActiveRunV1Dto(LegacyActiveRunV1 activeRun)
        {
            var pigDtos = new List<ActivePigDto>(activeRun.Pigs.Count);
            for (int i = 0; i < activeRun.Pigs.Count; i++)
            {
                pigDtos.Add(new ActivePigDto
                {
                    PigId = activeRun.Pigs[i].PigId,
                    BreedId = activeRun.Pigs[i].BreedId,
                    Generation = activeRun.Pigs[i].Generation,
                    SiblingIndex = activeRun.Pigs[i].SiblingIndex
                });
            }

            return new ActiveRunV1Dto
            {
                SlotId = activeRun.SlotId,
                FarmId = activeRun.FarmId,
                RunId = activeRun.RunId,
                RunOrdinal = activeRun.RunOrdinal,
                RunSeed = activeRun.RunSeed,
                LayoutDescriptor = activeRun.LayoutDescriptor,
                Pigs = pigDtos,
                CurrentRunObservations = ToObservationDtos(activeRun.CurrentRunObservations),
                ActiveCountermeasuresSnapshot = ToCountermeasureDtos(activeRun.ActiveCountermeasuresSnapshot),
                HasUnreconciledHistory = activeRun.HasUnreconciledHistory
            };
        }

        private static LineageDto ToLineageDto(LineageGraph graph)
        {
            var nodes = new List<LineageNodeDto>(graph.Nodes.Count);
            for (int i = 0; i < graph.Nodes.Count; i++)
            {
                LineageNode n = graph.Nodes[i];
                nodes.Add(new LineageNodeDto
                {
                    Id = n.Id,
                    Generation = n.Generation,
                    BreedId = n.BreedId,
                    ParentAId = n.ParentAId,
                    ParentBId = n.ParentBId,
                    Speed = n.Stats.Speed,
                    Stamina = n.Stats.Stamina,
                    Stealth = n.Stats.Stealth
                });
            }

            var edges = new List<LineageEdgeDto>(graph.Edges.Count);
            for (int i = 0; i < graph.Edges.Count; i++)
            {
                edges.Add(new LineageEdgeDto { FromId = graph.Edges[i].FromId, ToId = graph.Edges[i].ToId });
            }

            return new LineageDto { Nodes = nodes, Edges = edges };
        }

        private static List<BreedUpgradeDto> ToUpgradeDtos(IReadOnlyDictionary<string, int> upgrades)
        {
            var keys = new List<string>(upgrades.Keys);
            keys.Sort(StringComparer.Ordinal);
            var list = new List<BreedUpgradeDto>(keys.Count);
            for (int i = 0; i < keys.Count; i++)
            {
                list.Add(new BreedUpgradeDto { BreedId = keys[i], Level = upgrades[keys[i]] });
            }
            return list;
        }

        private static bool TryReadDiscoveries(List<DiscoveryDto>? dtos, out List<DiscoveryKey> discoveries, out string? error)
        {
            discoveries = new List<DiscoveryKey>();
            error = null;
            if (dtos == null) return true;

            foreach (DiscoveryDto item in dtos)
            {
                if (item == null) continue;
                if (!Enum.IsDefined(typeof(DiscoveryKind), item.Kind)
                    || string.IsNullOrWhiteSpace(item.BreedId)
                    || string.IsNullOrWhiteSpace(item.TargetId))
                {
                    error = "Invalid discovery entry in payload.";
                    return false;
                }

                discoveries.Add(new DiscoveryKey((DiscoveryKind)item.Kind, item.BreedId!, item.TargetId!));
            }
            return true;
        }

        private static bool TryReadFarmMemory(FarmMemoryDto? dto, out LegacyFarmMemoryV1? farmMemory, out string? error)
        {
            farmMemory = null;
            error = null;
            if (dto == null) return true;

            if (!TryReadObservations(dto.Observations, out List<EscapeObservation> obs, out error)
                || !TryReadCountermeasures(dto.Countermeasures, out List<CountermeasureWindow> cms, out error))
            {
                return false;
            }

            var applied = new List<AppliedCountermeasure>();
            if (dto.LastApplied != null)
            {
                foreach (AppliedDto a in dto.LastApplied)
                {
                    if (a == null) continue;
                    applied.Add(new AppliedCountermeasure(a.Id ?? string.Empty, a.RunOrdinal));
                }
            }

            farmMemory = new LegacyFarmMemoryV1(dto.LastCompletedRunOrdinal, obs, cms, applied);
            return true;
        }

        private static bool TryReadActiveRunV1(ActiveRunV1Dto? dto, out LegacyActiveRunV1? activeRun, out string? error)
        {
            activeRun = null;
            error = null;
            if (dto == null) return true;

            if (!TryReadObservations(dto.CurrentRunObservations, out List<EscapeObservation> obs, out error)
                || !TryReadCountermeasures(dto.ActiveCountermeasuresSnapshot, out List<CountermeasureWindow> cms, out error))
            {
                return false;
            }

            var pigs = new List<LegacyActivePigV1>();
            if (dto.Pigs != null)
            {
                foreach (ActivePigDto p in dto.Pigs)
                {
                    if (p == null) continue;
                    pigs.Add(new LegacyActivePigV1(p.PigId, p.BreedId, p.Generation, p.SiblingIndex));
                }
            }

            activeRun = new LegacyActiveRunV1(
                dto.SlotId,
                dto.FarmId,
                dto.RunId,
                dto.RunOrdinal,
                dto.RunSeed,
                dto.LayoutDescriptor,
                pigs,
                obs,
                cms,
                dto.HasUnreconciledHistory);
            return true;
        }

        private static bool TryReadObservations(List<ObservationDto>? dtos, out List<EscapeObservation> list, out string? error)
        {
            list = new List<EscapeObservation>();
            error = null;
            if (dtos == null) return true;
            foreach (ObservationDto o in dtos)
            {
                if (o == null) continue;
                list.Add(new EscapeObservation(o.EscapeTag ?? string.Empty, o.ObservedRunOrdinal));
            }
            return true;
        }

        private static bool TryReadCountermeasures(List<CountermeasureDto>? dtos, out List<CountermeasureWindow> list, out string? error)
        {
            list = new List<CountermeasureWindow>();
            error = null;
            if (dtos == null) return true;
            foreach (CountermeasureDto c in dtos)
            {
                if (c == null) continue;
                list.Add(new CountermeasureWindow(c.Id ?? string.Empty, c.ActiveFromRunOrdinal, c.ExpiresBeforeRunOrdinal));
            }
            return true;
        }

        private static LineageGraph? FromLineageDto(LineageDto? dto)
        {
            if (dto == null) return null;

            var nodes = new List<LineageNode>();
            if (dto.Nodes != null)
            {
                foreach (LineageNodeDto n in dto.Nodes)
                {
                    if (n == null) continue;
                    nodes.Add(new LineageNode(
                        n.Id ?? string.Empty,
                        n.Generation,
                        n.BreedId ?? string.Empty,
                        n.ParentAId,
                        n.ParentBId,
                        new PigStats(n.Speed, n.Stamina, n.Stealth)));
                }
            }

            var edges = new List<LineageEdge>();
            if (dto.Edges != null)
            {
                foreach (LineageEdgeDto e in dto.Edges)
                {
                    if (e == null) continue;
                    edges.Add(new LineageEdge(e.FromId ?? string.Empty, e.ToId ?? string.Empty));
                }
            }

            return new LineageGraph(nodes, edges);
        }

        private static Dictionary<string, int> FromUpgradeDtos(List<BreedUpgradeDto>? dtos)
        {
            var dict = new Dictionary<string, int>(StringComparer.Ordinal);
            if (dtos == null) return dict;
            foreach (BreedUpgradeDto u in dtos)
            {
                if (u != null && !string.IsNullOrEmpty(u.BreedId))
                {
                    dict[u.BreedId!] = u.Level;
                }
            }
            return dict;
        }

        [DataContract]
        private sealed class ProfileV1Dto
        {
            [DataMember(Name = "schemaVersion", Order = 0)] public int SchemaVersion { get; set; }
            [DataMember(Name = "farmId", Order = 1)] public string? FarmId { get; set; }
            [DataMember(Name = "activeRunSlotId", Order = 2)] public string? ActiveRunSlotId { get; set; }
            [DataMember(Name = "aggregatedScoreBalance", Order = 3)] public int AggregatedScoreBalance { get; set; }
            [DataMember(Name = "discoveries", Order = 4)] public List<DiscoveryDto>? Discoveries { get; set; }
            [DataMember(Name = "history", Order = 5)] public List<HistoryV1Dto>? History { get; set; }
            [DataMember(Name = "farmMemory", Order = 6)] public FarmMemoryDto? FarmMemory { get; set; }
            [DataMember(Name = "activeRun", Order = 7)] public ActiveRunV1Dto? ActiveRun { get; set; }
            [DataMember(Name = "lineage", Order = 8)] public LineageDto? Lineage { get; set; }
            [DataMember(Name = "breedUpgrades", Order = 9)] public List<BreedUpgradeDto>? BreedUpgrades { get; set; }
        }

        [DataContract]
        private sealed class ProfileV2Dto
        {
            [DataMember(Name = "schemaVersion", Order = 0)] public int SchemaVersion { get; set; }
            [DataMember(Name = "farmId", Order = 1)] public string? FarmId { get; set; }
            [DataMember(Name = "activeRunSlotId", Order = 2)] public string? ActiveRunSlotId { get; set; }
            [DataMember(Name = "initialScoreBalance", Order = 3)] public int InitialScoreBalance { get; set; }
            [DataMember(Name = "discoveries", Order = 4)] public List<DiscoveryDto>? Discoveries { get; set; }
            [DataMember(Name = "history", Order = 5)] public List<HistoryV2Dto>? History { get; set; }
            [DataMember(Name = "unresolvedBlockers", Order = 6)] public List<BlockerDto>? UnresolvedBlockers { get; set; }
            [DataMember(Name = "farmMemory", Order = 7)] public FarmMemoryDto? FarmMemory { get; set; }
            [DataMember(Name = "activeRun", Order = 8)] public ActiveRunV2Dto? ActiveRun { get; set; }
            [DataMember(Name = "lineage", Order = 9)] public LineageDto? Lineage { get; set; }
            [DataMember(Name = "breedUpgrades", Order = 10)] public List<BreedUpgradeDto>? BreedUpgrades { get; set; }
        }

        [DataContract]
        private sealed class DiscoveryDto
        {
            [DataMember(Name = "kind", Order = 0)] public int Kind { get; set; }
            [DataMember(Name = "breedId", Order = 1)] public string? BreedId { get; set; }
            [DataMember(Name = "targetId", Order = 2)] public string? TargetId { get; set; }
        }

        [DataContract]
        private sealed class HistoryV1Dto
        {
            [DataMember(Name = "recordId", Order = 0)] public string? RecordId { get; set; }
            [DataMember(Name = "farmId", Order = 1)] public string? FarmId { get; set; }
            [DataMember(Name = "runId", Order = 2)] public string? RunId { get; set; }
            [DataMember(Name = "pigId", Order = 3)] public string? PigId { get; set; }
            [DataMember(Name = "outcomeKind", Order = 4)] public string? OutcomeKind { get; set; }
            [DataMember(Name = "runOrdinal", Order = 5)] public int? RunOrdinal { get; set; }
            [DataMember(Name = "breedId", Order = 6)] public string? BreedId { get; set; }
            [DataMember(Name = "stage", Order = 7)] public int? Stage { get; set; }
            [DataMember(Name = "savedScore", Order = 8)] public int SavedScore { get; set; }
            [DataMember(Name = "awardStatus", Order = 9)] public int AwardStatus { get; set; }
            [DataMember(Name = "hasReplayData", Order = 10)] public bool HasReplayData { get; set; }
            [DataMember(Name = "formulaVersion", Order = 11)] public int? FormulaVersion { get; set; }
            [DataMember(Name = "catalogVersion", Order = 12)] public string? CatalogVersion { get; set; }
        }

        [DataContract]
        private sealed class HistoryV2Dto
        {
            [DataMember(Name = "entryId", Order = 0)] public string? EntryId { get; set; }
            [DataMember(Name = "status", Order = 1)] public int Status { get; set; }
            [DataMember(Name = "eventKeyVersion", Order = 2)] public int? EventKeyVersion { get; set; }
            [DataMember(Name = "farmId", Order = 3)] public string? FarmId { get; set; }
            [DataMember(Name = "runId", Order = 4)] public string? RunId { get; set; }
            [DataMember(Name = "pigId", Order = 5)] public string? PigId { get; set; }
            [DataMember(Name = "outcomeKind", Order = 6)] public string? OutcomeKind { get; set; }
            [DataMember(Name = "runOrdinal", Order = 7)] public int? RunOrdinal { get; set; }
            [DataMember(Name = "breedId", Order = 8)] public string? BreedId { get; set; }
            [DataMember(Name = "unresolvedReason", Order = 9)] public string? UnresolvedReason { get; set; }
            [DataMember(Name = "savedScore", Order = 10)] public int SavedScore { get; set; }
            [DataMember(Name = "isLegacy", Order = 11)] public bool IsLegacy { get; set; }
            [DataMember(Name = "replayStatus", Order = 12)] public int ReplayStatus { get; set; }
            [DataMember(Name = "replayError", Order = 13)] public string? ReplayError { get; set; }
            [DataMember(Name = "formulaVersion", Order = 14)] public int? FormulaVersion { get; set; }
            [DataMember(Name = "catalogVersion", Order = 15)] public string? CatalogVersion { get; set; }
            [DataMember(Name = "stage", Order = 16)] public int? Stage { get; set; }
        }

        [DataContract]
        private sealed class BlockerDto
        {
            [DataMember(Name = "sourceEntryId", Order = 0)] public string? SourceEntryId { get; set; }
            [DataMember(Name = "farmId", Order = 1)] public string? FarmId { get; set; }
            [DataMember(Name = "runId", Order = 2)] public string? RunId { get; set; }
            [DataMember(Name = "pigId", Order = 3)] public string? PigId { get; set; }
            [DataMember(Name = "outcomeKind", Order = 4)] public string? OutcomeKind { get; set; }
            [DataMember(Name = "runOrdinal", Order = 5)] public int? RunOrdinal { get; set; }
            [DataMember(Name = "breedId", Order = 6)] public string? BreedId { get; set; }
            [DataMember(Name = "reason", Order = 7)] public string? Reason { get; set; }
        }

        [DataContract]
        private sealed class FarmMemoryDto
        {
            [DataMember(Name = "lastCompletedRunOrdinal", Order = 0)] public int? LastCompletedRunOrdinal { get; set; }
            [DataMember(Name = "observations", Order = 1)] public List<ObservationDto>? Observations { get; set; }
            [DataMember(Name = "countermeasures", Order = 2)] public List<CountermeasureDto>? Countermeasures { get; set; }
            [DataMember(Name = "lastApplied", Order = 3)] public List<AppliedDto>? LastApplied { get; set; }
        }

        [DataContract]
        private sealed class ObservationDto
        {
            [DataMember(Name = "escapeTag", Order = 0)] public string? EscapeTag { get; set; }
            [DataMember(Name = "observedRunOrdinal", Order = 1)] public int ObservedRunOrdinal { get; set; }
        }

        [DataContract]
        private sealed class CountermeasureDto
        {
            [DataMember(Name = "id", Order = 0)] public string? Id { get; set; }
            [DataMember(Name = "activeFromRunOrdinal", Order = 1)] public int ActiveFromRunOrdinal { get; set; }
            [DataMember(Name = "expiresBeforeRunOrdinal", Order = 2)] public int ExpiresBeforeRunOrdinal { get; set; }
        }

        [DataContract]
        private sealed class AppliedDto
        {
            [DataMember(Name = "id", Order = 0)] public string? Id { get; set; }
            [DataMember(Name = "runOrdinal", Order = 1)] public int RunOrdinal { get; set; }
        }

        [DataContract]
        private sealed class ActivePigDto
        {
            [DataMember(Name = "pigId", Order = 0)] public string? PigId { get; set; }
            [DataMember(Name = "breedId", Order = 1)] public string? BreedId { get; set; }
            [DataMember(Name = "generation", Order = 2)] public int Generation { get; set; }
            [DataMember(Name = "siblingIndex", Order = 3)] public int SiblingIndex { get; set; }
        }

        [DataContract]
        private sealed class ActiveRunV1Dto
        {
            [DataMember(Name = "slotId", Order = 0)] public string? SlotId { get; set; }
            [DataMember(Name = "farmId", Order = 1)] public string? FarmId { get; set; }
            [DataMember(Name = "runId", Order = 2)] public string? RunId { get; set; }
            [DataMember(Name = "runOrdinal", Order = 3)] public int? RunOrdinal { get; set; }
            [DataMember(Name = "runSeed", Order = 4)] public ulong RunSeed { get; set; }
            [DataMember(Name = "layoutDescriptor", Order = 5)] public string? LayoutDescriptor { get; set; }
            [DataMember(Name = "pigs", Order = 6)] public List<ActivePigDto>? Pigs { get; set; }
            [DataMember(Name = "currentRunObservations", Order = 7)] public List<ObservationDto>? CurrentRunObservations { get; set; }
            [DataMember(Name = "activeCountermeasuresSnapshot", Order = 8)] public List<CountermeasureDto>? ActiveCountermeasuresSnapshot { get; set; }
            [DataMember(Name = "hasUnreconciledHistory", Order = 9)] public bool HasUnreconciledHistory { get; set; }
        }

        [DataContract]
        private sealed class ActiveRunV2Dto
        {
            [DataMember(Name = "slotId", Order = 0)] public string? SlotId { get; set; }
            [DataMember(Name = "farmId", Order = 1)] public string? FarmId { get; set; }
            [DataMember(Name = "runId", Order = 2)] public string? RunId { get; set; }
            [DataMember(Name = "runOrdinal", Order = 3)] public int RunOrdinal { get; set; }
            [DataMember(Name = "runSeed", Order = 4)] public ulong RunSeed { get; set; }
            [DataMember(Name = "layoutDescriptor", Order = 5)] public string? LayoutDescriptor { get; set; }
            [DataMember(Name = "pigs", Order = 6)] public List<ActivePigDto>? Pigs { get; set; }
            [DataMember(Name = "primaryPigId", Order = 7)] public string? PrimaryPigId { get; set; }
            [DataMember(Name = "currentRunObservations", Order = 8)] public List<ObservationDto>? CurrentRunObservations { get; set; }
            [DataMember(Name = "activeCountermeasuresSnapshot", Order = 9)] public List<CountermeasureDto>? ActiveCountermeasuresSnapshot { get; set; }
            [DataMember(Name = "hasUnreconciledHistory", Order = 10)] public bool HasUnreconciledHistory { get; set; }
            [DataMember(Name = "blocksAmbiguousRetry", Order = 11)] public bool BlocksAmbiguousRetry { get; set; }
        }

        [DataContract]
        private sealed class LineageDto
        {
            [DataMember(Name = "nodes", Order = 0)] public List<LineageNodeDto>? Nodes { get; set; }
            [DataMember(Name = "edges", Order = 1)] public List<LineageEdgeDto>? Edges { get; set; }
        }

        [DataContract]
        private sealed class LineageNodeDto
        {
            [DataMember(Name = "id", Order = 0)] public string? Id { get; set; }
            [DataMember(Name = "generation", Order = 1)] public int Generation { get; set; }
            [DataMember(Name = "breedId", Order = 2)] public string? BreedId { get; set; }
            [DataMember(Name = "parentAId", Order = 3)] public string? ParentAId { get; set; }
            [DataMember(Name = "parentBId", Order = 4)] public string? ParentBId { get; set; }
            [DataMember(Name = "speed", Order = 5)] public int Speed { get; set; }
            [DataMember(Name = "stamina", Order = 6)] public int Stamina { get; set; }
            [DataMember(Name = "stealth", Order = 7)] public int Stealth { get; set; }
        }

        [DataContract]
        private sealed class LineageEdgeDto
        {
            [DataMember(Name = "fromId", Order = 0)] public string? FromId { get; set; }
            [DataMember(Name = "toId", Order = 1)] public string? ToId { get; set; }
        }

        [DataContract]
        private sealed class BreedUpgradeDto
        {
            [DataMember(Name = "breedId", Order = 0)] public string? BreedId { get; set; }
            [DataMember(Name = "level", Order = 1)] public int Level { get; set; }
        }
    }
}
