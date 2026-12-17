using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using Sim.Core.LevelGen;
using Xunit;

namespace Sim.Core.Tests;

public class RunnerLevelGenFailureTests : IDisposable
{
    private readonly string _dir = Directory.CreateTempSubdirectory("sim-levelgen-").FullName;
    public void Dispose() => Directory.Delete(_dir, recursive: true);

    private JsonNode Run(string content, string jobs, int expectedExit)
    {
        string path = Path.Combine(_dir, $"report-{jobs}.json");
        var start = new ProcessStartInfo(RunnerLobbyKeyTests.DotnetHost()) { RedirectStandardError = true };
        foreach (string token in new[] { RunnerLobbyKeyTests.RunnerDll.Value, "--mode", "levelgen",
                     "--seeds", "7,1,42", "--repeat", "3", "--jobs", jobs, "--content", content, "--summary", path })
            start.ArgumentList.Add(token);
        using var process = Process.Start(start)!;
        string error = process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.True(process.ExitCode == expectedExit, $"Exit {process.ExitCode}: {error}");
        var report = JsonNode.Parse(File.ReadAllBytes(path))!;
        Assert.Equal("sim-runner.levelgen-report.v1", report["schema"]!.GetValue<string>());
        Assert.Equal(LayoutDescriptor.GeneratorVersion, report["generator_version"]!.GetValue<string>());
        Assert.Equal(64, report["content_version"]!.GetValue<string>().Length);
        var context = report["generation_context"]!;
        Assert.Equal(Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(context["json"]!.GetValue<string>()))),
            context["sha256"]!.GetValue<string>());
        var runs = report["runs"]!.AsArray();
        Assert.Equal(9, runs.Count);
        int[] seeds = [7, 1, 42];
        for (int i = 0; i < runs.Count; i++)
        {
            Assert.Equal(seeds[i / 3], runs[i]!["seed"]!.GetValue<int>());
            Assert.Equal(i % 3 + 1, runs[i]!["repeat_index"]!.GetValue<int>());
        }
        return report;
    }

    private string BlockFeeder(bool includeRareValidVariation = false)
    {
        string content = Path.Combine(_dir, "content");
        foreach (string file in Directory.EnumerateFiles(RepoPaths.Content, "*", SearchOption.AllDirectories))
        {
            string copy = Path.Combine(content, Path.GetRelativePath(RepoPaths.Content, file));
            Directory.CreateDirectory(Path.GetDirectoryName(copy)!);
            File.Copy(file, copy);
        }
        string path = Path.Combine(content, "data", "modules", "module.feeder_room.module.json");
        var module = JsonNode.Parse(File.ReadAllBytes(path))!;
        var variations = module["variations"]!.AsArray();
        var valid = variations[0]!.DeepClone();
        foreach (var variation in variations)
            foreach (var edge in variation!["graph"]!["edges"]!.AsArray())
                edge!["clearanceMm"]!["width"] = 1;
        if (includeRareValidVariation)
        {
            // One valid choice out of 128. With levelgen_v1, only seeds 7 and 1 draw it before the reserve.
            for (int i = 0; i < 125; i++)
            {
                var blocked = variations[0]!.DeepClone();
                blocked["variationId"] = $"blocked_{i}";
                variations.Add(blocked);
            }
            valid["variationId"] = "open";
            variations.Add(valid);
        }
        File.WriteAllText(path, module.ToJsonString());
        return content;
    }

    [Fact]
    public void FailedSeedDoesNotDiscardSuccessfulJobsOrCountAsAVector()
    {
        var report = Run(BlockFeeder(includeRareValidVariation: true), "4", 4);
        Assert.Equal(3, report["failed"]!.GetValue<int>());
        Assert.Equal(2, report["unique_variation_vectors"]!.GetValue<int>());
        Assert.All(report["determinism"]!["batch_digests"]!.AsArray(), Assert.Null);
        foreach (var run in report["runs"]!.AsArray())
        {
            bool passed = run!["seed"]!.GetValue<int>() != 42;
            Assert.Equal(passed, run["verdict"]!.GetValue<string>() == "pass");
            Assert.Equal(passed, run["descriptor"] != null);
            Assert.Equal(passed, run["layout_sha256"] != null);
        }
    }

    [Theory]
    [InlineData("1")]
    [InlineData("4")]
    public void RejectedReserveReportsEveryJobWithoutProducingLayouts(string jobs)
    {
        var report = Run(BlockFeeder(), jobs, 4);
        Assert.Equal(9, report["failed"]!.GetValue<int>());
        Assert.Equal(9, report["reserve_used"]!.GetValue<int>());
        const int attempts = 16 * 8 + 1; // Slot retries on every stage draw, plus the reserve.
        Assert.Equal(9 * (attempts - 1), report["rerolls"]!.GetValue<int>());
        Assert.Equal(0, report["unique_variation_vectors"]!.GetValue<int>());
        Assert.False(report["determinism"]!["repeats_identical"]!.GetValue<bool>());
        var digests = report["determinism"]!["batch_digests"]!.AsArray();
        Assert.Equal(3, digests.Count);
        Assert.All(digests, Assert.Null);
        foreach (var run in report["runs"]!.AsArray())
        {
            Assert.StartsWith("fail:", run!["verdict"]!.GetValue<string>());
            Assert.True(run["elapsed_ms"]!.GetValue<double>() >= 0);
            Assert.True(run["used_reserve"]!.GetValue<bool>());
            Assert.Equal(attempts, run["attempts"]!.GetValue<int>());
            var rejections = run["rejections"]!.AsArray();
            Assert.Equal(attempts, rejections.Count);
            Assert.All(rejections, reason => Assert.Contains("objective.unreachable", reason!.GetValue<string>()));
            Assert.Null(run["descriptor"]);
            Assert.Null(run["variation_vector"]);
            Assert.Null(run["layout_sha256"]);
        }
    }

    [Fact]
    public void ValidCatalogKeepsSeedOrderedDescriptorDigests()
    {
        var report = Run(RepoPaths.Content, "4", 0);
        Assert.Equal(0, report["failed"]!.GetValue<int>());
        Assert.True(report["determinism"]!["repeats_identical"]!.GetValue<bool>());
        var runs = report["runs"]!.AsArray();
        foreach (var run in runs)
        {
            Assert.Equal("pass", run!["verdict"]!.GetValue<string>());
            Assert.NotNull(run["variation_vector"]);
            Assert.Equal(run["seed"]!.ToString(), run["descriptor"]!["runSeed"]!.GetValue<string>());
        }
        byte[] hashes = runs.Where(r => r!["repeat_index"]!.GetValue<int>() == 1)
            .SelectMany(r => Convert.FromHexString(r!["layout_sha256"]!.GetValue<string>())).ToArray();
        string expected = Convert.ToHexStringLower(SHA256.HashData(hashes));
        var digests = report["determinism"]!["batch_digests"]!.AsArray();
        Assert.Equal(3, digests.Count);
        Assert.All(digests, digest => Assert.Equal(expected, digest!.GetValue<string>()));
    }
}
