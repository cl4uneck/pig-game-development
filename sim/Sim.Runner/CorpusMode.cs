using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading.Tasks;
using Sim.Core;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Validator;

namespace Sim.Runner;

/// <summary>
/// M4 corpus mode (--mode corpus): runs pure bot simulations for seed assignments from
/// tools/balance_corpus.py --plan-manifest, sharded by --seeds and parallelized with --jobs,
/// writing byte-deterministic JSONL records and optional v1 shard coverage reports.
/// </summary>
internal static class CorpusMode
{
    private static readonly JsonSerializerOptions JsonlJson = new()
    {
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        WriteIndented = false,
    };

    private static readonly UTF8Encoding Utf8NoBom = new(encoderShouldEmitUTF8Identifier: false);

    private sealed record CorpusAssignment(
        string AttemptId,
        ulong RunSeed,
        string BreedId,
        int Players,
        string Composition,
        string[] ControllerRoles,
        string[] TraitSet,
        string Ability,
        string BotPolicy,
        int Stage);

    private sealed record CorpusRunRecord(
        [property: JsonPropertyName("attemptId")] string AttemptId,
        [property: JsonPropertyName("runSeed")] ulong RunSeed,
        [property: JsonPropertyName("runSeedString")] string RunSeedString,
        [property: JsonPropertyName("breedId")] string BreedId,
        [property: JsonPropertyName("players")] int Players,
        [property: JsonPropertyName("composition")] string Composition,
        [property: JsonPropertyName("controllerRoles")] string[] ControllerRoles,
        [property: JsonPropertyName("traitSet")] string[] TraitSet,
        [property: JsonPropertyName("ability")] string Ability,
        [property: JsonPropertyName("botPolicy")] string BotPolicy,
        [property: JsonPropertyName("runnerPolicy")] string RunnerPolicy,
        [property: JsonPropertyName("stage")] int Stage,
        [property: JsonPropertyName("outcome")] string Outcome,
        [property: JsonPropertyName("firstRouteId")] string? FirstRouteId,
        [property: JsonPropertyName("availableRoutes")] string[] AvailableRoutes,
        [property: JsonPropertyName("attemptedRoutes")] string[] AttemptedRoutes,
        [property: JsonPropertyName("winningRouteId")] string? WinningRouteId,
        [property: JsonPropertyName("routeSwitched")] bool RouteSwitched,
        [property: JsonPropertyName("escapeTimeSeconds")] double? EscapeTimeSeconds,
        [property: JsonPropertyName("escapeDay")] int? EscapeDay,
        [property: JsonPropertyName("allSlotsEscaped")] bool AllSlotsEscaped,
        [property: JsonPropertyName("escapersCount")] int EscapersCount,
        [property: JsonPropertyName("initialLitterSize")] int InitialLitterSize,
        [property: JsonPropertyName("deathsByCause")] Dictionary<string, int> DeathsByCause,
        [property: JsonPropertyName("score")] int? Score,
        [property: JsonPropertyName("validRouteCount")] int ValidRouteCount,
        [property: JsonPropertyName("invalidLayout")] bool InvalidLayout,
        [property: JsonPropertyName("stuck")] bool Stuck,
        [property: JsonPropertyName("hashMismatch")] bool HashMismatch,
        [property: JsonPropertyName("forbiddenAction")] bool ForbiddenAction,
        [property: JsonPropertyName("ticks")] long Ticks,
        [property: JsonPropertyName("finalStateHash")] string FinalStateHash,
        [property: JsonPropertyName("layoutHash")] string LayoutHash,
        [property: JsonPropertyName("keyPoints")] string[] KeyPoints,
        [property: JsonPropertyName("errors")] string[] Errors);

    private sealed record CorpusRunOutcome(CorpusRunRecord Record, SampledRun? SampledRun);

