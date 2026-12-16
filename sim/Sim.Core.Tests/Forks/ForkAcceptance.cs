using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using Sim.Core.Bots;
using Sim.Core.Validator;

namespace Sim.Core.Tests.Forks;

/// <summary>Who sends ChooseBranch in a run, and the broken variants that must FAIL.</summary>
public enum ForkChoiceMode
{
    /// <summary>Every bot sends ChooseBranch for its branch once the fork is open.</summary>
    Bots,

    /// <summary>Bots stay silent; the choice comes as player input through the Test API (T0Session.Input).</summary>
    PlayerInput,

    /// <summary>Nobody sends ChooseBranch: the fork never locks.</summary>
    Silent,

    /// <summary>Bots send ChooseBranch, but the world has no handler for that kind: the world rejects the command.</summary>
    Unhandled,

    /// <summary>Bots send ChooseBranch with a branch index outside the fork: the fork handler refuses it.</summary>
    InvalidBranch,
}

/// <summary>What one player did in a branch run.</summary>
internal sealed record PlayerRun(int Slot, bool ReachedExit, long ExitTick, long BranchEntryTick, long DistanceMm,
    long GuardExposureTicks, IReadOnlyList<string> RouteIds, int MinClearanceMm, BranchInput? Input, long BranchDistanceMm);

/// <summary>One bot run of one branch in one context (profile, player count): the botAcceptance fields of ZR-15.</summary>
internal sealed record BranchRun(string ProfileId, string SizeClass, int Players, ulong Seed, string ContentVersion,
    string GameVersion, string BranchId, IReadOnlyList<string> RouteIds, long DistanceMm, long GuardExposureTicks,
    IReadOnlyList<string> Errors, IReadOnlyList<PlayerRun> PlayerRuns, long Ticks, long LockTick, ulong StateHash)
{
    public bool Passed => Errors.Count == 0;
    public string Outcome => Passed ? ForkAcceptance.Pass : ForkAcceptance.Fail;
}

/// <summary>Both branches of one context and the checks that compare them.</summary>
internal sealed record ContextResult(string ProfileId, int Players, IReadOnlyList<BranchRun> Runs, IReadOnlyList<string> Errors)
{
    public bool Passed => Errors.Count == 0 && Runs.All(r => r.Passed);
}

/// <summary>Full ZR-15.1 verdict: fixture geometry, Validator L1 before and after each choice, every context.</summary>
internal sealed record AcceptanceResult(ForkFixture Fixture, IReadOnlyList<string> FixtureErrors, IReadOnlyList<string> L1Errors,
    IReadOnlyList<ContextResult> Contexts)
{
    public bool Passed => FixtureErrors.Count == 0 && L1Errors.Count == 0 && Contexts.All(c => c.Passed);
    public string Outcome => Passed ? ForkAcceptance.Pass : ForkAcceptance.Fail;

    public IEnumerable<string> AllErrors => FixtureErrors.Concat(L1Errors)
        .Concat(Contexts.SelectMany(c => c.Errors.Select(e => $"{c.ProfileId}/{c.Players}p: {e}")))
        .Concat(Contexts.SelectMany(c => c.Runs).SelectMany(r => r.Errors.Select(e => $"{r.ProfileId}/{r.Players}p/{r.BranchId}: {e}")));
}

/// <summary>
/// Bot acceptance of a fork (ZR-15.1, ADR-008 T0): for every supported profile and player count, bots on every player
/// slot walk to the safe area, vote irreversible_fork for one branch, walk it through MoveTo input and leave through
/// the exit. The report carries the ZR-15 botAcceptance fields; exposure is measured, never derived from the multiplier.
/// </summary>
internal static class ForkAcceptance
{
    public const string Pass = "PASS", Fail = "FAIL";

    public static AcceptanceResult Evaluate(ForkFixture fixture)
    {
        var contexts = new List<ContextResult>();
        foreach (TraversalProfile profile in fixture.Profiles)
            foreach (int players in fixture.PlayerCounts)
                contexts.Add(RunContext(fixture, profile, players));
        return new AcceptanceResult(fixture, CheckFixture(fixture), CheckL1(fixture), contexts);
    }

