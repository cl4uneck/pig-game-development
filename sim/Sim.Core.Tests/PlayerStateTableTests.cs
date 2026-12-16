using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Табличный xUnit над PlayerLifecycle и LitterRelayState для каждой строки таблицы
/// «Игрок (контроллер)» §4 killtest-spec (R18–R22).
/// Источник: pig-game-base/design/killtest-spec.md, раздел 4.
/// </summary>
public class PlayerStateTableTests
{
    private const ulong Guest = 90;
    private const ulong Host = 10;
    private static readonly IReadOnlyDictionary<int, Vector3> NoPositions = new Dictionary<int, Vector3>();

    /// <summary>Идентификатор строки таблицы «Игрок (контроллер)» §4.</summary>
    public enum PlayerStateRow
    {
        /// <summary>Лобби → подключение, пул не пуст → Выбор сиблинга (R20).</summary>
        LobbyJoinPoolNonEmpty,
        /// <summary>Лобби → подключение, пул пуст → Отказ с причиной (R21).</summary>
        LobbyJoinPoolEmpty,
        /// <summary>Лобби → вернулся, прежняя свинья жива и NPC → Управляет свиньёй (R20).</summary>
        LobbyReturnToOwnLivePig,
        /// <summary>Выбор сиблинга → выбрал → Управляет свиньёй (R19).</summary>
        ChoiceExplicit,
        /// <summary>Выбор сиблинга → истекло coop.sibling_choice_seconds → Управляет свиньёй (R19).</summary>
        ChoiceTimeout,
        /// <summary>Управляет свиньёй → смерть → Ролик смерти (R18, R34).</summary>
        ControllingDeath,
        /// <summary>Ролик смерти → конец ролика, пул не пуст → Выбор сиблинга (R19, R34).</summary>
        DeathClipEndPoolNonEmpty,
        /// <summary>Ролик смерти → пропуск, пул не пуст → Выбор сиблинга (R19, R34).</summary>
        DeathClipSkipPoolNonEmpty,
        /// <summary>Ролик смерти → конец ролика, пул пуст → Выбыл (Журнал партии) (R21).</summary>
        DeathClipEndPoolEmpty,
        /// <summary>Ролик смерти → пропуск, пул пуст → Выбыл (Журнал партии) (R21).</summary>
        DeathClipSkipPoolEmpty,
        /// <summary>Выбыл (Журнал партии) → конец забега → Конец забега: бирка (R24).</summary>
        EliminatedRunEnd,
        /// <summary>Управляет свиньёй → гость вышел → Вне сессии; свинья → NPC (R22).</summary>
        ControllingGuestLeaves,
        /// <summary>Выбыл (Журнал партии) → наблюдение за живыми → запрещено (R21).</summary>
        EliminatedCannotSpectate,
    }

    public static IEnumerable<object[]> PlayerTable()
    {
        yield return new object[] { PlayerStateRow.LobbyJoinPoolNonEmpty, PlayerLifecycleState.Lobby, PlayerLifecycleState.ChoosingSibling, "R20" };
        yield return new object[] { PlayerStateRow.LobbyJoinPoolEmpty, PlayerLifecycleState.Lobby, PlayerLifecycleState.Lobby, "R21" };
        yield return new object[] { PlayerStateRow.LobbyReturnToOwnLivePig, PlayerLifecycleState.AwayFromSession, PlayerLifecycleState.Controlling, "R20" };
        yield return new object[] { PlayerStateRow.ChoiceExplicit, PlayerLifecycleState.ChoosingSibling, PlayerLifecycleState.Controlling, "R19" };
        yield return new object[] { PlayerStateRow.ChoiceTimeout, PlayerLifecycleState.ChoosingSibling, PlayerLifecycleState.Controlling, "R19" };
        yield return new object[] { PlayerStateRow.ControllingDeath, PlayerLifecycleState.Controlling, PlayerLifecycleState.DeathClip, "R18, R34" };
        yield return new object[] { PlayerStateRow.DeathClipEndPoolNonEmpty, PlayerLifecycleState.DeathClip, PlayerLifecycleState.ChoosingSibling, "R19, R34" };
        yield return new object[] { PlayerStateRow.DeathClipSkipPoolNonEmpty, PlayerLifecycleState.DeathClip, PlayerLifecycleState.ChoosingSibling, "R19, R34" };
        yield return new object[] { PlayerStateRow.DeathClipEndPoolEmpty, PlayerLifecycleState.DeathClip, PlayerLifecycleState.Eliminated, "R21" };
        yield return new object[] { PlayerStateRow.DeathClipSkipPoolEmpty, PlayerLifecycleState.DeathClip, PlayerLifecycleState.Eliminated, "R21" };
        yield return new object[] { PlayerStateRow.EliminatedRunEnd, PlayerLifecycleState.Eliminated, PlayerLifecycleState.RunEndTag, "R24" };
        yield return new object[] { PlayerStateRow.ControllingGuestLeaves, PlayerLifecycleState.Controlling, PlayerLifecycleState.AwayFromSession, "R22" };
        yield return new object[] { PlayerStateRow.EliminatedCannotSpectate, PlayerLifecycleState.Eliminated, PlayerLifecycleState.Eliminated, "R21" };
    }

