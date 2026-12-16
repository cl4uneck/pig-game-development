using Xunit;

namespace Sim.Core.Tests;

public class EscapeAttemptCommitTests
{
    private readonly RunScoringCalculator _scoring = new RunScoringCalculator();

    [Theory]
    [InlineData(2UL, EscapeAttemptOutcome.Escaped, RunFlowState.Ending, RunFlowOutput.EndingStarted, 0)]
    [InlineData(1UL, EscapeAttemptOutcome.Died, RunFlowState.DeathTag, RunFlowOutput.PigDeathTagged, 0)]
    [InlineData(4UL, EscapeAttemptOutcome.Returned, RunFlowState.StageDay, RunFlowOutput.WarinessRaised, 1)]
    public void CommitResolvesCrossingThroughRunFlow(ulong seed, EscapeAttemptOutcome outcome,
        RunFlowState nextState, RunFlowOutput output, int wariness)
    {
        var streams = new RngStreams(seed);
        var herd = streams.Get("herd");
        ulong herdState = herd.State;
        var snapshot = StartDay();
        var result = new EscapeAttemptCommit(streams, _scoring).Commit(snapshot, attemptId: 10);

        var expectedStreams = new RngStreams(seed);
        var expected = _scoring.ResolveEscapeAttempt(snapshot.Stage, snapshot.Wariness, expectedStreams);
        Assert.Equal(outcome, expected.Outcome);
        Assert.Equal(expected, result.Attempt);
        var boundary = Assert.IsType<RunFlowStep>(result.BoundaryStep);
        Assert.True(boundary.Accepted);
        Assert.Equal(RunFlowState.EscapeAttempt, boundary.Snapshot.State);
        Assert.Equal(RunFlowOutput.EscapeAttemptStarted, Assert.Single(boundary.Outputs));
        var resolution = Assert.IsType<RunFlowStep>(result.ResolutionStep);
        Assert.True(resolution.Accepted);
        Assert.Equal(output, Assert.Single(resolution.Outputs));
        Assert.Same(resolution.Snapshot, result.Snapshot);
        Assert.Equal(nextState, result.Snapshot.State);
        Assert.Equal(wariness, result.Snapshot.Wariness);
        Assert.Equal(expectedStreams.ExportState(), streams.ExportState());
        Assert.Equal(herdState, herd.State);
        Assert.Equal(0, snapshot.Wariness);
    }

    [Fact]
    public void RejectedCrossingLeavesRngAndAttemptAvailable()
    {
        var streams = new RngStreams(4);
        var commit = new EscapeAttemptCommit(streams, _scoring);
        var day = StartDay();
        var vote = RunFlow.Apply(day, RunFlowInput.ForkZoneGathered()).Snapshot;
        byte[] before = streams.ExportState();

        var rejected = commit.Commit(vote, attemptId: 17);

        Assert.Same(vote, rejected.Snapshot);
        var boundary = Assert.IsType<RunFlowStep>(rejected.BoundaryStep);
        Assert.Equal(RunFlowRejection.NotAllowedInState, boundary.Rejection);
        Assert.Empty(boundary.Outputs);
        Assert.Null(rejected.Attempt);
        Assert.Null(rejected.ResolutionStep);
        Assert.Equal(before, streams.ExportState());

        var afterVote = RunFlow.Apply(vote, RunFlowInput.VoteResolved(false)).Snapshot;
        Assert.Equal(EscapeAttemptOutcome.Returned, commit.Commit(afterVote, 17).Attempt?.Outcome);
    }

    [Fact]
    public void RedeliveryAfterReturnDoesNotRollAndNewAttemptUsesRaisedWariness()
    {
        var streams = new RngStreams(4);
        var commit = new EscapeAttemptCommit(streams, _scoring);
        var expectedStreams = new RngStreams(4);
        var expectedCommit = new EscapeAttemptCommit(expectedStreams, _scoring);
        var day = StartDay();
        var returned = commit.Commit(day, attemptId: 17);
        var expectedReturn = expectedCommit.Commit(day, attemptId: 17);
        Assert.Equal(EscapeAttemptOutcome.Returned, returned.Attempt?.Outcome);
        byte[] beforeReplay = streams.ExportState();

        var replay = commit.Commit(returned.Snapshot, attemptId: 17);

        Assert.True(replay.IsDuplicate);
        Assert.Same(returned.Snapshot, replay.Snapshot);
        Assert.Null(replay.BoundaryStep);
        Assert.Null(replay.ResolutionStep);
        Assert.Null(replay.Attempt);
        Assert.Equal(beforeReplay, streams.ExportState());

        var next = commit.Commit(returned.Snapshot, attemptId: 18);
        var expectedNext = expectedCommit.Commit(expectedReturn.Snapshot, attemptId: 18);
        var attempt = Assert.IsType<EscapeAttemptResult>(next.Attempt);
        Assert.Equal(EscapeAttemptOutcome.Escaped, attempt.Outcome);
        Assert.Equal(1, attempt.PreviousAlertLevel);
        Assert.Equal(_scoring.ComputeEscapeSuccessProbability(1, 1), attempt.SuccessProbability);
        Assert.Equal(expectedNext.Attempt, next.Attempt);
        Assert.Equal(expectedNext.Snapshot.Serialize(), next.Snapshot.Serialize());
        Assert.Equal(expectedStreams.ExportState(), streams.ExportState());
    }

    private static RunFlowSnapshot StartDay()
    {
        var prologue = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(prologue, RunFlowInput.PrologueCompleted()).Snapshot;
    }
}
