using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;
using Xunit;

namespace Sim.Core.Tests;

public class RunnerB9ReportTests
{
    private static byte[] Report(string content, string path, string seed)
    {
        var start = new ProcessStartInfo(RunnerLobbyKeyTests.DotnetHost()) { RedirectStandardError = true };
        foreach (string token in new[] { RunnerLobbyKeyTests.RunnerDll.Value, "--mode", "levelgen", "--b9",
                     "--content", content, "--seeds", seed, "--summary", path })
            start.ArgumentList.Add(token);
        using var process = Process.Start(start)!;
        string error = process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.True(process.ExitCode == 0, error);
        return File.ReadAllBytes(path);
    }

    [Theory]
    [InlineData("1")]
    [InlineData("42")]
    [InlineData("4242")]
    public void WeldsOnlyTheTargetAndReplaysExactly(string seed)
    {
        string dir = Directory.CreateTempSubdirectory().FullName;
        try
        {
            byte[] bytes = Report(RepoPaths.Content, Path.Combine(dir, "first.json"), seed);
            Assert.Equal(bytes, Report(RepoPaths.Content, Path.Combine(dir, "again.json"), seed));
            var report = JsonNode.Parse(bytes)!;
            var first = report["descriptors"]![0]!;
            var second = report["descriptors"]![1]!;
            Assert.Equal(seed, first["runSeed"]!.GetValue<string>());
            Assert.Equal("tag.passage.narrow_gap", report["memory"]!["escape_tag"]!.GetValue<string>());
            Assert.Equal(2, report["memory"]!["runNumber"]!.GetValue<int>());
            Assert.Empty(first["conditions"]!.AsArray());
            Assert.Empty(report["controlRun"]!["conditions"]!.AsArray());
            Assert.True(JsonNode.DeepEquals(first["slots"], report["controlRun"]!["slots"]));
            var condition = Assert.Single(second["conditions"]!.AsArray())!;
            Assert.Equal("countermeasure.welded_gap_v1", condition["id"]!.GetValue<string>());
            Assert.Equal("fence_gap", condition["params"]!["slotId"]!.GetValue<string>());
            var gap = first["slots"]!.AsArray().Single(slot => slot!["slotId"]!.GetValue<string>() == "fence_gap")!;
            Assert.Equal("greybox", gap["variationId"]!.GetValue<string>());
            gap["variationId"] = "welded_gap";
            Assert.True(JsonNode.DeepEquals(first["slots"], second["slots"]));
            foreach (string key in new[] { "l1", "l3_solo", "l3_coop" })
                Assert.True(report["validators"]![key]!.GetValue<bool>());
        }
        finally { Directory.Delete(dir, true); }
    }

    [Fact]
    public void InvalidWeldRotationFallsBackWithoutCondition()
    {
        string dir = Directory.CreateTempSubdirectory().FullName;
        try
        {
            string content = Path.Combine(dir, "content");
            foreach (string file in Directory.EnumerateFiles(RepoPaths.Content, "*", SearchOption.AllDirectories))
            {
                string copy = Path.Combine(content, Path.GetRelativePath(RepoPaths.Content, file));
                Directory.CreateDirectory(Path.GetDirectoryName(copy)!);
                File.Copy(file, copy);
            }
            string path = Path.Combine(content, "data", "modules", "module.fence_gap.module.json");
            var module = JsonNode.Parse(File.ReadAllBytes(path))!;
            var welded = module["variations"]!.AsArray().Single(item => item!["variationId"]!.GetValue<string>() == "welded_gap")!;
            welded["allowedRotations"]![0] = 1;
            File.WriteAllText(path, module.ToJsonString());
            var report = JsonNode.Parse(Report(content, Path.Combine(dir, "reserve.json"), "42"))!;
            var pair = report["descriptors"]!;
            Assert.Empty(pair[1]!["conditions"]!.AsArray());
            Assert.True(JsonNode.DeepEquals(pair[0]!["slots"], pair[1]!["slots"]));
            Assert.True(report["validators"]!["l1"]!.GetValue<bool>());
        }
        finally { Directory.Delete(dir, true); }
    }
}
