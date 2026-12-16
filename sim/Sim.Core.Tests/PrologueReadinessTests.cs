using System;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public class PrologueReadinessTests
{
    private static readonly PrologueExercise[] Exercises =
    {
        PrologueExercise.Touch,
        PrologueExercise.Push,
        PrologueExercise.Pry,
        PrologueExercise.Dig,
    };

    private readonly PrologueReadiness _readiness = new();
    private readonly ITestOutputHelper _output;

    public PrologueReadinessTests(ITestOutputHelper output) => _output = output;

    [Theory]
    [InlineData(PrologueExercise.Touch)]
    [InlineData(PrologueExercise.Push)]
    [InlineData(PrologueExercise.Pry)]
    [InlineData(PrologueExercise.Dig)]
    public void SoloRequiresEveryDistinctExercise(PrologueExercise missing)
    {
        const int pig = 1;
        _readiness.ConfirmFreed(pig);
        _readiness.ConfirmFeedingCompleted(pig);
        foreach (var exercise in Exercises)
        {
            if (exercise == missing) continue;
            _readiness.ConfirmExercise(pig, exercise);
            _readiness.ConfirmExercise(pig, exercise);
        }

        AssertParty(false, $"missing {missing}, all other results repeated", pig);

        _readiness.ConfirmExercise(pig, missing);
        AssertParty(true, $"confirmed {missing}", pig);
        AssertParty(false, "same roster checked again", pig);
        AssertParty(false, "another ready pig after the completion fact", ConfirmReadyPig(2));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void ExercisesRequireBothFreedomAndFeeding(bool missingFreedom)
    {
        const int pig = 1;
        foreach (var exercise in Exercises) _readiness.ConfirmExercise(pig, exercise);
        if (missingFreedom) _readiness.ConfirmFeedingCompleted(pig);
        else _readiness.ConfirmFreed(pig);

        AssertParty(false, missingFreedom ? "freedom missing" : "feeding missing", pig);

        if (missingFreedom) _readiness.ConfirmFreed(pig);
        else _readiness.ConfirmFeedingCompleted(pig);
        AssertParty(true, "all facts confirmed", pig);
    }

    [Fact]
    public void TwoPlayersUseProgressOfTheirCurrentPigs()
    {
        ConfirmReadyPig(1);
        AssertParty(false, "guest pig has no progress", 1, 2);

        _readiness.ConfirmFreed(2);
        _readiness.ConfirmFeedingCompleted(2);
        foreach (var exercise in Exercises) _readiness.ConfirmExercise(2, exercise);
        AssertParty(false, "guest switched to an untrained sibling", 1, 3);

        ConfirmReadyPig(3);
        AssertParty(true, "host and guest's current pig are ready", 1, 3);
    }

    [Fact]
    public void FourPlayersReevaluateWhenUnreadyGuestLeaves()
    {
        ConfirmReadyPig(1);
        ConfirmReadyPig(2);
        ConfirmReadyPig(3);
        _readiness.ConfirmFreed(4);
        _readiness.ConfirmFreed(5); // NPC sibling.

        AssertParty(false, "one active guest is unready", 1, 2, 3, 4);
        AssertParty(true, "guest 4 left, remaining players are ready", 1, 2, 3);
        AssertParty(false, "guest returned after the completion fact", 1, 2, 3, ConfirmReadyPig(4));
    }

    [Fact]
    public void EmptyRosterDoesNotConsumeCompletion()
    {
        ConfirmReadyPig(1);

        AssertParty(false, "no active players");
        AssertParty(true, "ready pig is now controlled", 1);
    }

    [Fact]
    public void InvalidExerciseCannotCompletePig()
    {
        _readiness.ConfirmFreed(1);
        _readiness.ConfirmFeedingCompleted(1);

        Assert.Throws<ArgumentOutOfRangeException>(() => _readiness.ConfirmExercise(1, (PrologueExercise)99));
        AssertParty(false, "no valid exercise was confirmed", 1);
    }

    private int ConfirmReadyPig(int pigId)
    {
        _readiness.ConfirmFreed(pigId);
        _readiness.ConfirmFeedingCompleted(pigId);
        foreach (var exercise in Exercises) _readiness.ConfirmExercise(pigId, exercise);
        return pigId;
    }

    private void AssertParty(bool expected, string scenario, params int[] pigs)
    {
        bool ready = _readiness.TryComplete(pigs);
        _output.WriteLine($"{scenario} | active pigs [{string.Join(", ", pigs)}] | newly ready: {ready}");
        Assert.Equal(expected, ready);
    }
}
