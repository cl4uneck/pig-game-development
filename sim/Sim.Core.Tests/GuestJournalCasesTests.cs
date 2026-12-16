using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using Json.Schema;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// Автотесты сценариев GJ1–GJ5 из pig-game-base/testing/m5-guest-journal-cases.md
/// поверх <see cref="GuestJournalPayload"/>, <see cref="GuestFarmEntry"/> и <see cref="SaveEnvelope"/>
/// (ADR-006). Проверяют фиксацию стадии 1 с привязкой к farmId, сохранение при переходе 1→2,
/// идемпотентный реконнект по SteamID без дублей и с сохранением порядка, изоляцию host_A / host_B
/// и отсутствие утечки HostMetaSave / farmMemory в сериализованный JSON.
/// </summary>
public sealed class GuestJournalCasesTests(ITestOutputHelper output)
{
    private const string ContentVersion = "c1";
    private const string GameVersion = "0.5.0";
    private const string CreatedUtc = "2026-12-15T12:00:00Z";
    private const int JournalSchemaVersion = 1;

    private const string HostAFarmId = "farm_A_01";
    private const string HostBFarmId = "farm_B_02";
    private const string GuestSteamId = "steam_id_g1";

    private const string AbilityDashMud = "ability.dash_mud";
    private const string AbilityRootDeep = "ability.root_deep";
    private const string LoreBarnGate = "lore.barn_gate";
    private const string LoreCellarKey = "lore.cellar_key";
    private const string LoreHayloftHatch = "lore.hayloft_hatch";
    private const string LoreOrchardFence = "lore.orchard_fence";

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase
    };

    private static readonly string[] ForbiddenHostMetaTokens =
    [
        "hostMetaSave",
        "farmMemory",
        "lastCompletedRunOrdinal",
        "observations",
        "countermeasures",
        "lastApplied",
        "lineage",
        "breedUpgrades",
        "barricade_vent",
        "vent_north"
    ];

    private sealed class TempJournalDir : IDisposable
    {
        public DirectoryInfo Directory { get; } = System.IO.Directory.CreateTempSubdirectory("pig-gj-");
        public string JournalPath(string playerId) => Path.Combine(Directory.FullName, playerId + ".guest_journal.json");
        public string RunSavePath(string farmId) => Path.Combine(Directory.FullName, farmId + ".run_save.json");
        public void Dispose() => Directory.Delete(recursive: true);
    }

    private sealed class GuestJournalDocument
    {
        public string PlayerId { get; init; } = string.Empty;
        public List<GuestFarmDocument> Entries { get; init; } = [];
    }

    private sealed class GuestFarmDocument
    {
        public string FarmId { get; init; } = string.Empty;
        public List<string> Knowledge { get; init; } = [];
        public List<string> Abilities { get; init; } = [];
        public List<int> RecordedStages { get; init; } = [];
    }

    /// <summary>
    /// Тестовая обвязка поверх неизменяемого <see cref="GuestJournalPayload"/> и <see cref="SaveFileStore"/>:
    /// моделирует локальную запись гостя на границе стадии и при отключении, а также карту сессии по SteamID.
    /// </summary>
    private sealed class GuestJournalSessionHarness
    {
        private readonly string _journalPath;
        private readonly Dictionary<string, string> _activeSessionBySteamId = new(StringComparer.Ordinal);
        private readonly Dictionary<string, List<int>> _stagesByFarm = new(StringComparer.Ordinal);

        public GuestJournalPayload Current { get; private set; }

        public GuestJournalSessionHarness(string playerId, string journalPath)
        {
            _journalPath = journalPath;
            Current = new GuestJournalPayload(playerId, Array.Empty<GuestFarmEntry>());
        }

        public void RegisterActiveSession(string steamId, string farmId)
        {
            _activeSessionBySteamId[steamId] = farmId;
        }

        public bool TryReconnect(string steamId, string expectedFarmId)
        {
            return _activeSessionBySteamId.TryGetValue(steamId, out string? mappedFarmId)
                && string.Equals(mappedFarmId, expectedFarmId, StringComparison.Ordinal);
        }

        public SaveOperationResult<SaveEnvelope> CommitCheckpoint(
            string farmId,
            int stage,
            IEnumerable<string> knowledgeDelta,
            IEnumerable<string> abilitiesDelta,
            string reason)
        {
            var nextEntries = new List<GuestFarmEntry>(Current.Entries.Count + 1);
            GuestFarmEntry? existing = null;

            foreach (GuestFarmEntry entry in Current.Entries)
            {
                if (string.Equals(entry.FarmId, farmId, StringComparison.Ordinal))
                {
                    existing = entry;
                }
                else
                {
                    nextEntries.Add(entry);
                }
            }

            List<string> mergedKnowledge = MergeUniqueOrdered(existing?.Knowledge, knowledgeDelta);
            List<string> mergedAbilities = MergeUniqueOrdered(existing?.Abilities, abilitiesDelta);

            if (!_stagesByFarm.TryGetValue(farmId, out List<int>? stages))
            {
                stages = [];
                _stagesByFarm[farmId] = stages;
            }
            if (stage > 0 && !stages.Contains(stage))
            {
                stages.Add(stage);
            }

            var updatedEntry = new GuestFarmEntry(farmId, mergedKnowledge, mergedAbilities);
            if (existing == null)
            {
                nextEntries.Add(updatedEntry);
            }
            else
            {
                int idx = 0;
                while (idx < Current.Entries.Count &&
                       !string.Equals(Current.Entries[idx].FarmId, farmId, StringComparison.Ordinal))
                {
                    idx++;
                }
                nextEntries.Insert(Math.Min(idx, nextEntries.Count), updatedEntry);
            }

            Current = new GuestJournalPayload(Current.PlayerId, nextEntries);
            SaveEnvelope envelope = BuildEnvelope(Current, _stagesByFarm, reason);
            return SaveFileStore.Write(_journalPath, envelope);
        }

        public GuestJournalPayload ReloadFromDisk(out SaveEnvelope loadedEnvelope, out IReadOnlyDictionary<string, IReadOnlyList<int>> loadedStages)
        {
            SaveOperationResult<SaveEnvelope> read = SaveFileStore.Read(_journalPath);
            Assert.True(read.IsSuccess, read.ErrorMessage);
            Assert.Equal(SaveKind.GuestJournal, read.Value.Kind);
            loadedEnvelope = read.Value;

            GuestJournalDocument doc = JsonSerializer.Deserialize<GuestJournalDocument>(read.Value.Payload, JsonOptions)
                ?? throw new InvalidOperationException("Failed to deserialize GuestJournalDocument.");

            var entries = doc.Entries
                .Select(e => new GuestFarmEntry(e.FarmId, e.Knowledge, e.Abilities))
                .ToArray();
            var stageMap = new Dictionary<string, IReadOnlyList<int>>(StringComparer.Ordinal);
            _stagesByFarm.Clear();
            foreach (GuestFarmDocument entry in doc.Entries)
            {
                var restoredStages = new List<int>(entry.RecordedStages);
                _stagesByFarm[entry.FarmId] = restoredStages;
                stageMap[entry.FarmId] = restoredStages.ToArray();
            }

            loadedStages = stageMap;
            Current = new GuestJournalPayload(doc.PlayerId, entries);
            return Current;
        }

        private static SaveEnvelope BuildEnvelope(
            GuestJournalPayload payload,
            IReadOnlyDictionary<string, List<int>> stagesByFarm,
            string reason)
        {
            _ = reason;
            var doc = new GuestJournalDocument
            {
                PlayerId = payload.PlayerId,
                Entries = payload.Entries.Select(e => new GuestFarmDocument
                {
                    FarmId = e.FarmId,
                    Knowledge = new List<string>(e.Knowledge),
                    Abilities = new List<string>(e.Abilities),
                    RecordedStages = stagesByFarm.TryGetValue(e.FarmId, out List<int>? stages)
                        ? new List<int>(stages)
                        : []
                }).ToList()
            };

            string json = JsonSerializer.Serialize(doc, JsonOptions);
            return new SaveEnvelope(
                SaveConstants.FormatId,
                SaveKind.GuestJournal,
                JournalSchemaVersion,
                ContentVersion,
                GameVersion,
                CreatedUtc,
                json).WithComputedChecksum();
        }

        private static List<string> MergeUniqueOrdered(IEnumerable<string>? existing, IEnumerable<string>? delta)
        {
            var result = new List<string>();
            var seen = new HashSet<string>(StringComparer.Ordinal);

            if (existing != null)
            {
                foreach (string item in existing)
                {
                    if (!string.IsNullOrEmpty(item) && seen.Add(item))
                    {
                        result.Add(item);
                    }
                }
            }

            if (delta != null)
            {
                foreach (string item in delta)
                {
                    if (!string.IsNullOrEmpty(item) && seen.Add(item))
                    {
                        result.Add(item);
                    }
                }
            }

            return result;
        }
    }

    [Fact]
    public void GJ1_Stage1Boundary_PersistsEntryBoundToHostFarmId()
    {
        using var dir = new TempJournalDir();
        string path = dir.JournalPath(GuestSteamId);
        var harness = new GuestJournalSessionHarness(GuestSteamId, path);
        harness.RegisterActiveSession(GuestSteamId, HostAFarmId);

        SaveOperationResult<SaveEnvelope> saveResult = harness.CommitCheckpoint(
            HostAFarmId,
            stage: 1,
            knowledgeDelta: [LoreBarnGate],
            abilitiesDelta: [AbilityDashMud],
            reason: "stage-1-boundary");

        Assert.True(saveResult.IsSuccess, saveResult.ErrorMessage);
        Assert.True(File.Exists(path));

        // Новый экземпляр клиента читает только локальный файл (независимо от того, закрыл ли хост сессию).
        var reloadedClient = new GuestJournalSessionHarness(GuestSteamId, path);
        GuestJournalPayload loaded = reloadedClient.ReloadFromDisk(out SaveEnvelope envelope, out var stages);

        Assert.Equal(SaveKind.GuestJournal, envelope.Kind);
        Assert.True(envelope.Validate().IsSuccess);
        Assert.Equal(GuestSteamId, loaded.PlayerId);
        GuestFarmEntry entry = Assert.Single(loaded.Entries);
        Assert.Same(entry, loaded.GetEntryForFarm(HostAFarmId));
        Assert.Equal(HostAFarmId, entry.FarmId);
        Assert.Equal([LoreBarnGate], entry.Knowledge);
        Assert.Equal([AbilityDashMud], entry.Abilities);
        Assert.Equal([1], stages[HostAFarmId]);

        output.WriteLine($"GJ1: farm={entry.FarmId} knowledge=[{string.Join(",", entry.Knowledge)}] abilities=[{string.Join(",", entry.Abilities)}]");
    }

    [Fact]
    public void GJ1_CleanDisconnectAtStage1Boundary_SavesLocalJournalIndependentlyOfHost()
    {
        using var dir = new TempJournalDir();
        string path = dir.JournalPath(GuestSteamId);
        var harness = new GuestJournalSessionHarness(GuestSteamId, path);

        SaveOperationResult<SaveEnvelope> saveResult = harness.CommitCheckpoint(
            HostAFarmId,
            stage: 1,
            knowledgeDelta: [LoreBarnGate],
            abilitiesDelta: [AbilityDashMud],
            reason: "disconnect-at-stage-1-boundary");

        Assert.True(saveResult.IsSuccess, saveResult.ErrorMessage);

        // Хост не записывает RunSave или закрывает партию — локальный GuestJournal на диске остаётся полным.
        Assert.False(File.Exists(dir.RunSavePath(HostAFarmId)));
        GuestJournalPayload loaded = harness.ReloadFromDisk(out _, out var stages);
        GuestFarmEntry? entry = loaded.GetEntryForFarm(HostAFarmId);
        Assert.NotNull(entry);
        Assert.Equal([LoreBarnGate], entry.Knowledge);
        Assert.Equal([AbilityDashMud], entry.Abilities);
        Assert.Equal([1], stages[HostAFarmId]);
    }

    [Fact]
    public void GJ2_TransitionToStage2AndNightSaveReload_PreservesStage1History()
    {
        using var dir = new TempJournalDir();
        string journalPath = dir.JournalPath(GuestSteamId);
        string runSavePath = dir.RunSavePath(HostAFarmId);

        var guest = new GuestJournalSessionHarness(GuestSteamId, journalPath);
        guest.RegisterActiveSession(GuestSteamId, HostAFarmId);

        // Стадия 1 (GJ1)
        Assert.True(guest.CommitCheckpoint(
            HostAFarmId,
            stage: 1,
            knowledgeDelta: [LoreBarnGate],
            abilitiesDelta: [AbilityDashMud],
            reason: "stage-1-boundary").IsSuccess);

        // Хост делает «сохранить и выйти на ночь» (RunSave) и затем загружает его для продолжения в стадию 2.
        var clock = new DayPhaseClock(10, 10, 10, 10);
        var night = new NightSaveTransition(day: 1, isCoop: false, clock: clock);
        Assert.True(night.TrySleep(elapsedTicks: 40, fatigue: [25.0, 20.0]));
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, success: true));

        var hostWorld = new SimWorldState(tick: 12, rng: new RngStreams(42));
        hostWorld.SetPrivateState("stage", [1, (byte)night.Confirmed!.Day]);
        SaveEnvelope hostRunSave = RunSaveSnapshot.Create(
            hostWorld, "{\"stage\":1,\"night\":2}", ContentVersion, GameVersion, CreatedUtc);
        Assert.True(SaveFileStore.Write(runSavePath, hostRunSave).IsSuccess);

        SaveOperationResult<SaveEnvelope> loadedRun = SaveFileStore.Read(runSavePath);
        Assert.True(loadedRun.IsSuccess, loadedRun.ErrorMessage);
        var restoredWorld = new SimWorldState(rng: new RngStreams(42));
        Assert.True(RunSaveSnapshot.Restore(loadedRun.Value, restoredWorld).IsSuccess);

        // Переход во 2-ю стадию: новый клиент гостя догружает свой журнал и дописывает знание стадии 2.
        var guestResumed = new GuestJournalSessionHarness(GuestSteamId, journalPath);
        guestResumed.ReloadFromDisk(out _, out _);
        Assert.True(guestResumed.CommitCheckpoint(
            HostAFarmId,
            stage: 2,
            knowledgeDelta: [LoreCellarKey],
            abilitiesDelta: Array.Empty<string>(),
            reason: "stage-2-boundary").IsSuccess);

        GuestJournalPayload reloaded = guestResumed.ReloadFromDisk(out _, out var stages);
        GuestFarmEntry? entry = reloaded.GetEntryForFarm(HostAFarmId);
        Assert.NotNull(entry);
        Assert.Equal([LoreBarnGate, LoreCellarKey], entry.Knowledge);
        Assert.Equal([AbilityDashMud], entry.Abilities);
        Assert.Equal([1, 2], stages[HostAFarmId]);

        output.WriteLine($"GJ2: stages=[{string.Join(",", stages[HostAFarmId])}] knowledge=[{string.Join(",", entry.Knowledge)}]");
    }

    [Fact]
    public void GJ2_HostCrashRollbackToEarlierRunSave_DoesNotLoseGuestJournalKnowledge()
    {
        using var dir = new TempJournalDir();
        string journalPath = dir.JournalPath(GuestSteamId);
        string runSavePath = dir.RunSavePath(HostAFarmId);

        var hostNight1 = RunSaveSnapshot.Create(
            new SimWorldState(tick: 10), "{\"stage\":1}", ContentVersion, GameVersion, CreatedUtc);
        Assert.True(SaveFileStore.Write(runSavePath, hostNight1).IsSuccess);

        var guest = new GuestJournalSessionHarness(GuestSteamId, journalPath);
        Assert.True(guest.CommitCheckpoint(HostAFarmId, 1, [LoreBarnGate], [AbilityDashMud], "stage-1").IsSuccess);
        Assert.True(guest.CommitCheckpoint(HostAFarmId, 2, [LoreCellarKey], Array.Empty<string>(), "stage-2-before-host-crash").IsSuccess);

        // Хост падает и откатывается к RunSave стадии 1, но локальный GuestJournal гостя не теряет знания стадии 2.
        SaveOperationResult<SaveEnvelope> rolledBackHost = SaveFileStore.Read(runSavePath);
        Assert.True(rolledBackHost.IsSuccess, rolledBackHost.ErrorMessage);
        SaveOperationResult<string> restoredHost = RunSaveSnapshot.Restore(rolledBackHost.Value, new SimWorldState());
        Assert.True(restoredHost.IsSuccess, restoredHost.ErrorMessage);
        Assert.Equal("{\"stage\":1}", restoredHost.Value);

        GuestJournalPayload guestAfterCrash = new GuestJournalSessionHarness(GuestSteamId, journalPath)
            .ReloadFromDisk(out _, out var stages);
        GuestFarmEntry? entry = guestAfterCrash.GetEntryForFarm(HostAFarmId);
        Assert.NotNull(entry);
        Assert.Equal([LoreBarnGate, LoreCellarKey], entry.Knowledge);
        Assert.Equal([AbilityDashMud], entry.Abilities);
        Assert.Equal([1, 2], stages[HostAFarmId]);
    }

    [Fact]
    public void GJ3_DisconnectAndReconnectBySteamId_ProducesNoDuplicatesAndPreservesOrder()
    {
        using var dir = new TempJournalDir();
        string path = dir.JournalPath(GuestSteamId);
        var guest = new GuestJournalSessionHarness(GuestSteamId, path);
        guest.RegisterActiveSession(GuestSteamId, HostAFarmId);

        // Стадия 1 + знание стадии 2 до внезапного разрыва связи.
        Assert.True(guest.CommitCheckpoint(HostAFarmId, 1, [LoreBarnGate], [AbilityDashMud], "stage-1").IsSuccess);
        Assert.True(guest.CommitCheckpoint(HostAFarmId, 2, [LoreCellarKey], Array.Empty<string>(), "disconnect-stage-2").IsSuccess);

        GuestJournalPayload atDisconnect = guest.ReloadFromDisk(out SaveEnvelope beforeReconnectEnv, out var stagesAtDisconnect);
        GuestFarmEntry? entryAtDisconnect = atDisconnect.GetEntryForFarm(HostAFarmId);
        Assert.NotNull(entryAtDisconnect);
        Assert.Equal([LoreBarnGate, LoreCellarKey], entryAtDisconnect.Knowledge);
        Assert.Equal([AbilityDashMud], entryAtDisconnect.Abilities);
        Assert.Equal([1, 2], stagesAtDisconnect[HostAFarmId]);

        // Повторное подключение тем же SteamID через карту сессии в памяти.
        Assert.True(guest.TryReconnect(GuestSteamId, HostAFarmId));

        // Повторная синхронизация уже известных знаний/способностей + новое знание до следующей границы.
        Assert.True(guest.CommitCheckpoint(
            HostAFarmId,
            stage: 2,
            knowledgeDelta: [LoreBarnGate, LoreCellarKey, LoreHayloftHatch],
            abilitiesDelta: [AbilityDashMud],
            reason: "stage-2-boundary-after-reconnect").IsSuccess);

        GuestJournalPayload afterReconnect = guest.ReloadFromDisk(out _, out var stagesAfterReconnect);
        GuestFarmEntry singleEntry = Assert.Single(afterReconnect.Entries);
        Assert.Equal(HostAFarmId, singleEntry.FarmId);
        Assert.Equal([LoreBarnGate, LoreCellarKey, LoreHayloftHatch], singleEntry.Knowledge);
        Assert.Equal([AbilityDashMud], singleEntry.Abilities);
        Assert.Equal([1, 2], stagesAfterReconnect[HostAFarmId]);
        Assert.False(string.IsNullOrEmpty(beforeReconnectEnv.Checksum));

        output.WriteLine($"GJ3: entries={afterReconnect.Entries.Count} knowledge=[{string.Join(",", singleEntry.Knowledge)}]");
    }

    [Fact]
    public void GJ3_RepeatedCheckpointsAndEmptyDelta_AreIdempotent()
    {
        using var dir = new TempJournalDir();
        string path = dir.JournalPath(GuestSteamId);
        var guest = new GuestJournalSessionHarness(GuestSteamId, path);
        guest.RegisterActiveSession(GuestSteamId, HostAFarmId);

        Assert.True(guest.CommitCheckpoint(HostAFarmId, 1, [LoreBarnGate], [AbilityDashMud], "first").IsSuccess);
        GuestJournalPayload first = guest.ReloadFromDisk(out SaveEnvelope firstEnv, out var firstStages);

        // Повторная запись той же границы и повторная пустая дельта после реконнекта.
        Assert.True(guest.TryReconnect(GuestSteamId, HostAFarmId));
        Assert.True(guest.CommitCheckpoint(HostAFarmId, 1, [LoreBarnGate], [AbilityDashMud], "replay").IsSuccess);
        Assert.True(guest.CommitCheckpoint(HostAFarmId, 1, Array.Empty<string>(), Array.Empty<string>(), "empty").IsSuccess);

        GuestJournalPayload repeated = guest.ReloadFromDisk(out SaveEnvelope repeatedEnv, out var repeatedStages);
        Assert.Equal(firstEnv.Payload, repeatedEnv.Payload);
        Assert.Equal(firstEnv.Checksum, repeatedEnv.Checksum);
        Assert.Single(repeated.Entries);
        Assert.Equal(first.Entries[0].Knowledge, repeated.Entries[0].Knowledge);
        Assert.Equal(first.Entries[0].Abilities, repeated.Entries[0].Abilities);
        Assert.Equal(firstStages[HostAFarmId], repeatedStages[HostAFarmId]);
    }

    [Fact]
    public void GJ4_SwitchHostFarm_IsolatesEntriesBetweenHostAAndHostB()
    {
        using var dir = new TempJournalDir();
        string path = dir.JournalPath(GuestSteamId);

        var hostA = new HostMetaSavePayload(
            HostAFarmId,
            "run-a-1",
            FarmMemoryState.CreateDefault(),
            new LineageGraph(
                [new LineageNode("farm_A_01:boar-1", 1, "breed.landrace", null, null)],
                Array.Empty<LineageEdge>()));
        var hostB = new HostMetaSavePayload(
            HostBFarmId,
            "run-b-1",
            FarmMemoryState.CreateDefault(),
            new LineageGraph(
                [new LineageNode("farm_B_02:sow-1", 1, "breed.mangalica", null, null)],
                Array.Empty<LineageEdge>()));

        Assert.True(SaveIsolationValidator.ValidateFarmLineageIsolation(hostA, hostB).IsSuccess);

        var guest = new GuestJournalSessionHarness(GuestSteamId, path);
        guest.RegisterActiveSession(GuestSteamId, HostAFarmId);
        Assert.True(guest.CommitCheckpoint(HostAFarmId, 1, [LoreBarnGate], [AbilityDashMud], "host-a-stage-1").IsSuccess);

        // Подключение к другому хосту host_B (farm_B_02).
        guest.RegisterActiveSession(GuestSteamId, HostBFarmId);
        Assert.True(guest.CommitCheckpoint(HostBFarmId, 1, [LoreOrchardFence], [AbilityRootDeep], "host-b-stage-1").IsSuccess);

        GuestJournalPayload reloaded = guest.ReloadFromDisk(out _, out var stages);
        Assert.Equal(2, reloaded.Entries.Count);

        GuestFarmEntry? entryA = reloaded.GetEntryForFarm(HostAFarmId);
        GuestFarmEntry? entryB = reloaded.GetEntryForFarm(HostBFarmId);
        Assert.NotNull(entryA);
        Assert.NotNull(entryB);
        Assert.NotSame(entryA, entryB);

        Assert.Equal([LoreBarnGate], entryA.Knowledge);
        Assert.Equal([AbilityDashMud], entryA.Abilities);
        Assert.DoesNotContain(LoreOrchardFence, entryA.Knowledge);
        Assert.DoesNotContain(AbilityRootDeep, entryA.Abilities);

        Assert.Equal([LoreOrchardFence], entryB.Knowledge);
        Assert.Equal([AbilityRootDeep], entryB.Abilities);
        Assert.DoesNotContain(LoreBarnGate, entryB.Knowledge);
        Assert.DoesNotContain(AbilityDashMud, entryB.Abilities);

        Assert.Equal([1], stages[HostAFarmId]);
        Assert.Equal([1], stages[HostBFarmId]);

        output.WriteLine($"GJ4: hostA={entryA.FarmId} ({entryA.Knowledge.Count}), hostB={entryB.FarmId} ({entryB.Knowledge.Count})");
    }

    [Fact]
    public void GJ4_GetEntryForFarm_UsesExactOrdinalMatchAndRejectsEmptyOrUnknown()
    {
        var journal = new GuestJournalPayload(
            GuestSteamId,
            [
                new GuestFarmEntry(HostAFarmId, [LoreBarnGate], [AbilityDashMud]),
                new GuestFarmEntry(HostBFarmId, [LoreOrchardFence], Array.Empty<string>())
            ]);

        Assert.NotNull(journal.GetEntryForFarm(HostAFarmId));
        Assert.NotNull(journal.GetEntryForFarm(HostBFarmId));
        Assert.Null(journal.GetEntryForFarm(string.Empty));
        Assert.Null(journal.GetEntryForFarm(null!));
        Assert.Null(journal.GetEntryForFarm("farm_a_01"));
        Assert.Null(journal.GetEntryForFarm("farm_unknown"));
    }

    [Fact]
    public void GJ5_SerializedGuestJournal_ExcludesHostMetaSaveAndFarmMemoryFields()
    {
        using var dir = new TempJournalDir();
        string path = dir.JournalPath(GuestSteamId);

        // У хоста host_A заполнена скрытая мета-память farmMemory и родословная.
        var hostFarmMemory = new FarmMemoryState(
            lastCompletedRunOrdinal: 4,
            observations: [new EscapeObservation("tag.passage.vent_north", 3)],
            countermeasures: [new CountermeasureWindow("countermeasure.barricade_vent", 4, 5)],
            lastApplied: [new AppliedCountermeasure("countermeasure.barricade_vent", 4)]);
        var hostLineage = new LineageGraph(
            [new LineageNode("farm_A_01:boar-g1", 1, "breed.landrace", null, null)],
            Array.Empty<LineageEdge>());
        var hostMeta = new HostMetaSavePayload(
            HostAFarmId,
            "slot-4",
            hostFarmMemory,
            hostLineage,
            new Dictionary<string, int>(StringComparer.Ordinal) { ["breed.landrace"] = 2 });

        Assert.Equal(4, hostMeta.FarmMemory.LastCompletedRunOrdinal);
        Assert.Single(hostMeta.FarmMemory.Observations);
        Assert.Single(hostMeta.FarmMemory.Countermeasures);
        Assert.Single(hostMeta.FarmMemory.LastApplied);

        // Гость получает только сессию и сохраняет локальный GuestJournal.
        var guest = new GuestJournalSessionHarness(GuestSteamId, path);
        Assert.True(guest.CommitCheckpoint(HostAFarmId, 1, [LoreBarnGate], [AbilityDashMud], "stage-1-boundary").IsSuccess);

        string rawDiskJson = File.ReadAllText(path, Encoding.UTF8);
        SaveOperationResult<SaveEnvelope> read = SaveFileStore.Read(path);
        Assert.True(read.IsSuccess, read.ErrorMessage);
        string payloadJson = read.Value.Payload;

        // Ни одно скрытое поле HostMetaSave / farmMemory не должно присутствовать ни в payload, ни в файле на диске.
        foreach (string forbidden in ForbiddenHostMetaTokens)
        {
            Assert.DoesNotContain(forbidden, payloadJson, StringComparison.OrdinalIgnoreCase);
            Assert.DoesNotContain(forbidden, rawDiskJson, StringComparison.OrdinalIgnoreCase);
        }

        // Проверяем все имена JSON-свойств в payload рекурсивно.
        using JsonDocument doc = JsonDocument.Parse(payloadJson);
        var propertyNames = CollectPropertyNames(doc.RootElement);
        Assert.Equal(
            new[] { "abilities", "entries", "farmId", "knowledge", "playerId", "recordedStages" },
            propertyNames.OrderBy(n => n, StringComparer.Ordinal).ToArray());

        // Проверяем сериализацию самого GuestJournalPayload напрямую через System.Text.Json.
        string directPayloadJson = JsonSerializer.Serialize(guest.Current, JsonOptions);
        foreach (string forbidden in ForbiddenHostMetaTokens)
        {
            Assert.DoesNotContain(forbidden, directPayloadJson, StringComparison.OrdinalIgnoreCase);
        }

        output.WriteLine($"GJ5: payloadProps=[{string.Join(",", propertyNames.OrderBy(n => n, StringComparer.Ordinal))}]");
    }

    [Fact]
    public void GJ5_EnvelopeJsonStructure_SatisfiesSaveEnvelopeSchema()
    {
        string schemaPath = Path.Combine(RepoPaths.Content, "schemas", "save-envelope.schema.json");
        Assert.True(File.Exists(schemaPath), $"Missing schema: {schemaPath}");
        string schemaText = File.ReadAllText(schemaPath, Encoding.UTF8);
        JsonSchema schema = JsonSchema.FromText(schemaText, new BuildOptions { SchemaRegistry = new SchemaRegistry() });

        var journal = new GuestJournalPayload(
            GuestSteamId,
            [new GuestFarmEntry(HostAFarmId, [LoreBarnGate], [AbilityDashMud])]);

        string envelopeJson = JsonSerializer.Serialize(new
        {
            format = SaveConstants.FormatId,
            kind = "GuestJournal",
            schemaVersion = JournalSchemaVersion,
            contentVersion = ContentVersion,
            gameVersion = GameVersion,
            createdUtc = CreatedUtc,
            payload = new
            {
                farmId = journal.GetEntryForFarm(HostAFarmId)!.FarmId,
                playerId = journal.PlayerId,
                entries = journal.Entries
            },
            checksum = "0123456789abcdef"
        }, JsonOptions);

        using JsonDocument doc = JsonDocument.Parse(envelopeJson);
        EvaluationResults result = schema.Evaluate(doc.RootElement, new EvaluationOptions { OutputFormat = OutputFormat.List });
        Assert.True(result.IsValid, "GuestJournal envelope failed save-envelope.schema.json validation.");
        foreach (string forbidden in ForbiddenHostMetaTokens)
        {
            Assert.DoesNotContain(forbidden, envelopeJson, StringComparison.OrdinalIgnoreCase);
        }
    }

    [Fact]
    public void EdgeCase_EmptyGuestJournal_SerializesAndLoadsWithoutErrors()
    {
        using var dir = new TempJournalDir();
        string path = dir.JournalPath("empty_guest");

        var empty = new GuestJournalPayload("empty_guest", null!);
        Assert.Empty(empty.Entries);
        Assert.Null(empty.GetEntryForFarm(HostAFarmId));

        string payloadJson = JsonSerializer.Serialize(empty, JsonOptions);
        var envelope = new SaveEnvelope(
            SaveConstants.FormatId,
            SaveKind.GuestJournal,
            JournalSchemaVersion,
            ContentVersion,
            GameVersion,
            CreatedUtc,
            payloadJson).WithComputedChecksum();

        Assert.True(SaveFileStore.Write(path, envelope).IsSuccess);
        SaveOperationResult<SaveEnvelope> read = SaveFileStore.Read(path);
        Assert.True(read.IsSuccess, read.ErrorMessage);

        using JsonDocument doc = JsonDocument.Parse(read.Value.Payload);
        Assert.Equal("empty_guest", doc.RootElement.GetProperty("playerId").GetString());
        Assert.Equal(0, doc.RootElement.GetProperty("entries").GetArrayLength());
    }

    [Fact]
    public void EdgeCase_UnknownSteamId_IsNotMatchedByInMemorySessionMap()
    {
        using var dir = new TempJournalDir();
        var harness = new GuestJournalSessionHarness(GuestSteamId, dir.JournalPath(GuestSteamId));
        harness.RegisterActiveSession(GuestSteamId, HostAFarmId);

        Assert.True(harness.TryReconnect(GuestSteamId, HostAFarmId));
        Assert.False(harness.TryReconnect("steam_id_other", HostAFarmId));
        Assert.False(harness.TryReconnect(GuestSteamId, HostBFarmId));
        Assert.False(harness.TryReconnect("STEAM_ID_G1", HostAFarmId));
    }

    [Fact]
    public void EdgeCase_CorruptedGuestJournalOnDisk_ReturnsChecksumMismatchWithoutThrowing()
    {
        using var dir = new TempJournalDir();
        string path = dir.JournalPath(GuestSteamId);
        var harness = new GuestJournalSessionHarness(GuestSteamId, path);
        Assert.True(harness.CommitCheckpoint(HostAFarmId, 1, [LoreBarnGate], [AbilityDashMud], "stage-1").IsSuccess);

        string json = Encoding.UTF8.GetString(File.ReadAllBytes(path));
        string corrupted = json.Replace(LoreBarnGate, "lore.tampered", StringComparison.Ordinal);
        Assert.NotEqual(json, corrupted);
        File.WriteAllBytes(path, Encoding.UTF8.GetBytes(corrupted));

        SaveOperationResult<SaveEnvelope> read = SaveFileStore.Read(path);
        Assert.False(read.IsSuccess);
        Assert.Equal(SaveErrorCode.ChecksumMismatch, read.ErrorCode);
    }

    [Fact]
    public void EdgeCase_GuestJournalMigration_AliasesKnowledgeWithoutLeakingFarmMemory()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds([LoreBarnGate, LoreCellarKey, AbilityDashMud]);
        catalog.AddAlias(new ContentAliasRule(SaveKind.GuestJournal, "c1", "c2", "lore.old_gate", LoreBarnGate));

        var pipeline = new SaveMigrationPipeline("c2");
        pipeline.SetTargetSchemaVersion(SaveKind.GuestJournal, 2);
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.GuestJournal,
            1,
            (payload, cat, fromC, toC, logs) =>
            {
                GuestJournalDocument doc = JsonSerializer.Deserialize<GuestJournalDocument>(payload, JsonOptions)!;
                foreach (GuestFarmDocument entry in doc.Entries)
                {
                    for (int i = 0; i < entry.Knowledge.Count; i++)
                    {
                        if (cat!.TryResolveId(SaveKind.GuestJournal, "knowledge", fromC, toC, entry.Knowledge[i], logs, out string resolved))
                        {
                            entry.Knowledge[i] = resolved;
                        }
                    }
                }
                return SaveOperationResult<string>.Success(JsonSerializer.Serialize(doc, JsonOptions));
            }));

        string v1Payload = JsonSerializer.Serialize(new GuestJournalDocument
        {
            PlayerId = GuestSteamId,
            Entries =
            [
                new GuestFarmDocument
                {
                    FarmId = HostAFarmId,
                    Knowledge = ["lore.old_gate"],
                    Abilities = [AbilityDashMud],
                    RecordedStages = [1]
                }
            ]
        }, JsonOptions);

        var source = new SaveEnvelope(
            SaveConstants.FormatId,
            SaveKind.GuestJournal,
            1,
            "c1",
            GameVersion,
            CreatedUtc,
            v1Payload).WithComputedChecksum();

        SaveOperationResult<SaveEnvelope> migrated = pipeline.Migrate(source, catalog);
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        Assert.Equal(2, migrated.Value.SchemaVersion);
        Assert.Equal("c2", migrated.Value.ContentVersion);
        Assert.Contains(LoreBarnGate, migrated.Value.Payload, StringComparison.Ordinal);
        Assert.DoesNotContain("lore.old_gate", migrated.Value.Payload, StringComparison.Ordinal);
        foreach (string forbidden in ForbiddenHostMetaTokens)
        {
            Assert.DoesNotContain(forbidden, migrated.Value.Payload, StringComparison.OrdinalIgnoreCase);
        }
    }

    private static HashSet<string> CollectPropertyNames(JsonElement element)
    {
        var names = new HashSet<string>(StringComparer.Ordinal);
        Collect(element, names);
        return names;

        static void Collect(JsonElement node, HashSet<string> acc)
        {
            if (node.ValueKind == JsonValueKind.Object)
            {
                foreach (JsonProperty prop in node.EnumerateObject())
                {
                    acc.Add(prop.Name);
                    Collect(prop.Value, acc);
                }
            }
            else if (node.ValueKind == JsonValueKind.Array)
            {
                foreach (JsonElement item in node.EnumerateArray())
                {
                    Collect(item, acc);
                }
            }
        }
    }
}
