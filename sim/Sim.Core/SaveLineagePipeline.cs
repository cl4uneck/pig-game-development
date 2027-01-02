using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;
using System.Xml;
using System.Xml.Linq;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// Journal of one pass through <see cref="SaveLineagePipeline"/>: the current-schema envelope plus
    /// the source and result versions, checksums, lineage hash, record counts and content-id logs.
    /// </summary>
    public sealed class SaveLineageMigration
    {
        private readonly SaveEnvelope _source;

        public SaveEnvelope Envelope { get; }
        public SaveKind Kind => Envelope.Kind;
        public int FromSchemaVersion { get; }
        public int ToSchemaVersion => Envelope.SchemaVersion;
        public string FromContentVersion { get; }
        public string ToContentVersion => Envelope.ContentVersion;
        public string SourceChecksum { get; }
        public string Checksum => Envelope.Checksum;
        public bool WasMigrated => !string.Equals(SourceChecksum, Checksum, StringComparison.Ordinal);

        /// <summary>True when <see cref="SaveLineagePipeline.MigrateFile"/> replaced the file on disk.</summary>
        public bool FileRewritten { get; }

        /// <summary>Migrated HostMetaSave profile; null for RunSave.</summary>
        public MigratedProfileV2? Profile { get; }

        /// <summary>LineageGraph.ComputeCanonicalHash of the profile; null for RunSave.</summary>
        public ulong? LineageHash { get; }

        public int HistoryCount { get; }
        public int LineageNodeCount { get; }
        public int LineageEdgeCount { get; }

        /// <summary>Content-id resolution entries (DirectMatch, Aliased, DroppedUnknown) from LineageMigrationV2.</summary>
        public IReadOnlyList<MigrationLogEntry> Logs { get; }

        internal SaveLineageMigration(
            SaveEnvelope source,
            SaveEnvelope envelope,
            MigratedProfileV2? profile,
            IReadOnlyList<MigrationLogEntry> logs,
            bool fileRewritten = false)
        {
            Envelope = envelope;
            FromSchemaVersion = source.SchemaVersion;
            FromContentVersion = source.ContentVersion;
            SourceChecksum = source.Checksum;
            Profile = profile;
            LineageHash = profile?.Lineage.ComputeCanonicalHash();
            HistoryCount = profile?.History.Count ?? 0;
            LineageNodeCount = profile?.Lineage.NodeCount ?? 0;
            LineageEdgeCount = profile?.Lineage.EdgeCount ?? 0;
            Logs = logs;
            FileRewritten = fileRewritten;
            _source = source;
        }

        internal SaveLineageMigration AsRewritten() =>
            new SaveLineageMigration(_source, Envelope, Profile, Logs, fileRewritten: true);
    }

    /// <summary>
    /// Single ADR-006 read/write path for HostMetaSave and RunSave. Older HostMetaSave schemas pass through
    /// LineageMigrationV2 (v1 -> v2). Before anything is written, the pipeline rejects conflicting event keys
    /// (MigrationEventKey.ConflictsWith), one event with two saved scores and history records from another farm,
    /// and proves that history, score balance, lineage and content ids survived the migration.
    /// </summary>
    public static class SaveLineagePipeline
    {
        /// <summary>Migrates an envelope in memory. The input is never modified.</summary>
        public static SaveOperationResult<SaveLineageMigration> Migrate(
            SaveEnvelope source,
            string targetContentVersion,
            ContentAliasCatalog? catalog = null)
        {
            if (source == null)
                return Fail(SaveErrorCode.EmptyOrNullPayload, "Save envelope is null.");
            if (string.IsNullOrEmpty(targetContentVersion))
                return Fail(SaveErrorCode.InvalidVersion, "Target content version must be non-empty.");

            SaveOperationResult<SaveEnvelope> validation = source.Validate();
            if (!validation.IsSuccess)
                return Fail(validation.ErrorCode, validation.ErrorMessage);
            if (source.Kind != SaveKind.HostMetaSave && source.Kind != SaveKind.RunSave)
                return Fail(SaveErrorCode.InvalidFormat, "SaveLineagePipeline handles HostMetaSave and RunSave, got " + source.Kind + ".");

            LegacyProfileV1? legacy = null;
            if (source.Kind == SaveKind.HostMetaSave && source.SchemaVersion == LineageMigrationV2.SourceSchemaVersion)
            {
                var input = ValidateProfileFields(source);
                if (!input.IsSuccess)
                    return Fail(input.ErrorCode, input.ErrorMessage);
                SaveOperationResult<LegacyProfileV1> parsed = LineageMigrationV2.DeserializeV1(source.Payload);
                if (!parsed.IsSuccess)
                    return Fail(parsed.ErrorCode, parsed.ErrorMessage);
                legacy = parsed.Value;
                string? conflict = FindLegacyConflict(legacy);
                if (conflict != null)
                    return Fail(SaveErrorCode.InvariantViolation, conflict);
            }

            SaveMigrationPipeline pipeline = LineageMigrationV2.CreatePipeline(targetContentVersion);
            pipeline.SetTargetSchemaVersion(SaveKind.RunSave, RunSaveSnapshot.SchemaVersion);
            SaveOperationResult<SaveEnvelope> migrated = pipeline.Migrate(source, catalog);
            if (!migrated.IsSuccess)
                return Fail(migrated.ErrorCode, migrated.ErrorMessage, migrated.Logs);

            SaveEnvelope envelope = migrated.Value;
            SaveOperationResult<SaveEnvelope> check = envelope.Validate();
            if (!check.IsSuccess)
                return Fail(check.ErrorCode, check.ErrorMessage, migrated.Logs);

            MigratedProfileV2? profile = null;
            if (envelope.Kind == SaveKind.HostMetaSave)
            {
                // For v2 the migration pipeline checks compatibility and passes the input through.
                if (legacy == null)
                {
                    var input = ValidateProfileFields(envelope);
                    if (!input.IsSuccess)
                        return Fail(input.ErrorCode, input.ErrorMessage, migrated.Logs);
                }

                // Read back exactly what would be written, so the checks cover the serialized form.
                SaveOperationResult<MigratedProfileV2> parsed = LineageMigrationV2.DeserializeV2(envelope.Payload);
                if (!parsed.IsSuccess)
                    return Fail(parsed.ErrorCode, parsed.ErrorMessage, migrated.Logs);
                profile = parsed.Value;

                if (profile.InitialScoreBalance < 0)
                    return Fail(SaveErrorCode.InvariantViolation, "InitialScoreBalance must be non-negative.", migrated.Logs);
                if (profile.FarmMemory.LastCompletedRunOrdinal < 0)
                    return Fail(SaveErrorCode.InvariantViolation, "FarmMemory requires LastCompletedRunOrdinal >= 0.", migrated.Logs);

                SaveOperationResult<bool> lineage = profile.Lineage.ValidateInvariants();
                if (!lineage.IsSuccess)
                    return Fail(lineage.ErrorCode, lineage.ErrorMessage, migrated.Logs);

                string? problem = FindHistoryStatusProblem(profile)
                    ?? FindCommittedConflict(profile)
                    ?? FindActiveRunProblem(profile)
                    ?? (legacy != null ? FindLoss(legacy, profile, migrated.Logs) : null);
                if (problem != null)
                    return Fail(SaveErrorCode.InvariantViolation, problem, migrated.Logs);
            }
            else
            {
                // A RunSave must be restorable: the slot (Р13) may not be replaced with a payload the host cannot load.
                SaveOperationResult<string> restorable = CheckRunSaveRestorable(envelope);
                if (!restorable.IsSuccess)
                    return Fail(restorable.ErrorCode, restorable.ErrorMessage, migrated.Logs);
            }

            return SaveOperationResult<SaveLineageMigration>.Success(
                new SaveLineageMigration(source, envelope, profile, migrated.Logs), migrated.Logs);
        }

        /// <summary>Reads a save and migrates it in memory. The file on disk is never written.</summary>
        public static SaveOperationResult<SaveLineageMigration> Read(
            string path,
            string targetContentVersion,
            ContentAliasCatalog? catalog = null)
        {
            SaveOperationResult<SaveEnvelope> read = SaveFileStore.Read(path);
            return read.IsSuccess
                ? Migrate(read.Value, targetContentVersion, catalog)
                : Fail(read.ErrorCode, read.ErrorMessage);
        }

        /// <summary>
        /// Reads, migrates and verifies a save, then atomically replaces the file only if the envelope changed.
        /// Any rejection happens before the write, so the original file stays byte-for-byte intact.
        /// </summary>
        public static SaveOperationResult<SaveLineageMigration> MigrateFile(
            string path,
            string targetContentVersion,
            ContentAliasCatalog? catalog = null)
        {
            SaveOperationResult<SaveLineageMigration> result = Read(path, targetContentVersion, catalog);
            if (!result.IsSuccess || !result.Value.WasMigrated)
                return result;
            return Persist(path, result.Value);
        }

        /// <summary>
        /// Writes a save through the same checks. An older HostMetaSave schema is migrated first, so the file
        /// always holds the current schema. Rejected envelopes never touch the destination file.
        /// </summary>
        public static SaveOperationResult<SaveLineageMigration> Write(string path, SaveEnvelope envelope)
        {
            if (envelope == null)
                return Fail(SaveErrorCode.EmptyOrNullPayload, "Save envelope is null.");
            SaveOperationResult<SaveLineageMigration> result = Migrate(envelope, envelope.ContentVersion);
            return result.IsSuccess ? Persist(path, result.Value) : result;
        }

        private static SaveOperationResult<SaveLineageMigration> Persist(string path, SaveLineageMigration migration)
        {
            SaveOperationResult<SaveEnvelope> written = SaveFileStore.Write(path, migration.Envelope);
            if (!written.IsSuccess)
                return Fail(written.ErrorCode, written.ErrorMessage, migration.Logs);

            SaveOperationResult<SaveEnvelope> reread = SaveFileStore.Read(path);
            if (!reread.IsSuccess)
                return Fail(reread.ErrorCode, reread.ErrorMessage, migration.Logs);
            if (!string.Equals(reread.Value.Checksum, migration.Checksum, StringComparison.Ordinal) ||
                !string.Equals(reread.Value.Payload, migration.Envelope.Payload, StringComparison.Ordinal))
                return Fail(SaveErrorCode.FileError, "Save read back after write does not match the migrated envelope.", migration.Logs);

            SaveLineageMigration rewritten = migration.AsRewritten();
            return SaveOperationResult<SaveLineageMigration>.Success(rewritten, rewritten.Logs);
        }

        private static string? FindLegacyConflict(LegacyProfileV1 profile)
        {
            string? farmId = string.IsNullOrWhiteSpace(profile.FarmId) ? null : profile.FarmId;
            var events = new List<(string Id, MigrationEventKey Key, int Score)>();
            for (int i = 0; i < profile.History.Count; i++)
            {
                LegacyHistoryRecordV1 record = profile.History[i];
                string id = !string.IsNullOrWhiteSpace(record.RecordId) ? record.RecordId! : "legacy-hist-" + i;
                if (farmId != null && !string.IsNullOrWhiteSpace(record.FarmId) &&
                    !string.Equals(record.FarmId, farmId, StringComparison.Ordinal))
                {
                    return "Incompatible history record '" + id + "': farm " + record.FarmId +
                        " does not match profile farm " + farmId + " (ADR-006 P-1).";
                }

                // LineageMigrationV2 builds event keys only for confirmed awards.
                if (record.AwardStatus == LegacyAwardStatus.ConfirmedAwarded &&
                    MigrationEventKey.TryCreate(MigrationEventKey.CurrentVersion, record.FarmId, record.RunId,
                        record.PigId, record.OutcomeKind, out MigrationEventKey key))
                {
                    events.Add((id, key, record.SavedScore));
                }
            }
            return FindEventConflict(events);
        }

        /// <summary>
        /// Runs the production restore path (payload fields, snapshot decode, RNG check) against a scratch world,
        /// so nothing but the throwaway world is touched.
        /// </summary>
        private static SaveOperationResult<string> CheckRunSaveRestorable(SaveEnvelope envelope)
        {
            // The scratch world needs the run seed the snapshot was saved with. Reading it is best effort:
            // anything malformed is reported by Restore itself, with the same code the host would see.
            ulong? seed = TryReadRunSeed(envelope.Payload);
            var scratch = seed.HasValue ? new SimWorldState(rng: new RngStreams(seed.Value)) : new SimWorldState();
            return RunSaveSnapshot.Restore(envelope, scratch);
        }

        private static ulong? TryReadRunSeed(string payload)
        {
            try
            {
                using var stream = new MemoryStream(Encoding.UTF8.GetBytes(payload));
                string? snapshotText = ((SnapshotField?)new DataContractJsonSerializer(typeof(SnapshotField)).ReadObject(stream))?.Snapshot;
                if (string.IsNullOrWhiteSpace(snapshotText))
                    return null;
                SimSnapshot snapshot = SimSnapshotSerializer.Deserialize(Convert.FromBase64String(snapshotText));
                foreach (SimStateSection section in snapshot.PrivateState)
                {
                    // rng.shared data: format byte, then the little-endian run seed (RngStreams.ExportState).
                    if (string.Equals(section.Key, SimWorldState.RngSectionKey, StringComparison.Ordinal) &&
                        section.Data.Length >= 9)
                        return BinaryPrimitives.ReadUInt64LittleEndian(section.Data.Span.Slice(1, 8));
                }
            }
            catch (Exception e) when (e is SerializationException || e is InvalidOperationException ||
                e is FormatException || e is ArgumentException || e is InvalidDataException)
            {
            }
            return null;
        }

        [DataContract]
        private sealed class SnapshotField
        {
            [DataMember(Name = "snapshot")]
            public string? Snapshot { get; set; }
        }

        // Inspect the JSON before the DTOs skip null records or substitute zero for missing values.
        // The framework JSON reader exposes array/object/null via the type attribute and decodes keys.
        private static SaveOperationResult<bool> ValidateProfileFields(SaveEnvelope source)
        {
            XElement root;
            try
            {
                using var reader = JsonReaderWriterFactory.CreateJsonReader(
                    Encoding.UTF8.GetBytes(source.Payload), XmlDictionaryReaderQuotas.Max);
                root = XElement.Load(reader);
            }
            catch (Exception e) when (e is SerializationException || e is XmlException || e is DecoderFallbackException)
            {
                return SaveOperationResult<bool>.Failure(SaveErrorCode.InvalidFormat, "Invalid profile JSON.");
            }

            // Version errors belong to LineageMigrationV2, including future payloads in a current envelope.
            XElement? schema = Field(root, "schemaVersion");
            if (schema == null || (int.TryParse(schema.Value, out int version) && version != source.SchemaVersion))
                return SaveOperationResult<bool>.Success(true);

            bool current = source.SchemaVersion == LineageMigrationV2.TargetSchemaVersion;
            XElement? run = Field(root, "activeRun");
            XElement? memory = Field(root, "farmMemory");
            XElement? lineage = Field(root, "lineage");
            string? problem = null;
            if (Missing(root, current ? "initialScoreBalance" : "aggregatedScoreBalance"))
                problem = current ? "InitialScoreBalance is required." : "AggregatedScoreBalance is required.";
            else if (current && memory != null && Missing(memory, "lastCompletedRunOrdinal"))
                problem = "FarmMemory requires LastCompletedRunOrdinal >= 0.";

            // Legacy profiles may lack history, pig identities and replay metadata. A current
            // profile records even an empty history explicitly so a missing ledger cannot allow a retry.
            problem ??= current
                ? CheckRecords(root, "history", true, "entryId", "status", "savedScore", "isLegacy", "replayStatus")
                : CheckRecords(root, "history", false, "savedScore");
            problem ??= CheckRecords(root, "discoveries", current, "kind", "breedId", "targetId")
                ?? CheckRecords(root, "breedUpgrades", current, "breedId", "level")
                ?? CheckUpgradeLevels(Field(root, "breedUpgrades"))
                ?? (current ? CheckRecords(root, "unresolvedBlockers", false) : null)
                ?? CheckRecords(lineage, "nodes", current)
                ?? CheckRecords(lineage, "edges", current)
                ?? CheckRecords(memory, "observations", current, "escapeTag", "observedRunOrdinal")
                ?? CheckRecords(memory, "countermeasures", current, "id", "activeFromRunOrdinal", "expiresBeforeRunOrdinal")
                ?? CheckRecords(memory, "lastApplied", current, "id", "runOrdinal")
                ?? CheckRecords(run, "currentRunObservations", false, "escapeTag", "observedRunOrdinal")
                ?? CheckRecords(run, "activeCountermeasuresSnapshot", false, "id", "activeFromRunOrdinal", "expiresBeforeRunOrdinal");
            if (problem == null && CheckRecords(run, "pigs", false) is string pigProblem)
                problem = "Incompatible active run: " + pigProblem;

            return problem == null
                ? SaveOperationResult<bool>.Success(true)
                : SaveOperationResult<bool>.Failure(SaveErrorCode.InvariantViolation, problem);
        }

        // JSON keys containing escapes can be mapped to <a:item item="decoded name">.
        private static XElement? Field(XElement parent, string name)
        {
            XElement? field = parent.Element(name);
            if (field != null)
                return field;
            foreach (XElement mapped in parent.Elements(XName.Get("item", "item")))
            {
                if ((string?)mapped.Attribute("item") == name)
                    return mapped;
            }
            return null;
        }

        private static bool Missing(XElement record, string field) =>
            string.IsNullOrWhiteSpace(Field(record, field)?.Value);

        private static string? CheckRecords(XElement? parent, string field, bool required, params string[] fields)
        {
            if (parent == null)
                return null;
            XElement? records = Field(parent, field);
            if (records == null || (string?)records.Attribute("type") == "null")
                return required ? "Missing " + field + " array." : null;
            if ((string?)records.Attribute("type") != "array")
                return "Expected an array for " + field + ".";
            foreach (XElement record in records.Elements())
            {
                if ((string?)record.Attribute("type") != "object")
                    return "Invalid record in " + field + ".";
                foreach (string name in fields)
                {
                    if (Missing(record, name))
                        return "Missing " + name + " in " + field + ".";
                }
            }
            return null;
        }

        // FromUpgradeDtos keeps only the last level. Compare decoded source IDs before
        // that conversion, leaving distinct IDs for the catalog's alias resolution.
        private static string? CheckUpgradeLevels(XElement? upgrades)
        {
            if (upgrades == null)
                return null;

            var levels = new Dictionary<string, int>(StringComparer.Ordinal);
            foreach (XElement upgrade in upgrades.Elements())
            {
                string breed = Field(upgrade, "breedId")!.Value;
                if (!int.TryParse(Field(upgrade, "level")!.Value, NumberStyles.Float, CultureInfo.InvariantCulture, out int level))
                    return "Invalid level in breedUpgrades.";
                if (levels.TryGetValue(breed, out int previous) && previous != level)
                    return "Conflicting levels in breedUpgrades for '" + breed + "'.";
                levels[breed] = level;
            }
            return null;
        }

        // DeserializeV2 keeps any stored integer as the status; an unknown one would carry no event key
        // and slip past the conflict check, so the same outcome could be paid again.
        private static string? FindHistoryStatusProblem(MigratedProfileV2 profile)
        {
            // EvaluateOutcome consults blockers, not unresolved history. Match the fields copied by
            // LineageMigrationV2, including missing fields that must stay wildcards on retry.
            // Each unresolved occurrence produces one blocker, even for identical legacy records.
            var blockers = new Dictionary<(string Id, string? Farm, string? Run, string? Pig, string? Outcome, int? Ordinal, string? Breed), int>();
            foreach (UnresolvedOutcomeBlocker blocker in profile.UnresolvedBlockers)
            {
                var key = (blocker.SourceEntryId, blocker.FarmId, blocker.RunId, blocker.PigId,
                    blocker.OutcomeKind, blocker.RunOrdinal, blocker.BreedId);
                blockers.TryGetValue(key, out int count);
                blockers[key] = count + 1;
            }

            foreach (MigratedHistoryEntryV2 entry in profile.History)
            {
                if (entry.Status == MigrationRecordStatus.CommittedLegacy)
                    continue;
                if (entry.Status != MigrationRecordStatus.LegacyUnresolved)
                    return "Incompatible history entry '" + entry.EntryId + "': unknown status " + (int)entry.Status + ".";
                var key = (entry.EntryId, Field(entry.FarmId), Field(entry.RunId), Field(entry.PigId),
                    Field(entry.OutcomeKind), entry.RunOrdinal, Field(entry.BreedId));
                if (!blockers.TryGetValue(key, out int count))
                    return "Incompatible history entry '" + entry.EntryId + "': missing matching retry blocker.";
                if (count == 1)
                    blockers.Remove(key);
                else
                    blockers[key] = count - 1;
            }
            return blockers.Count == 0 ? null : "Unexpected retry blocker without matching unresolved history.";

            // UnresolvedOutcomeBlocker normalizes blank fields to null.
            static string? Field(string? value) => string.IsNullOrWhiteSpace(value) ? null : value;
        }

        private static string? FindActiveRunProblem(MigratedProfileV2 profile)
        {
            MigratedActiveRunV2? run = profile.ActiveRun;
            if (run == null)
                return null;
            if (!string.Equals(run.FarmId, profile.FarmId, StringComparison.Ordinal))
                return "Incompatible active run '" + run.RunId + "': farm " + run.FarmId +
                    " does not match profile farm " + profile.FarmId + " (ADR-006 P-1).";
            if (string.IsNullOrWhiteSpace(run.RunId) || string.IsNullOrWhiteSpace(run.PrimaryPigId))
                return "Incompatible active run: missing run or primary pig identity.";
            int matches = 0;
            foreach (MigratedActivePigV2 pig in run.Pigs)
            {
                if (string.Equals(pig.PigId, run.PrimaryPigId, StringComparison.Ordinal))
                    matches++;
            }
            if (matches != 1)
                return "Incompatible active run: primary pig must match exactly one pig.";
            if (run.BlocksAmbiguousRetry != LineageMigrationV2.ShouldBlockActiveRun(
                run.HasUnreconciledHistory, run.FarmId, run.RunId, run.RunOrdinal, profile.UnresolvedBlockers))
                return "Incompatible active run '" + run.RunId + "': retry flag does not match history.";
            return null;
        }

        private static string? FindCommittedConflict(MigratedProfileV2 profile)
        {
            var events = new List<(string Id, MigrationEventKey Key, int Score)>();
            foreach (MigratedHistoryEntryV2 entry in profile.History)
            {
                if (!string.IsNullOrWhiteSpace(entry.FarmId) &&
                    !string.Equals(entry.FarmId, profile.FarmId, StringComparison.Ordinal))
                {
                    return "Incompatible history entry '" + entry.EntryId + "': farm " + entry.FarmId +
                        " does not match profile farm " + profile.FarmId + " (ADR-006 P-1).";
                }
                if (!entry.IsCommitted)
                    continue;
                // EvaluateOutcome compares candidates only against keys of the current version.
                if (entry.EventKey is not MigrationEventKey key || key.Version != MigrationEventKey.CurrentVersion)
                    return "Incompatible history entry '" + entry.EntryId + "': missing or unsupported event key version.";
                events.Add((entry.EntryId, key, entry.ScoreTag.SavedScore));
            }
            return FindEventConflict(events);
        }

        private static string? FindEventConflict(List<(string Id, MigrationEventKey Key, int Score)> events)
        {
            var bySubject = new Dictionary<(string, string, string), List<(string Id, MigrationEventKey Key, int Score)>>();
            foreach (var item in events)
            {
                var subject = (item.Key.FarmId, item.Key.RunId, item.Key.PigId);
                if (!bySubject.TryGetValue(subject, out var seen))
                {
                    seen = new List<(string Id, MigrationEventKey Key, int Score)>();
                    bySubject[subject] = seen;
                }

                foreach (var other in seen)
                {
                    if (item.Key.ConflictsWith(other.Key))
                        return "Conflicting event keys in records '" + other.Id + "' and '" + item.Id + "': " +
                            other.Key.OutcomeKind + " vs " + item.Key.OutcomeKind + " for pig " + item.Key.PigId +
                            " in run " + item.Key.RunId + ".";
                    if (item.Key.Equals(other.Key) && item.Score != other.Score)
                        return "Incompatible records '" + other.Id + "' and '" + item.Id + "': event " +
                            item.Key.ToCanonicalId() + " has saved scores " + other.Score + " and " + item.Score + ".";
                }
                seen.Add(item);
            }
            return null;
        }

        // A synthetic ID is stable but cannot prove that this is a new outcome.
        // Match the original identities, before the missing fields were filled in.
        private static string? FindAmbiguousRetry(LegacyActiveRunV1 source, MigratedProfileV2 profile)
        {
            MigratedActiveRunV2 run = profile.ActiveRun!;
            bool missingRun = string.IsNullOrWhiteSpace(source.RunId);
            bool missingPig = source.Pigs.Count == 0;
            var knownPigs = new HashSet<string>(StringComparer.Ordinal);
            foreach (LegacyActivePigV1 pig in source.Pigs)
            {
                if (string.IsNullOrWhiteSpace(pig.PigId))
                    missingPig = true;
                else
                    knownPigs.Add(pig.PigId!);
            }
            if (!missingRun && !missingPig)
                return null;

            foreach (MigratedHistoryEntryV2 entry in profile.History)
            {
                // A known run ID is part of the event key even if ordinal metadata differs.
                // Only use the assigned ordinal to disambiguate a missing run ID.
                if (missingRun)
                {
                    if (entry.RunOrdinal.HasValue && entry.RunOrdinal != run.RunOrdinal)
                        continue;
                }
                else if (!string.IsNullOrWhiteSpace(entry.RunId) &&
                    !string.Equals(source.RunId, entry.RunId, StringComparison.Ordinal))
                    continue;

                // Unresolved history blocks the entire run, including siblings
                // (ShouldBlockActiveRun). Committed keys are specific to one pig.
                if (entry.IsCommitted)
                {
                    if (!missingPig && !knownPigs.Contains(entry.PigId!))
                        continue;
                }
                else if (run.BlocksAmbiguousRetry)
                    continue;

                return "Incompatible active run: derived identity could reopen history entry '" + entry.EntryId + "'.";
            }
            return null;
        }

        private static string? FindLoss(LegacyProfileV1 source, MigratedProfileV2 result, IReadOnlyList<MigrationLogEntry> logs)
        {
            if (result.History.Count != source.History.Count)
                return "History lost: " + source.History.Count + " records became " + result.History.Count + ".";
            for (int i = 0; i < source.History.Count; i++)
            {
                LegacyHistoryRecordV1 record = source.History[i];
                MigratedHistoryEntryV2 entry = result.History[i];
                string id = !string.IsNullOrWhiteSpace(record.RecordId) ? record.RecordId! : "legacy-hist-" + i;
                if (!string.Equals(entry.EntryId, id, StringComparison.Ordinal) ||
                    entry.ScoreTag.SavedScore != record.SavedScore)
                    return "History record '" + id + "' changed identity or saved score during migration.";
            }

            if (result.InitialScoreBalance != source.AggregatedScoreBalance)
                return "Score balance changed during migration.";
            if (!string.IsNullOrWhiteSpace(source.FarmId) &&
                !string.Equals(result.FarmId, source.FarmId, StringComparison.Ordinal))
                return "FarmId changed during migration.";
            if ((source.ActiveRun == null) != (result.ActiveRun == null))
                return "Active run lost during migration.";
            if (source.ActiveRun != null && FindAmbiguousRetry(source.ActiveRun, result) is string retryProblem)
                return retryProblem;
            if (source.FarmMemory?.LastCompletedRunOrdinal is int last && result.FarmMemory.LastCompletedRunOrdinal != last)
                return "Farm memory run ordinal changed during migration.";

            LineageGraph lineage = source.Lineage ?? new LineageGraph(Array.Empty<LineageNode>(), Array.Empty<LineageEdge>());
            if (result.Lineage.NodeCount != lineage.NodeCount || result.Lineage.EdgeCount != lineage.EdgeCount ||
                result.Lineage.ComputeCanonicalHash() != lineage.ComputeCanonicalHash())
                return "Lineage changed during migration.";

            // Content ids may change only through a logged alias or drop (ADR-006).
            var discoveries = new HashSet<DiscoveryKey>(result.Discoveries);
            foreach (DiscoveryKey key in source.Discoveries)
            {
                if (!discoveries.Contains(key) && !IsLogged(logs, "discoveries.", key.BreedId) &&
                    !IsLogged(logs, "discoveries.", key.TargetId))
                    return "Discovery " + key.Kind + " " + key.BreedId + "/" + key.TargetId + " lost without a migration log entry.";
            }
            foreach (KeyValuePair<string, int> upgrade in source.BreedUpgrades)
            {
                if (!result.BreedUpgrades.ContainsKey(upgrade.Key) && !IsLogged(logs, "breedUpgrades.", upgrade.Key))
                    return "Breed upgrade " + upgrade.Key + " lost without a migration log entry.";
            }
            return null;
        }

        private static bool IsLogged(IReadOnlyList<MigrationLogEntry> logs, string fieldPrefix, string id)
        {
            foreach (MigrationLogEntry log in logs)
            {
                if (log.Outcome != IdResolutionOutcome.DirectMatch &&
                    log.Field.StartsWith(fieldPrefix, StringComparison.Ordinal) &&
                    string.Equals(log.OriginalId, id, StringComparison.Ordinal))
                    return true;
            }
            return false;
        }

        private static SaveOperationResult<SaveLineageMigration> Fail(
            SaveErrorCode code, string message, IReadOnlyList<MigrationLogEntry>? logs = null) =>
            SaveOperationResult<SaveLineageMigration>.Failure(code, message, logs);
    }
}
