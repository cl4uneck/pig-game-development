using System;
using System.Collections.Generic;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public class PrologueFlowCommitTests
{
    private const string Layout = "stage1.l1.fixture-a";
    private const int Host = 1;
    private const int Guest = 2;
    private const int NpcSibling = 9;

    private static readonly PrologueExercise[] Exercises =
    {
        PrologueExercise.Touch,
        PrologueExercise.Push,
        PrologueExercise.Pry,
        PrologueExercise.Dig,
    };

    private readonly ITestOutputHelper _output;
    private readonly PrologueReadiness _readiness = new();
    private readonly PrologueCord _cord;
    private readonly PrologueFlowCommit _commit;

    public PrologueFlowCommitTests(ITestOutputHelper output)
    {
        _output = output;
        _cord = new PrologueCord(Layout, _readiness);
        _commit = new PrologueFlowCommit(_readiness, _cord);
    }

    private static RunFlowSnapshot Prologue() =>
        RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()).Snapshot;

    private void ConfirmFedAndTrained(int pigId, PrologueExercise? skip = null)
    {
        _readiness.ConfirmFeedingCompleted(pigId);
        foreach (PrologueExercise exercise in Exercises)
        {
            if (exercise == skip) continue;
            _readiness.ConfirmExercise(pigId, exercise);
        }
    }

    [Fact]
    public void SoloPath_ReadyPrologue_CommitsOnceToStageDayOneFeeding()
    {
        var snapshot = Prologue();
        Assert.True(_cord.Register(Host, startsTethered: true));
        ConfirmFedAndTrained(Host);

        var whileTethered = _commit.TryCommit(snapshot, new[] { Host });
        Assert.False(whileTethered.Committed);
        Assert.Null(whileTethered.Step);
        Assert.Same(snapshot, whileTethered.Snapshot);
        Assert.False(_commit.HasFeedingAccess(Host));
        Assert.Equal(_cord.HasFeedingAccess(Host), _commit.HasFeedingAccess(Host));
        _output.WriteLine($"tethered: state={whileTethered.Snapshot.State} day={whileTethered.Snapshot.Day} " +
                          $"feedingAccess={_commit.HasFeedingAccess(Host)}");

        Assert.True(_cord.TryRelease(Host, PrologueCordAction.Tug));
        Assert.True(_commit.HasFeedingAccess(Host));
        Assert.Equal(_cord.HasFeedingAccess(Host), _commit.HasFeedingAccess(Host));

        var result = _commit.TryCommit(snapshot, new[] { Host });
        Assert.True(result.Committed);
        Assert.True(_commit.IsCommitted);
        Assert.NotNull(result.Step);
        var step = result.Step!.Value;
        Assert.True(step.Accepted);
        Assert.Equal(RunFlowOutput.DayStarted, Assert.Single(step.Outputs));

        RunFlowSnapshot day = result.Snapshot;
        Assert.Equal(RunFlowState.StageDay, day.State);
        Assert.Equal(1, day.Stage);
        Assert.Equal(1, day.Day);
        Assert.Equal(DayPhase.Feeding, day.Phase);
        Assert.Equal(_cord.HasFeedingAccess(Host), _commit.HasFeedingAccess(Host));
        _output.WriteLine($"ready: state={day.State} stage={day.Stage} day={day.Day} phase={day.Phase} " +
                          $"outputs={string.Join(",", step.Outputs)} hash=0x{day.ComputeHash():x16}");
    }

    [Theory]
    [InlineData(PrologueExercise.Touch)]
    [InlineData(PrologueExercise.Push)]
    [InlineData(PrologueExercise.Pry)]
    [InlineData(PrologueExercise.Dig)]
    public void MissingExercise_BlocksCommitAndKeepsReadinessAvailable(PrologueExercise missing)
    {
        var snapshot = Prologue();
        _cord.Register(Host, startsTethered: true);
        Assert.True(_cord.TryRelease(Host, PrologueCordAction.Tug));
        ConfirmFedAndTrained(Host, skip: missing);
        ulong before = snapshot.ComputeHash();

        var blocked = _commit.TryCommit(snapshot, new[] { Host });
        Assert.False(blocked.Committed);
        Assert.Null(blocked.Step);
        Assert.Same(snapshot, blocked.Snapshot);
        Assert.Equal(before, blocked.Snapshot.ComputeHash());
        Assert.Equal(RunFlowState.Prologue, blocked.Snapshot.State);

        _readiness.ConfirmExercise(Host, missing);
        var ready = _commit.TryCommit(snapshot, new[] { Host });
        Assert.True(ready.Committed);
        Assert.Equal((RunFlowState.StageDay, 1, 1, DayPhase.Feeding),
            (ready.Snapshot.State, ready.Snapshot.Stage, ready.Snapshot.Day, ready.Snapshot.Phase));
        _output.WriteLine($"missing {missing}: blocked hash=0x{before:x16}, " +
                          $"ready day={ready.Snapshot.Day} phase={ready.Snapshot.Phase}");
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void MissingFreedomOrFeeding_BlocksCommit(bool missingFreedom)
    {
        var snapshot = Prologue();
        _cord.Register(Host, startsTethered: true);
        if (missingFreedom)
        {
            ConfirmFedAndTrained(Host);
        }
        else
        {
            Assert.True(_cord.TryRelease(Host, PrologueCordAction.Bite));
            foreach (PrologueExercise exercise in Exercises) _readiness.ConfirmExercise(Host, exercise);
        }

        var blocked = _commit.TryCommit(snapshot, new[] { Host });
        Assert.False(blocked.Committed);
        Assert.Null(blocked.Step);
        Assert.Same(snapshot, blocked.Snapshot);
        Assert.Equal(RunFlowState.Prologue, blocked.Snapshot.State);

        if (missingFreedom)
        {
            Assert.False(_cord.HasFeedingAccess(Host));
            Assert.True(_cord.TryRelease(Host, PrologueCordAction.Tug));
        }
        else
        {
            _readiness.ConfirmFeedingCompleted(Host);
        }

        var ready = _commit.TryCommit(snapshot, new[] { Host });
        Assert.True(ready.Committed);
        Assert.Equal(DayPhase.Feeding, ready.Snapshot.Phase);
        _output.WriteLine($"missing {(missingFreedom ? "freedom" : "feeding")}: blocked, then day={ready.Snapshot.Day}");
    }

    [Fact]
    public void UnreadyActivePlayer_BlocksWholeCommit()
    {
        var snapshot = Prologue();
        _cord.Register(Host, startsTethered: false);
        _cord.Register(Guest, startsTethered: false);
        ConfirmFedAndTrained(Host);

        var blocked = _commit.TryCommit(snapshot, new[] { Host, Guest });
        Assert.False(blocked.Committed);
        Assert.Null(blocked.Step);
        Assert.Same(snapshot, blocked.Snapshot);

        ConfirmFedAndTrained(Guest);
        var ready = _commit.TryCommit(snapshot, new[] { Host, Guest });
        Assert.True(ready.Committed);
        Assert.Equal(RunFlowState.StageDay, ready.Snapshot.State);
        _output.WriteLine($"two players: guest blocked, then day={ready.Snapshot.Day} phase={ready.Snapshot.Phase}");
    }

    [Fact]
    public void ControllerChange_CannotMixFeedingAccessAndExerciseResultsFromDifferentPigs()
    {
        var snapshot = Prologue();
        _cord.Register(Host, startsTethered: false);
        _cord.Register(Guest, startsTethered: true);
        _readiness.ConfirmFreed(Guest);
        ConfirmFedAndTrained(Host, skip: PrologueExercise.Dig);
        ConfirmFedAndTrained(Guest);

        var blocked = _commit.TryCommit(snapshot, new ChangingRoster());
        Assert.False(blocked.Committed);
        Assert.Null(blocked.Step);
        Assert.Same(snapshot, blocked.Snapshot);
        Assert.False(_commit.TryCommit(snapshot, new[] { Guest }).Committed);
        Assert.True(_cord.TryRelease(Guest, PrologueCordAction.Tug));
        Assert.True(_commit.TryCommit(snapshot, new[] { Guest }).Committed);
    }

    // Models a live controller slot switching pigs between two reads of the same index.
    private sealed class ChangingRoster : IReadOnlyList<int>
    {
        private int _current = Host;
        public int Count => 1;
        public int this[int index]
        {
            get
            {
                if (index != 0) throw new ArgumentOutOfRangeException(nameof(index));
                int pig = _current;
                _current = Guest;
                return pig;
            }
        }
        public IEnumerator<int> GetEnumerator() { yield return this[0]; }
        System.Collections.IEnumerator System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    [Fact]
    public void Clock_RechecksAccessForEveryActivePigWhenGuestLeaves()
    {
        var clock = new HostDayClock(new DayPhaseClock(10, 10, 10, 10), initialFlow: Prologue(),
            initialElapsedDayTicks: 5);
        _cord.Register(Host, startsTethered: false);
        ConfirmFedAndTrained(Host);
        _cord.Register(Guest, startsTethered: true);
        // Even a full set of reported facts cannot grant access to a tethered pig.
        _readiness.ConfirmFreed(Guest);
        ConfirmFedAndTrained(Guest);
        ulong before = clock.ComputeHash();

        Assert.False(_commit.TryCommit(clock, Array.Empty<int>()).Committed);
        Assert.False(_commit.TryCommit(clock, new[] { Host, Guest }).Committed);
        Assert.Equal(before, clock.ComputeHash());

        var result = _commit.TryCommit(clock, new[] { Host });
        Assert.True(result.Committed);
        Assert.Equal(RunFlowOutput.DayStarted, Assert.Single(result.Step!.Value.Outputs));
        Assert.Equal(0, clock.TotalTicks);
        Assert.Equal(0, clock.ElapsedDayTicks);
        Assert.False(_commit.HasFeedingAccess(Guest));
    }

    [Fact]
    public void LateRetries_OneTickBeforeInspection_PreserveThePhaseBoundary()
    {
        var clock = new HostDayClock(new DayPhaseClock(10, 10, 10, 10), initialFlow: Prologue());
        int[] roster = { Host };
        _cord.Register(Host, startsTethered: false);
        ConfirmFedAndTrained(Host);
        Assert.True(_commit.TryCommit(clock, roster).Committed);
        clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 9);
        Assert.Equal(1L, clock.TicksUntilNextBoundary);
        ulong before = clock.ComputeHash();

        for (int retry = 0; retry < 2; retry++)
        {
            var result = _commit.TryCommit(clock, roster);
            Assert.False(result.Committed);
            Assert.Null(result.Step);
            Assert.Equal(before, clock.ComputeHash());
        }

        var boundary = clock.Step(PlayMode.Solo, overlayOpen: false);
        Assert.Equal(new DayPhaseEdge(10, DayPhase.Feeding, DayPhase.Inspection), Assert.Single(boundary.Edges));
        Assert.Equal(DayPhase.Inspection, clock.Flow.Phase);
        Assert.Equal(10, clock.TotalTicks);
    }

    [Fact]
    public void NextLitter_RequiresFreshProgressEvenForTheSamePigId()
    {
        var clock = new HostDayClock(new DayPhaseClock(10, 10, 10, 10), initialFlow: Prologue());
        _cord.Register(Host, startsTethered: false);
        ConfirmFedAndTrained(Host);
        int[] roster = { Host };
        Assert.True(_commit.TryCommit(clock, roster).Committed);
        Assert.True(clock.Apply(RunFlowInput.AbandonRunAccepted()).Accepted);
        Assert.True(clock.Apply(RunFlowInput.LegacyRecorded(continueLineage: true)).Accepted);
        Assert.True(clock.Apply(RunFlowInput.LayoutAccepted()).Accepted);
        Assert.False(_commit.TryCommit(clock, roster).Committed);

        var readiness = new PrologueReadiness();
        var cord = new PrologueCord(Layout, readiness);
        var next = new PrologueFlowCommit(readiness, cord);
        cord.Register(Host, startsTethered: false);
        Assert.False(next.TryCommit(clock, roster).Committed);
        ConfirmReady(readiness, Host);
        Assert.True(next.TryCommit(clock, roster).Committed);
        Assert.Equal((2, 1, 1, DayPhase.Feeding),
            (clock.Flow.Generation, clock.Flow.Stage, clock.Flow.Day, clock.Phase));
        Assert.False(next.TryCommit(clock, roster).Committed);
    }

    [Fact]
    public void GenerationSnapshot_DoesNotConsumeReadinessBeforePrologue()
    {
        _cord.Register(Host, startsTethered: true);
        Assert.True(_cord.TryRelease(Host, PrologueCordAction.Tug));
        ConfirmFedAndTrained(Host);

        var generation = RunFlow.Start();
        var blocked = _commit.TryCommit(generation, new[] { Host });
        Assert.False(blocked.Committed);
        Assert.Null(blocked.Step);
        Assert.Same(generation, blocked.Snapshot);
        Assert.Equal(RunFlowState.Generation, blocked.Snapshot.State);

        var prologue = RunFlow.Apply(generation, RunFlowInput.LayoutAccepted()).Snapshot;
        var ready = _commit.TryCommit(prologue, new[] { Host });
        Assert.True(ready.Committed);
        Assert.Equal((RunFlowState.StageDay, 1, 1, DayPhase.Feeding),
            (ready.Snapshot.State, ready.Snapshot.Stage, ready.Snapshot.Day, ready.Snapshot.Phase));
        _output.WriteLine($"generation blocked; prologue commit day={ready.Snapshot.Day}");
    }

    [Fact]
    public void RepeatCallAndStageDayEntry_AreIdempotent_NoSecondDayOrTick()
    {
        var phaseClock = new DayPhaseClock(90 * SimTick.Hz, 90 * SimTick.Hz, 240 * SimTick.Hz, 90 * SimTick.Hz);
        var simTick = new SimTick(start: 100);
        var clock = new HostDayClock(phaseClock, simTick, Prologue());

        clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 250);
        Assert.Equal(350, clock.TotalTicks);
        Assert.Equal(0, clock.ElapsedDayTicks);

        _cord.Register(Host, startsTethered: true);
        Assert.True(_cord.TryRelease(Host, PrologueCordAction.Tug));
        ConfirmFedAndTrained(Host);

        var first = _commit.TryCommit(clock, new[] { Host });
        Assert.True(first.Committed);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Equal(1, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(350, clock.TotalTicks);
        Assert.Equal(0, clock.ElapsedDayTicks);
        Assert.Equal(2700L, clock.TicksUntilNextBoundary);
        Assert.Equal(clock.Flow.ComputeHash(), first.Snapshot.ComputeHash());
        ulong committedHash = clock.Flow.ComputeHash();

        var repeated = _commit.TryCommit(clock, new[] { Host });
        Assert.False(repeated.Committed);
        Assert.Null(repeated.Step);
        Assert.Same(clock.Flow, repeated.Snapshot);
        Assert.Equal(committedHash, clock.Flow.ComputeHash());
        Assert.Equal(1, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Flow.Phase);
        Assert.Equal(350, clock.TotalTicks);
        Assert.Equal(0, clock.ElapsedDayTicks);

        var repeatedSnapshot = _commit.TryCommit(first.Snapshot, new[] { Host });
        Assert.False(repeatedSnapshot.Committed);
        Assert.Null(repeatedSnapshot.Step);
        Assert.Same(first.Snapshot, repeatedSnapshot.Snapshot);
        Assert.Equal(committedHash, repeatedSnapshot.Snapshot.ComputeHash());

        var stale = _commit.TryCommit(Prologue(), new[] { Host });
        Assert.False(stale.Committed);
        Assert.Null(stale.Step);
        Assert.Equal(RunFlowState.Prologue, stale.Snapshot.State);
        _output.WriteLine($"repeat: day={clock.Flow.Day} phase={clock.Flow.Phase} " +
                          $"ticks={clock.TotalTicks} elapsed={clock.ElapsedDayTicks} hash=0x{committedHash:x16}");
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void FeedingAccessFollowsCordBeforeAndAfterCommit(bool helpSibling)
    {
        var snapshot = Prologue();
        _cord.Register(Host, startsTethered: true);
        _cord.Register(NpcSibling, startsTethered: true);
        Assert.True(_cord.TryRelease(Host, PrologueCordAction.Bite));

        if (helpSibling)
        {
            Assert.True(_cord.TryHelpSibling(Host, NpcSibling, PrologueCordAction.Tug));
        }
        else
        {
            Assert.True(_cord.TryLeaveSibling(Host, NpcSibling));
        }
        ConfirmFedAndTrained(Host);

        Assert.Equal(_cord.HasFeedingAccess(Host), _commit.HasFeedingAccess(Host));
        Assert.Equal(_cord.HasFeedingAccess(NpcSibling), _commit.HasFeedingAccess(NpcSibling));
        Assert.True(_commit.HasFeedingAccess(Host));
        Assert.Equal(helpSibling, _commit.HasFeedingAccess(NpcSibling));

        // An NPC can compete for food, but never participates in the player readiness check.
        var result = _commit.TryCommit(snapshot, new[] { Host });
        Assert.True(result.Committed);
        Assert.Equal(RunFlowState.StageDay, result.Snapshot.State);
        Assert.Equal(DayPhase.Feeding, result.Snapshot.Phase);
        Assert.Equal(_cord.HasFeedingAccess(Host), _commit.HasFeedingAccess(Host));
        Assert.Equal(_cord.HasFeedingAccess(NpcSibling), _commit.HasFeedingAccess(NpcSibling));
        Assert.Equal(helpSibling, _commit.HasFeedingAccess(NpcSibling));
        Assert.Equal(helpSibling ? PrologueCordState.Free : PrologueCordState.Tethered,
            _cord.GetState(NpcSibling));
        Assert.Equal(Layout, _cord.LayoutId);
        _output.WriteLine($"help={helpSibling}: after commit host={_commit.HasFeedingAccess(Host)} " +
                          $"npc={_commit.HasFeedingAccess(NpcSibling)} layout={_cord.LayoutId}");
    }

    [Fact]
    public void SameInput_IsDeterministicInStateAndHash()
    {
        (ulong flowHash, ulong cordHash, string log) first = RunScenario(Host);
        (ulong flowHash, ulong cordHash, string log) second = RunScenario(Host);

        Assert.Equal(first.flowHash, second.flowHash);
        Assert.Equal(first.cordHash, second.cordHash);
        Assert.Equal(first.log, second.log);
        _output.WriteLine($"run 1: {first.log} flow=0x{first.flowHash:x16} cord=0x{first.cordHash:x16}");
        _output.WriteLine($"run 2: {second.log} flow=0x{second.flowHash:x16} cord=0x{second.cordHash:x16}");
    }

    [Fact]
    public void RejectsMissingDependencies()
    {
        Assert.Throws<ArgumentNullException>(() => new PrologueFlowCommit(null!, _cord));
        Assert.Throws<ArgumentNullException>(() => new PrologueFlowCommit(_readiness, null!));
        Assert.Throws<ArgumentNullException>(() => _commit.TryCommit((RunFlowSnapshot)null!, new[] { Host }));
        Assert.Throws<ArgumentNullException>(() => _commit.TryCommit((HostDayClock)null!, new[] { Host }));
        Assert.Throws<ArgumentNullException>(() => _commit.TryCommit(Prologue(), null!));
        Assert.Throws<ArgumentNullException>(() => _commit.TryCommit(
            new HostDayClock(new DayPhaseClock(10, 10, 10, 10), initialFlow: Prologue()), null!));
    }

    private static (ulong flowHash, ulong cordHash, string log) RunScenario(int host)
    {
        var readiness = new PrologueReadiness();
        var cord = new PrologueCord(Layout, readiness);
        var commit = new PrologueFlowCommit(readiness, cord);
        cord.Register(host, startsTethered: true);
        cord.Register(NpcSibling, startsTethered: true);
        cord.TryRelease(host, PrologueCordAction.Bite);
        cord.TryHelpSibling(host, NpcSibling, PrologueCordAction.Tug);
        ConfirmReady(readiness, host);

        var snapshot = Prologue();
        var result = commit.TryCommit(snapshot, new[] { host });
        string log = $"committed={result.Committed} state={result.Snapshot.State} " +
                     $"day={result.Snapshot.Day} phase={result.Snapshot.Phase}";
        return (result.Snapshot.ComputeHash(), cord.ComputeStateHash(), log);
    }

    private static void ConfirmReady(PrologueReadiness readiness, int pigId)
    {
        readiness.ConfirmFeedingCompleted(pigId);
        foreach (PrologueExercise exercise in Exercises) readiness.ConfirmExercise(pigId, exercise);
    }
}