    /// <summary>
    /// The fixture itself: each branch is a chain of edges from the trigger node, both chains end on one node,
    /// each branch edge carries exactly the branch routeIds, graph lengths equal the tunables, routeIds differ and
    /// the length difference equals botAcceptance.expectedLengthDifferenceMeters.
    /// </summary>
    public static List<string> CheckFixture(ForkFixture fixture)
    {
        var errors = new List<string>();
        string trigger = fixture.TriggerKeyPointId;
        string slot = fixture.ForkSlotId;
        var ends = new HashSet<string>(StringComparer.Ordinal);
        foreach (ForkBranch branch in fixture.Branches)
        {
            string at = trigger;
            int length = 0;
            foreach (string id in branch.EdgeIds)
            {
                PlacedEdge? edge = fixture.Edges.SingleOrDefault(e => e.Key == id);
                if (edge == null || edge.SlotId != slot)
                {
                    errors.Add($"fixture.branch_edge: {branch.Id} edge {id} is not an edge of slot {slot}");
                    continue;
                }
                if (slot + "." + edge.From != at) errors.Add($"fixture.branch_chain: {branch.Id} edge {id} does not start at {at}");
                if (!edge.RouteIds.OrderBy(r => r, StringComparer.Ordinal).SequenceEqual(branch.RouteIds.OrderBy(r => r, StringComparer.Ordinal)))
                    errors.Add($"fixture.branch_routes: {branch.Id} edge {id} carries [{string.Join(",", edge.RouteIds)}]");
                at = slot + "." + edge.To;
                length += edge.LengthMm;
            }
            ends.Add(at);
            if (length != branch.TunableLengthMm)
                errors.Add(Invariant($"fixture.branch_length: {branch.Id} graph {length / 1000.0} m, tunable {branch.TunableLengthMm / 1000.0} m"));
        }
        if (ends.Count != 1) errors.Add("fixture.branch_merge: branches end on different nodes " + string.Join(",", ends.Order(StringComparer.Ordinal)));
        if (fixture.ExpectDistinctRouteIds)
        {
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (string route in fixture.Branches.SelectMany(b => b.RouteIds.Distinct(StringComparer.Ordinal)))
                if (!seen.Add(route)) errors.Add("fixture.route_ids_not_distinct: " + route);
        }
        int[] lengths = fixture.Branches.Select(b => b.TunableLengthMm).ToArray();
        if (lengths.Max() - lengths.Min() != fixture.ExpectedLengthDifferenceMm)
            errors.Add(Invariant($"fixture.length_difference: tunables differ by {(lengths.Max() - lengths.Min()) / 1000.0} m, botAcceptance expects {fixture.ExpectedLengthDifferenceMm / 1000.0} m"));
        return errors;
    }

    /// <summary>L1 before the choice (both branches, min routes per profile) and as a separate mission state per locked branch.</summary>
    public static List<string> CheckL1(ForkFixture fixture)
    {
        var errors = new List<string>();
        var allRoutes = fixture.Branches.SelectMany(b => b.RouteIds).ToHashSet(StringComparer.Ordinal);
        ValidationReport before = fixture.ValidateL1(null);
        foreach (ValidationIssue issue in before.Issues)
            errors.Add($"l1.before_choice: {issue.Code} {issue.Subject}");
        foreach (ProfileRoutes p in before.Profiles.Where(p => p.ReachesExit)) // no exit is reported as profile.no_exit
            foreach (string route in allRoutes.Where(r => !p.MandatoryRoutes.Contains(r)).Order(StringComparer.Ordinal))
                errors.Add($"l1.before_choice: {p.ProfileId} lacks mandatory {route}");

        foreach (ForkBranch branch in fixture.Branches)
        {
            ValidationReport after = fixture.ValidateL1(branch.Id);
            var closedRoutes = allRoutes.Except(branch.RouteIds, StringComparer.Ordinal).ToHashSet(StringComparer.Ordinal);
            // The closed branch's route is unusable by design after the lock; any other finding is a failure.
            foreach (ValidationIssue issue in after.Issues.Where(i => !(i.Code == "route.unreachable" && closedRoutes.Contains(i.Subject))))
                errors.Add($"l1.after_{branch.Id}: {issue.Code} {issue.Subject}");
            foreach (ProfileRoutes p in after.Profiles)
            {
                if (!p.ReachesExit) continue; // reported as profile.no_exit above
                foreach (string route in branch.RouteIds.Where(r => !p.MandatoryRoutes.Contains(r)))
                    errors.Add($"l1.after_{branch.Id}: {p.ProfileId} lacks mandatory {route}");
                foreach (string route in p.OptionalRoutes.Where(closedRoutes.Contains))
                    errors.Add($"l1.after_{branch.Id}: closed {route} is still usable by {p.ProfileId}");
            }
        }
        return errors;
    }

