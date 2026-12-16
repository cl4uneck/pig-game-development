using System;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public sealed class SnoutProbeInteractionTests
{
    private const string Metal = "material.metal";
    private const string MetalResponse = "probe.metal.tap";
    private const decimal MetalNoise = 0.75m;

    private static readonly IReadOnlyDictionary<string, SnoutProbeResult> Responses =
        new Dictionary<string, SnoutProbeResult>(StringComparer.Ordinal)
        {
            [Metal] = new SnoutProbeResult(MetalResponse, MetalNoise),
            ["material.wood"] = new SnoutProbeResult("probe.wood.tap", 0m)
        };

    [Fact]
    public void ConfirmedContactReturnsMaterialFeedbackAndLeavesClosedPassageBlocked()
    {
        // The middle cell represents the closed target and is the only route across.
        var world = new GridWorldQuery(new[,] { { 0 }, { -1 }, { 0 } });
        var start = new Vector3(0.5f, 0f, 0.5f);
        var goal = new Vector3(2.5f, 0f, 0.5f);
        var path = new List<Vector3>();
        var stageNoise = new StageNoiseCounter();
        stageNoise.AddNoise(5m);

        Assert.False(world.TryFindPath(start, goal, 0, path));

        SnoutProbeResult result = SnoutProbeInteraction.Evaluate(true, Metal, Responses);
        stageNoise.AddNoise(result.NoiseContribution);

        Assert.True(result.Accepted);
        Assert.Equal(MetalResponse, result.ResponseId);
        Assert.Equal(MetalNoise, result.NoiseContribution);
        Assert.Equal(5m + MetalNoise, stageNoise.Noise);
        Assert.False(world.TryFindPath(start, goal, 0, path));
    }

    [Fact]
    public void SupportedMaterialCanHaveAResponseWithZeroNoise()
    {
        SnoutProbeResult result = SnoutProbeInteraction.Evaluate(true, "material.wood", Responses);

        Assert.True(result.Accepted);
        Assert.Equal("probe.wood.tap", result.ResponseId);
        Assert.Equal(0m, result.NoiseContribution);
    }

    [Theory]
    [InlineData(false, null)]
    [InlineData(false, Metal)]
    [InlineData(true, "material.unsupported")]
    [InlineData(true, null)]
    [InlineData(true, "")]
    [InlineData(true, " ")]
    public void MissingContactOrUnsupportedMaterialProducesNoFeedbackOrNoise(
        bool contactConfirmed, string? materialId)
    {
        var stageNoise = new StageNoiseCounter(5.5m);
        stageNoise.AddNoise(5m);
        stageNoise.NoiseThresholdCrossed += _ => Assert.Fail("Unexpected noise threshold crossing.");

        SnoutProbeResult result = SnoutProbeInteraction.Evaluate(contactConfirmed, materialId, Responses);
        stageNoise.AddNoise(result.NoiseContribution);

        Assert.False(result.Accepted);
        Assert.Null(result.ResponseId);
        Assert.Equal(0m, result.NoiseContribution);
        Assert.Equal(5m, stageNoise.Noise);
    }

    [Fact]
    public void MissingMaterialTableIsAConfigurationError()
    {
        Assert.Throws<ArgumentNullException>(() =>
            SnoutProbeInteraction.Evaluate(true, Metal, null!));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData(" ")]
    public void ResponseRequiresAnIdentifier(string? responseId)
    {
        Assert.Throws<ArgumentException>(() => new SnoutProbeResult(responseId!, 0m));
    }

    [Fact]
    public void ResponseRequiresNonnegativeNoise()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => new SnoutProbeResult(MetalResponse, -1m));
    }
}
