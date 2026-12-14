using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using Sim.Core.Bots;
using Sim.Core.Validator;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests.Forks;

/// <summary>
/// ZR-15.1: bot acceptance of fork.m3.feed_yard on the clean fixture (pig-game-base
/// design/game-direction/2026-12-12-forks-and-vote-events.md, botAcceptance). Bots choose each branch separately
/// through game input, every player of 1..4 leaves through the exit, for every supported profile; routeIds differ
/// and the walked distances differ by 12 m. Broken fixtures (unreachable exit, one route, wrong length) give FAIL.
/// </summary>
public class FeedYardForkAcceptanceTests(ITestOutputHelper output)
{
    private static readonly Lazy<ForkFixture> Clean = new(ForkFixture.Load);

    public static IEnumerable<object[]> Contexts() =>
        from profile in ForkFixture.Load().Profiles
        from players in ForkFixture.Load().PlayerCounts
        select new object[] { profile.Id, players };

    [Fact]
    public void FixtureMatchesTheForkRecordAndTunables()
    {
        ForkFixture fixture = Clean.Value;
        Assert.Empty(ForkAcceptance.CheckFixture(fixture));
        Assert.Equal("fork.m3.feed_yard", fixture.ForkId);
        Assert.Equal("feed_yard.choice", fixture.TriggerKeyPointId);
        Assert.Equal(new[] { 1, 2, 3, 4 }, fixture.PlayerCounts);
        Assert.Equal(new[] { "seed", "contentVersion", "gameVersion", "branchId", "routeIds", "distanceMeters",
            "guardExposureSeconds", "outcome", "errors" }, fixture.ReportFields);

        ForkBranch service = fixture.Branch("service"), yard = fixture.Branch("yard");
        Assert.Equal(new[] { "route.service" }, service.RouteIds);
        Assert.Equal(new[] { "route.yard" }, yard.RouteIds);
        Assert.Equal(30_000, service.TunableLengthMm);
        Assert.Equal(18_000, yard.TunableLengthMm);
        Assert.Equal(12_000, fixture.ExpectedLengthDifferenceMm);
        Assert.Equal(0.5, service.GuardExposureMultiplier);
        Assert.Equal(1.0, yard.GuardExposureMultiplier);
        Assert.Equal(30_000, service.EdgeIds.Sum(id => fixture.Edges.Single(e => e.Key == id).LengthMm));
        Assert.Equal(18_000, yard.EdgeIds.Sum(id => fixture.Edges.Single(e => e.Key == id).LengthMm));
        Assert.Equal(new[] { "breed.large_white", "breed.pot_bellied" }, fixture.Profiles.Select(p => p.Id));
        Assert.Matches("^[0-9a-f]{64}$", fixture.ContentVersion);
    }

    [Fact]
    public void L1AcceptsTheForkBeforeTheChoiceAndAfterEachLock()
    {
        ForkFixture fixture = Clean.Value;
        Assert.Empty(ForkAcceptance.CheckL1(fixture));

        ValidationReport before = fixture.ValidateL1(null);
        Assert.True(before.Passed);
        foreach (ProfileRoutes p in before.Profiles)
            Assert.Equal(new[] { "route.service", "route.yard" }, p.MandatoryRoutes);

        foreach (ForkBranch branch in fixture.Branches)
        {
            ValidationReport after = fixture.ValidateL1(branch.Id);
            string closed = fixture.Branches.Single(b => b.Id != branch.Id).RouteIds.Single();
            // The only finding after the lock is the closed branch itself.
            Assert.Equal(new[] { ("route.unreachable", closed) }, after.Issues.Select(i => (i.Code, i.Subject)));
            foreach (ProfileRoutes p in after.Profiles)
            {
                Assert.True(p.ReachesExit, p.ProfileId);
                Assert.Equal(branch.RouteIds, p.MandatoryRoutes);
            }
        }
    }

