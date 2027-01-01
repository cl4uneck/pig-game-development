using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using Xunit;

namespace Sim.Core.Tests;

public class TestApiContextTests
{
    [Fact]
    public void StageLoadsMatchLevelgenForTheEffectivePlayerCount()
    {
        JsonNode solo = Levelgen(1);
        JsonNode coop = Levelgen(4);
        var loads = Api([], new { cmd = "load", players = 1 }, new { cmd = "load", players = 4 },
            new { cmd = "load" }, new { cmd = "load", players = 1 });
        AssertLayout(solo, loads[0]);
        AssertLayout(coop, loads[1]);
        AssertLayout(coop, loads[2]);
        AssertLayout(solo, loads[3]);

        var fromFour = Api(["--players", "4"], new { cmd = "load" }, new { cmd = "load", players = 1 },
            new { cmd = "load" }, new { cmd = "load", players = 4 });
        AssertLayout(coop, fromFour[0]);
        AssertLayout(solo, fromFour[1]);
        AssertLayout(solo, fromFour[2]);
        AssertLayout(coop, fromFour[3]);
    }

    [Fact]
    public void FailedLoadKeepsTheRunningWorldAndDefaultsForTheNextLoad()
    {
        var replies = Api([], new { cmd = "load", players = 4 }, new { cmd = "step", n = 7 },
            new { cmd = "state" }, new { cmd = "load", stage = "bad", players = 1, siblings = 0, sibling_model = "full" },
            new { cmd = "state" }, new { cmd = "load" });
        Assert.True(replies[0]["ok"]!.GetValue<bool>());
        Assert.Equal(7, replies[2]["tick"]!.GetValue<int>());
        Assert.False(replies[3]["ok"]!.GetValue<bool>());
        Assert.True(JsonNode.DeepEquals(replies[2], replies[4]));
        Assert.True(JsonNode.DeepEquals(replies[0], replies[5]));
    }

    [Fact]
    public void DescriptorKeepsItsOwnContextAndSlotsEvenWithDifferentPlayers()
    {
        JsonNode saved = Levelgen(1);
        // A valid replacement outside the base pool makes accidental regeneration observable.
        var gap = saved["slots"]!.AsArray().Single(s => s!["slotId"]!.GetValue<string>() == "fence_gap")!;
        gap["variationId"] = "welded_gap";
        saved["conditions"] = new JsonArray(new JsonObject
        {
            ["id"] = "countermeasure.welded_gap_v1",
            ["params"] = new JsonObject { ["slotId"] = "fence_gap" },
        });
        var replies = Api([], new { cmd = "load", players = 4, layout = saved }, new { cmd = "load" });
        AssertLayout(saved, replies[0]);
        AssertLayout(Levelgen(4), replies[1]);
    }

    private static void AssertLayout(JsonNode expected, JsonNode reply)
    {
        Assert.True(reply["ok"]!.GetValue<bool>(), reply.ToString());
        JsonNode actual = reply["layout"]!;
        Assert.Equal(expected["generationContextHash"]!.GetValue<string>(), actual["generationContextHash"]!.GetValue<string>());
        Assert.True(JsonNode.DeepEquals(expected, actual), actual.ToString());
    }

    private static JsonNode Levelgen(int players)
    {
        string path = Path.GetTempFileName();
        try
        {
            Run("levelgen", ["--players", players.ToString(), "--summary", path], []);
            var report = JsonNode.Parse(File.ReadAllBytes(path))!;
            var descriptor = report["runs"]![0]!["descriptor"]!;
            string json = JsonSerializer.Serialize(new { players });
            string hash = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(json)));
            Assert.Equal(hash, report["generation_context"]!["sha256"]!.GetValue<string>());
            Assert.Equal(hash, descriptor["generationContextHash"]!.GetValue<string>());
            return descriptor;
        }
        finally { File.Delete(path); }
    }

    private static JsonNode[] Api(string[] args, params object[] requests)
    {
        string stdout = Run("api", args, requests);
        var lines = stdout.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        Assert.Equal(requests.Length, lines.Length);
        return lines.Select(line => JsonNode.Parse(line)!).ToArray();
    }

    private static readonly TimeSpan ProcessTimeout = TimeSpan.FromSeconds(30);

    private static string Run(string mode, string[] args, object[] requests)
    {
        var start = new ProcessStartInfo(RunnerLobbyKeyTests.DotnetHost())
            { RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true };
        foreach (string arg in new[] { RunnerLobbyKeyTests.RunnerDll.Value, "--mode", mode, "--seeds", "1" }.Concat(args))
            start.ArgumentList.Add(arg);
        using var process = Process.Start(start)!;
        // Drain both redirected streams concurrently before writing stdin so full pipe buffers cannot deadlock.
        Task<string> stdoutTask = process.StandardOutput.ReadToEndAsync();
        Task<string> stderrTask = process.StandardError.ReadToEndAsync();
        foreach (object request in requests) process.StandardInput.WriteLine(JsonSerializer.Serialize(request));
        process.StandardInput.Close();
        if (!Task.WhenAll(stdoutTask, stderrTask).Wait(ProcessTimeout))
        {
            process.Kill(entireProcessTree: true);
            process.WaitForExit(ProcessTimeout);
            throw new TimeoutException($"Sim.Runner {mode} timed out after {ProcessTimeout.TotalSeconds:0}s while draining pipes.");
        }
        if (!process.WaitForExit(ProcessTimeout))
        {
            process.Kill(entireProcessTree: true);
            process.WaitForExit(ProcessTimeout);
            throw new TimeoutException($"Sim.Runner {mode} did not exit within {ProcessTimeout.TotalSeconds:0}s.");
        }
        string stdout = stdoutTask.Result;
        string stderr = stderrTask.Result;
        Assert.True(process.ExitCode == 0, stderr);
        return stdout;
    }
}
