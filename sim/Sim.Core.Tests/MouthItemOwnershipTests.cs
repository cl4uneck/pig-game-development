using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class MouthItemOwnershipTests
{
    private static readonly IntVector3Mm Origin = new(0, 0, 0);
    private static readonly IntVector3Mm PosA = new(1200, 0, -450);
    private static readonly IntVector3Mm PosB = new(-800, 250, 3100);
    private static readonly IntVector3Mm DropPos = new(4200, 100, -1750);

    [Fact]
    public void CarryC01ToC05_TakeReleaseAndOccupiedSlotRules_PreserveSingleItemPerPigAndWorldAccounting()
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);
        ownership.RegisterItem("PROP-B", PosB);
        ownership.VerifyInvariants();

        // CARRY-C01: Empty PIG-1 takes PROP-A; PROP-B remains untouched in world.
        var takeA = ownership.Apply(MouthItemCommand.Take(1, playerSlot: 0, sequence: 0, "PROP-A", hasConfirmedContact: true));
        Assert.True(takeA.Applied);
        Assert.Equal(1, takeA.PigId);
        Assert.Equal("PROP-A", takeA.ItemId);
        Assert.Null(takeA.WorldPosition);
        AssertInMouth(ownership, "PROP-A", pigId: 1);
        AssertInWorld(ownership, "PROP-B", PosB);
        Assert.Equal(2, ownership.ItemCount);
        ownership.VerifyInvariants();

        // CARRY-C03: PIG-1 holding PROP-A tries to take PROP-B -> rejected, no replacement/inventory.
        var takeBWhileFull = ownership.Apply(MouthItemCommand.Take(2, playerSlot: 0, sequence: 1, "PROP-B", hasConfirmedContact: true));
        Assert.False(takeBWhileFull.Applied);
        Assert.Equal(MouthItemRejectionReason.MouthOccupied, takeBWhileFull.RejectionReason);
        AssertInMouth(ownership, "PROP-A", pigId: 1);
        AssertInWorld(ownership, "PROP-B", PosB);
        ownership.VerifyInvariants();

        // Repeat take of same item by owner -> rejected, owner unchanged.
        var repeatTakeA = ownership.Apply(MouthItemCommand.Take(3, playerSlot: 0, sequence: 2, "PROP-A", hasConfirmedContact: true));
        Assert.False(repeatTakeA.Applied);
        Assert.Equal(MouthItemRejectionReason.AlreadyHeldByPig, repeatTakeA.RejectionReason);
        AssertInMouth(ownership, "PROP-A", pigId: 1);
        ownership.VerifyInvariants();

        // CARRY-C02 & C04: Release PROP-A to confirmed world position, take PROP-B, then reject PROP-A.
        var releaseA = ownership.Apply(MouthItemCommand.Release(4, playerSlot: 0, sequence: 3, DropPos, placementConfirmed: true));
        Assert.True(releaseA.Applied);
        Assert.Equal("PROP-A", releaseA.ItemId);
        Assert.Equal(DropPos, releaseA.WorldPosition);
        Assert.True(ownership.IsMouthEmpty(1));
        AssertInWorld(ownership, "PROP-A", DropPos);
        AssertInWorld(ownership, "PROP-B", PosB);

        var takeB = ownership.Apply(MouthItemCommand.Take(5, playerSlot: 0, sequence: 4, "PROP-B", hasConfirmedContact: true));
        Assert.True(takeB.Applied);
        AssertInMouth(ownership, "PROP-B", pigId: 1);

        var takeAAfterB = ownership.Apply(MouthItemCommand.Take(6, playerSlot: 0, sequence: 5, "PROP-A", hasConfirmedContact: true));
        Assert.False(takeAAfterB.Applied);
        Assert.Equal(MouthItemRejectionReason.MouthOccupied, takeAAfterB.RejectionReason);
        AssertInMouth(ownership, "PROP-B", pigId: 1);
        AssertInWorld(ownership, "PROP-A", DropPos);

        // CARRY-C05: Release PROP-B and pick up PROP-B again deterministically.
        var releaseB = ownership.Apply(MouthItemCommand.Release(7, playerSlot: 0, sequence: 6, PosB, placementConfirmed: true));
        Assert.True(releaseB.Applied);
        Assert.True(ownership.IsMouthEmpty(1));
        AssertInWorld(ownership, "PROP-B", PosB);

        var retakeB = ownership.Apply(MouthItemCommand.Take(8, playerSlot: 0, sequence: 7, "PROP-B", hasConfirmedContact: true));
        Assert.True(retakeB.Applied);
        AssertInMouth(ownership, "PROP-B", pigId: 1);
        Assert.Equal(2, ownership.ItemCount);
        ownership.VerifyInvariants();
    }

    [Fact]
    public void MissingContact_DoesNotChangeOwnerOrRemoveItemFromWorld()
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);

        var noContact = ownership.Apply(MouthItemCommand.Take(1, playerSlot: 0, sequence: 0, "PROP-A", hasConfirmedContact: false));
        Assert.False(noContact.Applied);
        Assert.Equal(MouthItemRejectionReason.NoContact, noContact.RejectionReason);
        Assert.True(ownership.IsMouthEmpty(1));
        AssertInWorld(ownership, "PROP-A", PosA);
        ownership.VerifyInvariants();
    }

    [Fact]
    public void RejectedPlacement_DoesNotLoseItem_AndSubsequentConfirmedReleasePlacesIt()
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);

        Assert.True(ownership.Apply(MouthItemCommand.Take(1, playerSlot: 0, sequence: 0, "PROP-A", hasConfirmedContact: true)).Applied);
        AssertInMouth(ownership, "PROP-A", pigId: 1);

        // Placement fails (e.g. blocked geometry): slot stays occupied, item stays carried and not lost.
        var rejectedRelease = ownership.Apply(MouthItemCommand.Release(2, playerSlot: 0, sequence: 1, DropPos, placementConfirmed: false));
        Assert.False(rejectedRelease.Applied);
        Assert.Equal(MouthItemRejectionReason.PlacementRejected, rejectedRelease.RejectionReason);
        Assert.Equal("PROP-A", rejectedRelease.ItemId);
        Assert.Null(rejectedRelease.WorldPosition);
        AssertInMouth(ownership, "PROP-A", pigId: 1);
        Assert.False(ownership.IsMouthEmpty(1));
        ownership.VerifyInvariants();

        // Another pig still cannot take PROP-A while placement failed.
        var otherTake = ownership.Apply(MouthItemCommand.Take(3, playerSlot: 1, sequence: 0, "PROP-A", hasConfirmedContact: true));
        Assert.False(otherTake.Applied);
        Assert.Equal(MouthItemRejectionReason.ItemAlreadyCarried, otherTake.RejectionReason);
        AssertInMouth(ownership, "PROP-A", pigId: 1);

        // Now confirmed placement succeeds and returns the exact same item to the world position.
        var validRelease = ownership.Apply(MouthItemCommand.Release(4, playerSlot: 0, sequence: 2, DropPos, placementConfirmed: true));
        Assert.True(validRelease.Applied);
        Assert.Equal("PROP-A", validRelease.ItemId);
        Assert.Equal(DropPos, validRelease.WorldPosition);
        Assert.True(ownership.IsMouthEmpty(1));
        AssertInWorld(ownership, "PROP-A", DropPos);
        ownership.VerifyInvariants();
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void TwoPlayersTakeSameTargetOnSameTick_ReverseDelivery_DeterministicSingleOwnerThenReleaseAndPickupByOther(
        bool reverseDelivery)
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);

        var cmdPlayer0 = MouthItemCommand.Take(tick: 10, playerSlot: 0, sequence: 0, "PROP-A", hasConfirmedContact: true);
        var cmdPlayer1 = MouthItemCommand.Take(tick: 10, playerSlot: 1, sequence: 0, "PROP-A", hasConfirmedContact: true);

        if (reverseDelivery)
        {
            Assert.True(ownership.TryEnqueue(cmdPlayer1));
            Assert.True(ownership.TryEnqueue(cmdPlayer0));
        }
        else
        {
            Assert.True(ownership.TryEnqueue(cmdPlayer0));
            Assert.True(ownership.TryEnqueue(cmdPlayer1));
        }

        IReadOnlyList<MouthItemCommandOutcome> tick10Outcomes = ownership.StepThrough(10);
        Assert.Equal(2, tick10Outcomes.Count);

        // CommandQueue drains slot 0 before slot 1 regardless of arrival order.
        Assert.Equal(0, tick10Outcomes[0].QueueCommand.PlayerSlot);
        Assert.True(tick10Outcomes[0].Applied);
        Assert.Equal(1, tick10Outcomes[0].PigId);
        Assert.Equal("PROP-A", tick10Outcomes[0].ItemId);

        Assert.Equal(1, tick10Outcomes[1].QueueCommand.PlayerSlot);
        Assert.False(tick10Outcomes[1].Applied);
        Assert.Equal(2, tick10Outcomes[1].PigId);
        Assert.Equal(MouthItemRejectionReason.ItemAlreadyCarried, tick10Outcomes[1].RejectionReason);

        AssertInMouth(ownership, "PROP-A", pigId: 1);
        Assert.True(ownership.IsMouthEmpty(2));
        ownership.VerifyInvariants();

        // Owner releases PROP-A at DropPos.
        Assert.True(ownership.TryEnqueue(MouthItemCommand.Release(
            tick: 11,
            playerSlot: 0,
            sequence: 1,
            DropPos,
            placementConfirmed: true,
            expectedItemId: "PROP-A")));
        IReadOnlyList<MouthItemCommandOutcome> tick11Outcomes = ownership.StepThrough(11);
        var releaseOutcome = Assert.Single(tick11Outcomes);
        Assert.True(releaseOutcome.Applied);
        Assert.Equal(DropPos, releaseOutcome.WorldPosition);
        Assert.True(ownership.IsMouthEmpty(1));
        Assert.True(ownership.IsMouthEmpty(2));
        AssertInWorld(ownership, "PROP-A", DropPos);
        ownership.VerifyInvariants();

        // The second pig can now pick up the released item.
        Assert.True(ownership.TryEnqueue(MouthItemCommand.Take(
            tick: 12,
            playerSlot: 1,
            sequence: 1,
            "PROP-A",
            hasConfirmedContact: true)));
        IReadOnlyList<MouthItemCommandOutcome> tick12Outcomes = ownership.StepThrough(12);
        var secondTakeOutcome = Assert.Single(tick12Outcomes);
        Assert.True(secondTakeOutcome.Applied);
        Assert.Equal(2, secondTakeOutcome.PigId);
        AssertInMouth(ownership, "PROP-A", pigId: 2);
        Assert.True(ownership.IsMouthEmpty(1));
        ownership.VerifyInvariants();
    }

    [Fact]
    public void ExternalCommandQueue_ReverseDelivery_ProducesIdenticalSingleOwnerAndState()
    {
        MouthItemState RunWithOrder(bool reverse)
        {
            var ownership = CreateTwoPigWorld(out _);
            int handleA = ownership.RegisterItem("PROP-A", PosA);
            var queue = new CommandQueue();

            var p0 = new SimCommand(tick: 5, playerSlot: 0, sequence: 0, kind: (int)MouthItemCommandKind.Take, arg0: handleA, arg1: 1);
            var p1 = new SimCommand(tick: 5, playerSlot: 1, sequence: 0, kind: (int)MouthItemCommandKind.Take, arg0: handleA, arg1: 1);

            if (reverse)
            {
                Assert.True(queue.TryEnqueue(p1));
                Assert.True(queue.TryEnqueue(p0));
            }
            else
            {
                Assert.True(queue.TryEnqueue(p0));
                Assert.True(queue.TryEnqueue(p1));
            }

            var drained = new List<SimCommand>();
            Assert.Equal(2, queue.DrainThrough(5, drained));

            IReadOnlyList<MouthItemCommandOutcome> outcomes = ownership.ApplyDrained(drained, cmd =>
            {
                Assert.True(ownership.TryGetItemId(cmd.Arg0, out string? id));
                return MouthItemCommand.FromSimCommand(cmd, itemId: id, hasConfirmedContact: cmd.Arg1 == 1);
            });

            Assert.True(outcomes[0].Applied);
            Assert.False(outcomes[1].Applied);
            Assert.Equal(MouthItemRejectionReason.ItemAlreadyCarried, outcomes[1].RejectionReason);
            ownership.VerifyInvariants();
            Assert.True(ownership.TryGetItemState("PROP-A", out MouthItemState state));
            return state;
        }

        MouthItemState forwardState = RunWithOrder(reverse: false);
        MouthItemState reverseState = RunWithOrder(reverse: true);
        Assert.Equal(forwardState, reverseState);
        Assert.Equal(MouthItemLocation.InMouth, forwardState.Location);
        Assert.Equal(1, forwardState.HolderPigId);
    }

    [Fact]
    public void ConflictingCommandsAtSameQueueKey_ResolveIdenticallyInEitherArrivalOrder()
    {
        (MouthItemCommandOutcome Outcome, IReadOnlyList<MouthItemState> States) RunConflict(bool reverse)
        {
            var ownership = CreateTwoPigWorld(out _);
            ownership.RegisterItem("PROP-A", PosA);
            ownership.RegisterItem("PROP-B", PosB);

            var takeA = MouthItemCommand.Take(tick: 4, playerSlot: 0, sequence: 7, "PROP-A", hasConfirmedContact: true);
            var takeB = MouthItemCommand.Take(tick: 4, playerSlot: 0, sequence: 7, "PROP-B", hasConfirmedContact: true);

            if (reverse)
            {
                ownership.TryEnqueue(takeB);
                ownership.TryEnqueue(takeA);
            }
            else
            {
                ownership.TryEnqueue(takeA);
                ownership.TryEnqueue(takeB);
            }

            Assert.Equal(1, ownership.PendingCommandCount);
            var outcomes = ownership.StepThrough(4);
            var outcome = Assert.Single(outcomes);
            ownership.VerifyInvariants();
            return (outcome, ownership.GetItemStates());
        }

        var forward = RunConflict(reverse: false);
        var reverse = RunConflict(reverse: true);
        Assert.Equal(forward.Outcome, reverse.Outcome);
        Assert.Equal(forward.States, reverse.States);
    }

    [Fact]
    public void QueueRejectsDuplicatesAndLateTicks_AndHoldsFutureTicks()
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);

        var cmdTick3 = MouthItemCommand.Take(3, playerSlot: 0, sequence: 0, "PROP-A", hasConfirmedContact: true);
        var cmdTick5 = MouthItemCommand.Release(5, playerSlot: 0, sequence: 1, DropPos, placementConfirmed: true);

        Assert.True(ownership.TryEnqueue(cmdTick3));
        Assert.False(ownership.TryEnqueue(cmdTick3));
        Assert.True(ownership.TryEnqueue(cmdTick5));
        Assert.Equal(2, ownership.PendingCommandCount);

        var tick3Outcomes = ownership.StepThrough(3);
        Assert.Single(tick3Outcomes);
        Assert.True(tick3Outcomes[0].Applied);
        Assert.Equal(1, ownership.PendingCommandCount);
        Assert.Equal(3, ownership.LastProcessedTick);

        // Late command targeting drained tick 3 is rejected by CommandQueue.
        var lateCmd = MouthItemCommand.Release(3, playerSlot: 0, sequence: 9, DropPos, placementConfirmed: true);
        Assert.False(ownership.TryEnqueue(lateCmd));
        AssertInMouth(ownership, "PROP-A", pigId: 1);

        // Tick 4 leaves tick 5 command pending.
        Assert.Empty(ownership.StepThrough(4));
        Assert.Equal(1, ownership.PendingCommandCount);

        // Tick 5 drains and releases PROP-A.
        var tick5Outcomes = ownership.StepThrough(5);
        Assert.Single(tick5Outcomes);
        Assert.True(tick5Outcomes[0].Applied);
        Assert.Equal(0, ownership.PendingCommandCount);
        AssertInWorld(ownership, "PROP-A", DropPos);
        ownership.VerifyInvariants();
    }

    [Fact]
    public void SameTickReleaseThenTakeAcrossSlots_FollowsCanonicalSlotOrder()
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);
        Assert.True(ownership.Apply(MouthItemCommand.Take(1, playerSlot: 0, sequence: 0, "PROP-A", hasConfirmedContact: true)).Applied);

        // On tick 2, slot 0 releases and slot 1 takes in reverse arrival order.
        // Because slot 0 < slot 1, slot 0 releases first and slot 1 succeeds on the same tick.
        Assert.True(ownership.TryEnqueue(MouthItemCommand.Take(2, playerSlot: 1, sequence: 0, "PROP-A", hasConfirmedContact: true)));
        Assert.True(ownership.TryEnqueue(MouthItemCommand.Release(2, playerSlot: 0, sequence: 1, DropPos, placementConfirmed: true)));

        var outcomes = ownership.StepThrough(2);
        Assert.Equal(2, outcomes.Count);
        Assert.True(outcomes[0].Applied);
        Assert.Equal(1, outcomes[0].PigId);
        Assert.True(outcomes[1].Applied);
        Assert.Equal(2, outcomes[1].PigId);
        AssertInMouth(ownership, "PROP-A", pigId: 2);
        Assert.True(ownership.IsMouthEmpty(1));
        ownership.VerifyInvariants();
    }

    [Fact]
    public void NonOwnerAndEmptyRelease_RejectWithoutMutatingState()
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);
        ownership.RegisterItem("PROP-B", PosB);

        // Empty slot repeat release rejects and creates no item.
        var emptyRelease = ownership.Apply(MouthItemCommand.Release(1, playerSlot: 0, sequence: 0, DropPos, placementConfirmed: true));
        Assert.False(emptyRelease.Applied);
        Assert.Equal(MouthItemRejectionReason.MouthEmpty, emptyRelease.RejectionReason);
        Assert.Equal(2, ownership.ItemCount);

        // Pig 1 takes PROP-A, Pig 2 tries to release PROP-A (empty mouth -> MouthEmpty).
        Assert.True(ownership.Apply(MouthItemCommand.Take(2, playerSlot: 0, sequence: 1, "PROP-A", hasConfirmedContact: true)).Applied);
        var foreignEmptyRelease = ownership.Apply(MouthItemCommand.Release(3, playerSlot: 1, sequence: 0, DropPos, placementConfirmed: true, expectedItemId: "PROP-A"));
        Assert.False(foreignEmptyRelease.Applied);
        Assert.Equal(MouthItemRejectionReason.MouthEmpty, foreignEmptyRelease.RejectionReason);

        // Pig 2 takes PROP-B, then tries to release PROP-A -> NotItemOwner; both keep their items.
        Assert.True(ownership.Apply(MouthItemCommand.Take(4, playerSlot: 1, sequence: 1, "PROP-B", hasConfirmedContact: true)).Applied);
        var wrongOwnerRelease = ownership.Apply(MouthItemCommand.Release(5, playerSlot: 1, sequence: 2, DropPos, placementConfirmed: true, expectedItemId: "PROP-A"));
        Assert.False(wrongOwnerRelease.Applied);
        Assert.Equal(MouthItemRejectionReason.NotItemOwner, wrongOwnerRelease.RejectionReason);

        AssertInMouth(ownership, "PROP-A", pigId: 1);
        AssertInMouth(ownership, "PROP-B", pigId: 2);
        ownership.VerifyInvariants();
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData(" ")]
    [InlineData("\t\r\n")]
    public void InvalidAndUnknownIdsAndUnboundSlots_AreRejectedSafely(string? badId)
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);

        var badTake = ownership.Apply(MouthItemCommand.Take(1, playerSlot: 0, sequence: 0, badId, hasConfirmedContact: true));
        Assert.False(badTake.Applied);
        Assert.Equal(MouthItemRejectionReason.InvalidItemId, badTake.RejectionReason);

        var unknownTake = ownership.Apply(MouthItemCommand.Take(2, playerSlot: 0, sequence: 1, "PROP-MISSING", hasConfirmedContact: true));
        Assert.False(unknownTake.Applied);
        Assert.Equal(MouthItemRejectionReason.UnknownItem, unknownTake.RejectionReason);

        var unboundTake = ownership.Apply(MouthItemCommand.Take(3, playerSlot: 99, sequence: 0, "PROP-A", hasConfirmedContact: true));
        Assert.False(unboundTake.Applied);
        Assert.Equal(MouthItemRejectionReason.UnknownPlayerSlot, unboundTake.RejectionReason);

        var unknownPigTake = ownership.Apply(MouthItemCommand.Take(4, playerSlot: 0, sequence: 2, "PROP-A", hasConfirmedContact: true, targetPigId: 777));
        Assert.False(unknownPigTake.Applied);
        Assert.Equal(MouthItemRejectionReason.UnknownPig, unknownPigTake.RejectionReason);

        var badKind = ownership.Apply(MouthItemCommand.FromSimCommand(new SimCommand(5, 0, 3, kind: 999), itemId: "PROP-A", hasConfirmedContact: true));
        Assert.False(badKind.Applied);
        Assert.Equal(MouthItemRejectionReason.UnsupportedCommandKind, badKind.RejectionReason);

        Assert.True(ownership.IsMouthEmpty(1));
        AssertInWorld(ownership, "PROP-A", PosA);
        ownership.VerifyInvariants();
    }

    [Fact]
    public void ValidIdIsPreservedVerbatim_AndPlayerUnbindBlocksInputWithoutDroppingItem()
    {
        const string exactId = " Item/A-Я ";
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem(exactId, PosA);

        var take = ownership.Apply(MouthItemCommand.Take(1, playerSlot: 0, sequence: 0, exactId, hasConfirmedContact: true));
        Assert.True(take.Applied);
        AssertInMouth(ownership, exactId, pigId: 1);

        // Unbinding player slot 0 stops slot 0 commands without dropping or losing the pig's carried item.
        Assert.True(ownership.UnbindPlayerSlot(0));
        var unboundRelease = ownership.Apply(MouthItemCommand.Release(2, playerSlot: 0, sequence: 1, DropPos, placementConfirmed: true));
        Assert.False(unboundRelease.Applied);
        Assert.Equal(MouthItemRejectionReason.UnknownPlayerSlot, unboundRelease.RejectionReason);
        AssertInMouth(ownership, exactId, pigId: 1);

        // Rebinding to slot 2 allows confirmed release to DropPos.
        ownership.BindPlayerSlot(2, pigId: 1);
        var reboundRelease = ownership.Apply(MouthItemCommand.Release(3, playerSlot: 2, sequence: 0, DropPos, placementConfirmed: true));
        Assert.True(reboundRelease.Applied);
        Assert.Equal(exactId, reboundRelease.ItemId);
        AssertInWorld(ownership, exactId, DropPos);
        ownership.VerifyInvariants();
    }

    [Fact]
    public void ExplicitTargetPig_FromForeignSlot_CannotReleaseOrTakeThroughAnotherPigsMouth()
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);
        ownership.RegisterItem("PROP-B", PosB);
        Assert.True(ownership.Apply(MouthItemCommand.Take(1, playerSlot: 0, sequence: 0, "PROP-A", hasConfirmedContact: true)).Applied);
        AssertInMouth(ownership, "PROP-A", pigId: 1);

        // Slot 1 steers pig 2 but names pig 1 explicitly through the canonical queue.
        Assert.True(ownership.TryEnqueue(MouthItemCommand.Release(2, playerSlot: 1, sequence: 0, DropPos, expectedItemId: "PROP-A", targetPigId: 1)));
        Assert.True(ownership.TryEnqueue(MouthItemCommand.Release(2, playerSlot: 1, sequence: 1, DropPos, targetPigId: 1)));
        Assert.True(ownership.TryEnqueue(MouthItemCommand.Take(2, playerSlot: 1, sequence: 2, "PROP-B", hasConfirmedContact: true, targetPigId: 1)));
        var queued = ownership.StepThrough(2);
        Assert.Equal(3, queued.Count);
        foreach (var outcome in queued)
        {
            Assert.False(outcome.Applied);
            Assert.Equal(MouthItemRejectionReason.TargetPigMismatch, outcome.RejectionReason);
        }

        AssertInMouth(ownership, "PROP-A", pigId: 1);
        AssertInWorld(ownership, "PROP-B", PosB);
        Assert.True(ownership.IsMouthEmpty(2));
        ownership.VerifyInvariants();

        // Same foreign target through an external queue drained by the host.
        var external = new CommandQueue();
        var payload = MouthItemCommand.Release(3, playerSlot: 1, sequence: 0, DropPos, expectedItemId: "PROP-A", targetPigId: 1);
        Assert.True(external.TryEnqueue(payload.QueueCommand));
        var drained = new List<SimCommand>();
        external.DrainThrough(3, drained);
        var drainedOutcomes = ownership.ApplyDrained(drained, _ => payload);
        Assert.Single(drainedOutcomes);
        Assert.Equal(MouthItemRejectionReason.TargetPigMismatch, drainedOutcomes[0].RejectionReason);
        AssertInMouth(ownership, "PROP-A", pigId: 1);
        ownership.VerifyInvariants();

        // Owner slot with a matching explicit target is still allowed to release and take.
        var ownerRelease = ownership.Apply(MouthItemCommand.Release(4, playerSlot: 0, sequence: 1, DropPos, expectedItemId: "PROP-A", targetPigId: 1));
        Assert.True(ownerRelease.Applied);
        Assert.Equal(1, ownerRelease.PigId);
        AssertInWorld(ownership, "PROP-A", DropPos);

        var ownerTake = ownership.Apply(MouthItemCommand.Take(5, playerSlot: 0, sequence: 2, "PROP-B", hasConfirmedContact: true, targetPigId: 1));
        Assert.True(ownerTake.Applied);
        AssertInMouth(ownership, "PROP-B", pigId: 1);

        // Slot 1 may still act on its own pig with or without an explicit target.
        var ownTake = ownership.Apply(MouthItemCommand.Take(6, playerSlot: 1, sequence: 3, "PROP-A", hasConfirmedContact: true, targetPigId: 2));
        Assert.True(ownTake.Applied);
        AssertInMouth(ownership, "PROP-A", pigId: 2);
        var ownRelease = ownership.Apply(MouthItemCommand.Release(7, playerSlot: 1, sequence: 4, PosA));
        Assert.True(ownRelease.Applied);
        AssertInWorld(ownership, "PROP-A", PosA);
        ownership.VerifyInvariants();
    }

    [Fact]
    public void ExplicitTargetPig_FromUnboundSlot_IsRejectedAndItemStaysWithOwner()
    {
        var ownership = CreateTwoPigWorld(out _);
        ownership.RegisterItem("PROP-A", PosA);
        Assert.True(ownership.Apply(MouthItemCommand.Take(1, playerSlot: 0, sequence: 0, "PROP-A", hasConfirmedContact: true)).Applied);

        // Slot 0 loses its binding; commands that still carry an explicit target must not act.
        Assert.True(ownership.UnbindPlayerSlot(0));
        var staleRelease = ownership.Apply(MouthItemCommand.Release(2, playerSlot: 0, sequence: 1, DropPos, expectedItemId: "PROP-A", targetPigId: 1));
        Assert.False(staleRelease.Applied);
        Assert.Equal(MouthItemRejectionReason.UnknownPlayerSlot, staleRelease.RejectionReason);

        var unknownTarget = ownership.Apply(MouthItemCommand.Release(3, playerSlot: 0, sequence: 2, DropPos, targetPigId: 777));
        Assert.False(unknownTarget.Applied);
        Assert.Equal(MouthItemRejectionReason.UnknownPlayerSlot, unknownTarget.RejectionReason);

        var neverBound = ownership.Apply(MouthItemCommand.Release(4, playerSlot: 42, sequence: 0, DropPos, targetPigId: 1));
        Assert.False(neverBound.Applied);
        Assert.Equal(MouthItemRejectionReason.UnknownPlayerSlot, neverBound.RejectionReason);

        AssertInMouth(ownership, "PROP-A", pigId: 1);
        ownership.VerifyInvariants();

        // Moving pig 1 to slot 1 transfers control: slot 1 may now release it with a matching target.
        ownership.BindPlayerSlot(1, pigId: 1);
        Assert.False(ownership.TryGetBoundPig(0, out _));
        var reboundRelease = ownership.Apply(MouthItemCommand.Release(5, playerSlot: 1, sequence: 0, DropPos, expectedItemId: "PROP-A", targetPigId: 1));
        Assert.True(reboundRelease.Applied);
        Assert.Equal(1, reboundRelease.PigId);
        AssertInWorld(ownership, "PROP-A", DropPos);
        ownership.VerifyInvariants();
    }

    [Fact]
    public void RegistrationValidation_AndApplyDrainedOrderValidation()
    {
        var ownership = CreateTwoPigWorld(out _);
        Assert.Throws<ArgumentException>(() => ownership.RegisterPig(1));
        Assert.Throws<KeyNotFoundException>(() => ownership.BindPlayerSlot(0, 999));
        Assert.Throws<KeyNotFoundException>(() => ownership.IsMouthEmpty(999));
        Assert.Throws<ArgumentException>(() => ownership.RegisterItem("  ", Origin));

        ownership.RegisterItem("PROP-A", Origin);
        Assert.Throws<ArgumentException>(() => ownership.RegisterItem("PROP-A", PosA));

        SimCommand[] unordered =
        {
            new SimCommand(2, 0, 0, (int)MouthItemCommandKind.Take),
            new SimCommand(1, 0, 0, (int)MouthItemCommandKind.Take),
        };
        Assert.Throws<ArgumentException>(() =>
            ownership.ApplyDrained(unordered, cmd => MouthItemCommand.FromSimCommand(cmd, "PROP-A", hasConfirmedContact: true)));
    }

    private static MouthItemOwnership CreateTwoPigWorld(out (int Pig1, int Pig2) pigs)
    {
        var ownership = new MouthItemOwnership();
        pigs = (1, 2);
        ownership.RegisterPig(pigs.Pig1);
        ownership.RegisterPig(pigs.Pig2);
        ownership.BindPlayerSlot(playerSlot: 0, pigId: pigs.Pig1);
        ownership.BindPlayerSlot(playerSlot: 1, pigId: pigs.Pig2);
        return ownership;
    }

    private static void AssertInMouth(MouthItemOwnership ownership, string itemId, int pigId)
    {
        Assert.False(ownership.IsMouthEmpty(pigId));
        Assert.True(ownership.TryGetCarriedItem(pigId, out string? carried));
        Assert.Equal(itemId, carried);

        Assert.True(ownership.TryGetItemState(itemId, out MouthItemState state));
        Assert.Equal(MouthItemLocation.InMouth, state.Location);
        Assert.Equal(pigId, state.HolderPigId);
        Assert.Null(state.WorldPosition);
    }

    private static void AssertInWorld(MouthItemOwnership ownership, string itemId, IntVector3Mm expectedPosition)
    {
        Assert.True(ownership.TryGetItemState(itemId, out MouthItemState state));
        Assert.Equal(MouthItemLocation.InWorld, state.Location);
        Assert.Equal(expectedPosition, state.WorldPosition);
        Assert.Null(state.HolderPigId);
    }
}
