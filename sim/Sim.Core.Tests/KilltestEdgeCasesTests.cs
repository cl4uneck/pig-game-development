using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Text.Json;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public class KilltestEdgeCasesTests
{
    private static double Value(string key)
    {
        using var doc = JsonDocument.Parse(File.ReadAllText(
            Path.Combine(RepoPaths.Content, "tunables", key + ".json")));
        return doc.RootElement.GetProperty("value").GetDouble();
    }

    private static int Ticks(string key) => checked((int)(Value(key) * SimTick.Hz));

    private static CoopVoteSession Vote(int players)
    {
        var vote = new CoopVoteSession();
        for (int i = 0; i < players; i++) vote.SetParticipant(i, isNpc: false);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, "yard")));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        return vote;
    }

    private static SleepSession Sleep(int players)
    {
        int unlock = new[] { "feeding", "inspection", "freedom", "cleaning" }
            .Sum(phase => Ticks("day_cycle/phases_seconds_" + phase));
        var sleep = SleepSession.CreateDefault(players == 1 ? SleepSessionMode.Solo : SleepSessionMode.Online, unlock);
        for (int i = 0; i < players; i++) sleep.AddPig(i, isNpc: false, fatigue: 0);
        return sleep;
    }

    private static void Advance(SleepSession sleep, int ticks)
    {
        for (int i = 0; i < ticks; i++) sleep.Step();
    }

    [Fact]
    public void SoloForkWaitsForUnanimityButLieDownIsImmediate()
    {
        var vote = Vote(1);
        int duration = Ticks("coop/unanimous_seconds");
        Assert.Equal(VoteCountdownMode.Unanimous, vote.CountdownMode);
        Assert.Equal(VoteStatus.Active, vote.Step(duration - 1).Status);
        Assert.Equal(VoteStatus.Passed, vote.Step(duration).Status);

        var sleep = Sleep(1);
        Assert.Equal(SleepActionResult.Slept, sleep.LieDown(0));
        Assert.True(sleep.IsAsleep(0));
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void HalfNeedsSilentPlayersToAbstainBeforeUnanimousCountdown(int players)
    {
        var vote = Vote(players);
        var sleep = Sleep(players);
        for (int i = 0; i < players / 2; i++)
        {
            if (i > 0) Assert.True(vote.CastVote(i, VoteChoice.Yes));
            Assert.Equal(SleepActionResult.VoteRecorded, sleep.LieDown(i));
        }

        int silence = Ticks("coop/silence_seconds");
        int unanimous = Ticks("coop/unanimous_seconds");
        Assert.Equal(VoteCountdownMode.None, vote.Step(silence - 1).CountdownMode);
        var snapshot = vote.Step(silence);
        Assert.Equal(players / 2, snapshot.AbstainedCount);
        Assert.Equal(VoteCountdownMode.Unanimous, snapshot.CountdownMode);
        Assert.Equal(unanimous, snapshot.RemainingCountdownTicks);
        Assert.Equal(VoteStatus.Active, vote.Step(silence + unanimous - 1).Status);
        Assert.Equal(VoteStatus.Passed, vote.Step(silence + unanimous).Status);

        Advance(sleep, Ticks("day_cycle/vote_silence_seconds") - 1);
        Assert.Equal(VoteCountdownMode.None, sleep.CountdownMode);
        Assert.Equal(players, sleep.VotingPoolCount);
        sleep.Step();
        Assert.Equal(players / 2, sleep.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, sleep.CountdownMode);
        Advance(sleep, Ticks("day_cycle/vote_unanimous_seconds") - 1);
        Assert.Equal(SleepSessionStatus.Voting, sleep.Status);
        Assert.Equal(SleepSessionStatus.Asleep, sleep.Step());
    }

    [Fact]
    public void ExplicitNoStillBlocksAfterSilenceAndCountdown()
    {
        var vote = Vote(2);
        Assert.True(vote.CastVote(1, VoteChoice.No));
        var snapshot = vote.Step(Ticks("coop/silence_seconds") + Ticks("coop/unanimous_seconds"));
        Assert.Equal(VoteStatus.Active, snapshot.Status);
        Assert.Equal(1, snapshot.NoCount);
        Assert.Equal(VoteCountdownMode.None, snapshot.CountdownMode);

        var sleep = Sleep(2);
        sleep.LieDown(0);
        Assert.Equal(SleepActionResult.VoteRecorded, sleep.Refuse(1));
        Advance(sleep, Ticks("day_cycle/vote_silence_seconds") + Ticks("day_cycle/vote_unanimous_seconds"));
        Assert.Equal(SleepSessionStatus.Voting, sleep.Status);
        Assert.Equal(VoteChoice.No, sleep.GetVote(1));
        Assert.False(sleep.IsAsleep(0));
    }

    [Fact]
    public void ThirdOfFourStartsSlowCountdownWithoutWaitingForSilence()
    {
        var vote = Vote(4);
        var sleep = Sleep(4);
        sleep.LieDown(0);
        vote.CastVote(1, VoteChoice.Yes);
        sleep.LieDown(1);
        Assert.Equal(VoteCountdownMode.None, vote.CountdownMode);
        Assert.Equal(VoteCountdownMode.None, sleep.CountdownMode);
        vote.CastVote(2, VoteChoice.Yes);
        sleep.LieDown(2);
        Assert.Equal(VoteCountdownMode.Slow, vote.CountdownMode);
        Assert.Equal(VoteCountdownMode.Slow, sleep.CountdownMode);
        Assert.Equal(VoteStatus.Passed, vote.Step(Ticks("coop/slow_seconds")).Status);
        Advance(sleep, Ticks("day_cycle/vote_slow_seconds"));
        Assert.Equal(SleepSessionStatus.Asleep, sleep.Status);
    }

    [Fact]
    public void JoiningOneTickBeforePassCancelsAndRestartsCountdown()
    {
        var vote = Vote(1);
        int duration = Ticks("coop/unanimous_seconds");
        vote.Step(duration - 1);
        vote.SetParticipant(1, isNpc: false);
        Assert.True(vote.IsEligibleVoter(1));
        Assert.Equal(VoteCountdownMode.None, vote.Step(duration).CountdownMode);
        Assert.True(vote.CastVote(1, VoteChoice.Yes));
        Assert.Equal(duration, vote.RemainingCountdownTicks);
        Assert.Equal(VoteStatus.Active, vote.Step(2 * duration - 1).Status);
        Assert.Equal(VoteStatus.Passed, vote.Step(2 * duration).Status);
    }

    private sealed record Controller(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) => throw new System.NotSupportedException();
    }

    [Fact]
    public void SameTickSiblingRaceHasOneOwnerInLitterAndWorldAcrossFiftySeeds()
    {
        for (ulong seed = 1; seed <= 50; seed++)
        {
            var litter = new LitterRelayState(new[] { new SiblingSeed(1, 12) }, seed);
            var world = new SimWorldState(rng: new RngStreams(seed));
            world.AddPig(new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 0));
            var assignments = new ControllerAssignments(world);
            assignments.Bind(1, new Controller(1, ControllerKind.Ai));
            var lifecycle = new PlayerLifecycle(litter, new SafeJoinGate(), new DeathClipTimeline(),
                assignments, (pig, _) => new Controller(pig, ControllerKind.Remote));
            var first = lifecycle.Register(20, 0);
            var second = lifecycle.Register(10, 1);
            lifecycle.RequestJoin(20, 0);
            lifecycle.ResolveJoins(0, JoinUnsafeFlags.None);
            lifecycle.RequestJoin(10, 1);
            lifecycle.ResolveJoins(1, JoinUnsafeFlags.None);
            Assert.Equal(PlayerLifecycleState.ChoosingSibling, first.State);
            Assert.Equal(PlayerLifecycleState.ChoosingSibling, second.State);
            foreach (ulong peer in seed % 2 == 0 ? new ulong[] { 10, 20 } : new ulong[] { 20, 10 })
                lifecycle.QueueChoice(peer, 1, 2);
            lifecycle.AdvanceChoices(2, new Dictionary<int, Vector3>());
            while (world.Tick < 3) assignments.BeginTick();

            Assert.Equal(1, first.PigId);
            Assert.Null(second.PigId);
            Assert.Equal(PlayerLifecycleState.ChoosingSibling, second.State);
            Assert.Equal(first.PeerId, litter.GetSibling(1)!.ControllerPeerId);
            Assert.True(world.TryGetPig(1, out var pig));
            Assert.Equal(first.PeerId, pig.ControllerPeerId);
        }
    }

    [Theory]
    [InlineData(1)]
    [InlineData(4)]
    public void EveryFailedEscapeWithCertainDeathEmitsDeathTag(int stage)
    {
        double certain = Value("scoring/fail_death_prob_stage4");
        Assert.Equal(1.0, certain);
        // Stage four also forbids return independently of probability. Exercise both paths.
        var scoring = new RunScoringCalculator(new ScoringConfig(
            failDeathProbs: Enumerable.Repeat(certain, RunScoringCalculator.MaxStage).ToArray()));
        var prologue = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()).Snapshot;
        var day = RunFlow.Apply(prologue, RunFlowInput.PrologueCompleted()).Snapshot;
        for (int i = 1; i < stage; i++)
            day = RunFlow.Apply(day, RunFlowInput.StageTransition(byVote: true)).Snapshot;
        Assert.Equal(stage, day.Stage);

        int failures = 0;
        for (ulong seed = 1; seed <= 50; seed++)
        {
            var result = new EscapeAttemptCommit(new RngStreams(seed), scoring).Commit(day, 1);
            var attempt = Assert.IsType<EscapeAttemptResult>(result.Attempt);
            if (attempt.EscapeRoll < attempt.SuccessProbability) continue;
            failures++;
            Assert.Equal(certain, attempt.FailDeathProbability);
            Assert.Equal(EscapeAttemptOutcome.Died, attempt.Outcome);
            Assert.Equal(RunFlowState.DeathTag, result.Snapshot.State);
            var resolution = Assert.IsType<RunFlowStep>(result.ResolutionStep);
            Assert.Equal(RunFlowOutput.PigDeathTagged, Assert.Single(resolution.Outputs));
        }
        Assert.True(failures > 0);
    }
}