    public static int Run(RunnerOptions options)
    {
        string manifestPath = options.ManifestPath ?? throw new ArgumentException("--mode corpus requires --manifest");
        Dictionary<ulong, CorpusAssignment> bySeed = LoadManifest(manifestPath);

        CorpusAssignment[] selected = SelectAssignments(bySeed, options);
        var executionPlans = selected
            .Select(assignment =>
            {
                string policy = ResolvePolicy(assignment.BotPolicy, options);
                BotRoster roster = BuildRoster(assignment);
                return (Assignment: assignment, Policy: policy, Roster: roster);
            })
            .ToArray();

        StageCatalog catalog = StageCatalog.Load(
            options.ContentDir,
            options.StageId,
            1,
            options.SiblingCounts[0],
            options.SiblingModel);
        LevelValidatorL1 breedValidator = CreateBreedValidator(catalog);
        Dictionary<string, int> breedWidthsMm = ReadBreedWidthsMm(catalog.ContentDir);
        Dictionary<(string ModuleId, string VariationId, string KeyPointId), string[]> exitRouteMap =
            BuildKeyPointRouteMap(catalog.Modules);

        bool collectReport = options.ReportPath is not null;
        var results = new CorpusRunOutcome[executionPlans.Length];

        Parallel.For(0, executionPlans.Length, new ParallelOptions { MaxDegreeOfParallelism = options.Jobs }, index =>
        {
            var plan = executionPlans[index];
            results[index] = RunOne(
                catalog,
                breedValidator,
                breedWidthsMm,
                exitRouteMap,
                plan.Assignment,
                plan.Policy,
                plan.Roster,
                options.Minutes,
                collectReport);
        });

        if (options.JsonlPath is not null)
        {
            WriteJsonl(options.JsonlPath, results.Select(r => r.Record));
            Console.WriteLine($"jsonl: {options.JsonlPath}");
        }

        if (options.ReportPath is not null)
        {
            SampledRun[] sampledRuns = results.Select(r => r.SampledRun!).ToArray();
            long[] allTickSamples = sampledRuns.SelectMany(r => r.TickClockTicks).ToArray();
            long totalElapsed = sampledRuns.Sum(r => r.ElapsedClockTicks);
            Performance? performance = allTickSamples.Length > 0 && totalElapsed > 0
                ? Performance.Calculate(allTickSamples, totalElapsed)
                : null;
            ulong[] seeds = selected.Select(a => a.RunSeed).ToArray();
            int maxPigs = selected.Max(a => a.Players) + catalog.Config.Siblings;

            Program.WriteReport(options.ReportPath, new
            {
                SchemaVersion = 1,
                Run = new RunBatch(
                    "game",
                    catalog.ContentVersion,
                    Program.BuildVersion(),
                    seeds,
                    options.Jobs,
                    1,
                    SimTick.Hz,
                    maxPigs,
                    Stopwatch.Frequency,
                    sampledRuns,
                    performance!),
                Network = new { Port = (int?)null, LobbyKey = (string?)null, Metrics = (object?)null },
            });
            Console.WriteLine($"report: {options.ReportPath}");
        }

        int escapes = results.Count(r => r.Record.Outcome == "escape");
        int failures = results.Count(r => r.Record.Outcome == "technical_failure");
        Console.WriteLine(FormattableString.Invariant(
            $"Sim.Runner corpus: {results.Length} seeds, jobs={options.Jobs}, escapes={escapes}, failures={failures}"));

        return failures > 0 ? T0Modes.ExitRunErrors : 0;
    }

