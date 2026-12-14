using Xunit;

namespace Sim.Core.Tests;

public class SnoutNudgeInteractionTests
{
    private static readonly IntVector3Mm Start = new(110, 30, -85);
    private static readonly IntVector3Mm BowlDisplacement = new(-24, 0, 12);
    private static readonly IntVector3Mm GateDisplacement = new(0, 0, 85);

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void MovableBowlMovesByFixtureDisplacementForEitherBuild(bool hasLargeBody)
    {
        var position = SnoutNudgeInteraction.ResolvePosition(
            Start, BowlDisplacement, isMovable: true, requiresLargeBody: false, hasLargeBody,
            isHeld: true, hasConfirmedContact: true, hasForwardStep: true);

        Assert.Equal(new IntVector3Mm(86, 30, -73), position);
    }

    [Theory]
    [InlineData(false, 110, 30, -85)]
    [InlineData(true, 110, 30, 0)]
    public void PowerGateMovesOnlyForLargeBuild(bool hasLargeBody, int x, int y, int z)
    {
        var position = SnoutNudgeInteraction.ResolvePosition(
            Start, GateDisplacement, isMovable: true, requiresLargeBody: true, hasLargeBody,
            isHeld: true, hasConfirmedContact: true, hasForwardStep: true);

        Assert.Equal(new IntVector3Mm(x, y, z), position);
    }

    [Theory]
    [InlineData(false, true, true, true)] // Fixed target.
    [InlineData(true, false, true, true)] // Released action.
    [InlineData(true, true, false, true)] // Lost contact.
    [InlineData(true, true, true, false)] // No forward step.
    public void PositionStaysPutWhenAnyRequiredConditionIsMissing(
        bool isMovable, bool isHeld, bool hasConfirmedContact, bool hasForwardStep)
    {
        var position = SnoutNudgeInteraction.ResolvePosition(
            Start, GateDisplacement, isMovable, requiresLargeBody: true, hasLargeBody: true,
            isHeld, hasConfirmedContact, hasForwardStep);

        Assert.Equal(Start, position);
    }

    [Fact]
    public void ZeroFixtureDisplacementLeavesPositionUnchanged()
    {
        var position = SnoutNudgeInteraction.ResolvePosition(
            Start, default, isMovable: true, requiresLargeBody: false, hasLargeBody: true,
            isHeld: true, hasConfirmedContact: true, hasForwardStep: true);

        Assert.Equal(Start, position);
    }
}