    [Theory]
    [MemberData(nameof(Contexts))]
    public void BotWalksBothBranchesToTheExitWithEveryPlayer(string profileId, int players)
    {
        ForkFixture fixture = Clean.Value;
        ContextResult context = ForkAcceptance.RunContext(fixture, fixture.Profiles.Single(p => p.Id == profileId), players);
        foreach (BranchRun run in context.Runs) output.WriteLine(ForkAcceptance.Text(ForkAcceptance.ToJson(run)));

        Assert.True(context.Passed, string.Join("\n", context.Errors.Concat(context.Runs.SelectMany(r => r.Errors))));
        BranchRun service = context.Runs.Single(r => r.BranchId == "service");
        BranchRun yard = context.Runs.Single(r => r.BranchId == "yard");
        Assert.Equal(new[] { "route.service" }, service.RouteIds);
        Assert.Equal(new[] { "route.yard" }, yard.RouteIds);
        foreach (BranchRun run in context.Runs)
        {
            Assert.Equal(players, run.PlayerRuns.Count);
            Assert.All(run.PlayerRuns, p => Assert.True(p.ReachedExit, $"{run.BranchId}: player {p.Slot}"));
            Assert.True(run.LockTick > 0);
            // Players enter one after another after the lock; the branch stays open behind the first one.
            Assert.Equal(run.PlayerRuns.Select(p => p.BranchEntryTick).Order(), run.PlayerRuns.Select(p => p.BranchEntryTick));
            Assert.All(run.PlayerRuns, p => Assert.True(p.MinClearanceMm >= fixture.Profiles.Single(x => x.Id == profileId).WidthMm));
        }
        for (int slot = 1; slot <= players; slot++)
        {
            PlayerRun s = service.PlayerRuns[slot - 1], y = yard.PlayerRuns[slot - 1];
            // Spawn to safe area 8 m, branch 30 / 18 m, merge to exit 5 m on the fixture.
            Assert.Equal(43_000, s.DistanceMm);
            Assert.Equal(31_000, y.DistanceMm);
            Assert.Equal(fixture.ExpectedLengthDifferenceMm, s.DistanceMm - y.DistanceMm);
            // Exposure is measured time in the guard's sight, not the multiplier; the open yard is seen longer.
            Assert.True(y.GuardExposureTicks > s.GuardExposureTicks, $"player {slot}: yard {y.GuardExposureTicks}, service {s.GuardExposureTicks}");
            Assert.True(s.GuardExposureTicks > 0);
        }
    }

    [Theory]
    [InlineData("breed.large_white", 1)]
    [InlineData("breed.pot_bellied", 4)]
    public void BotsThatSendNoChooseBranchCommandFail(string profileId, int players)
    {
        // Same fixture, same bots, but the bots never send the game input that picks a branch: no vote, no lock.
        ForkFixture fixture = Clean.Value;
        ContextResult context = ForkAcceptance.RunContext(fixture, fixture.Profiles.Single(p => p.Id == profileId), players, ForkChoiceMode.Silent);
        Assert.False(context.Passed);
        Assert.All(context.Runs, r =>
        {
            output.WriteLine(ForkAcceptance.Text(ForkAcceptance.ToJson(r)));
            Assert.Equal(ForkAcceptance.Fail, r.Outcome);
            Assert.Equal(-1, r.LockTick);
            Assert.Contains(r.Errors, e => e.StartsWith("fork not locked: no ChooseBranch command", StringComparison.Ordinal));
            Assert.All(r.PlayerRuns, p => Assert.False(p.ReachedExit));
        });
    }

    [Theory]
    [InlineData("breed.large_white", 1)]
    [InlineData("breed.pot_bellied", 4)]
    public void PlayerInputChooseBranchGoesThroughTheSameWorldPath(string profileId, int players)
    {
        // Bots only walk; the players pick the branch through Test API input (T0Session.Input), which lands on the
        // same world queue and the same fork handler as the bots' ChooseBranch.
        ForkFixture fixture = Clean.Value;
        ContextResult context = ForkAcceptance.RunContext(fixture, fixture.Profiles.Single(p => p.Id == profileId), players, ForkChoiceMode.PlayerInput);
        foreach (BranchRun run in context.Runs) output.WriteLine(ForkAcceptance.Text(ForkAcceptance.ToJson(run)));
        Assert.True(context.Passed, string.Join("\n", context.Errors.Concat(context.Runs.SelectMany(r => r.Errors))));
        Assert.All(context.Runs, r => Assert.True(r.LockTick > 0));
        Assert.Equal(43_000, context.Runs.Single(r => r.BranchId == "service").DistanceMm);
        Assert.Equal(31_000, context.Runs.Single(r => r.BranchId == "yard").DistanceMm);
    }

