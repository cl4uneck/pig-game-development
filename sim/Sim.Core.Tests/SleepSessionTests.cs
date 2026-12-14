using System;
using System.IO;
using System.Text.Json;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Sleep session (killtest-spec R14, R15, R17, R26, R27, section 10; ZR-11) and
/// boundary cases S-01..S-06, F-07, N-01 from testing/m3-sleep-boundary-cases.md.
/// </summary>
public class SleepSessionTests
{
    private const int Hz = SimTick.Hz;
    private const long UnlockTicks = 510L * Hz;
    private const long SilenceTicks = 30L * Hz;
    private const long SlowTicks = 10L * Hz;
    private const long UnanimousTicks = 3L * Hz;

    private static SleepSession Solo(long elapsedSeconds, double fatigue = 50.0)
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Solo, elapsedSeconds * Hz);
        session.AddPig(0, isNpc: false, fatigue);
        return session;
    }

    private static SleepSession Online(long elapsedSeconds, int humans, double fatigue = 50.0)
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Online, elapsedSeconds * Hz);
        for (int slot = 0; slot < humans; slot++) session.AddPig(slot, isNpc: false, fatigue);
        return session;
    }

    private static void StepTicks(SleepSession session, long ticks, bool paused = false)
    {
        for (long i = 0; i < ticks; i++) session.Step(paused);
    }

    /// <summary>Steps until the session falls asleep; returns ticks taken or -1 after the limit.</summary>
    private static long TicksUntilAsleep(SleepSession session, long limit)
    {
        for (long i = 1; i <= limit; i++)
        {
            if (session.Step() == SleepSessionStatus.Asleep) return i;
        }
        return -1;
    }

    // ---- Defaults and tunables ----

    [Fact]
    public void Defaults_MatchDayCycleTunablesConvertedToTicks()
    {
        string dir = Path.Combine(RepoPaths.Content, "tunables", "day_cycle");
        double Read(string file)
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(dir, file)));
            return doc.RootElement.GetProperty("value").GetDouble();
        }

        Assert.Equal(SleepSession.DefaultFeedingTicks, (long)(Read("phases_seconds_feeding.json") * Hz));
        Assert.Equal(SleepSession.DefaultInspectionTicks, (long)(Read("phases_seconds_inspection.json") * Hz));
        Assert.Equal(SleepSession.DefaultFreedomTicks, (long)(Read("phases_seconds_freedom.json") * Hz));
        Assert.Equal(SleepSession.DefaultCleaningTicks, (long)(Read("phases_seconds_cleaning.json") * Hz));
        Assert.Equal(SleepSession.DefaultSilenceTicks, (long)(Read("vote_silence_seconds.json") * Hz));
        Assert.Equal(SleepSession.DefaultSlowCountdownTicks, (long)(Read("vote_slow_seconds.json") * Hz));
        Assert.Equal(SleepSession.DefaultUnanimousCountdownTicks, (long)(Read("vote_unanimous_seconds.json") * Hz));
        Assert.Equal(SleepSession.DefaultMinimumYes, (int)Read("vote_minimum_yes.json"));
        Assert.Equal(SleepSession.DefaultSleepRecovery, Read("sleep_recovery.json"));

        Assert.Equal(new[] { 90L * Hz, 90L * Hz, 240L * Hz, 90L * Hz },
            new[] { SleepSession.DefaultFeedingTicks, SleepSession.DefaultInspectionTicks, SleepSession.DefaultFreedomTicks, SleepSession.DefaultCleaningTicks });
        Assert.Equal(30L * Hz, SleepSession.DefaultSilenceTicks);
        Assert.Equal(10L * Hz, SleepSession.DefaultSlowCountdownTicks);
        Assert.Equal(3L * Hz, SleepSession.DefaultUnanimousCountdownTicks);
        Assert.Equal(1, SleepSession.DefaultMinimumYes);
        Assert.Equal(60.0, SleepSession.DefaultSleepRecovery);

        var session = SleepSession.CreateDefault(SleepSessionMode.Solo);
        Assert.Equal(UnlockTicks, session.SleepUnlockTicks);
        Assert.Equal((long)(PigFatigueModel.SleepUnlockSeconds * Hz), session.SleepUnlockTicks);
    }

    [Fact]
    public void Constructor_UsesInjectedNumbers()
    {
        var session = new SleepSession(SleepSessionMode.Online,
            feedingTicks: 10, inspectionTicks: 20, freedomTicks: 30, cleaningTicks: 40,
            silenceTicks: 5, slowCountdownTicks: 4, unanimousCountdownTicks: 2,
            minimumYes: 2, sleepRecovery: 25.0);
        Assert.Equal(100, session.SleepUnlockTicks);
        session.AddPig(0, false, 80.0);
        session.AddPig(1, false, 10.0);
        StepTicks(session, 99);
        Assert.Equal(SleepActionResult.TooEarly, session.LieDown(0));
        session.Step();
        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(0));

        // minimum_yes = 2: unanimity of one (other silent) does not pass.
        StepTicks(session, 50);
        Assert.True(session.IsAbstained(1));
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        Assert.Equal(SleepSessionStatus.Voting, session.Status);

        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(1));
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(2, session.RemainingCountdownTicks);
        Assert.Equal(2, TicksUntilAsleep(session, 10));
        Assert.Equal(55.0, session.GetFatigue(0));
        Assert.Equal(0.0, session.GetFatigue(1));
    }

    [Fact]
    public void Constructor_RejectsInvalidNumbers()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => new SleepSession(SleepSessionMode.Solo, 0, 1, 1, 1, 1, 1, 1, 1, 60));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SleepSession(SleepSessionMode.Solo, 1, 1, 1, 1, 0, 1, 1, 1, 60));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SleepSession(SleepSessionMode.Solo, 1, 1, 1, 1, 1, 0, 1, 1, 60));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SleepSession(SleepSessionMode.Solo, 1, 1, 1, 1, 1, 1, 0, 1, 60));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SleepSession(SleepSessionMode.Solo, 1, 1, 1, 1, 1, 1, 1, 0, 60));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SleepSession(SleepSessionMode.Solo, 1, 1, 1, 1, 1, 1, 1, 1, -1));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SleepSession(SleepSessionMode.Solo, 1, 1, 1, 1, 1, 1, 1, 1, double.NaN));
        Assert.Throws<ArgumentOutOfRangeException>(() => SleepSession.CreateDefault(SleepSessionMode.Solo, -1));
    }

    // ---- S-01..S-03: solo 510 s boundary ----

    [Fact]
    public void S01_Solo_At509Seconds_LieDownRejected()
    {
        var session = Solo(509);
        Assert.Equal(SleepActionResult.TooEarly, session.LieDown(0));
        Assert.Equal(SleepSessionStatus.Day, session.Status);
        Assert.False(session.IsAsleep(0));
        Assert.Equal(50.0, session.GetFatigue(0));
        Assert.Equal(509L * Hz, session.ElapsedDayTicks);
    }

    [Fact]
    public void S01_Solo_OneTickBefore510_Rejected()
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Solo, UnlockTicks - 1);
        session.AddPig(0, false, 50.0);
        Assert.Equal(SleepActionResult.TooEarly, session.LieDown(0));
        session.Step();
        Assert.Equal(UnlockTicks, session.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, session.LieDown(0));
    }

    [Theory]
    [InlineData(510)]
    [InlineData(511)]
    public void S02_S03_Solo_AtOrAfter510Seconds_SleepsImmediately(long seconds)
    {
        var session = Solo(seconds, fatigue: 75.0);
        Assert.Equal(SleepActionResult.Slept, session.LieDown(0));
        Assert.Equal(SleepSessionStatus.Asleep, session.Status);
        Assert.True(session.IsAsleep(0));
        Assert.Equal(15.0, session.GetFatigue(0));
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
    }

    // ---- S-04..S-06: coop ----

    [Fact]
    public void S04_Coop_At509Seconds_LieDownRejected()
    {
        var session = Online(509, humans: 2);
        Assert.Equal(SleepActionResult.TooEarly, session.LieDown(0));
        Assert.Equal(SleepSessionStatus.Day, session.Status);
        Assert.Equal(VoteChoice.None, session.GetVote(0));
    }

    [Fact]
    public void S05_Coop_At510Seconds_YesAgainstNo_DoesNotPass()
    {
        var session = Online(510, humans: 2);
        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, session.Refuse(1));
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);

        Assert.Equal(-1, TicksUntilAsleep(session, SilenceTicks * 3));
        Assert.Equal(SleepSessionStatus.Voting, session.Status);
        Assert.False(session.IsAbstained(1));
        Assert.Equal(510L * Hz + SilenceTicks * 3, session.ElapsedDayTicks);
    }

    [Fact]
    public void S06_Coop_SecondSilent_UnanimityOfOneSleepsAfter30Plus3Seconds()
    {
        var session = Online(511, humans: 2, fatigue: 30.0);
        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(0));

        StepTicks(session, SilenceTicks - 1);
        Assert.False(session.IsAbstained(1));
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);

        session.Step();
        Assert.True(session.IsAbstained(1));
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, session.RemainingCountdownTicks);

        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, UnanimousTicks + 5));
        Assert.True(session.IsAsleep(0));
        Assert.True(session.IsAsleep(1)); // abstainer is not excluded
        Assert.Equal(0.0, session.GetFatigue(0));
        Assert.Equal(0.0, session.GetFatigue(1));
    }

    // ---- 1, 2 and 4 players ----

    [Fact]
    public void OnlineOnePlayer_OwnVoteIsUnanimity_ThreeSeconds()
    {
        var session = Online(600, humans: 1);
        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(0));
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));
    }

    [Fact]
    public void OnlineOnePlayer_StandUpCancelsCountdown()
    {
        var session = Online(600, humans: 1);
        session.LieDown(0);
        StepTicks(session, UnanimousTicks - 1);
        Assert.Equal(SleepActionResult.VoteRecorded, session.StandUp(0));
        Assert.Equal(SleepSessionStatus.Day, session.Status);
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        Assert.Equal(-1, TicksUntilAsleep(session, SilenceTicks * 2));
    }

    [Fact]
    public void TwoPlayers_BothYes_Unanimous()
    {
        var session = Online(510, humans: 2);
        session.LieDown(0);
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        session.LieDown(1);
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));
    }

    [Fact]
    public void TwoPlayers_NoReturnsSilentPlayerToPool_AndResetsCountdown()
    {
        var session = Online(510, humans: 2);
        session.LieDown(0);
        StepTicks(session, SilenceTicks);
        Assert.True(session.IsAbstained(1));
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);

        session.Step();
        Assert.Equal(SleepActionResult.VoteRecorded, session.Refuse(1));
        Assert.False(session.IsAbstained(1));
        Assert.Equal(2, session.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        Assert.Equal(-1, TicksUntilAsleep(session, SilenceTicks * 2));
    }

    [Fact]
    public void TwoPlayers_AllAgainstOrWithdrawn_ReturnsToDay()
    {
        var session = Online(510, humans: 2);
        session.LieDown(0);
        session.LieDown(1);
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        session.StandUp(0);
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        Assert.Equal(SleepSessionStatus.Voting, session.Status);
        session.Refuse(1);
        Assert.Equal(SleepSessionStatus.Day, session.Status);
        Assert.Equal(VoteChoice.None, session.GetVote(1));
        Assert.Equal(-1, TicksUntilAsleep(session, SilenceTicks * 2));
    }

    [Fact]
    public void WithdrawnVote_ResetsRunningCountdown()
    {
        var session = Online(510, humans: 4);
        session.LieDown(0);
        session.LieDown(1);
        session.LieDown(2);
        Assert.Equal(VoteCountdownMode.Slow, session.CountdownMode);
        StepTicks(session, SlowTicks - 10);
        Assert.Equal(10, session.RemainingCountdownTicks);

        session.StandUp(2); // 2 of 4: not a majority
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        session.LieDown(2);
        Assert.Equal(VoteCountdownMode.Slow, session.CountdownMode);
        Assert.Equal(SlowTicks, session.RemainingCountdownTicks);
        Assert.Equal(SlowTicks, TicksUntilAsleep(session, 1000));
    }

    [Fact]
    public void FourPlayers_TwoOfFour_IsTie_DoesNotPass()
    {
        var session = Online(510, humans: 4);
        session.LieDown(0);
        session.LieDown(1);
        session.Refuse(2);
        session.Refuse(3);
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        Assert.Equal(-1, TicksUntilAsleep(session, SilenceTicks * 3));
    }

    [Fact]
    public void FourPlayers_TwoYesTwoAgainstAfterSilence_StillTie()
    {
        var session = Online(510, humans: 4);
        session.LieDown(0);
        session.LieDown(1);
        StepTicks(session, SilenceTicks - 1);
        session.Refuse(2);
        session.Refuse(3);
        Assert.Equal(-1, TicksUntilAsleep(session, SilenceTicks * 3));
        Assert.Equal(4, session.VotingPoolCount);
    }

    [Fact]
    public void FourPlayers_ThreeYes_SlowCountdownTenSeconds()
    {
        var session = Online(510, humans: 4);
        session.LieDown(0);
        session.LieDown(1);
        session.LieDown(2);
        session.Refuse(3);
        Assert.Equal(VoteCountdownMode.Slow, session.CountdownMode);
        Assert.Equal(SlowTicks, TicksUntilAsleep(session, 1000));
    }

    [Fact]
    public void FourPlayers_TwoYesTwoSilent_UnanimousAfterSilence()
    {
        var session = Online(510, humans: 4);
        session.LieDown(0);
        session.LieDown(1);
        StepTicks(session, SilenceTicks - 1);
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        session.Step();
        Assert.Equal(2, session.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));
        for (int slot = 0; slot < 4; slot++) Assert.True(session.IsAsleep(slot));
    }

    [Fact]
    public void FourPlayers_AllYes_Unanimous()
    {
        var session = Online(510, humans: 4);
        for (int slot = 0; slot < 4; slot++) session.LieDown(slot);
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));
    }

    // ---- NPC, join mid-countdown, recovery ----

    [Fact]
    public void Npc_IsNotAVoter_ButSleepsAndRecovers()
    {
        var session = Online(510, humans: 1, fatigue: 70.0);
        session.AddPig(5, isNpc: true, fatigue: 90.0);
        Assert.False(session.IsEligibleVoter(5));
        Assert.Equal(SleepActionResult.Rejected, session.LieDown(5));
        Assert.Equal(SleepActionResult.Rejected, session.Refuse(5));

        session.LieDown(0);
        Assert.Equal(1, session.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));
        Assert.True(session.IsAsleep(5));
        Assert.Equal(30.0, session.GetFatigue(5), 9);
        Assert.Equal(10.0, session.GetFatigue(0), 9);
    }

    [Fact]
    public void Npc_Solo_DoesNotBlockImmediateSleep()
    {
        var session = Solo(510);
        session.AddPig(1, isNpc: true, fatigue: 20.0);
        Assert.Equal(SleepActionResult.Slept, session.LieDown(0));
        Assert.True(session.IsAsleep(1));
        Assert.Equal(0.0, session.GetFatigue(1));
    }

    [Fact]
    public void JoinMidCountdown_RecalculatesPoolAndResetsCountdown()
    {
        var session = Online(510, humans: 2);
        session.LieDown(0);
        session.LieDown(1);
        StepTicks(session, UnanimousTicks - 1);
        Assert.Equal(1, session.RemainingCountdownTicks);

        session.AddPig(2, isNpc: false, fatigue: 50.0); // 2 of 3 yes: majority
        Assert.True(session.IsEligibleVoter(2));
        Assert.Equal(3, session.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Slow, session.CountdownMode);
        Assert.Equal(SlowTicks, session.RemainingCountdownTicks);

        session.AddPig(3, isNpc: false, fatigue: 50.0); // 2 of 4: tie
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);

        // Late joiners stay silent for their own window, then the pool shrinks back to unanimity.
        StepTicks(session, SilenceTicks - 1);
        Assert.False(session.IsAbstained(3));
        session.Step();
        Assert.True(session.IsAbstained(2));
        Assert.True(session.IsAbstained(3));
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));
        Assert.True(session.IsAsleep(3));
    }

    [Fact]
    public void AddPig_AfterSessionAsleep_IsRejected()
    {
        var session = Online(510, humans: 1);
        session.LieDown(0);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));
        Assert.Equal(SleepSessionStatus.Asleep, session.Status);

        Assert.Throws<InvalidOperationException>(() => session.AddPig(1, isNpc: false, fatigue: 90.0));
        Assert.False(session.IsEligibleVoter(1));
        Assert.False(session.IsAsleep(1));
    }

    [Fact]
    public void LeaveMidCountdown_RecalculatesPool()
    {
        var session = Online(510, humans: 3);
        session.LieDown(0);
        session.Refuse(1);
        session.LieDown(2);
        Assert.Equal(VoteCountdownMode.Slow, session.CountdownMode);
        Assert.True(session.RemovePig(1));
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));
        Assert.False(session.IsAsleep(1));
    }

    [Fact]
    public void Recovery_N01_F07_SubtractsSixtyAndClampsAtZero()
    {
        var session = Online(510, humans: 0);
        session.AddPig(0, false, 100.0);
        session.AddPig(1, false, 60.0);
        session.AddPig(2, false, 59.0);
        session.AddPig(3, false, 0.0);
        for (int slot = 0; slot < 4; slot++) session.LieDown(slot);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));

        Assert.Equal(PigFatigueModel.ApplySleepRecovery(100.0), session.GetFatigue(0));
        Assert.Equal(40.0, session.GetFatigue(0));
        Assert.Equal(0.0, session.GetFatigue(1));
        Assert.Equal(0.0, session.GetFatigue(2));
        Assert.Equal(0.0, session.GetFatigue(3));
    }

    [Fact]
    public void Fatigue_RejectsOutOfRange()
    {
        var session = Solo(510);
        Assert.Throws<ArgumentOutOfRangeException>(() => session.AddPig(1, false, -0.1));
        Assert.Throws<ArgumentOutOfRangeException>(() => session.AddPig(1, false, 100.1));
        Assert.Throws<ArgumentOutOfRangeException>(() => session.SetFatigue(0, double.NaN));
        session.SetFatigue(0, 61.0);
        session.LieDown(0);
        Assert.Equal(1.0, session.GetFatigue(0), 9);
    }

    // ---- R17: no forced end of day; R27: pause ----

    [Fact]
    public void Solo_RefusalDoesNotChangeTimeNorEndTheDay()
    {
        var session = Solo(510);
        long before = session.ElapsedDayTicks;
        Assert.Equal(SleepActionResult.DayContinues, session.Refuse(0));
        Assert.Equal(before, session.ElapsedDayTicks);
        Assert.Equal(SleepSessionStatus.Day, session.Status);

        StepTicks(session, 90L * 60 * Hz); // 90 minutes later: still day, no forced sleep
        Assert.Equal(SleepSessionStatus.Day, session.Status);
        Assert.Equal(before + 90L * 60 * Hz, session.ElapsedDayTicks);
        Assert.Equal(50.0, session.GetFatigue(0));
        Assert.Equal(SleepActionResult.Slept, session.LieDown(0));
    }

    [Fact]
    public void Coop_AgainstDoesNotChangeTimeNorEndTheDay()
    {
        var session = Online(510, humans: 2);
        Assert.Equal(SleepActionResult.DayContinues, session.Refuse(0)); // nothing to vote against yet
        Assert.Equal(510L * Hz, session.ElapsedDayTicks);
        session.LieDown(0);
        Assert.Equal(SleepActionResult.VoteRecorded, session.Refuse(1));
        Assert.Equal(510L * Hz, session.ElapsedDayTicks);

        StepTicks(session, 90L * 60 * Hz);
        Assert.Equal(SleepSessionStatus.Voting, session.Status);
        Assert.Equal(510L * Hz + 90L * 60 * Hz, session.ElapsedDayTicks);
        Assert.False(session.IsAsleep(0));
    }

    [Fact]
    public void Solo_PauseStopsDayClock()
    {
        var session = Solo(500);
        StepTicks(session, 20L * Hz, paused: true);
        Assert.Equal(500L * Hz, session.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.TooEarly, session.LieDown(0));
        StepTicks(session, 10L * Hz);
        Assert.Equal(SleepActionResult.Slept, session.LieDown(0));
    }

    [Fact]
    public void Online_PauseOverlayDoesNotStopClockOrVoteTimers()
    {
        var session = Online(510, humans: 2);
        session.LieDown(0);
        StepTicks(session, SilenceTicks, paused: true);
        Assert.True(session.IsAbstained(1));
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, TicksUntilAsleep(session, 1000));
        Assert.Equal(510L * Hz + SilenceTicks + UnanimousTicks, session.ElapsedDayTicks);
    }

    [Fact]
    public void Asleep_RejectsFurtherActionsAndStopsClock()
    {
        var session = Solo(510);
        session.LieDown(0);
        long at = session.ElapsedDayTicks;
        Assert.Equal(SleepActionResult.Rejected, session.LieDown(0));
        Assert.Equal(SleepActionResult.Rejected, session.Refuse(0));
        Assert.Equal(SleepActionResult.Rejected, session.StandUp(0));
        StepTicks(session, 100);
        Assert.Equal(at, session.ElapsedDayTicks);
        Assert.Equal(SleepSessionStatus.Asleep, session.Status);
    }

    // ---- Thin R26 copy matches CoopVoteSession ----

    [Theory]
    [InlineData(1, 1, 0)]
    [InlineData(2, 1, 0)]
    [InlineData(2, 2, 0)]
    [InlineData(2, 1, 1)]
    [InlineData(3, 2, 0)]
    [InlineData(3, 2, 1)]
    [InlineData(4, 2, 0)]
    [InlineData(4, 2, 2)]
    [InlineData(4, 3, 0)]
    [InlineData(4, 3, 1)]
    [InlineData(4, 1, 0)]
    public void R26Copy_PassTickMatchesCoopVoteSession(int humans, int yes, int no)
    {
        const long limit = 3000;

        var reference = new CoopVoteSession(initialTick: 0);
        for (int slot = 0; slot < humans; slot++) reference.SetParticipant(slot, isNpc: false);
        reference.TryStartVote(new VoteProposal(VoteCategory.StageTransition, "sleep"));
        for (int slot = 0; slot < yes; slot++) reference.CastVote(slot, VoteChoice.Yes);
        for (int slot = yes; slot < yes + no; slot++) reference.CastVote(slot, VoteChoice.No);
        long referencePass = -1;
        for (long t = 1; t <= limit; t++)
        {
            if (reference.Step(t).Status == VoteStatus.Passed) { referencePass = t; break; }
        }

        var session = Online(510, humans);
        for (int slot = 0; slot < yes; slot++) session.LieDown(slot);
        for (int slot = yes; slot < yes + no; slot++) session.Refuse(slot);
        long sessionPass = TicksUntilAsleep(session, limit);

        Assert.Equal(CoopVoteSession.SilenceTimeoutTicks, SleepSession.DefaultSilenceTicks);
        Assert.Equal(CoopVoteSession.SlowCountdownTicks, SleepSession.DefaultSlowCountdownTicks);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, SleepSession.DefaultUnanimousCountdownTicks);
        Assert.Equal(referencePass, sessionPass);
    }
}