    private static Dictionary<ulong, CorpusAssignment> LoadManifest(string manifestPath)
    {
        byte[] bytes = File.ReadAllBytes(manifestPath);
        JsonDocument doc;
        try
        {
            doc = JsonDocument.Parse(bytes);
        }
        catch (JsonException ex)
        {
            throw new ArgumentException($"Invalid manifest JSON in {manifestPath}: {ex.Message}", ex);
        }

        using (doc)
        {
            JsonElement root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
                throw new ArgumentException("Manifest root must be a JSON object");

            if (!root.TryGetProperty("schemaVersion", out JsonElement schemaVersion) ||
                schemaVersion.ValueKind != JsonValueKind.Number ||
                !schemaVersion.TryGetInt32(out int version) ||
                version != 1)
                throw new ArgumentException("Manifest schemaVersion must equal 1");

            if (!root.TryGetProperty("assignments", out JsonElement assignmentsElem) ||
                assignmentsElem.ValueKind != JsonValueKind.Array ||
                assignmentsElem.GetArrayLength() == 0)
                throw new ArgumentException("Manifest must include a non-empty assignments array (--include-assignments)");

            var bySeed = new Dictionary<ulong, CorpusAssignment>(assignmentsElem.GetArrayLength());
            int index = 0;
            foreach (JsonElement item in assignmentsElem.EnumerateArray())
            {
                if (item.ValueKind != JsonValueKind.Object)
                    throw new ArgumentException($"Manifest assignment at index {index} must be an object");

                ulong seed = ReadSeed(item, index);
                string attemptId = item.TryGetProperty("attemptId", out JsonElement attemptElem) &&
                    attemptElem.ValueKind == JsonValueKind.String &&
                    !string.IsNullOrWhiteSpace(attemptElem.GetString())
                    ? attemptElem.GetString()!
                    : FormattableString.Invariant($"seed-{seed}");

                string breedId = ReadRequiredString(item, "breedId", index);
                int players = ReadRequiredInt(item, "players", 1, T0Config.MaxPlayers, index);
                string composition = ReadRequiredString(item, "composition", index);
                if (composition is not ("same_roles" or "split_roles"))
                    throw new ArgumentException($"Manifest assignment[{index}] has invalid composition: {composition}");

                string[] roles = ReadStringArray(item, "controllerRoles", index);
                if (roles.Length != players)
                    throw new ArgumentException($"Manifest assignment[{index}] controllerRoles length ({roles.Length}) does not match players ({players})");

                string[] traitSet = ReadStringArray(item, "traitSet", index);
                if (traitSet.Length == 0)
                    throw new ArgumentException($"Manifest assignment[{index}] traitSet must not be empty");

                string ability = ReadRequiredString(item, "ability", index);
                string botPolicy = item.TryGetProperty("botPolicy", out JsonElement policyElem) &&
                    policyElem.ValueKind == JsonValueKind.String &&
                    !string.IsNullOrWhiteSpace(policyElem.GetString())
                    ? policyElem.GetString()!
                    : "exploring";

                int stage = 1;
                if (item.TryGetProperty("profile", out JsonElement profileElem))
                {
                    if (profileElem.ValueKind != JsonValueKind.Object)
                        throw new ArgumentException($"Manifest assignment[{index}] profile must be an object");
                    if (profileElem.TryGetProperty("stage", out JsonElement stageElem))
                    {
                        if (stageElem.ValueKind != JsonValueKind.Number || !stageElem.TryGetInt32(out stage) ||
                            stage < RunScoringCalculator.MinStage || stage > RunScoringCalculator.MaxStage)
                            throw new ArgumentException($"Manifest assignment[{index}] profile.stage must be 1..4");
                    }
                }

                if (!bySeed.TryAdd(seed, new CorpusAssignment(
                    attemptId, seed, breedId, players, composition, roles, traitSet, ability, botPolicy, stage)))
                    throw new ArgumentException($"Duplicate runSeed {seed} in manifest");

                index++;
            }

            return bySeed;
        }
    }

    private static ulong ReadSeed(JsonElement item, int index)
    {
        if (!item.TryGetProperty("runSeed", out JsonElement seedElem) ||
            seedElem.ValueKind != JsonValueKind.Number ||
            !seedElem.TryGetUInt64(out ulong seed))
            throw new ArgumentException($"Manifest assignment[{index}] requires unsigned 64-bit integer runSeed");

        if (item.TryGetProperty("runSeedString", out JsonElement seedStrElem))
        {
            if (seedStrElem.ValueKind != JsonValueKind.String ||
                !ulong.TryParse(seedStrElem.GetString(), NumberStyles.None, CultureInfo.InvariantCulture, out ulong parsed) ||
                parsed != seed)
                throw new ArgumentException($"Manifest assignment[{index}] runSeedString does not match runSeed");
        }

        return seed;
    }

    private static string ReadRequiredString(JsonElement item, string property, int index)
    {
        if (!item.TryGetProperty(property, out JsonElement elem) ||
            elem.ValueKind != JsonValueKind.String ||
            string.IsNullOrWhiteSpace(elem.GetString()))
            throw new ArgumentException($"Manifest assignment[{index}] requires non-empty string {property}");
        return elem.GetString()!;
    }

    private static int ReadRequiredInt(JsonElement item, string property, int min, int max, int index)
    {
        if (!item.TryGetProperty(property, out JsonElement elem) ||
            elem.ValueKind != JsonValueKind.Number ||
            !elem.TryGetInt32(out int value) ||
            value < min ||
            value > max)
            throw new ArgumentException($"Manifest assignment[{index}] requires integer {property} in {min}..{max}");
        return value;
    }

