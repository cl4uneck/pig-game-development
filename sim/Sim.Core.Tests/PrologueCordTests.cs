using System;
using System.Collections.Generic;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public class PrologueCordTests
{
    private const string Layout = "stage1.l1.fixture-a";
    private const int Player = 1;
    private const int Sibling = 7;

    private readonly List<int> _freed = new();
    private readonly PrologueCord _cord;
    private readonly ITestOutputHelper _output;

    public PrologueCordTests(ITestOutputHelper output)
    {
        _output = output;
        _cord = new PrologueCord(Layout, _freed.Add);
    }

    [Theory]
    [InlineData(PrologueCordAction.Tug)]
    [InlineData(PrologueCordAction.Bite)]
    public void TetheredPigReachesFeedingOnlyAfterValidRelease(PrologueCordAction action)
    {
        Assert.True(_cord.Register(Player, startsTethered: true));
        Assert.Equal(PrologueCordState.Tethered, _cord.GetState(Player));
        Assert.False(_cord.HasFeedingAccess(Player));
        Assert.Empty(_freed);

        Assert.True(_cord.TryRelease(Player, action));

        Assert.Equal(PrologueCordState.Free, _cord.GetState(Player));
        Assert.True(_cord.HasFeedingAccess(Player));
        Assert.Equal(new[] { Player }, _freed);
        _output.WriteLine($"R1 {action}: tethered -> free, feeding access, freed={string.Join(",", _freed)}");
    }

    [Fact]
    public void FreeStartSkipsTetherAndConfirmsFreedomOnce()
    {
        Assert.True(_cord.Register(Player, startsTethered: false));

        Assert.Equal(PrologueCordState.Free, _cord.GetState(Player));
        Assert.True(_cord.HasFeedingAccess(Player));
        Assert.Equal(new[] { Player }, _freed);

        ulong before = _cord.ComputeStateHash();
        Assert.False(_cord.TryRelease(Player, PrologueCordAction.Tug));
        Assert.False(_cord.Register(Player, startsTethered: true));
        Assert.Equal(PrologueCordState.Free, _cord.GetState(Player));
        Assert.Equal(before, _cord.ComputeStateHash());
        Assert.Equal(new[] { Player }, _freed);
    }

    [Theory]
    [InlineData(PrologueCordAction.Snout)]
    [InlineData((PrologueCordAction)99)]
    public void InvalidReleaseActionChangesNothing(PrologueCordAction action)
    {
        _cord.Register(Player, startsTethered: true);
        ulong before = _cord.ComputeStateHash();

        Assert.False(_cord.TryRelease(Player, action));

        Assert.Equal(PrologueCordState.Tethered, _cord.GetState(Player));
        Assert.False(_cord.HasFeedingAccess(Player));
        Assert.Equal(before, _cord.ComputeStateHash());
        Assert.Empty(_freed);
    }

    [Fact]
    public void RepeatedReleaseChangesNothingAndConfirmsOnce()
    {
        _cord.Register(Player, startsTethered: true);
        Assert.True(_cord.TryRelease(Player, PrologueCordAction.Bite));
        ulong afterRelease = _cord.ComputeStateHash();

        Assert.False(_cord.TryRelease(Player, PrologueCordAction.Bite));
        Assert.False(_cord.TryRelease(Player, PrologueCordAction.Tug));

        Assert.Equal(afterRelease, _cord.ComputeStateHash());
        Assert.Equal(new[] { Player }, _freed);
    }

    [Fact]
    public void UnregisteredPigHasNoStateAndCannotRelease()
    {
        Assert.Equal(PrologueCordState.Unregistered, _cord.GetState(Player));
        Assert.False(_cord.HasFeedingAccess(Player));
        Assert.False(_cord.TryRelease(Player, PrologueCordAction.Tug));
        Assert.Equal(PrologueCordState.Unregistered, _cord.GetState(Player));
        Assert.Empty(_freed);
    }

    [Theory]
    [InlineData(PrologueCordAction.Tug)]
    [InlineData(PrologueCordAction.Bite)]
    public void HelpFreesSiblingAndGivesItTheSameFeedingPlace(PrologueCordAction action)
    {
        _cord.Register(Player, startsTethered: false);
        _cord.Register(Sibling, startsTethered: true);
        Assert.False(_cord.HasFeedingAccess(Sibling));

        Assert.True(_cord.TryHelpSibling(Player, Sibling, action));

        Assert.Equal(PrologueCordState.Free, _cord.GetState(Sibling));
        Assert.True(_cord.HasFeedingAccess(Sibling));
        Assert.True(_cord.HasFeedingAccess(Player));
        Assert.Equal(PrologueSiblingChoice.Helped, _cord.GetSiblingChoice(Player));
        Assert.Equal(Layout, _cord.LayoutId);
        Assert.Equal(new[] { Player, Sibling }, _freed);
        _output.WriteLine($"R2 help {action}: sibling free, layout={_cord.LayoutId}, freed={string.Join(",", _freed)}");
    }

    [Fact]
    public void LeaveKeepsSiblingTetheredAndLayout()
    {
        _cord.Register(Player, startsTethered: false);
        _cord.Register(Sibling, startsTethered: true);

        Assert.True(_cord.TryLeaveSibling(Player, Sibling));

        Assert.Equal(PrologueCordState.Tethered, _cord.GetState(Sibling));
        Assert.False(_cord.HasFeedingAccess(Sibling));
        Assert.True(_cord.HasFeedingAccess(Player));
        Assert.Equal(PrologueSiblingChoice.Left, _cord.GetSiblingChoice(Player));
        Assert.Equal(Layout, _cord.LayoutId);
        Assert.Equal(new[] { Player }, _freed);
    }

    [Fact]
    public void SiblingChoiceIsMadeOnce()
    {
        _cord.Register(Player, startsTethered: false);
        _cord.Register(Sibling, startsTethered: true);
        Assert.True(_cord.TryLeaveSibling(Player, Sibling));
        ulong afterLeave = _cord.ComputeStateHash();

        Assert.False(_cord.TryHelpSibling(Player, Sibling, PrologueCordAction.Bite));
        Assert.False(_cord.TryLeaveSibling(Player, Sibling));

        Assert.Equal(afterLeave, _cord.ComputeStateHash());
        Assert.Equal(PrologueCordState.Tethered, _cord.GetState(Sibling));
        Assert.Equal(new[] { Player }, _freed);
    }

    [Fact]
    public void RepeatedHelpConfirmsSiblingFreedomOnce()
    {
        const int secondPlayer = 2;
        _cord.Register(Player, startsTethered: false);
        _cord.Register(secondPlayer, startsTethered: false);
        _cord.Register(Sibling, startsTethered: true);

        Assert.True(_cord.TryHelpSibling(Player, Sibling, PrologueCordAction.Tug));
        ulong afterHelp = _cord.ComputeStateHash();
        Assert.False(_cord.TryHelpSibling(Player, Sibling, PrologueCordAction.Tug));
        Assert.False(_cord.TryHelpSibling(secondPlayer, Sibling, PrologueCordAction.Bite));
        Assert.False(_cord.TryRelease(Sibling, PrologueCordAction.Bite));

        Assert.Equal(afterHelp, _cord.ComputeStateHash());
        Assert.Equal(new[] { Player, secondPlayer, Sibling }, _freed);
    }

    [Fact]
    public void HelpRequiresFreeHelperValidActionAndTetheredOtherPig()
    {
        const int otherSibling = 8;
        _cord.Register(Player, startsTethered: true);
        _cord.Register(Sibling, startsTethered: true);
        ulong before = _cord.ComputeStateHash();

        Assert.False(_cord.TryHelpSibling(Player, Sibling, PrologueCordAction.Tug)); // helper still tethered
        Assert.False(_cord.TryLeaveSibling(Player, Sibling));
        Assert.Equal(before, _cord.ComputeStateHash());

        _cord.TryRelease(Player, PrologueCordAction.Tug);
        before = _cord.ComputeStateHash();
        Assert.False(_cord.TryHelpSibling(Player, Sibling, PrologueCordAction.Snout));
        Assert.False(_cord.TryHelpSibling(Player, Sibling, (PrologueCordAction)99));
        Assert.False(_cord.TryHelpSibling(Player, Player, PrologueCordAction.Tug));
        Assert.False(_cord.TryHelpSibling(Player, otherSibling, PrologueCordAction.Tug)); // unregistered
        Assert.False(_cord.TryLeaveSibling(Player, Player));
        Assert.False(_cord.TryLeaveSibling(Player, otherSibling));

        Assert.Equal(before, _cord.ComputeStateHash());
        Assert.Equal(PrologueSiblingChoice.None, _cord.GetSiblingChoice(Player));
        Assert.Equal(new[] { Player }, _freed);
    }

    [Fact]
    public void ReadinessReceivesFreedomFromTheCord()
    {
        var readiness = new PrologueReadiness();
        var cord = new PrologueCord(Layout, readiness);
        cord.Register(Player, startsTethered: true);
        ConfirmFedAndTrained(readiness, Player);

        Assert.False(readiness.TryComplete(new[] { Player }));

        Assert.True(cord.TryRelease(Player, PrologueCordAction.Tug));
        Assert.True(readiness.TryComplete(new[] { Player }));
    }

    [Fact]
    public void SameCommandSequenceGivesSameState()
    {
        ulong first = RunExample(out string firstLog);
        ulong second = RunExample(out string secondLog);

        _output.WriteLine($"run 1: {firstLog} hash=0x{first:x16}");
        _output.WriteLine($"run 2: {secondLog} hash=0x{second:x16}");
        Assert.Equal(first, second);
        Assert.Equal(firstLog, secondLog);

        var otherLayout = new PrologueCord("stage1.l1.fixture-b", _ => { });
        otherLayout.Register(Player, startsTethered: true);
        var sameLayout = new PrologueCord(Layout, _ => { });
        sameLayout.Register(Player, startsTethered: true);
        Assert.NotEqual(sameLayout.ComputeStateHash(), otherLayout.ComputeStateHash());
    }

    [Fact]
    public void RejectsMissingDependencies()
    {
        Assert.Throws<ArgumentException>(() => new PrologueCord(" ", _ => { }));
        Assert.Throws<ArgumentNullException>(() => new PrologueCord(Layout, (Action<int>)null!));
        Assert.Throws<ArgumentNullException>(() => new PrologueCord(Layout, (PrologueReadiness)null!));
    }

    private static ulong RunExample(out string log)
    {
        var freed = new List<int>();
        var cord = new PrologueCord(Layout, freed.Add);
        cord.Register(3, startsTethered: true);
        cord.Register(Player, startsTethered: true);
        cord.Register(Sibling, startsTethered: true);
        cord.Register(2, startsTethered: false);
        cord.TryRelease(Player, PrologueCordAction.Snout);
        cord.TryRelease(Player, PrologueCordAction.Bite);
        cord.TryHelpSibling(Player, Sibling, PrologueCordAction.Tug);
        cord.TryLeaveSibling(2, 3);
        cord.TryRelease(3, PrologueCordAction.Tug);
        log = $"freed=[{string.Join(",", freed)}] choices={cord.GetSiblingChoice(Player)}/{cord.GetSiblingChoice(2)}";
        return cord.ComputeStateHash();
    }

    private static void ConfirmFedAndTrained(PrologueReadiness readiness, int pig)
    {
        readiness.ConfirmFeedingCompleted(pig);
        readiness.ConfirmExercise(pig, PrologueExercise.Touch);
        readiness.ConfirmExercise(pig, PrologueExercise.Push);
        readiness.ConfirmExercise(pig, PrologueExercise.Pry);
        readiness.ConfirmExercise(pig, PrologueExercise.Dig);
    }
}
