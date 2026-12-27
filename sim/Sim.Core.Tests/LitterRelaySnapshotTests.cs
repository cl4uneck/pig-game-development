using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using System.Text.Json;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// M3-SIM-LITTER-RESUME (R16, R18-R23, ADR-006): litter relay state survives a RunSave snapshot,
/// keeps canonical order and rejects corrupted or inconsistent sections before live state changes.
/// </summary>
public class LitterRelaySnapshotTests
{
    private const ulong RunSeed = 4242UL;
    private const string Layout = "layout.test.v1";
    private static readonly string ContentVersion = new('a', 64);
    private const string GameVersion = "0.3.0";
    private const string CreatedUtc = "2026-12-16T00:00:00Z";

    private static readonly float[] ThresholdsKg = { 2f, 4f, 6f };
    private static readonly string[] SkillPool = { "quick_snout", "quiet_snout", "steady_runner", "rested_runner" };
    private static readonly string[] LitterTraits = { "hardy_snout", "night_eyes" };

    private static LitterRelayState CreateState(
        ulong runSeed = RunSeed,
        int siblingCount = 5,
        float birthWeightKg = 1.5f,
        float offscreenGrowthFactor = 0.5f,
        long choiceTimeoutTicks = 100L)
    {
        var seeds = new List<SiblingSeed>(siblingCount);
        for (int i = 1; i <= siblingCount; i++)
            seeds.Add(new SiblingSeed(i, birthWeightKg));
        return new LitterRelayState(seeds, runSeed, ThresholdsKg, SkillPool, LitterTraits,
            offscreenGrowthFactor, choiceTimeoutTicks);
    }

