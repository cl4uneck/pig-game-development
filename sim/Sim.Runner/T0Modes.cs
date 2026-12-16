using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using Sim.Core;
using Sim.Core.Bots;
using Sim.Core.LevelGen;

namespace Sim.Runner;

/// <summary>
/// T0 modes of the runner (roadmap 2.2, ADR-004, ADR-008): raw layout generation report, 15-minute rewind
/// with bots, and the cost of the two sibling models. Exit codes: 0 pass, 3 repeats disagree, 4 run errors.
/// </summary>
internal static class T0Modes
{
    internal const int ExitNondeterministic = 3;
    internal const int ExitRunErrors = 4;

    // ---------------------------------------------------------------- levelgen

    private sealed record LevelGenRun(
        ulong Seed, int RepeatIndex, string? LayoutSha256, int Attempts, bool UsedReserve, string[] Rejections,
        string Verdict, double ElapsedMs, string? VariationVector, JsonElement? Descriptor);

    private static int B9Report(StageCatalog catalog, RunnerOptions options)
    {
        ulong seed = options.Seeds.Single();
        var stage = catalog.Stage;
        var first = stage.Generate(seed).Layout;
        var second = catalog.SecondRun(seed, true);
        var control = catalog.SecondRun(seed, false);

        JsonNode Descriptor(LayoutDescriptor layout, string? appliedId)
        {
            var descriptor = JsonNode.Parse(layout.CanonicalBytes())!;
            if (appliedId != null)
            {
                var slot = ((T0LevelValidator)stage.Validator).ContextFor(layout).CountermeasureSlots.Single();
                descriptor["conditions"]!.AsArray().Add(new { id = appliedId, @params = new { slotId = slot.SlotId } });
            }
            return descriptor;
        }

        bool Route(int players)
        {
            var session = new T0Session([stage], catalog.Config.With(players: players));
            var world = session.Load(second.Layout);
            for (int slot = 1; slot <= players; slot++) session.Bot(slot, T0Bot.Route);
            world.Step(options.Minutes * 60 * SimTick.Hz);
            return world.Escaped && world.UnreachableGoals == 0;
        }

        var report = new
        {
            descriptors = new[] { Descriptor(first, null), Descriptor(second.Layout, second.AppliedId) },
            memory = new { escape_tag = second.Ledger.Observations.Single().EscapeTag, runNumber = second.Ledger.NextRunOrdinal },
            controlRun = Descriptor(control.Layout, control.AppliedId),
            validators = new { l1 = stage.Validator.Validate(second.Layout) == null, l3_solo = Route(1), l3_coop = Route(2) },
        };
        Program.WriteReport(options.SummaryPath!, JsonSerializer.SerializeToElement(report));
        return 0;
    }

