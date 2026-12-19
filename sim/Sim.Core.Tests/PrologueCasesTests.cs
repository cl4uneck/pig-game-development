using System.Collections.Generic;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// Prologue card §7 criteria (R1–R5) as integration cases over PrologueCord wired to
/// PrologueReadiness: the cord confirms freedom, readiness gates the stage transition.
/// Unit-level behaviour of each class is covered by PrologueCordTests and
/// PrologueReadinessTests; these cases exercise the host flow end to end.
/// </summary>
public class PrologueCasesTests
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

    private readonly PrologueReadiness _readiness = new();
    private readonly List<int> _freed = new();
    private readonly PrologueCord _cord;
    private readonly ITestOutputHelper _output;

    public PrologueCasesTests(ITestOutputHelper output)
    {
        _output = output;
        _cord = new PrologueCord(Layout, pigId =>
        {
            _freed.Add(pigId);
            _readiness.ConfirmFreed(pigId);
        });
    }

    [Fact]
    public void SoloPath_TetheredPigReachesTransitionOnlyAfterFullProgress()
    {
        Assert.True(_cord.Register(Host, startsTethered: true));
        Assert.False(_cord.HasFeedingAccess(Host));
        Assert.False(_readiness.TryComplete(new[] { Host })); // not freed yet: R1

        Assert.True(_cord.TryRelease(Host, PrologueCordAction.Tug));
        _readiness.ConfirmFeedingCompleted(Host);
        foreach (PrologueExercise exercise in Exercises) _readiness.ConfirmExercise(Host, exercise);

        Assert.True(_readiness.TryComplete(new[] { Host }));
        Assert.False(_readiness.TryComplete(new[] { Host })); // R4: exactly one transition
        Assert.Equal(new[] { Host }, _freed);
        _output.WriteLine("R1 solo: tether -> release -> feeding -> exercises -> one transition");
    }

    [Fact]
    public void HelpBranch_BothPlayersReachTheSharedFeedingPlace()
    {
        _cord.Register(Host, startsTethered: true);
        _cord.Register(Guest, startsTethered: true);

        Assert.True(_cord.TryRelease(Host, PrologueCordAction.Bite));
        Assert.True(_cord.TryHelpSibling(Host, Guest, PrologueCordAction.Tug));

        Assert.True(_cord.HasFeedingAccess(Host));
        Assert.True(_cord.HasFeedingAccess(Guest));
        Assert.Equal(PrologueSiblingChoice.Helped, _cord.GetSiblingChoice(Host));

        ConfirmReadyViaCord(Host);
        ConfirmReadyViaCord(Guest);
        Assert.True(_readiness.TryComplete(new[] { Host, Guest }));
        Assert.Equal(Layout, _cord.LayoutId); // R2: layout preserved on both branches
        _output.WriteLine("R2 help: both pigs at the shared feeding place, transition granted");
    }

    [Fact]
    public void LeaveBranch_NpcSiblingStaysTetheredAndDoesNotHoldTheBarrier()
    {
        _cord.Register(Host, startsTethered: true);
        _cord.Register(NpcSibling, startsTethered: true);

        Assert.True(_cord.TryRelease(Host, PrologueCordAction.Tug));
        Assert.True(_cord.TryLeaveSibling(Host, NpcSibling));

        Assert.Equal(PrologueCordState.Tethered, _cord.GetState(NpcSibling));
        Assert.False(_cord.HasFeedingAccess(NpcSibling));

        ConfirmReadyViaCord(Host);
        // R5: the roster holds only active players, so the tethered NPC cannot block.
        Assert.True(_readiness.TryComplete(new[] { Host }));
        _output.WriteLine("R2 leave + R5: solo host transitions while the NPC sibling stays tethered");
    }

    [Fact]
    public void EachExerciseContactConfirmsOnlyItsOwnResult()
    {
        _cord.Register(Host, startsTethered: false); // R1: free start skips the tether
        _readiness.ConfirmFeedingCompleted(Host);

        // Scrambled order with a repeated contact per goal: only the last distinct
        // exercise completes the pig, so no contact counts as a different one.
        var order = new[]
        {
            PrologueExercise.Dig,
            PrologueExercise.Touch,
            PrologueExercise.Push,
            PrologueExercise.Pry,
        };
        for (int i = 0; i < order.Length; i++)
        {
            _readiness.ConfirmExercise(Host, order[i]);
            _readiness.ConfirmExercise(Host, order[i]);
            bool expected = i == order.Length - 1;
            Assert.Equal(expected, _readiness.TryComplete(new[] { Host }));
        }

        _output.WriteLine("R3: each contact confirmed exactly its own exercise result");
    }

    [Fact]
    public void FailedContactIsNotCountedUntilAValidOneConfirmsIt()
    {
        _cord.Register(Host, startsTethered: true);

        // A snout contact is not a release action: the host has no success to confirm,
        // so no freedom fact appears and the pig cannot feed or train.
        Assert.False(_cord.TryRelease(Host, PrologueCordAction.Snout));
        Assert.Equal(PrologueCordState.Tethered, _cord.GetState(Host));
        Assert.False(_readiness.TryComplete(new[] { Host }));
        Assert.Empty(_freed);

        // The failed contact keeps counting as failed even after a valid release:
        // without its own exercise result the pig stays behind the barrier.
        Assert.True(_cord.TryRelease(Host, PrologueCordAction.Bite));
        _readiness.ConfirmFeedingCompleted(Host);
        _readiness.ConfirmExercise(Host, PrologueExercise.Touch);
        _readiness.ConfirmExercise(Host, PrologueExercise.Push);
        _readiness.ConfirmExercise(Host, PrologueExercise.Pry);
        Assert.False(_readiness.TryComplete(new[] { Host }));

        _readiness.ConfirmExercise(Host, PrologueExercise.Dig); // successful retry
        Assert.True(_readiness.TryComplete(new[] { Host }));
        _output.WriteLine("R3: failed contact granted nothing; a valid one unblocked the pig");
    }

    [Fact]
    public void NegativeControl_MissingExerciseBlocksTransition()
    {
        ConfirmReadyViaCord(Host);
        ConfirmReadyViaCord(Guest, skipExercise: PrologueExercise.Dig);

        // Negative control from §7: without one exercise the transition is denied
        // even though every other fact of both pigs is confirmed.
        Assert.False(_readiness.TryComplete(new[] { Host, Guest }));

        _readiness.ConfirmExercise(Guest, PrologueExercise.Dig);
        Assert.True(_readiness.TryComplete(new[] { Host, Guest }));
        _output.WriteLine("R4 negative control: one missing exercise blocked the transition");
    }

    [Fact]
    public void GuestJoinAndLeaveNeverRestartThePrologue()
    {
        ConfirmReadyViaCord(Host);
        ConfirmReadyViaCord(Guest);
        _cord.Register(NpcSibling, startsTethered: true); // NPC in the scene, not in the roster
        Assert.True(_readiness.TryComplete(new[] { Host, Guest }));
        ulong hashAfterTransition = _cord.ComputeStateHash();

        // A late join of an unready pig does not restart the scene and does not
        // hand out the completion fact a second time.
        Assert.False(_readiness.TryComplete(new[] { Host, Guest, NpcSibling }));
        Assert.Equal(hashAfterTransition, _cord.ComputeStateHash());

        // The guest leaves: still no second transition, cord state untouched.
        Assert.False(_readiness.TryComplete(new[] { Host }));
        Assert.Equal(hashAfterTransition, _cord.ComputeStateHash());
        Assert.Equal(PrologueCordState.Tethered, _cord.GetState(NpcSibling));
        _output.WriteLine("R4-R5: join/leave after completion neither restarts nor re-reports");
    }

    private void ConfirmReadyViaCord(int pigId, PrologueExercise? skipExercise = null)
    {
        _cord.Register(pigId, startsTethered: true);
        _cord.TryRelease(pigId, PrologueCordAction.Tug);
        _readiness.ConfirmFeedingCompleted(pigId);
        foreach (PrologueExercise exercise in Exercises)
        {
            if (exercise == skipExercise) continue;
            _readiness.ConfirmExercise(pigId, exercise);
        }
    }
}