    private static string[] ReadStringArray(JsonElement item, string property, int index)
    {
        if (!item.TryGetProperty(property, out JsonElement elem) || elem.ValueKind != JsonValueKind.Array)
            throw new ArgumentException($"Manifest assignment[{index}] requires string array {property}");

        var list = new List<string>(elem.GetArrayLength());
        foreach (JsonElement entry in elem.EnumerateArray())
        {
            if (entry.ValueKind != JsonValueKind.String || string.IsNullOrWhiteSpace(entry.GetString()))
                throw new ArgumentException($"Manifest assignment[{index}] {property} contains non-string or blank value");
            list.Add(entry.GetString()!);
        }
        return list.ToArray();
    }

    private static CorpusAssignment[] SelectAssignments(Dictionary<ulong, CorpusAssignment> bySeed, RunnerOptions options)
    {
        if (!options.HasExplicitSeeds)
            return bySeed.Values.OrderBy(a => a.RunSeed).ToArray();

        var selected = new CorpusAssignment[options.Seeds.Length];
        for (int i = 0; i < options.Seeds.Length; i++)
        {
            ulong seed = options.Seeds[i];
            if (!bySeed.TryGetValue(seed, out CorpusAssignment? assignment))
                throw new ArgumentException($"Seed {seed} from --seeds is not present in manifest");
            selected[i] = assignment;
        }
        return selected;
    }

    private static string ResolvePolicy(string manifestPolicy, RunnerOptions options)
    {
        if (options.HasExplicitPolicy)
            return options.Policy;

        return manifestPolicy switch
        {
            "exploring" => T0Bot.Route,
            T0Bot.Route => T0Bot.Route,
            T0Bot.Forage => T0Bot.Forage,
            T0Bot.Wander => T0Bot.Wander,
            T0Bot.Idle => T0Bot.Idle,
            _ => throw new ArgumentException($"Unsupported manifest botPolicy: {manifestPolicy}"),
        };
    }

    private static BotRoster BuildRoster(CorpusAssignment assignment)
    {
        var slots = new BotSlot[assignment.Players];
        for (int i = 0; i < assignment.Players; i++)
            slots[i] = new BotSlot(assignment.BreedId, assignment.TraitSet, assignment.Ability, assignment.ControllerRoles[i]);
        return new BotRoster(slots);
    }

    private static LevelValidatorL1 CreateBreedValidator(StageCatalog catalog)
    {
        JsonElement minRoutesDoc = JsonSerializer.Deserialize<JsonElement>(
            File.ReadAllBytes(Path.Combine(catalog.ContentDir, "tunables", "layout", "min_routes_per_breed.json")));
        int minRoutes = (int)minRoutesDoc.GetProperty("value").GetDouble();
        var rules = new ValidatorRules(
            minRoutes,
            ["tag.passage.crowd", "tag.passage.electric_fence"],
            [],
            ["spawn", "exit"],
            requireSizeClassExclusiveRoute: false);
        return new LevelValidatorL1(catalog.Skeleton, catalog.Modules, rules);
    }

    private static Dictionary<string, int> ReadBreedWidthsMm(string contentDir)
    {
        int ReadWidth(string name)
        {
            JsonElement doc = JsonSerializer.Deserialize<JsonElement>(
                File.ReadAllBytes(Path.Combine(contentDir, "tunables", "breed", name + "_capsule_width_m.json")));
            return (int)Math.Round(doc.GetProperty("value").GetDouble() * 1000);
        }

        int largeWidth = ReadWidth("large_white");
        int smallWidth = ReadWidth("pot_bellied");
        return new Dictionary<string, int>(StringComparer.Ordinal)
        {
            ["breed.large_white"] = largeWidth,
            ["breed.mangalica"] = largeWidth,
            ["breed.landrace"] = largeWidth,
            ["breed.pot_bellied"] = smallWidth,
        };
    }