    public static int LevelGen(RunnerOptions options)
    {
        if (options.ReportPath is not null)
            throw new ArgumentException("--mode levelgen writes its raw report with --summary, not --report");
        StageCatalog catalog = StageCatalog.Load(options.ContentDir, options.StageId, options.Players, 0, SiblingModel.Accumulator);
        if (options.B9) return B9Report(catalog, options);
        T0Stage stage = catalog.Stage;
        var runs = new LevelGenRun[options.Seeds.Length * options.Repeat];

        var wall = Stopwatch.StartNew();
        Parallel.For(0, runs.Length, new ParallelOptions { MaxDegreeOfParallelism = options.Jobs }, index =>
        {
            ulong seed = options.Seeds[index / options.Repeat];
            int repeatIndex = index % options.Repeat + 1;
            var rejections = new List<string>();
            long start = Stopwatch.GetTimestamp();
            LayoutRejection? Validate(LayoutDescriptor candidate)
            {
                LayoutRejection? r = stage.Validator.Validate(candidate);
                if (r != null) rejections.Add(r.SlotId is null ? r.Reason : $"{r.SlotId}: {r.Reason}");
                return r;
            }

            LayoutDescriptor layout;
            int attempts;
            bool reserve;
            try
            {
                (layout, attempts, reserve) = stage.Generator.Generate(seed, stage.ContextHash, Validate);
            }
            catch (LayoutGenerationException error)
            {
                // Generate calls Validate once per attempt, including the rejected reserve.
                runs[index] = new LevelGenRun(seed, repeatIndex, null, rejections.Count, true, rejections.ToArray(),
                    "fail: " + error.Message, Stopwatch.GetElapsedTime(start).TotalMilliseconds, null, null);
                return;
            }

            double elapsedMs = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
            LayoutRejection? final = stage.Validator.Validate(layout);
            if (final != null)
            {
                runs[index] = new LevelGenRun(seed, repeatIndex, null, attempts, reserve, rejections.ToArray(),
                    "fail: " + final.Reason, elapsedMs, null, null);
                return;
            }
            byte[] bytes = layout.CanonicalBytes();
            runs[index] = new LevelGenRun(seed, repeatIndex, Convert.ToHexStringLower(SHA256.HashData(bytes)),
                attempts, reserve, rejections.ToArray(), "pass", elapsedMs,
                string.Join('|', layout.Slots.Select(s => $"{s.SlotId}={s.ModuleId}/{s.VariationId}/{s.Rotation}")),
                JsonSerializer.Deserialize<JsonElement>(bytes));
        });
        wall.Stop();

        // A partial batch has no digest. GroupBy preserves repeat order and seed order within each group.
        string?[] digests = runs.GroupBy(r => r.RepeatIndex).Select(batch =>
            batch.Any(r => r.LayoutSha256 is null) ? null :
                DigestOfHashes(batch.Select(r => Convert.FromHexString(r.LayoutSha256!)))).ToArray();
        var mismatched = runs.GroupBy(r => r.Seed).Where(g => g.Select(r => r.LayoutSha256).Distinct().Count() > 1)
            .Select(g => g.Key).ToArray();
        int failed = runs.Count(r => r.Verdict != "pass");
        bool identical = failed == 0 && mismatched.Length == 0 && digests.Distinct().Count() == 1;

        WriteSummary(options, new
        {
            Schema = "sim-runner.levelgen-report.v1",
            Mode = "levelgen",
            Environment = EnvironmentInfo(options),
            GeneratorVersion = LayoutDescriptor.GeneratorVersion,
            catalog.ContentVersion,
            GenerationContext = new { Json = catalog.ContextJson, Sha256 = stage.ContextHash },
            stage.StageId,
            catalog.SkeletonId,
            Validator = stage.Validator.Name,
            SeedCount = options.Seeds.Length,
            FirstSeed = options.Seeds[0],
            LastSeed = options.Seeds[^1],
            options.Repeat,
            options.Jobs,
            WallClockS = wall.Elapsed.TotalSeconds,
            Determinism = new
            {
                RepeatsIdentical = identical,
                BatchDigestAlgorithm = "sha256(concat(sha256(canonical descriptor bytes)) in seed order)",
                BatchDigests = digests,
                MismatchedSeeds = mismatched,
            },
            UniqueVariationVectors = runs.Where(r => r.RepeatIndex == 1 && r.Verdict == "pass").Select(r => r.VariationVector).Distinct().Count(),
            ReserveUsed = runs.Count(r => r.UsedReserve),
            Rerolls = runs.Sum(r => r.Attempts - 1),
            Failed = failed,
            Runs = runs,
        });

        Console.WriteLine(FormattableString.Invariant(
            $"Sim.Runner levelgen: {options.Seeds.Length} seeds × {options.Repeat}, jobs={options.Jobs}, wall={wall.Elapsed.TotalSeconds:F3} s, validator={stage.Validator.Name}"));
        Console.WriteLine($"batch_digest={digests[0] ?? "null"} repeats_identical={identical} failed={failed} reserve={runs.Count(r => r.UsedReserve)}");
        return failed > 0 ? ExitRunErrors : !identical ? ExitNondeterministic : 0;
    }

    // ---------------------------------------------------------------- rewind

    internal sealed record RewindResult(SampledRun Run, string FinalHash, int StateBytes, float PlayerWeightKg,
        float SiblingMeanWeightKg, int SiblingMeals, long SiblingMovedMm, int UnreachableGoals, int RejectedCommands);

