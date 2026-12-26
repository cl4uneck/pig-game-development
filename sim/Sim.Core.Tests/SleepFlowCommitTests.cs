using System;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// R14-R17: one host pipeline SleepSession -> RunFlow(SleepAccepted) -> NightSaveTransition,
/// and write result -> RunFlow(SaveWritten | SaveFailed).
/// </summary>
public class SleepFlowCommitTests
{
    private const long UnlockTicks = 15300;

    private static RunFlowSnapshot StageDayAt(DayPhase target, int generation = 1)
    {
        var s = RunFlow.Start(generation);
        s = RunFlow.Apply(s, RunFlowInput.LayoutAccepted()).Snapshot;
        s = RunFlow.Apply(s, RunFlowInput.PrologueCompleted()).Snapshot;
        foreach (DayPhase phase in new[] { DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning, DayPhase.FreeTime })
        {
            if (s.Phase == target) break;
            s = RunFlow.Apply(s, RunFlowInput.PhaseBoundary(phase)).Snapshot;
        }
        Assert.Equal(RunFlowState.StageDay, s.State);
        Assert.Equal(1, s.Day);
        Assert.Equal(target, s.Phase);
        return s;
    }

    private static SleepSession AsleepSolo(double fatigue = 75.0)
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Solo, UnlockTicks);
        session.AddPig(0, isNpc: false, fatigue);
        Assert.Equal(SleepActionResult.Slept, session.LieDown(0));
        Assert.Equal(SleepSessionStatus.Asleep, session.Status);
        return session;
    }

    [Fact]
    public void CompleteWriteDoesNotAcceptUnscopedAttemptNumbers()
    {
        Assert.Null(typeof(SleepFlowCommit).GetMethod(nameof(SleepFlowCommit.CompleteWrite),
            new[] { typeof(RunFlowSnapshot), typeof(NightSaveTransition), typeof(long), typeof(bool) }));
    }

    [Fact]
    public void FirstWriteRequiresSessionRecovery()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(1, false, recovery: 0);
        var refused = SleepFlowCommit.AcceptSleep(flow, night, AsleepSolo(), new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Null(night.Pending);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void StageChangeRejectsStaleWriteWithSameLocalNumber(bool success)
    {
        var night = new NightSaveTransition(1, false);
        var first = SleepFlowCommit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, AsleepSolo(), new[] { 75.0 });
        var old = first.WriteAttempt!.Value;
        var failed = SleepFlowCommit.CompleteWrite(first.Snapshot, night, old, false);
        var next = RunFlow.Apply(failed.Snapshot, RunFlowInput.StageTransition(true)).Snapshot;
        Assert.Equal(2, next.Stage);
        var replacement = new NightSaveTransition(1, false);
        var second = SleepFlowCommit.AcceptSleep(next, replacement, AsleepSolo(), new[] { 75.0 });
        var current = second.WriteAttempt!.Value;
        Assert.Equal(old.Attempt, current.Attempt);
        var hash = second.Snapshot.ComputeHash();
        var stale = SleepFlowCommit.CompleteWrite(second.Snapshot, replacement, old, success);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, stale.Status);
        Assert.Same(second.Snapshot, stale.Snapshot);
        Assert.Equal(hash, stale.Snapshot.ComputeHash());
        Assert.Same(second.Save, replacement.Pending);
        Assert.Null(replacement.Confirmed);
        var confirmed = SleepFlowCommit.CompleteWrite(second.Snapshot, replacement, current, true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.False(SleepFlowCommit.CompleteWrite(second.Snapshot, replacement, current, true).Changed);
    }

    [Fact]
    public void RetryRejectsChangedRecoveryWithoutConsumingTheRequest()
    {
        var session = AsleepSolo();
        var night = new NightSaveTransition(1, false);
        var first = SleepFlowCommit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, session, new[] { 75.0 });
        var failed = SleepFlowCommit.CompleteWrite(first.Snapshot, night, first.WriteAttempt!.Value, false);
        var changed = new NightSaveTransition(1, false, recovery: 0);
        var refused = SleepFlowCommit.AcceptSleep(failed.Snapshot, changed, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Same(failed.Snapshot, refused.Snapshot);
        Assert.Null(changed.Pending);

        var replacement = new NightSaveTransition(1, false);
        var retry = SleepFlowCommit.AcceptSleep(failed.Snapshot, replacement, session, new[] { 75.0 });
        Assert.Equal(first.Save!.ComputeHash(), retry.Save!.ComputeHash());
        Assert.Equal(15.0, retry.Save.Fatigue[0]);
        Assert.Equal(session.GetFatigue(0), retry.Save.Fatigue[0]);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            SleepFlowCommit.CompleteWrite(retry.Snapshot, replacement, retry.WriteAttempt!.Value, true).Status);
    }

    [Fact]
    public void AllowedMomentAndAcceptedSleep_MoveToNightWrite_WithoutConfirmingNextDay()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);

        var result = SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0 });

        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, result.Status);
        Assert.True(result.Changed);
        Assert.NotNull(result.Step);
        Assert.True(result.Step!.Value.Accepted);
        Assert.Equal(RunFlowOutput.NightSaveRequested, Assert.Single(result.Step.Value.Outputs));
        Assert.Equal(RunFlowState.NightWrite, result.Snapshot.State);
        Assert.Equal(1, result.Snapshot.Day);
        Assert.Equal(DayPhase.FreeTime, result.Snapshot.Phase);

        var save = Assert.IsType<NightSave>(result.Save);
        Assert.Same(night.Pending, save);
        Assert.Equal(2, save.Day);
        Assert.Equal(15.0, save.Fatigue[0]);
        Assert.Equal(session.GetFatigue(0), save.Fatigue[0]);

        // The night stays unconfirmed until SaveWritten: neither flow nor save advances the day here.
        Assert.Null(night.Confirmed);
        Assert.Equal(1, night.Day);
        Assert.Equal(1, result.Snapshot.Day);
    }

    [Fact]
    public void SleepBeforeCleaningOrWithoutAcceptedSleep_IsRejectedWithoutStagingOrStateChange()
    {
        var cleaning = StageDayAt(DayPhase.Cleaning);
        var night = new NightSaveTransition(cleaning.Day, isCoop: false);
        var session = AsleepSolo(75.0);

        var early = SleepFlowCommit.AcceptSleep(cleaning, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, early.Status);
        Assert.False(early.Changed);
        Assert.Same(cleaning, early.Snapshot);
        Assert.Equal(RunFlowRejection.SleepBeforeCleaningEnds, early.Step!.Value.Rejection);
        Assert.Null(night.Pending);
        Assert.Null(early.Save);

        var freeTime = StageDayAt(DayPhase.FreeTime);
        var awake = SleepSession.CreateDefault(SleepSessionMode.Solo, UnlockTicks);
        awake.AddPig(0, isNpc: false, 75.0);
        var notAccepted = SleepFlowCommit.AcceptSleep(freeTime, night, awake, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, notAccepted.Status);
        Assert.False(notAccepted.Changed);
        Assert.Same(freeTime, notAccepted.Snapshot);
        Assert.Null(notAccepted.Step);
        Assert.Null(night.Pending);
        Assert.Null(night.Confirmed);
    }

    [Fact]
    public void SaveWritten_TransitionsNightWriteToStageDayWithNextDayFeeding()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);
        var accepted = SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var attempt = accepted.WriteAttempt!.Value;

        var written = SleepFlowCommit.CompleteWrite(accepted.Snapshot, night, attempt, success: true);

        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, written.Status);
        Assert.True(written.Changed);
        Assert.Equal(RunFlowState.StageDay, written.Snapshot.State);
        Assert.Equal(2, written.Snapshot.Day);
        Assert.Equal(DayPhase.Feeding, written.Snapshot.Phase);
        Assert.Equal(
            new[] { RunFlowOutput.NightSaveConfirmed, RunFlowOutput.DayStarted },
            written.Step!.Value.Outputs);
        Assert.Same(night.Confirmed, written.Save);
        Assert.Null(night.Pending);
        Assert.Equal(2, night.Day);
        Assert.Equal(2, night.Confirmed!.Day);
    }

    [Fact]
    public void SaveFailed_LeavesDayUnconfirmed_AndRetryUsesSameTransitionWithoutDayGrowthOrExtraTick()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);
        long sleepTicks = session.ElapsedDayTicks;
        var accepted = SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var firstAttempt = accepted.WriteAttempt!.Value;

        var failed = SleepFlowCommit.CompleteWrite(accepted.Snapshot, night, firstAttempt, success: false);

        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
        Assert.True(failed.Changed);
        Assert.Equal(RunFlowOutput.NightSaveRetryAllowed, Assert.Single(failed.Step!.Value.Outputs));
        Assert.Equal(RunFlowState.StageDay, failed.Snapshot.State);
        Assert.Equal(1, failed.Snapshot.Day);
        Assert.Equal(DayPhase.FreeTime, failed.Snapshot.Phase);
        Assert.Null(failed.Save);
        Assert.Null(night.Pending);
        Assert.Null(night.Confirmed);
        Assert.Equal(1, night.Day);
        Assert.Equal(sleepTicks, session.ElapsedDayTicks);

        // Retry stays on the same day, at the same elapsed ticks, through the same SleepAccepted transition.
        var retried = SleepFlowCommit.AcceptSleep(failed.Snapshot, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retried.Status);
        Assert.Equal(RunFlowState.NightWrite, retried.Snapshot.State);
        Assert.Equal(1, retried.Snapshot.Day);
        var secondAttempt = retried.WriteAttempt!.Value;
        Assert.Equal(firstAttempt.Attempt + 1, secondAttempt.Attempt);
        Assert.Equal(2, night.Pending!.Day);
        Assert.Equal(sleepTicks, session.ElapsedDayTicks);

        // The attempt from the failed write is stale now and must not confirm the retry.
        var stale = SleepFlowCommit.CompleteWrite(retried.Snapshot, night, firstAttempt, success: true);
        Assert.False(stale.Changed);
        Assert.Same(retried.Snapshot, stale.Snapshot);
        Assert.NotNull(night.Pending);
        Assert.Null(night.Confirmed);

        var written = SleepFlowCommit.CompleteWrite(retried.Snapshot, night, secondAttempt, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, written.Status);
        Assert.Equal(2, written.Snapshot.Day);
        Assert.Equal(RunFlowState.StageDay, written.Snapshot.State);
        Assert.Equal(15.0, night.Confirmed!.Fatigue[0]);
        Assert.Equal(sleepTicks, session.ElapsedDayTicks);
    }

    [Fact]
    public void DuplicateAndLateEvents_KeepStateAndHash_AndReplayIsDeterministic()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);
        var accepted = SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0 });
        ulong acceptedHash = accepted.Snapshot.ComputeHash();
        NightSave pending = night.Pending!;

        var repeatedSleep = SleepFlowCommit.AcceptSleep(accepted.Snapshot, night, session, new[] { 75.0 });
        Assert.False(repeatedSleep.Changed);
        Assert.Same(accepted.Snapshot, repeatedSleep.Snapshot);
        Assert.Equal(acceptedHash, repeatedSleep.Snapshot.ComputeHash());
        Assert.Same(pending, night.Pending);
        Assert.Equal(pending.Attempt, night.Pending!.Attempt);

        var written = SleepFlowCommit.CompleteWrite(accepted.Snapshot, night, accepted.WriteAttempt!.Value, success: true);
        ulong writtenHash = written.Snapshot.ComputeHash();
        NightSave confirmed = night.Confirmed!;

        var lateSleep = SleepFlowCommit.AcceptSleep(written.Snapshot, night, session, new[] { 75.0 });
        Assert.False(lateSleep.Changed);
        Assert.Same(written.Snapshot, lateSleep.Snapshot);
        Assert.Equal(writtenHash, lateSleep.Snapshot.ComputeHash());

        var lateWritten = SleepFlowCommit.CompleteWrite(written.Snapshot, night, accepted.WriteAttempt!.Value, success: true);
        Assert.False(lateWritten.Changed);
        Assert.Same(written.Snapshot, lateWritten.Snapshot);
        Assert.Equal(writtenHash, lateWritten.Snapshot.ComputeHash());

        var lateFailed = SleepFlowCommit.CompleteWrite(written.Snapshot, night, accepted.WriteAttempt!.Value, success: false);
        Assert.False(lateFailed.Changed);
        Assert.Same(written.Snapshot, lateFailed.Snapshot);
        Assert.Equal(writtenHash, lateFailed.Snapshot.ComputeHash());
        Assert.Same(confirmed, night.Confirmed);
        Assert.Equal(2, night.Day);

        var first = Replay();
        var second = Replay();
        Assert.Equal(first.Flow.Serialize(), second.Flow.Serialize());
        Assert.Equal(first.Flow.ComputeHash(), second.Flow.ComputeHash());
        Assert.Equal(first.SaveHash, second.SaveHash);
        Assert.Equal(first.Attempt, second.Attempt);
        Assert.Equal(2, first.Attempt);
        Assert.Equal(RunFlowState.StageDay, first.Flow.State);
        Assert.Equal(2, first.Flow.Day);
        Assert.Equal(DayPhase.Feeding, first.Flow.Phase);
    }

    [Fact]
    public void CoopSleep_RequiresPassedSleepVote_AndRecoversAllParticipants()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var session = SleepSession.CreateDefault(SleepSessionMode.Online, UnlockTicks);
        session.AddPig(0, isNpc: false, 75.0);
        session.AddPig(1, isNpc: false, 50.0);
        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(0));
        for (int i = 0; i < 5000 && session.Status != SleepSessionStatus.Asleep; i++) session.Step();
        Assert.Equal(SleepSessionStatus.Asleep, session.Status);

        var soloNight = new NightSaveTransition(flow.Day, isCoop: false);
        Assert.False(SleepFlowCommit.AcceptSleep(flow, soloNight, session, new[] { 75.0, 50.0 }).Changed);
        Assert.Null(soloNight.Pending);

        var noVoteNight = new NightSaveTransition(flow.Day, isCoop: true);
        var withoutVote = SleepFlowCommit.AcceptSleep(flow, noVoteNight, session, new[] { 75.0, 50.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, withoutVote.Status);
        Assert.Same(flow, withoutVote.Snapshot);
        Assert.Null(noVoteNight.Pending);

        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, NightSaveTransition.SleepVoteTarget)));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        VoteSnapshot passed = vote.Step(CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks);

        var night = new NightSaveTransition(flow.Day, isCoop: true);
        var otherVote = new CoopVoteSession();
        otherVote.SetParticipant(0, isNpc: false);
        Assert.True(otherVote.TryStartVote(new VoteProposal(VoteCategory.StageTransition, NightSaveTransition.SleepVoteTarget)));
        Assert.True(otherVote.CastVote(0, VoteChoice.Yes));
        var unrelated = otherVote.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, unrelated.Status);
        Assert.False(SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0, 50.0 }, unrelated).Changed);
        Assert.Null(night.Pending);

        var accepted = SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0, 50.0 }, passed);

        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted.Status);
        Assert.Equal(RunFlowState.NightWrite, accepted.Snapshot.State);
        Assert.Equal(new[] { 15.0, 0.0 }, night.Pending!.Fatigue);
        Assert.Equal(session.GetFatigue(0), night.Pending.Fatigue[0]);
        Assert.Equal(session.GetFatigue(1), night.Pending.Fatigue[1]);
    }

    private static (RunFlowSnapshot Flow, ulong SaveHash, long Attempt) Replay()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(1, isCoop: false);
        var session = AsleepSolo(75.0);

        var accepted = SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var failed = SleepFlowCommit.CompleteWrite(accepted.Snapshot, night, accepted.WriteAttempt!.Value, success: false);
        var retried = SleepFlowCommit.AcceptSleep(failed.Snapshot, night, session, new[] { 75.0 });
        var written = SleepFlowCommit.CompleteWrite(retried.Snapshot, night, retried.WriteAttempt!.Value, success: true);

        return (written.Snapshot, night.Confirmed!.ComputeHash(), night.Confirmed.Attempt);
    }

    [Fact]
    public void ReusedSessionInNextDayFreeTime_IsRejectedWithoutNewWrite_AndFreshSessionSucceeds()
    {
        var day1FreeTime = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(day1FreeTime.Day, isCoop: false);
        var day1Session = AsleepSolo(75.0);

        var accepted = SleepFlowCommit.AcceptSleep(day1FreeTime, night, day1Session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted.Status);
        var confirmed = SleepFlowCommit.CompleteWrite(accepted.Snapshot, night, accepted.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(2, confirmed.Snapshot.Day);
        Assert.Equal(2, night.Day);

        // Advance RunFlow to Day 2 FreeTime.
        var day2FreeTime = confirmed.Snapshot;
        foreach (DayPhase phase in new[] { DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning, DayPhase.FreeTime })
        {
            day2FreeTime = RunFlow.Apply(day2FreeTime, RunFlowInput.PhaseBoundary(phase)).Snapshot;
        }
        Assert.Equal(RunFlowState.StageDay, day2FreeTime.State);
        Assert.Equal(2, day2FreeTime.Day);
        Assert.Equal(DayPhase.FreeTime, day2FreeTime.Phase);
        ulong day2Hash = day2FreeTime.ComputeHash();
        NightSave confirmedSave = night.Confirmed!;

        // Re-delivering Day 1's already-confirmed SleepSession must NOT create a Day 3 write.
        var reused = SleepFlowCommit.AcceptSleep(day2FreeTime, night, day1Session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, reused.Status);
        Assert.False(reused.Changed);
        Assert.Same(day2FreeTime, reused.Snapshot);
        Assert.Equal(day2Hash, reused.Snapshot.ComputeHash());
        Assert.Null(reused.Save);
        Assert.Null(night.Pending);
        Assert.Same(confirmedSave, night.Confirmed);
        Assert.Equal(2, night.Day);

        // A brand-new Day 2 SleepSession proceeds normally and stages Day 3.
        var day2Session = AsleepSolo(60.0);
        var day2Accepted = SleepFlowCommit.AcceptSleep(day2FreeTime, night, day2Session, new[] { 60.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, day2Accepted.Status);
        Assert.True(day2Accepted.Changed);
        Assert.Equal(RunFlowState.NightWrite, day2Accepted.Snapshot.State);
        Assert.Equal(2, day2Accepted.Snapshot.Day);
        Assert.NotNull(night.Pending);
        Assert.Equal(3, night.Pending!.Day);
    }

    [Fact]
    public void MismatchedDays_AreRejectedBeforePendingAndBeforeCommit()
    {
        // Build Day 2 FreeTime snapshot while NightSaveTransition is stuck at Day 1.
        var day1FreeTime = StageDayAt(DayPhase.FreeTime);
        var day1Accepted = RunFlow.Apply(day1FreeTime, RunFlowInput.SleepAccepted()).Snapshot;
        var day2Feeding = RunFlow.Apply(day1Accepted, RunFlowInput.SaveWritten()).Snapshot;
        var day2FreeTime = day2Feeding;
        foreach (DayPhase phase in new[] { DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning, DayPhase.FreeTime })
        {
            day2FreeTime = RunFlow.Apply(day2FreeTime, RunFlowInput.PhaseBoundary(phase)).Snapshot;
        }
        Assert.Equal(2, day2FreeTime.Day);
        Assert.Equal(DayPhase.FreeTime, day2FreeTime.Phase);

        var staleNight = new NightSaveTransition(day: 1, isCoop: false);
        var session = AsleepSolo(75.0);
        ulong day2Hash = day2FreeTime.ComputeHash();

        var rejectedAccept = SleepFlowCommit.AcceptSleep(day2FreeTime, staleNight, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, rejectedAccept.Status);
        Assert.False(rejectedAccept.Changed);
        Assert.Same(day2FreeTime, rejectedAccept.Snapshot);
        Assert.Equal(day2Hash, rejectedAccept.Snapshot.ComputeHash());
        Assert.Null(rejectedAccept.Save);
        Assert.Null(staleNight.Pending);
        Assert.Null(staleNight.Confirmed);
        Assert.Equal(1, staleNight.Day);

        // Now simulate NightWrite on Day 2 with a stale pending write for Day 2 (should be Day 3).
        var day2NightWrite = RunFlow.Apply(day2FreeTime, RunFlowInput.SleepAccepted()).Snapshot;
        Assert.Equal(RunFlowState.NightWrite, day2NightWrite.State);
        Assert.Equal(2, day2NightWrite.Day);
        Assert.True(staleNight.TrySleep(session.ElapsedDayTicks, new[] { 75.0 }));
        Assert.Equal(2, staleNight.Pending!.Day);
        ulong nightWriteHash = day2NightWrite.ComputeHash();

        var rejectedCommit = SleepFlowCommit.CompleteWrite(day2NightWrite, staleNight, new SleepWriteAttempt(staleNight.Pending.Attempt, 0), success: true);
        Assert.Equal(SleepFlowCommitStatus.Rejected, rejectedCommit.Status);
        Assert.False(rejectedCommit.Changed);
        Assert.Same(day2NightWrite, rejectedCommit.Snapshot);
        Assert.Equal(nightWriteHash, rejectedCommit.Snapshot.ComputeHash());
        Assert.Null(rejectedCommit.Save);
        Assert.NotNull(staleNight.Pending);
        Assert.Null(staleNight.Confirmed);
        Assert.Equal(1, staleNight.Day);
    }

    [Fact]
    public void ReusedSessionWithRecreatedTransitionInDay2_IsRejectedWithoutNewWrite()
    {
        var day1FreeTime = StageDayAt(DayPhase.FreeTime);
        var day1Night = new NightSaveTransition(day1FreeTime.Day, isCoop: false);
        var day1Session = AsleepSolo(75.0);

        var accepted = SleepFlowCommit.AcceptSleep(day1FreeTime, day1Night, day1Session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted.Status);
        var confirmed = SleepFlowCommit.CompleteWrite(accepted.Snapshot, day1Night, accepted.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(2, confirmed.Snapshot.Day);

        var day2FreeTime = AdvanceToFreeTime(confirmed.Snapshot);
        ulong day2Hash = day2FreeTime.ComputeHash();

        // Recreate NightSaveTransition on Day 2 and re-deliver Day 1's confirmed session.
        var day2Night = new NightSaveTransition(day2FreeTime.Day, isCoop: false);
        var reused = SleepFlowCommit.AcceptSleep(day2FreeTime, day2Night, day1Session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, reused.Status);
        Assert.False(reused.Changed);
        Assert.Same(day2FreeTime, reused.Snapshot);
        Assert.Equal(day2Hash, reused.Snapshot.ComputeHash());
        Assert.Null(reused.Save);
        Assert.Null(reused.WriteAttempt);
        Assert.Null(day2Night.Pending);
        Assert.Null(day2Night.Confirmed);
        Assert.Equal(2, day2Night.Day);

        // Fresh Day 2 session still stages Day 3 normally.
        var day2Session = AsleepSolo(60.0);
        var day2Accepted = SleepFlowCommit.AcceptSleep(day2FreeTime, day2Night, day2Session, new[] { 60.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, day2Accepted.Status);
        Assert.NotNull(day2Night.Pending);
        Assert.Equal(3, day2Night.Pending!.Day);
    }

    [Fact]
    public void FailedSessionA_AfterSessionBConfirmed_CannotBeReusedInDay2()
    {
        var day1FreeTime = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(day1FreeTime.Day, isCoop: false);

        // Session A is accepted on Day 1, then fails write.
        var sessionA = AsleepSolo(75.0);
        var acceptedA = SleepFlowCommit.AcceptSleep(day1FreeTime, night, sessionA, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, acceptedA.Status);
        var failedA = SleepFlowCommit.CompleteWrite(acceptedA.Snapshot, night, acceptedA.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failedA.Status);

        // Session B is accepted on Day 1 and confirms Day 2.
        var sessionB = AsleepSolo(70.0);
        var acceptedB = SleepFlowCommit.AcceptSleep(failedA.Snapshot, night, sessionB, new[] { 70.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, acceptedB.Status);
        var confirmedB = SleepFlowCommit.CompleteWrite(acceptedB.Snapshot, night, acceptedB.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmedB.Status);
        NightSave confirmedSave = night.Confirmed!;

        var day2FreeTime = AdvanceToFreeTime(confirmedB.Snapshot);
        ulong day2Hash = day2FreeTime.ComputeHash();

        // Replaying Day 1's failed Session A in Day 2 FreeTime must be rejected as Duplicate.
        var reusedA = SleepFlowCommit.AcceptSleep(day2FreeTime, night, sessionA, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, reusedA.Status);
        Assert.False(reusedA.Changed);
        Assert.Same(day2FreeTime, reusedA.Snapshot);
        Assert.Equal(day2Hash, reusedA.Snapshot.ComputeHash());
        Assert.Null(reusedA.Save);
        Assert.Null(reusedA.WriteAttempt);
        Assert.Null(night.Pending);
        Assert.Same(confirmedSave, night.Confirmed);
        Assert.Equal(2, night.Day);

        // Fresh Day 2 session still stages Day 3 normally.
        var sessionC = AsleepSolo(60.0);
        var acceptedC = SleepFlowCommit.AcceptSleep(day2FreeTime, night, sessionC, new[] { 60.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, acceptedC.Status);
        Assert.NotNull(night.Pending);
        Assert.Equal(3, night.Pending!.Day);
    }

    [Fact]
    public void LateWriteCallbackWithCollidingAttemptNumber_FromOldTransition_DoesNotConfirmNewNight()
    {
        var day1FreeTime = StageDayAt(DayPhase.FreeTime);
        var day1Night = new NightSaveTransition(day1FreeTime.Day, isCoop: false);
        var day1Session = AsleepSolo(75.0);

        var accepted1 = SleepFlowCommit.AcceptSleep(day1FreeTime, day1Night, day1Session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted1.Status);
        SleepWriteAttempt oldWrite = Assert.IsType<SleepWriteAttempt>(accepted1.WriteAttempt);
        Assert.Equal(1, oldWrite.Attempt);
        Assert.Equal(day1Night.Pending!.Attempt, oldWrite.Attempt);
        var confirmed1 = SleepFlowCommit.CompleteWrite(accepted1.Snapshot, day1Night, oldWrite, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed1.Status);

        var day2FreeTime = AdvanceToFreeTime(confirmed1.Snapshot);
        var day2Night = new NightSaveTransition(day2FreeTime.Day, isCoop: false);
        var day2Session = AsleepSolo(60.0);

        var accepted2 = SleepFlowCommit.AcceptSleep(day2FreeTime, day2Night, day2Session, new[] { 60.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted2.Status);
        SleepWriteAttempt currentWrite = Assert.IsType<SleepWriteAttempt>(accepted2.WriteAttempt);
        NightSave day3Pending = day2Night.Pending!;
        Assert.Equal(1, currentWrite.Attempt);
        Assert.Equal(1, day3Pending.Attempt);
        Assert.Equal(3, day3Pending.Day);
        Assert.NotEqual(oldWrite.OperationId, currentWrite.OperationId);
        Assert.NotEqual(oldWrite, currentWrite);
        ulong nightWriteHash = accepted2.Snapshot.ComputeHash();

        // Late callback carrying Attempt == 1 token from day1Night must NOT confirm day2Night's Day 3 write.
        var late = SleepFlowCommit.CompleteWrite(accepted2.Snapshot, day2Night, oldWrite, success: true);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, late.Status);
        Assert.False(late.Changed);
        Assert.Same(accepted2.Snapshot, late.Snapshot);
        Assert.Equal(nightWriteHash, late.Snapshot.ComputeHash());
        Assert.Null(late.Save);
        Assert.Same(day3Pending, day2Night.Pending);
        Assert.Null(day2Night.Confirmed);
        Assert.Equal(2, day2Night.Day);

        // Default unissued token must also be rejected as Duplicate.
        var defaultToken = SleepFlowCommit.CompleteWrite(accepted2.Snapshot, day2Night, default(SleepWriteAttempt), success: true);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, defaultToken.Status);
        Assert.False(defaultToken.Changed);
        Assert.Same(accepted2.Snapshot, defaultToken.Snapshot);
        Assert.Equal(nightWriteHash, defaultToken.Snapshot.ComputeHash());
        Assert.Same(day3Pending, day2Night.Pending);
        Assert.Null(day2Night.Confirmed);

        // Matching currentWrite token confirms Day 3 normally.
        var confirmed2 = SleepFlowCommit.CompleteWrite(accepted2.Snapshot, day2Night, currentWrite, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed2.Status);
        Assert.True(confirmed2.Changed);
        Assert.Equal(3, confirmed2.Snapshot.Day);
        Assert.Equal(DayPhase.Feeding, confirmed2.Snapshot.Phase);
        Assert.Null(day2Night.Pending);
        Assert.Same(day3Pending, day2Night.Confirmed);
        Assert.Equal(3, day2Night.Day);
    }

    [Fact]
    public void OneHostRequestPerSnapshotAndSession_EvenAcrossTransitions()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var session = AsleepSolo();
        var night = new NightSaveTransition(flow.Day, false);
        var accepted = SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var other = new NightSaveTransition(flow.Day, false);
        foreach (var replay in new[] { (flow, session), (flow, AsleepSolo()), (StageDayAt(DayPhase.FreeTime), session) })
        {
            var duplicate = SleepFlowCommit.AcceptSleep(replay.Item1, other, replay.Item2, new[] { 75.0 });
            Assert.Equal(SleepFlowCommitStatus.Duplicate, duplicate.Status);
            Assert.Same(replay.Item1, duplicate.Snapshot);
            Assert.Null(other.Pending);
        }
        Assert.Same(accepted.Save, night.Pending);
        Assert.Null(night.Confirmed);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void RecreatedTransitionAfterFailure_RequiresNewTokenEvenForSameDay(bool staleSuccess)
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var session = AsleepSolo();
        var night = new NightSaveTransition(flow.Day, false);
        var first = SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var old = first.WriteAttempt!.Value;
        var failed = SleepFlowCommit.CompleteWrite(first.Snapshot, night, old, false);

        var replacement = new NightSaveTransition(flow.Day, false);
        var retry = SleepFlowCommit.AcceptSleep(failed.Snapshot, replacement, session, new[] { 75.0 });
        var current = retry.WriteAttempt!.Value;
        Assert.Equal(old.Attempt, current.Attempt);
        Assert.NotEqual(old, current);
        Assert.Equal(first.Save!.ComputeHash(), retry.Save!.ComputeHash());
        Assert.False(SleepFlowCommit.CompleteWrite(retry.Snapshot, replacement, old, staleSuccess).Changed);
        Assert.False(SleepFlowCommit.CompleteWrite(first.Snapshot, replacement, current, staleSuccess).Changed);
        Assert.Same(retry.Save, replacement.Pending);
        Assert.Null(replacement.Confirmed);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            SleepFlowCommit.CompleteWrite(retry.Snapshot, replacement, current, true).Status);
    }

    [Fact]
    public void ReturningToOriginalTransitionAfterReplacement_RejectsReplacementToken()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var original = new NightSaveTransition(flow.Day, false);
        var replacement = new NightSaveTransition(flow.Day, false);
        var session = AsleepSolo();
        SleepWriteAttempt previous = default;
        foreach (var night in new[] { original, replacement, replacement })
        {
            var staged = SleepFlowCommit.AcceptSleep(flow, night, session, new[] { 75.0 });
            previous = staged.WriteAttempt!.Value;
            var failed = SleepFlowCommit.CompleteWrite(staged.Snapshot, night, previous, false);
            Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
            flow = failed.Snapshot;
        }

        var retry = SleepFlowCommit.AcceptSleep(flow, original, session, new[] { 75.0 });
        Assert.Equal(2, retry.Save!.Attempt);
        Assert.False(SleepFlowCommit.CompleteWrite(retry.Snapshot, original, previous, true).Changed);
        Assert.Same(retry.Save, original.Pending);
        Assert.True(SleepFlowCommit.CompleteWrite(retry.Snapshot, original, retry.WriteAttempt!.Value, true).Changed);
    }

    [Fact]
    public void ExternalPendingWriteCannotBeConfirmedByAnUnrelatedFlow()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var writing = RunFlow.Apply(flow, RunFlowInput.SleepAccepted()).Snapshot;
        var night = new NightSaveTransition(flow.Day, false);
        Assert.True(night.TrySleep(UnlockTicks, new[] { 75.0 }));
        var pending = night.Pending!;
        var result = SleepFlowCommit.CompleteWrite(writing, night, new SleepWriteAttempt(pending.Attempt, 0), true);
        Assert.False(result.Changed);
        Assert.Same(writing, result.Snapshot);
        Assert.Same(pending, night.Pending);
        Assert.Null(night.Confirmed);
    }

    private static RunFlowSnapshot AdvanceToFreeTime(RunFlowSnapshot feeding)
    {
        var current = feeding;
        foreach (DayPhase phase in new[] { DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning, DayPhase.FreeTime })
        {
            current = RunFlow.Apply(current, RunFlowInput.PhaseBoundary(phase)).Snapshot;
        }
        Assert.Equal(RunFlowState.StageDay, current.State);
        Assert.Equal(DayPhase.FreeTime, current.Phase);
        return current;
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public void SameDayForeignFlow_CannotCompleteWriteOrReuseFailedSession(int generation)
    {
        var night = new NightSaveTransition(1, false);
        var session = AsleepSolo();
        var fatigue = new[] { 75.0 };
        var first = SleepFlowCommit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, session, fatigue);
        var token = first.WriteAttempt!.Value;
        var foreign = StageDayAt(DayPhase.FreeTime, generation);
        var writing = RunFlow.Apply(foreign, RunFlowInput.SleepAccepted()).Snapshot;
        Assert.Equal(RunFlowState.NightWrite, writing.State);
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            SleepFlowCommit.CompleteWrite(writing, night, token, true).Status);
        Assert.Same(first.Save, night.Pending);

        var failed = SleepFlowCommit.CompleteWrite(first.Snapshot, night, token, false);
        var replacement = new NightSaveTransition(1, false);
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            SleepFlowCommit.AcceptSleep(foreign, replacement, session, fatigue).Status);
        Assert.Null(replacement.Pending);
        Assert.True(SleepFlowCommit.AcceptSleep(failed.Snapshot, replacement, session, fatigue).Changed);
    }

    [Fact]
    public void RetryRequiresOriginalFatigueValuesEvenIfCallerMutatedArray()
    {
        var night = new NightSaveTransition(1, false);
        var session = AsleepSolo();
        var fatigue = new[] { 75.0 };
        var first = SleepFlowCommit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, session, fatigue);
        var failed = SleepFlowCommit.CompleteWrite(first.Snapshot, night, first.WriteAttempt!.Value, false);
        var replacement = new NightSaveTransition(1, false);
        fatigue[0] = 74.0;
        foreach (var changed in new[] { fatigue, new[] { 75.0, 0.0 } })
        {
            var refused = SleepFlowCommit.AcceptSleep(failed.Snapshot, replacement, session, changed);
            Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
            Assert.Same(failed.Snapshot, refused.Snapshot);
            Assert.Null(replacement.Pending);
        }

        var retry = SleepFlowCommit.AcceptSleep(failed.Snapshot, replacement, session, new[] { 75.0 });
        Assert.Equal(first.Save!.ComputeHash(), retry.Save!.ComputeHash());
    }

    [Fact]
    public void NullArguments_Throw()
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(1, isCoop: false);
        var session = AsleepSolo();

        Assert.Throws<ArgumentNullException>(() => SleepFlowCommit.AcceptSleep(null!, night, session, new[] { 75.0 }));
        Assert.Throws<ArgumentNullException>(() => SleepFlowCommit.AcceptSleep(flow, null!, session, new[] { 75.0 }));
        Assert.Throws<ArgumentNullException>(() => SleepFlowCommit.AcceptSleep(flow, night, null!, new[] { 75.0 }));
        Assert.Throws<ArgumentNullException>(() => SleepFlowCommit.AcceptSleep(flow, night, session, null!));
        Assert.Throws<ArgumentNullException>(() => SleepFlowCommit.CompleteWrite(null!, night, default(SleepWriteAttempt), true));
        Assert.Throws<ArgumentNullException>(() => SleepFlowCommit.CompleteWrite(flow, null!, default(SleepWriteAttempt), true));
    }
}
