using System;
using System.IO;
using System.Text.Json;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Boundary cases S-01..S-06, F-01..F-07, N-01..N-03 from testing/m3-sleep-boundary-cases.md,
/// driven through DayPhaseDriver, SleepSession, PigFatigueModel and NightSaveTransition.
/// Numbers come from content/tunables/day_cycle, not from literals. N-04 (Unity / Game Test API) is out of scope.
/// </summary>
public class SleepBoundaryCasesTests
{
    private const int Hz = SimTick.Hz;

    private static readonly string TunablesDir = Path.Combine(RepoPaths.Content, "tunables", "day_cycle");

    private static double Tunable(string file)
    {
        using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(TunablesDir, file + ".json")));
        return doc.RootElement.GetProperty("value").GetDouble();
    }

    private static long PhaseTicks(string phase) => (long)(Tunable("phases_seconds_" + phase) * Hz);

    private static long UnlockTicks =>
        PhaseTicks("feeding") + PhaseTicks("inspection") + PhaseTicks("freedom") + PhaseTicks("cleaning");

    private static long SilenceTicks => (long)(Tunable("vote_silence_seconds") * Hz);
    private static long SlowTicks => (long)(Tunable("vote_slow_seconds") * Hz);
    private static long UnanimousTicks => (long)(Tunable("vote_unanimous_seconds") * Hz);
    private static double Recovery => Tunable("sleep_recovery");
    private static double FatigueMax => Tunable("fatigue_max");

    private static DayPhaseClock Clock() =>
        new DayPhaseClock(PhaseTicks("feeding"), PhaseTicks("inspection"), PhaseTicks("freedom"), PhaseTicks("cleaning"));

    private static RunFlowSnapshot DayOne()
    {
        var s = RunFlow.Start();
        s = RunFlow.Apply(s, RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(s, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    private static SleepSession Solo(long elapsedTicks, double fatigue)
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Solo, elapsedTicks);
        session.AddPig(0, isNpc: false, fatigue);
        return session;
    }

    private static SleepSession Coop(long elapsedTicks, double fatigue = 30.0)
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Online, elapsedTicks);
        session.AddPig(0, isNpc: false, fatigue);
        session.AddPig(1, isNpc: false, fatigue);
        return session;
    }

    private static void StepTicks(SleepSession session, long ticks)
    {
        for (long i = 0; i < ticks; i++) session.Step();
    }

    // ---- Tunables sanity: the boundary is the day_cycle sum ----

    [Fact]
    public void Boundary_IsSumOfPhasesFromTunables_15300Ticks()
    {
        Assert.Equal(15300, UnlockTicks);
        Assert.Equal(UnlockTicks, SleepSession.CreateDefault(SleepSessionMode.Solo).SleepUnlockTicks);
    }

    // ---- DayPhaseDriver: FreeTime opens exactly at the boundary ----

    [Theory]
    [InlineData(-1, DayPhase.Cleaning)]
    [InlineData(0, DayPhase.FreeTime)]
    [InlineData(1, DayPhase.FreeTime)]
    public void DayPhaseDriver_FreeTimeStartsExactlyAtBoundary(long offset, DayPhase expected)
    {
        var clock = Clock();
        var result = DayPhaseDriver.Step(clock, DayOne(), 0, UnlockTicks + offset);
        Assert.Equal(expected, result.Snapshot.Phase);
        Assert.Equal(expected == DayPhase.FreeTime, clock.GetState(UnlockTicks + offset).CanSleep);
    }

    // ---- S-01..S-03: solo ----

    [Theory]
    [InlineData(-1, false)]
    [InlineData(0, true)]
    [InlineData(1, true)]
    public void S01_S03_Solo_SleepAvailableExactlyFromBoundary(long offset, bool sleeps)
    {
        double before = 75.0;
        var session = Solo(UnlockTicks + offset, before);
        Assert.Equal(sleeps, session.CanLieDown);

        var result = session.LieDown(0);
        if (sleeps)
        {
            Assert.Equal(SleepActionResult.Slept, result);
            Assert.Equal(SleepSessionStatus.Asleep, session.Status);
            Assert.True(session.IsAsleep(0));
            Assert.Equal(before - Recovery, session.GetFatigue(0));
        }
        else
        {
            Assert.Equal(SleepActionResult.TooEarly, result);
            Assert.Equal(SleepSessionStatus.Day, session.Status);
            Assert.False(session.IsAsleep(0));
            Assert.Equal(before, session.GetFatigue(0));
            Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        }
    }

    [Fact]
    public void S01_Solo_TickAfter15299_OpensSleep()
    {
        var session = Solo(UnlockTicks - 1, 50.0);
        Assert.Equal(SleepActionResult.TooEarly, session.LieDown(0));
        session.Step();
        Assert.Equal(UnlockTicks, session.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, session.LieDown(0));
    }

    [Theory]
    [InlineData(-1)]
    [InlineData(0)]
    [InlineData(1)]
    public void S02_Solo_NightWriteStartsOnlyFromBoundary(long offset)
    {
        // NightSaveTransition uses the same clock: Pending appears exactly when sleep is allowed.
        var night = new NightSaveTransition(1, isCoop: false, Clock(), Recovery);
        bool allowed = offset >= 0;
        Assert.Equal(allowed, night.TrySleep(UnlockTicks + offset, new[] { 75.0 }));
        Assert.Equal(allowed, night.Pending != null);
        Assert.Equal(1, night.Day);
    }

    // ---- S-04..S-06: coop of two ----

    [Fact]
    public void S04_Coop_OneTickBeforeBoundary_VoteYesDoesNotStartCountdown()
    {
        var session = Coop(UnlockTicks - 1);
        Assert.Equal(SleepActionResult.TooEarly, session.LieDown(0));
        Assert.Equal(VoteChoice.None, session.GetVote(0));
        Assert.Equal(0, session.YesCount);
        Assert.Equal(SleepSessionStatus.Day, session.Status);
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);

        // Even after the boundary passes, the earlier "yes" must not have left a trace.
        StepTicks(session, SilenceTicks + UnanimousTicks + 5);
        Assert.Equal(SleepSessionStatus.Day, session.Status);
        Assert.False(session.IsAsleep(0));
        Assert.False(session.IsAsleep(1));
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    public void S05_Coop_AtOrAfterBoundary_YesAgainstNo_DoesNotPass(long offset)
    {
        var session = Coop(UnlockTicks + offset);
        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, session.Refuse(1));

        Assert.Equal(1, session.YesCount);
        Assert.Equal(2, session.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        Assert.False(session.IsAbstained(1));

        long elapsed = session.ElapsedDayTicks;
        StepTicks(session, SilenceTicks + SlowTicks + 5);
        Assert.Equal(SleepSessionStatus.Voting, session.Status);
        Assert.False(session.IsAsleep(0));
        Assert.False(session.IsAsleep(1));
        Assert.False(session.IsAbstained(1)); // explicit "no" is not silence
        Assert.Equal(elapsed + SilenceTicks + SlowTicks + 5, session.ElapsedDayTicks);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    public void S06_Coop_AtOrAfterBoundary_SilentSecondAbstainsAndBothSleep(long offset)
    {
        double before = 30.0;
        var session = Coop(UnlockTicks + offset, before);
        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(0));

        StepTicks(session, SilenceTicks - 1);
        Assert.False(session.IsAbstained(1));
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);

        session.Step();
        Assert.True(session.IsAbstained(1));
        Assert.Equal(1, session.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, session.CountdownMode);
        Assert.Equal(UnanimousTicks, session.RemainingCountdownTicks);

        StepTicks(session, UnanimousTicks - 1);
        Assert.Equal(SleepSessionStatus.Voting, session.Status);
        Assert.Equal(SleepSessionStatus.Asleep, session.Step());
        Assert.True(session.IsAsleep(0));
        Assert.True(session.IsAsleep(1));
        Assert.Equal(Math.Max(0.0, before - Recovery), session.GetFatigue(0));
        Assert.Equal(Math.Max(0.0, before - Recovery), session.GetFatigue(1));
    }

    // ---- F-01..F-07: fatigue tiers ----

    private static (double regen, double cost) Tier(int n) =>
        (Tunable($"fatigue_tier_tier{n}_regen"), Tunable($"fatigue_tier_tier{n}_cost"));

    [Theory]
    [InlineData(0, 1)]
    [InlineData(39, 1)]
    [InlineData(40, 2)]
    [InlineData(41, 2)]
    [InlineData(69, 2)]
    [InlineData(70, 3)]
    [InlineData(71, 3)]
    [InlineData(99, 3)]
    [InlineData(100, 3)]
    public void F01_F06_TierBoundaries_UseTunableMultipliers(double fatigue, int tier)
    {
        Assert.Equal(0.0, Tunable("fatigue_tier_tier1_min"));
        Assert.True(tier < 2 || fatigue >= Tunable("fatigue_tier_tier2_min"));
        Assert.True(tier < 3 || fatigue >= Tunable("fatigue_tier_tier3_min"));
        Assert.True(tier > 2 || fatigue < Tunable("fatigue_tier_tier3_min"));
        Assert.True(tier > 1 || fatigue < Tunable("fatigue_tier_tier2_min"));

        var m = PigFatigueModel.GetFatigueTierMultipliers(fatigue);
        var (regen, cost) = Tier(tier);
        Assert.Equal(regen, m.Regen);
        Assert.Equal(cost, m.Cost);
        Assert.True(double.IsFinite(m.Regen) && m.Regen > 0);
        Assert.True(double.IsFinite(m.Cost) && m.Cost > 0);
    }

    [Fact]
    public void F05_F06_FatigueIsClampedToTunableMax_AndPenaltyStaysFinite()
    {
        Assert.Equal(PigFatigueModel.MaxFatigue, FatigueMax);

        // Accumulating past the cap stays at the cap.
        double f = PigFatigueModel.AdvanceFatigue(FatigueMax - 1, FatigueDayPhase.AfterCleaning, 3600,
            PigWeightClass.Normal, PigSatietyClass.Normal, isSprinting: true);
        Assert.Equal(FatigueMax, f);
        Assert.Equal(FatigueMax,
            PigFatigueModel.AdvanceFatigue(FatigueMax, FatigueDayPhase.Freedom, 1000,
                PigWeightClass.Heavy, PigSatietyClass.Overeaten, isSprinting: true));

        // Out-of-range input is rejected rather than stored.
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.GetFatigueTierMultipliers(FatigueMax + 0.5));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.GetFatigueTierMultipliers(-0.5));
    }

    [Theory]
    [InlineData(100.0)]
    [InlineData(60.0)]
    [InlineData(59.0)]
    [InlineData(0.0)]
    public void F06_F07_SleepRecovery_SubtractsTunableAndClampsAtZero(double before)
    {
        double expected = Math.Max(0.0, before - Recovery);
        Assert.Equal(expected, PigFatigueModel.ApplySleepRecovery(before));
        Assert.True(PigFatigueModel.TrySleep(before, UnlockTicks / (double)Hz, out double after));
        Assert.Equal(expected, after);
        Assert.InRange(after, 0.0, FatigueMax);
    }

    [Fact]
    public void F07_ModelSleep_BeforeBoundaryChangesNothing()
    {
        Assert.False(PigFatigueModel.TrySleep(100.0, (UnlockTicks - 1) / (double)Hz, out double after));
        Assert.Equal(100.0, after);
        Assert.True(PigFatigueModel.TrySleep(100.0, UnlockTicks / (double)Hz, out after));
        Assert.Equal(100.0 - Recovery, after);
    }

    // ---- N-01: everyone recovers once, abstainers and NPCs included ----

    [Fact]
    public void N01_Coop_EveryParticipantRecoversOnce_IncludingAbstainerAndNpc()
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Online, UnlockTicks);
        session.AddPig(0, isNpc: false, 100.0);
        session.AddPig(1, isNpc: false, 60.0); // silent -> abstainer
        session.AddPig(2, isNpc: true, 59.0);
        session.AddPig(3, isNpc: true, 0.0);
        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(0));
        StepTicks(session, SilenceTicks);
        Assert.True(session.IsAbstained(1));
        for (long i = 0; i < UnanimousTicks; i++) session.Step();
        Assert.Equal(SleepSessionStatus.Asleep, session.Status);

        double[] before = { 100.0, 60.0, 59.0, 0.0 };
        for (int slot = 0; slot < before.Length; slot++)
        {
            Assert.True(session.IsAsleep(slot));
            Assert.Equal(Math.Max(0.0, before[slot] - Recovery), session.GetFatigue(slot));
        }

        // Asleep: further actions are rejected and recovery is not applied a second time.
        long frozen = session.ElapsedDayTicks;
        Assert.Equal(SleepActionResult.Rejected, session.LieDown(0));
        Assert.Equal(SleepActionResult.Rejected, session.Refuse(0));
        Assert.Equal(SleepActionResult.Rejected, session.StandUp(0));
        StepTicks(session, 10);
        Assert.Equal(frozen, session.ElapsedDayTicks);
        Assert.Equal(Math.Max(0.0, 100.0 - Recovery), session.GetFatigue(0));
        Assert.Equal(0.0, session.GetFatigue(3));
    }

    [Fact]
    public void N01_NightSave_RecoversAllSlotsOnceAndHashIgnoresRetries()
    {
        double[] fatigue = { 100.0, 60.0, 59.0, 0.0 };
        var clean = new NightSaveTransition(1, isCoop: false, Clock(), Recovery);
        Assert.True(clean.TrySleep(UnlockTicks, fatigue));
        Assert.True(clean.CompleteWrite(clean.Pending!.Attempt, true));

        var retried = new NightSaveTransition(1, isCoop: false, Clock(), Recovery);
        Assert.True(retried.TrySleep(UnlockTicks, fatigue));
        Assert.True(retried.CompleteWrite(retried.Pending!.Attempt, false));
        Assert.True(retried.TrySleep(UnlockTicks, fatigue));
        Assert.True(retried.CompleteWrite(retried.Pending!.Attempt, true));

        for (int i = 0; i < fatigue.Length; i++)
        {
            double expected = Math.Max(0.0, fatigue[i] - Recovery);
            Assert.Equal(expected, clean.Confirmed!.Fatigue[i]);
            Assert.Equal(expected, retried.Confirmed!.Fatigue[i]);
        }
        Assert.Equal(clean.Confirmed!.ComputeHash(), retried.Confirmed!.ComputeHash());
        Assert.NotEqual(clean.Confirmed.Attempt, retried.Confirmed.Attempt);
    }

    // ---- N-02: failed write, retry without double recovery ----

    [Fact]
    public void N02_FailedWrite_RetryRecoversOnce_AndStaleAttemptIsRejected()
    {
        var night = new NightSaveTransition(5, isCoop: false, Clock(), Recovery);
        double[] fatigue = { FatigueMax };

        Assert.True(night.TrySleep(UnlockTicks, fatigue));
        long first = night.Pending!.Attempt;
        Assert.True(night.CompleteWrite(first, false));
        Assert.Null(night.Pending);
        Assert.Null(night.Confirmed);
        Assert.Equal(5, night.Day);
        Assert.Equal(FatigueMax, fatigue[0]);

        Assert.True(night.TrySleep(UnlockTicks, fatigue));
        long second = night.Pending!.Attempt;
        Assert.Equal(first + 1, second);
        Assert.False(night.CompleteWrite(first, true)); // stale attempt
        Assert.Equal(5, night.Day);
        Assert.True(night.CompleteWrite(second, true));
        Assert.Equal(6, night.Day);
        Assert.Equal(FatigueMax - Recovery, night.Confirmed!.Fatigue[0]);
        Assert.False(night.CompleteWrite(second, true)); // no repeat after confirmation
        Assert.Equal(6, night.Day);
        Assert.Equal(FatigueMax - Recovery, night.Confirmed.Fatigue[0]);
    }

    [Fact]
    public void N02_FailedSecondNight_KeepsLastConfirmedMorning()
    {
        var night = new NightSaveTransition(1, isCoop: false, Clock(), Recovery);
        Assert.True(night.TrySleep(UnlockTicks, new[] { 80.0 }));
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, true));
        var confirmed = night.Confirmed;
        Assert.Equal(2, night.Day);

        Assert.True(night.TrySleep(UnlockTicks, new[] { 90.0 }));
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, false));
        Assert.Same(confirmed, night.Confirmed);
        Assert.Equal(2, night.Day);
        Assert.Equal(80.0 - Recovery, night.Confirmed!.Fatigue[0]);
    }

    // ---- N-03: withdrawn vote resets the countdown; refusal does not end the day ----

    [Fact]
    public void N03_Coop4_WithdrawnYes_ResetsCountdownToFull()
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Online, UnlockTicks);
        for (int slot = 0; slot < 4; slot++) session.AddPig(slot, isNpc: false, 50.0);
        for (int slot = 0; slot < 3; slot++) Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(slot));
        Assert.Equal(VoteCountdownMode.Slow, session.CountdownMode);
        Assert.Equal(SlowTicks, session.RemainingCountdownTicks);

        StepTicks(session, 100);
        Assert.Equal(SlowTicks - 100, session.RemainingCountdownTicks);

        Assert.Equal(SleepActionResult.VoteRecorded, session.StandUp(2)); // 2 of 4: no strict majority
        Assert.Equal(VoteCountdownMode.None, session.CountdownMode);
        Assert.Equal(0, session.RemainingCountdownTicks);

        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(2));
        Assert.Equal(VoteCountdownMode.Slow, session.CountdownMode);
        Assert.Equal(SlowTicks, session.RemainingCountdownTicks);
        Assert.Equal(SleepSessionStatus.Voting, session.Status);
    }

    [Fact]
    public void N03_Coop_AllYesWithdrawn_ReturnsToDay_AndNoBlocksSleep()
    {
        var session = Coop(UnlockTicks);
        session.LieDown(0);
        Assert.Equal(SleepSessionStatus.Voting, session.Status);
        session.StandUp(0);
        Assert.Equal(SleepSessionStatus.Day, session.Status);
        Assert.False(session.IsAsleep(0));

        session.LieDown(0);
        session.Refuse(1);
        StepTicks(session, SilenceTicks + SlowTicks + 5);
        Assert.Equal(SleepSessionStatus.Voting, session.Status);
        Assert.False(session.IsAsleep(0));
    }

    [Fact]
    public void N03_Solo_RefusalDoesNotChangeTimeNorEndTheDay()
    {
        var session = Solo(UnlockTicks, 70.0);
        long elapsed = session.ElapsedDayTicks;
        Assert.Equal(SleepActionResult.DayContinues, session.Refuse(0));
        Assert.Equal(elapsed, session.ElapsedDayTicks);
        Assert.Equal(SleepSessionStatus.Day, session.Status);
        Assert.False(session.IsAsleep(0));
        Assert.Equal(70.0, session.GetFatigue(0));
        session.Step();
        Assert.Equal(elapsed + 1, session.ElapsedDayTicks);
    }
}
