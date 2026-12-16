using System;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Оракулы голосования развилки F3, F4, F6 (pig-game-base/design/m4-fork-vote-oracles.md).
/// F1, F2, F5, F7 требуют геометрии и сети и сюда не входят.
/// </summary>
public class ForkVoteOraclesTests
{
    private const string FeedYard = "fork.m3.feed_yard";
    private const string Target = FeedYard + ":service";

    private static CoopVoteSession StartVote(int humans)
    {
        var session = new CoopVoteSession();
        for (int i = 0; i < humans; i++) session.SetParticipant(i, isNpc: false);
        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, Target)));
        return session;
    }

    private static IrreversibleForkState OpenFork()
    {
        var fork = new IrreversibleForkState(FeedYard, "service", "yard");
        Assert.True(fork.TryOpen(allActivePlayersInSafeArea: true));
        return fork;
    }

    // ---------- F3: ничья и потеря большинства ----------

    [Fact]
    public void F3_TieOneToOne_DoesNotPassAndDoesNotLockBranch()
    {
        var session = StartVote(2);
        var fork = OpenFork();
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        Assert.True(session.CastVote(1, VoteChoice.No));

        // Дольше 10 с (и дольше любого таймера отсчёта), но в пределах 30 с молчания.
        VoteSnapshot snap = session.Step(CoopVoteSession.SlowCountdownTicks + 60);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(1, snap.NoCount);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
        Assert.False(fork.IsLocked);
        Assert.False(fork.IsBranchOpen("service"));
        Assert.False(fork.IsBranchOpen("yard"));
    }

    [Fact]
    public void F3_TieStaysUnresolvedPastSilenceWindow_BothVotersRemainInPool()
    {
        var session = StartVote(2);
        var fork = OpenFork();
        session.CastVote(0, VoteChoice.Yes);
        session.CastVote(1, VoteChoice.No);

        VoteSnapshot snap = session.Step(CoopVoteSession.SilenceTimeoutTicks + 300);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
        Assert.False(fork.IsLocked);
    }

    [Theory]
    [InlineData(3)]
    [InlineData(4)]
    public void F3_MajorityLost_ResetsCountdownAndDoesNotPassFromStaleTimer(int players)
    {
        var session = StartVote(players);
        var fork = OpenFork();
        int yesNeeded = players / 2 + 1; // 3 -> 2, 4 -> 3 (строгое большинство)
        for (int i = 0; i < yesNeeded; i++) Assert.True(session.CastVote(i, VoteChoice.Yes));
        for (int i = yesNeeded; i < players; i++) Assert.True(session.CastVote(i, VoteChoice.No));

        VoteSnapshot snap = session.GetSnapshot();
        Assert.Equal(VoteCountdownMode.Slow, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.SlowCountdownTicks, snap.RemainingCountdownTicks);

        snap = session.Step(100);
        Assert.Equal(CoopVoteSession.SlowCountdownTicks - 100, snap.RemainingCountdownTicks);

        // Один «за» переходит в «против»: большинство исчезает.
        Assert.True(session.CastVote(0, VoteChoice.No));
        snap = session.GetSnapshot();
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);

        // Оставшийся срок исходного отсчёта не приводит к принятию.
        snap = session.Step(100 + CoopVoteSession.SlowCountdownTicks + 10);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
        Assert.False(fork.IsLocked);
    }

    [Fact]
    public void F3_MajorityRegainedAfterLoss_RestartsFullSlowCountdown()
    {
        var session = StartVote(3);
        session.CastVote(0, VoteChoice.Yes);
        session.CastVote(1, VoteChoice.Yes);
        session.CastVote(2, VoteChoice.No);
        session.Step(120);
        session.CastVote(1, VoteChoice.No); // 1:2 — потеря
        Assert.Equal(VoteCountdownMode.None, session.GetSnapshot().CountdownMode);

        session.Step(150);
        session.CastVote(1, VoteChoice.Yes); // 2:1 — вернулось
        VoteSnapshot snap = session.GetSnapshot();
        Assert.Equal(VoteCountdownMode.Slow, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.SlowCountdownTicks, snap.RemainingCountdownTicks);

        snap = session.Step(150 + CoopVoteSession.SlowCountdownTicks - 1);
        Assert.Equal(VoteStatus.Active, snap.Status);
        snap = session.Step(150 + CoopVoteSession.SlowCountdownTicks);
        Assert.Equal(VoteStatus.Passed, snap.Status);
    }

    [Fact]
    public void F3_ReplayIsDeterministic()
    {
        VoteSnapshot Run()
        {
            var session = StartVote(3);
            session.CastVote(0, VoteChoice.Yes);
            session.CastVote(1, VoteChoice.Yes);
            session.Step(100);
            session.CastVote(1, VoteChoice.No);
            return session.Step(500);
        }

        VoteSnapshot a = Run();
        VoteSnapshot b = Run();
        Assert.Equal(a.Status, b.Status);
        Assert.Equal(a.CountdownMode, b.CountdownMode);
        Assert.Equal(a.RemainingCountdownTicks, b.RemainingCountdownTicks);
        Assert.Equal(a.YesCount, b.YesCount);
        Assert.Equal(a.NoCount, b.NoCount);
        Assert.Equal(a.SilentCount, b.SilentCount);
        Assert.Equal(a.AbstainedCount, b.AbstainedCount);
    }

    [Fact]
    public void F3_Open_TieBreakAndRevoteRule()
    {
        // 1 с: Г против -> (Х+, Г−) —; в 12 с так же, оба входа не зафиксированы (без решающего голоса хоста).
        var session = StartVote(2);
        var fork = OpenFork();
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        VoteSnapshot snap = session.Step(1 * SimTick.Hz);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.True(session.CastVote(1, VoteChoice.No));

        snap = session.Step(12 * SimTick.Hz);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(1, snap.NoCount);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
        Assert.False(fork.IsLocked);
        Assert.False(fork.IsBranchOpen("service"));
        Assert.False(fork.IsBranchOpen("yard"));

        // 12 с: явный повтор закрывает старое предложение без фиксации и открывает новое со сбросом голосов и таймеров.
        long revoteTick = 12 * SimTick.Hz;
        Assert.True(session.TryRevote(new VoteProposal(VoteCategory.IrreversibleFork, FeedYard + ":yard")));
        snap = session.GetSnapshot();
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(FeedYard + ":yard", snap.Proposal.TargetId);
        Assert.Equal(revoteTick, snap.OpenedAtTick);
        Assert.Equal(0, snap.YesCount);
        Assert.Equal(0, snap.NoCount);
        Assert.Equal(2, snap.SilentCount);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);
        Assert.False(fork.IsLocked);

        // Таймер молчания (30 с) считается от нового предложения, а не от 0 с.
        snap = session.Step(CoopVoteSession.SilenceTimeoutTicks);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(2, snap.SilentCount);

        snap = session.Step(revoteTick + CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.Equal(0, snap.AbstainedCount);
        snap = session.Step(revoteTick + CoopVoteSession.SilenceTimeoutTicks);
        Assert.Equal(2, snap.AbstainedCount);
        Assert.Equal(0, snap.VotingPoolCount);

        // Оба за новое предложение: фиксируется только новый выбор ("yard").
        var revoteWin = StartVote(2);
        var revoteFork = OpenFork();
        revoteWin.CastVote(0, VoteChoice.Yes);
        revoteWin.Step(1 * SimTick.Hz);
        revoteWin.CastVote(1, VoteChoice.No);
        revoteWin.Step(12 * SimTick.Hz);
        Assert.True(revoteWin.TryRevote(new VoteProposal(VoteCategory.IrreversibleFork, FeedYard + ":yard")));
        Assert.True(revoteWin.CastVote(0, VoteChoice.Yes));
        Assert.Equal(VoteCountdownMode.None, revoteWin.GetSnapshot().CountdownMode);
        Assert.True(revoteWin.CastVote(1, VoteChoice.Yes));
        snap = revoteWin.GetSnapshot();
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, snap.RemainingCountdownTicks);

        snap = revoteWin.Step(12 * SimTick.Hz + CoopVoteSession.UnanimousCountdownTicks - 1);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.False(FeedYardVoteCommit.TryCommit(revoteFork, snap));

        snap = revoteWin.Step(12 * SimTick.Hz + CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.True(FeedYardVoteCommit.TryCommit(revoteFork, snap));
        Assert.Equal("yard", revoteFork.LockedBranchId);
        Assert.True(revoteFork.IsBranchOpen("yard"));
        Assert.False(revoteFork.IsBranchOpen("service"));

        // Повтор для той же ветки тоже сбрасывает голоса и таймеры.
        var sameBranch = StartVote(2);
        sameBranch.CastVote(0, VoteChoice.Yes);
        sameBranch.CastVote(1, VoteChoice.No);
        sameBranch.Step(5 * SimTick.Hz);
        Assert.True(sameBranch.TryRevote(new VoteProposal(VoteCategory.IrreversibleFork, Target)));
        snap = sameBranch.GetSnapshot();
        Assert.Equal(Target, snap.Proposal.TargetId);
        Assert.Equal(5 * SimTick.Hz, snap.OpenedAtTick);
        Assert.Equal(0, snap.YesCount);
        Assert.Equal(0, snap.NoCount);
        Assert.Equal(2, snap.SilentCount);

        // Приоритет VoteCategory сохраняется: повтор с более низким приоритетом запрещён.
        var prioSession = new CoopVoteSession();
        prioSession.SetParticipant(0, isNpc: false);
        Assert.True(prioSession.TryStartVote(new VoteProposal(VoteCategory.StageTransition, "stage.2")));
        Assert.False(prioSession.TryRevote(new VoteProposal(VoteCategory.IrreversibleFork, Target)));

        // Контроль потери большинства втроём: через 4 с Г меняет голос -> (Х+, Г−, В−) —; при возврате Г к «за» -> 10 с, не 6 с.
        var three = StartVote(3);
        Assert.True(three.CastVote(0, VoteChoice.Yes));
        Assert.True(three.CastVote(1, VoteChoice.Yes));
        Assert.True(three.CastVote(2, VoteChoice.No));
        snap = three.Step(4 * SimTick.Hz);
        Assert.Equal(VoteCountdownMode.Slow, snap.CountdownMode);
        Assert.Equal(6 * SimTick.Hz, snap.RemainingCountdownTicks);

        Assert.True(three.CastVote(1, VoteChoice.No));
        snap = three.GetSnapshot();
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(2, snap.NoCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);

        Assert.True(three.CastVote(1, VoteChoice.Yes));
        snap = three.GetSnapshot();
        Assert.Equal(VoteCountdownMode.Slow, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.SlowCountdownTicks, snap.RemainingCountdownTicks);
    }

    // ---------- F4: молчание и таймаут ----------

    [Fact]
    public void F4_Pair_YesAndSilence_WaitsUntil30sThenUnanimous3sPasses()
    {
        var session = StartVote(2);
        var fork = OpenFork();
        Assert.True(session.CastVote(0, VoteChoice.Yes));

        VoteSnapshot snap = session.Step(CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(0, snap.AbstainedCount);

        snap = session.Step(CoopVoteSession.SilenceTimeoutTicks);
        Assert.Equal(1, snap.AbstainedCount);
        Assert.True(session.IsAbstained(1));
        Assert.Equal(1, snap.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, snap.RemainingCountdownTicks);

        long passTick = CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks;
        snap = session.Step(passTick - 1);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));

        snap = session.Step(passTick);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.True(FeedYardVoteCommit.TryCommit(fork, snap));
        Assert.Equal("service", fork.LockedBranchId);
    }

    [Fact]
    public void F4_Solo_YesStarts3sAndCommitsBranch()
    {
        var session = StartVote(1);
        var fork = OpenFork();
        Assert.True(session.CastVote(0, VoteChoice.Yes));

        VoteSnapshot snap = session.GetSnapshot();
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, snap.RemainingCountdownTicks);

        snap = session.Step(CoopVoteSession.UnanimousCountdownTicks - 1);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
        snap = session.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.True(FeedYardVoteCommit.TryCommit(fork, snap));
    }

    [Fact]
    public void F4_AllSilent_NoAutoAcceptAfterTimeout()
    {
        var session = StartVote(2);
        var fork = OpenFork();

        VoteSnapshot snap = session.Step(CoopVoteSession.SilenceTimeoutTicks + 600);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(2, snap.AbstainedCount);
        Assert.Equal(0, snap.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
        Assert.False(fork.IsLocked);
    }

    [Fact]
    public void F4_SoloSilent_NoAutoAccept()
    {
        var session = StartVote(1);
        var fork = OpenFork();
        VoteSnapshot snap = session.Step(CoopVoteSession.SilenceTimeoutTicks + 600);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
    }

    [Fact]
    public void F4_OnlyNoVotes_NoAutoAcceptAfterSilenceOfOthers()
    {
        var session = StartVote(2);
        var fork = OpenFork();
        session.CastVote(0, VoteChoice.No);

        VoteSnapshot snap = session.Step(CoopVoteSession.SilenceTimeoutTicks + 600);
        Assert.Equal(1, snap.AbstainedCount);
        Assert.Equal(1, snap.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
    }

    [Fact]
    public void F4_NoVoteReturnsAbstainedPlayerToDenominatorAndResetsCountdown()
    {
        var session = StartVote(2);
        session.CastVote(0, VoteChoice.Yes);
        VoteSnapshot snap = session.Step(CoopVoteSession.SilenceTimeoutTicks + 30);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);

        Assert.True(session.CastVote(1, VoteChoice.No));
        snap = session.GetSnapshot();
        Assert.False(session.IsAbstained(1));
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);

        snap = session.Step(CoopVoteSession.SilenceTimeoutTicks + 30 + 600);
        Assert.Equal(VoteStatus.Active, snap.Status);
    }

    [Fact]
    public void F4_StrictMajorityWithNoVotes_Uses10sCountdown()
    {
        var session = StartVote(3);
        var fork = OpenFork();
        session.CastVote(0, VoteChoice.Yes);
        session.CastVote(1, VoteChoice.Yes);
        session.CastVote(2, VoteChoice.No);

        VoteSnapshot snap = session.Step(CoopVoteSession.SlowCountdownTicks - 1);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
        snap = session.Step(CoopVoteSession.SlowCountdownTicks);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.True(FeedYardVoteCommit.TryCommit(fork, snap));
    }

    [Fact]
    public void F4_Open_BoundaryEventOrderAtTimeout()
    {
        // 1) Г против на тике 30 с -> (Х+, Г−) —; даже промежуточного запуска 3 с нет.
        var noAtBoundary = StartVote(2);
        var noFork = OpenFork();
        Assert.True(noAtBoundary.CastVote(0, VoteChoice.Yes));
        Assert.True(noAtBoundary.QueueVote(1, VoteChoice.No, CoopVoteSession.SilenceTimeoutTicks));

        VoteSnapshot snap = noAtBoundary.Step(CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(1, snap.SilentCount);

        snap = noAtBoundary.Step(CoopVoteSession.SilenceTimeoutTicks);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(1, snap.NoCount);
        Assert.Equal(0, snap.SilentCount);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(2, snap.VotingPoolCount);

        snap = noAtBoundary.Step(CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.False(FeedYardVoteCommit.TryCommit(noFork, snap));
        Assert.False(noFork.IsLocked);

        // 2) Г за на тике 30 с -> (Х+, Г+) 3 с; в 33 с (Х+, Г+) 0 с, принято.
        var yesAtBoundary = StartVote(2);
        var yesFork = OpenFork();
        Assert.True(yesAtBoundary.CastVote(0, VoteChoice.Yes));
        Assert.True(yesAtBoundary.QueueVote(1, VoteChoice.Yes, CoopVoteSession.SilenceTimeoutTicks));

        snap = yesAtBoundary.Step(CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);

        snap = yesAtBoundary.Step(CoopVoteSession.SilenceTimeoutTicks);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, snap.RemainingCountdownTicks);
        Assert.Equal(2, snap.YesCount);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(2, snap.VotingPoolCount);

        long passTick = CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks;
        snap = yesAtBoundary.Step(passTick - 1);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(1, snap.RemainingCountdownTicks);
        snap = yesAtBoundary.Step(passTick);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.Equal(0, snap.RemainingCountdownTicks);
        Assert.True(FeedYardVoteCommit.TryCommit(yesFork, snap));
        Assert.Equal("service", yesFork.LockedBranchId);

        // 3) Г молчит на 30 с -> (Х+) 3 с; в 31 с (Х+) 2 с -> (Х+, Г−) —, в 33 с решения нет.
        var silentThenNo = StartVote(2);
        var silentThenNoFork = OpenFork();
        Assert.True(silentThenNo.CastVote(0, VoteChoice.Yes));

        snap = silentThenNo.Step(CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);

        snap = silentThenNo.Step(CoopVoteSession.SilenceTimeoutTicks);
        Assert.Equal(1, snap.VotingPoolCount);
        Assert.Equal(1, snap.AbstainedCount);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, snap.RemainingCountdownTicks);

        snap = silentThenNo.Step(CoopVoteSession.SilenceTimeoutTicks + 1 * SimTick.Hz);
        Assert.Equal(2 * SimTick.Hz, snap.RemainingCountdownTicks);
        Assert.True(silentThenNo.CastVote(1, VoteChoice.No));
        snap = silentThenNo.GetSnapshot();
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(1, snap.NoCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);

        snap = silentThenNo.Step(passTick);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.False(FeedYardVoteCommit.TryCommit(silentThenNoFork, snap));

        // 4) Оба молчат -> на 30 с пустой знаменатель () —; в 33 с по-прежнему нет решения.
        var allSilent = StartVote(2);
        var allSilentFork = OpenFork();
        snap = allSilent.Step(CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(2, snap.SilentCount);

        snap = allSilent.Step(CoopVoteSession.SilenceTimeoutTicks);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(0, snap.VotingPoolCount);
        Assert.Equal(2, snap.AbstainedCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);

        snap = allSilent.Step(passTick);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(0, snap.VotingPoolCount);
        Assert.False(FeedYardVoteCommit.TryCommit(allSilentFork, snap));

        // 5) Время/порядок отправки на клиенте не определяет результат на граничном тике.
        VoteSnapshot RunBoundaryOrder(bool hostFirst)
        {
            var s = StartVote(2);
            if (hostFirst)
            {
                Assert.True(s.QueueVote(0, VoteChoice.Yes, CoopVoteSession.SilenceTimeoutTicks));
                Assert.True(s.QueueVote(1, VoteChoice.Yes, CoopVoteSession.SilenceTimeoutTicks));
            }
            else
            {
                Assert.True(s.QueueVote(1, VoteChoice.Yes, CoopVoteSession.SilenceTimeoutTicks));
                Assert.True(s.QueueVote(0, VoteChoice.Yes, CoopVoteSession.SilenceTimeoutTicks));
            }
            return s.Step(CoopVoteSession.SilenceTimeoutTicks);
        }

        VoteSnapshot a = RunBoundaryOrder(hostFirst: true);
        VoteSnapshot b = RunBoundaryOrder(hostFirst: false);
        Assert.Equal(a.Status, b.Status);
        Assert.Equal(a.CountdownMode, b.CountdownMode);
        Assert.Equal(a.RemainingCountdownTicks, b.RemainingCountdownTicks);
        Assert.Equal(a.YesCount, b.YesCount);
        Assert.Equal(a.AbstainedCount, b.AbstainedCount);
    }

    // ---------- F6: отключение гостя во время голосования ----------
    // Разрыв с сохранением места моделируется как DisconnectParticipant(slot),
    // а удаление участника из сессии — как SetParticipant(slot, isNpc: false, isActive: false).

    [Fact]
    public void F6_GuestDisconnect_IsNotAYesVoteAndHostSessionContinues()
    {
        var session = StartVote(2);
        var fork = OpenFork();

        session.SetParticipant(1, isNpc: false, isActive: false);

        VoteSnapshot snap = session.GetSnapshot();
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(0, snap.YesCount);
        Assert.Equal(VoteChoice.None, session.GetVote(1));
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.False(session.CastVote(1, VoteChoice.Yes)); // отсутствующий не голосует

        snap = session.Step(CoopVoteSession.SilenceTimeoutTicks / 2);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(0, snap.YesCount);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, snap));
        Assert.False(fork.IsLocked);
    }

    [Fact]
    public void F6_HostVotesYesThenGuestDisconnects_SessionPassesByWorstCaseDeadline()
    {
        var session = StartVote(2);
        var fork = OpenFork();
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        session.Step(30);
        session.SetParticipant(1, isNpc: false, isActive: false);

        // Крайний срок при любом из открытых вариантов знаменателя: 30 с молчания + 3 с.
        long deadline = 30 + CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks;
        VoteSnapshot snap = session.Step(deadline);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.Equal(1, snap.YesCount);
        Assert.True(FeedYardVoteCommit.TryCommit(fork, snap));
    }

    [Fact]
    public void F6_GuestSilentFor30s_IsExcludedFromDenominator()
    {
        // Гость остаётся в сессии без ответа: молчание 30 с исключает его (F4).
        var session = StartVote(2);
        var fork = OpenFork();
        session.CastVote(0, VoteChoice.Yes);

        VoteSnapshot snap = session.Step(CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.Equal(2, snap.VotingPoolCount);
        snap = session.Step(CoopVoteSession.SilenceTimeoutTicks);
        Assert.True(session.IsAbstained(1));
        Assert.Equal(1, snap.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);

        snap = session.Step(CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.True(FeedYardVoteCommit.TryCommit(fork, snap));
    }

    [Fact]
    public void F6_Open_DenominatorImmediatelyAfterDisconnect()
    {
        var session = StartVote(2);
        var fork = OpenFork();
        Assert.True(session.CastVote(0, VoteChoice.Yes));

        long disconnectTick = 5 * SimTick.Hz;
        VoteSnapshot snap = session.Step(disconnectTick);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);

        // Разрыв в 5 с: место Г сохраняется, знаменатель не сжимается, игра за гостя не голосует.
        Assert.True(session.DisconnectParticipant(1));
        Assert.False(session.DisconnectParticipant(1));
        Assert.True(session.IsEligibleVoter(1));
        Assert.True(session.IsDisconnected(1));

        snap = session.GetSnapshot();
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(2, snap.EligibleCount);
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(1, snap.SilentCount);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.False(session.CastVote(1, VoteChoice.Yes));
        Assert.False(session.CastVote(1, VoteChoice.No));
        Assert.False(session.QueueVote(1, VoteChoice.Yes, disconnectTick + 1));

        // Срок молчания идёт от открытия (0 с), не от разрыва (5 с): вплоть до тика перед 30 с (Х+, Г·) —.
        snap = session.Step(CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);

        // В 30 с: (Х+) 3 с; в 33 с: (Х+) 0 с, принято.
        snap = session.Step(CoopVoteSession.SilenceTimeoutTicks);
        Assert.True(session.IsAbstained(1));
        Assert.Equal(1, snap.VotingPoolCount);
        Assert.Equal(1, snap.AbstainedCount);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, snap.RemainingCountdownTicks);

        long passTick = CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks;
        snap = session.Step(passTick - 1);
        Assert.Equal(VoteStatus.Active, snap.Status);
        snap = session.Step(passTick);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.Equal(0, snap.RemainingCountdownTicks);
        Assert.True(FeedYardVoteCommit.TryCommit(fork, snap));
        Assert.Equal("service", fork.LockedBranchId);
    }

    [Fact]
    public void F6_Open_GuestPriorVoteAfterDisconnect()
    {
        // 1) Г против, разрыв в 5 с -> (Х+, Г−) —; в 30 с и после ничья сохраняется.
        var tieSession = StartVote(2);
        var tieFork = OpenFork();
        Assert.True(tieSession.CastVote(0, VoteChoice.Yes));
        Assert.True(tieSession.CastVote(1, VoteChoice.No));
        tieSession.Step(5 * SimTick.Hz);

        Assert.True(tieSession.DisconnectParticipant(1));
        VoteSnapshot snap = tieSession.GetSnapshot();
        Assert.Equal(2, snap.EligibleCount);
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(1, snap.NoCount);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);

        snap = tieSession.Step(CoopVoteSession.SilenceTimeoutTicks);
        Assert.False(tieSession.IsAbstained(1));
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(1, snap.NoCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);

        snap = tieSession.Step(CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks + 120);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.False(FeedYardVoteCommit.TryCommit(tieFork, snap));

        // 2) Оба за с 4 с, разрыв в 5 с -> (Х+, Г+) 2 с; в 7 с (Х+, Г+) 0 с, принято без перезапуска.
        var passSession = StartVote(2);
        var passFork = OpenFork();
        passSession.Step(4 * SimTick.Hz);
        Assert.True(passSession.CastVote(0, VoteChoice.Yes));
        Assert.True(passSession.CastVote(1, VoteChoice.Yes));
        snap = passSession.Step(5 * SimTick.Hz);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(2 * SimTick.Hz, snap.RemainingCountdownTicks);

        Assert.True(passSession.DisconnectParticipant(1));
        snap = passSession.GetSnapshot();
        Assert.Equal(2, snap.YesCount);
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(2 * SimTick.Hz, snap.RemainingCountdownTicks);

        snap = passSession.Step(7 * SimTick.Hz - 1);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(1, snap.RemainingCountdownTicks);

        snap = passSession.Step(7 * SimTick.Hz);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.Equal(0, snap.RemainingCountdownTicks);
        Assert.True(FeedYardVoteCommit.TryCommit(passFork, snap));

        // 3) Контроль: вместо разрыва удалить Г в 5 с -> (Х+) 3 с; в 8 с (Х+) 0 с, принято.
        var removedSession = StartVote(2);
        var removedFork = OpenFork();
        Assert.True(removedSession.CastVote(0, VoteChoice.Yes));
        Assert.True(removedSession.CastVote(1, VoteChoice.No));
        removedSession.Step(5 * SimTick.Hz);

        removedSession.SetParticipant(1, isNpc: false, isActive: false);
        snap = removedSession.GetSnapshot();
        Assert.False(removedSession.IsEligibleVoter(1));
        Assert.Equal(1, snap.EligibleCount);
        Assert.Equal(1, snap.VotingPoolCount);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(0, snap.NoCount);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, snap.RemainingCountdownTicks);

        snap = removedSession.Step(8 * SimTick.Hz);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.Equal(0, snap.RemainingCountdownTicks);
        Assert.True(FeedYardVoteCommit.TryCommit(removedFork, snap));
    }

    private sealed record StubController(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }

    [Fact]
    public void F6_NotExpressible_DisconnectKeepingSeatAndPigHandover()
    {
        const ulong hostPeer = 10;
        const ulong guestPeer = 20;

        var litter = new LitterRelayState(new[] { new SiblingSeed(1, 12f), new SiblingSeed(2, 12f) }, runSeed: 42);
        var world = new SimWorldState(rng: new RngStreams(42));
        world.AddPig(new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 0));
        world.AddPig(new PigSnapshot(2, new Vector3(1, 0, 0), Vector3.Zero, 0));

        var assignments = new ControllerAssignments(world);
        assignments.Bind(1, new StubController(0, ControllerKind.Ai));
        assignments.Bind(2, new StubController(1, ControllerKind.Ai));

        var lifecycle = new PlayerLifecycle(
            litter,
            new SafeJoinGate(),
            new DeathClipTimeline(),
            assignments,
            (pigId, peerId) => new StubController(
                pigId == 1 ? 0 : 1,
                peerId == 0 ? ControllerKind.Ai : (peerId == hostPeer ? ControllerKind.Local : ControllerKind.Remote)));

        var host = lifecycle.Register(hostPeer, 0);
        var guest = lifecycle.Register(guestPeer, 1);
        Assert.Equal(SafeJoinStatus.Waiting, lifecycle.RequestJoin(hostPeer, 0)!.Value.Status);
        Assert.Equal(SafeJoinStatus.Waiting, lifecycle.RequestJoin(guestPeer, 0)!.Value.Status);
        lifecycle.ResolveJoins(0, JoinUnsafeFlags.None);
        lifecycle.QueueChoice(hostPeer, 1, 0);
        lifecycle.QueueChoice(guestPeer, 2, 0);
        lifecycle.AdvanceChoices(0, new Dictionary<int, Vector3>());
        assignments.BeginTick(); // tick 1: applies host & guest controllers

        Assert.Equal(PlayerLifecycleState.Controlling, host.State);
        Assert.Equal(1, host.PigId);
        Assert.Equal(PlayerLifecycleState.Controlling, guest.State);
        Assert.Equal(2, guest.PigId);
        Assert.Equal(ControllerKind.Remote, assignments.GetController(2).Kind);
        Assert.True(world.TryGetPig(2, out var pigBefore));
        Assert.Equal(guestPeer, pigBefore.ControllerPeerId);

        var session = new CoopVoteSession(initialTick: world.Tick);
        session.SetParticipant(0, ControllerKind.Local);
        session.SetParticipant(1, ControllerKind.Remote);
        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, Target)));
        var fork = OpenFork();
        Assert.True(session.CastVote(0, VoteChoice.Yes));

        // До разрыва на 5 с: место Г активно, его свиньёй управляет гость.
        long disconnectTick = world.Tick + 5 * SimTick.Hz;
        VoteSnapshot before = session.Step(disconnectTick);
        Assert.Equal(2, before.EligibleCount);
        Assert.Equal(2, before.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, before.CountdownMode);

        // Разрыв на 5 с: передача свиньи игре и сохранение места в голосовании.
        Assert.True(lifecycle.Disconnect(guestPeer, disconnectTick));
        Assert.True(session.DisconnectParticipant(1));
        while (world.Tick < disconnectTick + 1) assignments.BeginTick();

        Assert.Equal(PlayerLifecycleState.AwayFromSession, guest.State);
        Assert.Null(guest.PigId);
        Assert.Equal(0UL, litter.GetSibling(2)!.ControllerPeerId);
        Assert.True(world.TryGetPig(2, out var pigAfter));
        Assert.Equal(0UL, pigAfter.ControllerPeerId);
        Assert.Equal(ControllerKind.Ai, assignments.GetController(2).Kind);
        Assert.Equal(ControllerKind.Local, assignments.GetController(1).Kind);

        VoteSnapshot after = session.GetSnapshot();
        Assert.True(session.IsEligibleVoter(1));
        Assert.True(session.IsDisconnected(1));
        Assert.Equal(2, after.EligibleCount);
        Assert.Equal(2, after.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, after.CountdownMode);
        Assert.False(session.CastVote(1, VoteChoice.Yes));

        // Отсчёт молчания 30 с от открытия голосования -> (Х+) 3 с -> принятие в 33 с.
        long openTick = after.OpenedAtTick;
        VoteSnapshot beforeTimeout = session.Step(openTick + CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.Equal(2, beforeTimeout.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, beforeTimeout.CountdownMode);

        VoteSnapshot atTimeout = session.Step(openTick + CoopVoteSession.SilenceTimeoutTicks);
        Assert.True(session.IsAbstained(1));
        Assert.Equal(1, atTimeout.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, atTimeout.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, atTimeout.RemainingCountdownTicks);

        VoteSnapshot passed = session.Step(openTick + CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, passed.Status);
        Assert.True(FeedYardVoteCommit.TryCommit(fork, passed));
        Assert.Equal("service", fork.LockedBranchId);
        Assert.True(world.TryGetPig(2, out var pigAtEnd));
        Assert.Equal(0UL, pigAtEnd.ControllerPeerId);
        Assert.Equal(ControllerKind.Ai, assignments.GetController(2).Kind);
    }
}
