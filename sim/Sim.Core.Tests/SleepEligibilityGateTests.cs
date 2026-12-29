using System;
using System.IO;
using System.Text.Json;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Sleep eligibility gate (killtest-spec R14, R15, R17; ZR-11; testing/m3-sleep-boundary-cases.md S-01..S-06, N-03).
/// Numbers come from content/tunables/day_cycle, not from literals.
/// </summary>
public class SleepEligibilityGateTests
{
    private const int Hz = SimTick.Hz;
    private static readonly string TunablesDir = Path.Combine(RepoPaths.Content, "tunables", "day_cycle");

    private static double Tunable(string file)
    {
        using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(TunablesDir, file + ".json")));
        return doc.RootElement.GetProperty("value").GetDouble();
    }

    private static long PhaseTicks(string phase) => (long)(Tunable("phases_seconds_" + phase) * Hz);

    private static long FeedingTicks => PhaseTicks("feeding");
    private static long InspectionTicks => PhaseTicks("inspection");
    private static long FreedomTicks => PhaseTicks("freedom");
    private static long CleaningTicks => PhaseTicks("cleaning");
    private static long UnlockTicks => FeedingTicks + InspectionTicks + FreedomTicks + CleaningTicks;
    private static long SilenceTicks => (long)(Tunable("vote_silence_seconds") * Hz);
    private static long SlowTicks => (long)(Tunable("vote_slow_seconds") * Hz);
    private static long UnanimousTicks => (long)(Tunable("vote_unanimous_seconds") * Hz);

    private static SleepEligibilityGate Create(SleepSessionMode mode, long elapsedTicks, int minimumYes = -1)
    {
        if (minimumYes < 0) return SleepEligibilityGate.CreateDefault(mode, elapsedTicks);
        return new SleepEligibilityGate(
            mode, FeedingTicks, InspectionTicks, FreedomTicks, CleaningTicks,
            SilenceTicks, SlowTicks, UnanimousTicks, minimumYes, elapsedTicks);
    }

    private static SleepEligibilityGate Solo(long elapsedTicks, int minimumYes = -1)
    {
        var gate = Create(SleepSessionMode.Solo, elapsedTicks, minimumYes);
        gate.SetPlayer(0, isNpc: false);
        return gate;
    }

    private static SleepEligibilityGate Online(int humans, long elapsedTicks, int minimumYes = -1)
    {
        var gate = Create(SleepSessionMode.Online, elapsedTicks, minimumYes);
        for (int slot = 0; slot < humans; slot++) gate.SetPlayer(slot, isNpc: false);
        return gate;
    }

    // ---- Defaults and validation ----

    [Fact]
    public void CreateDefault_MatchesDayCycleTunables_And510sBoundary()
    {
        Assert.Equal(15300, UnlockTicks);
        Assert.Equal(SleepEligibilityGate.DefaultMinimumYes, (int)Tunable("vote_minimum_yes"));

        var gate = SleepEligibilityGate.CreateDefault(SleepSessionMode.Solo);
        Assert.Equal(UnlockTicks, gate.SleepUnlockTicks);
        Assert.Equal(UnlockTicks, SleepSession.CreateDefault(SleepSessionMode.Solo).SleepUnlockTicks);
        Assert.Equal((long)(510 * Hz), UnlockTicks);
        Assert.Equal(SleepEligibilityGate.DefaultFeedingTicks, FeedingTicks);
        Assert.Equal(SleepEligibilityGate.DefaultInspectionTicks, InspectionTicks);
        Assert.Equal(SleepEligibilityGate.DefaultFreedomTicks, FreedomTicks);
        Assert.Equal(SleepEligibilityGate.DefaultCleaningTicks, CleaningTicks);
        Assert.Equal(SleepEligibilityGate.DefaultSilenceTicks, SilenceTicks);
        Assert.Equal(SleepEligibilityGate.DefaultSlowCountdownTicks, SlowTicks);
        Assert.Equal(SleepEligibilityGate.DefaultUnanimousCountdownTicks, UnanimousTicks);
        Assert.Equal((int)Tunable("vote_minimum_yes"), gate.MinimumYes);
        Assert.Equal(0, gate.ElapsedDayTicks);
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.False(gate.CanLieDown);
        Assert.Equal(DayPhase.Feeding, gate.DayPhaseState.Phase);
    }

    [Fact]
    public void Constructor_RejectsInvalidArguments()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, 0, 1, 1, 1, 1, 1, 1, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, 1, -1, 1, 1, 1, 1, 1, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, 1, 1, 0, 1, 1, 1, 1, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, 1, 1, 1, -5, 1, 1, 1, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, 1, 1, 1, 1, 0, 1, 1, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, 1, 1, 1, 1, 1, 0, 1, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, 1, 1, 1, 1, 1, 1, 0, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, 1, 1, 1, 1, 1, 1, 1, 0));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, 1, 1, 1, 1, 1, 1, 1, 1, -1));
        Assert.Throws<ArgumentOutOfRangeException>(() => SleepEligibilityGate.CreateDefault(SleepSessionMode.Solo, -1));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SleepEligibilityGate(SleepSessionMode.Solo, long.MaxValue, 1, 1, 1, 1, 1, 1, 1));
    }

    // ---- R14: phase boundary ----

    [Fact]
    public void CanLieDown_FalseInEveryTimedPhase_TrueOnlyFromCleaningEnd()
    {
        var gate = Solo(0);
        long[] boundaries =
        {
            0,
            FeedingTicks,
            FeedingTicks + InspectionTicks,
            FeedingTicks + InspectionTicks + FreedomTicks,
            UnlockTicks,
        };

        for (int i = 0; i < 4; i++)
        {
            Assert.False(gate.CanLieDown);
            Assert.Equal(SleepActionResult.TooEarly, gate.LieDown(0));
            gate.AdvanceTo(boundaries[i + 1] - 1);
            Assert.False(gate.CanLieDown);
            Assert.Equal(SleepActionResult.TooEarly, gate.LieDown(0));
            gate.AdvanceTo(boundaries[i + 1]);
        }

        Assert.Equal(UnlockTicks, gate.ElapsedDayTicks);
        Assert.True(gate.CanLieDown);
        Assert.Equal(DayPhase.FreeTime, gate.DayPhaseState.Phase);
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
    }

    [Fact]
    public void Solo_BeforeCleaningEnds_LieDownRejectedWithoutStateChange()
    {
        var gate = Solo(UnlockTicks - 1);
        ulong before = gate.ComputeHash();

        Assert.Equal(DayPhase.Cleaning, gate.DayPhaseState.Phase);
        Assert.Equal(SleepActionResult.TooEarly, gate.LieDown(0));
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.False(gate.IsAsleep(0));
        Assert.Equal(UnlockTicks - 1, gate.ElapsedDayTicks);
        Assert.Equal(before, gate.ComputeHash());
    }

    [Theory]
    [InlineData(0L)]
    [InlineData(1L)]
    [InlineData(1800L)]
    public void Solo_AtAndAfterCleaningEnds_SleepsImmediately(long offset)
    {
        var gate = Solo(UnlockTicks + offset);

        Assert.True(gate.CanLieDown);
        Assert.Equal(DayPhase.FreeTime, gate.DayPhaseState.Phase);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
        Assert.True(gate.IsAsleep(0));
        Assert.Equal(UnlockTicks + offset, gate.ElapsedDayTicks);

        // The clock freezes once asleep; further ticks and repeats change nothing.
        ulong frozen = gate.ComputeHash();
        Assert.Equal(SleepSessionStatus.Asleep, gate.AdvanceTo(UnlockTicks + offset + 1000));
        Assert.Equal(UnlockTicks + offset, gate.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(0));
        Assert.Equal(frozen, gate.ComputeHash());
    }

    [Fact]
    public void Solo_FarPastBoundary_SleepsImmediately()
    {
        var gate = Solo(long.MaxValue);
        Assert.True(gate.CanLieDown);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
    }

    [Fact]
    public void Solo_EarlyAttemptLeavesNoTrace()
    {
        var gate = Solo(UnlockTicks - 1);
        Assert.Equal(SleepActionResult.TooEarly, gate.LieDown(0));

        gate.AdvanceTo(UnlockTicks + SilenceTicks + SlowTicks + UnanimousTicks);
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.False(gate.IsAsleep(0));

        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
    }

    [Fact]
    public void Solo_RefusalContinuesDayWithoutForcedEnd()
    {
        var gate = Solo(UnlockTicks);
        long elapsed = gate.ElapsedDayTicks;

        Assert.Equal(SleepActionResult.DayContinues, gate.Refuse(0));
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.Equal(elapsed, gate.ElapsedDayTicks);
        Assert.False(gate.IsAsleep(0));

        gate.AdvanceTo(UnlockTicks + 600L * Hz);
        Assert.Equal(UnlockTicks + 600L * Hz, gate.ElapsedDayTicks);
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.False(gate.IsAsleep(0));

        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
    }

    // ---- R15, R17: coop vote eligibility ----

    [Fact]
    public void Coop_BeforeCleaningEnds_LieDownTooEarly_NoVoteRecorded()
    {
        var gate = Online(2, UnlockTicks - 1);

        Assert.Equal(SleepActionResult.TooEarly, gate.LieDown(0));
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.Equal(VoteChoice.None, gate.GetVote(0));
        Assert.Equal(0, gate.YesCount);
        Assert.False(gate.IsAbstained(0));

        // Even after the boundary passes, the rejected attempt leaves no vote behind.
        gate.AdvanceTo(UnlockTicks + SilenceTicks + UnanimousTicks);
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.False(gate.IsAsleep(0));
        Assert.False(gate.IsAsleep(1));
    }

    [Fact]
    public void Coop_OnlyActiveHumansVote_NpcsNeverVote()
    {
        var gate = Create(SleepSessionMode.Online, UnlockTicks);
        gate.SetPlayer(0, isNpc: false, active: true);
        gate.SetPlayer(1, isNpc: false, active: true);
        gate.SetPlayer(2, isNpc: true, active: true);
        gate.SetPlayer(3, isNpc: false, active: false);

        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(2));
        Assert.Equal(SleepActionResult.Rejected, gate.Refuse(2));
        Assert.Equal(SleepActionResult.Rejected, gate.StandUp(2));
        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(3));
        Assert.Equal(SleepActionResult.Rejected, gate.Refuse(3));
        Assert.Equal(SleepActionResult.Rejected, gate.StandUp(3));
        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(99));
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.Equal(2, gate.EligibleVoterCount);
        Assert.Equal(1, gate.NpcCount);

        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        Assert.Equal(1, gate.YesCount);
        Assert.Equal(2, gate.EligibleVoterCount);
        Assert.Equal(2, gate.VotingPoolCount);
        Assert.Equal(VoteChoice.None, gate.GetVote(2));
        Assert.Equal(VoteChoice.None, gate.GetVote(3));
        Assert.False(gate.IsActiveVoter(2));
        Assert.False(gate.IsActiveVoter(3));
        Assert.True(gate.IsActiveVoter(0));
        Assert.False(gate.HasPlayer(99));
    }

    [Fact]
    public void Coop_YesWithSilentPartner_AbstainsThenSleepsAfterSilencePlusUnanimous()
    {
        var gate = Online(2, UnlockTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);
        Assert.Equal(0, gate.RemainingCountdownTicks);

        gate.AdvanceTo(UnlockTicks + SilenceTicks - 1);
        Assert.False(gate.IsAbstained(1));
        Assert.Equal(2, gate.VotingPoolCount);
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);

        gate.AdvanceTo(UnlockTicks + SilenceTicks);
        Assert.True(gate.IsAbstained(1));
        Assert.Equal(1, gate.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);
        Assert.Equal(UnanimousTicks, gate.RemainingCountdownTicks);

        gate.AdvanceTo(UnlockTicks + SilenceTicks + UnanimousTicks - 1);
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        Assert.Equal(1, gate.RemainingCountdownTicks);

        gate.AdvanceTo(UnlockTicks + SilenceTicks + UnanimousTicks);
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
        Assert.True(gate.IsAsleep(0));
        Assert.True(gate.IsAsleep(1));
    }

    [Fact]
    public void Coop_RefusalDoesNotCompleteSleep_AndDayHasNoForcedEnd()
    {
        var gate = Online(2, UnlockTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.Refuse(1));

        Assert.Equal(1, gate.YesCount);
        Assert.Equal(1, gate.NoCount);
        Assert.Equal(2, gate.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);
        Assert.Equal(0, gate.RemainingCountdownTicks);
        Assert.False(gate.IsAbstained(1));

        long elapsed = gate.ElapsedDayTicks;
        long extra = SilenceTicks + SlowTicks + 100;
        gate.AdvanceTo(elapsed + extra);

        Assert.Equal(elapsed + extra, gate.ElapsedDayTicks);
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        Assert.False(gate.IsAsleep(0));
        Assert.False(gate.IsAsleep(1));
        Assert.False(gate.IsAbstained(1)); // explicit "no" is not silence
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);
    }

    [Fact]
    public void Coop_BelowMinimumYes_NoCountdownAndDayContinues()
    {
        var gate = Online(2, UnlockTicks, minimumYes: 2);
        Assert.Equal(2, gate.MinimumYes);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));

        // The silent partner abstains, so one yes is the whole pool (unanimity of one),
        // yet minimum_yes = 2 is not reached: no countdown, nobody sleeps.
        gate.AdvanceTo(UnlockTicks + SilenceTicks);
        Assert.True(gate.IsAbstained(1));
        Assert.Equal(1, gate.VotingPoolCount);
        Assert.Equal(1, gate.YesCount);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);
        Assert.Equal(0, gate.RemainingCountdownTicks);

        gate.AdvanceTo(UnlockTicks + SilenceTicks + UnanimousTicks + SlowTicks + 500);
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        Assert.False(gate.IsAsleep(0));
        Assert.False(gate.IsAsleep(1));

        // The abstainer returns with a yes: 2 yes meets minimum_yes and unanimity starts a full 3 s countdown.
        long now = gate.ElapsedDayTicks;
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        Assert.Equal(2, gate.YesCount);
        Assert.Equal(2, gate.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);
        Assert.Equal(UnanimousTicks, gate.RemainingCountdownTicks);

        gate.AdvanceTo(now + UnanimousTicks - 1);
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        gate.AdvanceTo(now + UnanimousTicks);
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
        Assert.True(gate.IsAsleep(0));
        Assert.True(gate.IsAsleep(1));
    }

    [Fact]
    public void Coop_WithdrawnVote_ResetsAndRestartsCountdown()
    {
        var gate = Online(4, UnlockTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(2));
        Assert.Equal(VoteCountdownMode.Slow, gate.CountdownMode);
        Assert.Equal(SlowTicks, gate.RemainingCountdownTicks);

        gate.AdvanceTo(UnlockTicks + 100);
        Assert.Equal(SlowTicks - 100, gate.RemainingCountdownTicks);

        Assert.Equal(SleepActionResult.VoteRecorded, gate.StandUp(2)); // 2 of 4: no strict majority
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);
        Assert.Equal(0, gate.RemainingCountdownTicks);
        Assert.Equal(2, gate.YesCount);
        Assert.Equal(4, gate.VotingPoolCount);
        Assert.Equal(VoteChoice.None, gate.GetVote(2));
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);

        gate.AdvanceTo(UnlockTicks + 150);
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        Assert.False(gate.IsAsleep(0));

        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(2));
        Assert.Equal(VoteCountdownMode.Slow, gate.CountdownMode);
        Assert.Equal(SlowTicks, gate.RemainingCountdownTicks); // restarted in full
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);

        gate.AdvanceTo(UnlockTicks + 150 + SlowTicks);
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
    }

    [Fact]
    public void Coop_AllYesWithdrawn_VoteClosesAndDayContinues()
    {
        var gate = Online(2, UnlockTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);

        Assert.Equal(SleepActionResult.VoteRecorded, gate.StandUp(0));
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.StandUp(1));
        Assert.Equal(0, gate.YesCount);
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);
        Assert.Equal(VoteChoice.None, gate.GetVote(0));
        Assert.Equal(VoteChoice.None, gate.GetVote(1));

        gate.AdvanceTo(UnlockTicks + SilenceTicks + SlowTicks + UnanimousTicks + 100);
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.False(gate.IsAsleep(0));
        Assert.False(gate.IsAsleep(1));
    }

    [Fact]
    public void Coop_ChangedVoteToNo_BlocksSleep_ThenWithdrawingResumesVote()
    {
        var gate = Online(2, UnlockTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);

        gate.AdvanceTo(UnlockTicks + 10);
        Assert.Equal(UnanimousTicks - 10, gate.RemainingCountdownTicks);

        Assert.Equal(SleepActionResult.VoteRecorded, gate.Refuse(1)); // explicit "no" blocks
        Assert.Equal(VoteChoice.No, gate.GetVote(1));
        Assert.Equal(1, gate.YesCount);
        Assert.Equal(2, gate.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);
        Assert.Equal(0, gate.RemainingCountdownTicks);

        gate.AdvanceTo(UnlockTicks + SilenceTicks + SlowTicks + 100);
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        Assert.False(gate.IsAsleep(0));
        Assert.False(gate.IsAsleep(1));
        Assert.False(gate.IsAbstained(1));

        // Withdrawing the "no" gives the player a fresh silence window; after it expires
        // the single yes is unanimous again and the 3 s countdown sleeps everyone.
        Assert.Equal(SleepActionResult.VoteRecorded, gate.StandUp(1));
        Assert.Equal(VoteChoice.None, gate.GetVote(1));
        long now = gate.ElapsedDayTicks;

        gate.AdvanceTo(now + SilenceTicks - 1);
        Assert.False(gate.IsAbstained(1));
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);

        gate.AdvanceTo(now + SilenceTicks);
        Assert.True(gate.IsAbstained(1));
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);
        Assert.Equal(UnanimousTicks, gate.RemainingCountdownTicks);

        gate.AdvanceTo(now + SilenceTicks + UnanimousTicks);
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
    }

    [Fact]
    public void Coop_InactivePlayerVoteIsDropped_AndEmptyYesClosesVote()
    {
        var gate = Online(3, UnlockTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        Assert.Equal(VoteCountdownMode.Slow, gate.CountdownMode); // 2 of 3

        gate.SetPlayer(1, isNpc: false, active: false);
        Assert.Equal(VoteChoice.None, gate.GetVote(1));
        Assert.Equal(1, gate.YesCount);
        Assert.Equal(2, gate.EligibleVoterCount);
        Assert.Equal(2, gate.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);

        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(1));
        Assert.Equal(SleepActionResult.Rejected, gate.StandUp(1));
        Assert.Equal(SleepActionResult.Rejected, gate.Refuse(1));

        gate.SetPlayer(0, isNpc: false, active: false);
        Assert.Equal(0, gate.YesCount);
        Assert.Equal(1, gate.EligibleVoterCount);
        Assert.True(gate.IsActiveVoter(2));
        Assert.Equal(SleepSessionStatus.Day, gate.Status);

        gate.AdvanceTo(UnlockTicks + SilenceTicks + 100);
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.False(gate.IsAsleep(0));
    }

    [Fact]
    public void Coop_HumanJoiningOpenVote_RecalculatesAndGetsFreshSilenceWindow()
    {
        var gate = Online(1, UnlockTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);
        Assert.Equal(UnanimousTicks, gate.RemainingCountdownTicks);

        gate.AdvanceTo(UnlockTicks + UnanimousTicks - 5);
        Assert.Equal(5, gate.RemainingCountdownTicks);

        gate.SetPlayer(1, isNpc: false, active: true);
        Assert.Equal(2, gate.EligibleVoterCount);
        Assert.Equal(2, gate.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode); // 1 of 2

        long joined = gate.ElapsedDayTicks;
        gate.AdvanceTo(joined + SilenceTicks - 1);
        Assert.False(gate.IsAbstained(1));
        Assert.Equal(SleepSessionStatus.Voting, gate.Status);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);

        gate.AdvanceTo(joined + SilenceTicks);
        Assert.True(gate.IsAbstained(1));
        Assert.Equal(1, gate.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);
        Assert.Equal(UnanimousTicks, gate.RemainingCountdownTicks);

        gate.AdvanceTo(joined + SilenceTicks + UnanimousTicks);
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
        Assert.True(gate.IsAsleep(0));
        Assert.True(gate.IsAsleep(1));
    }

    [Fact]
    public void SetPlayer_TogglingNpcAndActiveChangesVotingPool()
    {
        var gate = Create(SleepSessionMode.Online, UnlockTicks);
        gate.SetPlayer(0, isNpc: false);
        gate.SetPlayer(1, isNpc: true);
        Assert.Equal(1, gate.EligibleVoterCount);
        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(1));

        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);

        gate.SetPlayer(1, isNpc: false, active: true); // NPC becomes an active human voter
        Assert.Equal(2, gate.EligibleVoterCount);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);

        gate.SetPlayer(1, isNpc: true, active: true); // and back to NPC: never votes
        Assert.Equal(1, gate.EligibleVoterCount);
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);
        Assert.Equal(UnanimousTicks, gate.RemainingCountdownTicks);
    }

    [Fact]
    public void SetPlayer_AfterSleep_Throws()
    {
        var gate = Solo(UnlockTicks);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));

        Assert.Throws<InvalidOperationException>(() => gate.SetPlayer(1, isNpc: false));
        Assert.Throws<InvalidOperationException>(() => gate.SetPlayer(0, isNpc: false, active: false));
    }

    private static HostDayClock FreeTime(int day = 1, long? elapsed = null)
    {
        long ticks = elapsed ?? UnlockTicks + 1;
        var flow = new RunFlowSnapshot(RunFlowState.StageDay, 1, 1, day, DayPhase.FreeTime,
            0, false, false, null);
        return new HostDayClock(new DayPhaseClock(FeedingTicks, InspectionTicks, FreedomTicks, CleaningTicks),
            new SimTick(ticks), flow, initialElapsedDayTicks: ticks);
    }

    private static SleepEligibilityGate HostGate(HostDayClock clock, SleepSessionMode mode)
    {
        var gate = SleepEligibilityGate.CreateForHost(mode, clock);
        gate.SetPlayer(0, isNpc: false);
        if (mode == SleepSessionMode.Online) gate.SetPlayer(1, isNpc: false);
        return gate;
    }

    private static HostDayClock FirstDay(DayPhaseClock phases)
    {
        var clock = new HostDayClock(phases);
        Assert.True(clock.Apply(RunFlowInput.LayoutAccepted()).Accepted);
        Assert.True(clock.Apply(RunFlowInput.PrologueCompleted()).Accepted);
        return clock;
    }

    [Theory]
    [InlineData(SleepSessionMode.Solo, 60)]
    [InlineData(SleepSessionMode.Online, 60)]
    [InlineData(SleepSessionMode.Solo, 90)]
    [InlineData(SleepSessionMode.Online, 90)]
    [InlineData(SleepSessionMode.Solo, 120)]
    [InlineData(SleepSessionMode.Online, 120)]
    public void HostGate_UsesExactCleaningBoundaryForSleepAndDelivery(SleepSessionMode mode, int cleaningSeconds)
    {
        long cleaning = cleaningSeconds * Hz;
        long unlock = FeedingTicks + InspectionTicks + FreedomTicks + cleaning;
        var playMode = mode == SleepSessionMode.Solo ? PlayMode.Solo : PlayMode.OnlineHost;
        var clock = FirstDay(new DayPhaseClock(FeedingTicks, InspectionTicks, FreedomTicks, cleaning));
        var gate = HostGate(clock, mode);

        clock.Step(playMode, false, unlock - 1);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(DayPhase.Cleaning, clock.Phase);
        Assert.False(clock.CanSleep);
        Assert.False(gate.CanLieDown);
        Assert.Equal(SleepActionResult.TooEarly, gate.LieDown(0));
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        var lastCleaningTick = gate.DayPhaseState;

        clock.Step(playMode, false);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(DayPhase.FreeTime, clock.Phase);
        Assert.True(clock.CanSleep);
        Assert.True(RunFlow.Apply(clock.Flow, RunFlowInput.SleepAccepted()).Accepted);
        bool canLieDown = gate.CanLieDown;
        Assert.Equal(mode == SleepSessionMode.Solo ? SleepActionResult.Slept : SleepActionResult.VoteRecorded,
            gate.LieDown(0));
        Assert.True(canLieDown);
        Assert.Equal(DayPhase.Cleaning, lastCleaningTick.Phase);
        Assert.Equal(1L, lastCleaningTick.TicksUntilNextBoundary);
        Assert.Equal(unlock, gate.SleepUnlockTicks);
        Assert.Equal(clock.DayPhaseState, gate.DayPhaseState);
        if (mode == SleepSessionMode.Online)
        {
            Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
            clock.Step(playMode, false, UnanimousTicks);
            gate.AdvanceTo(clock.ElapsedDayTicks);
        }
        Assert.True(gate.TryConsumeSleepDecision(out var vote));
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);
        if (mode == SleepSessionMode.Online) Assert.Equal(unlock, vote!.Value.OpenedAtTick);
        else Assert.Null(vote);
    }

    [Theory]
    [InlineData(SleepSessionMode.Solo)]
    [InlineData(SleepSessionMode.Online)]
    public void HostGate_BoundMidDayMatchesObserverWhenOnlyIntermediateBoundariesChange(SleepSessionMode mode)
    {
        // Keep the unlock tick unchanged while moving all three earlier boundaries.
        long feeding = FeedingTicks - Hz, inspection = InspectionTicks + 2 * Hz;
        long freedom = FreedomTicks + Hz, cleaning = CleaningTicks - 2 * Hz;
        var clock = FirstDay(new DayPhaseClock(feeding, inspection, freedom, cleaning));
        var playMode = mode == SleepSessionMode.Solo ? PlayMode.Solo : PlayMode.OnlineHost;
        clock.Step(playMode, false, feeding);
        var gate = HostGate(clock, mode);
        var observer = new SleepEligibilityGate(mode, feeding, inspection, freedom, cleaning,
            SilenceTicks, SlowTicks, UnanimousTicks, SleepEligibilityGate.DefaultMinimumYes, feeding);
        observer.SetPlayer(0, isNpc: false);
        if (mode == SleepSessionMode.Online) observer.SetPlayer(1, isNpc: false);

        foreach (long tick in new[] { feeding, feeding + inspection, feeding + inspection + freedom, UnlockTicks })
        {
            if (tick > clock.ElapsedDayTicks) clock.Step(playMode, false, tick - clock.ElapsedDayTicks);
            gate.AdvanceTo(tick);
            observer.AdvanceTo(tick);
            Assert.Equal(clock.Phase, gate.DayPhaseState.Phase);
            Assert.Equal(clock.TicksUntilNextBoundary, gate.DayPhaseState.TicksUntilNextBoundary);
            Assert.Equal(clock.CanSleep, gate.CanLieDown);
            Assert.Equal(observer.ComputeHash(), gate.ComputeHash());
        }
        var standard = mode == SleepSessionMode.Solo ? Solo(UnlockTicks) : Online(2, UnlockTicks);
        Assert.NotEqual(standard.ComputeHash(), gate.ComputeHash());
    }

    [Theory]
    [InlineData(SleepSessionMode.Solo)]
    [InlineData(SleepSessionMode.Online)]
    public void Day179CanSleepButDay180RemainsPlayable(SleepSessionMode mode)
    {
        var clock = FreeTime(RunScoringCalculator.MaxFarmDays - 1);
        var lastNight = HostGate(clock, SleepSessionMode.Solo);
        Assert.Equal(SleepActionResult.Slept, lastNight.LieDown(0));
        Assert.True(lastNight.TryConsumeSleepDecision(out _));
        Assert.True(clock.Apply(RunFlowInput.SaveWritten()).Accepted);
        Assert.Equal(180, clock.Flow.Day);
        clock.Step(PlayMode.OnlineHost, false, UnlockTicks);
        Assert.True(clock.CanSleep); // The phase alone permits sleep.
        var gate = HostGate(clock, mode);
        ulong before = clock.ComputeHash();
        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(0));
        Assert.False(gate.CanLieDown);
        Assert.False(gate.TryConsumeSleepDecision(out _));
        Assert.Equal(before, clock.ComputeHash());
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.False(gate.IsAsleep(0));
        Assert.Equal(SleepActionResult.DayContinues, gate.StandUp(0));
        clock.Step(PlayMode.OnlineHost, false);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(UnlockTicks + 1, gate.ElapsedDayTicks);
    }

    [Theory]
    [InlineData(true, SleepSessionMode.Solo)]
    [InlineData(false, SleepSessionMode.Solo)]
    [InlineData(true, SleepSessionMode.Online)]
    [InlineData(false, SleepSessionMode.Online)]
    public void FlowChangesBeforeDelivery_WakesRosterAndAllowsFreshDecision(bool fork, SleepSessionMode mode)
    {
        var clock = FreeTime();
        var gate = HostGate(clock, mode);
        void Decide()
        {
            gate.LieDown(0);
            if (mode == SleepSessionMode.Online)
            {
                gate.LieDown(1);
                clock.Step(PlayMode.OnlineHost, false, UnanimousTicks);
                gate.AdvanceTo(clock.ElapsedDayTicks);
            }
            Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
        }

        Decide();
        if (fork) Assert.True(clock.Apply(RunFlowInput.ForkZoneGathered()).Accepted);
        else
        {
            Assert.True(clock.Apply(RunFlowInput.FarmBoundaryCrossed()).Accepted);
            Assert.True(clock.Apply(RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Died)).Accepted);
        }

        ulong before = clock.ComputeHash();
        Assert.False(gate.TryConsumeSleepDecision(out var rejected));
        Assert.Equal(before, clock.ComputeHash());
        Assert.Equal(SleepSessionStatus.Day, gate.Status);
        Assert.Null(rejected);
        Assert.False(gate.IsAsleep(0));
        Assert.False(gate.IsAsleep(1));
        Assert.Equal(0, gate.YesCount);
        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(0));
        clock.Step(PlayMode.OnlineHost, false);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.True(clock.Apply(fork ? RunFlowInput.VoteResolved(false) : RunFlowInput.DeathResolved()).Accepted);
        Assert.False(gate.TryConsumeSleepDecision(out _));
        Decide();
        Assert.True(gate.TryConsumeSleepDecision(out _));
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);
    }

    [Fact]
    public void SameDailyVoteOnTwoNights_UsesDistinctRunTicksAndDoesNotReplay()
    {
        var clock = FreeTime();
        var night = new NightSaveTransition(1, isCoop: true);
        long previous = -1;
        for (int day = 1; day <= 2; day++)
        {
            if (day > 1) clock.Step(PlayMode.OnlineHost, false, UnlockTicks + 1);
            var gate = HostGate(clock, SleepSessionMode.Online);
            long opened = clock.TotalTicks;
            Assert.Equal(UnlockTicks + 1, gate.ElapsedDayTicks);
            gate.LieDown(0);
            gate.LieDown(1);
            clock.Step(PlayMode.OnlineHost, false, UnanimousTicks);
            gate.AdvanceTo(clock.ElapsedDayTicks);
            Assert.True(gate.TryConsumeSleepDecision(out var vote));
            Assert.Equal(opened, vote!.Value.OpenedAtTick);
            Assert.True(vote.Value.OpenedAtTick > previous);
            previous = vote.Value.OpenedAtTick;
            Assert.True(night.TrySleep(gate.ElapsedDayTicks, new[] { 80d, 90d }, vote));
            Assert.False(gate.TryConsumeSleepDecision(out _));
            Assert.True(night.CompleteWrite(night.Pending!.Attempt, success: true));
            Assert.True(clock.Apply(RunFlowInput.SaveWritten()).Accepted);
            Assert.False(gate.TryConsumeSleepDecision(out _));
            Assert.Equal(day + 1, clock.Flow.Day);
            Assert.Equal(day + 1, night.Day);
        }
    }

    [Fact]
    public void HostOnlyDelivery_DoesNotChangeTheSharedGateHash()
    {
        var clock = FreeTime();
        var host = HostGate(clock, SleepSessionMode.Solo);
        var observer = Solo(clock.ElapsedDayTicks);
        Assert.Throws<ArgumentOutOfRangeException>(() => host.AdvanceTo(clock.ElapsedDayTicks + 1));
        host.LieDown(0);
        observer.LieDown(0);
        Assert.Equal(observer.ComputeHash(), host.ComputeHash());
        Assert.Throws<InvalidOperationException>(() => observer.TryConsumeSleepDecision(out _));
        Assert.True(host.TryConsumeSleepDecision(out var vote));
        Assert.Null(vote);
        Assert.Equal(observer.ComputeHash(), host.ComputeHash());
    }

    [Fact]
    public void FailedWrite_RetryBelongsToWriterAndDoesNotReplayDecision()
    {
        var clock = FreeTime();
        var gate = HostGate(clock, SleepSessionMode.Online);
        var night = new NightSaveTransition(1, isCoop: true);
        gate.LieDown(0);
        gate.LieDown(1);
        clock.Step(PlayMode.OnlineHost, false, UnanimousTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.True(gate.TryConsumeSleepDecision(out var vote));
        Assert.True(night.TrySleep(clock.ElapsedDayTicks, new[] { 90d, 80d }, vote));
        long failed = night.Pending!.Attempt;
        Assert.True(night.CompleteWrite(failed, success: false));
        Assert.True(clock.Apply(RunFlowInput.SaveFailed()).Accepted);
        Assert.False(gate.TryConsumeSleepDecision(out var duplicate));
        Assert.Null(duplicate);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Null(night.Confirmed);

        // The writer retries the accepted request with the current fatigue and the original vote.
        Assert.True(clock.Apply(RunFlowInput.SleepAccepted()).Accepted);
        Assert.True(night.TrySleep(clock.ElapsedDayTicks, new[] { 95d, 85d }, vote));
        Assert.False(night.CompleteWrite(failed, success: true));
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, success: true));
        Assert.True(clock.Apply(RunFlowInput.SaveWritten()).Accepted);
        Assert.False(gate.TryConsumeSleepDecision(out _));
        Assert.Equal(2, clock.Flow.Day);
        Assert.Equal(new[] { 35d, 25d }, night.Confirmed!.Fatigue);
    }

    [Fact]
    public void DecisionFromAnEarlierDayCannotStartAnotherNight()
    {
        var clock = FreeTime();
        var stale = HostGate(clock, SleepSessionMode.Solo);
        Assert.Equal(SleepActionResult.Slept, stale.LieDown(0));
        Assert.True(clock.Apply(RunFlowInput.SleepAccepted()).Accepted);
        Assert.True(clock.Apply(RunFlowInput.SaveWritten()).Accepted);
        clock.Step(PlayMode.Solo, false, UnlockTicks + 1);
        Assert.Equal(stale.ElapsedDayTicks, clock.ElapsedDayTicks);
        Assert.False(stale.TryConsumeSleepDecision(out _));
        Assert.False(stale.CanLieDown);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Equal(2, clock.Flow.Day);
    }

    [Fact]
    public void ForkDuringCountdown_CancelsVoteBeforeSleepAndReopensOnCurrentRunTick()
    {
        var clock = FreeTime();
        var gate = HostGate(clock, SleepSessionMode.Online);
        gate.LieDown(0);
        gate.LieDown(1);
        Assert.True(clock.Apply(RunFlowInput.ForkZoneGathered()).Accepted);
        clock.Step(PlayMode.OnlineHost, false, UnanimousTicks + 1);
        Assert.Equal(SleepSessionStatus.Day, gate.AdvanceTo(clock.ElapsedDayTicks));
        Assert.Equal(clock.ElapsedDayTicks, gate.ElapsedDayTicks);
        Assert.False(gate.TryConsumeSleepDecision(out _));
        Assert.False(gate.IsAsleep(0));
        Assert.True(clock.Apply(RunFlowInput.VoteResolved(false)).Accepted);
        long reopened = clock.TotalTicks;
        gate.LieDown(0);
        gate.LieDown(1);
        clock.Step(PlayMode.OnlineHost, false, UnanimousTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.True(gate.TryConsumeSleepDecision(out var vote));
        Assert.Equal(reopened, vote!.Value.OpenedAtTick);
    }

    // ---- Idempotent repeats and stable hash ----

    [Theory]
    [InlineData(SleepSessionMode.Solo)]
    [InlineData(SleepSessionMode.Online)]
    public void HostCanTakeDecisionOnlyOnce_EvenAfterNightIsConfirmed(SleepSessionMode mode)
    {
        bool online = mode == SleepSessionMode.Online;
        var clock = FreeTime();
        var gate = HostGate(clock, mode);
        var night = new NightSaveTransition(day: 1, isCoop: online);
        Assert.False(gate.TryConsumeSleepDecision(out _));
        Assert.Equal(online ? SleepActionResult.VoteRecorded : SleepActionResult.Slept, gate.LieDown(0));
        if (online)
        {
            clock.Step(PlayMode.OnlineHost, false, SilenceTicks + UnanimousTicks - 1);
            gate.AdvanceTo(clock.ElapsedDayTicks);
            Assert.False(gate.TryConsumeSleepDecision(out _));
            clock.Step(PlayMode.OnlineHost, false);
            Assert.Equal(SleepSessionStatus.Asleep, gate.AdvanceTo(clock.ElapsedDayTicks));
        }

        bool RequestNight()
        {
            if (!gate.TryConsumeSleepDecision(out var vote)) return false;
            Assert.Equal(online, vote.HasValue);
            if (online) Assert.Equal(1, vote!.Value.AbstainedCount);
            return night.TrySleep(gate.ElapsedDayTicks, online ? new[] { 80d, 90d } : new[] { 80d }, vote);
        }

        ulong accepted = gate.ComputeHash();
        Assert.True(RequestNight());
        ulong consumed = gate.ComputeHash();
        Assert.Equal(accepted, consumed);
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, success: true));
        Assert.True(clock.Apply(RunFlowInput.SaveWritten()).Accepted);
        Assert.Equal(SleepSessionStatus.Asleep, gate.AdvanceTo(long.MaxValue));
        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(0));
        Assert.Equal(SleepActionResult.Rejected, gate.StandUp(0));
        Assert.Equal(SleepActionResult.Rejected, gate.Refuse(0));
        Assert.False(RequestNight());
        Assert.Null(night.Pending);
        Assert.Equal(2, night.Day);
        Assert.Equal(consumed, gate.ComputeHash());
    }

    [Fact]
    public void Coop_ControlChangeOneTickBeforeSleep_DiscardsVoteAndRestartsUnanimity()
    {
        var clock = FreeTime(elapsed: UnlockTicks);
        var gate = HostGate(clock, SleepSessionMode.Online);
        gate.LieDown(0);
        gate.LieDown(1);
        clock.Step(PlayMode.OnlineHost, false, UnanimousTicks - 1);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        gate.SetPlayer(1, isNpc: true);
        Assert.Equal(VoteChoice.None, gate.GetVote(1));
        Assert.Equal(SleepActionResult.Rejected, gate.LieDown(1));
        gate.SetPlayer(1, isNpc: false);
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);
        clock.Step(PlayMode.OnlineHost, false);
        Assert.Equal(SleepSessionStatus.Voting, gate.AdvanceTo(clock.ElapsedDayTicks));
        Assert.False(gate.TryConsumeSleepDecision(out _));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        Assert.Equal(UnanimousTicks, gate.RemainingCountdownTicks);
        clock.Step(PlayMode.OnlineHost, false, UnanimousTicks);
        Assert.Equal(SleepSessionStatus.Asleep, gate.AdvanceTo(clock.ElapsedDayTicks));
        Assert.True(gate.TryConsumeSleepDecision(out _));
    }

    [Fact]
    public void Idempotent_RepeatedAdvanceToSameTick_KeepsResultAndHash()
    {
        var gate = Online(4, UnlockTicks);
        gate.LieDown(0);
        gate.LieDown(1);
        gate.LieDown(2);
        gate.AdvanceTo(UnlockTicks + 100);
        Assert.Equal(SlowTicks - 100, gate.RemainingCountdownTicks);

        ulong hash = gate.ComputeHash();
        for (int i = 0; i < 3; i++)
        {
            Assert.Equal(SleepSessionStatus.Voting, gate.AdvanceTo(UnlockTicks + 100));
            Assert.Equal(SlowTicks - 100, gate.RemainingCountdownTicks);
            Assert.Equal(hash, gate.ComputeHash());
        }

        // Stale/earlier tick input is also idempotent and keeps state and hash unchanged.
        Assert.Equal(SleepSessionStatus.Voting, gate.AdvanceTo(UnlockTicks + 50));
        Assert.Equal(UnlockTicks + 100, gate.ElapsedDayTicks);
        Assert.Equal(SlowTicks - 100, gate.RemainingCountdownTicks);
        Assert.Equal(hash, gate.ComputeHash());

        gate.AdvanceTo(UnlockTicks + 101);
        Assert.Equal(SlowTicks - 101, gate.RemainingCountdownTicks);
        Assert.NotEqual(hash, gate.ComputeHash());
    }

    [Fact]
    public void Idempotent_RepeatedCommandsAtSameTick_DoNotChangeStateOrHash()
    {
        var gate = Online(4, UnlockTicks);

        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        ulong hash = gate.ComputeHash();
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(hash, gate.ComputeHash());
        Assert.Equal(0, gate.RemainingCountdownTicks);

        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(2));
        Assert.Equal(VoteCountdownMode.Slow, gate.CountdownMode);
        Assert.Equal(SlowTicks, gate.RemainingCountdownTicks);
        hash = gate.ComputeHash();
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(2));
        Assert.Equal(hash, gate.ComputeHash());
        Assert.Equal(SlowTicks, gate.RemainingCountdownTicks);

        Assert.Equal(SleepActionResult.VoteRecorded, gate.Refuse(3));
        hash = gate.ComputeHash();
        Assert.Equal(SleepActionResult.VoteRecorded, gate.Refuse(3));
        Assert.Equal(hash, gate.ComputeHash());

        Assert.Equal(SleepActionResult.VoteRecorded, gate.StandUp(0));
        hash = gate.ComputeHash();
        Assert.Equal(SleepActionResult.VoteRecorded, gate.StandUp(0)); // already withdrawn
        Assert.Equal(hash, gate.ComputeHash());

        gate.SetPlayer(0, isNpc: false, active: true);
        gate.SetPlayer(1, isNpc: false, active: true);
        gate.SetPlayer(3, isNpc: false, active: true);
        Assert.Equal(hash, gate.ComputeHash());
    }

    [Fact]
    public void SameInputsInDifferentTickGranularity_AndRepeats_ProduceSameResultAndHash()
    {
        SleepEligibilityGate Build()
        {
            var g = Online(4, 0);
            g.AdvanceTo(UnlockTicks);
            Assert.Equal(SleepActionResult.VoteRecorded, g.LieDown(0));
            Assert.Equal(SleepActionResult.VoteRecorded, g.LieDown(1));
            Assert.Equal(SleepActionResult.VoteRecorded, g.LieDown(2));
            Assert.Equal(SleepActionResult.VoteRecorded, g.Refuse(3));
            return g;
        }

        var jump = Build();
        var step = Build();
        long target = UnlockTicks + 250;
        jump.AdvanceTo(target);
        for (long tick = UnlockTicks + 1; tick <= target; tick++) step.AdvanceTo(tick);

        Assert.Equal(jump.Status, step.Status);
        Assert.Equal(jump.RemainingCountdownTicks, step.RemainingCountdownTicks);
        Assert.Equal(jump.ComputeHash(), step.ComputeHash());

        ulong hash = jump.ComputeHash();
        for (int i = 0; i < 5; i++) Assert.Equal(jump.Status, jump.AdvanceTo(target));
        Assert.Equal(hash, jump.ComputeHash());

        var again = Build();
        again.AdvanceTo(target);
        Assert.Equal(hash, again.ComputeHash());

        // Reaching the unlock tick from zero one tick at a time matches starting at that tick.
        var fromZero = Online(4, 0);
        for (long tick = 1; tick <= UnlockTicks; tick++) fromZero.AdvanceTo(tick);
        var direct = Online(4, UnlockTicks);
        Assert.Equal(direct.ComputeHash(), fromZero.ComputeHash());
    }

    [Fact]
    public void ComputeHash_DiffersWhenVoteRosterOrTickDiffers()
    {
        var yes = Online(2, UnlockTicks);
        yes.LieDown(0);
        yes.LieDown(1);

        var no = Online(2, UnlockTicks);
        no.LieDown(0);
        no.Refuse(1);

        var day = Online(2, UnlockTicks);

        Assert.NotEqual(yes.ComputeHash(), no.ComputeHash());
        Assert.NotEqual(yes.ComputeHash(), day.ComputeHash());
        Assert.NotEqual(no.ComputeHash(), day.ComputeHash());
        Assert.Equal(day.ComputeHash(), day.ComputeHash());

        var otherTick = Online(2, UnlockTicks + 1);
        Assert.NotEqual(day.ComputeHash(), otherTick.ComputeHash());

        var otherRoster = Create(SleepSessionMode.Online, UnlockTicks);
        otherRoster.SetPlayer(0, isNpc: false);
        otherRoster.SetPlayer(1, isNpc: true);
        Assert.NotEqual(day.ComputeHash(), otherRoster.ComputeHash());

        var solo = Solo(UnlockTicks);
        Assert.NotEqual(day.ComputeHash(), solo.ComputeHash());
    }

    // ---- Consistency with SleepSession (thin copy of R26 rules with minimum_yes) ----

    [Fact]
    public void Gate_MatchesSleepSession_ForCoopScenarios()
    {
        var scenarios = new[]
        {
            (humans: 2, minimumYes: 1, yes: new[] { 0 }, no: Array.Empty<int>()),
            (humans: 2, minimumYes: 1, yes: new[] { 0 }, no: new[] { 1 }),
            (humans: 4, minimumYes: 1, yes: new[] { 0, 1, 2 }, no: new[] { 3 }),
            (humans: 2, minimumYes: 2, yes: new[] { 0 }, no: Array.Empty<int>()),
            (humans: 3, minimumYes: 2, yes: new[] { 0, 1 }, no: Array.Empty<int>()),
        };

        foreach (var scenario in scenarios)
        {
            var session = new SleepSession(
                SleepSessionMode.Online, FeedingTicks, InspectionTicks, FreedomTicks, CleaningTicks,
                SilenceTicks, SlowTicks, UnanimousTicks, scenario.minimumYes, SleepSession.DefaultSleepRecovery, UnlockTicks);
            var gate = Create(SleepSessionMode.Online, UnlockTicks, scenario.minimumYes);
            for (int slot = 0; slot < scenario.humans; slot++)
            {
                session.AddPig(slot, isNpc: false, fatigue: 50.0);
                gate.SetPlayer(slot, isNpc: false, active: true);
            }

            foreach (int slot in scenario.yes) Assert.Equal(session.LieDown(slot), gate.LieDown(slot));
            foreach (int slot in scenario.no) Assert.Equal(session.Refuse(slot), gate.Refuse(slot));
            Assert.Equal(session.Status, gate.Status);

            long limit = SilenceTicks + SlowTicks + UnanimousTicks + 50;
            for (long i = 1; i <= limit; i++)
            {
                session.Step();
                gate.AdvanceTo(UnlockTicks + i);

                Assert.Equal(session.Status, gate.Status);
                Assert.Equal(session.CountdownMode, gate.CountdownMode);
                Assert.Equal(session.RemainingCountdownTicks, gate.RemainingCountdownTicks);
                Assert.Equal(session.YesCount, gate.YesCount);
                Assert.Equal(session.VotingPoolCount, gate.VotingPoolCount);
                for (int slot = 0; slot < scenario.humans; slot++)
                {
                    Assert.Equal(session.IsAbstained(slot), gate.IsAbstained(slot));
                    Assert.Equal(session.IsAsleep(slot), gate.IsAsleep(slot));
                }
            }
        }
    }

    [Fact]
    public void Gate_MatchesSleepSession_ForSolo()
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Solo, UnlockTicks);
        session.AddPig(0, isNpc: false, fatigue: 50.0);
        var gate = Solo(UnlockTicks);

        Assert.Equal(session.LieDown(0), gate.LieDown(0));
        Assert.Equal(session.Status, gate.Status);
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
        Assert.Equal(session.IsAsleep(0), gate.IsAsleep(0));
    }

    [Fact]
    public void AdvanceTo_ProcessesEventExactlyAtLongMaxValue()
    {
        const long silenceTicks = 10;
        const long startTick = long.MaxValue - silenceTicks;
        var gate = new SleepEligibilityGate(
            SleepSessionMode.Online,
            FeedingTicks,
            InspectionTicks,
            FreedomTicks,
            CleaningTicks,
            silenceTicks,
            SlowTicks,
            UnanimousTicks,
            minimumYes: 1,
            elapsedDayTicks: startTick);
        gate.SetPlayer(0, isNpc: false, active: true);
        gate.SetPlayer(1, isNpc: false, active: true);

        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(VoteCountdownMode.None, gate.CountdownMode);

        SleepSessionStatus status = gate.AdvanceTo(long.MaxValue);

        Assert.Equal(SleepSessionStatus.Voting, status);
        Assert.Equal(long.MaxValue, gate.ElapsedDayTicks);
        Assert.True(gate.IsAbstained(1));
        Assert.Equal(VoteCountdownMode.Unanimous, gate.CountdownMode);
    }

    [Theory]
    [InlineData(0, SleepSessionStatus.Asleep)]
    [InlineData(1, SleepSessionStatus.Voting)]
    public void CountdownAtOrBeyondLastTick_DoesNotWrapOrAcceptEarly(int shortfall, SleepSessionStatus expected)
    {
        var clock = FreeTime(elapsed: long.MaxValue - UnanimousTicks + shortfall);
        var gate = HostGate(clock, SleepSessionMode.Online);
        gate.LieDown(0);
        gate.LieDown(1);
        clock.Step(PlayMode.OnlineHost, false, UnanimousTicks - shortfall);
        Assert.Equal(SleepSessionStatus.Voting, gate.AdvanceTo(long.MaxValue - 1));
        Assert.Equal(expected, gate.AdvanceTo(long.MaxValue));
        Assert.Equal(shortfall, gate.RemainingCountdownTicks);
        Assert.Equal(expected == SleepSessionStatus.Asleep, gate.TryConsumeSleepDecision(out _));
        Assert.Equal(expected, gate.AdvanceTo(long.MaxValue));
        Assert.False(gate.TryConsumeSleepDecision(out _));
    }

    [Fact]
    public void ComputeCountdownMode_MatchesExpectedBoundaries()
    {
        Assert.Equal(VoteCountdownMode.None, SleepEligibilityGate.ComputeCountdownMode(votingPool: 0, yesCount: 0, minimumYes: 1));
        Assert.Equal(VoteCountdownMode.None, SleepEligibilityGate.ComputeCountdownMode(votingPool: 2, yesCount: 1, minimumYes: 2));
        Assert.Equal(VoteCountdownMode.None, SleepEligibilityGate.ComputeCountdownMode(votingPool: 2, yesCount: 1, minimumYes: 1));
        Assert.Equal(VoteCountdownMode.Slow, SleepEligibilityGate.ComputeCountdownMode(votingPool: 3, yesCount: 2, minimumYes: 1));
        Assert.Equal(VoteCountdownMode.Unanimous, SleepEligibilityGate.ComputeCountdownMode(votingPool: 2, yesCount: 2, minimumYes: 1));
    }
}
