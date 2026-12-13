using System;
using Xunit;

namespace Sim.Core.Tests;

public class NightSaveTransitionTests
{
    private const long End = 15300;

    [Theory]
    [InlineData(0, false)]
    [InlineData(12599, false)]
    [InlineData(12600, false)] // Cleaning starts here.
    [InlineData(15299, false)]
    [InlineData(15300, true)]
    [InlineData(15301, true)]
    [InlineData(long.MaxValue, true)]
    public void SoloStartsWritingExactlyAfterCleaning(long tick, bool allowed)
    {
        var night = new NightSaveTransition(1, isCoop: false);
        Assert.Equal(allowed, night.TrySleep(tick, new[] { 75.0 }));
        Assert.Equal(allowed, night.Pending != null);
        Assert.Equal(1, night.Day);
    }

    [Fact]
    public void SaveIsStagedOnceAndOnlyMatchingSuccessCommitsIt()
    {
        var night = new NightSaveTransition(7, isCoop: false);
        double[] fatigue = { 99.5 };
        Assert.False(night.CompleteWrite(0, true));
        Assert.True(night.TrySleep(End, fatigue));
        var save = Assert.IsType<NightSave>(night.Pending);
        Assert.Equal(99.5, fatigue[0]);
        fatigue[0] = 0;
        Assert.Equal(39.5, save.Fatigue[0]);
        Assert.Equal(8, save.Day);
        Assert.Equal(DayPhase.Feeding, save.Phase);
        Assert.False(night.TrySleep(End, fatigue));
        Assert.False(night.CompleteWrite(save.Attempt + 1, true));
        Assert.Same(save, night.Pending);
        Assert.Equal(7, night.Day);
        Assert.Null(night.Confirmed);
        Assert.True(night.CompleteWrite(save.Attempt, true));
        Assert.Same(save, night.Confirmed);
        Assert.Null(night.Pending);
        Assert.Equal(8, night.Day);
        Assert.False(night.CompleteWrite(save.Attempt, true));
        Assert.False(night.TrySleep(0, fatigue));
    }

    [Fact]
    public void FailureAllowsRetryWithoutDoubleRecoveryOrStaleConfirmation()
    {
        var night = new NightSaveTransition(3, isCoop: false);
        double[] fatigue = { 100.0 };
        Assert.True(night.TrySleep(End, fatigue));
        long first = night.Pending!.Attempt;
        Assert.True(night.CompleteWrite(first, false));
        Assert.Null(night.Pending);
        Assert.Null(night.Confirmed);
        Assert.Equal(3, night.Day);
        Assert.Equal(100, fatigue[0]);
        Assert.True(night.TrySleep(End, fatigue));
        Assert.False(night.CompleteWrite(first, true));
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, true));
        Assert.Equal(4, night.Day);
        Assert.Equal(40, night.Confirmed!.Fatigue[0]);
    }

    private static CoopVoteSession OpenVote(string target = NightSaveTransition.SleepVoteTarget)
    {
        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, target)));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        return vote;
    }

    [Fact]
    public void CoopRequiresPassedSleepVoteAndRecoversEveryoneIncludingAbstainers()
    {
        var night = new NightSaveTransition(1, isCoop: true);
        double[] fatigue = { 42, 95.25, 60, 0 };
        var vote = OpenVote();
        Assert.False(night.TrySleep(End, fatigue));
        Assert.False(night.TrySleep(End, fatigue, vote.GetSnapshot()));
        var passed = vote.Step(CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(1, passed.AbstainedCount);
        Assert.False(night.TrySleep(End - 1, fatigue, passed));
        Assert.True(night.TrySleep(End, fatigue, passed));
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, true));
        Assert.Equal(new[] { 0, 35.25, 0, 0 }, night.Confirmed!.Fatigue);
        Assert.Equal(2, night.Day);
    }

    [Fact]
    public void OnlySleepVotesCountAndStrictMajorityIsEnough()
    {
        var night = new NightSaveTransition(1, true);
        double[] fatigue = { 100, 90, 80 };
        var other = OpenVote("other");
        other.CastVote(1, VoteChoice.Yes);
        Assert.False(night.TrySleep(End, fatigue, other.Step(CoopVoteSession.UnanimousCountdownTicks)));

        var vote = OpenVote();
        vote.SetParticipant(2, isNpc: false);
        vote.CastVote(2, VoteChoice.No);
        vote.CastVote(1, VoteChoice.Yes);
        Assert.True(night.TrySleep(End, fatigue, vote.Step(CoopVoteSession.SlowCountdownTicks)));
        Assert.Equal(new[] { 40.0, 30, 20 }, night.Pending!.Fatigue);
    }

    [Fact]
    public void FailedSecondNightKeepsLastConfirmedMorning()
    {
        var night = new NightSaveTransition(1, false);
        Assert.True(night.TrySleep(End, new[] { 70.0 }));
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, true));
        var first = night.Confirmed;
        Assert.True(night.TrySleep(End, new[] { 85.0 }));
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, false));
        Assert.Same(first, night.Confirmed);
        Assert.Equal(2, night.Day);
    }

    [Fact]
    public void RefusalOrNoVoteNeverForcesSleep()
    {
        var solo = new NightSaveTransition(1, isCoop: false);
        Assert.False(solo.TrySleep(long.MaxValue, new[] { 100.0 }, wantsSleep: false));
        Assert.Null(solo.Pending);
        Assert.Equal(1, solo.Day);

        var night = new NightSaveTransition(1, isCoop: true);
        var vote = OpenVote();
        vote.CastVote(1, VoteChoice.No);
        Assert.False(night.TrySleep(long.MaxValue, new[] { 90.0, 70.0 }, vote.Step(10000)));
        Assert.Null(night.Pending);
        Assert.Equal(1, night.Day);
    }

    [Fact]
    public void CustomScheduleAndRecoveryAreRespected()
    {
        var night = new NightSaveTransition(1, false, new DayPhaseClock(1, 2, 3, 4), 2.25);
        Assert.False(night.TrySleep(9, new[] { 10.0 }));
        Assert.True(night.TrySleep(10, new[] { 10.0 }));
        Assert.Equal(7.75, night.Pending!.Fatigue[0]);
    }

    [Theory]
    [InlineData(double.NaN)]
    [InlineData(double.PositiveInfinity)]
    [InlineData(-1)]
    public void RejectsInvalidValuesBeforeStaging(double value)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => new NightSaveTransition(1, false, recovery: value));
        var night = new NightSaveTransition(1, false);
        Assert.Throws<ArgumentOutOfRangeException>(() => night.TrySleep(End, new[] { value }));
        Assert.Null(night.Pending);
    }

    [Fact]
    public void ReplayProducesSameHashAndDistinguishesDifferentFatigue()
    {
        static ulong Replay(double fatigue)
        {
            var night = new NightSaveTransition(1, false);
            night.TrySleep(End, new[] { fatigue });
            night.CompleteWrite(night.Pending!.Attempt, false);
            night.TrySleep(End, new[] { fatigue });
            night.CompleteWrite(night.Pending!.Attempt, true);
            return night.Confirmed!.ComputeHash();
        }

        Assert.Equal(Replay(80), Replay(80));
        Assert.NotEqual(Replay(80), Replay(81));
    }
}