    /// <summary>Both branches with the same seed, layout, profile, farm memory and player count, then the pair checks.</summary>
    public static ContextResult RunContext(ForkFixture fixture, TraversalProfile profile, int players, ForkChoiceMode mode = ForkChoiceMode.Bots)
    {
        var runs = fixture.Branches.Select(b => RunBranch(fixture, profile, players, b.Id, mode)).ToArray();
        var errors = new List<string>();
        if (fixture.ExpectDistinctRouteIds)
        {
            for (int i = 0; i < runs.Length; i++)
                for (int j = i + 1; j < runs.Length; j++)
                {
                    var shared = runs[i].RouteIds.Intersect(runs[j].RouteIds, StringComparer.Ordinal).ToArray();
                    if (shared.Length > 0 || runs[i].RouteIds.Count == 0 || runs[j].RouteIds.Count == 0)
                        errors.Add($"route_ids_not_distinct: {runs[i].BranchId} [{string.Join(",", runs[i].RouteIds)}], " +
                                   $"{runs[j].BranchId} [{string.Join(",", runs[j].RouteIds)}]");
                }
        }
        if (runs.Length == 2)
        {
            for (int slot = 1; slot <= players; slot++)
            {
                PlayerRun? a = runs[0].PlayerRuns.SingleOrDefault(p => p.Slot == slot);
                PlayerRun? b = runs[1].PlayerRuns.SingleOrDefault(p => p.Slot == slot);
                if (a == null || b == null || !a.ReachedExit || !b.ReachedExit) continue; // the run already failed
                long difference = Math.Abs(a.DistanceMm - b.DistanceMm);
                if (difference != fixture.ExpectedLengthDifferenceMm)
                    errors.Add(Invariant($"length_difference: player {slot} walked {a.DistanceMm / 1000.0} m ({runs[0].BranchId}) and {b.DistanceMm / 1000.0} m ({runs[1].BranchId}), difference {difference / 1000.0} m, expected {fixture.ExpectedLengthDifferenceMm / 1000.0} m"));
            }
        }
        return new ContextResult(profile.Id, players, runs, errors);
    }

