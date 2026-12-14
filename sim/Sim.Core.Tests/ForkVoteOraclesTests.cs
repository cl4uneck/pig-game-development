using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Оракулы голосования развилки F3, F4, F6 (pig-game-base/design/m4-fork-vote-oracles.md).
/// Только тесты: продукционный код не меняется. F1, F2, F5, F7 требуют геометрии и сети и сюда не входят.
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

    [Fact(Skip = "OPEN F3: правило разрешения ничьей и повтора выбора в источнике не задано.")]
    public void F3_Open_TieBreakAndRevoteRule()
    {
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

    [Fact(Skip = "OPEN F4: момент отсчёта при совпадении событий на границе 30 с (голос ровно на тике таймаута) в источнике не определён.")]
    public void F4_Open_BoundaryEventOrderAtTimeout()
    {
    }

    // ---------- F6: отключение гостя во время голосования ----------
    // Разрыв моделируется как SetParticipant(slot, isNpc:false, isActive:false). Тесты не опираются
    // на открытые места: знаменатель сразу после разрыва и судьбу ранее поданного голоса гостя.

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

    [Fact(Skip = "OPEN F6: состав знаменателя сразу после разрыва гостя в источниках не определён.")]
    public void F6_Open_DenominatorImmediatelyAfterDisconnect()
    {
    }

    [Fact(Skip = "OPEN F6: судьба уже поданного гостем голоса при разрыве в источниках не определена.")]
    public void F6_Open_GuestPriorVoteAfterDisconnect()
    {
    }

    [Fact(Skip = "Не выражается через API: CoopVoteSession не различает разрыв (место ещё занято, ждёт 30 с) и удаление участника; передача управления свиньёй гостя игре - вне сима голосования.")]
    public void F6_NotExpressible_DisconnectKeepingSeatAndPigHandover()
    {
    }
}