    [Theory]
    [MemberData(nameof(PlayerTable))]
    public void PlayerControllerTable_RowLeadsToExpectedState(
        PlayerStateRow row, PlayerLifecycleState from, PlayerLifecycleState to, string rule)
    {
        var h = new Harness(row);
        h.Prepare(row);

        Assert.False(string.IsNullOrWhiteSpace(rule));
        Assert.Equal(from, h.Player.State);
        h.Trigger(row);

        Assert.Equal(to, h.Player.State);
    }

    // --- Построчные инварианты таблицы §4 «Игрок (контроллер)» ---

    [Fact]
    public void LobbyJoinPoolNonEmpty_StartsSiblingChoiceDeadline()
    {
        var h = new Harness(PlayerStateRow.LobbyJoinPoolNonEmpty);

        h.Join(Guest, 0);

        Assert.Equal(PlayerLifecycleState.ChoosingSibling, h.Player.State);
        Assert.True(h.Litter.IsAwaitingChoice(Guest));
        Assert.Equal(2, h.Litter.FreeSiblingCount);
        Assert.Empty(h.Assignments.Changes);
    }

    [Fact]
    public void LobbyJoinPoolEmpty_RejectsWithReasonAndNoChoiceDeadline()
    {
        var h = new Harness(PlayerStateRow.LobbyJoinPoolEmpty);

        SafeJoinDecision? decision = h.Lifecycle.RequestJoin(Guest, 0);

        Assert.NotNull(decision);
        Assert.Equal(SafeJoinStatus.Rejected, decision!.Value.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, decision.Value.Reason);
        Assert.Equal(0, decision.Value.FreeSlots);
        Assert.Equal(PlayerLifecycleState.Lobby, h.Player.State);
        Assert.False(h.Litter.IsAwaitingChoice(Guest));
        Assert.Empty(h.Assignments.Changes);
    }