    [Theory]
    [InlineData(ForkChoiceMode.Unhandled)]
    [InlineData(ForkChoiceMode.InvalidBranch)]
    public void ChooseBranchRejectedByTheWorldFails(ForkChoiceMode mode)
    {
        // The bots send ChooseBranch, but the world command path rejects it: no handler for the kind, or the fork
        // refuses a branch it does not have. The rejection must turn the run into FAIL, never into a silent lock.
        ForkFixture fixture = Clean.Value;
        foreach (TraversalProfile profile in fixture.Profiles)
            foreach (int players in new[] { 1, 4 })
            {
                ContextResult context = ForkAcceptance.RunContext(fixture, profile, players, mode);
                Assert.False(context.Passed);
                Assert.All(context.Runs, r =>
                {
                    output.WriteLine(ForkAcceptance.Text(ForkAcceptance.ToJson(r)));
                    Assert.Equal(ForkAcceptance.Fail, r.Outcome);
                    Assert.Equal(-1, r.LockTick);
                    Assert.Contains(r.Errors, e => e == $"{players} command(s) rejected");
                    Assert.Contains(r.Errors, e => e.StartsWith("fork not locked: no ChooseBranch command", StringComparison.Ordinal));
                    if (mode == ForkChoiceMode.InvalidBranch)
                        Assert.Contains(r.Errors, e => e == $"{players} ChooseBranch command(s) refused by the fork");
                    Assert.All(r.PlayerRuns, p => Assert.False(p.ReachedExit));
                });
            }
    }

    [Fact]
    public void TestApiInputTakesChooseBranchOnlyThroughTheForkHandler()
    {
        // The reviewer's probe of #825: Test API input of kind 101. Without the fork registered on the world the input
        // is refused; with it the input is queued, and a choice before the fork opens is a rejected world command.
        ForkFixture fixture = Clean.Value;
        T0Stage stage = fixture.Stage(fixture.Profiles[0].Id, 2);
        var session = new T0Session([stage], new T0Config(players: 2, siblings: 0, moveSpeedMps: fixture.MoveSpeedMps));
        session.SetSeed(fixture.Seed);
        T0World world = session.Load(stage.StageId);
        (int, int, int)[] choose = [(ForkCommandKind.ChooseBranch, 0, 0)];
        Assert.False(session.Input(1, 5, choose));
        Assert.True(session.Input(1, 5, [(T0CommandKind.Stop, 0, 0)]));

        string[] branchIds = fixture.Branches.Select(b => b.Id).ToArray();
        var gate = new ForkGate(new IrreversibleForkState(fixture.ForkId, branchIds), fixture.StaggerTicks);
        var vote = new CoopVoteSession();
        vote.SetParticipant(1, ControllerKind.Local);
        vote.SetParticipant(2, ControllerKind.Local);
        var handler = new ForkCommandHandler(world, gate, vote, fixture.ForkId, branchIds,
            world.Map.FindKeyPoint(fixture.TriggerKeyPointId)!);
        Assert.Throws<ArgumentOutOfRangeException>(() => world.SetCommandHandler(T0CommandKind.Stop, handler));
        world.SetCommandHandler(ForkCommandKind.ChooseBranch, handler);
        Assert.True(session.Input(1, 5, choose));
        Assert.True(session.Input(2, 5, choose));
        session.Step(5);
        Assert.Equal(2, world.RejectedCommands);
        Assert.Equal(2, handler.Refused);
        Assert.False(gate.Fork.IsOpened);
    }

    [Fact]
    public void FullMatrixReportPassesAndReplaysBitForBit()
    {
        AcceptanceResult result = ForkAcceptance.Evaluate(Clean.Value);
        string report = ForkAcceptance.Text(ForkAcceptance.ToJson(result));
        output.WriteLine(report);
        // Reproducible report: FORK_ACCEPTANCE_REPORT=<file> dotnet test sim/Sim.sln --filter FullMatrixReportPassesAndReplaysBitForBit
        string? reportPath = Environment.GetEnvironmentVariable("FORK_ACCEPTANCE_REPORT");
        if (!string.IsNullOrEmpty(reportPath)) System.IO.File.WriteAllText(reportPath, report + "\n");
        Assert.True(result.Passed, string.Join("\n", result.AllErrors));
        Assert.Equal(Clean.Value.Profiles.Count * Clean.Value.PlayerCounts.Count, result.Contexts.Count);
        Assert.Equal(16, result.Contexts.Sum(c => c.Runs.Count));

        JsonObject first = ForkAcceptance.ToJson(result.Contexts[0].Runs[0]);
        foreach (string field in Clean.Value.ReportFields) Assert.True(first.ContainsKey(field), field);

        // Same seed, layout, profile and player count give the same run and the same state hash.
        Assert.Equal(report, ForkAcceptance.Text(ForkAcceptance.ToJson(ForkAcceptance.Evaluate(ForkFixture.Load()))));
    }