    /// <summary>One seeded rewind: load the stage, put the policy bot on every player slot, run the minutes.</summary>
    internal static RewindResult RunRewind(StageCatalog catalog, T0Config config, string policy, ulong seed, int repeatIndex, int minutes)
    {
        int ticks = minutes * 60 * SimTick.Hz;
        var samples = new long[ticks];
        var hashes = new List<StateHash>();
        var errors = new List<string>();
        var session = new T0Session([catalog.Stage], config);
        session.SetSeed(seed);
        T0World world = session.Load(catalog.Stage.StageId);
        for (int slot = 1; slot <= config.Players; slot++) session.Bot(slot, policy);
        hashes.Add(StateHash.Create(0, world.StateHash()));

        int done = 0;
        long runStart = Stopwatch.GetTimestamp();
        try
        {
            for (; done < ticks; done++)
            {
                long tickStart = Stopwatch.GetTimestamp();
                world.Step();
                samples[done] = Stopwatch.GetTimestamp() - tickStart;
                if (world.Tick % (60 * SimTick.Hz) == 0)
                    hashes.Add(StateHash.Create((int)world.Tick, world.StateHash()));
            }
        }
        catch (Exception error) when (error is InvalidOperationException or ArgumentException or IndexOutOfRangeException)
        {
            errors.Add($"tick {world.Tick}: {error.GetType().Name}: {error.Message}");
        }
        long elapsed = Stopwatch.GetTimestamp() - runStart;
        if (world.UnreachableGoals > 0) errors.Add($"unreachable_goals={world.UnreachableGoals}");

        long[] measured = done == ticks ? samples : samples[..done];
        string outcome = errors.Count > 0 && done < ticks ? "error" : world.Escaped ? "escaped" : "completed";
        var run = new SampledRun(seed, repeatIndex, done, hashes.ToArray(), measured, done == 0 ? 0 : elapsed,
            done == 0 ? null! : Performance.Calculate(measured, elapsed))
        {
            Outcome = outcome,
            Route = world.Route.ToArray(),
            Errors = errors.ToArray(),
        };
        var siblings = world.Pigs.Where(p => !p.IsPlayer).ToArray();
        return new RewindResult(run, hashes[^1].Hash, world.ExportState().Length, world.Pigs[0].WeightKg,
            siblings.Length == 0 ? 0 : siblings.Average(p => p.WeightKg), siblings.Sum(p => p.Meals),
            siblings.Sum(p => p.MovedMm), world.UnreachableGoals, world.RejectedCommands);
    }

    private static (RewindResult[] Results, double WallSeconds) RunBatch(StageCatalog catalog, T0Config config, RunnerOptions options)
    {
        var results = new RewindResult[options.Seeds.Length * options.Repeat];
        RunRewind(catalog, config, options.Policy, 0, 1, 1); // JIT warm-up outside the measurement.
        var wall = Stopwatch.StartNew();
        Parallel.For(0, results.Length, new ParallelOptions { MaxDegreeOfParallelism = options.Jobs }, index =>
            results[index] = RunRewind(catalog, config, options.Policy, options.Seeds[index / options.Repeat],
                index % options.Repeat + 1, options.Minutes));
        wall.Stop();
        return (results, wall.Elapsed.TotalSeconds);
    }

    private static object Determinism(RewindResult[] results, int repeat, out bool identical)
    {
        string[] digests = Enumerable.Range(1, repeat).Select(r => BatchDigest(results.Where(x => x.Run.RepeatIndex == r)
            .Select(x => Encoding.ASCII.GetBytes(string.Join(',', x.Run.StateHashes.Select(h => $"{h.Tick}:{h.Hash}")))))).ToArray();
        ulong[] mismatched = results.GroupBy(r => r.Run.Seed)
            .Where(g => g.Select(r => string.Join(',', r.Run.StateHashes.Select(h => h.Hash))).Distinct().Count() > 1)
            .Select(g => g.Key).ToArray();
        identical = mismatched.Length == 0 && digests.Distinct().Count() == 1;
        return new
        {
            RepeatsIdentical = identical,
            BatchDigestAlgorithm = "sha256(concat(sha256(\"tick:hash,...\" of every checkpoint)) in seed order)",
            BatchDigests = digests,
            MismatchedSeeds = mismatched,
        };
    }

