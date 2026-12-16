using System;
using System.Linq;
using System.Text.Json;
using Sim.Core.Tests.Forks;

namespace Sim.Runner;

internal static class ForkMode
{
    public static int Run(RunnerOptions options)
    {
        string path = options.ReportPath ?? throw new ArgumentException("--mode fork requires --report");
        var fixture = new ForkFixture(ForkFixture.ReadJson(), options.ForkSeed);
        AcceptanceResult result = ForkAcceptance.Evaluate(fixture);
        var runs = result.Contexts.SelectMany(context => context.Runs.Select(run => ReportRun(result, context, run)));
        Program.WriteReport(path, new { fixtureId = fixture.ForkId, runs }, JsonSerializerOptions.Web);
        return result.Passed ? 0 : 1;
    }

    private static object ReportRun(AcceptanceResult result, ContextResult context, BranchRun run)
    {
        string[] errors = result.FixtureErrors.Concat(result.L1Errors).Concat(context.Errors).Concat(run.Errors).ToArray();
        return new
        {
            contextId = FormattableString.Invariant($"{run.ProfileId}/{run.Players}p"),
            run.Seed,
            layoutId = result.Fixture.FixtureId,
            run.ProfileId,
            farmMemoryId = "clean",
            run.ContentVersion,
            gameVersion = run.GameVersion.Split('+')[0],
            players = run.PlayerRuns.Select(player => new
            {
                playerId = PlayerId(player), breedId = run.ProfileId, sizeId = run.SizeClass,
            }),
            run.BranchId,
            run.RouteIds,
            distanceMeters = ForkAcceptance.Meters(run.PlayerRuns.Max(player => player.BranchDistanceMm)),
            guardExposureSeconds = ForkAcceptance.Seconds(run.GuardExposureTicks),
            outcome = errors.Length == 0 ? "pass" : "fail",
            errors,
            playerEvidence = run.PlayerRuns.Select(player => new
            {
                playerId = PlayerId(player),
                branchInput = player.Input is { } input ? new { input.BranchId, source = "gameplay", input.Tick } : null,
                exitTick = player.ReachedExit ? player.ExitTick : (long?)null,
            }),
        };
    }

    private static string PlayerId(PlayerRun player) => FormattableString.Invariant($"p{player.Slot}");
}
