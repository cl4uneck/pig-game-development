using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Sim.Core.Bots;

namespace Sim.Runner;

/// <summary>Runner mode: herd micro-benchmark (2.0), layout generation report, T0 rewind, sibling model cost, Test API, fork, M4 corpus.</summary>
internal enum RunnerMode
{
    Herd,
    LevelGen,
    Rewind,
    Siblings,
    Api,
    Fork,
    Corpus,
}

internal sealed record RunnerOptions(
    ulong[] Seeds, int Jobs, int Repeat, string? ReportPath, bool Bench, int? Port, string? LobbyKey)
{
    internal const string Usage =
        "Sim.Runner [--mode herd|levelgen|rewind|siblings|api|fork|corpus] [--bench] [--pigs 100] [--seeds SEED|FIRST..LAST|SEED,SEED] " +
        "[--jobs N] [--repeat K] [--report ABSOLUTE_PATH] [--summary ABSOLUTE_PATH] [--manifest ABSOLUTE_PATH] [--jsonl ABSOLUTE_PATH] " +
        "[--port 0..65535] [--lobby-key KEY] [--content DIR] [--stage STAGE_ID] [--b9] [--minutes M] [--players P] [--siblings N|N,N] " +
        "[--sibling-model accumulator|full] [--policy idle|wander|forage|route]";

    private const int MaxRuns = 10_000;

    private static readonly HashSet<string> KnownOptions = new(StringComparer.Ordinal)
    {
        "--bench", "--pigs", "--seeds", "--jobs", "--repeat", "--port", "--lobby-key", "--report", "--summary", "--mode",
        "--manifest", "--jsonl", "--content", "--stage", "--b9", "--minutes", "--players", "--siblings", "--sibling-model", "--policy",
    };

    public RunnerMode Mode { get; init; } = RunnerMode.Herd;
    public ulong? ForkSeed { get; init; }
    public string? SummaryPath { get; init; }
    public string? ManifestPath { get; init; }
    public string? JsonlPath { get; init; }
    public bool HasExplicitSeeds { get; init; }
    public bool HasExplicitPolicy { get; init; }
    public bool B9 { get; init; }
    public string? ContentDir { get; init; }
    public string StageId { get; init; } = "stage.farm_1";
    public int Minutes { get; init; } = 15;
    public int Players { get; init; } = 1;
    public int[] SiblingCounts { get; init; } = [7];
    public SiblingModel SiblingModel { get; init; } = SiblingModel.Accumulator;
    public string Policy { get; init; } = T0Bot.Forage;

    /// <summary>
    /// Parsed command line for reports: one token per option and value, <c>--opt=value</c> split in two,
    /// the --lobby-key value replaced by <see cref="RedactedLobbyKey"/>.
    /// </summary>
    public string[] ReportArguments { get; init; } = [];

    public static RunnerOptions Parse(string[] args)
    {
        ulong[] seeds = [1];
        int jobs = 1;
        int repeat = 1;
        string? reportPath = null;
        string? summaryPath = null;
        string? manifestPath = null;
        string? jsonlPath = null;
        bool bench = false;
        int? port = null;
        string? lobbyKey = null;
        RunnerMode mode = RunnerMode.Herd;
        string? content = null;
        string stage = "stage.farm_1";
        int minutes = 15;
        int players = 1;
        int[] siblings = [7];
        SiblingModel model = SiblingModel.Accumulator;
        string policy = T0Bot.Forage;
        var seen = new HashSet<string>(StringComparer.Ordinal);

        var reportArguments = new List<string>();

        for (int i = 0; i < args.Length; i++)
        {
            // Diagnostics name the option only, never an argument value: a value may be the lobby key (ADR-008).
            string arg = args[i];
            if (!arg.StartsWith("--", StringComparison.Ordinal))
                throw new ArgumentException($"Unexpected argument at position {i + 1}");
            int equals = arg.IndexOf('=');
            string flag = equals < 0 ? arg : arg[..equals];
            string? inlineValue = equals < 0 ? null : arg[(equals + 1)..];
            if (!KnownOptions.Contains(flag))
                throw new ArgumentException($"Unknown option at position {i + 1}");
            if (!seen.Add(flag))
                throw new ArgumentException($"Duplicate option: {flag}");
            if (flag is "--bench" or "--b9")
            {
                if (inlineValue is not null)
                    throw new ArgumentException($"{flag} takes no value");
                if (flag == "--bench") bench = true;
                reportArguments.Add(flag);
                continue;
            }

            string value = inlineValue
                ?? (i + 1 < args.Length && !args[i + 1].StartsWith("--", StringComparison.Ordinal)
                    ? args[++i]
                    : throw new ArgumentException($"Missing value for {flag}"));
            reportArguments.Add(flag);
            reportArguments.Add(flag == "--lobby-key" ? RedactedLobbyKey(value) : value);
            switch (flag)
            {
                case "--pigs":
                    ParseInt(flag, value, HerdBenchmark.PigCount, HerdBenchmark.PigCount);
                    break;
                case "--seeds": seeds = ParseSeeds(value); break;
                case "--jobs": jobs = ParseInt(flag, value, 1, int.MaxValue); break;
                case "--repeat": repeat = ParseInt(flag, value, 1, MaxRuns); break;
                case "--port": port = ParseInt(flag, value, 0, ushort.MaxValue); break;
                case "--lobby-key":
                    if (string.IsNullOrWhiteSpace(value))
                        throw new ArgumentException("--lobby-key requires a non-blank key");
                    lobbyKey = value;
                    break;
                case "--report": reportPath = AbsolutePath(flag, value); break;
                case "--summary": summaryPath = AbsolutePath(flag, value); break;
                case "--manifest": manifestPath = AbsolutePath(flag, value); break;
                case "--jsonl": jsonlPath = AbsolutePath(flag, value); break;
                case "--mode":
                    mode = value switch
                    {
                        "herd" => RunnerMode.Herd,
                        "levelgen" => RunnerMode.LevelGen,
                        "rewind" => RunnerMode.Rewind,
                        "siblings" => RunnerMode.Siblings,
                        "api" => RunnerMode.Api,
                        "fork" => RunnerMode.Fork,
                        "corpus" => RunnerMode.Corpus,
                        _ => throw new ArgumentException("--mode requires herd, levelgen, rewind, siblings, api, fork or corpus"),
                    };
                    break;
                case "--content": content = value; break;
                case "--stage": stage = value; break;
                case "--minutes": minutes = ParseInt(flag, value, 1, 600); break;
                case "--players": players = ParseInt(flag, value, 1, T0Config.MaxPlayers); break;
                case "--siblings":
                    siblings = value.Split(',', StringSplitOptions.TrimEntries).Select(v => ParseInt(flag, v, 0, 1000)).ToArray();
                    if (siblings.Distinct().Count() != siblings.Length)
                        throw new ArgumentException("--siblings requires unique counts");
                    break;
                case "--sibling-model":
                    model = value switch
                    {
                        "accumulator" => SiblingModel.Accumulator,
                        "full" => SiblingModel.FullSimulation,
                        _ => throw new ArgumentException("--sibling-model requires accumulator or full"),
                    };
                    break;
                case "--policy":
                    if (value is not (T0Bot.Idle or T0Bot.Wander or T0Bot.Forage or T0Bot.Route))
                        throw new ArgumentException("--policy requires idle, wander, forage or route");
                    policy = value;
                    break;
                default: throw new InvalidOperationException($"Option without a parser: {flag}");
            }
        }

        if (seen.Contains("--b9") && (mode != RunnerMode.LevelGen || seeds.Length != 1 || repeat != 1 ||
            summaryPath is null || (seen.Contains("--policy") && policy != T0Bot.Route)))
            throw new ArgumentException("--b9 requires --mode levelgen, one seed, one run, --summary and route policy");
        if (seeds.Length > MaxRuns / repeat)
            throw new ArgumentException($"--seeds × --repeat may specify at most {MaxRuns} runs");
        if (bench && mode != RunnerMode.Herd)
            throw new ArgumentException("--bench applies to --mode herd only");
        if (mode != RunnerMode.Siblings && siblings.Length != 1)
            throw new ArgumentException("--siblings takes a list only in --mode siblings");
        if (mode == RunnerMode.Fork && (seeds.Length != 1 || seen.Any(flag => flag is not ("--mode" or "--report" or "--seeds"))))
            throw new ArgumentException("--mode fork accepts only --report and an optional single --seeds value");
        if (mode != RunnerMode.Corpus && (manifestPath is not null || jsonlPath is not null))
            throw new ArgumentException("--manifest and --jsonl apply to --mode corpus only");
        if (mode == RunnerMode.Corpus)
        {
            if (manifestPath is null)
                throw new ArgumentException("--mode corpus requires --manifest");
            if (jsonlPath is null && reportPath is null)
                throw new ArgumentException("--mode corpus requires --jsonl or --report");
            if (repeat != 1)
                throw new ArgumentException("--mode corpus requires --repeat 1");
            if (summaryPath is not null)
                throw new ArgumentException("--mode corpus writes JSONL with --jsonl and v1 report with --report, not --summary");
            if (port is not null || lobbyKey is not null)
                throw new ArgumentException("--port and --lobby-key do not apply to --mode corpus");
            if (seen.Contains("--players"))
                throw new ArgumentException("--mode corpus reads players per seed from --manifest, not --players");
        }
        return new RunnerOptions(seeds, jobs, repeat, reportPath, bench, port, lobbyKey)
        {
            Mode = mode,
            ForkSeed = mode == RunnerMode.Fork && seen.Contains("--seeds") ? seeds[0] : null,
            SummaryPath = summaryPath,
            ManifestPath = manifestPath,
            JsonlPath = jsonlPath,
            HasExplicitSeeds = seen.Contains("--seeds"),
            HasExplicitPolicy = seen.Contains("--policy"),
            B9 = seen.Contains("--b9"),
            ContentDir = content,
            StageId = stage,
            Minutes = minutes,
            Players = players,
            SiblingCounts = siblings,
            SiblingModel = model,
            Policy = policy,
            ReportArguments = reportArguments.ToArray(),
        };
    }

    /// <summary>Report form of the lobby key: its SHA-256, as the herd report stores it (ADR-008).</summary>
    internal static string RedactedLobbyKey(string lobbyKey) => "sha256:" + Program.LobbyKeyHash(lobbyKey);

    private static string AbsolutePath(string flag, string value) =>
        Path.IsPathFullyQualified(value) ? value : throw new ArgumentException($"{flag} requires an absolute path");

    private static ulong[] ParseSeeds(string value)
    {
        string[] range = value.Split("..", StringSplitOptions.None);
        if (range.Length == 2)
        {
            ulong first = ParseSeed(range[0].Trim());
            ulong last = ParseSeed(range[1].Trim());
            if (last < first || last - first >= MaxRuns)
                throw new ArgumentException($"--seeds requires an ascending range of at most {MaxRuns} seeds");
            return Enumerable.Range(0, (int)(last - first) + 1).Select(offset => first + (ulong)offset).ToArray();
        }

        ulong[] seeds = value.Split(',', StringSplitOptions.TrimEntries).Select(ParseSeed).ToArray();
        if (seeds.Distinct().Count() != seeds.Length)
            throw new ArgumentException("--seeds requires unique seeds");
        return seeds;
    }

    private static ulong ParseSeed(string value) =>
        ulong.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out ulong seed)
            ? seed
            : throw new ArgumentException("--seeds requires unsigned 64-bit integers");

    private static int ParseInt(string flag, string value, int min, int max) =>
        int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out int number) && number >= min && number <= max
            ? number
            : throw new ArgumentException($"{flag} requires an integer from {min} to {max}");
}
