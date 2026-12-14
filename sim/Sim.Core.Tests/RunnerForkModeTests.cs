using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using Sim.Core.Tests.Forks;
using Xunit;

namespace Sim.Core.Tests;

public class RunnerForkModeTests
{
    [Fact]
    public void ForkReportMatchesPlanAndReplaysBitForBit()
    {
        byte[] report = Run();
        Assert.Equal(report, Run("--seeds", "2612"));
        JsonNode result = JsonNode.Parse(report)!;
        JsonNode plan = JsonNode.Parse(File.ReadAllBytes(Path.Combine(RepoPaths.Root,
            "sim/Sim.Core.Tests/Forks/feed_yard.manifest.json")))!;
        Assert.Equal("fork.m3.feed_yard", result["fixtureId"]!.GetValue<string>());
        Assert.True(JsonNode.DeepEquals(plan["fixtureId"], result["fixtureId"]));
        JsonArray runs = result["runs"]!.AsArray();
        Assert.Equal(16, runs.Count);
        AcceptanceResult acceptance = ForkAcceptance.Evaluate(ForkFixture.Load());
        foreach (ContextResult context in acceptance.Contexts)
        {
            JsonObject expected = plan["contexts"]!.AsArray().Single(row =>
                row!["profileId"]!.GetValue<string>() == context.ProfileId &&
                row["players"]!.AsArray().Count == context.Players)!.AsObject();
            foreach (BranchRun branch in context.Runs)
            {
                JsonNode run = runs.Single(row => JsonNode.DeepEquals(row!["contextId"], expected["contextId"]) &&
                    row["branchId"]!.GetValue<string>() == branch.BranchId)!;
                foreach (var field in expected) Assert.True(JsonNode.DeepEquals(field.Value, run[field.Key]), field.Key);
                Assert.Equal("pass", run["outcome"]!.GetValue<string>());
                Assert.Empty(run["errors"]!.AsArray());
                Assert.Equal(branch.RouteIds, run["routeIds"].Deserialize<string[]>());
                Assert.Equal(branch.BranchId == "service" ? 30 : 18, run["distanceMeters"]!.GetValue<double>());
                Assert.Equal(ForkAcceptance.Seconds(branch.GuardExposureTicks), run["guardExposureSeconds"]!.GetValue<double>());
                JsonArray evidence = run["playerEvidence"]!.AsArray();
                Assert.Equal(context.Players, evidence.Count);
                foreach (PlayerRun player in branch.PlayerRuns)
                {
                    JsonNode entry = evidence.Single(item => JsonNode.DeepEquals(item!["playerId"],
                        expected["players"]![player.Slot - 1]!["playerId"]))!;
                    JsonNode input = entry["branchInput"]!;
                    Assert.Equal("gameplay", input["source"]!.GetValue<string>());
                    Assert.Equal(branch.BranchId, input["branchId"]!.GetValue<string>());
                    Assert.NotNull(player.Input);
                    Assert.InRange(player.Input.Tick, 1, branch.LockTick);
                    Assert.Equal(player.Input.Tick, input["tick"]!.GetValue<long>());
                    Assert.Equal(player.ExitTick, entry["exitTick"]!.GetValue<long>());
                }
            }
        }
    }

    [Fact]
    public void RejectedChoiceDoesNotProduceInputEvidence()
    {
        ForkFixture fixture = ForkFixture.Load();
        BranchRun run = ForkAcceptance.RunBranch(fixture, fixture.Profiles[0], 2, "service", ForkChoiceMode.InvalidBranch);
        Assert.False(run.Passed);
        Assert.All(run.PlayerRuns, player => Assert.Null(player.Input));
    }

    private static byte[] Run(params string[] args)
    {
        DirectoryInfo directory = Directory.CreateTempSubdirectory("sim-runner-fork-");
        try
        {
            string path = Path.Combine(directory.FullName, "report.json");
            var start = new ProcessStartInfo(RunnerLobbyKeyTests.DotnetHost())
            {
                ArgumentList = { RunnerLobbyKeyTests.RunnerDll.Value, "--mode", "fork", "--report", path },
                RedirectStandardError = true,
            };
            foreach (string arg in args) start.ArgumentList.Add(arg);
            using var process = Process.Start(start)!;
            string error = process.StandardError.ReadToEnd();
            process.WaitForExit();
            Assert.True(process.ExitCode == 0, error);
            return File.ReadAllBytes(path);
        }
        finally
        {
            directory.Delete(recursive: true);
        }
    }
}