    [Fact]
    public void LobbyReturnToOwnLivePig_TakesControlWithoutSiblingChoice()
    {
        var h = new Harness(PlayerStateRow.LobbyReturnToOwnLivePig);
        h.Join(Guest, 0);
        h.Lifecycle.QueueChoice(Guest, 1, 1);
        h.Lifecycle.AdvanceChoices(1, NoPositions);
        Assert.True(h.Lifecycle.Disconnect(Guest, 2));

        SafeJoinDecision? decision = h.Lifecycle.RequestJoin(Guest, 3);

        Assert.NotNull(decision);
        Assert.Equal(SafeJoinStatus.Admitted, decision!.Value.Status);
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, decision.Value.Reason);
        Assert.False(decision.Value.RequiresSiblingChoice);
        Assert.Equal(PlayerLifecycleState.Controlling, h.Player.State);
        Assert.Equal(1, h.Player.PigId);
        Assert.Equal(Guest, h.Litter.GetSibling(1)!.ControllerPeerId);
        Assert.True(h.Litter.GetSibling(1)!.IsAlive);
        Assert.False(h.Litter.IsAwaitingChoice(Guest));
    }

    [Fact]
    public void ChoiceExplicit_BindsChosenSibling()
    {
        var h = new Harness(PlayerStateRow.ChoiceExplicit);
        h.Join(Guest, 0);

        h.Lifecycle.QueueChoice(Guest, 2, 1);
        h.Lifecycle.AdvanceChoices(1, NoPositions);

        Assert.Equal(PlayerLifecycleState.Controlling, h.Player.State);
        Assert.Equal(2, h.Player.PigId);
        Assert.Equal(Guest, h.Litter.GetSibling(2)!.ControllerPeerId);
        Assert.False(h.Litter.IsAwaitingChoice(Guest));
    }

    [Fact]
    public void ChoiceTimeout_AutoPicksNearestSiblingAfterCoopSiblingChoiceSeconds()
    {
        var h = new Harness(PlayerStateRow.ChoiceTimeout);
        h.Join(Guest, 0);

        // coop.sibling_choice_seconds = 20 c при 30 Гц.
        Assert.Equal(20L * SimTick.Hz, h.Litter.ChoiceTimeoutTicks);
        h.Lifecycle.AdvanceChoices(h.Litter.ChoiceTimeoutTicks, NoPositions);

        Assert.Equal(PlayerLifecycleState.Controlling, h.Player.State);
        Assert.NotNull(h.Player.PigId);
        Assert.Equal(Guest, h.Litter.GetSibling(h.Player.PigId!.Value)!.ControllerPeerId);
        Assert.False(h.Litter.IsAwaitingChoice(Guest));
    }

    [Fact]
    public void ControllingDeath_StartsClipAndResetsPigProgressExactlyOnce()
    {
        var h = new Harness(PlayerStateRow.ControllingDeath);
        h.Join(Guest, 0);
        h.Lifecycle.QueueChoice(Guest, 1, 1);
        h.Lifecycle.AdvanceChoices(1, NoPositions);

        Assert.True(h.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));
        Assert.False(h.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));

        Assert.Equal(PlayerLifecycleState.DeathClip, h.Player.State);
        Assert.Null(h.Player.PigId);
        var pig = h.Litter.GetSibling(1)!;
        Assert.False(pig.IsAlive);
        Assert.Equal(0f, pig.WeightKg);
        Assert.Equal(0UL, pig.ControllerPeerId);
    }

    [Theory]
    [InlineData(PlayerStateRow.DeathClipEndPoolNonEmpty, true)]
    [InlineData(PlayerStateRow.DeathClipEndPoolNonEmpty, false)]
    [InlineData(PlayerStateRow.DeathClipEndPoolEmpty, true)]
    [InlineData(PlayerStateRow.DeathClipSkipPoolEmpty, false)]
    public void DeathClipEnd_SplitByRemainingPool(PlayerStateRow row, bool skip)
    {
        bool poolEmpty = row is PlayerStateRow.DeathClipEndPoolEmpty or PlayerStateRow.DeathClipSkipPoolEmpty;
        var h = new Harness(row);
        h.Join(Guest, 0);
        h.Lifecycle.QueueChoice(Guest, 1, 1);
        h.Lifecycle.AdvanceChoices(1, NoPositions);
        Assert.True(h.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));

        var outcome = h.Lifecycle.AdvanceDeathClip(Guest, skip ? 25 : 115, skip);

        if (poolEmpty)
        {
            Assert.Equal(PlayerLifecycleEvent.Eliminated, outcome);
            Assert.Equal(PlayerLifecycleState.Eliminated, h.Player.State);
            // Выбывший не может вернуться: повторный вход отклонён без решения гейта.
            Assert.Null(h.Lifecycle.RequestJoin(Guest, 120));
        }
        else
        {
            Assert.Equal(PlayerLifecycleEvent.ChoosingSibling, outcome);
            Assert.Equal(PlayerLifecycleState.ChoosingSibling, h.Player.State);
            Assert.True(h.Litter.IsAwaitingChoice(Guest));
            Assert.Null(h.Player.PigId);
        }
    }

    [Fact]
    public void EliminatedRunEnd_MovesToRunEndTag()
    {
        var h = new Harness(PlayerStateRow.EliminatedRunEnd);
        h.Join(Guest, 0);
        h.Lifecycle.QueueChoice(Guest, 1, 1);
        h.Lifecycle.AdvanceChoices(1, NoPositions);
        Assert.True(h.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));
        Assert.Equal(PlayerLifecycleEvent.Eliminated, h.Lifecycle.AdvanceDeathClip(Guest, 115));
        Assert.Equal(PlayerLifecycleState.Eliminated, h.Player.State);

        h.Lifecycle.EndRun();

        Assert.Equal(PlayerLifecycleState.RunEndTag, h.Player.State);
        Assert.Null(h.Player.PigId);
    }

    [Fact]
    public void ControllingGuestLeaves_PigBecomesAliveNpcExactlyOnce()
    {
        var h = new Harness(PlayerStateRow.ControllingGuestLeaves);
        h.Join(Guest, 0);
        h.Lifecycle.QueueChoice(Guest, 1, 1);
        h.Lifecycle.AdvanceChoices(1, NoPositions);

        Assert.True(h.Lifecycle.Disconnect(Guest, 2));
        Assert.False(h.Lifecycle.Disconnect(Guest, 2));

        Assert.Equal(PlayerLifecycleState.AwayFromSession, h.Player.State);
        Assert.Null(h.Player.PigId);
        var pig = h.Litter.GetSibling(1)!;
        Assert.True(pig.IsAlive);
        Assert.Equal(0UL, pig.ControllerPeerId);
        Assert.False(h.Litter.IsAwaitingChoice(Guest));
    }

    [Fact]
    public void EliminatedCannotSpectate_LivingPlayersKeepControl()
    {
        var h = new Harness(PlayerStateRow.EliminatedCannotSpectate);
        // Хост Other управляет живой свиньёй 2, гость гибнет на пустом пуле.
        h.Join(Guest, 0);
        h.Lifecycle.QueueChoice(Guest, 1, 1);
        h.Lifecycle.AdvanceChoices(1, NoPositions);
        h.Lifecycle.Register(Host, 1);
        h.Join(Host, 2);
        h.Lifecycle.QueueChoice(Host, 2, 3);
        h.Lifecycle.AdvanceChoices(3, NoPositions);
        Assert.True(h.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));
        Assert.Equal(PlayerLifecycleEvent.Eliminated, h.Lifecycle.AdvanceDeathClip(Guest, 115));
        int changesBefore = h.Assignments.Changes.Count;

        // Попытка наблюдения за живыми не даёт никакого перехода.
        Assert.Null(h.Lifecycle.RequestJoin(Guest, 200));
        h.Lifecycle.QueueChoice(Guest, 2, 200);
        h.Lifecycle.AdvanceChoices(200, NoPositions);
        h.Lifecycle.AdvanceDeathClip(Guest, 201);

        Assert.Equal(PlayerLifecycleState.Eliminated, h.Player.State);
        Assert.False(h.Litter.IsAwaitingChoice(Guest));
        Assert.Equal(Host, h.Litter.GetSibling(2)!.ControllerPeerId);
        Assert.True(h.Litter.GetSibling(2)!.IsAlive);
        Assert.Equal(changesBefore, h.Assignments.Changes.Count);
    }

    private sealed class Harness
    {
        public readonly LitterRelayState Litter;
        public readonly RecordingAssignments Assignments = new();
        public readonly PlayerLifecycle Lifecycle;
        public readonly PlayerLifecycle.Player Player;

        public Harness(PlayerStateRow row)
        {
            Litter = new LitterRelayState(
                Enumerable.Range(1, SiblingCountFor(row)).Select(id => new SiblingSeed(id, 12)), 123);
            Lifecycle = new PlayerLifecycle(Litter, new SafeJoinGate(), new DeathClipTimeline(), Assignments,
                (pig, peer) => new StubController(pig, peer == 0 ? ControllerKind.Ai : ControllerKind.Remote));
            Player = Lifecycle.Register(Guest, 0);
        }

        private static int SiblingCountFor(PlayerStateRow row) => row switch
        {
            // Пустой пул: отклонение входа в лобби (R21).
            PlayerStateRow.LobbyJoinPoolEmpty => 0,
            // Один сиблинг: смерть забирает последнюю свинью, пул пустеет.
            PlayerStateRow.ControllingDeath => 1,
            PlayerStateRow.LobbyReturnToOwnLivePig => 1,
            PlayerStateRow.DeathClipEndPoolEmpty => 1,
            PlayerStateRow.DeathClipSkipPoolEmpty => 1,
            PlayerStateRow.EliminatedRunEnd => 1,
            PlayerStateRow.ControllingGuestLeaves => 1,
            _ => 2,
        };

        public void Join(ulong peer, long tick)
        {
            Lifecycle.RequestJoin(peer, tick);
            Lifecycle.ResolveJoins(tick, JoinUnsafeFlags.None);
        }

        public void ChooseFirstPig()
        {
            Join(Guest, 0);
            Lifecycle.QueueChoice(Guest, 1, 1);
            Lifecycle.AdvanceChoices(1, NoPositions);
        }

        /// <summary>Достигает состояние «откуда» таблицы через реальный API.</summary>
        public void Prepare(PlayerStateRow row)
        {
            switch (row)
            {
                case PlayerStateRow.LobbyJoinPoolNonEmpty:
                case PlayerStateRow.LobbyJoinPoolEmpty:
                    break;
                case PlayerStateRow.LobbyReturnToOwnLivePig:
                    ChooseFirstPig();
                    Assert.True(Lifecycle.Disconnect(Guest, 2));
                    break;
                case PlayerStateRow.ChoiceExplicit:
                case PlayerStateRow.ChoiceTimeout:
                    Join(Guest, 0);
                    break;
                case PlayerStateRow.ControllingDeath:
                case PlayerStateRow.ControllingGuestLeaves:
                    ChooseFirstPig();
                    break;
                case PlayerStateRow.DeathClipEndPoolNonEmpty:
                case PlayerStateRow.DeathClipSkipPoolNonEmpty:
                case PlayerStateRow.DeathClipEndPoolEmpty:
                case PlayerStateRow.DeathClipSkipPoolEmpty:
                    ChooseFirstPig();
                    Assert.True(Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));
                    break;
                case PlayerStateRow.EliminatedRunEnd:
                    ChooseFirstPig();
                    Assert.True(Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));
                    Assert.Equal(PlayerLifecycleEvent.Eliminated, Lifecycle.AdvanceDeathClip(Guest, 115));
                    break;
                case PlayerStateRow.EliminatedCannotSpectate:
                    ChooseFirstPig();
                    Lifecycle.Register(Host, 1);
                    Join(Host, 2);
                    Lifecycle.QueueChoice(Host, 2, 3);
                    Lifecycle.AdvanceChoices(3, NoPositions);
                    Assert.True(Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));
                    Assert.Equal(PlayerLifecycleEvent.Eliminated, Lifecycle.AdvanceDeathClip(Guest, 115));
                    break;
                default:
                    throw new ArgumentOutOfRangeException(nameof(row), row, "Unknown player state table row.");
            }
        }

        /// <summary>Применяет событие/условие из строки таблицы.</summary>
        public void Trigger(PlayerStateRow row)
        {
            switch (row)
            {
                case PlayerStateRow.LobbyJoinPoolNonEmpty:
                case PlayerStateRow.LobbyJoinPoolEmpty:
                    Join(Guest, 0);
                    break;
                case PlayerStateRow.LobbyReturnToOwnLivePig:
                    Lifecycle.RequestJoin(Guest, 3);
                    break;
                case PlayerStateRow.ChoiceExplicit:
                    Lifecycle.QueueChoice(Guest, 2, 1);
                    Lifecycle.AdvanceChoices(1, NoPositions);
                    break;
                case PlayerStateRow.ChoiceTimeout:
                    Lifecycle.AdvanceChoices(Litter.ChoiceTimeoutTicks, NoPositions);
                    break;
                case PlayerStateRow.ControllingDeath:
                    Assert.True(Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));
                    break;
                case PlayerStateRow.DeathClipEndPoolNonEmpty:
                    Lifecycle.AdvanceDeathClip(Guest, 115);
                    break;
                case PlayerStateRow.DeathClipSkipPoolNonEmpty:
                    Lifecycle.AdvanceDeathClip(Guest, 25, skip: true);
                    break;
                case PlayerStateRow.DeathClipEndPoolEmpty:
                    Lifecycle.AdvanceDeathClip(Guest, 115);
                    break;
                case PlayerStateRow.DeathClipSkipPoolEmpty:
                    Lifecycle.AdvanceDeathClip(Guest, 25, skip: true);
                    break;
                case PlayerStateRow.EliminatedRunEnd:
                    Lifecycle.EndRun();
                    break;
                case PlayerStateRow.ControllingGuestLeaves:
                    Assert.True(Lifecycle.Disconnect(Guest, 2));
                    break;
                case PlayerStateRow.EliminatedCannotSpectate:
                    Assert.Null(Lifecycle.RequestJoin(Guest, 200));
                    Lifecycle.QueueChoice(Guest, 2, 200);
                    Lifecycle.AdvanceChoices(200, NoPositions);
                    Lifecycle.AdvanceDeathClip(Guest, 201);
                    break;
                default:
                    throw new ArgumentOutOfRangeException(nameof(row), row, "Unknown player state table row.");
            }
        }
    }

    private readonly record struct Change(long Tick, int PigId, ulong Peer, IController Controller);

    private sealed class RecordingAssignments : IControllerAssignments
    {
        public readonly List<Change> Changes = new();

        public IController GetController(int pigId) => new StubController(pigId, ControllerKind.Ai);

        public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
        {
            Changes.Add(new Change(tick, pigId, controllerPeerId, controller));
            return true;
        }
    }

    private sealed record StubController(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }
}