    public static BranchRun RunBranch(ForkFixture fixture, TraversalProfile profile, int players, string branchId,
        ForkChoiceMode mode = ForkChoiceMode.Bots)
    {
        ForkBranch branch = fixture.Branch(branchId);
        T0Stage stage = fixture.Stage(profile.Id, players);
        var session = new T0Session([stage], new T0Config(players: players, siblings: 0, moveSpeedMps: fixture.MoveSpeedMps));
        session.SetSeed(fixture.Seed);
        T0World world = session.Load(stage.StageId);
        T0Map map = world.Map;
        var errors = new List<string>();

        T0KeyPoint safeArea = map.FindKeyPoint(fixture.TriggerKeyPointId) ?? throw new ArgumentException("No trigger key point");
        T0KeyPoint post = map.FindKeyPoint(fixture.GuardKeyPointId) ?? throw new ArgumentException("No guard key point");
        T0KeyPoint exit = map.Exits[0];
        string mergeNode = fixture.Edges.Single(edge => edge.Key == branch.EdgeIds[^1]).To;
        var waypoints = branch.WaypointNodeIds.Append(mergeNode).Select(n =>
        {
            var p = fixture.Node(fixture.ForkSlotId + "." + n);
            return (fixture.ForkSlotId + "." + n, p.X, p.Z);
        }).ToArray();

        var (cellRoutes, cellClearance) = Coverage(fixture, map);
        var gate = new ForkGate(new IrreversibleForkState(fixture.ForkId, fixture.Branches.Select(b => b.Id).ToArray()), fixture.StaggerTicks);
        var vote = new CoopVoteSession();
        string[] branchIds = fixture.Branches.Select(b => b.Id).ToArray();
        var handler = new ForkCommandHandler(world, gate, vote, fixture.ForkId, branchIds, safeArea);
        // Unhandled: the fork still runs with the world (opens, ticks), but on another kind, so the world has no
        // handler for the bots' ChooseBranch and rejects it.
        world.SetCommandHandler(mode == ForkChoiceMode.Unhandled ? ForkCommandKind.ChooseBranch + 1 : ForkCommandKind.ChooseBranch, handler);
        int branchIndex = mode == ForkChoiceMode.InvalidBranch ? branchIds.Length : Array.IndexOf(branchIds, branchId);
        bool botsChoose = mode is ForkChoiceMode.Bots or ForkChoiceMode.Unhandled or ForkChoiceMode.InvalidBranch;
        bool inputSent = false;
        var bots = new ForkBot[players];
        var walked = new HashSet<int>[players];
        var exposure = new long[players];
        for (int i = 0; i < players; i++)
        {
            int slot = i + 1;
            bots[i] = new ForkBot(world, slot, gate, branchId, safeArea, exit, waypoints, branchIndex, botsChoose);
            world.SetController(slot, bots[i]);
            vote.SetParticipant(slot, ControllerKind.Bot);
            walked[i] = new HashSet<int> { map.CellOf(world.Pigs[i].X, world.Pigs[i].Z) };
        }

        long radius2 = (long)fixture.GuardSightRadiusMm * fixture.GuardSightRadiusMm;
        while (world.Tick < fixture.TimeLimitTicks && bots.Any(b => b.State is not (ForkBot.Phase.Done or ForkBot.Phase.Failed)))
        {
            if (mode == ForkChoiceMode.PlayerInput && !inputSent && gate.Fork.IsOpened)
            {
                // Players press "choose" for the next tick: the same command kind and queue the bots use.
                inputSent = true;
                for (int slot = 1; slot <= players; slot++)
                    if (!session.Input(slot, world.Tick + 1, [(ForkCommandKind.ChooseBranch, branchIndex, 0)]))
                        errors.Add($"player {slot}: Test API input ChooseBranch refused");
            }
            world.Step(1);
            long tick = world.Tick;
            for (int i = 0; i < players; i++)
            {
                T0Pig pig = world.Pigs[i];
                walked[i].Add(map.CellOf(pig.X, pig.Z));
                long dx = pig.X - post.X, dz = pig.Z - post.Z;
                if (dx * dx + dz * dz <= radius2) exposure[i]++;
                if (bots[i].BranchEntryTick == tick && !gate.Fork.TryPassThrough(bots[i].PlayerSlot, branchId))
                    errors.Add($"player {bots[i].PlayerSlot}: branch {branchId} closed behind an earlier player");
            }
        }

        if (!gate.Fork.IsLocked)
            errors.Add(gate.Fork.IsOpened
                ? "fork not locked: no ChooseBranch command passed the irreversible_fork vote"
                : "fork not locked: not every player reached the safe area " + fixture.TriggerKeyPointId);
        else if (gate.Fork.LockedBranchId != branchId)
            errors.Add($"fork locked on {gate.Fork.LockedBranchId}, bots chose {branchId}");
        if (handler.Refused > 0) errors.Add(Invariant($"{handler.Refused} ChooseBranch command(s) refused by the fork"));
        foreach (ForkBranch other in fixture.Branches.Where(b => b.Id != branchId))
            if (gate.Fork.IsBranchOpen(other.Id)) errors.Add($"branch {other.Id} is open after locking {branchId}");

        var playerRuns = new List<PlayerRun>();
        for (int i = 0; i < players; i++)
        {
            ForkBot bot = bots[i];
            int slot = bot.PlayerSlot;
            BranchInput? input = handler.AcceptedInputs.GetValueOrDefault(slot);
            if (input?.BranchId != branchId) errors.Add(Invariant($"player {slot}: no accepted input for {branchId}"));
            if (bot.State == ForkBot.Phase.Done && bot.BranchDistanceMm != branch.TunableLengthMm)
                errors.Add(Invariant($"player {slot}: walked {bot.BranchDistanceMm} mm on {branchId}, expected {branch.TunableLengthMm} mm"));
            if (bot.Error != null) errors.Add(bot.Error);
            else if (bot.State != ForkBot.Phase.Done)
                errors.Add(Invariant($"player {slot}: exit not reached in {fixture.TimeLimitTicks / SimTick.Hz} s (state {bot.State})"));

            var routes = new SortedSet<string>(StringComparer.Ordinal);
            int minClearance = int.MaxValue;
            foreach (int cell in walked[i])
            {
                if (!cellRoutes.TryGetValue(cell, out var cellRouteSet))
                {
                    errors.Add(Invariant($"player {slot}: walked cell {cell} that no fixture edge covers"));
                    continue;
                }
                routes.UnionWith(cellRouteSet);
                minClearance = Math.Min(minClearance, cellClearance[cell]);
            }
            if (bot.State == ForkBot.Phase.Done && !routes.SetEquals(branch.RouteIds))
                errors.Add($"player {slot}: walked routeIds [{string.Join(",", routes)}], branch {branchId} has [{string.Join(",", branch.RouteIds)}]");
            if (minClearance < profile.WidthMm)
                errors.Add(Invariant($"player {slot}: walked a passage {minClearance} mm wide, body of {profile.Id} is {profile.WidthMm} mm"));
            playerRuns.Add(new PlayerRun(slot, bot.State == ForkBot.Phase.Done, bot.ExitTick, bot.BranchEntryTick,
                world.Pigs[i].MovedMm, exposure[i], routes.ToArray(), minClearance == int.MaxValue ? 0 : minClearance,
                input, bot.BranchDistanceMm));
        }
        if (world.UnreachableGoals > 0) errors.Add(Invariant($"{world.UnreachableGoals} MoveTo goal(s) unreachable"));
        if (world.RejectedCommands > 0) errors.Add(Invariant($"{world.RejectedCommands} command(s) rejected"));

        var runRoutes = playerRuns.SelectMany(p => p.RouteIds).Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal).ToArray();
        return new BranchRun(profile.Id, profile.SizeClass, players, fixture.Seed, fixture.ContentVersion, fixture.GameVersion,
            branchId, runRoutes, playerRuns.Max(p => p.DistanceMm), playerRuns.Max(p => p.GuardExposureTicks), errors, playerRuns,
            world.Tick, gate.LockTick, world.StateHash());
    }

    /// <summary>
    /// Per 1 m cell of the T0 map: route ids shared by every fixture edge on the cell (a junction cell belongs to no
    /// branch) and the widest clearance offered there. Edges are axis-aligned, rasterised like <see cref="T0Map"/>.
    /// </summary>
    private static (Dictionary<int, HashSet<string>> Routes, Dictionary<int, int> Clearance) Coverage(ForkFixture fixture, T0Map map)
    {
        var routes = new Dictionary<int, HashSet<string>>();
        var clearance = new Dictionary<int, int>();
        int CellX(int x) => Math.Min((x - map.MinXMm) / T0Map.CellMm, map.Width - 1);
        int CellZ(int z) => Math.Min((z - map.MinZMm) / T0Map.CellMm, map.Depth - 1);
        foreach (PlacedEdge edge in fixture.Edges)
        {
            int x0 = CellX(Math.Min(edge.FromX, edge.ToX)), x1 = CellX(Math.Max(edge.FromX, edge.ToX));
            int z0 = CellZ(Math.Min(edge.FromZ, edge.ToZ)), z1 = CellZ(Math.Max(edge.FromZ, edge.ToZ));
            for (int x = x0; x <= x1; x++)
                for (int z = z0; z <= z1; z++)
                {
                    int cell = z * map.Width + x;
                    if (routes.TryGetValue(cell, out var set)) set.IntersectWith(edge.RouteIds);
                    else routes.Add(cell, new HashSet<string>(edge.RouteIds, StringComparer.Ordinal));
                    clearance[cell] = Math.Max(clearance.GetValueOrDefault(cell), edge.ClearanceWidthMm);
                }
        }
        return (routes, clearance);
    }

    // ------------------------------------------------------------------ report

    private static readonly JsonSerializerOptions Compact = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    /// <summary>Compact UTF-8 JSON text of a report (no escaping of '+' in versions).</summary>
    public static string Text(JsonNode report) => report.ToJsonString(Compact);

    public static double Meters(long mm) => mm / 1000.0;

    public static double Seconds(long ticks) => Math.Round(ticks / (double)SimTick.Hz, 3);

    /// <summary>Report of one branch run; keys in ordinal order, so equal runs give equal bytes.</summary>
    public static JsonObject ToJson(BranchRun run) => Obj(
        ("branchId", run.BranchId),
        ("contentVersion", run.ContentVersion),
        ("distanceMeters", Meters(run.DistanceMm)),
        ("errors", Arr(run.Errors)),
        ("gameVersion", run.GameVersion),
        ("guardExposureSeconds", Seconds(run.GuardExposureTicks)),
        ("lockTick", run.LockTick),
        ("outcome", run.Outcome),
        ("players", run.Players),
        ("perPlayer", new JsonArray(run.PlayerRuns.Select(p => (JsonNode)Obj(
            ("branchEntryTick", p.BranchEntryTick),
            ("distanceMeters", Meters(p.DistanceMm)),
            ("exitTick", p.ExitTick),
            ("guardExposureSeconds", Seconds(p.GuardExposureTicks)),
            ("minClearanceMm", p.MinClearanceMm),
            ("reachedExit", p.ReachedExit),
            ("routeIds", Arr(p.RouteIds)),
            ("slot", p.Slot))).ToArray())),
        ("profileId", run.ProfileId),
        ("routeIds", Arr(run.RouteIds)),
        ("seed", run.Seed.ToString(CultureInfo.InvariantCulture)),
        ("sizeClass", run.SizeClass),
        ("stateHash", run.StateHash.ToString("x16", CultureInfo.InvariantCulture)),
        ("ticks", run.Ticks));

    public static JsonObject ToJson(AcceptanceResult result) => Obj(
        ("contexts", new JsonArray(result.Contexts.Select(c => (JsonNode)Obj(
            ("errors", Arr(c.Errors)),
            ("outcome", c.Passed ? Pass : Fail),
            ("players", c.Players),
            ("profileId", c.ProfileId),
            ("runs", new JsonArray(c.Runs.Select(r => (JsonNode)ToJson(r)).ToArray())))).ToArray())),
        ("contentVersion", result.Fixture.ContentVersion),
        ("expectedLengthDifferenceMeters", Meters(result.Fixture.ExpectedLengthDifferenceMm)),
        ("fixtureErrors", Arr(result.FixtureErrors)),
        ("fixtureId", result.Fixture.FixtureId),
        ("forkId", result.Fixture.ForkId),
        ("gameVersion", result.Fixture.GameVersion),
        ("l1Errors", Arr(result.L1Errors)),
        ("outcome", result.Outcome),
        ("seed", result.Fixture.Seed.ToString(CultureInfo.InvariantCulture)));

    private static JsonObject Obj(params (string Key, JsonNode? Value)[] items)
    {
        var obj = new JsonObject();
        foreach (var (key, value) in items.OrderBy(i => i.Key, StringComparer.Ordinal)) obj.Add(key, value);
        return obj;
    }

    private static JsonArray Arr(IEnumerable<string> values) => new(values.Select(v => (JsonNode?)JsonValue.Create(v)).ToArray());

    private static string Invariant(FormattableString value) => FormattableString.Invariant(value);
}
