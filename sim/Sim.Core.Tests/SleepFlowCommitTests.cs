using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// R14-R17: deterministic per-run host pipeline for accepted sleep -> RunFlow(NightWrite) -> NightSaveTransition,
/// and write result -> RunFlow(SaveWritten | SaveFailed), supporting both SleepSession and
/// SleepEligibilityGate + HostDayClock (#1445 -> #1444).
/// </summary>
public class SleepFlowCommitTests
{
    private const long UnlockTicks = 15300;

    private static DayPhaseClock DefaultPhaseClock() =>
        new DayPhaseClock(
            SleepEligibilityGate.DefaultFeedingTicks,
            SleepEligibilityGate.DefaultInspectionTicks,
            SleepEligibilityGate.DefaultFreedomTicks,
            SleepEligibilityGate.DefaultCleaningTicks);

    private static SleepFlowCommitResult AcceptHost(SleepFlowCommit commit, HostDayClock clock,
        NightSaveTransition night, IReadOnlyList<double> fatigue, VoteSnapshot? vote = null) =>
        commit.AcceptSleep(clock, night, fatigue, vote, clock?.PendingSleepGateDecision?.Token);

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

    private static RunFlowSnapshot StageDayNumber(int targetDay, DayPhase targetPhase = DayPhase.FreeTime)
    {
        var s = StageDayAt(DayPhase.FreeTime);
        while (s.Day < targetDay)
        {
            s = RunFlow.Apply(s, RunFlowInput.SleepAccepted()).Snapshot;
            s = RunFlow.Apply(s, RunFlowInput.SaveWritten()).Snapshot;
            s = AdvanceToFreeTime(s);
        }
        Assert.Equal(targetDay, s.Day);
        Assert.Equal(targetPhase, s.Phase);
        return s;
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

    private static SleepSession AsleepSolo(double fatigue = 75.0)
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Solo, UnlockTicks);
        session.AddPig(0, isNpc: false, fatigue);
        Assert.Equal(SleepActionResult.Slept, session.LieDown(0));
        Assert.Equal(SleepSessionStatus.Asleep, session.Status);
        return session;
    }

    private static (SleepSession Session, VoteSnapshot Vote) AsleepCoopWithMatchingVote(
        double p0Fatigue = 75.0, double p1Fatigue = 50.0, bool p1VotesYes = false)
    {
        var session = SleepSession.CreateDefault(SleepSessionMode.Online, UnlockTicks);
        session.AddPig(0, isNpc: false, p0Fatigue);
        session.AddPig(1, isNpc: false, p1Fatigue);
        Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(0));
        if (p1VotesYes)
            Assert.Equal(SleepActionResult.VoteRecorded, session.LieDown(1));
        for (int i = 0; i < 5000 && session.Status != SleepSessionStatus.Asleep; i++) session.Step();
        Assert.Equal(SleepSessionStatus.Asleep, session.Status);

        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, NightSaveTransition.SleepVoteTarget)));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        long ticks;
        if (p1VotesYes)
        {
            Assert.True(vote.CastVote(1, VoteChoice.Yes));
            ticks = CoopVoteSession.UnanimousCountdownTicks;
        }
        else
        {
            ticks = CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks;
        }

        VoteSnapshot passed = vote.Step(ticks);
        Assert.Equal(VoteStatus.Passed, passed.Status);
        Assert.Equal(session.YesCount, passed.YesCount);
        Assert.Equal(session.VotingPoolCount, passed.VotingPoolCount);
        return (session, passed);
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
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(1, false, recovery: 0);
        var refused = commit.AcceptSleep(flow, night, AsleepSolo(), new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.False(refused.Changed);
        Assert.Null(night.Pending);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void StageChangeRejectsStaleWriteWithSameLocalNumber(bool success)
    {
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, false);
        var first = commit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, AsleepSolo(), new[] { 75.0 });
        var old = first.WriteAttempt!.Value;
        var failed = commit.CompleteWrite(first.Snapshot, night, old, false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
        var next = RunFlow.Apply(failed.Snapshot, RunFlowInput.StageTransition(true)).Snapshot;
        Assert.Equal(2, next.Stage);
        var replacement = new NightSaveTransition(1, false);
        var second = commit.AcceptSleep(next, replacement, AsleepSolo(), new[] { 75.0 });
        var current = second.WriteAttempt!.Value;
        Assert.Equal(old.Attempt, current.Attempt);
        Assert.NotEqual(old.OperationId, current.OperationId);
        var hash = second.Snapshot.ComputeHash();
        var stale = commit.CompleteWrite(second.Snapshot, replacement, old, success);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, stale.Status);
        Assert.Same(second.Snapshot, stale.Snapshot);
        Assert.Equal(hash, stale.Snapshot.ComputeHash());
        Assert.Same(second.Save, replacement.Pending);
        Assert.Null(replacement.Confirmed);
        var confirmed = commit.CompleteWrite(second.Snapshot, replacement, current, true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        var repeatConfirm = commit.CompleteWrite(second.Snapshot, replacement, current, true);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, repeatConfirm.Status);
        Assert.False(repeatConfirm.Changed);
    }

    [Fact]
    public void RetryRejectsChangedRecoveryWithoutConsumingTheRequest()
    {
        var commit = new SleepFlowCommit();
        var session = AsleepSolo();
        var night = new NightSaveTransition(1, false);
        var first = commit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, session, new[] { 75.0 });
        var failed = commit.CompleteWrite(first.Snapshot, night, first.WriteAttempt!.Value, false);
        var changed = new NightSaveTransition(1, false, recovery: 0);
        var refused = commit.AcceptSleep(failed.Snapshot, changed, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Same(failed.Snapshot, refused.Snapshot);
        Assert.Null(changed.Pending);

        var replacement = new NightSaveTransition(1, false);
        var retry = commit.AcceptSleep(failed.Snapshot, replacement, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retry.Status);
        Assert.Equal(first.Save!.ComputeHash(), retry.Save!.ComputeHash());
        Assert.Equal(15.0, retry.Save.Fatigue[0]);
        Assert.Equal(session.GetFatigue(0), retry.Save.Fatigue[0]);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            commit.CompleteWrite(retry.Snapshot, replacement, retry.WriteAttempt!.Value, true).Status);
    }

    [Fact]
    public void AllowedMomentAndAcceptedSleep_MoveToNightWrite_WithoutConfirmingNextDay()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);

        var result = commit.AcceptSleep(flow, night, session, new[] { 75.0 });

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

        Assert.Null(night.Confirmed);
        Assert.Equal(1, night.Day);
        Assert.Equal(1, result.Snapshot.Day);
    }

    [Fact]
    public void SleepBeforeCleaningOrWithoutAcceptedSleep_IsRejectedWithoutStagingOrStateChange()
    {
        var commit = new SleepFlowCommit();
        var cleaning = StageDayAt(DayPhase.Cleaning);
        var night = new NightSaveTransition(cleaning.Day, isCoop: false);
        var session = AsleepSolo(75.0);

        var early = commit.AcceptSleep(cleaning, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, early.Status);
        Assert.False(early.Changed);
        Assert.Same(cleaning, early.Snapshot);
        Assert.Equal(RunFlowRejection.SleepBeforeCleaningEnds, early.Step!.Value.Rejection);
        Assert.Null(night.Pending);
        Assert.Null(early.Save);

        var freeTime = StageDayAt(DayPhase.FreeTime);
        var awake = SleepSession.CreateDefault(SleepSessionMode.Solo, UnlockTicks);
        awake.AddPig(0, isNpc: false, 75.0);
        var notAccepted = commit.AcceptSleep(freeTime, night, awake, new[] { 75.0 });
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
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);
        var accepted = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var attempt = accepted.WriteAttempt!.Value;

        var written = commit.CompleteWrite(accepted.Snapshot, night, attempt, success: true);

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
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);
        long sleepTicks = session.ElapsedDayTicks;
        var accepted = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var firstAttempt = accepted.WriteAttempt!.Value;

        var failed = commit.CompleteWrite(accepted.Snapshot, night, firstAttempt, success: false);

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

        var retried = commit.AcceptSleep(failed.Snapshot, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retried.Status);
        Assert.Equal(RunFlowState.NightWrite, retried.Snapshot.State);
        Assert.Equal(1, retried.Snapshot.Day);
        var secondAttempt = retried.WriteAttempt!.Value;
        Assert.Equal(firstAttempt.Attempt + 1, secondAttempt.Attempt);
        Assert.Equal(2, night.Pending!.Day);
        Assert.Equal(sleepTicks, session.ElapsedDayTicks);

        var stale = commit.CompleteWrite(retried.Snapshot, night, firstAttempt, success: true);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, stale.Status);
        Assert.False(stale.Changed);
        Assert.Same(retried.Snapshot, stale.Snapshot);
        Assert.NotNull(night.Pending);
        Assert.Null(night.Confirmed);

        var written = commit.CompleteWrite(retried.Snapshot, night, secondAttempt, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, written.Status);
        Assert.Equal(2, written.Snapshot.Day);
        Assert.Equal(RunFlowState.StageDay, written.Snapshot.State);
        Assert.Equal(15.0, night.Confirmed!.Fatigue[0]);
        Assert.Equal(sleepTicks, session.ElapsedDayTicks);
    }

    [Fact]
    public void DuplicateAndLateEvents_KeepStateAndHash_AndReplayIsDeterministic()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);
        var accepted = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        ulong acceptedHash = accepted.Snapshot.ComputeHash();
        NightSave pending = night.Pending!;

        var repeatedSleep = commit.AcceptSleep(accepted.Snapshot, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, repeatedSleep.Status);
        Assert.False(repeatedSleep.Changed);
        Assert.Same(accepted.Snapshot, repeatedSleep.Snapshot);
        Assert.Equal(acceptedHash, repeatedSleep.Snapshot.ComputeHash());
        Assert.Same(pending, night.Pending);
        Assert.Equal(pending.Attempt, night.Pending!.Attempt);

        var written = commit.CompleteWrite(accepted.Snapshot, night, accepted.WriteAttempt!.Value, success: true);
        ulong writtenHash = written.Snapshot.ComputeHash();
        NightSave confirmed = night.Confirmed!;

        var lateSleep = commit.AcceptSleep(written.Snapshot, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, lateSleep.Status);
        Assert.False(lateSleep.Changed);
        Assert.Same(written.Snapshot, lateSleep.Snapshot);
        Assert.Equal(writtenHash, lateSleep.Snapshot.ComputeHash());

        var lateWritten = commit.CompleteWrite(written.Snapshot, night, accepted.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.Rejected, lateWritten.Status);
        Assert.False(lateWritten.Changed);
        Assert.Same(written.Snapshot, lateWritten.Snapshot);
        Assert.Equal(writtenHash, lateWritten.Snapshot.ComputeHash());

        var lateFailed = commit.CompleteWrite(written.Snapshot, night, accepted.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.Rejected, lateFailed.Status);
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
        Assert.Equal(first.OperationId, second.OperationId);
        Assert.Equal(2, first.Attempt);
        Assert.Equal(2, first.OperationId);
        Assert.Equal(RunFlowState.StageDay, first.Flow.State);
        Assert.Equal(2, first.Flow.Day);
        Assert.Equal(DayPhase.Feeding, first.Flow.Phase);
    }

    private static (RunFlowSnapshot Flow, ulong SaveHash, long Attempt, long OperationId) Replay()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(1, isCoop: false);
        var session = AsleepSolo(75.0);

        var accepted = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var failed = commit.CompleteWrite(accepted.Snapshot, night, accepted.WriteAttempt!.Value, success: false);
        var retried = commit.AcceptSleep(failed.Snapshot, night, session, new[] { 75.0 });
        var written = commit.CompleteWrite(retried.Snapshot, night, retried.WriteAttempt!.Value, success: true);

        return (written.Snapshot, night.Confirmed!.ComputeHash(), night.Confirmed.Attempt, retried.WriteAttempt!.Value.OperationId);
    }

    [Fact]
    public void CoopSleep_RequiresPassedSleepVote_AndRecoversAllParticipants()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var (session, passed) = AsleepCoopWithMatchingVote(75.0, 50.0, p1VotesYes: false);

        var soloNight = new NightSaveTransition(flow.Day, isCoop: false);
        var wrongMode = commit.AcceptSleep(flow, soloNight, session, new[] { 75.0, 50.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, wrongMode.Status);
        Assert.Null(soloNight.Pending);

        var noVoteNight = new NightSaveTransition(flow.Day, isCoop: true);
        var withoutVote = commit.AcceptSleep(flow, noVoteNight, session, new[] { 75.0, 50.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, withoutVote.Status);
        Assert.Same(flow, withoutVote.Snapshot);
        Assert.Null(noVoteNight.Pending);

        var night = new NightSaveTransition(flow.Day, isCoop: true);
        var otherVote = new CoopVoteSession();
        otherVote.SetParticipant(0, isNpc: false);
        Assert.True(otherVote.TryStartVote(new VoteProposal(VoteCategory.StageTransition, NightSaveTransition.SleepVoteTarget)));
        Assert.True(otherVote.CastVote(0, VoteChoice.Yes));
        var unrelated = otherVote.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, unrelated.Status);
        var rejectedOther = commit.AcceptSleep(flow, night, session, new[] { 75.0, 50.0 }, unrelated);
        Assert.Equal(SleepFlowCommitStatus.Rejected, rejectedOther.Status);
        Assert.Null(night.Pending);

        var accepted = commit.AcceptSleep(flow, night, session, new[] { 75.0, 50.0 }, passed);

        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted.Status);
        Assert.Equal(RunFlowState.NightWrite, accepted.Snapshot.State);
        Assert.Equal(new[] { 15.0, 0.0 }, night.Pending!.Fatigue);
        Assert.Equal(session.GetFatigue(0), night.Pending.Fatigue[0]);
        Assert.Equal(session.GetFatigue(1), night.Pending.Fatigue[1]);
    }

    [Fact]
    public void CoopRetry_RejectsDifferentVoteWithoutConsumingRetryState()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var (session, passed) = AsleepCoopWithMatchingVote(75.0, 50.0, p1VotesYes: true);

        var night = new NightSaveTransition(flow.Day, isCoop: true);
        var accepted = commit.AcceptSleep(flow, night, session, new[] { 75.0, 50.0 }, passed);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted.Status);
        var failed = commit.CompleteWrite(accepted.Snapshot, night, accepted.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);

        // Same counts, different OpenedAtTick -> foreign vote must be rejected on retry.
        var foreignSession = new CoopVoteSession();
        foreignSession.SetParticipant(0, isNpc: false);
        foreignSession.SetParticipant(1, isNpc: false);
        foreignSession.Step(10);
        Assert.True(foreignSession.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, NightSaveTransition.SleepVoteTarget)));
        Assert.True(foreignSession.CastVote(0, VoteChoice.Yes));
        Assert.True(foreignSession.CastVote(1, VoteChoice.Yes));
        var foreignVote = foreignSession.Step(10 + CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(passed.YesCount, foreignVote.YesCount);
        Assert.Equal(passed.VotingPoolCount, foreignVote.VotingPoolCount);
        Assert.NotEqual(passed.OpenedAtTick, foreignVote.OpenedAtTick);

        var rejected = commit.AcceptSleep(failed.Snapshot, night, session, new[] { 75.0, 50.0 }, foreignVote);
        Assert.Equal(SleepFlowCommitStatus.Rejected, rejected.Status);
        Assert.Null(night.Pending);

        var retried = commit.AcceptSleep(failed.Snapshot, night, session, new[] { 75.0, 50.0 }, passed);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retried.Status);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            commit.CompleteWrite(retried.Snapshot, night, retried.WriteAttempt!.Value, success: true).Status);
    }

    [Fact]
    public void ReusedSessionInNextDayFreeTime_IsRejectedWithoutNewWrite_AndFreshSessionSucceeds()
    {
        var commit = new SleepFlowCommit();
        var day1FreeTime = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(day1FreeTime.Day, isCoop: false);
        var day1Session = AsleepSolo(75.0);

        var accepted = commit.AcceptSleep(day1FreeTime, night, day1Session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted.Status);
        var confirmed = commit.CompleteWrite(accepted.Snapshot, night, accepted.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(2, confirmed.Snapshot.Day);
        Assert.Equal(2, night.Day);

        var day2FreeTime = AdvanceToFreeTime(confirmed.Snapshot);
        ulong day2Hash = day2FreeTime.ComputeHash();
        NightSave confirmedSave = night.Confirmed!;

        var reused = commit.AcceptSleep(day2FreeTime, night, day1Session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, reused.Status);
        Assert.False(reused.Changed);
        Assert.Same(day2FreeTime, reused.Snapshot);
        Assert.Equal(day2Hash, reused.Snapshot.ComputeHash());
        Assert.Null(reused.Save);
        Assert.Null(night.Pending);
        Assert.Same(confirmedSave, night.Confirmed);
        Assert.Equal(2, night.Day);

        var day2Session = AsleepSolo(60.0);
        var day2Accepted = commit.AcceptSleep(day2FreeTime, night, day2Session, new[] { 60.0 });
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
        var commit = new SleepFlowCommit();
        var day2FreeTime = StageDayNumber(2);
        var staleNight = new NightSaveTransition(day: 1, isCoop: false);
        var session = AsleepSolo(75.0);
        ulong day2Hash = day2FreeTime.ComputeHash();

        var rejectedAccept = commit.AcceptSleep(day2FreeTime, staleNight, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, rejectedAccept.Status);
        Assert.False(rejectedAccept.Changed);
        Assert.Same(day2FreeTime, rejectedAccept.Snapshot);
        Assert.Equal(day2Hash, rejectedAccept.Snapshot.ComputeHash());
        Assert.Null(rejectedAccept.Save);
        Assert.Null(staleNight.Pending);
        Assert.Null(staleNight.Confirmed);
        Assert.Equal(1, staleNight.Day);

        var day2NightWrite = RunFlow.Apply(day2FreeTime, RunFlowInput.SleepAccepted()).Snapshot;
        Assert.Equal(RunFlowState.NightWrite, day2NightWrite.State);
        Assert.Equal(2, day2NightWrite.Day);
        Assert.True(staleNight.TrySleep(session.ElapsedDayTicks, new[] { 75.0 }));
        Assert.Equal(2, staleNight.Pending!.Day);
        ulong nightWriteHash = day2NightWrite.ComputeHash();

        var rejectedCommit = commit.CompleteWrite(day2NightWrite, staleNight, new SleepWriteAttempt(staleNight.Pending, 0), success: true);
        Assert.Equal(SleepFlowCommitStatus.Rejected, rejectedCommit.Status);
        Assert.False(rejectedCommit.Changed);
        Assert.Same(day2NightWrite, rejectedCommit.Snapshot);
        Assert.Equal(nightWriteHash, rejectedCommit.Snapshot.ComputeHash());
        Assert.Null(rejectedCommit.Save);
        Assert.NotNull(staleNight.Pending);
        Assert.Null(staleNight.Confirmed);
        Assert.Equal(1, staleNight.Day);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void ReusedSessionWithRecreatedTransitionInDay2_IsRejectedWithoutNewWrite(bool recreateCommit)
    {
        var commit = new SleepFlowCommit();
        var day1FreeTime = StageDayAt(DayPhase.FreeTime);
        var day1Night = new NightSaveTransition(day1FreeTime.Day, isCoop: false);
        var day1Session = AsleepSolo(75.0);

        var accepted = commit.AcceptSleep(day1FreeTime, day1Night, day1Session, new[] { 75.0 });
        var confirmed = commit.CompleteWrite(accepted.Snapshot, day1Night, accepted.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);

        var day2FreeTime = AdvanceToFreeTime(confirmed.Snapshot);
        ulong day2Hash = day2FreeTime.ComputeHash();

        var day2Night = new NightSaveTransition(day2FreeTime.Day, isCoop: false);
        if (recreateCommit) commit = new SleepFlowCommit();
        var reused = commit.AcceptSleep(day2FreeTime, day2Night, day1Session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, reused.Status);
        Assert.False(reused.Changed);
        Assert.Same(day2FreeTime, reused.Snapshot);
        Assert.Equal(day2Hash, reused.Snapshot.ComputeHash());
        Assert.Null(reused.Save);
        Assert.Null(reused.WriteAttempt);
        Assert.Null(day2Night.Pending);
        Assert.Null(day2Night.Confirmed);

        var day2Session = AsleepSolo(60.0);
        var day2Accepted = commit.AcceptSleep(day2FreeTime, day2Night, day2Session, new[] { 60.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, day2Accepted.Status);
        Assert.NotNull(day2Night.Pending);
        Assert.Equal(3, day2Night.Pending!.Day);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void FailedSessionA_AfterSessionBConfirmed_CannotBeReusedInDay2(bool recreateCommit)
    {
        var commit = new SleepFlowCommit();
        var day1FreeTime = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(day1FreeTime.Day, isCoop: false);

        var sessionA = AsleepSolo(75.0);
        var acceptedA = commit.AcceptSleep(day1FreeTime, night, sessionA, new[] { 75.0 });
        var failedA = commit.CompleteWrite(acceptedA.Snapshot, night, acceptedA.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failedA.Status);

        var sessionB = AsleepSolo(70.0);
        var acceptedB = commit.AcceptSleep(failedA.Snapshot, night, sessionB, new[] { 70.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, acceptedB.Status);
        var confirmedB = commit.CompleteWrite(acceptedB.Snapshot, night, acceptedB.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmedB.Status);
        NightSave confirmedSave = night.Confirmed!;

        var day2FreeTime = AdvanceToFreeTime(confirmedB.Snapshot);
        ulong day2Hash = day2FreeTime.ComputeHash();

        if (recreateCommit) commit = new SleepFlowCommit();
        var reusedA = commit.AcceptSleep(day2FreeTime, night, sessionA, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, reusedA.Status);
        Assert.False(reusedA.Changed);
        Assert.Same(day2FreeTime, reusedA.Snapshot);
        Assert.Equal(day2Hash, reusedA.Snapshot.ComputeHash());
        Assert.Null(night.Pending);
        Assert.Same(confirmedSave, night.Confirmed);
        Assert.Equal(2, night.Day);

        var sessionC = AsleepSolo(60.0);
        var acceptedC = commit.AcceptSleep(day2FreeTime, night, sessionC, new[] { 60.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, acceptedC.Status);
        Assert.NotNull(night.Pending);
        Assert.Equal(3, night.Pending!.Day);
    }

    [Fact]
    public void LateWriteCallbackWithCollidingAttemptNumber_FromOldTransition_DoesNotConfirmNewNight()
    {
        var commit = new SleepFlowCommit();
        var day1FreeTime = StageDayAt(DayPhase.FreeTime);
        var day1Night = new NightSaveTransition(day1FreeTime.Day, isCoop: false);
        var day1Session = AsleepSolo(75.0);

        var accepted1 = commit.AcceptSleep(day1FreeTime, day1Night, day1Session, new[] { 75.0 });
        SleepWriteAttempt oldWrite = Assert.IsType<SleepWriteAttempt>(accepted1.WriteAttempt);
        Assert.Equal(1, oldWrite.Attempt);
        var confirmed1 = commit.CompleteWrite(accepted1.Snapshot, day1Night, oldWrite, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed1.Status);

        var day2FreeTime = AdvanceToFreeTime(confirmed1.Snapshot);
        var day2Night = new NightSaveTransition(day2FreeTime.Day, isCoop: false);
        var day2Session = AsleepSolo(60.0);

        var accepted2 = commit.AcceptSleep(day2FreeTime, day2Night, day2Session, new[] { 60.0 });
        SleepWriteAttempt currentWrite = Assert.IsType<SleepWriteAttempt>(accepted2.WriteAttempt);
        NightSave day3Pending = day2Night.Pending!;
        Assert.Equal(1, currentWrite.Attempt);
        Assert.NotEqual(oldWrite.OperationId, currentWrite.OperationId);
        Assert.NotEqual(oldWrite, currentWrite);
        ulong nightWriteHash = accepted2.Snapshot.ComputeHash();

        var late = commit.CompleteWrite(accepted2.Snapshot, day2Night, oldWrite, success: true);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, late.Status);
        Assert.False(late.Changed);
        Assert.Same(accepted2.Snapshot, late.Snapshot);
        Assert.Equal(nightWriteHash, late.Snapshot.ComputeHash());
        Assert.Same(day3Pending, day2Night.Pending);
        Assert.Null(day2Night.Confirmed);

        var defaultToken = commit.CompleteWrite(accepted2.Snapshot, day2Night, default(SleepWriteAttempt), success: true);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, defaultToken.Status);
        Assert.Same(day3Pending, day2Night.Pending);
        Assert.Null(day2Night.Confirmed);

        var confirmed2 = commit.CompleteWrite(accepted2.Snapshot, day2Night, currentWrite, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed2.Status);
        Assert.Equal(3, confirmed2.Snapshot.Day);
        Assert.Equal(DayPhase.Feeding, confirmed2.Snapshot.Phase);
        Assert.Null(day2Night.Pending);
        Assert.Same(day3Pending, day2Night.Confirmed);
        Assert.Equal(3, day2Night.Day);
    }

    [Fact]
    public void OneHostRequestPerSnapshotAndSession_EvenAcrossTransitions()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var session = AsleepSolo();
        var night = new NightSaveTransition(flow.Day, false);
        var accepted = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var other = new NightSaveTransition(flow.Day, false);
        foreach (var replay in new[] { (flow, session), (flow, AsleepSolo()), (StageDayAt(DayPhase.FreeTime), session) })
        {
            var duplicate = commit.AcceptSleep(replay.Item1, other, replay.Item2, new[] { 75.0 });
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
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var session = AsleepSolo();
        var night = new NightSaveTransition(flow.Day, false);
        var first = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        var old = first.WriteAttempt!.Value;
        var failed = commit.CompleteWrite(first.Snapshot, night, old, false);

        var replacement = new NightSaveTransition(flow.Day, false);
        var retry = commit.AcceptSleep(failed.Snapshot, replacement, session, new[] { 75.0 });
        var current = retry.WriteAttempt!.Value;
        Assert.Equal(old.Attempt, current.Attempt);
        Assert.NotEqual(old, current);
        Assert.Equal(first.Save!.ComputeHash(), retry.Save!.ComputeHash());
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            commit.CompleteWrite(retry.Snapshot, replacement, old, staleSuccess).Status);
        var foreignWrite = RunFlow.Apply(StageDayAt(DayPhase.FreeTime, generation: 2), RunFlowInput.SleepAccepted()).Snapshot;
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            commit.CompleteWrite(foreignWrite, replacement, current, staleSuccess).Status);
        Assert.Same(retry.Save, replacement.Pending);
        Assert.Null(replacement.Confirmed);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            commit.CompleteWrite(retry.Snapshot, replacement, current, true).Status);
    }

    [Fact]
    public void ReturningToOriginalTransitionAfterReplacement_RejectsReplacementToken()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var original = new NightSaveTransition(flow.Day, false);
        var replacement = new NightSaveTransition(flow.Day, false);
        var session = AsleepSolo();
        SleepWriteAttempt previous = default;
        foreach (var night in new[] { original, replacement, replacement })
        {
            var staged = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
            previous = staged.WriteAttempt!.Value;
            var failed = commit.CompleteWrite(staged.Snapshot, night, previous, false);
            Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
            flow = failed.Snapshot;
        }

        var retry = commit.AcceptSleep(flow, original, session, new[] { 75.0 });
        Assert.Equal(2, retry.Save!.Attempt);
        var stale = commit.CompleteWrite(retry.Snapshot, original, previous, true);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, stale.Status);
        Assert.Same(retry.Save, original.Pending);
        var confirmed = commit.CompleteWrite(retry.Snapshot, original, retry.WriteAttempt!.Value, true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
    }

    [Fact]
    public void ExternalPendingWriteCannotBeConfirmedByAnUnrelatedFlow()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var writing = RunFlow.Apply(flow, RunFlowInput.SleepAccepted()).Snapshot;
        var night = new NightSaveTransition(flow.Day, false);
        Assert.True(night.TrySleep(UnlockTicks, new[] { 75.0 }));
        var pending = night.Pending!;
        var result = commit.CompleteWrite(writing, night, new SleepWriteAttempt(pending, 0), true);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, result.Status);
        Assert.False(result.Changed);
        Assert.Same(writing, result.Snapshot);
        Assert.Same(pending, night.Pending);
        Assert.Null(night.Confirmed);
    }

    [Fact]
    public void SameDayForeignFlow_CannotCompleteWriteOrReuseFailedSession()
    {
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, false);
        var session = AsleepSolo();
        var fatigue = new[] { 75.0 };
        var first = commit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, session, fatigue);
        var token = first.WriteAttempt!.Value;

        // Foreign generation and foreign wariness (same day/phase, different serialized hash).
        var foreignGen = StageDayAt(DayPhase.FreeTime, generation: 2);
        var foreignGenWrite = RunFlow.Apply(foreignGen, RunFlowInput.SleepAccepted()).Snapshot;
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            commit.CompleteWrite(foreignGenWrite, night, token, true).Status);

        var withWariness = StageDayAt(DayPhase.FreeTime, generation: 1);
        withWariness = RunFlow.Apply(withWariness, RunFlowInput.FarmBoundaryCrossed()).Snapshot;
        withWariness = RunFlow.Apply(withWariness, RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Returned)).Snapshot;
        var foreignWarinessWrite = RunFlow.Apply(withWariness, RunFlowInput.SleepAccepted()).Snapshot;
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            commit.CompleteWrite(foreignWarinessWrite, night, token, true).Status);
        Assert.Same(first.Save, night.Pending);

        var failed = commit.CompleteWrite(first.Snapshot, night, token, false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
        var replacement = new NightSaveTransition(1, false);
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            commit.AcceptSleep(foreignGen, replacement, session, fatigue).Status);
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            commit.AcceptSleep(withWariness, replacement, session, fatigue).Status);
        Assert.Null(replacement.Pending);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested,
            commit.AcceptSleep(failed.Snapshot, replacement, session, fatigue).Status);
    }

    [Fact]
    public void RetryRequiresOriginalFatigueValuesEvenIfCallerMutatedArray()
    {
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, false);
        var session = AsleepSolo();
        var fatigue = new[] { 75.0 };
        var first = commit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, session, fatigue);
        var failed = commit.CompleteWrite(first.Snapshot, night, first.WriteAttempt!.Value, false);
        var replacement = new NightSaveTransition(1, false);
        fatigue[0] = 74.0;
        foreach (var changed in new[] { fatigue, new[] { 75.0, 0.0 } })
        {
            var refused = commit.AcceptSleep(failed.Snapshot, replacement, session, changed);
            Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
            Assert.Same(failed.Snapshot, refused.Snapshot);
            Assert.Null(replacement.Pending);
        }

        var retry = commit.AcceptSleep(failed.Snapshot, replacement, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retry.Status);
        Assert.Equal(first.Save!.ComputeHash(), retry.Save!.ComputeHash());
    }

    [Fact]
    public void CompleteWriteAndRetry_WorkAfterSnapshotSerializeDeserializeRoundTrip()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);

        var accepted = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted.Status);
        var writeRoundTrip = RunFlowSnapshot.Deserialize(accepted.Snapshot.Serialize());

        var failed = commit.CompleteWrite(writeRoundTrip, night, accepted.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
        var retryRoundTrip = RunFlowSnapshot.Deserialize(failed.Snapshot.Serialize());

        var retried = commit.AcceptSleep(retryRoundTrip, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retried.Status);
        var confirmRoundTrip = RunFlowSnapshot.Deserialize(retried.Snapshot.Serialize());

        var confirmed = commit.CompleteWrite(confirmRoundTrip, night, retried.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(2, confirmed.Snapshot.Day);
        Assert.Equal(DayPhase.Feeding, confirmed.Snapshot.Phase);
    }

    [Fact]
    public void AcceptSleep_RejectsAlreadyRecoveredFatigue_NoDoubleSubtraction()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        var session = AsleepSolo(75.0);

        var refused = commit.AcceptSleep(flow, night, session, new[] { 15.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.False(refused.Changed);
        Assert.Same(flow, refused.Snapshot);
        Assert.Null(night.Pending);

        // Correct pre-sleep fatigue still works afterward.
        var accepted = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted.Status);
        Assert.Equal(15.0, night.Pending!.Fatigue[0]);
    }

    [Fact]
    public void AcceptSleep_RejectsEmptyNaNInfinityOutOfRangeAndWrongCountFatigueWithoutThrowing()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var session = AsleepSolo(75.0);

        double[][] badInputs =
        {
            Array.Empty<double>(),
            new[] { double.NaN },
            new[] { double.PositiveInfinity },
            new[] { double.NegativeInfinity },
            new[] { -1.0 },
            new[] { PigFatigueModel.MaxFatigue + 1.0 },
            new[] { 75.0, 50.0 }
        };

        foreach (var bad in badInputs)
        {
            var night = new NightSaveTransition(flow.Day, isCoop: false);
            var refused = commit.AcceptSleep(flow, night, session, bad);
            Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
            Assert.Null(night.Pending);
        }
    }

    [Fact]
    public void AcceptSleep_RejectsAlreadyOccupiedNightPending()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var session = AsleepSolo(75.0);
        var night = new NightSaveTransition(flow.Day, isCoop: false);
        Assert.True(night.TrySleep(UnlockTicks, new[] { 75.0 }));
        var existingPending = night.Pending!;

        var refused = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.False(refused.Changed);
        Assert.Same(flow, refused.Snapshot);
        Assert.Same(existingPending, night.Pending);
    }

    [Fact]
    public void AcceptSleep_RejectsMismatchedDayPhaseClockBetweenSessionAndNight()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var session = AsleepSolo(75.0);
        var otherClock = new DayPhaseClock(10, 10, 10, 10);
        var night = new NightSaveTransition(flow.Day, isCoop: false, clock: otherClock);

        var refused = commit.AcceptSleep(flow, night, session, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Null(night.Pending);
    }

    [Fact]
    public void AcceptSleep_CoopRejectsMismatchedVoteCounts()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var (session, _) = AsleepCoopWithMatchingVote(75.0, 50.0, p1VotesYes: true);
        Assert.Equal(2, session.YesCount);

        var wrongVote = new CoopVoteSession();
        wrongVote.SetParticipant(0, isNpc: false);
        Assert.True(wrongVote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, NightSaveTransition.SleepVoteTarget)));
        Assert.True(wrongVote.CastVote(0, VoteChoice.Yes));
        VoteSnapshot oneYes = wrongVote.Step(CoopVoteSession.UnanimousCountdownTicks);

        var night = new NightSaveTransition(flow.Day, isCoop: true);
        var refused = commit.AcceptSleep(flow, night, session, new[] { 75.0, 50.0 }, oneYes);
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Null(night.Pending);
    }

    [Fact]
    public void Day179To180_Succeeds_AndDay180RejectsSleep()
    {
        var commit = new SleepFlowCommit();
        var day179 = StageDayNumber(179);
        var night = new NightSaveTransition(179, isCoop: false);
        var session179 = AsleepSolo(75.0);

        var accepted = commit.AcceptSleep(day179, night, session179, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, accepted.Status);
        var confirmed = commit.CompleteWrite(accepted.Snapshot, night, accepted.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(180, confirmed.Snapshot.Day);
        Assert.Equal(DayPhase.Feeding, confirmed.Snapshot.Phase);

        var day180 = AdvanceToFreeTime(confirmed.Snapshot);
        var session180 = AsleepSolo(75.0);
        var refused = commit.AcceptSleep(day180, night, session180, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Null(night.Pending);
        Assert.Equal(180, refused.Snapshot.Day);
    }

    [Fact]
    public void HostGateIntegration_Solo_SuccessResetsElapsedDayTicks_AndLateCallbackIsRejected()
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        gate.SetPlayer(0, isNpc: false);

        clock.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        Assert.Equal(UnlockTicks, clock.ElapsedDayTicks);
        Assert.Equal(DayPhase.FreeTime, clock.Phase);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.True(gate.TryConsumeSleepDecision(out VoteSnapshot? vote));
        Assert.Null(vote);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: clock.PhaseClock);

        // Already in NightWrite from SleepEligibilityGate: must NOT re-apply SleepAccepted.
        var staged = AcceptHost(commit, clock, night, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, staged.Status);
        Assert.Null(staged.Step);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);
        Assert.NotNull(night.Pending);
        Assert.Equal(2, night.Pending!.Day);
        Assert.Equal(15.0, night.Pending.Fatigue[0]);

        // Duplicate staging call on same NightWrite must return Duplicate.
        var dup = AcceptHost(commit, clock, night, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, dup.Status);
        Assert.Equal(1, night.Pending.Attempt);

        // Successful write calls HostDayClock.Apply(SaveWritten), resetting ElapsedDayTicks to 0.
        var confirmed = commit.CompleteWrite(clock, night, staged.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Equal(2, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(0, clock.ElapsedDayTicks);
        Assert.Equal(2, night.Day);
        Assert.NotNull(night.Confirmed);

        // Late callback on confirmed day is Rejected (not in NightWrite).
        var late = commit.CompleteWrite(clock, night, staged.WriteAttempt.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.Rejected, late.Status);
        Assert.Equal(0, clock.ElapsedDayTicks);
    }

    [Fact]
    public void HostGateIntegration_Coop_FailurePreservesTicks_RetryValidatesVoteAndFatigue_AndRestoreWorks()
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock);
        gate.SetPlayer(0, isNpc: false);
        gate.SetPlayer(1, isNpc: false);

        clock.Step(PlayMode.OnlineHost, overlayOpen: false, UnlockTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        clock.Step(PlayMode.OnlineHost, overlayOpen: false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepSessionStatus.Asleep, gate.Status);
        long sleepElapsedTicks = clock.ElapsedDayTicks;

        Assert.True(gate.TryConsumeSleepDecision(out VoteSnapshot? vote));
        Assert.True(vote.HasValue);
        Assert.Equal(VoteStatus.Passed, vote!.Value.Status);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(clock.Flow.Day, isCoop: true, clock: clock.PhaseClock);

        // Occupied pending save rejected without altering clock.
        var occupied = new NightSaveTransition(clock.Flow.Day, isCoop: true, clock: clock.PhaseClock);
        Assert.True(occupied.TrySleep(clock.ElapsedDayTicks, new[] { 75.0, 50.0 }, vote));
        Assert.Equal(SleepFlowCommitStatus.Rejected, AcceptHost(commit, clock, occupied, new[] { 75.0, 50.0 }, vote).Status);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);

        // Mismatched schedule rejected.
        var wrongClockNight = new NightSaveTransition(clock.Flow.Day, isCoop: true, clock: new DayPhaseClock(10, 10, 10, 10));
        Assert.Equal(SleepFlowCommitStatus.Rejected, AcceptHost(commit, clock, wrongClockNight, new[] { 75.0, 50.0 }, vote).Status);

        // Missing vote rejected.
        Assert.Equal(SleepFlowCommitStatus.Rejected, AcceptHost(commit, clock, night, new[] { 75.0, 50.0 }, null).Status);

        var staged = AcceptHost(commit, clock, night, new[] { 75.0, 50.0 }, vote);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, staged.Status);
        var firstAttempt = staged.WriteAttempt!.Value;

        // Fail write -> clock returns to StageDay(FreeTime), ElapsedDayTicks preserved.
        var failed = commit.CompleteWrite(clock, night, firstAttempt, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Equal(1, clock.Flow.Day);
        Assert.Equal(DayPhase.FreeTime, clock.Phase);
        Assert.Equal(sleepElapsedTicks, clock.ElapsedDayTicks);

        // Restore commit state from CaptureState snapshot.
        var restored = SleepFlowCommit.Restore(commit.CaptureState());

        // Retry with mutated fatigue or different vote rejected without losing retry state.
        Assert.Equal(SleepFlowCommitStatus.Rejected, AcceptHost(restored, clock, night, new[] { 70.0, 50.0 }, vote).Status);
        Assert.Equal(SleepFlowCommitStatus.Rejected, AcceptHost(restored, clock, night, new[] { 75.0, 50.0 }, null).Status);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);

        // Valid retry succeeds and moves clock back to NightWrite.
        var retried = AcceptHost(restored, clock, night, new[] { 75.0, 50.0 }, vote);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retried.Status);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);
        Assert.NotEqual(firstAttempt, retried.WriteAttempt!.Value);

        // Restore again while in-flight, verify old token is Duplicate and current confirms + resets ticks.
        var restoredMidWrite = SleepFlowCommit.Restore(restored.CaptureState());
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            restoredMidWrite.CompleteWrite(clock, night, firstAttempt, success: true).Status);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);

        var confirmed = restoredMidWrite.CompleteWrite(clock, night, retried.WriteAttempt.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(2, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(0, clock.ElapsedDayTicks);
        Assert.Equal(new[] { 15.0, 0.0 }, night.Confirmed!.Fatigue);
    }

    [Fact]
    public void HostGateIntegration_UnGatedStageDayWithoutPriorFailure_IsRejected()
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.FreeTime),
            initialElapsedDayTicks: UnlockTicks);
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: clock.PhaseClock);

        var refused = AcceptHost(commit, clock, night, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Null(night.Pending);
    }

    [Fact]
    public void HostGateNightWrite_SameOriginDifferentWariness_ReturnsDuplicateAndKeepsFirstActiveWrite()
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        clock.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        gate.SetPlayer(0, isNpc: false);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.True(gate.TryConsumeSleepDecision(out _));
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: clock.PhaseClock);
        var first = AcceptHost(commit, clock, night, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, first.Status);
        var firstPending = night.Pending!;
        var firstToken = first.WriteAttempt!.Value;

        // Same origin (gen=1, stage=1, day=1), different Wariness -> different flowKey hash.
        var withWariness = StageDayAt(DayPhase.FreeTime, generation: 1);
        withWariness = RunFlow.Apply(withWariness, RunFlowInput.FarmBoundaryCrossed()).Snapshot;
        withWariness = RunFlow.Apply(withWariness, RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Returned)).Snapshot;
        var otherClock = new HostDayClock(DefaultPhaseClock(), initialFlow: withWariness,
            initialElapsedDayTicks: UnlockTicks);
        var otherGate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, otherClock);
        otherGate.SetPlayer(0, isNpc: false);
        otherGate.AdvanceTo(otherClock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, otherGate.LieDown(0));
        Assert.True(otherGate.TryConsumeSleepDecision(out _));
        Assert.Equal(RunFlowState.NightWrite, otherClock.Flow.State);
        Assert.Equal(SleepRunOrigin.From(clock.Flow), SleepRunOrigin.From(otherClock.Flow));
        Assert.NotEqual(SleepFlowStateKey.From(clock.Flow), SleepFlowStateKey.From(otherClock.Flow));

        var otherNight = new NightSaveTransition(otherClock.Flow.Day, isCoop: false, clock: otherClock.PhaseClock);
        var duplicate = AcceptHost(commit, otherClock, otherNight, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, duplicate.Status);
        Assert.False(duplicate.Changed);
        Assert.Null(otherNight.Pending);

        // Original active write is intact and can still be confirmed.
        var confirmed = commit.CompleteWrite(clock, night, firstToken, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Same(firstPending, night.Confirmed);
    }

    [Fact]
    public void ActiveWriteInFlight_DifferentOrigin_IsRejectedWithoutOverwritingFirstWrite()
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        clock.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        gate.SetPlayer(0, isNpc: false);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.True(gate.TryConsumeSleepDecision(out _));

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: clock.PhaseClock);
        var first = AcceptHost(commit, clock, night, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, first.Status);
        var firstToken = first.WriteAttempt!.Value;
        var firstPending = night.Pending!;

        // Different origin (generation=2, day=1) via HostDayClock NightWrite must be Rejected.
        var gen2Clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.FreeTime, generation: 2),
            initialElapsedDayTicks: UnlockTicks);
        var gen2Gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, gen2Clock);
        gen2Gate.SetPlayer(0, isNpc: false);
        gen2Gate.AdvanceTo(gen2Clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gen2Gate.LieDown(0));
        Assert.True(gen2Gate.TryConsumeSleepDecision(out _));
        var gen2Night = new NightSaveTransition(gen2Clock.Flow.Day, isCoop: false, clock: gen2Clock.PhaseClock);

        var rejectedGate = AcceptHost(commit, gen2Clock, gen2Night, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, rejectedGate.Status);
        Assert.False(rejectedGate.Changed);
        Assert.Null(gen2Night.Pending);

        // Different origin (generation=2, day=1) via SleepSession must also be Rejected.
        var gen2Flow = StageDayAt(DayPhase.FreeTime, generation: 2);
        var gen2SessionNight = new NightSaveTransition(gen2Flow.Day, isCoop: false);
        var rejectedSession = commit.AcceptSleep(gen2Flow, gen2SessionNight, AsleepSolo(75.0), new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, rejectedSession.Status);
        Assert.False(rejectedSession.Changed);
        Assert.Null(gen2SessionNight.Pending);

        // Different origin (generation=2, day=1) via HostDayClock StageDay must also be Rejected.
        var gen2StageClock = new HostDayClock(DefaultPhaseClock(), initialFlow: gen2Flow,
            initialElapsedDayTicks: UnlockTicks);
        var gen2StageNight = new NightSaveTransition(gen2Flow.Day, isCoop: false, clock: gen2StageClock.PhaseClock);
        var rejectedStage = AcceptHost(commit, gen2StageClock, gen2StageNight, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, rejectedStage.Status);
        Assert.False(rejectedStage.Changed);
        Assert.Null(gen2StageNight.Pending);

        // Original write was not overwritten and still confirms cleanly.
        var confirmed = commit.CompleteWrite(clock, night, firstToken, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Same(firstPending, night.Confirmed);
    }

    [Fact]
    public void SessionPath_RestoreAfterSaveFailed_ValidatesRetryStateAndBlocksHostGateBypass()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var (session, passed) = AsleepCoopWithMatchingVote(75.0, 50.0, p1VotesYes: true);

        var night = new NightSaveTransition(flow.Day, isCoop: true);
        var first = commit.AcceptSleep(flow, night, session, new[] { 75.0, 50.0 }, passed);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, first.Status);

        // Restore while active write is in flight: same origin is Duplicate, different origin is Rejected.
        var restoredMidWrite = SleepFlowCommit.Restore(commit.CaptureState());
        var midWriteOther = new NightSaveTransition(flow.Day, isCoop: true);
        Assert.Equal(SleepFlowCommitStatus.Duplicate,
            restoredMidWrite.AcceptSleep(flow, midWriteOther, session, new[] { 75.0, 50.0 }, passed).Status);
        var midWriteGen2 = StageDayAt(DayPhase.FreeTime, generation: 2);
        var midWriteGen2Night = new NightSaveTransition(midWriteGen2.Day, isCoop: true);
        Assert.Equal(SleepFlowCommitStatus.Rejected,
            restoredMidWrite.AcceptSleep(midWriteGen2, midWriteGen2Night, session, new[] { 75.0, 50.0 }, passed).Status);

        var failed = commit.CompleteWrite(first.Snapshot, night, first.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);

        // Restoring after SaveFailed must preserve the failed decision and its retry constraints.
        var restored = SleepFlowCommit.Restore(commit.CaptureState());
        var replacement = new NightSaveTransition(flow.Day, isCoop: true);

        // Foreign Wariness (same origin, different flowKey hash) must be rejected.
        var withWariness = StageDayAt(DayPhase.FreeTime, generation: 1);
        withWariness = RunFlow.Apply(withWariness, RunFlowInput.FarmBoundaryCrossed()).Snapshot;
        withWariness = RunFlow.Apply(withWariness, RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Returned)).Snapshot;
        var wrongWariness = restored.AcceptSleep(withWariness, replacement, session, new[] { 75.0, 50.0 }, passed);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, wrongWariness.Status);
        Assert.False(wrongWariness.Changed);
        Assert.Null(replacement.Pending);

        // Foreign VoteSnapshot (same counts, different OpenedAtTick) must be rejected.
        var foreignVoteSession = new CoopVoteSession();
        foreignVoteSession.SetParticipant(0, isNpc: false);
        foreignVoteSession.SetParticipant(1, isNpc: false);
        foreignVoteSession.Step(10);
        Assert.True(foreignVoteSession.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, NightSaveTransition.SleepVoteTarget)));
        Assert.True(foreignVoteSession.CastVote(0, VoteChoice.Yes));
        Assert.True(foreignVoteSession.CastVote(1, VoteChoice.Yes));
        var foreignVote = foreignVoteSession.Step(10 + CoopVoteSession.UnanimousCountdownTicks);
        Assert.NotEqual(passed.OpenedAtTick, foreignVote.OpenedAtTick);

        var wrongVote = restored.AcceptSleep(failed.Snapshot, replacement, session, new[] { 75.0, 50.0 }, foreignVote);
        Assert.Equal(SleepFlowCommitStatus.Rejected, wrongVote.Status);
        Assert.False(wrongVote.Changed);
        Assert.Null(replacement.Pending);

        // Mutated fatigue must be rejected (even with a matching SleepSession).
        var mutatedSession = AsleepCoopWithMatchingVote(70.0, 50.0, p1VotesYes: true).Session;
        var wrongFatigue = restored.AcceptSleep(failed.Snapshot, replacement, mutatedSession, new[] { 70.0, 50.0 }, passed);
        Assert.Equal(SleepFlowCommitStatus.Rejected, wrongFatigue.Status);
        Assert.False(wrongFatigue.Changed);
        Assert.Null(replacement.Pending);

        // Exact retry succeeds and confirms.
        var retried = restored.AcceptSleep(failed.Snapshot, replacement, session, new[] { 75.0, 50.0 }, passed);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retried.Status);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            restored.CompleteWrite(retried.Snapshot, replacement, retried.WriteAttempt!.Value, success: true).Status);

        // HostGate retry state must not be bypassed through the SleepSession path.
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        clock.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        gate.SetPlayer(0, isNpc: false);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.True(gate.TryConsumeSleepDecision(out _));

        var hostCommit = new SleepFlowCommit();
        var hostNight = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: clock.PhaseClock);
        var hostStaged = AcceptHost(hostCommit, clock, hostNight, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, hostStaged.Status);
        var hostFailed = hostCommit.CompleteWrite(clock, hostNight, hostStaged.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, hostFailed.Status);

        var hostRestored = SleepFlowCommit.Restore(hostCommit.CaptureState());
        var bypassNight = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: clock.PhaseClock);
        var bypass = hostRestored.AcceptSleep(hostFailed.Snapshot, bypassNight, AsleepSolo(75.0), new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, bypass.Status);
        Assert.False(bypass.Changed);
        Assert.Null(bypassNight.Pending);
    }

    [Fact]
    public void CoopVote_WithVotingPoolSmallerThanYesCount_IsRejected()
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        clock.Step(PlayMode.OnlineHost, overlayOpen: false, UnlockTicks);
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock);
        gate.SetPlayer(0, isNpc: false);
        gate.SetPlayer(1, isNpc: false);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        clock.Step(PlayMode.OnlineHost, overlayOpen: false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.True(gate.TryConsumeSleepDecision(out _));
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);

        var invalidVote = new VoteSnapshot(
            VoteStatus.Passed,
            new VoteProposal(VoteCategory.IrreversibleSharedAction, NightSaveTransition.SleepVoteTarget),
            VoteCountdownMode.None,
            remainingCountdownTicks: 0,
            eligibleCount: 2,
            votingPoolCount: 1,
            yesCount: 2,
            noCount: 0,
            silentCount: 0,
            abstainedCount: 0,
            openedAtTick: 100);

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(clock.Flow.Day, isCoop: true, clock: clock.PhaseClock);
        var refused = AcceptHost(commit, clock, night, new[] { 75.0, 50.0 }, invalidVote);
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.False(refused.Changed);
        Assert.Null(night.Pending);
    }

    [Fact]
    public void RetryAfterSaveFailed_RejectsCoopToSoloDowngrade_OnHostDayClockAndSessionAfterRestore()
    {
        // 1) HostDayClock path: Coop retry attempted with isCoop: false -> Rejected.
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock);
        gate.SetPlayer(0, isNpc: false);
        gate.SetPlayer(1, isNpc: false);

        clock.Step(PlayMode.OnlineHost, overlayOpen: false, UnlockTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        clock.Step(PlayMode.OnlineHost, overlayOpen: false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.True(gate.TryConsumeSleepDecision(out VoteSnapshot? vote));
        Assert.True(vote.HasValue);

        var hostCommit = new SleepFlowCommit();
        var hostCoopNight = new NightSaveTransition(clock.Flow.Day, isCoop: true, clock: clock.PhaseClock);
        var hostStaged = AcceptHost(hostCommit, clock, hostCoopNight, new[] { 75.0, 50.0 }, vote);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, hostStaged.Status);

        var hostFailed = hostCommit.CompleteWrite(clock, hostCoopNight, hostStaged.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, hostFailed.Status);

        var hostSoloNight = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: clock.PhaseClock);
        var hostDowngrade = AcceptHost(hostCommit, clock, hostSoloNight, new[] { 75.0, 50.0 }, vote: null);
        Assert.Equal(SleepFlowCommitStatus.Rejected, hostDowngrade.Status);
        Assert.False(hostDowngrade.Changed);
        Assert.Null(hostSoloNight.Pending);

        // 2) SleepSession path after Restore: Coop retry attempted with Solo session (isCoop: false) -> Rejected.
        var flow = StageDayAt(DayPhase.FreeTime);
        var (coopSession, passed) = AsleepCoopWithMatchingVote(75.0, 50.0, p1VotesYes: true);
        var sessionCommit = new SleepFlowCommit();
        var sessionCoopNight = new NightSaveTransition(flow.Day, isCoop: true);
        var sessionStaged = sessionCommit.AcceptSleep(flow, sessionCoopNight, coopSession, new[] { 75.0, 50.0 }, passed);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, sessionStaged.Status);

        var sessionFailed = sessionCommit.CompleteWrite(sessionStaged.Snapshot, sessionCoopNight, sessionStaged.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, sessionFailed.Status);

        var restored = SleepFlowCommit.Restore(sessionCommit.CaptureState());
        var soloSession = AsleepSolo(75.0);
        var sessionSoloNight = new NightSaveTransition(flow.Day, isCoop: false);
        var sessionDowngrade = restored.AcceptSleep(sessionFailed.Snapshot, sessionSoloNight, soloSession, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, sessionDowngrade.Status);
        Assert.False(sessionDowngrade.Changed);
        Assert.Null(sessionSoloNight.Pending);
    }

    [Fact]
    public void FreshSessionB_WithoutRestore_DifferentWarinessSameOriginAfterSaveFailed_ReturnsDuplicate()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var sessionA = AsleepSolo(75.0);
        var nightA = new NightSaveTransition(flow.Day, isCoop: false);

        var first = commit.AcceptSleep(flow, nightA, sessionA, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, first.Status);
        var failed = commit.CompleteWrite(first.Snapshot, nightA, first.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);

        // Same origin (gen=1, stage=1, day=1), different Wariness -> different flowKey hash.
        var withWariness = StageDayAt(DayPhase.FreeTime, generation: 1);
        withWariness = RunFlow.Apply(withWariness, RunFlowInput.FarmBoundaryCrossed()).Snapshot;
        withWariness = RunFlow.Apply(withWariness, RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Returned)).Snapshot;
        Assert.Equal(SleepRunOrigin.From(failed.Snapshot), SleepRunOrigin.From(withWariness));
        Assert.NotEqual(SleepFlowStateKey.From(failed.Snapshot), SleepFlowStateKey.From(withWariness));

        var sessionB = AsleepSolo(75.0);
        var nightB = new NightSaveTransition(withWariness.Day, isCoop: false);
        var refused = commit.AcceptSleep(withWariness, nightB, sessionB, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, refused.Status);
        Assert.False(refused.Changed);
        Assert.Null(nightB.Pending);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void SupersededSessionCannotDisplaceOrReconfirmReplacement(bool completeB)
    {
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, false);
        var a = AsleepSolo();
        var first = commit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, a, new[] { 75.0 });
        var failed = commit.CompleteWrite(first.Snapshot, night, first.WriteAttempt!.Value, false);
        var b = commit.AcceptSleep(failed.Snapshot, night, AsleepSolo(70), new[] { 70.0 });
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, b.Status);
        if (completeB)
            Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
                commit.CompleteWrite(b.Snapshot, night, b.WriteAttempt!.Value, true).Status);

        var other = new NightSaveTransition(1, false);
        var stale = commit.AcceptSleep(failed.Snapshot, other, a, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Duplicate, stale.Status);
        Assert.Null(other.Pending);
        if (!completeB)
            Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
                commit.CompleteWrite(b.Snapshot, night, b.WriteAttempt!.Value, true).Status);
        Assert.Same(b.Save, night.Confirmed);
        Assert.Equal(10.0, Assert.Single(night.Confirmed!.Fatigue));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void OnlyLatestFailedSessionMayRetryEvenWithIdenticalInputs(bool restore)
    {
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, false);
        var a = AsleepSolo();
        var b = AsleepSolo();
        var fatigue = new[] { 75.0 };
        var flow = StageDayAt(DayPhase.FreeTime);
        foreach (var session in new[] { a, b })
        {
            var staged = commit.AcceptSleep(flow, night, session, fatigue);
            var failed = commit.CompleteWrite(staged.Snapshot, night, staged.WriteAttempt!.Value, false);
            Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
            flow = failed.Snapshot;
        }
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        Assert.Equal(SleepFlowCommitStatus.Duplicate, commit.AcceptSleep(flow, night, a, fatigue).Status);
        Assert.Null(night.Pending);
        var retry = commit.AcceptSleep(flow, night, b, fatigue);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            commit.CompleteWrite(retry.Snapshot, night, retry.WriteAttempt!.Value, true).Status);
    }

    [Theory]
    [InlineData(false, "mode")]
    [InlineData(true, "mode")]
    [InlineData(false, "vote")]
    [InlineData(true, "vote")]
    [InlineData(false, "fatigue")]
    [InlineData(true, "fatigue")]
    public void FreshSessionCannotChangeFailedCoopDecision(bool restore, string change)
    {
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, true);
        var (session, vote) = AsleepCoopWithMatchingVote(p1VotesYes: true);
        var fatigue = new[] { 75.0, 50.0 };
        var first = commit.AcceptSleep(StageDayAt(DayPhase.FreeTime), night, session, fatigue, vote);
        var failed = commit.CompleteWrite(first.Snapshot, night, first.WriteAttempt!.Value, false);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        var other = new NightSaveTransition(1, change != "mode");
        double value = change == "fatigue" ? 70.0 : 75.0;
        var refused = change == "mode"
            ? commit.AcceptSleep(failed.Snapshot, other, AsleepSolo(), new[] { 75.0 })
            : commit.AcceptSleep(failed.Snapshot, other,
                AsleepCoopWithMatchingVote(value, p1VotesYes: true).Session,
                new[] { value, 50.0 }, change == "vote" ? LaterVote(vote) : vote);
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Null(other.Pending);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested,
            commit.AcceptSleep(failed.Snapshot, night, session, fatigue, vote).Status);
    }

    private static VoteSnapshot LaterVote(VoteSnapshot v) =>
        new VoteSnapshot(v.Status, v.Proposal, v.CountdownMode, v.RemainingCountdownTicks,
            v.EligibleCount, v.VotingPoolCount, v.YesCount, v.NoCount, v.SilentCount,
            v.AbstainedCount, v.OpenedAtTick + 1);

    private static (HostDayClock Clock, VoteSnapshot Vote) OnlineNightWrite(bool unanimous = true)
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock);
        gate.SetPlayer(0, isNpc: false);
        gate.SetPlayer(1, isNpc: false);
        clock.Step(PlayMode.OnlineHost, false, UnlockTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(0));
        if (unanimous) Assert.Equal(SleepActionResult.VoteRecorded, gate.LieDown(1));
        clock.Step(PlayMode.OnlineHost, false, SleepEligibilityGate.DefaultUnanimousCountdownTicks +
            (unanimous ? 0 : SleepEligibilityGate.DefaultSilenceTicks));
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.True(gate.TryConsumeSleepDecision(out var vote));
        return (clock, vote!.Value);
    }

    [Theory]
    [InlineData(false, "mode")]
    [InlineData(true, "mode")]
    [InlineData(false, "vote")]
    [InlineData(true, "vote")]
    [InlineData(false, "fatigue")]
    [InlineData(true, "fatigue")]
    public void RetainedNightWriteCannotReplaceOpenHostRetry(bool restore, string change)
    {
        var (clock, vote) = OnlineNightWrite();
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, true);
        var fatigue = new[] { 75.0, 50.0 };
        var first = AcceptHost(commit, clock, night, fatigue, vote);
        var staleClock = new HostDayClock(clock.PhaseClock, initialFlow: first.Snapshot,
            initialElapsedDayTicks: clock.ElapsedDayTicks);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed,
            commit.CompleteWrite(clock, night, first.WriteAttempt!.Value, false).Status);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        var other = new NightSaveTransition(1, change != "mode");
        var refused = AcceptHost(commit, staleClock, other,
            change == "fatigue" ? new[] { 70.0, 50.0 } : fatigue,
            change == "mode" ? null : change == "vote" ? LaterVote(vote) : vote);
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Null(other.Pending);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, AcceptHost(commit, clock, night, fatigue, vote).Status);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void FreshGateAfterFailure(bool restore)
    {
        var commit = new SleepFlowCommit();
        var (clock, vote) = OnlineNightWrite();
        var night = new NightSaveTransition(1, true);
        var fatigue = new[] { 75.0, 50.0 };
        var first = AcceptHost(commit, clock, night, fatigue, vote);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed,
            commit.CompleteWrite(clock, night, first.WriteAttempt!.Value, false).Status);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        clock.Step(PlayMode.OnlineHost, true, 1);
        Assert.Equal(SleepFlowCommitStatus.Rejected, AcceptHost(commit, clock, night, fatigue, vote).Status);

        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock);
        gate.SetPlayer(0, isNpc: false);
        gate.SetPlayer(1, isNpc: false);
        gate.LieDown(0);
        gate.LieDown(1);
        clock.Step(PlayMode.OnlineHost, false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.True(gate.TryConsumeSleepDecision(out var later));
        Assert.True(later!.Value.OpenedAtTick > vote.OpenedAtTick);

        var next = AcceptHost(commit, clock, night, fatigue, later);
        Assert.True(next.Changed,
            $"vote {vote.OpenedAtTick}->{later.Value.OpenedAtTick}, status {next.Status}, host {clock.Flow.State}, pending={night.Pending != null}, active={commit.CaptureState().ActiveWrite != null}, retry={commit.CaptureState().RetryState != null}");
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, next.Status);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            commit.CompleteWrite(clock, night, next.WriteAttempt!.Value, true).Status);
        Assert.Equal(2, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(0, clock.ElapsedDayTicks);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void FreshSoloGateAfterFailure(bool restore)
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        gate.SetPlayer(0, isNpc: false);
        clock.Step(PlayMode.Solo, false, UnlockTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.True(gate.TryConsumeSleepDecision(out _));

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, isCoop: false, clock: clock.PhaseClock);
        var fatigue = new[] { 75.0 };
        var first = AcceptHost(commit, clock, night, fatigue);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed,
            commit.CompleteWrite(clock, night, first.WriteAttempt!.Value, false).Status);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        clock.Step(PlayMode.Solo, false, 1);
        Assert.Equal(SleepFlowCommitStatus.Rejected, AcceptHost(commit, clock, night, fatigue).Status);

        var freshGate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        freshGate.SetPlayer(0, isNpc: false);
        Assert.Equal(SleepActionResult.Slept, freshGate.LieDown(0));
        Assert.True(freshGate.TryConsumeSleepDecision(out var laterVote));
        Assert.Null(laterVote);

        var next = AcceptHost(commit, clock, night, fatigue);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, next.Status);
        Assert.Null(next.Step);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            commit.CompleteWrite(clock, night, next.WriteAttempt!.Value, true).Status);
        Assert.Equal(2, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(0, clock.ElapsedDayTicks);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void StaleDay1Vote_OnDay2NightWrite_IsRejectedWithoutChangingPendingOrHash_AndActualRosterConfirms(bool restore)
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(clock.Flow.Day, isCoop: true, clock: clock.PhaseClock);

        // Day 1: 2 players vote and confirm sleep.
        var gate1 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock);
        gate1.SetPlayer(0, isNpc: false);
        gate1.SetPlayer(1, isNpc: false);
        clock.Step(PlayMode.OnlineHost, overlayOpen: false, UnlockTicks);
        gate1.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate1.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate1.LieDown(1));
        clock.Step(PlayMode.OnlineHost, overlayOpen: false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate1.AdvanceTo(clock.ElapsedDayTicks);
        Assert.True(gate1.TryConsumeSleepDecision(out VoteSnapshot? day1Vote));
        Assert.Equal(2, day1Vote!.Value.EligibleCount);

        var day1Fatigue = new[] { 75.0, 50.0 };
        var day1Staged = AcceptHost(commit, clock, night, day1Fatigue, day1Vote);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, day1Staged.Status);
        var day1Confirmed = commit.CompleteWrite(clock, night, day1Staged.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, day1Confirmed.Status);
        Assert.Equal(2, clock.Flow.Day);
        Assert.Equal(0, clock.ElapsedDayTicks);

        // Day 2: new gate accepts 3 players and moves host into NightWrite.
        var gate2 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock);
        gate2.SetPlayer(0, isNpc: false);
        gate2.SetPlayer(1, isNpc: false);
        gate2.SetPlayer(2, isNpc: false);
        clock.Step(PlayMode.OnlineHost, overlayOpen: false, UnlockTicks);
        gate2.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate2.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate2.LieDown(1));
        Assert.Equal(SleepActionResult.VoteRecorded, gate2.LieDown(2));
        clock.Step(PlayMode.OnlineHost, overlayOpen: false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate2.AdvanceTo(clock.ElapsedDayTicks);
        Assert.True(gate2.TryConsumeSleepDecision(out VoteSnapshot? day2Vote));
        Assert.Equal(3, day2Vote!.Value.EligibleCount);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);
        Assert.Equal(2, clock.Flow.Day);

        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        ulong nightWriteHash = clock.Flow.ComputeHash();

        // Late Day 1 vote + fatigue must be rejected without touching Pending or flow hash.
        var stale = AcceptHost(commit, clock, night, day1Fatigue, day1Vote);
        Assert.Equal(SleepFlowCommitStatus.Rejected, stale.Status);
        Assert.False(stale.Changed);
        Assert.Same(clock.Flow, stale.Snapshot);
        Assert.Equal(nightWriteHash, clock.Flow.ComputeHash());
        Assert.Null(night.Pending);
        Assert.Null(commit.CaptureState().ActiveWrite);

        // Day 1's 2-player fatigue paired with Day 2's 3-player vote must also be rejected.
        var shortFatigue = AcceptHost(commit, clock, night, day1Fatigue, day2Vote);
        Assert.Equal(SleepFlowCommitStatus.Rejected, shortFatigue.Status);
        Assert.Null(night.Pending);
        Assert.Equal(nightWriteHash, clock.Flow.ComputeHash());

        // Current Day 2 vote + 3-player fatigue stages and confirms Day 3 with all 3 participants.
        var day2Fatigue = new[] { 80.0, 70.0, 60.0 };
        var day2Staged = AcceptHost(commit, clock, night, day2Fatigue, day2Vote);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, day2Staged.Status);
        Assert.Null(day2Staged.Step);
        Assert.NotNull(night.Pending);
        Assert.Equal(3, night.Pending!.Day);
        Assert.Equal(new[] { 20.0, 10.0, 0.0 }, night.Pending.Fatigue);

        var day2Confirmed = commit.CompleteWrite(clock, night, day2Staged.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, day2Confirmed.Status);
        Assert.Equal(3, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(0, clock.ElapsedDayTicks);
        Assert.Equal(new[] { 20.0, 10.0, 0.0 }, night.Confirmed!.Fatigue);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void FreshSoloGateAfterFailure_OnSameTickWithoutIntermediateStep_StagesAndConfirms(bool restore)
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        gate.SetPlayer(0, isNpc: false);
        clock.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.True(gate.TryConsumeSleepDecision(out _));

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, isCoop: false, clock: clock.PhaseClock);
        var fatigue = new[] { 75.0 };
        var first = AcceptHost(commit, clock, night, fatigue);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, first.Status);
        var failed = commit.CompleteWrite(clock, night, first.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        long elapsedAtFailure = clock.ElapsedDayTicks;
        long totalAtFailure = clock.TotalTicks;

        // No intermediate Step: a fresh solo gate makes a new decision on the exact same tick.
        var freshGate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        freshGate.SetPlayer(0, isNpc: false);
        Assert.Equal(SleepActionResult.Slept, freshGate.LieDown(0));
        Assert.True(freshGate.TryConsumeSleepDecision(out VoteSnapshot? retryVote));
        Assert.Null(retryVote);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);
        Assert.Equal(elapsedAtFailure, clock.ElapsedDayTicks);
        Assert.Equal(totalAtFailure, clock.TotalTicks);

        var next = AcceptHost(commit, clock, night, fatigue);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, next.Status);
        Assert.Null(next.Step);
        Assert.NotNull(night.Pending);
        Assert.Equal(2, night.Pending!.Day);
        Assert.Equal(elapsedAtFailure, clock.ElapsedDayTicks);
        Assert.Equal(totalAtFailure, clock.TotalTicks);

        var confirmed = commit.CompleteWrite(clock, night, next.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(2, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(0, clock.ElapsedDayTicks);
    }

    [Fact]
    public void DirectNightWriteWithoutGateDecision_IsRejectedWithoutStagingPending()
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        clock.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        Assert.True(clock.Apply(RunFlowInput.SleepAccepted()).Accepted);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, isCoop: false, clock: clock.PhaseClock);
        ulong hash = clock.Flow.ComputeHash();

        var refused = AcceptHost(commit, clock, night, new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.False(refused.Changed);
        Assert.Same(clock.Flow, refused.Snapshot);
        Assert.Equal(hash, clock.Flow.ComputeHash());
        Assert.Null(night.Pending);
        Assert.Null(commit.CaptureState().ActiveWrite);
    }

    [Theory]
    [InlineData(false, "sameTick")]
    [InlineData(true, "sameTick")]
    [InlineData(false, "oldVote")]
    [InlineData(true, "oldVote")]
    [InlineData(false, "modeDowngrade")]
    [InlineData(true, "modeDowngrade")]
    public void StaleNightWriteReentryAfterFailure_IsRejectedAndKeepsRetryOpen(bool restore, string change)
    {
        var (clock, vote) = OnlineNightWrite();
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, true);
        var fatigue = new[] { 75.0, 50.0 };
        var first = AcceptHost(commit, clock, night, fatigue, vote);
        var staleNightWrite = first.Snapshot;
        long failTicks = clock.ElapsedDayTicks;
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed,
            commit.CompleteWrite(clock, night, first.WriteAttempt!.Value, false).Status);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        if (change != "sameTick")
            clock.Step(PlayMode.OnlineHost, true, 1);

        var probeClock = new HostDayClock(clock.PhaseClock, initialFlow: staleNightWrite,
            initialElapsedDayTicks: change == "sameTick" ? failTicks : clock.ElapsedDayTicks);
        var probeNight = new NightSaveTransition(1, change != "modeDowngrade");
        var refused = AcceptHost(commit,
            probeClock,
            probeNight,
            fatigue,
            change == "modeDowngrade" ? null : change == "sameTick" ? LaterVote(vote) : vote);
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.False(refused.Changed);
        Assert.Null(probeNight.Pending);
        Assert.NotNull(commit.CaptureState().RetryState);
        Assert.Null(commit.CaptureState().ActiveWrite);
    }

    [Theory]
    [InlineData(false, false, false)]
    [InlineData(false, false, true)]
    [InlineData(false, true, false)]
    [InlineData(false, true, true)]
    [InlineData(true, false, false)]
    [InlineData(true, false, true)]
    [InlineData(true, true, false)]
    [InlineData(true, true, true)]
    public void ValidTokenRejectsForeignPending(bool restore, bool foreignCoop, bool success)
    {
        var (clock, vote) = OnlineNightWrite();
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, true);
        var fatigue = new[] { 75.0, 50.0 };
        var first = AcceptHost(commit, clock, night, fatigue, vote);
        var token = first.WriteAttempt!.Value;
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        var other = new NightSaveTransition(1, foreignCoop);
        Assert.True(other.TrySleep(clock.ElapsedDayTicks, fatigue, foreignCoop ? vote : null));
        var foreign = other.Pending!;
        Assert.Equal(token.Attempt, foreign.Attempt);
        Assert.Equal(first.Save!.ComputeHash(), foreign.ComputeHash());
        Assert.Equal(SleepFlowCommitStatus.Rejected, commit.CompleteWrite(clock, other, token, success).Status);
        Assert.Same(first.Snapshot, clock.Flow);
        Assert.Same(foreign, other.Pending);
        Assert.Null(other.Confirmed);
        Assert.Equal(1, other.Day);
        Assert.Same(first.Save, night.Pending);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, commit.CompleteWrite(clock, night, token, true).Status);
        Assert.Same(first.Save, night.Confirmed);
        Assert.Same(foreign, other.Pending);
    }

    [Theory]
    [InlineData(false, true)]
    [InlineData(true, true)]
    [InlineData(true, false)]
    public void FirstHostWriteRequiresCoopModeAndAllEligibleVoters(bool coop, bool unanimous)
    {
        var (clock, vote) = OnlineNightWrite(unanimous);
        Assert.Equal(2, vote.EligibleCount);
        Assert.Equal(unanimous ? 2 : 1, vote.YesCount);
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, coop);
        var refused = AcceptHost(commit, clock, night, coop ? new[] { 75.0 } : new[] { 75.0, 50.0 }, vote);
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.Null(night.Pending);
        Assert.Null(commit.CaptureState().ActiveWrite);
        var valid = AcceptHost(commit, clock, new NightSaveTransition(1, true), new[] { 75.0, 50.0, 30.0 }, vote);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, valid.Status);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void RestoredCheckpointRejectsCallbackFromAbandonedWriteWithIdenticalCounters(bool success)
    {
        var flow = StageDayAt(DayPhase.FreeTime);
        var original = new SleepFlowCommit();
        var checkpoint = original.CaptureState();
        var abandoned = original.AcceptSleep(flow, new NightSaveTransition(1, false), AsleepSolo(), new[] { 75.0 });

        // After reconnect the host restages the same morning from before the write.
        var resumed = SleepFlowCommit.Restore(checkpoint);
        var night = new NightSaveTransition(1, false);
        var current = resumed.AcceptSleep(flow, night, AsleepSolo(), new[] { 75.0 });
        var oldToken = abandoned.WriteAttempt!.Value;
        var currentToken = current.WriteAttempt!.Value;
        Assert.Equal(oldToken.Attempt, currentToken.Attempt);
        Assert.Equal(oldToken.OperationId, currentToken.OperationId);
        Assert.Equal(abandoned.Save!.ComputeHash(), current.Save!.ComputeHash());
        ulong hash = current.Snapshot.ComputeHash();

        resumed = SleepFlowCommit.Restore(resumed.CaptureState());
        var late = resumed.CompleteWrite(current.Snapshot, night, oldToken, success);
        Assert.Equal(SleepFlowCommitStatus.Duplicate, late.Status);
        Assert.NotEqual(oldToken, currentToken);
        Assert.Same(current.Snapshot, late.Snapshot);
        Assert.Equal(hash, late.Snapshot.ComputeHash());
        Assert.Same(current.Save, night.Pending);
        Assert.Null(night.Confirmed);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            resumed.CompleteWrite(current.Snapshot, night, currentToken, true).Status);
        Assert.Same(current.Save, night.Confirmed);
    }

    [Fact]
    public void SessionCannotStageOnHostWhoseDayTicksHaveAdvanced()
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.FreeTime),
            initialElapsedDayTicks: UnlockTicks + 1);
        var night = new NightSaveTransition(1, false);
        var commit = new SleepFlowCommit();
        var before = clock.Flow;
        var stale = commit.AcceptSleep(clock, night, AsleepSolo(), new[] { 75.0 });
        Assert.Equal(SleepFlowCommitStatus.Rejected, stale.Status);
        Assert.Same(before, clock.Flow);
        Assert.Null(night.Pending);
        Assert.Null(commit.CaptureState().ActiveWrite);

        var current = SleepSession.CreateDefault(SleepSessionMode.Solo, clock.ElapsedDayTicks);
        current.AddPig(0, isNpc: false, 75.0);
        Assert.Equal(SleepActionResult.Slept, current.LieDown(0));
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested,
            commit.AcceptSleep(clock, night, current, new[] { 75.0 }).Status);
    }

    [Theory]
    [InlineData(true, false)]
    [InlineData(false, false)]
    [InlineData(true, true)]
    [InlineData(false, true)]
    public void RestoredHostWithMismatchedClockCannotConsumePendingWrite(bool success, bool differentSchedule)
    {
        var (clock, vote) = OnlineNightWrite();
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, true);
        var staged = AcceptHost(commit, clock, night, new[] { 75.0, 50.0 }, vote);
        var token = staged.WriteAttempt!.Value;
        var phaseClock = differentSchedule ? new DayPhaseClock(1, 2, 3, 4) : clock.PhaseClock;
        var other = new HostDayClock(phaseClock, initialFlow: staged.Snapshot,
            initialElapsedDayTicks: differentSchedule ? clock.ElapsedDayTicks : clock.ElapsedDayTicks + 1);
        commit = SleepFlowCommit.Restore(commit.CaptureState());
        var late = commit.CompleteWrite(other, night, token, success);
        Assert.Equal(SleepFlowCommitStatus.Rejected, late.Status);
        Assert.Same(staged.Snapshot, other.Flow);
        Assert.Same(staged.Save, night.Pending);
        Assert.Null(night.Confirmed);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, commit.CompleteWrite(clock, night, token, true).Status);
    }

    [Fact]
    public void SeparateCommitInstances_HaveIndependentOperationCounters()
    {
        var c1 = new SleepFlowCommit();
        var c2 = new SleepFlowCommit();
        var r1 = c1.AcceptSleep(StageDayAt(DayPhase.FreeTime), new NightSaveTransition(1, false), AsleepSolo(), new[] { 75.0 });
        var r2 = c2.AcceptSleep(StageDayAt(DayPhase.FreeTime), new NightSaveTransition(1, false), AsleepSolo(), new[] { 75.0 });
        Assert.Equal(1, r1.WriteAttempt!.Value.OperationId);
        Assert.Equal(1, r2.WriteAttempt!.Value.OperationId);
        Assert.Equal(r1.WriteAttempt.Value.GetHashCode(), r2.WriteAttempt.Value.GetHashCode());
    }

    [Fact]
    public void NullArguments_Throw()
    {
        var commit = new SleepFlowCommit();
        var flow = StageDayAt(DayPhase.FreeTime);
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: flow, initialElapsedDayTicks: UnlockTicks);
        var night = new NightSaveTransition(1, isCoop: false);
        var session = AsleepSolo();

        Assert.Throws<ArgumentNullException>(() => commit.AcceptSleep((RunFlowSnapshot)null!, night, session, new[] { 75.0 }));
        Assert.Throws<ArgumentNullException>(() => commit.AcceptSleep(flow, null!, session, new[] { 75.0 }));
        Assert.Throws<ArgumentNullException>(() => commit.AcceptSleep(flow, night, null!, new[] { 75.0 }));
        Assert.Throws<ArgumentNullException>(() => commit.AcceptSleep(flow, night, session, null!));
        Assert.Throws<ArgumentNullException>(() => AcceptHost(commit, (HostDayClock)null!, night, new[] { 75.0 }));
        Assert.Throws<ArgumentNullException>(() => AcceptHost(commit, clock, null!, new[] { 75.0 }));
        Assert.Throws<ArgumentNullException>(() => AcceptHost(commit, clock, night, (double[])null!));
        Assert.Throws<ArgumentNullException>(() => commit.CompleteWrite((RunFlowSnapshot)null!, night, default(SleepWriteAttempt), true));
        Assert.Throws<ArgumentNullException>(() => commit.CompleteWrite(flow, null!, default(SleepWriteAttempt), true));
        Assert.Throws<ArgumentNullException>(() => commit.CompleteWrite((HostDayClock)null!, night, default(SleepWriteAttempt), true));
        Assert.Throws<ArgumentNullException>(() => commit.CompleteWrite(clock, null!, default(SleepWriteAttempt), true));
        Assert.Throws<ArgumentNullException>(() => SleepFlowCommit.Restore(null!));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void HostGateToken_Solo_LateDay1EventCannotWriteDay2_ThenCurrentDecisionStages(bool restore)
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate1 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        gate1.SetPlayer(0, isNpc: false);
        clock.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        gate1.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate1.LieDown(0));
        Assert.True(gate1.TryConsumeSleepDecision(out VoteSnapshot? vote1, out SleepDecisionToken? token1));
        Assert.NotNull(token1);

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: clock.PhaseClock);
        var day1 = commit.AcceptSleep(clock, night, new[] { 75.0 }, vote1, token1);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, day1.Status);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            commit.CompleteWrite(clock, night, day1.WriteAttempt!.Value, success: true).Status);
        Assert.Equal(2, clock.Flow.Day);

        var gate2 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        gate2.SetPlayer(0, isNpc: false);
        clock.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        gate2.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate2.LieDown(0));
        Assert.True(gate2.TryConsumeSleepDecision(out VoteSnapshot? vote2, out SleepDecisionToken? token2));
        Assert.NotSame(token1, token2);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        ulong hashBefore = clock.ComputeHash();
        // Late day-1 event (old fatigue 75, old token) must not stage day 3.
        var late = commit.AcceptSleep(clock, night, new[] { 75.0 }, vote2, token1);
        Assert.Equal(SleepFlowCommitStatus.Rejected, late.Status);
        Assert.Null(night.Pending);
        Assert.Equal(hashBefore, clock.ComputeHash());
        Assert.Equal(SleepFlowCommitStatus.Rejected,
            commit.AcceptSleep(clock, night, new[] { 75.0 }, vote2, null).Status);
        Assert.Null(night.Pending);

        var current = commit.AcceptSleep(clock, night, new[] { 95.0 }, vote2, token2);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, current.Status);
        Assert.Equal(35.0, night.Pending!.Fatigue[0]);
        var confirmed = commit.CompleteWrite(clock, night, current.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(3, clock.Flow.Day);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void HostGateToken_Coop_RecreatedClockSameTick_LateDay1EventCannotOverrideCurrentDecision(bool restore)
    {
        var clock1 = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate1 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock1);
        gate1.SetPlayer(0, isNpc: false);
        gate1.SetPlayer(1, isNpc: false);
        clock1.Step(PlayMode.OnlineHost, false, UnlockTicks);
        gate1.AdvanceTo(clock1.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate1.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate1.LieDown(1));
        clock1.Step(PlayMode.OnlineHost, false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate1.AdvanceTo(clock1.ElapsedDayTicks);
        Assert.True(gate1.TryConsumeSleepDecision(out VoteSnapshot? vote1, out SleepDecisionToken? token1));

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, true);
        var day1 = commit.AcceptSleep(clock1, night, new[] { 75.0, 50.0 }, vote1, token1);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, day1.Status);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            commit.CompleteWrite(clock1, night, day1.WriteAttempt!.Value, success: true).Status);

        // Host clock recreated from the confirmed snapshot; both votes open on the same tick.
        var clock2 = new HostDayClock(DefaultPhaseClock(), initialFlow: clock1.Flow);
        var gate2 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock2);
        gate2.SetPlayer(0, isNpc: false);
        gate2.SetPlayer(1, isNpc: false);
        clock2.Step(PlayMode.OnlineHost, false, UnlockTicks);
        gate2.AdvanceTo(clock2.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate2.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate2.LieDown(1));
        clock2.Step(PlayMode.OnlineHost, false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate2.AdvanceTo(clock2.ElapsedDayTicks);
        Assert.True(gate2.TryConsumeSleepDecision(out VoteSnapshot? vote2, out SleepDecisionToken? token2));
        Assert.Equal(vote1!.Value.OpenedAtTick, vote2!.Value.OpenedAtTick);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        ulong hashBefore = clock2.ComputeHash();
        var late = commit.AcceptSleep(clock2, night, new[] { 75.0, 50.0 }, vote2, token1);
        Assert.Equal(SleepFlowCommitStatus.Rejected, late.Status);
        Assert.Null(night.Pending);
        Assert.Equal(hashBefore, clock2.ComputeHash());

        var current = commit.AcceptSleep(clock2, night, new[] { 95.0, 70.0 }, vote2, token2);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, current.Status);
        Assert.Equal(35.0, night.Pending!.Fatigue[0]);
        Assert.Equal(10.0, night.Pending.Fatigue[1]);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed,
            commit.CompleteWrite(clock2, night, current.WriteAttempt!.Value, success: true).Status);
        Assert.Equal(3, clock2.Flow.Day);
    }

    [Fact]
    public void HostGateToken_NullOrDefaultToken_RejectedBeforeTrySleep_ThenCurrentTokenStages()
    {
        var clock = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock);
        gate.SetPlayer(0, isNpc: false);
        clock.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        gate.AdvanceTo(clock.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate.LieDown(0));
        Assert.True(gate.TryConsumeSleepDecision(out VoteSnapshot? vote, out SleepDecisionToken? token));

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: clock.PhaseClock);
        ulong hashBefore = clock.ComputeHash();

        var missing = commit.AcceptSleep(clock, night, new[] { 75.0 }, vote, default(SleepDecisionToken));
        Assert.Equal(SleepFlowCommitStatus.Rejected, missing.Status);
        Assert.Null(night.Pending);
        Assert.Equal(hashBefore, clock.ComputeHash());

        var current = commit.AcceptSleep(clock, night, new[] { 75.0 }, vote, token);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, current.Status);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void RecreatedClock_SameElapsedTicksAfterFailure_DoesNotDeadlockInNightWrite_Solo(bool restore)
    {
        var clock1 = new HostDayClock(DefaultPhaseClock(), initialFlow: StageDayAt(DayPhase.Feeding));
        var gate1 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock1);
        gate1.SetPlayer(0, isNpc: false);
        clock1.Step(PlayMode.Solo, overlayOpen: false, UnlockTicks);
        gate1.AdvanceTo(clock1.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.Slept, gate1.LieDown(0));
        Assert.True(gate1.TryConsumeSleepDecision(out VoteSnapshot? vote1, out SleepDecisionToken? token1));

        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, isCoop: false, clock: clock1.PhaseClock);
        var fatigue = new[] { 75.0 };
        var first = commit.AcceptSleep(clock1, night, fatigue, vote1, token1);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, first.Status);
        var failed = commit.CompleteWrite(clock1, night, first.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
        Assert.Equal(RunFlowState.StageDay, clock1.Flow.State);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        // Recreate HostDayClock at the exact same ElapsedDayTicks while retry is open.
        var clock2 = new HostDayClock(clock1.PhaseClock, initialFlow: clock1.Flow,
            initialElapsedDayTicks: clock1.ElapsedDayTicks);
        var gate2 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Solo, clock2);
        gate2.SetPlayer(0, isNpc: false);
        Assert.Equal(SleepActionResult.Slept, gate2.LieDown(0));
        Assert.True(gate2.TryConsumeSleepDecision(out VoteSnapshot? vote2, out SleepDecisionToken? token2));

        var refused = commit.AcceptSleep(clock2, night, fatigue, vote2, token2);
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.False(refused.Changed);
        Assert.Null(night.Pending);
        Assert.Null(commit.CaptureState().ActiveWrite);
        Assert.NotNull(commit.CaptureState().RetryState);
        Assert.Equal(RunFlowState.StageDay, clock2.Flow.State);
        Assert.Equal(DayPhase.FreeTime, clock2.Phase);
        Assert.Equal(clock1.ElapsedDayTicks, clock2.ElapsedDayTicks);

        // Host is NOT deadlocked: retrying the open retry succeeds and confirms the next day.
        var retried = commit.AcceptSleep(clock2, night, fatigue, vote: null, decisionToken: null);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retried.Status);
        var confirmed = commit.CompleteWrite(clock2, night, retried.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(2, clock2.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock2.Phase);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void RecreatedClock_VoteOpenedAtOrBeforeRetry_DoesNotDeadlockInNightWrite_Coop(bool restore)
    {
        var (clock1, vote1) = OnlineNightWrite();
        var commit = new SleepFlowCommit();
        var night = new NightSaveTransition(1, isCoop: true, clock: clock1.PhaseClock);
        var fatigue = new[] { 75.0, 50.0 };
        var first = AcceptHost(commit, clock1, night, fatigue, vote1);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, first.Status);
        var failed = commit.CompleteWrite(clock1, night, first.WriteAttempt!.Value, success: false);
        Assert.Equal(SleepFlowCommitStatus.SaveRetryAllowed, failed.Status);
        if (restore) commit = SleepFlowCommit.Restore(commit.CaptureState());

        // Recreate HostDayClock from StageDay with TotalTicks reset (so new vote OpenedAtTick <= retry vote OpenedAtTick).
        var clock2 = new HostDayClock(clock1.PhaseClock, initialFlow: clock1.Flow,
            initialElapsedDayTicks: clock1.ElapsedDayTicks);
        var gate2 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock2);
        gate2.SetPlayer(0, isNpc: false);
        gate2.SetPlayer(1, isNpc: false);
        Assert.Equal(SleepActionResult.VoteRecorded, gate2.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate2.LieDown(1));
        clock2.Step(PlayMode.OnlineHost, overlayOpen: false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate2.AdvanceTo(clock2.ElapsedDayTicks);
        Assert.True(gate2.TryConsumeSleepDecision(out VoteSnapshot? vote2, out SleepDecisionToken? token2));
        Assert.True(vote2!.Value.OpenedAtTick <= vote1.OpenedAtTick);

        var refused = commit.AcceptSleep(clock2, night, fatigue, vote2, token2);
        Assert.Equal(SleepFlowCommitStatus.Rejected, refused.Status);
        Assert.False(refused.Changed);
        Assert.Null(night.Pending);
        Assert.Null(commit.CaptureState().ActiveWrite);
        Assert.NotNull(commit.CaptureState().RetryState);
        Assert.Equal(RunFlowState.StageDay, clock2.Flow.State);
        Assert.Equal(DayPhase.FreeTime, clock2.Phase);

        // Host is NOT deadlocked in NightWrite: advancing past the previous OpenedAtTick and running a new vote completes the night.
        clock2.Step(PlayMode.OnlineHost, overlayOpen: false, vote1.OpenedAtTick + 1);
        var gate3 = SleepEligibilityGate.CreateForHost(SleepSessionMode.Online, clock2);
        gate3.SetPlayer(0, isNpc: false);
        gate3.SetPlayer(1, isNpc: false);
        gate3.AdvanceTo(clock2.ElapsedDayTicks);
        Assert.Equal(SleepActionResult.VoteRecorded, gate3.LieDown(0));
        Assert.Equal(SleepActionResult.VoteRecorded, gate3.LieDown(1));
        clock2.Step(PlayMode.OnlineHost, overlayOpen: false, SleepEligibilityGate.DefaultUnanimousCountdownTicks);
        gate3.AdvanceTo(clock2.ElapsedDayTicks);
        Assert.True(gate3.TryConsumeSleepDecision(out VoteSnapshot? vote3, out SleepDecisionToken? token3));
        Assert.True(vote3!.Value.OpenedAtTick > vote1.OpenedAtTick);

        var retried = commit.AcceptSleep(clock2, night, fatigue, vote3, token3);
        Assert.Equal(SleepFlowCommitStatus.NightWriteRequested, retried.Status);
        var confirmed = commit.CompleteWrite(clock2, night, retried.WriteAttempt!.Value, success: true);
        Assert.Equal(SleepFlowCommitStatus.SaveConfirmed, confirmed.Status);
        Assert.Equal(2, clock2.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock2.Phase);
    }
}
