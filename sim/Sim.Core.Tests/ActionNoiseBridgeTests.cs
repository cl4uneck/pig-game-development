using System.IO;
using System.Text.Json;
using Xunit;

namespace Sim.Core.Tests;

public class ActionNoiseBridgeTests
{
    private static decimal Tunable(string relative)
    {
        var json = JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(Path.Combine(RepoPaths.Content, "tunables", relative)));
        return json.GetProperty("value").GetDecimal();
    }

    private static ActionNoiseBridge Create(out StageNoiseCounter counter, out StageNoiseReceipt receipt)
    {
        counter = new StageNoiseCounter();
        receipt = new StageNoiseReceipt(counter);
        return new ActionNoiseBridge(receipt, Tunable("action/base_noise.json"), Tunable("trait/broad_snout_noise_mult.json"));
    }

    [Fact]
    public void TunablesAreReadFromContent()
    {
        var bridge = Create(out _, out _);
        Assert.Equal(20m, bridge.BaseNoise);
        Assert.Equal(1.25m, bridge.BroadSnoutNoiseMultiplier);
    }

    // NOISE-02: two players' contributions land in one stage counter.
    [Fact]
    public void TwoPlayersSumInOneCounter()
    {
        var bridge = Create(out var counter, out var receipt);

        Assert.Equal(NoiseReceiptOutcome.Applied, bridge.Deliver("p1-1", new NoiseSourceCell(1, 1), 10, true));
        Assert.Equal(NoiseReceiptOutcome.Applied, bridge.Deliver("p2-1", new NoiseSourceCell(4, 2), 10, false));

        Assert.Equal(20m * 1.25m + 20m, counter.Noise);
        Assert.Equal(45m, counter.Noise);
        Assert.Equal(2, receipt.Stimuli.Count);
    }

    [Fact]
    public void RepeatSameIdSameCellIsDuplicateAndKeepsCounter()
    {
        var bridge = Create(out var counter, out _);
        bridge.Deliver("e1", new NoiseSourceCell(3, 3), 5, true);
        ulong hash = counter.StateHash();

        Assert.Equal(NoiseReceiptOutcome.Duplicate, bridge.Deliver("e1", new NoiseSourceCell(3, 3), 6, true));
        Assert.Equal(hash, counter.StateHash());
        Assert.Equal(25m, counter.Noise);
    }

    [Fact]
    public void SameIdOtherCellIsPlaceMismatchWithDiagnostic()
    {
        var bridge = Create(out var counter, out var receipt);
        bridge.Deliver("e1", new NoiseSourceCell(3, 3), 5, false);

        Assert.Equal(NoiseReceiptOutcome.PlaceMismatch, bridge.Deliver("e1", new NoiseSourceCell(8, 8), 5, false));
        Assert.Equal(20m, counter.Noise);
        Assert.Single(receipt.Diagnostics);
    }

    // Negative control: replacing the multiplier with 1 must change the value, and the test must notice.
    [Fact]
    public void ReplacingBroadSnoutMultiplierWithOneChangesNoise()
    {
        var bridge = Create(out var counter, out _);
        bridge.Deliver("e1", new NoiseSourceCell(0, 0), 1, true);
        decimal real = counter.Noise;

        var counter2 = new StageNoiseCounter();
        var broken = new ActionNoiseBridge(new StageNoiseReceipt(counter2), bridge.BaseNoise, 1m);
        broken.Deliver("e1", new NoiseSourceCell(0, 0), 1, true);

        Assert.Equal(25m, real);
        Assert.NotEqual(real, counter2.Noise);
    }
}
