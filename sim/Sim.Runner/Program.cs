using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading.Tasks;
using Sim.Core;

namespace Sim.Runner;

internal static class Program
{
    internal static readonly JsonSerializerOptions ReportJson = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        WriteIndented = true,
    };

    private static int Main(string[] args)
    {
        if (args is ["--help"] or ["-h"])
        {
            Console.WriteLine(RunnerOptions.Usage);
            return 0;
        }

        try
        {
            return Execute(RunnerOptions.Parse(args));
        }
        catch (ArgumentException error)
        {
            Console.Error.WriteLine(error.Message);
            Console.Error.WriteLine(RunnerOptions.Usage);
            return 2;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }

    private static int Execute(RunnerOptions options)
    {
        switch (options.Mode)
        {
            case RunnerMode.LevelGen: return T0Modes.LevelGen(options);
            case RunnerMode.Rewind: return T0Modes.Rewind(options);
            case RunnerMode.Siblings: return T0Modes.Siblings(options);
            case RunnerMode.Api: return TestApiHost.Run(options, Console.In, Console.Out);
            case RunnerMode.Fork: return ForkMode.Run(options);
            case RunnerMode.Corpus: return CorpusMode.Run(options);
        }

        int ticksPerRun = options.Bench ? 30 * SimTick.Hz : SimTick.Hz;
        HerdBenchmark.WarmUp();

        var runs = new SampledRun[options.Seeds.Length * options.Repeat];
        Parallel.For(0, runs.Length, new ParallelOptions { MaxDegreeOfParallelism = options.Jobs }, index =>
        {
            ulong seed = options.Seeds[index / options.Repeat];
            int repeatIndex = (index % options.Repeat) + 1;
            runs[index] = HerdBenchmark.Measure(seed, repeatIndex, ticksPerRun);
        });

        Performance performance = Performance.Calculate(
            runs.SelectMany(run => run.TickClockTicks), runs.Sum(run => run.ElapsedClockTicks));
        string mode = options.Bench ? "bench" : "smoke";

        if (options.ReportPath is not null)
        {
            string? lobbyKeyHash = options.LobbyKey is null ? null : LobbyKeyHash(options.LobbyKey);
            WriteReport(options.ReportPath, new
            {
                SchemaVersion = 1,
                Run = new RunBatch(mode, ContentVersion.Compute(Array.Empty<KeyValuePair<string, byte[]>>()),
                    BuildVersion(), options.Seeds, options.Jobs, options.Repeat, SimTick.Hz,
                    HerdBenchmark.PigCount, Stopwatch.Frequency, runs, performance),
                Network = new { options.Port, LobbyKey = lobbyKeyHash, Metrics = (object?)null },
            });
            Console.WriteLine($"report: {options.ReportPath}");
        }

        Console.WriteLine(FormattableString.Invariant(
            $"Sim.Runner {mode}: {HerdBenchmark.PigCount} pigs at {SimTick.Hz} Hz, {runs.Length} runs × {ticksPerRun} ticks, jobs={options.Jobs}"));
        Console.WriteLine(FormattableString.Invariant(
            $"p50_ms={performance.P50Ms:F6} p95_ms={performance.P95Ms:F6} ticks_per_sec={performance.TicksPerSec:F2} realtime_factor={performance.RealtimeFactor:F2}x"));
        return 0;
    }

    internal static string LobbyKeyHash(string lobbyKey) =>
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(lobbyKey)));

    internal static string BuildVersion() =>
        typeof(Program).Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()!.InformationalVersion;

    internal static void WriteReport(string path, object report, JsonSerializerOptions? options = null)
    {
        path = Path.GetFullPath(path);
        string directory = Path.GetDirectoryName(path)!;
        Directory.CreateDirectory(directory);
        string temporary = Path.Combine(directory, $".sim-report-{Guid.NewGuid():N}.tmp");

        try
        {
            using (var stream = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write))
            {
                JsonSerializer.Serialize(stream, report, options ?? ReportJson);
                stream.WriteByte((byte)'\n');
            }
            File.Move(temporary, path, overwrite: true);
        }
        finally
        {
            File.Delete(temporary);
        }
    }
}

internal sealed record RunBatch(
    string Mode,
    [property: JsonPropertyName("contentVersion")] string ContentVersion,
    [property: JsonPropertyName("gameVersion")] string GameVersion,
    ulong[] Seeds, int Jobs, int Repeat, int TickHz, int PigCount, long ClockFrequencyHz,
    SampledRun[] Runs, Performance Performance);

internal sealed record StateHash(int Tick, string Hash)
{
    public static StateHash Create(int tick, ulong hash) => new(tick, hash.ToString("x16", CultureInfo.InvariantCulture));
}

internal sealed record SampledRun(
    ulong Seed, int RepeatIndex, int Ticks, StateHash[] StateHashes,
    long[] TickClockTicks, long ElapsedClockTicks, Performance Performance)
{
    public string Outcome { get; init; } = "completed";
    public string[] Route { get; init; } = [];
    public string[] Errors { get; init; } = [];
}

internal sealed record Performance(
    [property: JsonPropertyName("p50_ms")] double P50Ms,
    [property: JsonPropertyName("p95_ms")] double P95Ms,
    double TicksPerSec,
    double RealtimeFactor)
{
    public static Performance Calculate(IEnumerable<long> samples, long elapsed)
    {
        long[] sorted = samples.Order().ToArray();
        double ticksPerSec = (double)sorted.Length * Stopwatch.Frequency / elapsed;
        double millisecondsPerClockTick = 1000.0 / Stopwatch.Frequency;

        double Percentile(int percent) =>
            sorted[(int)((sorted.LongLength * percent + 99) / 100) - 1] * millisecondsPerClockTick;

        return new Performance(Percentile(50), Percentile(95), ticksPerSec, ticksPerSec / SimTick.Hz);
    }
}