    private static TraversalProfile ProfileForBreed(string breedId, Dictionary<string, int> widthsMm)
    {
        int width = widthsMm.TryGetValue(breedId, out int w) ? w : widthsMm["breed.large_white"];
        return breedId switch
        {
            "breed.large_white" => new TraversalProfile(
                breedId, "large", width, 0, ["tag.passage.latch", "tag.passage.soft_ground", "tag.passage.high_threshold"]),
            "breed.mangalica" => new TraversalProfile(
                breedId, "large", width, 0, ["tag.passage.soft_ground", "tag.passage.high_threshold"]),
            "breed.pot_bellied" => new TraversalProfile(
                breedId, "small", width, 0, ["tag.passage.narrow_gap", "tag.passage.soft_ground", "tag.passage.high_threshold"]),
            _ => new TraversalProfile(
                breedId, "medium", width, 0, ["tag.passage.soft_ground", "tag.passage.high_threshold"]),
        };
    }

    private static Dictionary<(string ModuleId, string VariationId, string KeyPointId), string[]> BuildKeyPointRouteMap(
        ModuleDef[] modules)
    {
        var map = new Dictionary<(string, string, string), string[]>();
        foreach (ModuleDef module in modules)
        {
            foreach (VariationDef variation in module.Variations)
            {
                foreach (KeyPointDef kp in variation.KeyPoints)
                {
                    string[] routes = variation.Edges
                        .Where(e => e.From == kp.NodeId || e.To == kp.NodeId)
                        .SelectMany(e => e.RouteIds)
                        .Distinct(StringComparer.Ordinal)
                        .OrderBy(r => r, StringComparer.Ordinal)
                        .ToArray();
                    map[(module.Id, variation.VariationId, kp.Id)] = routes;
                }
            }
        }
        return map;
    }

    private static string? ResolveKeyPointRouteId(
        LayoutDescriptor layout,
        string fullKeyPointId,
        Dictionary<(string ModuleId, string VariationId, string KeyPointId), string[]> exitRouteMap)
    {
        int dot = fullKeyPointId.IndexOf('.');
        if (dot <= 0 || dot >= fullKeyPointId.Length - 1)
            return null;
        string slotId = fullKeyPointId[..dot];
        string kpId = fullKeyPointId[(dot + 1)..];
        SlotPlacement? placement = layout.Slots.FirstOrDefault(s => s.SlotId == slotId);
        if (placement is null)
            return null;
        return exitRouteMap.TryGetValue((placement.ModuleId, placement.VariationId, kpId), out string[]? routes) &&
               routes.Length > 0
            ? routes[0]
            : null;
    }

