using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Executes ADR-006 content-version compatibility checks, alias resolution, and declared
    /// migration steps for envelopes and <see cref="SaveFileStore"/> files without altering disk on failure.
    /// </summary>
    public sealed class SaveAliasPipeline
    {
        private readonly Dictionary<SaveKind, int> _targetSchemaVersions = new Dictionary<SaveKind, int>();
        private readonly Dictionary<SchemaStepKey, ISaveMigrationStep> _schemaSteps = new Dictionary<SchemaStepKey, ISaveMigrationStep>();
        private readonly Dictionary<ContentStepKey, ContentStepRegistration> _contentSteps = new Dictionary<ContentStepKey, ContentStepRegistration>();
        private readonly Dictionary<SaveKind, List<ContentStepRegistration>> _contentStepsByKind = new Dictionary<SaveKind, List<ContentStepRegistration>>();

        public string TargetContentVersion { get; }
        public ContentAliasCatalog? Catalog { get; }

        public SaveAliasPipeline(string targetContentVersion, ContentAliasCatalog? catalog = null)
        {
            if (string.IsNullOrEmpty(targetContentVersion))
            {
                throw new ArgumentException("Target content version must be non-empty.", nameof(targetContentVersion));
            }

            TargetContentVersion = targetContentVersion;
            Catalog = catalog;
        }

        public void SetTargetSchemaVersion(SaveKind kind, int targetVersion)
        {
            if (targetVersion < 0)
            {
                throw new ArgumentOutOfRangeException(nameof(targetVersion));
            }

            _targetSchemaVersions[kind] = targetVersion;
        }

        public void RegisterStep(ISaveMigrationStep step)
        {
            if (step == null) throw new ArgumentNullException(nameof(step));
            if (step.ToVersion != step.FromVersion + 1)
            {
                throw new ArgumentException("Migration step must advance schemaVersion by exactly +1.", nameof(step));
            }

            _schemaSteps[new SchemaStepKey(step.Kind, step.FromVersion)] = step;
        }

        public void RegisterContentStep(
            string fromContentVersion,
            string toContentVersion,
            ISaveMigrationStep step,
            ContentAliasCatalog? hopCatalog = null)
        {
            if (step == null) throw new ArgumentNullException(nameof(step));
            if (string.IsNullOrEmpty(fromContentVersion))
            {
                throw new ArgumentException("Source content version must be non-empty.", nameof(fromContentVersion));
            }
            if (string.IsNullOrEmpty(toContentVersion))
            {
                throw new ArgumentException("Target content version must be non-empty.", nameof(toContentVersion));
            }
            if (string.Equals(fromContentVersion, toContentVersion, StringComparison.Ordinal))
            {
                throw new ArgumentException("Content step source and target versions must differ.", nameof(toContentVersion));
            }

            var key = new ContentStepKey(step.Kind, fromContentVersion, toContentVersion);
            var registration = new ContentStepRegistration(fromContentVersion, toContentVersion, step, hopCatalog);
            _contentSteps[key] = registration;

            if (!_contentStepsByKind.TryGetValue(step.Kind, out List<ContentStepRegistration> list))
            {
                list = new List<ContentStepRegistration>();
                _contentStepsByKind[step.Kind] = list;
            }

            for (int i = 0; i < list.Count; i++)
            {
                if (string.Equals(list[i].FromContentVersion, fromContentVersion, StringComparison.Ordinal)
                    && string.Equals(list[i].ToContentVersion, toContentVersion, StringComparison.Ordinal))
                {
                    list[i] = registration;
                    return;
                }
            }

            list.Add(registration);
        }

        public void RegisterContentStep(
            SaveKind kind,
            string fromContentVersion,
            string toContentVersion,
            Func<string, ContentAliasCatalog?, string, string, IList<MigrationLogEntry>, SaveOperationResult<string>> migrator,
            ContentAliasCatalog? hopCatalog = null)
        {
            RegisterContentStep(
                fromContentVersion,
                toContentVersion,
                new DelegateSaveMigrationStep(kind, 0, migrator),
                hopCatalog);
        }

        /// <summary>
        /// Resolves a required content ID via <see cref="ContentAliasCatalog.TryResolveId"/> and rejects
        /// unresolved references with <see cref="SaveErrorCode.RequiredReferenceDropped"/>.
        /// </summary>
        public static SaveOperationResult<string> ResolveRequiredId(
            ContentAliasCatalog? catalog,
            SaveKind kind,
            string field,
            string fromContentVersion,
            string toContentVersion,
            string id,
            ICollection<MigrationLogEntry> logs)
        {
            if (catalog == null)
            {
                return SaveOperationResult<string>.Failure(
                    SaveErrorCode.MissingContentCompatibility,
                    "ContentAliasCatalog is required to resolve content reference '" + (id ?? string.Empty) + "'.");
            }

            if (!catalog.TryResolveId(kind, field, fromContentVersion, toContentVersion, id, logs, out string resolvedId))
            {
                return SaveOperationResult<string>.Failure(
                    SaveErrorCode.RequiredReferenceDropped,
                    "Required reference '" + (id ?? string.Empty) + "' in '" + (field ?? string.Empty) + "' could not be resolved from "
                    + fromContentVersion + " to " + toContentVersion + ".");
            }

            return SaveOperationResult<string>.Success(resolvedId);
        }

        public SaveOperationResult<SaveEnvelope> Migrate(SaveEnvelope source, ContentAliasCatalog? catalogOverride = null)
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

            int targetSchemaVersion = _targetSchemaVersions.TryGetValue(source.Kind, out int configuredSchema)
                ? configuredSchema
                : source.SchemaVersion;

            if (source.SchemaVersion > targetSchemaVersion)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(
                    SaveErrorCode.UnsupportedFutureSchemaVersion,
                    "Unsupported future schemaVersion " + source.SchemaVersion + " for " + source.Kind + " (max " + targetSchemaVersion + ").");
            }

            bool schemaChanged = source.SchemaVersion < targetSchemaVersion;
            bool contentChanged = !string.Equals(source.ContentVersion, TargetContentVersion, StringComparison.Ordinal);

            if (!schemaChanged && !contentChanged)
            {
                return SaveOperationResult<SaveEnvelope>.Success(source, Array.Empty<MigrationLogEntry>());
            }

            ContentAliasCatalog? effectiveCatalog = catalogOverride ?? Catalog;
            List<ContentStepRegistration>? contentPath = null;

            if (contentChanged)
            {
                bool foundContentPath = TryFindContentPath(
                    source.Kind,
                    source.ContentVersion,
                    TargetContentVersion,
                    effectiveCatalog,
                    out contentPath);

                if (!foundContentPath)
                {
                    bool directCompatible = effectiveCatalog != null
                        && effectiveCatalog.IsCompatible(source.Kind, source.ContentVersion, TargetContentVersion);

                    if (!directCompatible)
                    {
                        return SaveOperationResult<SaveEnvelope>.Failure(
                            SaveErrorCode.MissingContentCompatibility,
                            "No content compatibility path from " + source.ContentVersion + " to " + TargetContentVersion + " for " + source.Kind + ".");
                    }

                    if (!schemaChanged)
                    {
                        return SaveOperationResult<SaveEnvelope>.Failure(
                            SaveErrorCode.MissingMigrationStep,
                            "Missing content migration step for " + source.Kind + " from " + source.ContentVersion + " to " + TargetContentVersion + ".");
                    }
                }
            }

            var logs = new List<MigrationLogEntry>();
            string currentPayload = source.Payload;
            int currentSchema = source.SchemaVersion;

            if (schemaChanged)
            {
                string stepFromContent = source.ContentVersion;
                string stepToContent = (contentPath != null && contentPath.Count > 0)
                    ? source.ContentVersion
                    : TargetContentVersion;

                while (currentSchema < targetSchemaVersion)
                {
                    if (!_schemaSteps.TryGetValue(new SchemaStepKey(source.Kind, currentSchema), out ISaveMigrationStep step))
                    {
                        return SaveOperationResult<SaveEnvelope>.Failure(
                            SaveErrorCode.MissingMigrationStep,
                            "Missing migration step " + source.Kind + " v" + currentSchema + " -> v" + (currentSchema + 1) + ".",
                            logs);
                    }

                    SaveOperationResult<string> stepResult = step.MigratePayload(
                        currentPayload,
                        effectiveCatalog,
                        stepFromContent,
                        stepToContent,
                        logs);

                    if (!stepResult.IsSuccess)
                    {
                        return SaveOperationResult<SaveEnvelope>.Failure(stepResult.ErrorCode, stepResult.ErrorMessage, logs);
                    }

                    currentPayload = stepResult.Value;
                    currentSchema = step.ToVersion;
                }
            }

            if (contentPath != null && contentPath.Count > 0)
            {
                for (int i = 0; i < contentPath.Count; i++)
                {
                    ContentStepRegistration hop = contentPath[i];
                    ContentAliasCatalog? hopCatalog = hop.HopCatalog ?? effectiveCatalog;
                    SaveOperationResult<string> stepResult = hop.Step.MigratePayload(
                        currentPayload,
                        hopCatalog,
                        hop.FromContentVersion,
                        hop.ToContentVersion,
                        logs);

                    if (!stepResult.IsSuccess)
                    {
                        return SaveOperationResult<SaveEnvelope>.Failure(stepResult.ErrorCode, stepResult.ErrorMessage, logs);
                    }

                    currentPayload = stepResult.Value;
                }
            }

            SaveEnvelope migrated = source.WithUpdatedState(targetSchemaVersion, TargetContentVersion, currentPayload);
            SaveOperationResult<SaveEnvelope> finalValidation = migrated.Validate();
            if (!finalValidation.IsSuccess)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(finalValidation.ErrorCode, finalValidation.ErrorMessage, logs);
            }

            return SaveOperationResult<SaveEnvelope>.Success(migrated, logs);
        }

        /// <summary>
        /// Reads an envelope from disk via <see cref="SaveFileStore.Read"/> and applies compatibility checks
        /// and declared migrations without modifying the file on disk.
        /// </summary>
        public SaveOperationResult<SaveEnvelope> Read(string path, ContentAliasCatalog? catalogOverride = null)
        {
            if (string.IsNullOrWhiteSpace(path))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.FileError, "Save path must be non-empty.");
            }

            SaveOperationResult<SaveEnvelope> readResult = SaveFileStore.Read(path);
            if (!readResult.IsSuccess)
            {
                return readResult;
            }

            return Migrate(readResult.Value, catalogOverride);
        }

        /// <summary>
        /// Reads and migrates an envelope from disk, atomically rewriting the file via <see cref="SaveFileStore.Write"/>
        /// only when migration changed the envelope and passed validation. Leaves the file untouched on any error.
        /// </summary>
        public SaveOperationResult<SaveEnvelope> ReadAndPersist(string path, ContentAliasCatalog? catalogOverride = null)
        {
            if (string.IsNullOrWhiteSpace(path))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.FileError, "Save path must be non-empty.");
            }

            SaveOperationResult<SaveEnvelope> readResult = SaveFileStore.Read(path);
            if (!readResult.IsSuccess)
            {
                return readResult;
            }

            SaveOperationResult<SaveEnvelope> migratedResult = Migrate(readResult.Value, catalogOverride);
            if (!migratedResult.IsSuccess)
            {
                return migratedResult;
            }

            SaveEnvelope original = readResult.Value;
            SaveEnvelope migrated = migratedResult.Value;
            bool changed = original.SchemaVersion != migrated.SchemaVersion
                || !string.Equals(original.ContentVersion, migrated.ContentVersion, StringComparison.Ordinal)
                || !string.Equals(original.Checksum, migrated.Checksum, StringComparison.Ordinal);

            if (!changed)
            {
                return migratedResult;
            }

            SaveOperationResult<SaveEnvelope> writeResult = SaveFileStore.Write(path, migrated);
            if (!writeResult.IsSuccess)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(writeResult.ErrorCode, writeResult.ErrorMessage, migratedResult.Logs);
            }

            return migratedResult;
        }

        /// <summary>
        /// Ensures the envelope is compatible with and migrated to target versions before atomically writing
        /// via <see cref="SaveFileStore.Write"/>. Leaves any existing file on disk untouched on failure.
        /// </summary>
        public SaveOperationResult<SaveEnvelope> Write(string path, SaveEnvelope envelope, ContentAliasCatalog? catalogOverride = null)
        {
            if (string.IsNullOrWhiteSpace(path))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.FileError, "Save path must be non-empty.");
            }

            SaveOperationResult<SaveEnvelope> migratedResult = Migrate(envelope, catalogOverride);
            if (!migratedResult.IsSuccess)
            {
                return migratedResult;
            }

            SaveOperationResult<SaveEnvelope> writeResult = SaveFileStore.Write(path, migratedResult.Value);
            if (!writeResult.IsSuccess)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(writeResult.ErrorCode, writeResult.ErrorMessage, migratedResult.Logs);
            }

            return migratedResult;
        }

        private bool TryFindContentPath(
            SaveKind kind,
            string fromContentVersion,
            string toContentVersion,
            ContentAliasCatalog? defaultCatalog,
            out List<ContentStepRegistration> path)
        {
            path = new List<ContentStepRegistration>();
            if (!_contentStepsByKind.TryGetValue(kind, out List<ContentStepRegistration> kindSteps) || kindSteps.Count == 0)
            {
                return false;
            }

            var queue = new Queue<string>();
            var visited = new HashSet<string>(StringComparer.Ordinal);
            var parent = new Dictionary<string, ContentStepRegistration>(StringComparer.Ordinal);

            queue.Enqueue(fromContentVersion);
            visited.Add(fromContentVersion);

            while (queue.Count > 0)
            {
                string current = queue.Dequeue();
                var outgoing = new List<ContentStepRegistration>();

                for (int i = 0; i < kindSteps.Count; i++)
                {
                    ContentStepRegistration candidate = kindSteps[i];
                    if (!string.Equals(candidate.FromContentVersion, current, StringComparison.Ordinal))
                    {
                        continue;
                    }

                    ContentAliasCatalog? hopCatalog = candidate.HopCatalog ?? defaultCatalog;
                    if (hopCatalog == null || !hopCatalog.IsCompatible(kind, candidate.FromContentVersion, candidate.ToContentVersion))
                    {
                        continue;
                    }

                    outgoing.Add(candidate);
                }

                outgoing.Sort((a, b) => string.CompareOrdinal(a.ToContentVersion, b.ToContentVersion));

                for (int i = 0; i < outgoing.Count; i++)
                {
                    ContentStepRegistration edge = outgoing[i];
                    if (!visited.Add(edge.ToContentVersion))
                    {
                        continue;
                    }

                    parent[edge.ToContentVersion] = edge;
                    if (string.Equals(edge.ToContentVersion, toContentVersion, StringComparison.Ordinal))
                    {
                        ReconstructContentPath(fromContentVersion, toContentVersion, parent, path);
                        return true;
                    }

                    queue.Enqueue(edge.ToContentVersion);
                }
            }

            return false;
        }

        private static void ReconstructContentPath(
            string start,
            string target,
            Dictionary<string, ContentStepRegistration> parent,
            List<ContentStepRegistration> path)
        {
            string cursor = target;
            while (!string.Equals(cursor, start, StringComparison.Ordinal))
            {
                ContentStepRegistration step = parent[cursor];
                path.Add(step);
                cursor = step.FromContentVersion;
            }

            path.Reverse();
        }

        private readonly struct SchemaStepKey : IEquatable<SchemaStepKey>
        {
            private readonly SaveKind _kind;
            private readonly int _fromVersion;

            public SchemaStepKey(SaveKind kind, int fromVersion)
            {
                _kind = kind;
                _fromVersion = fromVersion;
            }

            public bool Equals(SchemaStepKey other) => _kind == other._kind && _fromVersion == other._fromVersion;
            public override bool Equals(object? obj) => obj is SchemaStepKey other && Equals(other);

            public override int GetHashCode()
            {
                unchecked
                {
                    return ((int)_kind * 397) ^ _fromVersion;
                }
            }
        }

        private readonly struct ContentStepKey : IEquatable<ContentStepKey>
        {
            private readonly SaveKind _kind;
            private readonly string _fromContentVersion;
            private readonly string _toContentVersion;

            public ContentStepKey(SaveKind kind, string fromContentVersion, string toContentVersion)
            {
                _kind = kind;
                _fromContentVersion = fromContentVersion;
                _toContentVersion = toContentVersion;
            }

            public bool Equals(ContentStepKey other)
            {
                return _kind == other._kind
                    && string.Equals(_fromContentVersion, other._fromContentVersion, StringComparison.Ordinal)
                    && string.Equals(_toContentVersion, other._toContentVersion, StringComparison.Ordinal);
            }

            public override bool Equals(object? obj) => obj is ContentStepKey other && Equals(other);

            public override int GetHashCode()
            {
                unchecked
                {
                    int h = (int)_kind;
                    h = (h * 397) ^ (int)StableHash.Fnv1a64(_fromContentVersion);
                    h = (h * 397) ^ (int)StableHash.Fnv1a64(_toContentVersion);
                    return h;
                }
            }
        }

        private sealed class ContentStepRegistration
        {
            public string FromContentVersion { get; }
            public string ToContentVersion { get; }
            public ISaveMigrationStep Step { get; }
            public ContentAliasCatalog? HopCatalog { get; }

            public ContentStepRegistration(
                string fromContentVersion,
                string toContentVersion,
                ISaveMigrationStep step,
                ContentAliasCatalog? hopCatalog)
            {
                FromContentVersion = fromContentVersion;
                ToContentVersion = toContentVersion;
                Step = step;
                HopCatalog = hopCatalog;
            }
        }
    }
}
