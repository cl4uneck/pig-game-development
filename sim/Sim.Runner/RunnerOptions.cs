using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;

namespace Sim.Runner;

internal sealed record RunnerOptions(
    ulong[] Seeds, int Jobs, int Repeat, string? ReportPath, bool Bench, int? Port, string? LobbyKey)
{
    internal const string Usage =
        "Sim.Runner [--bench] [--pigs 100] [--seeds SEED|FIRST..LAST|SEED,SEED] [--jobs N] [--repeat K] " +
        "[--report ABSOLUTE_PATH] [--port 0..65535] [--lobby-key KEY]";

    private const int MaxRuns = 10_000;

    public static RunnerOptions Parse(string[] args)
    {
        ulong[] seeds = [1];
        int jobs = 1;
        int repeat = 1;
        string? reportPath = null;
        bool bench = false;
        int? port = null;
        string? lobbyKey = null;
        var seen = new HashSet<string>(StringComparer.Ordinal);

        for (int i = 0; i < args.Length; i++)
        {
            string flag = args[i];
            if (!seen.Add(flag))
                throw new ArgumentException($"Duplicate option: {flag}");
            if (flag == "--bench")
            {
                bench = true;
                continue;
            }

            string value = i + 1 < args.Length && !args[i + 1].StartsWith("--", StringComparison.Ordinal)
                ? args[++i]
                : throw new ArgumentException($"Missing value for {flag}");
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
                case "--report":
                    if (!Path.IsPathFullyQualified(value))
                        throw new ArgumentException("--report requires an absolute path");
                    reportPath = value;
                    break;
                default: throw new ArgumentException($"Unknown option: {flag}");
            }
        }

        if (seeds.Length > MaxRuns / repeat)
            throw new ArgumentException($"--seeds × --repeat may specify at most {MaxRuns} runs");
        return new RunnerOptions(seeds, jobs, repeat, reportPath, bench, port, lobbyKey);
    }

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
