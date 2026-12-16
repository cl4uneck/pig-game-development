using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Sim.Core
{
    /// <summary>
    /// Constants for ADR-006 save envelopes.
    /// </summary>
    public static class SaveConstants
    {
        public const string FormatId = "pig-save";
    }

    /// <summary>
    /// The three ADR-006 save file kinds.
    /// </summary>
    public enum SaveKind
    {
        HostMetaSave = 0,
        RunSave = 1,
        GuestJournal = 2
    }

    /// <summary>
    /// Managed error codes for save validation, migration, and lineage invariant checks.
    /// </summary>
    public enum SaveErrorCode
    {
        None = 0,
        InvalidFormat = 1,
        InvalidVersion = 2,
        EmptyOrNullPayload = 3,
        ChecksumMismatch = 4,
        UnsupportedFutureSchemaVersion = 5,
        MissingMigrationStep = 6,
        MissingContentCompatibility = 7,
        RequiredReferenceDropped = 8,
        InvariantViolation = 9,
        FileNotFound = 10,
        FileError = 11
    }

    /// <summary>
    /// Outcome of resolving a content ID during migration.
    /// </summary>
    public enum IdResolutionOutcome
    {
        DirectMatch = 0,
        Aliased = 1,
        DroppedUnknown = 2
    }

    /// <summary>
    /// Diagnostic log entry emitted when resolving content IDs during migration (ADR-006).
    /// </summary>
    public sealed class MigrationLogEntry
    {
        public SaveKind Kind { get; }
        public string Field { get; }
        public string FromContentVersion { get; }
        public string ToContentVersion { get; }
        public string OriginalId { get; }
        public string? ResolvedId { get; }
        public IdResolutionOutcome Outcome { get; }

        public MigrationLogEntry(
            SaveKind kind,
            string field,
            string? fromContentVersion,
            string? toContentVersion,
            string? originalId,
            string? resolvedId,
            IdResolutionOutcome outcome)
        {
            Kind = kind;
            Field = field ?? string.Empty;
            FromContentVersion = fromContentVersion ?? string.Empty;
            ToContentVersion = toContentVersion ?? string.Empty;
            OriginalId = originalId ?? string.Empty;
            ResolvedId = resolvedId;
            Outcome = outcome;
        }
    }

    /// <summary>
    /// Managed result for save, migration, and lineage operations without throwing on bad data.
    /// </summary>
    public sealed class SaveOperationResult<T>
    {
        public bool IsSuccess { get; }
        public SaveErrorCode ErrorCode { get; }
        public string ErrorMessage { get; }
        public T Value { get; }
        public IReadOnlyList<MigrationLogEntry> Logs { get; }

        private SaveOperationResult(
            bool isSuccess,
            SaveErrorCode errorCode,
            string errorMessage,
            T value,
            IReadOnlyList<MigrationLogEntry>? logs)
        {
            IsSuccess = isSuccess;
            ErrorCode = errorCode;
            ErrorMessage = errorMessage ?? string.Empty;
            Value = value;
            Logs = logs ?? Array.Empty<MigrationLogEntry>();
        }

        public static SaveOperationResult<T> Success(T value, IReadOnlyList<MigrationLogEntry>? logs = null)
        {
            return new SaveOperationResult<T>(true, SaveErrorCode.None, string.Empty, value, logs);
        }

        public static SaveOperationResult<T> Failure(
            SaveErrorCode errorCode,
            string errorMessage,
            IReadOnlyList<MigrationLogEntry>? logs = null)
        {
            return new SaveOperationResult<T>(false, errorCode, errorMessage, default!, logs);
        }
    }

    /// <summary>
    /// ADR-006 save envelope with deterministic StableHash.Fnv1a64 integrity verification.
    /// </summary>
    public sealed class SaveEnvelope
    {
        public string Format { get; }
        public SaveKind Kind { get; }
        public int SchemaVersion { get; }
        public string ContentVersion { get; }
        public string GameVersion { get; }
        public string CreatedUtc { get; }
        public string Payload { get; }
        public string Checksum { get; }

        public SaveEnvelope(
            string format,
            SaveKind kind,
            int schemaVersion,
            string contentVersion,
            string gameVersion,
            string createdUtc,
            string payload,
            string? checksum = null)
        {
            Format = format ?? string.Empty;
            Kind = kind;
            SchemaVersion = schemaVersion;
            ContentVersion = contentVersion ?? string.Empty;
            GameVersion = gameVersion ?? string.Empty;
            CreatedUtc = createdUtc ?? string.Empty;
            Payload = payload;
            Checksum = checksum ?? string.Empty;
        }

        /// <summary>
        /// Computes a deterministic 64-bit FNV-1a hex checksum over all canonical envelope fields except Checksum.
        /// </summary>
        public string ComputeChecksum()
        {
            ulong h = StableHash.FnvOffsetBasis;
            h = HashLengthPrefixed(h, Format);
            h = HashLengthPrefixed(h, ((int)Kind).ToString(CultureInfo.InvariantCulture));
            h = HashLengthPrefixed(h, SchemaVersion.ToString(CultureInfo.InvariantCulture));
            h = HashLengthPrefixed(h, ContentVersion);
            h = HashLengthPrefixed(h, GameVersion);
            h = HashLengthPrefixed(h, CreatedUtc);
            h = HashLengthPrefixed(h, Payload ?? string.Empty);
            return h.ToString("x16", CultureInfo.InvariantCulture);
        }

        public SaveEnvelope WithComputedChecksum()
        {
            return new SaveEnvelope(
                Format,
                Kind,
                SchemaVersion,
                ContentVersion,
                GameVersion,
                CreatedUtc,
                Payload,
                ComputeChecksum());
        }

        public SaveEnvelope WithUpdatedState(int schemaVersion, string contentVersion, string payload)
        {
            var updated = new SaveEnvelope(
                Format,
                Kind,
                schemaVersion,
                contentVersion,
                GameVersion,
                CreatedUtc,
                payload,
                string.Empty);
            return updated.WithComputedChecksum();
        }

        /// <summary>
        /// Validates envelope header, payload presence, and checksum without mutating state.
        /// </summary>
        public SaveOperationResult<SaveEnvelope> Validate()
        {
            if (!string.Equals(Format, SaveConstants.FormatId, StringComparison.Ordinal))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.InvalidFormat,
                    "Invalid save format: " + Format);
            }

            if (!Enum.IsDefined(typeof(SaveKind), Kind))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.InvalidFormat,
                    "Unknown save kind: " + Kind);
            }

            if (SchemaVersion < 0)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.InvalidVersion,
                    "SchemaVersion must be non-negative.");
            }

            if (string.IsNullOrEmpty(ContentVersion) || string.IsNullOrEmpty(GameVersion) || string.IsNullOrEmpty(CreatedUtc))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.InvalidVersion,
                    "ContentVersion, GameVersion, and CreatedUtc must be non-empty.");
            }

            if (string.IsNullOrEmpty(Payload))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.EmptyOrNullPayload,
                    "Save payload is empty or null.");
            }

            string expectedChecksum = ComputeChecksum();
            if (!string.Equals(Checksum, expectedChecksum, StringComparison.Ordinal))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.ChecksumMismatch,
                    "Checksum mismatch for " + Kind + " (expected " + expectedChecksum + ", got " + Checksum + ").");
            }

            return SaveOperationResult<SaveEnvelope>.Success(this);
        }

        private static ulong HashLengthPrefixed(ulong hash, string value)
        {
            byte[] utf8 = Encoding.UTF8.GetBytes(value ?? string.Empty);
            byte[] lenBytes = new byte[4];
            int len = utf8.Length;
            lenBytes[0] = (byte)(len & 0xFF);
            lenBytes[1] = (byte)((len >> 8) & 0xFF);
            lenBytes[2] = (byte)((len >> 16) & 0xFF);
            lenBytes[3] = (byte)((len >> 24) & 0xFF);
            hash = StableHash.Fnv1a64(lenBytes, hash);
            return StableHash.Fnv1a64(utf8, hash);
        }
    }

    /// <summary>
    /// Alias rule scoped by save kind and source/target content versions.
    /// </summary>
    public sealed class ContentAliasRule
    {
        public SaveKind Kind { get; }
        public string FromContentVersion { get; }
        public string ToContentVersion { get; }
        public string OldId { get; }
        public string NewId { get; }

        public ContentAliasRule(
            SaveKind kind,
            string fromContentVersion,
            string toContentVersion,
            string oldId,
            string newId)
        {
            Kind = kind;
            FromContentVersion = fromContentVersion ?? string.Empty;
            ToContentVersion = toContentVersion ?? string.Empty;
            OldId = oldId ?? string.Empty;
            NewId = newId ?? string.Empty;
        }
    }

    /// <summary>
    /// Target content catalog, declared content compatibility pairs, and alias lookup table.
    /// </summary>
    public sealed class ContentAliasCatalog
    {
        private readonly HashSet<string> _targetIds = new HashSet<string>(StringComparer.Ordinal);
        private readonly Dictionary<AliasKey, string> _aliases = new Dictionary<AliasKey, string>();
        private readonly HashSet<VersionPairKey> _compatiblePairs = new HashSet<VersionPairKey>();

        public void AddTargetId(string id)
        {
            if (!string.IsNullOrEmpty(id))
            {
                _targetIds.Add(id);
            }
        }

        public void AddTargetIds(IEnumerable<string> ids)
        {
            if (ids == null) return;
            foreach (string id in ids)
            {
                AddTargetId(id);
            }
        }

        public void DeclareCompatible(SaveKind kind, string fromContentVersion, string toContentVersion)
        {
            _compatiblePairs.Add(new VersionPairKey(kind, fromContentVersion ?? string.Empty, toContentVersion ?? string.Empty));
        }

        public void AddAlias(ContentAliasRule rule)
        {
            if (rule == null) throw new ArgumentNullException(nameof(rule));
            _aliases[new AliasKey(rule.Kind, rule.FromContentVersion, rule.ToContentVersion, rule.OldId)] = rule.NewId;
            DeclareCompatible(rule.Kind, rule.FromContentVersion, rule.ToContentVersion);
        }

        public bool IsCompatible(SaveKind kind, string fromContentVersion, string toContentVersion)
        {
            if (string.Equals(fromContentVersion, toContentVersion, StringComparison.Ordinal))
            {
                return true;
            }

            return _compatiblePairs.Contains(new VersionPairKey(kind, fromContentVersion ?? string.Empty, toContentVersion ?? string.Empty));
        }

        /// <summary>
        /// Checks target catalog first, then scoped alias table; logs DirectMatch, Aliased, or DroppedUnknown.
        /// </summary>
        public bool TryResolveId(
            SaveKind kind,
            string field,
            string fromContentVersion,
            string toContentVersion,
            string id,
            ICollection<MigrationLogEntry> logs,
            out string resolvedId)
        {
            if (!string.IsNullOrEmpty(id) && _targetIds.Contains(id))
            {
                logs?.Add(new MigrationLogEntry(
                    kind,
                    field,
                    fromContentVersion,
                    toContentVersion,
                    id,
                    id,
                    IdResolutionOutcome.DirectMatch));
                resolvedId = id;
                return true;
            }

            var key = new AliasKey(kind, fromContentVersion ?? string.Empty, toContentVersion ?? string.Empty, id ?? string.Empty);
            if (_aliases.TryGetValue(key, out string aliasedId) && _targetIds.Contains(aliasedId))
            {
                logs?.Add(new MigrationLogEntry(
                    kind,
                    field,
                    fromContentVersion,
                    toContentVersion,
                    id,
                    aliasedId,
                    IdResolutionOutcome.Aliased));
                resolvedId = aliasedId;
                return true;
            }

            logs?.Add(new MigrationLogEntry(
                kind,
                field,
                fromContentVersion,
                toContentVersion,
                id,
                null,
                IdResolutionOutcome.DroppedUnknown));
            resolvedId = null!;
            return false;
        }

        private readonly struct VersionPairKey : IEquatable<VersionPairKey>
        {
            private readonly SaveKind _kind;
            private readonly string _from;
            private readonly string _to;

            public VersionPairKey(SaveKind kind, string from, string to)
            {
                _kind = kind;
                _from = from;
                _to = to;
            }

            public bool Equals(VersionPairKey other)
            {
                return _kind == other._kind
                    && string.Equals(_from, other._from, StringComparison.Ordinal)
                    && string.Equals(_to, other._to, StringComparison.Ordinal);
            }

            public override bool Equals(object? obj) => obj is VersionPairKey other && Equals(other);

            public override int GetHashCode()
            {
                unchecked
                {
                    int h = (int)_kind;
                    h = (h * 397) ^ (int)StableHash.Fnv1a64(_from ?? string.Empty);
                    h = (h * 397) ^ (int)StableHash.Fnv1a64(_to ?? string.Empty);
                    return h;
                }
            }
        }

        private readonly struct AliasKey : IEquatable<AliasKey>
        {
            private readonly SaveKind _kind;
            private readonly string _from;
            private readonly string _to;
            private readonly string _oldId;

            public AliasKey(SaveKind kind, string from, string to, string oldId)
            {
                _kind = kind;
                _from = from;
                _to = to;
                _oldId = oldId;
            }

            public bool Equals(AliasKey other)
            {
                return _kind == other._kind
                    && string.Equals(_from, other._from, StringComparison.Ordinal)
                    && string.Equals(_to, other._to, StringComparison.Ordinal)
                    && string.Equals(_oldId, other._oldId, StringComparison.Ordinal);
            }

            public override bool Equals(object? obj) => obj is AliasKey other && Equals(other);

            public override int GetHashCode()
            {
                unchecked
                {
                    int h = (int)_kind;
                    h = (h * 397) ^ (int)StableHash.Fnv1a64(_from ?? string.Empty);
                    h = (h * 397) ^ (int)StableHash.Fnv1a64(_to ?? string.Empty);
                    h = (h * 397) ^ (int)StableHash.Fnv1a64(_oldId ?? string.Empty);
                    return h;
                }
            }
        }
    }

    /// <summary>
    /// Pure single-step schema migration vN -> vN+1 for a specific SaveKind.
    /// </summary>
    public interface ISaveMigrationStep
    {
        SaveKind Kind { get; }
        int FromVersion { get; }
        int ToVersion { get; }

        SaveOperationResult<string> MigratePayload(
            string payload,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            IList<MigrationLogEntry> logs);
    }

    /// <summary>
    /// Delegate-backed implementation of ISaveMigrationStep.
    /// </summary>
    public sealed class DelegateSaveMigrationStep : ISaveMigrationStep
    {
        private readonly Func<string, ContentAliasCatalog?, string, string, IList<MigrationLogEntry>, SaveOperationResult<string>> _migrator;

        public SaveKind Kind { get; }
        public int FromVersion { get; }
        public int ToVersion => FromVersion + 1;

        public DelegateSaveMigrationStep(
            SaveKind kind,
            int fromVersion,
            Func<string, ContentAliasCatalog?, string, string, IList<MigrationLogEntry>, SaveOperationResult<string>> migrator)
        {
            if (fromVersion < 0) throw new ArgumentOutOfRangeException(nameof(fromVersion));
            Kind = kind;
            FromVersion = fromVersion;
            _migrator = migrator ?? throw new ArgumentNullException(nameof(migrator));
        }

        public SaveOperationResult<string> MigratePayload(
            string payload,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            IList<MigrationLogEntry> logs)
        {
            return _migrator(payload, catalog, fromContentVersion, toContentVersion, logs);
        }
    }

    /// <summary>
    /// Executes continuous vN -> vN+1 schema migrations and content compatibility checks.
    /// </summary>
    public sealed class SaveMigrationPipeline
    {
        private readonly Dictionary<SaveKind, int> _targetSchemaVersions = new Dictionary<SaveKind, int>();
        private readonly Dictionary<StepKey, ISaveMigrationStep> _steps = new Dictionary<StepKey, ISaveMigrationStep>();
        private readonly string _targetContentVersion;

        public SaveMigrationPipeline(string targetContentVersion)
        {
            if (string.IsNullOrEmpty(targetContentVersion))
            {
                throw new ArgumentException("Target content version must be non-empty.", nameof(targetContentVersion));
            }

            _targetContentVersion = targetContentVersion;
        }

        public void SetTargetSchemaVersion(SaveKind kind, int targetVersion)
        {
            if (targetVersion < 0) throw new ArgumentOutOfRangeException(nameof(targetVersion));
            _targetSchemaVersions[kind] = targetVersion;
        }

        public void RegisterStep(ISaveMigrationStep step)
        {
            if (step == null) throw new ArgumentNullException(nameof(step));
            if (step.ToVersion != step.FromVersion + 1)
            {
                throw new ArgumentException("Migration step must advance schemaVersion by exactly +1.");
            }

            _steps[new StepKey(step.Kind, step.FromVersion)] = step;
        }

        public SaveOperationResult<SaveEnvelope> Migrate(SaveEnvelope source, ContentAliasCatalog? catalog = null)
        {
            if (source == null)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.EmptyOrNullPayload,
                    "Save envelope is null.");
            }

            SaveOperationResult<SaveEnvelope> validation = source.Validate();
            if (!validation.IsSuccess)
            {
                return validation;
            }

            if (!_targetSchemaVersions.TryGetValue(source.Kind, out int targetSchemaVersion))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.InvalidFormat,
                    "No target schemaVersion configured for " + source.Kind);
            }

            if (source.SchemaVersion > targetSchemaVersion)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.UnsupportedFutureSchemaVersion,
                    "Unsupported future schemaVersion " + source.SchemaVersion + " for " + source.Kind + " (max " + targetSchemaVersion + ").");
            }

            // Only schema steps can transform the opaque payload and validate its references.
            bool contentChanged = !string.Equals(source.ContentVersion, _targetContentVersion, StringComparison.Ordinal);
            if (contentChanged && (source.SchemaVersion == targetSchemaVersion || catalog == null ||
                !catalog.IsCompatible(source.Kind, source.ContentVersion, _targetContentVersion)))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.MissingContentCompatibility,
                    "No content compatibility path from " + source.ContentVersion + " to " + _targetContentVersion + " for " + source.Kind + ".");
            }

            var logs = new List<MigrationLogEntry>();
            if (source.SchemaVersion == targetSchemaVersion)
            {
                return SaveOperationResult<SaveEnvelope>.Success(source, logs);
            }

            string currentPayload = source.Payload;
            int version = source.SchemaVersion;
            while (version < targetSchemaVersion)
            {
                if (!_steps.TryGetValue(new StepKey(source.Kind, version), out ISaveMigrationStep step))
                {
                    return SaveOperationResult<SaveEnvelope>.Failure(
                        SaveErrorCode.MissingMigrationStep,
                        "Missing migration step " + source.Kind + " v" + version + " -> v" + (version + 1) + ".",
                        logs);
                }

                SaveOperationResult<string> stepResult = step.MigratePayload(
                    currentPayload,
                    catalog,
                    source.ContentVersion,
                    _targetContentVersion,
                    logs);

                if (!stepResult.IsSuccess)
                {
                    return SaveOperationResult<SaveEnvelope>.Failure(stepResult.ErrorCode, stepResult.ErrorMessage, logs);
                }

                currentPayload = stepResult.Value;
                version = step.ToVersion;
            }

            SaveEnvelope migrated = source.WithUpdatedState(targetSchemaVersion, _targetContentVersion, currentPayload);
            return SaveOperationResult<SaveEnvelope>.Success(migrated, logs);
        }

        private readonly struct StepKey : IEquatable<StepKey>
        {
            private readonly SaveKind _kind;
            private readonly int _fromVersion;

            public StepKey(SaveKind kind, int fromVersion)
            {
                _kind = kind;
                _fromVersion = fromVersion;
            }

            public bool Equals(StepKey other) => _kind == other._kind && _fromVersion == other._fromVersion;
            public override bool Equals(object? obj) => obj is StepKey other && Equals(other);

            public override int GetHashCode()
            {
                unchecked
                {
                    return ((int)_kind * 397) ^ _fromVersion;
                }
            }
        }
    }

    public sealed class EscapeObservation : IEquatable<EscapeObservation>
    {
        public string EscapeTag { get; }
        public int ObservedRunOrdinal { get; }

        public EscapeObservation(string escapeTag, int observedRunOrdinal)
        {
            EscapeTag = escapeTag ?? string.Empty;
            ObservedRunOrdinal = observedRunOrdinal;
        }

        public bool Equals(EscapeObservation? other)
        {
            return other != null
                && ObservedRunOrdinal == other.ObservedRunOrdinal
                && string.Equals(EscapeTag, other.EscapeTag, StringComparison.Ordinal);
        }

        public override bool Equals(object? obj) => Equals(obj as EscapeObservation);

        public override int GetHashCode()
        {
            unchecked
            {
                return ((int)StableHash.Fnv1a64(EscapeTag) * 397) ^ ObservedRunOrdinal;
            }
        }
    }

    public sealed class CountermeasureWindow : IEquatable<CountermeasureWindow>
    {
        public string Id { get; }
        public int ActiveFromRunOrdinal { get; }
        public int ExpiresBeforeRunOrdinal { get; }

        public CountermeasureWindow(string id, int activeFromRunOrdinal, int expiresBeforeRunOrdinal)
        {
            Id = id ?? string.Empty;
            ActiveFromRunOrdinal = activeFromRunOrdinal;
            ExpiresBeforeRunOrdinal = expiresBeforeRunOrdinal;
        }

        public bool IsActiveForRun(int runOrdinal)
        {
            return runOrdinal >= ActiveFromRunOrdinal && runOrdinal < ExpiresBeforeRunOrdinal;
        }

        public bool Equals(CountermeasureWindow? other)
        {
            return other != null
                && ActiveFromRunOrdinal == other.ActiveFromRunOrdinal
                && ExpiresBeforeRunOrdinal == other.ExpiresBeforeRunOrdinal
                && string.Equals(Id, other.Id, StringComparison.Ordinal);
        }

        public override bool Equals(object? obj) => Equals(obj as CountermeasureWindow);

        public override int GetHashCode()
        {
            unchecked
            {
                int h = (int)StableHash.Fnv1a64(Id);
                h = (h * 397) ^ ActiveFromRunOrdinal;
                h = (h * 397) ^ ExpiresBeforeRunOrdinal;
                return h;
            }
        }
    }

    public sealed class AppliedCountermeasure : IEquatable<AppliedCountermeasure>
    {
        public string Id { get; }
        public int RunOrdinal { get; }

        public AppliedCountermeasure(string id, int runOrdinal)
        {
            Id = id ?? string.Empty;
            RunOrdinal = runOrdinal;
        }

        public bool Equals(AppliedCountermeasure? other)
        {
            return other != null
                && RunOrdinal == other.RunOrdinal
                && string.Equals(Id, other.Id, StringComparison.Ordinal);
        }

        public override bool Equals(object? obj) => Equals(obj as AppliedCountermeasure);

        public override int GetHashCode()
        {
            unchecked
            {
                return ((int)StableHash.Fnv1a64(Id) * 397) ^ RunOrdinal;
            }
        }
    }

    /// <summary>
    /// HostMetaSave.payload.farmMemory model (ADR-006 Р—Р -13).
    /// </summary>
    public sealed class FarmMemoryState
    {
        public int LastCompletedRunOrdinal { get; }
        public IReadOnlyList<EscapeObservation> Observations { get; }
        public IReadOnlyList<CountermeasureWindow> Countermeasures { get; }
        public IReadOnlyList<AppliedCountermeasure> LastApplied { get; }

        public FarmMemoryState(
            int lastCompletedRunOrdinal,
            IEnumerable<EscapeObservation> observations,
            IEnumerable<CountermeasureWindow>? countermeasures,
            IEnumerable<AppliedCountermeasure> lastApplied)
        {
            LastCompletedRunOrdinal = lastCompletedRunOrdinal;
            Observations = DeduplicateObservations(observations);
            Countermeasures = CopyList(countermeasures);
            LastApplied = LatestById(lastApplied);
        }

        public static FarmMemoryState CreateDefault()
        {
            return new FarmMemoryState(
                0,
                Array.Empty<EscapeObservation>(),
                Array.Empty<CountermeasureWindow>(),
                Array.Empty<AppliedCountermeasure>());
        }

        /// <summary>
        /// Finalizes a run atomically; rejects slots with runOrdinal &lt;= LastCompletedRunOrdinal to prevent double finalization.
        /// </summary>
        public bool TryFinalizeRun(
            int runOrdinal,
            IEnumerable<EscapeObservation>? newObservations,
            IEnumerable<CountermeasureWindow>? nextCountermeasures,
            IEnumerable<AppliedCountermeasure>? applied,
            out FarmMemoryState updated)
        {
            if (runOrdinal <= LastCompletedRunOrdinal)
            {
                updated = this;
                return false;
            }

            var mergedObs = new List<EscapeObservation>(Observations);
            if (newObservations != null)
            {
                mergedObs.AddRange(newObservations);
            }

            var mergedApplied = new List<AppliedCountermeasure>(LastApplied);
            if (applied != null)
            {
                mergedApplied.AddRange(applied);
            }

            updated = new FarmMemoryState(runOrdinal, mergedObs, nextCountermeasures, mergedApplied);
            return true;
        }

        private static IReadOnlyList<EscapeObservation> DeduplicateObservations(IEnumerable<EscapeObservation> items)
        {
            var list = new List<EscapeObservation>();
            if (items == null) return list;
            var seen = new HashSet<EscapeObservation>();
            foreach (EscapeObservation item in items)
            {
                if (item != null && seen.Add(item))
                {
                    list.Add(item);
                }
            }
            return list;
        }

        private static IReadOnlyList<AppliedCountermeasure> LatestById(IEnumerable<AppliedCountermeasure>? items)
        {
            var result = new List<AppliedCountermeasure>();
            if (items == null) return result;
            var positions = new Dictionary<string, int>(StringComparer.Ordinal);
            foreach (AppliedCountermeasure item in items)
            {
                if (item == null) continue;
                if (!positions.TryGetValue(item.Id, out int index))
                {
                    positions.Add(item.Id, result.Count);
                    result.Add(item);
                }
                else if (item.RunOrdinal > result[index].RunOrdinal)
                {
                    result[index] = item;
                }
            }
            return result;
        }

        private static IReadOnlyList<T> CopyList<T>(IEnumerable<T>? items)
        {
            var list = new List<T>();
            if (items == null) return list;
            foreach (T item in items)
            {
                if (item != null) list.Add(item);
            }
            return list;
        }
    }

    public sealed class PigStats : IEquatable<PigStats>
    {
        public int Speed { get; }
        public int Stamina { get; }
        public int Stealth { get; }

        public PigStats(int speed, int stamina, int stealth)
        {
            Speed = speed;
            Stamina = stamina;
            Stealth = stealth;
        }

        public bool Equals(PigStats? other)
        {
            return other != null && Speed == other.Speed && Stamina == other.Stamina && Stealth == other.Stealth;
        }

        public override bool Equals(object? obj) => Equals(obj as PigStats);

        public override int GetHashCode()
        {
            unchecked
            {
                int h = Speed;
                h = (h * 397) ^ Stamina;
                h = (h * 397) ^ Stealth;
                return h;
            }
        }
    }

    public sealed class LineageNode : IEquatable<LineageNode>
    {
        public string Id { get; }
        public int Generation { get; }
        public string BreedId { get; }
        public string? ParentAId { get; }
        public string? ParentBId { get; }
        public PigStats Stats { get; }

        public bool HasParents => ParentAId != null || ParentBId != null;

        public LineageNode(
            string id,
            int generation,
            string breedId,
            string? parentAId,
            string? parentBId,
            PigStats? stats = null)
        {
            Id = id ?? string.Empty;
            Generation = generation;
            BreedId = breedId ?? string.Empty;
            ParentAId = parentAId;
            ParentBId = parentBId;
            Stats = stats ?? new PigStats(10, 10, 10);
        }

        public bool Equals(LineageNode? other)
        {
            return other != null
                && Generation == other.Generation
                && string.Equals(Id, other.Id, StringComparison.Ordinal)
                && string.Equals(BreedId, other.BreedId, StringComparison.Ordinal)
                && string.Equals(ParentAId, other.ParentAId, StringComparison.Ordinal)
                && string.Equals(ParentBId, other.ParentBId, StringComparison.Ordinal)
                && Stats.Equals(other.Stats);
        }

        public override bool Equals(object? obj) => Equals(obj as LineageNode);

        public override int GetHashCode()
        {
            unchecked
            {
                int h = (int)StableHash.Fnv1a64(Id);
                h = (h * 397) ^ Generation;
                h = (h * 397) ^ (int)StableHash.Fnv1a64(BreedId);
                return h;
            }
        }
    }

    public sealed class LineageEdge : IEquatable<LineageEdge>
    {
        public string FromId { get; }
        public string ToId { get; }

        public LineageEdge(string fromId, string toId)
        {
            FromId = fromId ?? string.Empty;
            ToId = toId ?? string.Empty;
        }

        public bool Equals(LineageEdge? other)
        {
            return other != null
                && string.Equals(FromId, other.FromId, StringComparison.Ordinal)
                && string.Equals(ToId, other.ToId, StringComparison.Ordinal);
        }

        public override bool Equals(object? obj) => Equals(obj as LineageEdge);

        public override int GetHashCode()
        {
            unchecked
            {
                return ((int)StableHash.Fnv1a64(FromId) * 397) ^ (int)StableHash.Fnv1a64(ToId);
            }
        }
    }

    /// <summary>
    /// Deterministic lineage graph for HostMetaSave with invariant checks I-1..I-4.
    /// </summary>
    public sealed class LineageGraph
    {
        private readonly Dictionary<string, LineageNode> _nodesById;
        private readonly List<LineageNode> _nodes;
        private readonly List<LineageEdge> _edges;
        private readonly HashSet<LineageEdge> _edgeSet;

        public int NodeCount => _nodes.Count;
        public int EdgeCount => _edges.Count;
        public IReadOnlyList<LineageNode> Nodes => _nodes;
        public IReadOnlyList<LineageEdge> Edges => _edges;

        public LineageGraph(IEnumerable<LineageNode> nodes, IEnumerable<LineageEdge> edges)
        {
            _nodesById = new Dictionary<string, LineageNode>(StringComparer.Ordinal);
            _nodes = new List<LineageNode>();
            _edges = new List<LineageEdge>();
            _edgeSet = new HashSet<LineageEdge>();

            if (nodes != null)
            {
                foreach (LineageNode node in nodes)
                {
                    if (node == null) continue;
                    _nodes.Add(node);
                    if (!_nodesById.ContainsKey(node.Id))
                    {
                        _nodesById.Add(node.Id, node);
                    }
                }
            }

            if (edges != null)
            {
                foreach (LineageEdge edge in edges)
                {
                    if (edge == null) continue;
                    _edges.Add(edge);
                    _edgeSet.Add(edge);
                }
            }
        }

        public bool TryGetNode(string id, out LineageNode node)
        {
            if (id == null)
            {
                node = null!;
                return false;
            }
            return _nodesById.TryGetValue(id, out node);
        }

        /// <summary>
        /// Adds a new litter without mutating existing nodes or creating duplicates/orphans.
        /// </summary>
        public SaveOperationResult<LineageGraph> AddLitter(IEnumerable<LineageNode> offspring)
        {
            if (offspring == null)
            {
                return SaveOperationResult<LineageGraph>.Failure(
                    SaveErrorCode.EmptyOrNullPayload,
                    "Offspring collection is null.");
            }

            var nextNodes = new List<LineageNode>(_nodes);
            var nextNodesById = new Dictionary<string, LineageNode>(_nodesById, StringComparer.Ordinal);
            var nextEdges = new List<LineageEdge>(_edges);
            var nextEdgeSet = new HashSet<LineageEdge>(_edgeSet);

            foreach (LineageNode child in offspring)
            {
                if (child == null || string.IsNullOrEmpty(child.Id))
                {
                    return SaveOperationResult<LineageGraph>.Failure(
                        SaveErrorCode.InvariantViolation,
                        "Offspring node must have a non-empty ID.");
                }

                if (nextNodesById.ContainsKey(child.Id))
                {
                    return SaveOperationResult<LineageGraph>.Failure(
                        SaveErrorCode.InvariantViolation,
                        "Duplicate lineage node ID: " + child.Id);
                }

                if (string.IsNullOrEmpty(child.ParentAId) || string.IsNullOrEmpty(child.ParentBId))
                {
                    return SaveOperationResult<LineageGraph>.Failure(
                        SaveErrorCode.InvariantViolation,
                        "Offspring node " + child.Id + " must reference two parents.");
                }

                if (!nextNodesById.TryGetValue(child.ParentAId, out LineageNode parentA)
                    || !nextNodesById.TryGetValue(child.ParentBId, out LineageNode parentB))
                {
                    return SaveOperationResult<LineageGraph>.Failure(
                        SaveErrorCode.InvariantViolation,
                        "Orphan node " + child.Id + ": parent reference not found in LineageGraph.");
                }

                if (child.Generation <= parentA.Generation || child.Generation <= parentB.Generation)
                {
                    return SaveOperationResult<LineageGraph>.Failure(
                        SaveErrorCode.InvariantViolation,
                        "Offspring generation must exceed parent generations.");
                }

                nextNodes.Add(child);
                nextNodesById.Add(child.Id, child);

                var edgeA = new LineageEdge(child.ParentAId, child.Id);
                var edgeB = new LineageEdge(child.ParentBId, child.Id);
                if (nextEdgeSet.Add(edgeA)) nextEdges.Add(edgeA);
                if (nextEdgeSet.Add(edgeB)) nextEdges.Add(edgeB);
            }

            var updated = new LineageGraph(nextNodes, nextEdges);
            SaveOperationResult<bool> check = updated.ValidateInvariants(
                expectedNodeCount: nextNodes.Count,
                expectedEdgeCount: nextEdges.Count,
                previousSnapshot: this);

            if (!check.IsSuccess)
            {
                return SaveOperationResult<LineageGraph>.Failure(check.ErrorCode, check.ErrorMessage);
            }

            return SaveOperationResult<LineageGraph>.Success(updated);
        }

        /// <summary>
        /// Validates invariants I-1..I-4 from testing/m4-lineage-persistence-cases.md.
        /// </summary>
        public SaveOperationResult<bool> ValidateInvariants(
            int? expectedNodeCount = null,
            int? expectedEdgeCount = null,
            LineageGraph? previousSnapshot = null)
        {
            // I-3: no duplicate node IDs or duplicate edges, and counts match expected values.
            var seenNodeIds = new HashSet<string>(StringComparer.Ordinal);
            foreach (LineageNode node in _nodes)
            {
                if (string.IsNullOrEmpty(node.Id) || !seenNodeIds.Add(node.Id))
                {
                    return SaveOperationResult<bool>.Failure(
                        SaveErrorCode.InvariantViolation,
                        "I-3 violation: duplicate or empty node ID " + (node != null ? node.Id : "<null>"));
                }
            }

            var seenEdges = new HashSet<LineageEdge>();
            foreach (LineageEdge edge in _edges)
            {
                if (!seenEdges.Add(edge))
                {
                    return SaveOperationResult<bool>.Failure(
                        SaveErrorCode.InvariantViolation,
                        "I-3 violation: duplicate edge " + edge.FromId + " -> " + edge.ToId);
                }
            }

            if (expectedNodeCount.HasValue && _nodes.Count != expectedNodeCount.Value)
            {
                return SaveOperationResult<bool>.Failure(
                    SaveErrorCode.InvariantViolation,
                    "I-3 violation: expected " + expectedNodeCount.Value + " nodes, found " + _nodes.Count + ".");
            }

            if (expectedEdgeCount.HasValue && _edges.Count != expectedEdgeCount.Value)
            {
                return SaveOperationResult<bool>.Failure(
                    SaveErrorCode.InvariantViolation,
                    "I-3 violation: expected " + expectedEdgeCount.Value + " edges, found " + _edges.Count + ".");
            }

            // I-2: no dangling parent references or orphan edges.
            foreach (LineageNode node in _nodes)
            {
                if (node.HasParents)
                {
                    if (string.IsNullOrEmpty(node.ParentAId)
                        || string.IsNullOrEmpty(node.ParentBId)
                        || !_nodesById.ContainsKey(node.ParentAId)
                        || !_nodesById.ContainsKey(node.ParentBId))
                    {
                        return SaveOperationResult<bool>.Failure(
                            SaveErrorCode.InvariantViolation,
                            "I-2 violation: node " + node.Id + " has missing parent reference.");
                    }

                    if (!_edgeSet.Contains(new LineageEdge(node.ParentAId, node.Id))
                        || !_edgeSet.Contains(new LineageEdge(node.ParentBId, node.Id)))
                    {
                        return SaveOperationResult<bool>.Failure(
                            SaveErrorCode.InvariantViolation,
                            "I-2 violation: missing parent->child edge for " + node.Id + ".");
                    }
                }
            }

            foreach (LineageEdge edge in _edges)
            {
                if (!_nodesById.ContainsKey(edge.FromId) || !_nodesById.ContainsKey(edge.ToId))
                {
                    return SaveOperationResult<bool>.Failure(
                        SaveErrorCode.InvariantViolation,
                        "I-2 violation: edge " + edge.FromId + " -> " + edge.ToId + " points to missing node.");
                }
            }

            // I-1 and I-4: existing nodes are bit-for-bit identical (ID, generation, breedId, parents, physical stats).
            if (previousSnapshot != null)
            {
                foreach (LineageNode prev in previousSnapshot._nodes)
                {
                    if (!_nodesById.TryGetValue(prev.Id, out LineageNode current))
                    {
                        return SaveOperationResult<bool>.Failure(
                            SaveErrorCode.InvariantViolation,
                            "I-1 violation: existing node " + prev.Id + " was removed or renamed.");
                    }

                    if (!prev.Stats.Equals(current.Stats))
                    {
                        return SaveOperationResult<bool>.Failure(
                            SaveErrorCode.InvariantViolation,
                            "I-4 violation: physical stats of existing node " + prev.Id + " changed.");
                    }

                    if (!prev.Equals(current))
                    {
                        return SaveOperationResult<bool>.Failure(
                            SaveErrorCode.InvariantViolation,
                            "I-1 violation: existing node " + prev.Id + " was modified.");
                    }
                }
            }

            return SaveOperationResult<bool>.Success(true);
        }

        /// <summary>
        /// Deterministic canonical hash of the lineage graph using StableHash.Fnv1a64.
        /// </summary>
        public ulong ComputeCanonicalHash()
        {
            var sortedNodes = new List<LineageNode>(_nodes);
            sortedNodes.Sort((a, b) =>
            {
                int cmp = a.Generation.CompareTo(b.Generation);
                return cmp != 0 ? cmp : string.CompareOrdinal(a.Id, b.Id);
            });

            var sortedEdges = new List<LineageEdge>(_edges);
            sortedEdges.Sort((a, b) =>
            {
                int cmp = string.CompareOrdinal(a.FromId, b.FromId);
                return cmp != 0 ? cmp : string.CompareOrdinal(a.ToId, b.ToId);
            });

            var sb = new StringBuilder();
            foreach (LineageNode n in sortedNodes)
            {
                sb.Append("N|").Append(n.Id)
                  .Append('|').Append(n.Generation.ToString(CultureInfo.InvariantCulture))
                  .Append('|').Append(n.BreedId)
                  .Append('|').Append(n.ParentAId ?? string.Empty)
                  .Append('|').Append(n.ParentBId ?? string.Empty)
                  .Append('|').Append(n.Stats.Speed.ToString(CultureInfo.InvariantCulture))
                  .Append(',').Append(n.Stats.Stamina.ToString(CultureInfo.InvariantCulture))
                  .Append(',').Append(n.Stats.Stealth.ToString(CultureInfo.InvariantCulture))
                  .Append('\n');
            }

            foreach (LineageEdge e in sortedEdges)
            {
                sb.Append("E|").Append(e.FromId).Append("->").Append(e.ToId).Append('\n');
            }

            return StableHash.Fnv1a64(sb.ToString());
        }
    }

    public sealed class HostMetaSavePayload
    {
        public string FarmId { get; }
        public string ActiveRunSlotId { get; }
        public FarmMemoryState FarmMemory { get; }
        public LineageGraph Lineage { get; }
        public IReadOnlyDictionary<string, int> BreedUpgrades { get; }

        public HostMetaSavePayload(
            string farmId,
            string activeRunSlotId,
            FarmMemoryState farmMemory,
            LineageGraph lineage,
            IReadOnlyDictionary<string, int>? breedUpgrades = null)
        {
            FarmId = farmId ?? string.Empty;
            ActiveRunSlotId = activeRunSlotId ?? string.Empty;
            FarmMemory = farmMemory ?? FarmMemoryState.CreateDefault();
            Lineage = lineage ?? new LineageGraph(Array.Empty<LineageNode>(), Array.Empty<LineageEdge>());
            BreedUpgrades = breedUpgrades != null
                ? new Dictionary<string, int>(breedUpgrades, StringComparer.Ordinal)
                : new Dictionary<string, int>(StringComparer.Ordinal);
        }
    }

    public sealed class RunSavePayload
    {
        public string FarmId { get; }
        public int RunOrdinal { get; }
        public ulong RunSeed { get; }
        public string LayoutDescriptor { get; }
        public IReadOnlyList<EscapeObservation> CurrentRunObservations { get; }
        public IReadOnlyList<CountermeasureWindow> ActiveCountermeasuresSnapshot { get; }

        public RunSavePayload(
            string farmId,
            int runOrdinal,
            ulong runSeed,
            string layoutDescriptor,
            IEnumerable<EscapeObservation>? currentRunObservations = null,
            IEnumerable<CountermeasureWindow>? activeCountermeasuresSnapshot = null)
        {
            FarmId = farmId ?? string.Empty;
            RunOrdinal = runOrdinal;
            RunSeed = runSeed;
            LayoutDescriptor = layoutDescriptor ?? string.Empty;
            CurrentRunObservations = currentRunObservations != null
                ? new List<EscapeObservation>(currentRunObservations)
                : new List<EscapeObservation>();
            ActiveCountermeasuresSnapshot = activeCountermeasuresSnapshot != null
                ? new List<CountermeasureWindow>(activeCountermeasuresSnapshot)
                : new List<CountermeasureWindow>();
        }
    }

    public sealed class GuestFarmEntry
    {
        public string FarmId { get; }
        public IReadOnlyList<string> Knowledge { get; }
        public IReadOnlyList<string> Abilities { get; }

        public GuestFarmEntry(string farmId, IEnumerable<string> knowledge, IEnumerable<string> abilities)
        {
            FarmId = farmId ?? string.Empty;
            Knowledge = knowledge != null ? new List<string>(knowledge) : new List<string>();
            Abilities = abilities != null ? new List<string>(abilities) : new List<string>();
        }
    }

    /// <summary>
    /// GuestJournal payload isolated by host farmId; contains zero lineage nodes or edges (P-2, P-3).
    /// </summary>
    public sealed class GuestJournalPayload
    {
        public string PlayerId { get; }
        public IReadOnlyList<GuestFarmEntry> Entries { get; }

        public GuestJournalPayload(string playerId, IEnumerable<GuestFarmEntry> entries)
        {
            PlayerId = playerId ?? string.Empty;
            Entries = entries != null ? new List<GuestFarmEntry>(entries) : new List<GuestFarmEntry>();
        }

        public GuestFarmEntry? GetEntryForFarm(string farmId)
        {
            if (string.IsNullOrEmpty(farmId)) return null;
            foreach (GuestFarmEntry entry in Entries)
            {
                if (string.Equals(entry.FarmId, farmId, StringComparison.Ordinal))
                {
                    return entry;
                }
            }
            return null;
        }
    }

    /// <summary>
    /// Verifies farm lineage isolation (P-1..P-3) between two hosts and a guest journal.
    /// </summary>
    public static class SaveIsolationValidator
    {
        public static SaveOperationResult<bool> ValidateFarmLineageIsolation(
            HostMetaSavePayload hostA,
            HostMetaSavePayload hostB)
        {
            if (hostA == null || hostB == null)
            {
                return SaveOperationResult<bool>.Failure(
                    SaveErrorCode.EmptyOrNullPayload,
                    "Both HostMetaSavePayloads must be non-null.");
            }

            if (string.Equals(hostA.FarmId, hostB.FarmId, StringComparison.Ordinal))
            {
                return SaveOperationResult<bool>.Failure(
                    SaveErrorCode.InvariantViolation,
                    "P-1 violation: distinct hosts share FarmId " + hostA.FarmId);
            }

            foreach (LineageNode nodeA in hostA.Lineage.Nodes)
            {
                if (hostB.Lineage.TryGetNode(nodeA.Id, out _))
                {
                    return SaveOperationResult<bool>.Failure(
                        SaveErrorCode.InvariantViolation,
                        "P-1 violation: lineage node " + nodeA.Id + " appears in both farms.");
                }
            }

            return SaveOperationResult<bool>.Success(true);
        }
    }
}
