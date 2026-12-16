using System;
using Xunit;
using static Sim.Core.RunParticipant;

namespace Sim.Core.Tests;

public class RunEndEvaluatorTests
{
    [Theory]
    [InlineData(true, false, RunEndReason.Escaped)]
    [InlineData(false, true, RunEndReason.Abandoned)]
    [InlineData(false, false, RunEndReason.AllDead)]
    [InlineData(true, true, RunEndReason.Escaped)]
    public void SimultaneousConditions_RespectPriority(bool escaped, bool accepted, RunEndReason expected)
    {
        var result = RunEndEvaluator.Evaluate(new[] { Dead }, 0, escaped, accepted);
        Assert.Equal(expected, result.Reason);
        Assert.True(result.RunEnded);
    }

    [Theory]
    [InlineData(true, false, RunEndReason.Escaped)]
    [InlineData(false, true, RunEndReason.Abandoned)]
    public void EscapeAndAcceptedVote_EndRunWithSurvivors(bool escaped, bool accepted, RunEndReason expected)
    {
        var result = RunEndEvaluator.Evaluate(new[] { Alive }, 1, escaped, accepted);
        Assert.Equal(expected, result.Reason);
        Assert.True(result.RunEnded);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    [InlineData(4)]
    public void LastDeath_RequiresEmptyPool(int playerCount)
    {
        var players = new RunParticipant[playerCount];
        Array.Fill(players, Dead);
        players[playerCount - 1] = Alive;
        AssertRunning(RunEndEvaluator.Evaluate(players, 0));

        players[playerCount - 1] = Dead;
        AssertRunning(RunEndEvaluator.Evaluate(players, 1));
        var result = RunEndEvaluator.Evaluate(players, 0);
        Assert.Equal(RunEndReason.AllDead, result.Reason);
        Assert.True(result.RunEnded);
    }

    [Fact]
    public void Elimination_DependsOnPoolAndPersists()
    {
        Assert.False(RunEndEvaluator.IsEliminated(Alive, 0));
        Assert.False(RunEndEvaluator.IsEliminated(Npc, 0));
        Assert.False(RunEndEvaluator.IsEliminated(Dead, 1));
        Assert.True(RunEndEvaluator.IsEliminated(Dead, 0));
        Assert.True(RunEndEvaluator.IsEliminated(Eliminated, 1));
        AssertRunning(RunEndEvaluator.Evaluate(new[] { Eliminated, Alive }, 0));
        Assert.Equal(RunEndReason.AllDead, RunEndEvaluator.Evaluate(new[] { Eliminated, Dead, Npc }, 0).Reason);
        Assert.Equal(RunEndReason.AllDead, RunEndEvaluator.Evaluate(new[] { Eliminated }, 0).Reason);
    }

    [Fact]
    public void NoPlayers_DoesNotTriggerAllDead()
    {
        AssertRunning(RunEndEvaluator.Evaluate(Array.Empty<RunParticipant>(), 0));
        AssertRunning(RunEndEvaluator.Evaluate(new[] { Npc, Npc }, 0));
    }

    [Theory]
    [InlineData(false, false)]
    [InlineData(true, false)]
    [InlineData(false, true)]
    public void RunEnded_EmittedOnceAndFirstReasonPreserved(bool escaped, bool accepted)
    {
        var players = new[] { Dead };
        var first = RunEndEvaluator.Evaluate(players, 0, escaped, accepted);
        var repeated = RunEndEvaluator.Evaluate(players, 0, escaped, accepted, first.Reason);
        var later = RunEndEvaluator.Evaluate(new[] { Alive }, 1, !escaped, !accepted, repeated.Reason);
        Assert.True(first.RunEnded);
        Assert.False(repeated.RunEnded);
        Assert.False(later.RunEnded);
        Assert.Equal(first.Reason, repeated.Reason);
        Assert.Equal(first.Reason, later.Reason);
    }

    [Fact]
    public void InvalidInputs_AreRejected()
    {
        Assert.Throws<ArgumentNullException>(() => RunEndEvaluator.Evaluate(null!, 0));
        Assert.Throws<ArgumentOutOfRangeException>(() => RunEndEvaluator.Evaluate(new[] { Dead }, -1));
        Assert.Throws<ArgumentOutOfRangeException>(() => RunEndEvaluator.IsEliminated(Dead, -1));
    }

    private static void AssertRunning(RunEndResult result)
    {
        Assert.Null(result.Reason);
        Assert.False(result.RunEnded);
    }
}