    public static IEnumerable<object[]> BrokenFixtures() =>
    [
        ["exit_unreachable", "goal exit_lane.exit unreachable"],
        ["same_route", "route_ids_not_distinct"],
        ["length_mismatch", "length_difference"],
        ["too_narrow_for_breed", "body of breed.large_white is 600 mm"],
    ];

    [Theory]
    [MemberData(nameof(BrokenFixtures))]
    public void BrokenFixtureFails(string breakage, string expectedError)
    {
        JsonObject root = ForkFixture.ReadJson();
        Break(root, breakage);
        AcceptanceResult result = ForkAcceptance.Evaluate(new ForkFixture(root));
        string[] errors = result.AllErrors.ToArray();
        output.WriteLine(breakage + ": " + string.Join("\n", errors));

        Assert.False(result.Passed);
        Assert.Equal(ForkAcceptance.Fail, result.Outcome);
        Assert.Contains(errors, e => e.Contains(expectedError, StringComparison.Ordinal));
        switch (breakage)
        {
            case "exit_unreachable":
                Assert.Contains(result.L1Errors, e => e.Contains("profile.no_exit", StringComparison.Ordinal));
                Assert.All(result.Contexts.SelectMany(c => c.Runs), r => Assert.Equal(ForkAcceptance.Fail, r.Outcome));
                Assert.All(result.Contexts.SelectMany(c => c.Runs).SelectMany(r => r.PlayerRuns), p => Assert.False(p.ReachedExit));
                break;
            case "same_route":
                Assert.Contains(result.FixtureErrors, e => e.StartsWith("fixture.route_ids_not_distinct", StringComparison.Ordinal));
                Assert.All(result.Contexts, c => Assert.Contains(c.Errors, e => e.StartsWith("route_ids_not_distinct", StringComparison.Ordinal)));
                break;
            case "length_mismatch":
                Assert.Contains(result.FixtureErrors, e => e.StartsWith("fixture.branch_length: service graph 32 m", StringComparison.Ordinal));
                Assert.All(result.Contexts, c => Assert.Contains(c.Errors, e => e.Contains("difference 14 m, expected 12 m", StringComparison.Ordinal)));
                break;
            case "too_narrow_for_breed":
                Assert.Contains(result.L1Errors, e => e.Contains("breed.large_white lacks mandatory route.service", StringComparison.Ordinal)
                    || e.Contains("profile.no_exit breed.large_white", StringComparison.Ordinal));
                Assert.All(result.Contexts.Where(c => c.ProfileId == "breed.pot_bellied"), c => Assert.True(c.Passed));
                Assert.All(result.Contexts.Where(c => c.ProfileId == "breed.large_white"), c => Assert.Equal(ForkAcceptance.Fail,
                    c.Runs.Single(r => r.BranchId == "service").Outcome));
                break;
        }
    }

    private static void Break(JsonObject root, string breakage)
    {
        JsonObject yardModule = root["modules"]!.AsArray().Single(m => m!["id"]!.GetValue<string>() == "module.fork_feed_yard")!.AsObject();
        JsonObject graph = yardModule["variations"]![0]!["graph"]!.AsObject();
        JsonArray edges = graph["edges"]!.AsArray();
        IEnumerable<JsonObject> Edges(Func<string, bool> id) => edges.Select(e => e!.AsObject()).Where(e => id(e["id"]!.GetValue<string>())).ToArray();
        switch (breakage)
        {
            case "exit_unreachable":
                // The passage from the merge to the exit lane is gone: no player can reach the exit on either branch.
                foreach (JsonObject e in Edges(id => id.StartsWith("leave", StringComparison.Ordinal))) edges.Remove(e);
                break;
            case "same_route":
                // The yard is tagged as the service route: both branches report one route.
                foreach (JsonObject e in Edges(id => id.StartsWith("yard", StringComparison.Ordinal))) e["routeIds"] = new JsonArray("route.service");
                root["fork"]!["branches"]![1]!["routeIds"] = new JsonArray("route.service");
                break;
            case "length_mismatch":
                // The service loop moves 1 m further from the yard: 32 m instead of the tunable 30 m.
                foreach (JsonNode? n in graph["nodes"]!.AsArray().Where(n => n!["id"]!.GetValue<string>() is "s1" or "s2"))
                    n!["positionMm"]![2] = 8500;
                break;
            case "too_narrow_for_breed":
                // The service corridor narrows below the large body width (0.60 m) but still fits the small one (0.30 m).
                foreach (JsonObject e in Edges(id => id.StartsWith("service", StringComparison.Ordinal))) e["clearanceMm"]!["width"] = 500;
                break;
            default:
                throw new ArgumentException(breakage);
        }
    }
}
