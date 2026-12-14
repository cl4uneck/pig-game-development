using System;
using Xunit;

namespace Sim.Core.Tests;

public class StageNoiseReceiptTests
{
    [Fact]
    public void TwoPlayersSameTickGiveTwoStimuliAndOneMultiplierEach()
    {
        var counter = new StageNoiseCounter();
        var receipt = new StageNoiseReceipt(counter);

        Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 20m, 1.5m));
        Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("b", new NoiseSourceCell(5, 6), 7, 10m));

        Assert.Equal(40m, counter.Noise);
        Assert.Equal(2, receipt.Stimuli.Count);
        Assert.Equal(new NoiseStimulus("a", new NoiseSourceCell(1, 2), 7, 30m), receipt.Stimuli[0]);
        Assert.Equal(new NoiseStimulus("b", new NoiseSourceCell(5, 6), 7, 10m), receipt.Stimuli[1]);
    }

    [Fact]
    public void RepeatDeliveryAddsNothing()
    {
        var counter = new StageNoiseCounter();
        var receipt = new StageNoiseReceipt(counter);
        receipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 20m, 1.5m);
        ulong hash = counter.StateHash();

        Assert.Equal(NoiseReceiptOutcome.Duplicate, receipt.Confirm("a", new NoiseSourceCell(1, 2), 8, 20m, 1.5m));

        Assert.Equal(30m, counter.Noise);
        Assert.Equal(hash, counter.StateHash());
        Assert.Single(receipt.Stimuli);
        Assert.Empty(receipt.Diagnostics);
    }

    [Fact]
    public void ChangedPlaceForSameIdIsDiagnosedWithoutChangingTotal()
    {
        var counter = new StageNoiseCounter();
        var receipt = new StageNoiseReceipt(counter);
        receipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 20m);

        Assert.Equal(NoiseReceiptOutcome.PlaceMismatch, receipt.Confirm("a", new NoiseSourceCell(9, 9), 7, 20m));

        Assert.Equal(20m, counter.Noise);
        Assert.Single(receipt.Diagnostics);
        Assert.Equal(new NoiseSourceCell(1, 2), receipt.Stimuli[0].Source);
    }

    [Fact]
    public void NewStageAllowsIdToRepeat()
    {
        var counter = new StageNoiseCounter();
        var receipt = new StageNoiseReceipt(counter);
        receipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 20m);

        receipt.OnStageChanged();
        Assert.Equal(0m, counter.Noise);
        Assert.Empty(receipt.Stimuli);

        Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("a", new NoiseSourceCell(3, 4), 1, 5m));
        Assert.Equal(5m, counter.Noise);
    }

    [Fact]
    public void RejectedValuesLeaveNoReceiptAndEmptyIdThrows()
    {
        var counter = new StageNoiseCounter();
        var receipt = new StageNoiseReceipt(counter);

        Assert.Throws<ArgumentOutOfRangeException>(() => receipt.Confirm("a", new NoiseSourceCell(0, 0), 1, -1m));
        Assert.Empty(receipt.Stimuli);
        Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("a", new NoiseSourceCell(0, 0), 1, 1m));
        Assert.Throws<ArgumentException>(() => receipt.Confirm("", new NoiseSourceCell(0, 0), 1, 1m));
    }

    [Fact]
    public void ReentrantConfirmFromThresholdHandlerCountsOnce()
    {
        var counter = new StageNoiseCounter(10m);
        var receipt = new StageNoiseReceipt(counter);
        var inner = new System.Collections.Generic.List<NoiseReceiptOutcome>();
        counter.NoiseThresholdCrossed += _ =>
            inner.Add(receipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 20m));

        Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 20m));

        Assert.Equal(new[] { NoiseReceiptOutcome.Duplicate }, inner);
        Assert.Equal(20m, counter.Noise);
        Assert.Single(receipt.Stimuli);
    }

    [Fact]
    public void HandlerExceptionKeepsReceiptAndRedeliveryDoesNotDoubleCount()
    {
        var counter = new StageNoiseCounter(10m);
        var receipt = new StageNoiseReceipt(counter);
        counter.NoiseThresholdCrossed += _ => throw new InvalidOperationException("handler");

        Assert.Throws<InvalidOperationException>(() => receipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 20m));
        Assert.Equal(20m, counter.Noise);
        Assert.Single(receipt.Stimuli);

        Assert.Equal(NoiseReceiptOutcome.Duplicate, receipt.Confirm("a", new NoiseSourceCell(1, 2), 8, 20m));
        Assert.Equal(20m, counter.Noise);
        Assert.Single(receipt.Stimuli);
    }
}