    private static SimWorldState CreateWorld(ulong runSeed = RunSeed, long tick = 0, LitterRelayState? litter = null)
    {
        var world = new SimWorldState(tick, new RngStreams(runSeed));
        if (litter == null)
            world.AddPig(new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 0));
        else
            foreach (var pig in litter.Siblings)
                world.AddPig(new PigSnapshot(pig.Id, default, default, pig.ControllerPeerId));
        return world;
    }

    private sealed record Npc(int PlayerSlot) : IController
    {
        public ControllerKind Kind => ControllerKind.Ai;
        public void CollectCommands(long tick, CommandQueue queue) { }
    }

    [Fact]
    public void SaveBetweenChoiceAndBeginTickRestoresGuestInput()
    {
        var world = CreateWorld();
        var relay = CreateState(siblingCount: 1);
        var assignments = new LitterControllerAssignments(world);
        assignments.Bind(1, new Npc(7));
        IController Controller(int pig, ulong peer) => peer == 0
            ? new Npc(7) : new RemoteInputController(world, assignments, pig, 7);
        var lifecycle = new PlayerLifecycle(relay, new SafeJoinGate(), new DeathClipTimeline(), assignments, Controller);
        lifecycle.Register(4, 7);
        lifecycle.RequestJoin(4, 0);
        lifecycle.ResolveJoins(0, JoinUnsafeFlags.None);
        assignments.BeginTick();
        world.ConfirmInput(1, 1);
        lifecycle.QueueChoice(4, 1, 1);
        lifecycle.AdvanceChoices(1, new Dictionary<int, Vector3>());
        Assert.Equal(1, relay.GetControlledPigId(4));
        Assert.Equal(0UL, world.Capture().Pigs[0].ControllerPeerId);

        new EscapeRunSnapshot(RunFlow.Start(1)).StoreIn(world);
        LitterRelaySnapshot.Capture(relay).StoreIn(world, assignments);
        var save = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        int Run()
        {
            int accepted = 0;
            var queue = new CommandQueue();
            var output = new List<SimCommand>();
            for (int i = 0; i < 600; i++)
            {
                long tick = assignments.BeginTick();
                Assert.Equal(i + 2, tick);
                var remote = Assert.IsType<RemoteInputController>(assignments.GetController(1));
                var command = new SimCommand(tick + 1, 7, 0, 1);
                Assert.False(remote.TryReceive(5, command));
                if (remote.TryReceive(4, command)) accepted++;
                assignments.CollectCommands(queue);
                output.Clear();
                Assert.Equal(i == 0 ? 0 : 1, queue.DrainThrough(tick, output));
                if (i == 0) Assert.Null(world.Capture().GetConfirmedInputTick(1));
                else Assert.True(remote.TryConfirmApplied(Assert.Single(output)));
            }
            return accepted;
        }
        Assert.Equal(600, Run());
        var continuous = world.Capture().ComputeWorldHash();
        for (int i = 0; i < 2; i++)
        {
            var stale = Assert.IsType<RemoteInputController>(assignments.GetController(1));
            var result = LitterRelaySnapshot.RestoreRunSave(save, world, relay, assignments, Controller);
            Assert.True(result.IsSuccess, result.ErrorMessage);
            Assert.Equal(1, world.Tick);
            Assert.Equal(1, EscapeRunSnapshot.Restore(world.Capture()).Flow.Generation);
            Assert.Equal(0UL, world.Capture().Pigs[0].ControllerPeerId);
            Assert.Equal(1, world.Capture().GetConfirmedInputTick(1));
            Assert.IsType<Npc>(assignments.GetController(1));
            Assert.False(stale.TryReceive(4, new SimCommand(2, 7, 0, 1)));
            LitterRelaySnapshot.Capture(relay).StoreIn(world, assignments);
            Assert.Equal(save.Payload, RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc).Payload);
            Assert.Equal(600, Run());
            Assert.Equal(601, world.Capture().GetConfirmedInputTick(1));
            Assert.Equal(continuous, world.Capture().ComputeWorldHash());
        }
    }

    [Fact]
    public void ColdLoadRestoresSimultaneousChoicesInPigOrder()
    {
        var relay = CreateState(siblingCount: 2);
        var source = CreateWorld(tick: 8, litter: relay);
        var schedule = new LitterControllerAssignments(source);
        foreach (int pig in new[] { 2, 1 })
        {
            ulong peer = (ulong)(pig + 3);
            schedule.Bind(pig, new Npc(pig));
            Assert.True(schedule.TryScheduleControllerChange(9, pig, peer,
                new RemoteInputController(source, schedule, pig, pig)));
            relay.JoinPlayer(peer, 8);
            Assert.True(relay.TrySelectSibling(peer, pig));
        }
        var capture = LitterRelaySnapshot.Capture(relay);
        capture.StoreIn(source, schedule);
        var save = RunSaveSnapshot.Create(source, Layout, ContentVersion, GameVersion, CreatedUtc);
        var target = CreateState(siblingCount: 1);
        var world = new SimWorldState(rng: new RngStreams(RunSeed));
        var bindings = new LitterControllerAssignments(world);
        var result = LitterRelaySnapshot.RestoreRunSave(save, world, target, bindings,
            (pig, peer) => peer == 0 ? new Npc(pig) : new RemoteInputController(world, bindings, pig, pig));
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(source.Capture().ComputeWorldHash(), world.Capture().ComputeWorldHash());
        AssertSameSnapshot(relay, target);
        Assert.Equal(9, bindings.BeginTick());
        schedule.BeginTick();
        Assert.Equal(source.Capture().ComputeWorldHash(), world.Capture().ComputeWorldHash());
        foreach (int pig in new[] { 1, 2 })
        {
            var remote = Assert.IsType<RemoteInputController>(bindings.GetController(pig));
            var command = new SimCommand(10, pig, 1, 1);
            Assert.False(remote.TryReceive((ulong)(6 - pig), command));
            Assert.True(remote.TryReceive((ulong)(pig + 3), command));
        }
    }

    [Fact]
    public void UnconfirmedChoiceCannotBeStoredOrAdopted()
    {
        var world = CreateWorld(tick: 1);
        var relay = CreateState(siblingCount: 1);
        relay.JoinPlayer(4, 0);
        Assert.True(relay.TrySelectSibling(4, 1));
        var assignments = new LitterControllerAssignments(world);
        assignments.Bind(1, new Npc(7));
        var capture = LitterRelaySnapshot.Capture(relay);
        var before = world.Capture().ComputeWorldHash();
        Assert.Throws<InvalidOperationException>(() => capture.StoreIn(world));
        Assert.False(assignments.TryScheduleControllerChange(2, 1, 4, new Npc(8)));
        Assert.Throws<InvalidOperationException>(() => capture.StoreIn(world, assignments));
        Assert.True(assignments.TryScheduleControllerChange(2, 1, 5, new Npc(7)));
        Assert.Throws<InvalidOperationException>(() => capture.StoreIn(world, assignments));
        Assert.Equal(before, world.Capture().ComputeWorldHash());

        // Replacing the world invalidates the pending queue, even at the same tick.
        var fresh = new LitterControllerAssignments(world);
        fresh.Bind(1, new Npc(7));
        Assert.True(fresh.TryScheduleControllerChange(2, 1, 4, new RemoteInputController(world, fresh, 1, 7)));
        world.Apply(world.Capture());
        Assert.Throws<InvalidOperationException>(() => capture.StoreIn(world, fresh));

        // A save from the old path has no record of an accepted transition.
        world.SetPrivateState(LitterRelaySnapshot.SectionKey, capture.Bytes.Span);
        Assert.Throws<FormatException>(() => LitterRelaySnapshot.Restore(world.Capture()));
        world.ChangeController(1, 5);
        Assert.Throws<FormatException>(() => LitterRelaySnapshot.Restore(world.Capture()));
    }

    [Fact]
    public void DisconnectReturnsToNpcOnlyOnNextTickAndDoesNotReviveTheOldOwner()
    {
        var relay = CreateState(siblingCount: 1);
        relay.JoinPlayer(4, 0);
        Assert.True(relay.TrySelectSibling(4, 1));
        var world = CreateWorld(tick: 12, litter: relay);
        var assignments = new LitterControllerAssignments(world);
        IController Controller(int pig, ulong peer) => peer == 0
            ? new Npc(7) : new RemoteInputController(world, assignments, pig, 7);
        assignments.Bind(1, Controller(1, 4));
        world.ConfirmInput(1, 12);
        Assert.True(assignments.TryScheduleControllerChange(13, 1, 0, new Npc(7)));
        Assert.True(relay.DisconnectPlayer(4));
        LitterRelaySnapshot.Capture(relay).StoreIn(world, assignments);
        var save = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        Assert.True(LitterRelaySnapshot.RestoreRunSave(save, world, relay, assignments, Controller).IsSuccess);
        var old = Assert.IsType<RemoteInputController>(assignments.GetController(1));
        Assert.Equal(4UL, world.Capture().Pigs[0].ControllerPeerId);
        Assert.Equal(12, world.Capture().GetConfirmedInputTick(1));
        Assert.Equal(13, assignments.BeginTick());
        Assert.IsType<Npc>(assignments.GetController(1));
        Assert.False(old.TryReceive(4, new SimCommand(14, 7, 1, 1)));
        Assert.Equal(0UL, world.Capture().Pigs[0].ControllerPeerId);
        Assert.Null(world.Capture().GetConfirmedInputTick(1));
        LitterRelaySnapshot.Capture(relay).StoreIn(world);
        var stable = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        Assert.True(LitterRelaySnapshot.RestoreRunSave(stable, world, relay).IsSuccess);
        Assert.Equal(0UL, world.Capture().Pigs[0].ControllerPeerId);
    }

    [Theory]
    [InlineData("tick")]
    [InlineData("owner")]
    [InlineData("missing")]
    [InlineData("escape")]
    [InlineData("slot")]
    [InlineData("unbound")]
    public void FailedCombinedRestorePreservesWorldLitterAndPendingChange(string fault)
    {
        var source = CreateWorld(tick: 1);
        var relay = CreateState(siblingCount: 1);
        var schedule = new LitterControllerAssignments(source);
        schedule.Bind(1, new Npc(7));
        Assert.True(schedule.TryScheduleControllerChange(2, 1, 4, new RemoteInputController(source, schedule, 1, 7)));
        relay.JoinPlayer(4, 0);
        Assert.True(relay.TrySelectSibling(4, 1));
        LitterRelaySnapshot.Capture(relay).StoreIn(source, schedule);
        new EscapeRunSnapshot(RunFlow.Start(1)).StoreIn(source);
        string key = LitterRelaySnapshot.ChangesKey;
        var data = source.Capture().PrivateState.Single(s => s.Key == key).Data.ToArray();
        if (fault == "tick" || fault == "owner")
        {
            data[fault == "tick" ? 0 : data.Length - 1] ^= 1;
            source.SetPrivateState(key, data);
        }
        if (fault == "missing") source.RemovePrivateState(key);
        if (fault == "escape") source.SetPrivateState(EscapeRunSnapshot.SectionKey, new byte[] { 0 });
        var save = RunSaveSnapshot.Create(source, Layout, ContentVersion, GameVersion, CreatedUtc);
        var live = CreateWorld(tick: 17);
        live.Rng!.Get("herd").NextUInt();
        var target = CreateState();
        var original = target.GetSibling(1);
        var hash = live.Capture().ComputeWorldHash();
        var assignments = new LitterControllerAssignments(live);
        var npc = new Npc(2);
        assignments.Bind(1, npc);
        var pending = new RemoteInputController(live, assignments, 1, 2);
        Assert.True(assignments.TryScheduleControllerChange(18, 1, 9, pending));
        var result = fault == "unbound" ? LitterRelaySnapshot.RestoreRunSave(save, live, target)
            : LitterRelaySnapshot.RestoreRunSave(save, live, target, assignments,
                (pig, peer) => peer == 0 ? new Npc(2) : new RemoteInputController(live, assignments, pig, fault == "slot" ? 3 : 2));
        Assert.Equal(SaveErrorCode.InvariantViolation, result.ErrorCode);
        Assert.Equal(hash, live.Capture().ComputeWorldHash());
        Assert.Same(original, target.GetSibling(1));
        Assert.Same(npc, assignments.GetController(1));
        Assert.Equal(18, assignments.BeginTick());
        Assert.Same(pending, assignments.GetController(1));
        Assert.True(pending.TryReceive(9, new SimCommand(19, 2, 0, 1)));
    }

    private static byte[] Store(LitterRelayState state, SimWorldState world)
    {
        LitterRelaySnapshot.Capture(state).StoreIn(world);
        return world.Capture().PrivateState.Single(s => s.Key == LitterRelaySnapshot.SectionKey).Data.ToArray();
    }

    private static LitterRelayState RoundTrip(LitterRelayState state, ulong runSeed = RunSeed)
    {
        var world = CreateWorld(runSeed, litter: state);
        Store(state, world);
        return LitterRelaySnapshot.Restore(world.Capture());
    }

    private static LitterRelayState RoundTripThroughRunSave(LitterRelayState state, ulong runSeed = RunSeed)
    {
        var sourceWorld = CreateWorld(runSeed, tick: 25, litter: state);
        Store(state, sourceWorld);
        SaveEnvelope envelope = RunSaveSnapshot.Create(sourceWorld, Layout, ContentVersion, GameVersion, CreatedUtc);
        SaveEnvelope saved = JsonSerializer.Deserialize<SaveEnvelope>(JsonSerializer.SerializeToUtf8Bytes(envelope))!;

        var targetWorld = CreateWorld(runSeed, tick: 0);
        var target = CreateState(siblingCount: 1);
        SaveOperationResult<string> result = LitterRelaySnapshot.RestoreRunSave(saved, targetWorld, target);
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(Layout, result.Value);
        Assert.Equal(sourceWorld.Capture().ComputeWorldHash(), targetWorld.Capture().ComputeWorldHash());
        return target;
    }

    /// <summary>
    /// Feeding crosses the first threshold for free NPC siblings, then a controlled pig dies,
    /// the owner selects another sibling and the litter grows halfway to the next threshold.
    /// </summary>
    private static LitterRelayState BuildLitterAtSavePoint()
    {
        LitterRelayState state = CreateState();
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(10, 0).Outcome);
        Assert.True(state.TrySelectSibling(10, 1));
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(20, 0).Outcome);
        Assert.True(state.TrySelectSibling(20, 2));

        // Feeding: free NPC siblings 3, 4, 5 go 1.5 -> 2.0 and unlock one skill at threshold 1.
        state.ApplyOffscreenGrowthFromPlayerGain(1f);

        // Death of peer 20's pig and subsequent sibling choice.
        Assert.Equal(DeathOutcome.AwaitingSiblingChoice, state.ReportPigDeath(2, 10).Outcome);
        Assert.True(state.TrySelectSibling(20, 3));

        // Growth below the next threshold: free NPC siblings 4, 5 go 2.0 -> 2.5.
        state.ApplyOffscreenGrowthFromPlayerGain(1f);
        return state;
    }

    [Fact]
    public void Capture_StoresFullStateInCanonicalSection_AndRestoreReproducesIt()
    {
        LitterRelayState state = BuildLitterAtSavePoint();
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(30, 20).Outcome); // pending choice binding
        Assert.True(state.TryAddControlledPigWeight(1, 1f));
        Assert.True(state.TryAddControlledPigSkill(1, "personal_dash"));
        Assert.Equal(DeathOutcome.NpcDied, state.ReportPigDeath(4, 21).Outcome); // dead NPC pig

        var world = CreateWorld(tick: 25, litter: state);
        byte[] bytes = Store(state, world);
        Assert.NotEmpty(bytes);

        LitterRelayState restored = LitterRelaySnapshot.Restore(world.Capture());

        AssertSameState(state, restored);
        AssertSameSnapshot(state, restored);
        Assert.Equal(bytes, LitterRelaySnapshot.Capture(restored).Bytes.ToArray());

        // Dead sibling keeps the threshold index but loses weight, skills and controller.
        SiblingState dead = restored.GetSibling(4)!;
        Assert.False(dead.IsAlive);
        Assert.Equal(0UL, dead.ControllerPeerId);
        Assert.Equal(0f, dead.WeightKg);
        Assert.Empty(dead.Skills);
        Assert.Equal(1, dead.NextThresholdIndex);

        // All bindings survive: owners, last-pig map, pending choice, elimination.
        Assert.Equal(1, restored.GetControlledPigId(10));
        Assert.Equal(3, restored.GetControlledPigId(20));
        Assert.True(restored.IsAwaitingChoice(30));
        Assert.Equal(1, restored.FreeSiblingCount);
        Assert.Equal(5, Assert.Single(restored.Siblings, s => s.IsAlive && s.ControllerPeerId == 0).Id);

        var eliminated = new LitterRelayState(
            new[] { new SiblingSeed(1, 1.5f) }, RunSeed, ThresholdsKg, SkillPool, LitterTraits, 0.5f, 100L);
        eliminated.JoinPlayer(77, 0);
        Assert.True(eliminated.TrySelectSibling(77, 1));
        Assert.Equal(DeathOutcome.PlayerEliminated, eliminated.ReportPigDeath(1, 5).Outcome);
        LitterRelayState restoredEliminated = RoundTrip(eliminated);
        Assert.True(restoredEliminated.IsPlayerEliminated(77));
        Assert.True(restoredEliminated.IsRunEnded);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, restoredEliminated.JoinPlayer(77, 10).Outcome);
        AssertSameState(eliminated, restoredEliminated);
    }

    [Fact]
    public void Capture_IsIndependentOfBindingInsertionOrder_AndRejectsNonCanonicalBytes()
    {
        var first = CreateState();
        first.JoinPlayer(10, 0);
        Assert.True(first.TrySelectSibling(10, 1));
        first.JoinPlayer(20, 0);
        Assert.True(first.TrySelectSibling(20, 2));

        var second = CreateState();
        second.JoinPlayer(20, 0);
        Assert.True(second.TrySelectSibling(20, 2));
        second.JoinPlayer(10, 0);
        Assert.True(second.TrySelectSibling(10, 1));

        byte[] a = LitterRelaySnapshot.Capture(first).Bytes.ToArray();
        byte[] b = LitterRelaySnapshot.Capture(second).Bytes.ToArray();
        Assert.Equal(a, b);

        // Sibling order is canonical ascending ID: an unsorted section is rejected.
        var unsorted = new LitterRelayState(
            RunSeed, 7UL, 0.5f, 100L, ThresholdsKg, SkillPool, LitterTraits,
            new[]
            {
                new SiblingState(2, true, 0UL, 1.5f, 0, Array.Empty<string>()),
                new SiblingState(1, true, 0UL, 1.5f, 0, Array.Empty<string>()),
            },
            Array.Empty<KeyValuePair<ulong, int>>(),
            Array.Empty<KeyValuePair<ulong, long>>(),
            Array.Empty<ulong>());
        var world = CreateWorld();
        world.SetPrivateState(LitterRelaySnapshot.SectionKey, LitterRelaySnapshot.Capture(unsorted).Bytes.Span);
        Assert.Throws<FormatException>(() => LitterRelaySnapshot.Restore(world.Capture()));
    }

    [Fact]
    public void Restore_ContinuesSelectionAndGrowthRulesIdentically()
    {
        LitterRelayState original = CreateState();
        original.JoinPlayer(10, 0);
        Assert.True(original.TrySelectSibling(10, 1));
        original.JoinPlayer(20, 0);
        Assert.True(original.TrySelectSibling(20, 2));
        original.ApplyOffscreenGrowthFromPlayerGain(1f); // NPC 3, 4, 5 -> 2.0, one skill each
        Assert.Equal(DeathOutcome.AwaitingSiblingChoice, original.ReportPigDeath(2, 10).Outcome);
        Assert.True(original.DisconnectPlayer(10)); // last pig of peer 10 stays bound for reconnect

        LitterRelayState restored = RoundTrip(original);
        AssertSameState(original, restored);

        // Reconnect to the previous pig, complete the pending sibling choice, admit a new guest.
        Assert.Equal(JoinOutcome.ReconnectedToPrevious, restored.JoinPlayer(10, 20).Outcome);
        Assert.Equal(JoinOutcome.ReconnectedToPrevious, original.JoinPlayer(10, 20).Outcome);
        Assert.Equal(1, restored.GetControlledPigId(10));
        Assert.True(restored.IsAwaitingChoice(20));
        Assert.True(restored.TrySelectSibling(20, 3));
        Assert.True(original.TrySelectSibling(20, 3));
        Assert.Equal(JoinOutcome.AwaitingChoice, restored.JoinPlayer(40, 30).Outcome);
        Assert.Equal(JoinOutcome.AwaitingChoice, original.JoinPlayer(40, 30).Outcome);

        // Auto-selection by timeout uses the restored deadline and the current closest-sibling rule.
        var positions = new Dictionary<int, Vector3>
        {
            [1] = Vector3.Zero,
            [3] = new Vector3(10f, 0f, 0f),
            [4] = new Vector3(11f, 0f, 0f),
            [5] = new Vector3(11f, 0f, 0f),
        };
        Assert.Empty(restored.AdvanceTick(129, positions));
        Assert.Empty(original.AdvanceTick(129, positions));
        IReadOnlyList<AutoSelectionEvent> restoredEvents = restored.AdvanceTick(130, positions);
        IReadOnlyList<AutoSelectionEvent> originalEvents = original.AdvanceTick(130, positions);
        Assert.Single(restoredEvents);
        Assert.Equal(originalEvents.Select(e => (e.PeerId, e.AssignedPigId, e.Tick, e.DistanceSquared)),
            restoredEvents.Select(e => (e.PeerId, e.AssignedPigId, e.Tick, e.DistanceSquared)));
        AssertSameState(original, restored);

        // Next threshold for the remaining free NPC sibling uses the restored PCG32 continuation.
        original.ApplyOffscreenGrowthFromPlayerGain(4f); // 2.0 + 0.5 * 4 = 4.0
        restored.ApplyOffscreenGrowthFromPlayerGain(4f);
        SiblingState free = Assert.Single(restored.Siblings, s => s.IsAlive && s.ControllerPeerId == 0);
        Assert.Equal(2, free.Skills.Count);
        AssertSameState(original, restored);
        AssertSameSnapshot(original, restored);
    }

    [Fact]
    public void RunSaveSnapshotPath_MatchesContinuousPath_AtNextThresholdAfterFeedingDeathAndSiblingChoice()
    {
        LitterRelayState continuous = BuildLitterAtSavePoint();
        LitterRelayState restored = RoundTripThroughRunSave(continuous);
        AssertSameState(continuous, restored);
        AssertSameSnapshot(continuous, restored);

        // A guest joins and picks a free sibling after reload.
        Assert.Equal(JoinOutcome.AwaitingChoice, continuous.JoinPlayer(30, 26).Outcome);
        Assert.Equal(JoinOutcome.AwaitingChoice, restored.JoinPlayer(30, 26).Outcome);
        Assert.True(continuous.TrySelectSibling(30, 4));
        Assert.True(restored.TrySelectSibling(30, 4));

        // Controlled pig of peer 10 dies after reload; its owner waits for a sibling choice.
        Assert.Equal(DeathOutcome.AwaitingSiblingChoice, continuous.ReportPigDeath(1, 27).Outcome);
        Assert.Equal(DeathOutcome.AwaitingSiblingChoice, restored.ReportPigDeath(1, 27).Outcome);
        Assert.True(continuous.IsAwaitingChoice(10));
        Assert.True(restored.IsAwaitingChoice(10));

        // Feeding pushes free NPC sibling 5 (2.5 kg) across the next threshold (4.0 kg).
        continuous.ApplyOffscreenGrowthFromPlayerGain(3f);
        restored.ApplyOffscreenGrowthFromPlayerGain(3f);

        SiblingState freeContinuous = Assert.Single(continuous.Siblings, s => s.IsAlive && s.ControllerPeerId == 0);
        SiblingState freeRestored = Assert.Single(restored.Siblings, s => s.IsAlive && s.ControllerPeerId == 0);
        Assert.Equal(5, freeRestored.Id);
        Assert.Equal(4f, freeRestored.WeightKg, 5);
        Assert.Equal(2, freeRestored.NextThresholdIndex);
        Assert.Equal(2, freeRestored.Skills.Count);
        Assert.Equal(freeContinuous.Skills, freeRestored.Skills);
        AssertSameState(continuous, restored);

        // Free sibling cards, weights and canonical snapshot match.
        var positions = new Dictionary<int, Vector3>
        {
            [3] = Vector3.UnitX,
            [4] = Vector3.UnitY,
            [5] = Vector3.UnitZ,
        };
        AssertCardsEqual(
            SiblingCardProjection.Capture(continuous, positions),
            SiblingCardProjection.Capture(restored, positions));

        var worldContinuous = CreateWorld(tick: 30, litter: continuous);
        var worldRestored = CreateWorld(tick: 30, litter: restored);
        Store(continuous, worldContinuous);
        Store(restored, worldRestored);
        Assert.Equal(
            worldContinuous.Capture().ComputeWorldHash(),
            worldRestored.Capture().ComputeWorldHash());
        Assert.Equal(
            LitterRelaySnapshot.Capture(continuous).Bytes.ToArray(),
            LitterRelaySnapshot.Capture(restored).Bytes.ToArray());
    }

    [Fact]
    public void RestoreRunSave_CurrentRosterKeepsLateGuestsSeatUntilSiblingChoice()
    {
        var rng = new RngStreams(RunSeed);
        var start = new LitterStartCommit();
        string[] breeds = { "large_white" };
        Assert.True(start.Commit(rng, breeds, new ulong[] { 1, 2, 3 }, 1.5f, 8).IsCommitted);
        Assert.Equal(JoinOutcome.AwaitingChoice, start.JoinGuest(77, 20).Outcome);

        var source = new SimWorldState(25, rng);
        var relay = start.Relay!;
        foreach (var pig in relay.Siblings)
            source.AddPig(new PigSnapshot(pig.Id, default, default, pig.ControllerPeerId));
        Store(relay, source);
        var save = RunSaveSnapshot.Create(source, Layout, ContentVersion, GameVersion, CreatedUtc);

        // The host supplies the current roster, including the guest who joined after start.
        var fresh = new RngStreams(RunSeed);
        var resumed = new LitterStartCommit();
        Assert.True(resumed.Commit(fresh, breeds, new ulong[] { 1, 2, 3, 77 }, 1.5f, 8).IsCommitted);
        var restored = resumed.Relay!;
        var result = LitterRelaySnapshot.RestoreRunSave(save, new SimWorldState(0, fresh), restored);
        Assert.True(result.IsSuccess, result.ErrorMessage);
        AssertSameSnapshot(relay, restored);
        Assert.Null(restored.GetControlledPigId(77));
        Assert.True(restored.IsAwaitingChoice(77));
        Assert.Equal(4, resumed.OccupiedSeats);
        Assert.Equal(0, resumed.JoinableSlots);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, resumed.JoinGuest(5, 26).Outcome);

        int pigId = relay.Siblings.First(s => s.ControllerPeerId == 0).Id;
        Assert.True(relay.TrySelectSibling(77, pigId));
        Assert.True(restored.TrySelectSibling(77, pigId));
        AssertSameSnapshot(relay, restored);
        Assert.Equal(0, resumed.JoinableSlots);
    }

    [Fact]
    public void RunSaveSnapshot_PreviousPigBecomesFreeWhileReconnectingPeerIsChoosing()
    {
        var relay = CreateState(siblingCount: 2);
        relay.JoinPlayer(10, 0);
        Assert.True(relay.TrySelectSibling(10, 1));
        Assert.True(relay.DisconnectPlayer(10));
        relay.JoinPlayer(20, 1);
        Assert.True(relay.TrySelectSibling(20, 1));
        Assert.Equal(JoinOutcome.AwaitingChoice, relay.JoinPlayer(10, 2).Outcome);
        Assert.True(relay.DisconnectPlayer(20));

        var restored = RoundTripThroughRunSave(relay);
        AssertSameSnapshot(relay, restored);
        Assert.Equal(JoinOutcome.AlreadyActive, restored.JoinPlayer(10, 99).Outcome);
        Assert.Null(restored.GetControlledPigId(10));
        Assert.True(restored.TrySelectSibling(10, 1));
        Assert.False(restored.TrySelectSibling(10, 2));
        Assert.Equal(JoinOutcome.AwaitingChoice, restored.JoinPlayer(20, 100).Outcome);
    }

    [Fact]
    public void Restore_RejectsLitterFromAnotherRunBeforeAdoption()
    {
        var live = BuildLitterAtSavePoint();
        var before = LitterRelaySnapshot.Capture(live);
        var world = CreateWorld();
        Store(CreateState(runSeed: RunSeed + 1), world);
        Assert.Throws<FormatException>(() => LitterRelaySnapshot.RestoreInto(world.Capture(), live));
        Assert.Equal(before.Bytes.ToArray(), LitterRelaySnapshot.Capture(live).Bytes.ToArray());
    }

    [Fact]
    public void RestoreRunSave_DuplicatePendingPeerLeavesWorldAndRelayUntouched()
    {
        var source = CreateState();
        source.JoinPlayer(10, 1);
        source.JoinPlayer(20, 2);
        byte[] data = LitterRelaySnapshot.Capture(source).Bytes.ToArray();
        // v1 ends with two (peer, deadline) pairs followed by the empty eliminated count.
        const int pair = sizeof(ulong) + sizeof(long);
        int second = data.Length - sizeof(int) - pair;
        data.AsSpan(second - pair, sizeof(ulong)).CopyTo(data.AsSpan(second));
        var savedWorld = CreateWorld(tick: 25);
        savedWorld.SetPrivateState(LitterRelaySnapshot.SectionKey, data);
        var save = RunSaveSnapshot.Create(savedWorld, Layout, ContentVersion, GameVersion, CreatedUtc);
        Assert.True(save.Validate().IsSuccess);

        var live = BuildLitterAtSavePoint();
        var world = CreateWorld(tick: 7, litter: live);
        world.Rng!.Get("herd").NextUInt();
        byte[] before = Store(live, world);
        var hash = world.Capture().ComputeWorldHash();
        var pig = live.GetSibling(1);
        for (int attempt = 0; attempt < 2; attempt++)
        {
            var result = LitterRelaySnapshot.RestoreRunSave(save, world, live);
            Assert.Equal(SaveErrorCode.InvariantViolation, result.ErrorCode);
            Assert.Equal(hash, world.Capture().ComputeWorldHash());
            Assert.Same(pig, live.GetSibling(1));
            Assert.Equal(before, LitterRelaySnapshot.Capture(live).Bytes.ToArray());
        }
    }

    [Fact]
    public void RunSaveSnapshot_SpendingWeightDoesNotGrantTheSameThresholdTwice()
    {
        var state = CreateState(siblingCount: 1);
        state.ApplyOffscreenGrowthFromPlayerGain(1f);
        state.JoinPlayer(10, 1);
        Assert.True(state.TrySelectSibling(10, 1));
        Assert.True(state.TrySpendControlledPigWeight(1, 1f));
        Assert.True(state.DisconnectPlayer(10));
        var restored = RoundTripThroughRunSave(state);
        restored.ApplyOffscreenGrowthFromPlayerGain(2f);
        Assert.Single(restored.GetSibling(1)!.Skills);
        state.ApplyOffscreenGrowthFromPlayerGain(2f);
        AssertSameSnapshot(state, restored);
    }

    [Fact]
    public void Restore_RejectsMissingTruncatedAndMalformedSections()
    {
        LitterRelayState source = BuildLitterAtSavePoint();
        var world = CreateWorld(litter: source);
        byte[] valid = Store(source, world);

        Assert.Throws<FormatException>(() => LitterRelaySnapshot.Restore(CreateWorld().Capture()));

        void Reject(byte[] invalid)
        {
            var badWorld = CreateWorld(litter: source);
            badWorld.SetPrivateState(LitterRelaySnapshot.SectionKey, invalid);
            Assert.Throws<FormatException>(() => LitterRelaySnapshot.Restore(badWorld.Capture()));
        }

        Reject(Array.Empty<byte>());
        Reject(valid[..^1]);
        Reject([.. valid, 0]);
        Reject([2, .. valid[1..]]); // unknown format version
    }

    [Fact]
    public void Restore_RejectsInvalidRelationshipsOwnersAndBounds_WithoutChangingLiveState()
    {
        static SiblingState Alive(int id, ulong owner = 0, float weight = 1.5f, int index = 0, params string[] skills) =>
            new(id, true, owner, weight, index, skills);
        static SiblingState Dead(int id, ulong owner = 0, float weight = 0f, int index = 1, params string[] skills) =>
            new(id, false, owner, weight, index, skills);
        static KeyValuePair<ulong, int> Last(ulong peer, int pigId) => new(peer, pigId);
        static KeyValuePair<ulong, long> Pending(ulong peer, long deadline) => new(peer, deadline);

        LitterRelayState Craft(
            SiblingState[] siblings,
            KeyValuePair<ulong, int>[]? last = null,
            KeyValuePair<ulong, long>[]? pending = null,
            ulong[]? eliminated = null,
            float[]? thresholds = null) =>
            new(RunSeed, 7UL, 0.5f, 100L, thresholds ?? ThresholdsKg, SkillPool, LitterTraits,
                siblings, last ?? Array.Empty<KeyValuePair<ulong, int>>(),
                pending ?? Array.Empty<KeyValuePair<ulong, long>>(),
                eliminated ?? Array.Empty<ulong>());

        LitterRelayState live = BuildLitterAtSavePoint();
        byte[] liveBefore = LitterRelaySnapshot.Capture(live).Bytes.ToArray();

        void Reject(LitterRelayState invalid)
        {
            var world = CreateWorld();
            world.SetPrivateState(LitterRelaySnapshot.SectionKey, LitterRelaySnapshot.Capture(invalid).Bytes.Span);
            SimSnapshot snapshot = world.Capture();
            Assert.Throws<FormatException>(() => LitterRelaySnapshot.Restore(snapshot));
            Assert.Throws<FormatException>(() => LitterRelaySnapshot.RestoreInto(snapshot, live));
            Assert.Equal(liveBefore, LitterRelaySnapshot.Capture(live).Bytes.ToArray());
        }

        // Duplicate owner: two living siblings bound to one peer.
        Reject(Craft(new[] { Alive(1, 10UL), Alive(2, 10UL) }, new[] { Last(10UL, 1) }));
        // Controlled pig without the matching last-pig binding.
        Reject(Craft(new[] { Alive(1, 10UL) }));
        // Last-pig binding pointing to a different pig.
        Reject(Craft(new[] { Alive(1, 10UL), Alive(2) }, new[] { Last(10UL, 2) }));
        // Last-pig binding referencing an unknown pig.
        Reject(Craft(new[] { Alive(1) }, new[] { Last(10UL, 99) }));
        // Eliminated peer still keeps a last-pig binding.
        Reject(Craft(new[] { Alive(1) }, new[] { Last(10UL, 1) }, eliminated: new[] { 10UL }));
        // Owner awaiting choice (or eliminated) cannot also own a pig.
        Reject(Craft(new[] { Alive(1, 10UL) }, new[] { Last(10UL, 1) }, new[] { Pending(10UL, 100L) }));
        Reject(Craft(new[] { Alive(1, 10UL) }, new[] { Last(10UL, 1) }, eliminated: new[] { 10UL }));
        // Peer awaiting choice cannot be eliminated or have an invalid deadline.
        Reject(Craft(new[] { Alive(1) }, pending: new[] { Pending(20UL, 0L) }));
        Reject(Craft(new[] { Alive(1) }, pending: new[] { Pending(20UL, 99L) }));
        Reject(Craft(new[] { Alive(1) }, pending: new[] { Pending(20UL, 100L) }, eliminated: new[] { 20UL }));
        // Dead siblings must not keep controller, weight or skills.
        Reject(Craft(new[] { Dead(1, owner: 10UL) }));
        Reject(Craft(new[] { Dead(1, weight: 1f) }));
        Reject(Craft(new[] { Dead(1, skills: "dig") }));
        // Threshold index out of range, non-finite weight, invalid threshold.
        Reject(Craft(new[] { Alive(1, index: 4) }));
        Reject(Craft(new[] { Alive(1, weight: float.NaN) }));
        Reject(Craft(new[] { Alive(1) }, thresholds: new[] { 2f, float.PositiveInfinity }));
        Reject(Craft(new[] { Alive(1) }, thresholds: new[] { 4f, 2f }));
        // Duplicate skills inside a sibling.
        Reject(Craft(new[] { Alive(1, skills: new[] { "dig", "dig" }) }));
        Reject(Craft(new[] { Alive(1, skills: new[] { "" }) }));
    }

    [Fact]
    public void RestoreInto_ReplacesLiveStateOnlyAfterSuccessfulValidation()
    {
        LitterRelayState source = BuildLitterAtSavePoint();
        var world = CreateWorld(litter: source);
        Store(source, world);

        LitterRelayState target = CreateState(siblingCount: 2, birthWeightKg: 9f, offscreenGrowthFactor: 0.7f,
            choiceTimeoutTicks: 10L);
        Assert.NotEqual(
            LitterRelaySnapshot.Capture(source).Bytes.ToArray(),
            LitterRelaySnapshot.Capture(target).Bytes.ToArray());

        LitterRelaySnapshot.RestoreInto(world.Capture(), target);

        AssertSameState(source, target);
        AssertSameSnapshot(source, target);
    }

    [Fact]
    public void RunSaveSnapshot_ReconnectAfterPreviousPigClaimed_RoundTripsAwaitingChoiceAndSelection()
    {
        LitterRelayState state = CreateState(siblingCount: 2, choiceTimeoutTicks: 100L);
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(10, 0).Outcome);
        Assert.True(state.TrySelectSibling(10, 1));
        Assert.True(state.DisconnectPlayer(10));

        // Peer 20 claims peer 10's previous pig while sibling 2 remains free.
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(20, 5).Outcome);
        Assert.True(state.TrySelectSibling(20, 1));

        // Peer 10 reconnects and must enter AwaitingChoice without reclaiming pig 1.
        JoinResult reconnect = state.JoinPlayer(10, 10);
        Assert.Equal(JoinOutcome.AwaitingChoice, reconnect.Outcome);
        Assert.Equal(1, reconnect.FreeSiblingCount);
        Assert.True(state.IsAwaitingChoice(10));

        LitterRelayState restored = RoundTripThroughRunSave(state);
        AssertSameState(state, restored);
        AssertSameSnapshot(state, restored);
        Assert.True(restored.IsAwaitingChoice(10));
        Assert.Equal(1, restored.GetControlledPigId(20));
        Assert.Null(restored.GetControlledPigId(10));

        // Selection after RunSave restore must behave identically to the continuous path.
        Assert.True(state.TrySelectSibling(10, 2));
        Assert.True(restored.TrySelectSibling(10, 2));
        AssertSameState(state, restored);
        AssertSameSnapshot(state, restored);
    }

    [Fact]
    public void RunSaveSnapshot_ReconnectAfterPreviousPigClaimed_TimeoutEliminationRoundTrips()
    {
        LitterRelayState state = CreateState(siblingCount: 2, choiceTimeoutTicks: 50L);
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(10, 0).Outcome);
        Assert.True(state.TrySelectSibling(10, 1));
        Assert.True(state.DisconnectPlayer(10));

        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(20, 5).Outcome);
        Assert.True(state.TrySelectSibling(20, 1));

        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(10, 10).Outcome);
        LitterRelayState restored = RoundTripThroughRunSave(state);
        AssertSameState(state, restored);

        // The only remaining free sibling dies before peer 10's choice deadline (tick 60).
        Assert.Equal(DeathOutcome.NpcDied, state.ReportPigDeath(2, 20).Outcome);
        Assert.Equal(DeathOutcome.NpcDied, restored.ReportPigDeath(2, 20).Outcome);

        var positions = new Dictionary<int, Vector3> { [1] = Vector3.Zero };
        IReadOnlyList<AutoSelectionEvent> continuousEvents = state.AdvanceTick(60, positions);
        IReadOnlyList<AutoSelectionEvent> restoredEvents = restored.AdvanceTick(60, positions);
        Assert.Empty(continuousEvents);
        Assert.Empty(restoredEvents);
        Assert.True(state.IsPlayerEliminated(10));
        Assert.True(restored.IsPlayerEliminated(10));
        Assert.False(restored.IsAwaitingChoice(10));
        AssertSameState(state, restored);
        AssertSameSnapshot(state, restored);

        // The eliminated state after timeout must also survive RunSaveSnapshot round-trip.
        LitterRelayState afterElimination = RoundTripThroughRunSave(restored);
        AssertSameState(restored, afterElimination);
        AssertSameSnapshot(restored, afterElimination);
        Assert.True(afterElimination.IsPlayerEliminated(10));
    }

    private static void AssertSameState(LitterRelayState expected, LitterRelayState actual)
    {
        Assert.Equal(expected.OffscreenGrowthFactor, actual.OffscreenGrowthFactor);
        Assert.Equal(expected.ChoiceTimeoutTicks, actual.ChoiceTimeoutTicks);
        Assert.Equal(expected.WeightThresholdsKg, actual.WeightThresholdsKg);
        Assert.Equal(expected.BreedSkillPool, actual.BreedSkillPool);
        Assert.Equal(expected.LitterTraits, actual.LitterTraits);
        Assert.Equal(expected.FreeSiblingCount, actual.FreeSiblingCount);
        Assert.Equal(expected.AliveSiblingCount, actual.AliveSiblingCount);
        Assert.Equal(expected.IsRunEnded, actual.IsRunEnded);
        Assert.Equal(expected.Siblings.Count, actual.Siblings.Count);

        for (int i = 0; i < expected.Siblings.Count; i++)
        {
            SiblingState e = expected.Siblings[i];
            SiblingState a = actual.Siblings[i];
            Assert.Equal(e.Id, a.Id);
            Assert.Equal(e.IsAlive, a.IsAlive);
            Assert.Equal(e.ControllerPeerId, a.ControllerPeerId);
            Assert.Equal(BitConverter.SingleToInt32Bits(e.WeightKg), BitConverter.SingleToInt32Bits(a.WeightKg));
            Assert.Equal(e.NextThresholdIndex, a.NextThresholdIndex);
            Assert.Equal(e.Skills, a.Skills);
        }

        foreach (ulong peer in new ulong[] { 0, 10, 20, 30, 40, 77, 99 })
        {
            Assert.Equal(expected.GetControlledPigId(peer), actual.GetControlledPigId(peer));
            Assert.Equal(expected.IsAwaitingChoice(peer), actual.IsAwaitingChoice(peer));
            Assert.Equal(expected.IsPlayerEliminated(peer), actual.IsPlayerEliminated(peer));
        }
    }

    private static void AssertSameSnapshot(LitterRelayState expected, LitterRelayState actual)
    {
        Assert.Equal(
            LitterRelaySnapshot.Capture(expected).Bytes.ToArray(),
            LitterRelaySnapshot.Capture(actual).Bytes.ToArray());
    }

    private static void AssertCardsEqual(IReadOnlyList<SiblingCard> expected, IReadOnlyList<SiblingCard> actual)
    {
        Assert.Equal(expected.Count, actual.Count);
        for (int i = 0; i < expected.Count; i++)
        {
            Assert.Equal(expected[i].PigId, actual[i].PigId);
            Assert.Equal(expected[i].WeightKg, actual[i].WeightKg);
            Assert.Equal(expected[i].Position, actual[i].Position);
            Assert.Equal(expected[i].Skills, actual[i].Skills);
        }
    }
}