    public static int Rewind(RunnerOptions options)
    {
        StageCatalog catalog = StageCatalog.Load(options.ContentDir, options.StageId, options.Players,
            options.SiblingCounts[0], options.SiblingModel);
        (RewindResult[] results, double wallSeconds) = RunBatch(catalog, catalog.Config, options);
        SampledRun[] runs = results.Select(r => r.Run).ToArray();
        Performance performance = Performance.Calculate(runs.SelectMany(r => r.TickClockTicks), runs.Sum(r => r.ElapsedClockTicks));
        object determinism = Determinism(results, options.Repeat, out bool identical);
        int errorRuns = runs.Count(r => r.Errors.Length > 0);

        if (options.ReportPath is not null)
        {
            Program.WriteReport(options.ReportPath, new
            {
                SchemaVersion = 1,
                Run = new RunBatch("game", catalog.ContentVersion, Program.BuildVersion(), options.Seeds, options.Jobs,
                    options.Repeat, SimTick.Hz, catalog.Config.Players + catalog.Config.Siblings, Stopwatch.Frequency, runs, performance),
                Network = new { Port = (int?)null, LobbyKey = (string?)null, Metrics = (object?)null },
            });
            Console.WriteLine($"report: {options.ReportPath}");
        }

        WriteSummary(options, new
        {
            Schema = "sim-runner.t0-summary.v1",
            Mode = "rewind",
            Environment = EnvironmentInfo(options),
            catalog.ContentVersion,
            GenerationContext = new { Json = catalog.ContextJson, Sha256 = catalog.Stage.ContextHash },
            catalog.Stage.StageId,
            Validator = catalog.Stage.Validator.Name,
            Config = ConfigInfo(catalog.Config, options),
            SeedCount = options.Seeds.Length,
            FirstSeed = options.Seeds[0],
            LastSeed = options.Seeds[^1],
            options.Repeat,
            options.Jobs,
            TicksPerRun = options.Minutes * 60 * SimTick.Hz,
            TotalTicks = runs.Sum(r => (long)r.Ticks),
            WallClockS = wallSeconds,
            Performance = performance,
            Determinism = determinism,
            Outcomes = runs.GroupBy(r => r.Outcome).OrderBy(g => g.Key, StringComparer.Ordinal).ToDictionary(g => g.Key, g => g.Count()),
            ErrorRuns = errorRuns,
            StateBytes = new { Min = results.Min(r => r.StateBytes), Max = results.Max(r => r.StateBytes), Mean = results.Average(r => r.StateBytes) },
            Runs = results.Select(r => new
            {
                r.Run.Seed, r.Run.RepeatIndex, r.Run.Outcome, r.FinalHash, r.Run.Route, r.Run.Errors, r.StateBytes,
                r.PlayerWeightKg, r.SiblingMeanWeightKg, r.SiblingMeals, r.Run.Performance,
            }),
        });

        Console.WriteLine(FormattableString.Invariant(
            $"Sim.Runner rewind: {options.Seeds.Length} seeds × {options.Repeat}, {options.Minutes} min ({options.Minutes * 60 * SimTick.Hz} ticks), jobs={options.Jobs}, wall={wallSeconds:F3} s"));
        Console.WriteLine(FormattableString.Invariant(
            $"players={catalog.Config.Players} siblings={catalog.Config.Siblings} model={ModelName(catalog.Config.Model)} policy={options.Policy} repeats_identical={identical} error_runs={errorRuns}"));
        Console.WriteLine(FormattableString.Invariant(
            $"p50_ms={performance.P50Ms:F6} p95_ms={performance.P95Ms:F6} ticks_per_sec={performance.TicksPerSec:F0} realtime_factor={performance.RealtimeFactor:F0}x"));
        return !identical ? ExitNondeterministic : errorRuns > 0 ? ExitRunErrors : 0;
    }

    // ---------------------------------------------------------------- siblings

    public static int Siblings(RunnerOptions options)
    {
        if (options.ReportPath is not null)
            throw new ArgumentException("--mode siblings writes its comparison with --summary, not --report");
        StageCatalog catalog = StageCatalog.Load(options.ContentDir, options.StageId, options.Players, 0, SiblingModel.Accumulator);
        var rows = new List<object>();
        bool allIdentical = true;
        int errorRuns = 0;
        var baseline = new Dictionary<SiblingModel, double>();
        Console.WriteLine(FormattableString.Invariant(
            $"Sim.Runner siblings: {options.Seeds.Length} seeds × {options.Repeat}, {options.Minutes} min, jobs={options.Jobs}, policy={options.Policy}"));
        Console.WriteLine("model        siblings  p50_ms    p95_ms    ticks/s     state_B  B/sibling  sib_kg  wall_s");

        foreach (int count in options.SiblingCounts.Prepend(0).Distinct())
        {
            foreach (SiblingModel model in new[] { SiblingModel.Accumulator, SiblingModel.FullSimulation })
            {
                T0Config config = catalog.Config.With(siblings: count, model: model);
                (RewindResult[] results, double wall) = RunBatch(catalog, config, options);
                SampledRun[] runs = results.Select(r => r.Run).ToArray();
                Performance perf = Performance.Calculate(runs.SelectMany(r => r.TickClockTicks), runs.Sum(r => r.ElapsedClockTicks));
                Determinism(results, options.Repeat, out bool identical);
                allIdentical &= identical;
                errorRuns += runs.Count(r => r.Errors.Length > 0);
                double bytes = results.Average(r => r.StateBytes);
                if (count == 0) baseline[model] = bytes;
                double perSibling = count == 0 ? 0 : (bytes - baseline[model]) / count;
                double siblingKg = results.Average(r => r.SiblingMeanWeightKg);
                rows.Add(new
                {
                    Model = ModelName(model),
                    Siblings = count,
                    Performance = perf,
                    MeanTickUs = runs.Sum(r => r.ElapsedClockTicks) * 1e6 / Stopwatch.Frequency / runs.Sum(r => (long)r.Ticks),
                    WallClockS = wall,
                    StateBytesMean = bytes,
                    StateBytesPerSibling = perSibling,
                    SiblingMeanWeightKg = siblingKg,
                    PlayerMeanWeightKg = results.Average(r => r.PlayerWeightKg),
                    SiblingMealsMean = results.Average(r => r.SiblingMeals),
                    SiblingMovedMmMean = results.Average(r => r.SiblingMovedMm),
                    RepeatsIdentical = identical,
                    Hashes = results.Where(r => r.Run.RepeatIndex == 1).Select(r => new { r.Run.Seed, r.FinalHash }),
                });
                Console.WriteLine(FormattableString.Invariant(
                    $"{ModelName(model),-12} {count,8}  {perf.P50Ms,8:F5}  {perf.P95Ms,8:F5}  {perf.TicksPerSec,10:F0}  {bytes,7:F0}  {perSibling,9:F1}  {siblingKg,6:F2}  {wall,6:F2}"));
            }
        }

        WriteSummary(options, new
        {
            Schema = "sim-runner.sibling-cost.v1",
            Mode = "siblings",
            Environment = EnvironmentInfo(options),
            catalog.ContentVersion,
            catalog.Stage.StageId,
            Config = ConfigInfo(catalog.Config, options),
            SeedCount = options.Seeds.Length,
            FirstSeed = options.Seeds[0],
            LastSeed = options.Seeds[^1],
            options.Repeat,
            options.Jobs,
            TicksPerRun = options.Minutes * 60 * SimTick.Hz,
            RepeatsIdentical = allIdentical,
            ErrorRuns = errorRuns,
            Rows = rows,
        });
        return !allIdentical ? ExitNondeterministic : errorRuns > 0 ? ExitRunErrors : 0;
    }