    private static CorpusRunOutcome RunOne(
        StageCatalog catalog,
        LevelValidatorL1 breedValidator,
        Dictionary<string, int> breedWidthsMm,
        Dictionary<(string ModuleId, string VariationId, string KeyPointId), string[]> exitRouteMap,
        CorpusAssignment assignment,
        string botPolicy,
        BotRoster roster,
        int minutes,
        bool collectReport)
    {
        var baseConfig = catalog.Config;
        var config = new T0Config(
            players: assignment.Players,
            siblings: baseConfig.Siblings,
            model: baseConfig.Model,
            moveSpeedMps: baseConfig.MoveSpeedMmPerTick * SimTick.Hz / 1000f,
            feedGainKg: baseConfig.FeedGainKg,
            offscreenGrowthFactor: baseConfig.OffscreenGrowthFactor,
            eatCooldownTicks: baseConfig.EatCooldownTicks,
            startWeightKg: baseConfig.StartWeightKg,
            roster: roster);

        var session = new T0Session([catalog.Stage], config);
        session.SetSeed(assignment.RunSeed);

        var errors = new List<string>();
        T0World world;
        LayoutDescriptor layout;
        try
        {
            world = session.Load(catalog.Stage.StageId);
            layout = session.Layout!;
        }
        catch (Exception ex)
        {
            errors.Add($"{ex.GetType().Name}: {ex.Message}");
            var failRecord = new CorpusRunRecord(
                assignment.AttemptId,
                assignment.RunSeed,
                assignment.RunSeed.ToString(CultureInfo.InvariantCulture),
                assignment.BreedId,
                assignment.Players,
                assignment.Composition,
                assignment.ControllerRoles,
                assignment.TraitSet,
                assignment.Ability,
                assignment.BotPolicy,
                botPolicy,
                assignment.Stage,
                "technical_failure",
                null,
                [],
                [],
                null,
                false,
                null,
                null,
                false,
                0,
                config.Players + config.Siblings,
                new Dictionary<string, int>(),
                null,
                0,
                true,
                false,
                false,
                false,
                0,
                "0000000000000000",
                "0000000000000000",
                [],
                errors.ToArray());

            SampledRun? failedSampled = collectReport
                ? new SampledRun(assignment.RunSeed, 1, 0, [], [], 0, null!)
                {
                    Outcome = "technical_failure",
                    Route = [],
                    Errors = errors.ToArray(),
                }
                : null;
            return new CorpusRunOutcome(failRecord, failedSampled);
        }

        for (int slot = 1; slot <= assignment.Players; slot++)
            session.Bot(slot, botPolicy);

        TraversalProfile breedProfile = ProfileForBreed(assignment.BreedId, breedWidthsMm);
        ValidationContext baseContext = ((T0LevelValidator)catalog.Stage.Validator).ContextFor(layout);
        TraversalProfile[] allProfiles = baseContext.Profiles
            .Where(p => !string.Equals(p.Id, breedProfile.Id, StringComparison.Ordinal))
            .Prepend(breedProfile)
            .ToArray();
        var breedContext = new ValidationContext(allProfiles, baseContext.ClosedEdges, baseContext.BlockedTags, baseContext.CountermeasureSlots);
        ValidationReport l1Report = breedValidator.Validate(layout, breedContext);
        ProfileRoutes? profileRoutes = l1Report.Profiles.FirstOrDefault(p => p.ProfileId == breedProfile.Id);
        string[] availableRoutes = profileRoutes is null
            ? []
            : profileRoutes.MandatoryRoutes
                .Concat(profileRoutes.OptionalRoutes)
                .Distinct(StringComparer.Ordinal)
                .OrderBy(r => r, StringComparer.Ordinal)
                .ToArray();
        int validRouteCount = profileRoutes?.MandatoryRoutes.Count ?? 0;
        bool invalidLayout = !l1Report.Passed || profileRoutes is null || !profileRoutes.ReachesExit;
        if (invalidLayout)
        {
            foreach (ValidationIssue issue in l1Report.Issues)
                errors.Add($"l1:{issue.Code}:{issue.Subject}");
        }

        int maxTicks = minutes * 60 * SimTick.Hz;
        long[]? samples = collectReport ? new long[maxTicks] : null;
        var hashes = collectReport ? new List<StateHash> { StateHash.Create(0, world.StateHash()) } : null;

        int done = 0;
        long runStart = collectReport ? Stopwatch.GetTimestamp() : 0;
        try
        {
            for (; done < maxTicks; done++)
            {
                if (collectReport)
                {
                    long tickStart = Stopwatch.GetTimestamp();
                    world.Step();
                    samples![done] = Stopwatch.GetTimestamp() - tickStart;
                    if (world.Tick % (60 * SimTick.Hz) == 0)
                        hashes!.Add(StateHash.Create((int)world.Tick, world.StateHash()));
                }
                else
                {
                    world.Step();
                }

                if (world.Escaped)
                {
                    done++;
                    if (collectReport && world.Tick % (60 * SimTick.Hz) != 0)
                        hashes!.Add(StateHash.Create((int)world.Tick, world.StateHash()));
                    break;
                }
            }
        }
        catch (Exception ex) when (ex is InvalidOperationException or ArgumentException or IndexOutOfRangeException)
        {
            errors.Add($"tick {world.Tick}: {ex.GetType().Name}: {ex.Message}");
        }
        long elapsed = collectReport ? Math.Max(1L, Stopwatch.GetTimestamp() - runStart) : 0;

        bool stuck = world.UnreachableGoals > 0;
        if (stuck)
            errors.Add(FormattableString.Invariant($"unreachable_goals={world.UnreachableGoals}"));

        string outcome = errors.Count > 0 || invalidLayout || stuck
            ? "technical_failure"
            : world.Escaped
                ? "escape"
                : "game_limit";

        string? reachedExitKeyPoint = world.Route.LastOrDefault(kpId =>
            world.Map.Exits.Any(exit => exit.Id == kpId));
        string? plannedExitRouteId = world.Map.Exits.Count > 0
            ? ResolveKeyPointRouteId(layout, world.Map.Exits[0].Id, exitRouteMap)
            : null;
        string? reachedExitRouteId = reachedExitKeyPoint is not null
            ? ResolveKeyPointRouteId(layout, reachedExitKeyPoint, exitRouteMap)
            : null;

        string? firstRouteId = reachedExitRouteId ?? (botPolicy == T0Bot.Route && world.Tick > 0 ? plannedExitRouteId : null);
        string[] attemptedRoutes = firstRouteId is not null ? [firstRouteId] : [];
        string? winningRouteId = outcome == "escape" ? (reachedExitRouteId ?? firstRouteId) : null;

        double? escapeTimeSeconds = outcome == "escape"
            ? Math.Round((double)world.Tick / SimTick.Hz, 6)
            : null;
        int? escapeDay = outcome == "escape" ? 1 : null;

        int escapersCount = outcome == "escape"
            ? Math.Max(1, world.Pigs.Count(p => p.IsPlayer && world.Map.KeyPointAt(p.X, p.Z)?.Type == "exit"))
            : 0;
        bool allSlotsEscaped = outcome == "escape" && escapersCount >= assignment.Players;

        int? score = outcome switch
        {
            "escape" => ((T0Bot)world.GetController(1)!).Score(RunOutcome.Escape, assignment.Stage).RoundedScore,
            "game_limit" => ((T0Bot)world.GetController(1)!).Score(RunOutcome.Death, assignment.Stage).RoundedScore,
            _ => null,
        };

        var record = new CorpusRunRecord(
            assignment.AttemptId,
            assignment.RunSeed,
            assignment.RunSeed.ToString(CultureInfo.InvariantCulture),
            assignment.BreedId,
            assignment.Players,
            assignment.Composition,
            assignment.ControllerRoles,
            assignment.TraitSet,
            assignment.Ability,
            assignment.BotPolicy,
            botPolicy,
            assignment.Stage,
            outcome,
            firstRouteId,
            availableRoutes,
            attemptedRoutes,
            winningRouteId,
            RouteSwitched: false,
            escapeTimeSeconds,
            escapeDay,
            allSlotsEscaped,
            escapersCount,
            config.Players + config.Siblings,
            new Dictionary<string, int>(),
            score,
            validRouteCount,
            invalidLayout,
            stuck,
            HashMismatch: false,
            ForbiddenAction: false,
            world.Tick,
            world.StateHash().ToString("x16", CultureInfo.InvariantCulture),
            world.Map.LayoutHash.ToString("x16", CultureInfo.InvariantCulture),
            world.Route.ToArray(),
            errors.ToArray());

        SampledRun? sampled = null;
        if (collectReport)
        {
            long[] measured = done == maxTicks ? samples! : samples![..done];
            // Ensure elapsed >= sum(measured) for report.schema.json / recount.py invariants.
            long measuredSum = measured.Sum();
            long safeElapsed = done == 0 ? 0 : Math.Max(elapsed, measuredSum > 0 ? measuredSum : 1L);
            sampled = new SampledRun(
                assignment.RunSeed,
                1,
                done,
                hashes!.ToArray(),
                measured,
                safeElapsed,
                done == 0 ? null! : Performance.Calculate(measured, safeElapsed))
            {
                Outcome = outcome,
                Route = world.Route.ToArray(),
                Errors = errors.ToArray(),
            };
        }

        return new CorpusRunOutcome(record, sampled);
    }

    private static void WriteJsonl(string path, IEnumerable<CorpusRunRecord> records)
    {
        path = Path.GetFullPath(path);
        string directory = Path.GetDirectoryName(path)!;
        Directory.CreateDirectory(directory);
        string temporary = Path.Combine(directory, $".sim-corpus-{Guid.NewGuid():N}.tmp");

        try
        {
            using (var writer = new StreamWriter(
                new FileStream(temporary, FileMode.CreateNew, FileAccess.Write),
                Utf8NoBom))
            {
                writer.NewLine = "\n";
                foreach (CorpusRunRecord record in records)
                {
                    writer.WriteLine(JsonSerializer.Serialize(record, JsonlJson));
                }
            }
            File.Move(temporary, path, overwrite: true);
        }
        finally
        {
            File.Delete(temporary);
        }
    }
}
