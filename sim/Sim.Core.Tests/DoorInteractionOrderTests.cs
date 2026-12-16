using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class DoorInteractionOrderTests
{
    private const ulong Epoch1 = 1UL;
    private const int DoorId = 101;
    private const int PlayerA = 1;
    private const int PlayerB = 2;
    private const ulong PeerA = 1001UL;
    private const ulong PeerB = 1002UL;

    private static DoorInteractionHost CreateHost(
        ulong epoch = Epoch1,
        long initialTick = 10,
        DoorState initialState = DoorState.Closed,
        ulong initialVersion = 4,
        bool blockedByCountermeasure = false,
        long? maxPastTicks = null,
        long? maxFutureTicks = null,
        LateCommandPolicy latePolicy = LateCommandPolicy.DeferToNextTick,
        int? maxDedupePerPlayer = null,
        System.Func<DoorEligibilityContext, DoorEligibilityResult>? gameplayCheck = null)
    {
        var config = new DoorHostConfig(
            epoch: epoch,
            initialTick: initialTick,
            maxPastTicks: maxPastTicks,
            maxFutureTicks: maxFutureTicks,
            latePolicy: latePolicy,
            maxDedupePerPlayer: maxDedupePerPlayer,
            gameplayEligibilityCheck: gameplayCheck);
        var host = new DoorInteractionHost(config);
        host.RegisterDoor(DoorId, initialState, initialVersion, blockedByCountermeasure);
        host.SetPlayerController(PlayerA, PeerA);
        host.SetPlayerController(PlayerB, PeerB);
        return host;
    }

    [Fact]
    public void Scenario01_SameTickConcurrentOpen_OrdersByPlayerId_AppliesFirstRejectsSecond()
    {
        var host = CreateHost();

        // Deliver B before A in network arrival order; both arrive before tick 10 queue closes.
        var cmdB = new DoorInteractionCommand(Epoch1, DoorId, PlayerB, commandSeq: 1, claimedTick: 10, DoorAction.Open, expectedVersion: 4);
        var cmdA = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 1, claimedTick: 10, DoorAction.Open, expectedVersion: 4);

        var receiptB = host.ReceiveCommand(cmdB, PeerB);
        var receiptA = host.ReceiveCommand(cmdA, PeerA);

        Assert.True(receiptB.AcceptedIntoQueue);
        Assert.Equal(10L, receiptB.AcceptTick);
        Assert.True(receiptA.AcceptedIntoQueue);
        Assert.Equal(10L, receiptA.AcceptTick);

        var tickResult = host.ProcessCurrentTick();

        Assert.Equal(10L, tickResult.Tick);
        Assert.Equal(2, tickResult.Outcomes.Count);

        // PlayerA (ID 1) must be processed before PlayerB (ID 2).
        Assert.Equal(PlayerA, tickResult.Outcomes[0].Key.PlayerId);
        Assert.Equal(DoorCommandStatus.Applied, tickResult.Outcomes[0].Status);
        Assert.Equal(5UL, tickResult.Outcomes[0].Version);
        Assert.Equal(DoorState.Open, tickResult.Outcomes[0].State);

        Assert.Equal(PlayerB, tickResult.Outcomes[1].Key.PlayerId);
        Assert.Equal(DoorCommandStatus.Rejected, tickResult.Outcomes[1].Status);
        Assert.Equal(DoorRejectionReason.VersionMismatch, tickResult.Outcomes[1].Reason);
        Assert.Equal(5UL, tickResult.Outcomes[1].Version);
        Assert.Equal(DoorState.Open, tickResult.Outcomes[1].State);

        var evt = Assert.Single(tickResult.EmittedEvents);
        Assert.Equal(Epoch1, evt.Epoch);
        Assert.Equal(DoorId, evt.ObjectId);
        Assert.Equal(5UL, evt.Version);
        Assert.Equal(10L, evt.Tick);
        Assert.Equal(PlayerA, evt.PlayerId);
        Assert.Equal(1UL, evt.CommandSeq);
        Assert.Equal(DoorState.Open, evt.State);

        Assert.True(host.TryGetDoorState(DoorId, out var doorState));
        Assert.Equal(5UL, doorState.Version);
        Assert.Equal(DoorState.Open, doorState.State);

        // Clients apply the authoritative stream and match host state.
        var clientA = new DoorClientReplica(Epoch1);
        var clientB = new DoorClientReplica(Epoch1);
        clientA.SeedObjectState(DoorId, DoorState.Closed, 4);
        clientB.SeedObjectState(DoorId, DoorState.Closed, 4);

        Assert.Equal(ClientEventApplyStatus.Applied, clientA.ApplyEvent(evt).Status);
        Assert.Equal(ClientEventApplyStatus.Applied, clientB.ApplyEvent(evt).Status);
        Assert.True(clientA.TryGetDoorState(DoorId, out var stateA));
        Assert.True(clientB.TryGetDoorState(DoorId, out var stateB));
        Assert.Equal(5UL, stateA.Version);
        Assert.Equal(DoorState.Open, stateA.State);
        Assert.Equal(stateA, stateB);
    }

    [Fact]
    public void Scenario02_DifferentAcceptTicks_ProcessesEarlierAcceptTickFirst_RegardlessOfPlayerIdOrClientClock()
    {
        // Case A: PlayerB (higher ID) accepted on tick T; PlayerA (lower ID, earlier claimedTick) accepted on tick T+1.
        var host = CreateHost(initialTick: 10);

        var cmdB = new DoorInteractionCommand(Epoch1, DoorId, PlayerB, commandSeq: 1, claimedTick: 10, DoorAction.Open, expectedVersion: 4);
        host.ReceiveCommand(cmdB, PeerB);
        var tick10 = host.ProcessCurrentTick();

        Assert.Single(tick10.EmittedEvents);
        Assert.Equal(5UL, tick10.EmittedEvents[0].Version);

        var cmdA = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 1, claimedTick: 8, DoorAction.Close, expectedVersion: 4);
        var receiptA = host.ReceiveCommand(cmdA, PeerA);
        Assert.True(receiptA.AcceptedIntoQueue);
        Assert.Equal(11L, receiptA.AcceptTick);

        var tick11 = host.ProcessCurrentTick();
        var outcomeA = Assert.Single(tick11.Outcomes);
        Assert.Equal(DoorCommandStatus.Rejected, outcomeA.Status);
        Assert.Equal(DoorRejectionReason.VersionMismatch, outcomeA.Reason);
        Assert.Equal(5UL, outcomeA.Version);
        Assert.Empty(tick11.EmittedEvents);

        // Case B: If first command on tick T is rejected without changing state, second on T+1 sees unchanged version 4 and succeeds.
        bool allowB = false;
        var host2 = CreateHost(initialTick: 10, gameplayCheck: ctx =>
            ctx.PlayerId == PlayerB && !allowB
                ? DoorEligibilityResult.Deny("too_far")
                : DoorEligibilityResult.Allow());

        host2.ReceiveCommand(cmdB, PeerB);
        var t10 = host2.ProcessCurrentTick();
        Assert.Equal(DoorCommandStatus.Rejected, t10.Outcomes[0].Status);
        Assert.Equal(DoorRejectionReason.GameplayConditionFailed, t10.Outcomes[0].Reason);
        Assert.Equal("too_far", t10.Outcomes[0].Detail);
        Assert.Empty(t10.EmittedEvents);

        var cmdAOpen = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 1, claimedTick: 9, DoorAction.Open, expectedVersion: 4);
        host2.ReceiveCommand(cmdAOpen, PeerA);
        var t11 = host2.ProcessCurrentTick();
        Assert.Equal(DoorCommandStatus.Applied, t11.Outcomes[0].Status);
        Assert.Equal(5UL, t11.Outcomes[0].Version);
        Assert.Equal(DoorState.Open, t11.Outcomes[0].State);
    }

    [Fact]
    public void Scenario03_DelayedCommandAfterQueueClosed_NeverInsertsRetroactively()
    {
        // Subcase 1: DeferToNextTick puts delayed command into tick T+1, where it sees v5 and rejects cleanly.
        var hostDefer = CreateHost(initialTick: 10, latePolicy: LateCommandPolicy.DeferToNextTick);
        var cmdA = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 1, claimedTick: 10, DoorAction.Open, expectedVersion: 4);
        var cmdBDelayed = new DoorInteractionCommand(Epoch1, DoorId, PlayerB, commandSeq: 1, claimedTick: 9, DoorAction.Open, expectedVersion: 4);

        hostDefer.ReceiveCommand(cmdA, PeerA);
        hostDefer.CloseCurrentTickQueue();
        Assert.False(hostDefer.IsCurrentTickQueueOpen);

        var receiptB = hostDefer.ReceiveCommand(cmdBDelayed, PeerB);
        Assert.True(receiptB.AcceptedIntoQueue);
        Assert.Equal(11L, receiptB.AcceptTick); // Deferred to next tick, NOT tick 10!

        var tick10 = hostDefer.ProcessCurrentTick();
        Assert.Single(tick10.Outcomes);
        Assert.Equal(PlayerA, tick10.Outcomes[0].Key.PlayerId);
        Assert.Equal(DoorCommandStatus.Applied, tick10.Outcomes[0].Status);
        Assert.Equal(5UL, tick10.Outcomes[0].Version);

        var tick11 = hostDefer.ProcessCurrentTick();
        Assert.Single(tick11.Outcomes);
        Assert.Equal(PlayerB, tick11.Outcomes[0].Key.PlayerId);
        Assert.Equal(DoorCommandStatus.Rejected, tick11.Outcomes[0].Status);
        Assert.Equal(DoorRejectionReason.VersionMismatch, tick11.Outcomes[0].Reason);
        Assert.Equal(5UL, tick11.Outcomes[0].Version);

        // Subcase 2: LateCommandPolicy.Reject rejects immediately when queue is closed.
        var hostReject = CreateHost(initialTick: 10, latePolicy: LateCommandPolicy.Reject);
        hostReject.ReceiveCommand(cmdA, PeerA);
        hostReject.CloseCurrentTickQueue();

        var rejectedReceipt = hostReject.ReceiveCommand(cmdBDelayed, PeerB);
        Assert.False(rejectedReceipt.AcceptedIntoQueue);
        Assert.NotNull(rejectedReceipt.ImmediateOutcome);
        Assert.Equal(DoorCommandStatus.Rejected, rejectedReceipt.ImmediateOutcome!.Value.Status);
        Assert.Equal(DoorRejectionReason.QueueClosed, rejectedReceipt.ImmediateOutcome!.Value.Reason);
    }

    [Fact]
    public void Scenario04_SameKeyRepeat_ReturnsSavedOutcomeForIdenticalAction_RejectsConflictingAction()
    {
        var host = CreateHost();
        var cmd = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 7, claimedTick: 10, DoorAction.Open, expectedVersion: 4);

        host.ReceiveCommand(cmd, PeerA);
        var tick10 = host.ProcessCurrentTick();
        Assert.Equal(DoorCommandStatus.Applied, tick10.Outcomes[0].Status);
        Assert.Equal(5UL, tick10.Outcomes[0].Version);
        Assert.Single(host.EmittedEvents);

        // Repeat 1: exact same key and content.
        var duplicateReceipt = host.ReceiveCommand(cmd, PeerA);
        Assert.False(duplicateReceipt.AcceptedIntoQueue);
        Assert.NotNull(duplicateReceipt.ImmediateOutcome);
        var dupOutcome = duplicateReceipt.ImmediateOutcome!.Value;
        Assert.True(dupOutcome.IsDuplicate);
        Assert.Equal(DoorCommandStatus.Applied, dupOutcome.Status);
        Assert.Equal(5UL, dupOutcome.Version);
        Assert.Equal(DoorState.Open, dupOutcome.State);
        Assert.Single(host.EmittedEvents);

        // Repeat 2: same (epoch, playerId, commandSeq) with DIFFERENT action -> rejected & logged.
        var conflicting = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 7, claimedTick: 11, DoorAction.Close, expectedVersion: 5);
        var conflictReceipt = host.ReceiveCommand(conflicting, PeerA);
        Assert.False(conflictReceipt.AcceptedIntoQueue);
        Assert.NotNull(conflictReceipt.ImmediateOutcome);
        var conflictOutcome = conflictReceipt.ImmediateOutcome!.Value;
        Assert.Equal(DoorCommandStatus.Rejected, conflictOutcome.Status);
        Assert.Equal(DoorRejectionReason.ConflictingCommandKey, conflictOutcome.Reason);
        Assert.Equal(5UL, conflictOutcome.Version);
        Assert.Equal(DoorState.Open, conflictOutcome.State);

        // Door state and emitted events must remain unchanged.
        Assert.True(host.TryGetDoorState(DoorId, out var door));
        Assert.Equal(5UL, door.Version);
        Assert.Equal(DoorState.Open, door.State);
        Assert.Single(host.EmittedEvents);
        Assert.Contains(host.DecisionLog, r => r.Reason == DoorRejectionReason.ConflictingCommandKey && r.CommandSeq == 7);
    }

    [Fact]
    public void Scenario05_LostController_WrongEpoch_AndOutOfWindow_AreRejectedWithoutMutation()
    {
        var host = CreateHost(epoch: 2, initialTick: 100, maxPastTicks: 15, maxFutureTicks: 5);

        // 1. Wrong epoch (old epoch 1).
        var wrongEpochCmd = new DoorInteractionCommand(epoch: 1, DoorId, PlayerA, commandSeq: 1, claimedTick: 100, DoorAction.Open, expectedVersion: 4);
        var epochReceipt = host.ReceiveCommand(wrongEpochCmd, PeerA);
        Assert.False(epochReceipt.AcceptedIntoQueue);
        Assert.Equal(DoorRejectionReason.EpochMismatch, epochReceipt.ImmediateOutcome!.Value.Reason);

        // 2. Outside past staleness window (100 - 80 = 20 > 15).
        var staleCmd = new DoorInteractionCommand(epoch: 2, DoorId, PlayerA, commandSeq: 2, claimedTick: 80, DoorAction.Open, expectedVersion: 4);
        var staleReceipt = host.ReceiveCommand(staleCmd, PeerA);
        Assert.False(staleReceipt.AcceptedIntoQueue);
        Assert.Equal(DoorRejectionReason.OutsideStalenessWindow, staleReceipt.ImmediateOutcome!.Value.Reason);

        // 3. Outside future window (106 - 100 = 6 > 5).
        var futureCmd = new DoorInteractionCommand(epoch: 2, DoorId, PlayerA, commandSeq: 3, claimedTick: 106, DoorAction.Open, expectedVersion: 4);
        var futureReceipt = host.ReceiveCommand(futureCmd, PeerA);
        Assert.False(futureReceipt.AcceptedIntoQueue);
        Assert.Equal(DoorRejectionReason.FutureTickOutOfWindow, futureReceipt.ImmediateOutcome!.Value.Reason);

        // 4. Lost controller: PlayerA disconnected (controllerPeerId -> 0) and later reassigned to PeerB.
        host.SetPlayerController(PlayerA, 0UL);
        var lostCmd = new DoorInteractionCommand(epoch: 2, DoorId, PlayerA, commandSeq: 4, claimedTick: 100, DoorAction.Open, expectedVersion: 4);
        var lostReceipt = host.ReceiveCommand(lostCmd, PeerA);
        Assert.False(lostReceipt.AcceptedIntoQueue);
        Assert.Equal(DoorRejectionReason.ControllerLost, lostReceipt.ImmediateOutcome!.Value.Reason);

        // 5. Pending command queued while authorized is rejected if controller changes before tick processes.
        host.SetPlayerController(PlayerA, PeerA);
        var queuedCmd = new DoorInteractionCommand(epoch: 2, DoorId, PlayerA, commandSeq: 5, claimedTick: 100, DoorAction.Open, expectedVersion: 4);
        var queuedReceipt = host.ReceiveCommand(queuedCmd, PeerA);
        Assert.True(queuedReceipt.AcceptedIntoQueue);

        host.SetPlayerController(PlayerA, 0UL);
        var tickResult = host.ProcessCurrentTick();
        var outcome = Assert.Single(tickResult.Outcomes);
        Assert.Equal(DoorCommandStatus.Rejected, outcome.Status);
        Assert.Equal(DoorRejectionReason.ControllerLost, outcome.Reason);

        Assert.True(host.TryGetDoorState(DoorId, out var door));
        Assert.Equal(4UL, door.Version);
        Assert.Equal(DoorState.Closed, door.State);
        Assert.Empty(host.EmittedEvents);
    }

    [Fact]
    public void Scenario06_PacketOrResponseLoss_RetriesWithSameKeyApplyAtMostOnce()
    {
        // Case A: First transmission lost before reaching host; retry succeeds once.
        var hostA = CreateHost(initialTick: 10);
        var cmd = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 12, claimedTick: 10, DoorAction.Open, expectedVersion: 4);

        hostA.AdvanceToTick(12); // Link recovers on tick 12.
        var r1 = hostA.ReceiveCommand(cmd, PeerA);
        Assert.True(r1.AcceptedIntoQueue);
        var tick12 = hostA.ProcessCurrentTick();
        Assert.Equal(DoorCommandStatus.Applied, tick12.Outcomes[0].Status);
        Assert.Equal(5UL, tick12.Outcomes[0].Version);
        Assert.Single(hostA.EmittedEvents);

        // Case B: Host saw and processed command, but response packet was lost; client retries with same key.
        var r2 = hostA.ReceiveCommand(cmd, PeerA);
        Assert.False(r2.AcceptedIntoQueue);
        Assert.NotNull(r2.ImmediateOutcome);
        Assert.True(r2.ImmediateOutcome!.Value.IsDuplicate);
        Assert.Equal(DoorCommandStatus.Applied, r2.ImmediateOutcome!.Value.Status);
        Assert.Equal(5UL, r2.ImmediateOutcome!.Value.Version);
        Assert.Equal(DoorState.Open, r2.ImmediateOutcome!.Value.State);
        Assert.Single(hostA.EmittedEvents);
    }

    [Fact]
    public void Scenario07_ClientHoldsOutOfOrderEvents_AppliesStrictlyInVersionOrder_IgnoresDuplicates()
    {
        var client = new DoorClientReplica(Epoch1);
        client.SeedObjectState(DoorId, DoorState.Closed, version: 4, tick: 10);

        var evt5 = new DoorChangeEvent(Epoch1, DoorId, version: 5, tick: 11, PlayerA, commandSeq: 1, DoorState.Open);
        var evt6 = new DoorChangeEvent(Epoch1, DoorId, version: 6, tick: 12, PlayerA, commandSeq: 2, DoorState.Closed);

        // Deliver event 6 before event 5.
        var res6 = client.ApplyEvent(evt6);
        Assert.Equal(ClientEventApplyStatus.Buffered, res6.Status);
        Assert.True(res6.NeedsRecovery);
        Assert.True(client.NeedsRecovery(DoorId));
        Assert.Equal(1, client.GetBufferedEventCount(DoorId));
        Assert.Empty(res6.AppliedEvents);
        Assert.True(client.TryGetDoorState(DoorId, out var stateBefore));
        Assert.Equal(4UL, stateBefore.Version);
        Assert.Equal(DoorState.Closed, stateBefore.State);

        // Deliver event 5 -> applies 5, then drains buffered 6 in order.
        var res5 = client.ApplyEvent(evt5);
        Assert.Equal(ClientEventApplyStatus.Applied, res5.Status);
        Assert.False(res5.NeedsRecovery);
        Assert.False(client.NeedsRecovery(DoorId));
        Assert.Equal(0, client.GetBufferedEventCount(DoorId));
        Assert.Equal(2, res5.AppliedEvents.Count);
        Assert.Equal(5UL, res5.AppliedEvents[0].Version);
        Assert.Equal(6UL, res5.AppliedEvents[1].Version);

        // Duplicate event 5 must be ignored.
        var res5Dup = client.ApplyEvent(evt5);
        Assert.Equal(ClientEventApplyStatus.IgnoredDuplicateOrStale, res5Dup.Status);
        Assert.Empty(res5Dup.AppliedEvents);

        Assert.True(client.TryGetDoorState(DoorId, out var finalState));
        Assert.Equal(6UL, finalState.Version);
        Assert.Equal(DoorState.Closed, finalState.State);
        Assert.Equal(new[] { 5UL, 6UL }, new List<DoorChangeEvent>(client.AppliedEventHistory).ConvertAll(e => e.Version));
    }

    [Fact]
    public void Scenario08_SnapshotClosesGap_IgnoresLateEventAndOlderSnapshot_TracksSkippedEffects()
    {
        var client = new DoorClientReplica(Epoch1);
        client.SeedObjectState(DoorId, DoorState.Closed, version: 4, tick: 10);

        var evt5 = new DoorChangeEvent(Epoch1, DoorId, version: 5, tick: 11, PlayerA, commandSeq: 1, DoorState.Open);
        var snap6 = new DoorWorldSnapshot(Epoch1, tick: 12, new[] { new DoorObjectSnapshot(DoorId, DoorState.Closed, version: 6) });
        var snap4 = new DoorWorldSnapshot(Epoch1, tick: 10, new[] { new DoorObjectSnapshot(DoorId, DoorState.Open, version: 4) });

        // Snapshot v6 arrives before event 5.
        var snapRes6 = client.ApplySnapshot(snap6);
        Assert.True(snapRes6.Accepted);
        var objRes6 = Assert.Single(snapRes6.ObjectResults);
        Assert.True(objRes6.InstalledBase);
        Assert.Equal(4UL, objRes6.PreviousVersion);
        Assert.Equal(6UL, objRes6.NewVersion);
        Assert.Equal(DoorState.Closed, objRes6.NewState);
        Assert.True(objRes6.HadUnreplayedGap);
        Assert.Equal(5UL, objRes6.SkippedFromVersion);
        Assert.Equal(6UL, objRes6.SkippedToVersion);

        // Late event 5 must be ignored.
        var evtRes5 = client.ApplyEvent(evt5);
        Assert.Equal(ClientEventApplyStatus.IgnoredDuplicateOrStale, evtRes5.Status);

        // Older snapshot v4 must not roll back state or version.
        var snapRes4 = client.ApplySnapshot(snap4);
        Assert.True(snapRes4.Accepted);
        var objRes4 = Assert.Single(snapRes4.ObjectResults);
        Assert.False(objRes4.InstalledBase);
        Assert.True(objRes4.IgnoredOlderOrEqual);

        Assert.True(client.TryGetDoorState(DoorId, out var finalState));
        Assert.Equal(6UL, finalState.Version);
        Assert.Equal(DoorState.Closed, finalState.State);
        Assert.Empty(client.AppliedEventHistory);
    }

    [Fact]
    public void Scenario09_LateJoin_BuffersEvent7BeforeSnapshot6_ThenApplies7AfterBaseInstalled()
    {
        var client = new DoorClientReplica(Epoch1);
        Assert.False(client.TryGetDoorState(DoorId, out _));

        var evt7 = new DoorChangeEvent(Epoch1, DoorId, version: 7, tick: 15, PlayerA, commandSeq: 3, DoorState.Open);
        var snap6 = new DoorWorldSnapshot(Epoch1, tick: 14, new[] { new DoorObjectSnapshot(DoorId, DoorState.Closed, version: 6) });

        // Event 7 arrives before snapshot 6.
        var evtRes7 = client.ApplyEvent(evt7);
        Assert.Equal(ClientEventApplyStatus.Buffered, evtRes7.Status);
        Assert.True(evtRes7.NeedsRecovery);
        Assert.Null(evtRes7.CurrentVersion);
        Assert.Equal(1, client.GetBufferedEventCount(DoorId));
        Assert.False(client.TryGetDoorState(DoorId, out _));

        // Snapshot 6 arrives -> installs base 6 and drains buffered event 7.
        var snapRes6 = client.ApplySnapshot(snap6);
        Assert.True(snapRes6.Accepted);
        var objRes = Assert.Single(snapRes6.ObjectResults);
        Assert.True(objRes.InstalledBase);
        Assert.Null(objRes.PreviousVersion);
        Assert.False(objRes.HadUnreplayedGap);
        var applied = Assert.Single(objRes.AppliedBufferedEvents);
        Assert.Equal(7UL, applied.Version);
        Assert.Equal(7UL, objRes.NewVersion);
        Assert.Equal(DoorState.Open, objRes.NewState);

        Assert.False(client.NeedsRecovery(DoorId));
        Assert.Equal(0, client.GetBufferedEventCount(DoorId));
        Assert.True(client.TryGetDoorState(DoorId, out var finalState));
        Assert.Equal(7UL, finalState.Version);
        Assert.Equal(DoorState.Open, finalState.State);
    }

    [Fact]
    public void Scenario10_CountermeasureBlockOrGameplayIneligibility_RejectsAtCurrentVersionWithoutChange()
    {
        // Case A: Door blocked by countermeasure.
        var hostBlocked = CreateHost(blockedByCountermeasure: true);
        var cmdA = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 1, claimedTick: 10, DoorAction.Open, expectedVersion: 4);
        hostBlocked.ReceiveCommand(cmdA, PeerA);
        var tickBlocked = hostBlocked.ProcessCurrentTick();

        Assert.Equal(DoorCommandStatus.Rejected, tickBlocked.Outcomes[0].Status);
        Assert.Equal(DoorRejectionReason.BlockedByCountermeasure, tickBlocked.Outcomes[0].Reason);
        Assert.Equal(4UL, tickBlocked.Outcomes[0].Version);
        Assert.Empty(tickBlocked.EmittedEvents);

        // Case B: Player fails gameplay eligibility check (e.g. breed/distance/lock) even at matching version 4.
        var hostIneligible = CreateHost(gameplayCheck: ctx =>
            ctx.PlayerId == PlayerB
                ? DoorEligibilityResult.Deny("breed_cannot_pry_latch")
                : DoorEligibilityResult.Allow());

        var cmdB = new DoorInteractionCommand(Epoch1, DoorId, PlayerB, commandSeq: 1, claimedTick: 10, DoorAction.Open, expectedVersion: 4);
        hostIneligible.ReceiveCommand(cmdB, PeerB);
        var tickIneligible = hostIneligible.ProcessCurrentTick();

        Assert.Equal(DoorCommandStatus.Rejected, tickIneligible.Outcomes[0].Status);
        Assert.Equal(DoorRejectionReason.GameplayConditionFailed, tickIneligible.Outcomes[0].Reason);
        Assert.Equal("breed_cannot_pry_latch", tickIneligible.Outcomes[0].Detail);
        Assert.Equal(4UL, tickIneligible.Outcomes[0].Version);
        Assert.Empty(tickIneligible.EmittedEvents);
        Assert.True(hostIneligible.TryGetDoorState(DoorId, out var door));
        Assert.Equal(4UL, door.Version);
        Assert.Equal(DoorState.Closed, door.State);
    }

    [Fact]
    public void SamePlayerMultipleCommandsInOneTick_OrderByCommandSeq_AndExplicitActionNoToggle()
    {
        var host = CreateHost(initialState: DoorState.Closed, initialVersion: 4);

        var seq2Close = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 2, claimedTick: 10, DoorAction.Close, expectedVersion: 5);
        var seq1Open = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 1, claimedTick: 10, DoorAction.Open, expectedVersion: 4);
        var seq3CloseNoop = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 3, claimedTick: 10, DoorAction.Close, expectedVersion: 6);

        // Deliver out of sequence order within same tick.
        host.ReceiveCommand(seq3CloseNoop, PeerA);
        host.ReceiveCommand(seq2Close, PeerA);
        host.ReceiveCommand(seq1Open, PeerA);

        var tick10 = host.ProcessCurrentTick();
        Assert.Equal(3, tick10.Outcomes.Count);

        Assert.Equal(1UL, tick10.Outcomes[0].Key.CommandSeq);
        Assert.Equal(DoorCommandStatus.Applied, tick10.Outcomes[0].Status);
        Assert.Equal(5UL, tick10.Outcomes[0].Version);

        Assert.Equal(2UL, tick10.Outcomes[1].Key.CommandSeq);
        Assert.Equal(DoorCommandStatus.Applied, tick10.Outcomes[1].Status);
        Assert.Equal(6UL, tick10.Outcomes[1].Version);

        // Action Close on an already-Closed door is explicit (not a toggle) -> NoChange, no version bump, no event.
        Assert.Equal(3UL, tick10.Outcomes[2].Key.CommandSeq);
        Assert.Equal(DoorCommandStatus.NoChange, tick10.Outcomes[2].Status);
        Assert.Equal(DoorRejectionReason.AlreadyInTargetState, tick10.Outcomes[2].Reason);
        Assert.Equal(6UL, tick10.Outcomes[2].Version);

        Assert.Equal(2, tick10.EmittedEvents.Count);
        Assert.True(host.TryGetDoorState(DoorId, out var door));
        Assert.Equal(6UL, door.Version);
        Assert.Equal(DoorState.Closed, door.State);
    }

    [Fact]
    public void SpoofedPlayerIdAndDedupeEvictionSafeRefusal()
    {
        var host = CreateHost(maxDedupePerPlayer: 2);

        // PeerB claims to be PlayerA -> rejected as ControllerLost (host binds peer to player, ignoring client claim).
        var spoofed = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, commandSeq: 1, claimedTick: 10, DoorAction.Open, expectedVersion: 4);
        var spoofReceipt = host.ReceiveCommand(spoofed, PeerB);
        Assert.False(spoofReceipt.AcceptedIntoQueue);
        Assert.Equal(DoorRejectionReason.ControllerLost, spoofReceipt.ImmediateOutcome!.Value.Reason);

        // Process 3 sequential commands for PlayerA with maxDedupePerPlayer = 2 so seq 1 is evicted.
        host.ReceiveCommand(new DoorInteractionCommand(Epoch1, DoorId, PlayerA, 1, 10, DoorAction.Open, 4), PeerA);
        host.ProcessCurrentTick();
        host.ReceiveCommand(new DoorInteractionCommand(Epoch1, DoorId, PlayerA, 2, 11, DoorAction.Close, 5), PeerA);
        host.ProcessCurrentTick();
        host.ReceiveCommand(new DoorInteractionCommand(Epoch1, DoorId, PlayerA, 3, 12, DoorAction.Open, 6), PeerA);
        host.ProcessCurrentTick();

        // Retry of evicted seq 1 must safely refuse with DedupeHistoryUnavailable rather than re-applying.
        var evictedRetry = host.ReceiveCommand(new DoorInteractionCommand(Epoch1, DoorId, PlayerA, 1, 10, DoorAction.Open, 4), PeerA);
        Assert.False(evictedRetry.AcceptedIntoQueue);
        Assert.Equal(DoorCommandStatus.Rejected, evictedRetry.ImmediateOutcome!.Value.Status);
        Assert.Equal(DoorRejectionReason.DedupeHistoryUnavailable, evictedRetry.ImmediateOutcome!.Value.Reason);
    }

    [Fact]
    public void ClientSnapshotOmissionLeavesUntrackedObjectIntact_AndWrongEpochIgnored()
    {
        const int otherDoorId = 202;
        var client = new DoorClientReplica(Epoch1, maxBufferedEventsPerObject: 1);
        client.SeedObjectState(DoorId, DoorState.Closed, 4, 10);
        client.SeedObjectState(otherDoorId, DoorState.Open, 9, 10);

        // Snapshot omits otherDoorId: must NOT delete or close otherDoorId.
        var partialSnap = new DoorWorldSnapshot(Epoch1, 11, new[] { new DoorObjectSnapshot(DoorId, DoorState.Open, 5) });
        var snapResult = client.ApplySnapshot(partialSnap);
        Assert.True(snapResult.Accepted);
        Assert.True(client.TryGetDoorState(otherDoorId, out var otherDoor));
        Assert.Equal(9UL, otherDoor.Version);
        Assert.Equal(DoorState.Open, otherDoor.State);

        // Wrong epoch event and snapshot ignored.
        var oldEpochEvt = new DoorChangeEvent(epoch: 99, DoorId, 6, 12, PlayerA, 1, DoorState.Closed);
        Assert.Equal(ClientEventApplyStatus.IgnoredWrongEpoch, client.ApplyEvent(oldEpochEvt).Status);
        var oldEpochSnap = new DoorWorldSnapshot(epoch: 99, 12, new[] { new DoorObjectSnapshot(DoorId, DoorState.Closed, 8) });
        Assert.True(client.ApplySnapshot(oldEpochSnap).IgnoredWrongEpoch);

        // Buffer cap enforced while retaining recovery state.
        var evt7 = new DoorChangeEvent(Epoch1, DoorId, 7, 13, PlayerA, 2, DoorState.Closed);
        var evt8 = new DoorChangeEvent(Epoch1, DoorId, 8, 14, PlayerA, 3, DoorState.Open);
        Assert.Equal(ClientEventApplyStatus.Buffered, client.ApplyEvent(evt7).Status);
        var fullRes = client.ApplyEvent(evt8);
        Assert.Equal(ClientEventApplyStatus.RejectedBufferFull, fullRes.Status);
        Assert.True(fullRes.NeedsRecovery);
    }

    [Fact]
    public void HostAndClientEndToEnd_CaptureSnapshotResolvesGapAndMatchesHost()
    {
        var host = CreateHost(initialTick: 20, initialState: DoorState.Closed, initialVersion: 1);
        var client = new DoorClientReplica(Epoch1);
        client.SeedObjectState(DoorId, DoorState.Closed, 1, 20);

        host.ReceiveCommand(new DoorInteractionCommand(Epoch1, DoorId, PlayerA, 1, 20, DoorAction.Open, 1), PeerA);
        var t20 = host.ProcessCurrentTick();
        host.ReceiveCommand(new DoorInteractionCommand(Epoch1, DoorId, PlayerA, 2, 21, DoorAction.Close, 2), PeerA);
        var t21 = host.ProcessCurrentTick();

        var snapAfter21 = host.CaptureSnapshot();
        Assert.Equal(21L, snapAfter21.Tick);

        host.ReceiveCommand(new DoorInteractionCommand(Epoch1, DoorId, PlayerB, 1, 22, DoorAction.Open, 3), PeerB);
        var t22 = host.ProcessCurrentTick();

        // Client misses t20/t21 events, receives t22 event first, then snapAfter21.
        Assert.Equal(ClientEventApplyStatus.Buffered, client.ApplyEvent(t22.EmittedEvents[0]).Status);
        var snapRes = client.ApplySnapshot(snapAfter21);
        Assert.True(snapRes.Accepted);
        var obj = Assert.Single(snapRes.ObjectResults);
        Assert.True(obj.HadUnreplayedGap);
        Assert.Single(obj.AppliedBufferedEvents);

        Assert.True(host.TryGetDoorState(DoorId, out var hostState));
        Assert.True(client.TryGetDoorState(DoorId, out var clientState));
        Assert.Equal(hostState.Version, clientState.Version);
        Assert.Equal(hostState.State, clientState.State);
    }

    [Fact]
    public void IdenticalAcceptLogAcrossDifferentArrivalOrders_ProducesIdenticalDecisionsAndEvents()
    {
        var cmdA1 = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, 1, 10, DoorAction.Open, 4);
        var cmdA2 = new DoorInteractionCommand(Epoch1, DoorId, PlayerA, 2, 10, DoorAction.Close, 5);
        var cmdB1 = new DoorInteractionCommand(Epoch1, DoorId, PlayerB, 1, 10, DoorAction.Open, 4);

        var host1 = CreateHost();
        host1.ReceiveCommand(cmdA1, PeerA);
        host1.ReceiveCommand(cmdA2, PeerA);
        host1.ReceiveCommand(cmdB1, PeerB);
        var res1 = host1.ProcessCurrentTick();

        var host2 = CreateHost();
        host2.ReceiveCommand(cmdB1, PeerB);
        host2.ReceiveCommand(cmdA2, PeerA);
        host2.ReceiveCommand(cmdA1, PeerA);
        var res2 = host2.ProcessCurrentTick();

        Assert.Equal(res1.Outcomes, res2.Outcomes);
        Assert.Equal(res1.EmittedEvents, res2.EmittedEvents);
        Assert.Equal(host1.DecisionLog, host2.DecisionLog);
    }

    [Fact]
    public void ClientConflictingBufferedEventAndResetForEpoch_BehaveSafely()
    {
        var client = new DoorClientReplica(Epoch1);
        client.SeedObjectState(DoorId, DoorState.Closed, 4, 10);

        var evt6a = new DoorChangeEvent(Epoch1, DoorId, 6, 12, PlayerA, 1, DoorState.Open);
        var evt6b = new DoorChangeEvent(Epoch1, DoorId, 6, 12, PlayerB, 2, DoorState.Closed);

        Assert.Equal(ClientEventApplyStatus.Buffered, client.ApplyEvent(evt6a).Status);
        // Exact duplicate of buffered event 6a.
        Assert.Equal(ClientEventApplyStatus.IgnoredDuplicateOrStale, client.ApplyEvent(evt6a).Status);
        // Conflicting content for buffered version 6 must be ignored without replacing 6a.
        Assert.Equal(ClientEventApplyStatus.IgnoredConflictingBufferedVersion, client.ApplyEvent(evt6b).Status);

        var evt5 = new DoorChangeEvent(Epoch1, DoorId, 5, 11, PlayerA, 0, DoorState.Closed);
        var applied = client.ApplyEvent(evt5);
        Assert.Equal(2, applied.AppliedEvents.Count);
        Assert.Equal(DoorState.Open, applied.CurrentState);
        Assert.Equal(6UL, applied.CurrentVersion);

        client.ResetForEpoch(2UL);
        Assert.Equal(2UL, client.Epoch);
        Assert.False(client.TryGetDoorState(DoorId, out _));
        Assert.Empty(client.AppliedEventHistory);
    }
}
