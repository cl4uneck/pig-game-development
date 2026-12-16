using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using Json.Schema;
using Pig.Perf;
using Xunit;
using Xunit.Abstractions;

public sealed class PerfCaptureTests : IDisposable
{
    private const string Sha = "abcdef0123456789";
    private const string Scenario = "Ферма \"A\"\n夜";
    private const string Device = "CPU\\GPU\t🐷";
    private static readonly JsonSchema Schema = JsonSchema.FromFile(
        Path.Combine(AppContext.BaseDirectory, "perf.schema.json"));
    private readonly string directory = Directory.CreateTempSubdirectory("perf-test-").FullName;
    private readonly ITestOutputHelper output;

    public PerfCaptureTests(ITestOutputHelper output) => this.output = output;

    private string Report => Path.Combine(directory, "perf.json");

    [Theory]
    [InlineData(15.6, 0, "verdict: PASS")]
    [InlineData(15.75, 1, "spread=1/20 (~5.0000%) repeatability: FAIL")]
    public async Task WritesSchemaValidFixtureWithExpectedCompareVerdict(
        double lastP95, int expectedExitCode, string expectedMessage)
    {
        double[][] runs = [Frames(15), Frames(15.375), Frames(lastP95)];
        var previousCulture = CultureInfo.CurrentCulture;
        try
        {
            CultureInfo.CurrentCulture = CultureInfo.GetCultureInfo("ru-RU");
            Write(runs, 0.02025, 0.050);
        }
        finally
        {
            CultureInfo.CurrentCulture = previousCulture;
        }

        string json = File.ReadAllText(Report);
        using var document = JsonDocument.Parse(json);
        var root = document.RootElement;
        Assert.True(Schema.Evaluate(root).IsValid);
        Assert.Equal(Scenario, root.GetProperty("scenario").GetString());
        Assert.Equal(Device, root.GetProperty("device").GetString());
        Assert.Equal(-42L, root.GetProperty("seed").GetInt64());
        Assert.Equal(1920, root.GetProperty("resolution").GetProperty("width").GetInt32());
        Assert.Equal(1080, root.GetProperty("resolution").GetProperty("height").GetInt32());
        Assert.Equal(0.02025, root.GetProperty("window").GetProperty("start_s").GetDouble());
        Assert.Equal(0.050, root.GetProperty("window").GetProperty("end_s").GetDouble());
        var actualRuns = root.GetProperty("runs");
        Assert.Equal(3, actualRuns.GetArrayLength());
        for (int i = 0; i < runs.Length; i++)
        {
            Assert.Equal(Sha, actualRuns[i].GetProperty("build_sha").GetString());
            Assert.Equal(runs[i], actualRuns[i].GetProperty("frames_ms").EnumerateArray().Select(frame => frame.GetDouble()));
        }

        var startInfo = new ProcessStartInfo("python3")
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
        };
        startInfo.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "compare.py"));
        startInfo.ArgumentList.Add(Report);
        using var process = Process.Start(startInfo)!;
        var stdout = process.StandardOutput.ReadToEndAsync();
        var stderr = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync();
        string report = await stdout;
        output.WriteLine($"compare.py rc={process.ExitCode}\n{report}{await stderr}");
        Assert.Equal(expectedExitCode, process.ExitCode);
        Assert.Contains(expectedMessage, report);
        Assert.DoesNotContain("OVER", report);
    }

    [Fact]
    public void AcceptsExactWindowEndAndReplacesExistingReport()
    {
        double[] frames = Enumerable.Repeat(0.1, 10).ToArray();
        File.WriteAllText(Report, "previous report");
        Write([frames, frames, frames], 0, 0.001);

        using var document = JsonDocument.Parse(File.ReadAllText(Report));
        Assert.Equal(10, document.RootElement.GetProperty("runs")[2].GetProperty("frames_ms").GetArrayLength());
        Assert.Equal(new[] { Report }, Directory.GetFiles(directory));
    }

    [Fact]
    public void OpenEndedWindowPreservesSmallestAndLargestFiniteFrames()
    {
        double[] frames = [double.Epsilon, double.MaxValue];
        Write([frames, frames, frames], 0, null);

        using var document = JsonDocument.Parse(File.ReadAllText(Report));
        var root = document.RootElement;
        Assert.Equal(JsonValueKind.Null, root.GetProperty("window").GetProperty("end_s").ValueKind);
        Assert.Equal(frames, root.GetProperty("runs")[0].GetProperty("frames_ms")
            .EnumerateArray().Select(frame => frame.GetDouble()));
    }

    [Fact]
    public void RejectsTwoRunsAndTruncatedOrEmptyThirdRunBeforeCreatingReport()
    {
        double[] complete = [10, 10, 10];
        Assert.ThrowsAny<ArgumentException>(() => Write([complete, complete], 0, 0.03));
        Assert.ThrowsAny<ArgumentException>(() => Write([complete, complete, new[] { 10.0 }], 0, 0.03));
        Assert.ThrowsAny<ArgumentException>(() => Write([complete, complete, Array.Empty<double>()], 0, null));
        Assert.ThrowsAny<ArgumentException>(() => Write([complete, complete, new[] { 30.0 }], 0.01, 0.03));
        Assert.Empty(Directory.GetFiles(directory));
    }

    [Theory]
    [InlineData(double.NaN)]
    [InlineData(double.PositiveInfinity)]
    [InlineData(double.NegativeInfinity)]
    [InlineData(0)]
    [InlineData(-1)]
    public void RejectsInvalidFrameBeforeReplacingExistingReport(double invalid)
    {
        File.WriteAllText(Report, "previous report");
        double[] valid = [10, 10, 10];
        Assert.ThrowsAny<ArgumentException>(() => Write([valid, valid, new[] { 10.0, invalid }], 0, null));
        Assert.Equal("previous report", File.ReadAllText(Report));
        Assert.Equal(new[] { Report }, Directory.GetFiles(directory));
    }

    public void Dispose() => Directory.Delete(directory, recursive: true);

    private static double[] Frames(double p95) => [20.25, p95, 10.125, 10.5];

    private void Write(IReadOnlyList<IReadOnlyList<double>> runs, double start, double? end) =>
        PerfCapture.Write(Report, runs, Sha, Scenario, -42, Device, 1920, 1080, start, end);
}