    // ---------------------------------------------------------------- shared

    internal static string ModelName(SiblingModel model) => model == SiblingModel.Accumulator ? "accumulator" : "full";

    private static object ConfigInfo(T0Config config, RunnerOptions options) => new
    {
        config.Players,
        config.Siblings,
        SiblingModel = ModelName(config.Model),
        options.Policy,
        options.Minutes,
        config.MoveSpeedMmPerTick,
        config.FeedGainKg,
        config.OffscreenGrowthFactor,
        config.EatCooldownTicks,
        config.StartWeightKg,
        Placeholders = new[] { "eat_cooldown_ticks (2.12a)", "start_weight_kg (2.12a)", "bot dwell_ticks=60" },
    };

    private static object EnvironmentInfo(RunnerOptions options) => new
    {
        GameVersion = Program.BuildVersion(),
        Runtime = RuntimeInformation.FrameworkDescription,
        Os = RuntimeInformation.OSDescription,
        Arch = RuntimeInformation.ProcessArchitecture.ToString(),
        ProcessorCount = Environment.ProcessorCount,
        StartedUtc = DateTime.UtcNow.ToString("O", CultureInfo.InvariantCulture),
        Arguments = options.ReportArguments,
    };

    internal static bool LobbyKeyRedacted(string[] arguments, string lobbyKey)
    {
        int index = Array.IndexOf(arguments, "--lobby-key");
        return index >= 0 && index + 1 < arguments.Length &&
               arguments[index + 1] == RunnerOptions.RedactedLobbyKey(lobbyKey) &&
               !arguments.Any(argument => argument.StartsWith("--lobby-key=", StringComparison.Ordinal));
    }

    private static string BatchDigest(IEnumerable<byte[]> perSeed) => DigestOfHashes(perSeed.Select(SHA256.HashData));

    private static string DigestOfHashes(IEnumerable<byte[]> hashes)
    {
        using var sha = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        foreach (byte[] hash in hashes) sha.AppendData(hash);
        return Convert.ToHexStringLower(sha.GetHashAndReset());
    }

    private static void WriteSummary(RunnerOptions options, object summary)
    {
        if (options.SummaryPath is null) return;
        // Fail closed: environment.arguments must carry the lobby key only as its hash. The check looks at the
        // value slot of --lobby-key, not at the whole JSON, so a key equal to a field name or another value passes.
        if (options.LobbyKey is not null && !LobbyKeyRedacted(options.ReportArguments, options.LobbyKey))
            throw new InvalidOperationException("environment.arguments would expose the --lobby-key value");
        Program.WriteReport(options.SummaryPath, summary);
        Console.WriteLine($"summary: {options.SummaryPath}");
    }
}
