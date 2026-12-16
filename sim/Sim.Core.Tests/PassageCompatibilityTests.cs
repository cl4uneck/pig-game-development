using System;
using Xunit;

namespace Sim.Core.Tests;

public class PassageCompatibilityTests
{
    [Theory]
    [InlineData(0, 1000, 250, -500, 1000, 250, -500)]
    [InlineData(1, 1000, 250, -500, -500, 250, -1000)]
    [InlineData(2, 1000, 250, -500, -1000, 250, 500)]
    [InlineData(3, 1000, 250, -500, 500, 250, 1000)]
    public void RotateLocalMm_AppliesQuarterTurnRule(
        int rotation,
        int x, int y, int z,
        int expectedX, int expectedY, int expectedZ)
    {
        var input = new IntVector3Mm(x, y, z);
        var actual = PassageCompatibility.RotateLocalMm(input, rotation);
        Assert.Equal(new IntVector3Mm(expectedX, expectedY, expectedZ), actual);
    }

    [Theory]
    [InlineData(-1)]
    [InlineData(4)]
    public void RotateLocalMm_InvalidRotation_Throws(int rotation)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            PassageCompatibility.RotateLocalMm(new IntVector3Mm(100, 0, 0), rotation));
    }

    [Theory]
    [InlineData(SocketDirection.East, 0, SocketDirection.East)]
    [InlineData(SocketDirection.East, 1, SocketDirection.South)]
    [InlineData(SocketDirection.East, 2, SocketDirection.West)]
    [InlineData(SocketDirection.East, 3, SocketDirection.North)]
    [InlineData(SocketDirection.North, 1, SocketDirection.East)]
    [InlineData(SocketDirection.South, 1, SocketDirection.West)]
    [InlineData(SocketDirection.West, 1, SocketDirection.North)]
    public void RotateDirection_MatchesCoordinateRotation(
        SocketDirection initial,
        int rotation,
        SocketDirection expected)
    {
        Assert.Equal(expected, PassageCompatibility.RotateDirection(initial, rotation));
    }

    [Theory]
    [InlineData(SocketDirection.East, SocketDirection.West, true)]
    [InlineData(SocketDirection.West, SocketDirection.East, true)]
    [InlineData(SocketDirection.North, SocketDirection.South, true)]
    [InlineData(SocketDirection.South, SocketDirection.North, true)]
    [InlineData(SocketDirection.East, SocketDirection.North, false)]
    [InlineData(SocketDirection.East, SocketDirection.East, false)]
    public void AreDirectionsOpposite_ChecksHorizontalPairs(
        SocketDirection a,
        SocketDirection b,
        bool expected)
    {
        Assert.Equal(expected, PassageCompatibility.AreDirectionsOpposite(a, b));
    }

    [Fact]
    public void CheckSocketConnection_WithRotation_MatchesWorldPositionAndOppositeDirection()
    {
        // Slot A at (0, 0, 0) rotated 0: East socket at (4000, 0, 0) facing East.
        var a = new SocketEndpoint(
            slotId: "start",
            socketId: "east",
            socketType: "lane",
            localPositionMm: new IntVector3Mm(4000, 0, 0),
            localDirection: SocketDirection.East,
            slotAnchorMm: new IntVector3Mm(0, 0, 0),
            rotation: 0);

        // Slot B at (4000, 0, 0) rotated 1 (90 deg): local North (0, 0, 0) -> East? Wait:
        // Local North rotated by 1 becomes East; local West rotated by 1 becomes North.
        // Local South rotated by 1 becomes West!
        // Local (0, 0, 0) rotated by 1 is (0, 0, 0), world = (4000, 0, 0).
        var b = new SocketEndpoint(
            slotId: "yard",
            socketId: "south_turned_west",
            socketType: "lane",
            localPositionMm: new IntVector3Mm(0, 0, 0),
            localDirection: SocketDirection.South,
            slotAnchorMm: new IntVector3Mm(4000, 0, 0),
            rotation: 1);

        var result = PassageCompatibility.CheckSocketConnection(a, b);
        Assert.True(result.IsCompatible);
        Assert.Equal(SocketCompatibilityFailure.None, result.Failure);
    }

    [Fact]
    public void CheckSocketConnection_DetectsSameSlotTypeMismatchPositionAndDirection()
    {
        var baseA = new SocketEndpoint("s1", "e", "lane", new IntVector3Mm(4000, 0, 0), SocketDirection.East, new IntVector3Mm(0, 0, 0), 0);
        var sameSlot = new SocketEndpoint("s1", "w", "lane", new IntVector3Mm(4000, 0, 0), SocketDirection.West, new IntVector3Mm(0, 0, 0), 0);
        Assert.Equal(SocketCompatibilityFailure.SameSlot, PassageCompatibility.CheckSocketConnection(baseA, sameSlot).Failure);

        var typeMismatch = new SocketEndpoint("s2", "w", "duct", new IntVector3Mm(0, 0, 0), SocketDirection.West, new IntVector3Mm(4000, 0, 0), 0);
        Assert.Equal(SocketCompatibilityFailure.TypeMismatch, PassageCompatibility.CheckSocketConnection(baseA, typeMismatch).Failure);

        var posMismatch = new SocketEndpoint("s2", "w", "lane", new IntVector3Mm(0, 0, 0), SocketDirection.West, new IntVector3Mm(4500, 0, 0), 0);
        Assert.Equal(SocketCompatibilityFailure.PositionMismatch, PassageCompatibility.CheckSocketConnection(baseA, posMismatch).Failure);

        var dirMismatch = new SocketEndpoint("s2", "w", "lane", new IntVector3Mm(0, 0, 0), SocketDirection.North, new IntVector3Mm(4000, 0, 0), 0);
        Assert.Equal(SocketCompatibilityFailure.DirectionNotOpposite, PassageCompatibility.CheckSocketConnection(baseA, dirMismatch).Failure);
    }

    [Fact]
    public void Footprints_TouchingFacesAllowed_InteriorOverlapRejected()
    {
        var local = new FootprintBoundsMm(new IntVector3Mm(0, 0, -2000), new IntVector3Mm(4000, 2000, 2000));

        var slotA = PassageCompatibility.TransformFootprintMm(local, new IntVector3Mm(0, 0, 0), 0);
        var slotBTouching = PassageCompatibility.TransformFootprintMm(local, new IntVector3Mm(4000, 0, 0), 0);
        var slotCOverlapping = PassageCompatibility.TransformFootprintMm(local, new IntVector3Mm(3999, 0, 0), 0);

        Assert.False(PassageCompatibility.FootprintsOverlapInterior(slotA, slotBTouching));
        Assert.True(PassageCompatibility.AreFootprintsDisjoint(slotA, slotBTouching));

        Assert.True(PassageCompatibility.FootprintsOverlapInterior(slotA, slotCOverlapping));
        Assert.False(PassageCompatibility.AreFootprintsDisjoint(slotA, slotCOverlapping));
    }

    [Fact]
    public void TransformFootprintMm_Rotation1_ProducesValidMinMaxBounds()
    {
        // Local X: [0, 4000], Y: [0, 2000], Z: [-1000, 1000]
        // Rotation 1: (x, y, z) -> (z, y, -x) => X: [-1000, 1000], Y: [0, 2000], Z: [-4000, 0]
        var local = new FootprintBoundsMm(new IntVector3Mm(0, 0, -1000), new IntVector3Mm(4000, 2000, 1000));
        var rotated = PassageCompatibility.TransformFootprintMm(local, new IntVector3Mm(5000, 0, 0), 1);

        Assert.Equal(new IntVector3Mm(4000, 0, -4000), rotated.MinMm);
        Assert.Equal(new IntVector3Mm(6000, 2000, 0), rotated.MaxMm);
    }

    [Fact]
    public void ComputeEffectivePermissions_AppliesBreedTraitsAbilitiesAndTemporary()
    {
        var effective = PassageCompatibility.ComputeEffectivePermissions(
            breedPermissionTags: new[] { PassageTags.NarrowGap, PassageTags.SoftGround },
            traitDeltas: new[]
            {
                new TraitPermissionDelta(
                    grantsTags: new[] { PassageTags.HighThreshold },
                    revokesTags: new[] { PassageTags.NarrowGap })
            },
            abilityGrantedTags: new[] { PassageTags.Latch },
            temporaryGrantedTags: new[] { PassageTags.Crowd });

        Assert.False(effective.HasTag(PassageTags.NarrowGap));
        Assert.True(effective.HasTag(PassageTags.SoftGround));
        Assert.True(effective.HasTag(PassageTags.HighThreshold));
        Assert.True(effective.HasTag(PassageTags.Latch));
        Assert.True(effective.HasTag(PassageTags.Crowd));
        Assert.False(effective.HasTag(PassageTags.ElectricFence));
    }

    [Theory]
    [InlineData("narrow_gap")]
    [InlineData("tag.passage.unknown")]
    [InlineData("")]
    public void ComputeEffectivePermissions_RejectsUnknownOrShortTags(string invalidTag)
    {
        Assert.Throws<ArgumentException>(() =>
            PassageCompatibility.ComputeEffectivePermissions(new[] { invalidTag }));
    }

    [Fact]
    public void CheckPassage_InsufficientClearance_DeniedEvenWhenTagAndAbilityPresent()
    {
        var permissions = PassageCompatibility.ComputeEffectivePermissions(
            breedPermissionTags: new[] { PassageTags.NarrowGap },
            abilityGrantedTags: new[] { PassageTags.HighThreshold });
        var largePig = new PigPassageProfile("profile.large", widthMm: 800, heightMm: 900, permissions);

        var narrowEdge = new PassageEdgeSpec(
            new PassageAddress("yard", "crawlspace"),
            new ClearanceMm(widthMm: 500, heightMm: 600),
            new[] { new PassageRequirement(PassageTags.NarrowGap) });

        var result = PassageCompatibility.CheckPassage(narrowEdge, largePig, new PassageWorldContext());

        Assert.False(result.IsPassable);
        Assert.Equal(PassageDenialReason.InsufficientClearance, result.Reason);
    }

    [Fact]
    public void CheckPassage_FarmMemoryClosure_BlocksOnlyAddressedSlotAndEdge()
    {
        var permissions = PassageCompatibility.ComputeEffectivePermissions(Array.Empty<string>());
        var smallPig = new PigPassageProfile("profile.small", widthMm: 400, heightMm: 500, permissions);

        var closedEdge = new PassageEdgeSpec(
            new PassageAddress("barn_a", "vent_east"),
            new ClearanceMm(1000, 1000));
        var otherSlotSameEdgeId = new PassageEdgeSpec(
            new PassageAddress("barn_b", "vent_east"),
            new ClearanceMm(1000, 1000));

        var world = new PassageWorldContext(
            closedEdges: new[] { new PassageAddress("barn_a", "vent_east") });

        var closedResult = PassageCompatibility.CheckPassage(closedEdge, smallPig, world);
        Assert.False(closedResult.IsPassable);
        Assert.Equal(PassageDenialReason.ClosedByFarmMemory, closedResult.Reason);

        var openResult = PassageCompatibility.CheckPassage(otherSlotSameEdgeId, smallPig, world);
        Assert.True(openResult.IsPassable);
    }

    [Fact]
    public void CheckPassage_ElectricFenceActive_BlocksEvenWithTag_AllowsWhenDisabled()
    {
        var permissions = PassageCompatibility.ComputeEffectivePermissions(
            breedPermissionTags: new[] { PassageTags.ElectricFence });
        var pig = new PigPassageProfile("profile.medium", widthMm: 600, heightMm: 700, permissions);

        var fenceEdge = new PassageEdgeSpec(
            new PassageAddress("pasture", "fence_edge"),
            new ClearanceMm(1200, 1200),
            new[] { new PassageRequirement(PassageTags.ElectricFence) });

        var activeResult = PassageCompatibility.CheckPassage(
            fenceEdge,
            pig,
            new PassageWorldContext(electricFenceActive: true));
        Assert.False(activeResult.IsPassable);
        Assert.Equal(PassageDenialReason.ElectricFenceActive, activeResult.Reason);
        Assert.Equal(PassageTags.ElectricFence, activeResult.BlockingTagId);

        var disabledResult = PassageCompatibility.CheckPassage(
            fenceEdge,
            pig,
            new PassageWorldContext(electricFenceActive: false));
        Assert.True(disabledResult.IsPassable);
    }

    [Fact]
    public void CheckPassage_CrowdRequiresExplicitVerification()
    {
        var permissions = PassageCompatibility.ComputeEffectivePermissions(
            breedPermissionTags: new[] { PassageTags.Crowd });
        var pig = new PigPassageProfile("profile.medium", widthMm: 600, heightMm: 700, permissions);
        var world = new PassageWorldContext();

        PassageCheckResult Check(PassageRequirement requirement)
        {
            var edge = new PassageEdgeSpec(
                new PassageAddress("pen", "crowd_lane"),
                new ClearanceMm(1500, 1200),
                new[] { requirement });
            return PassageCompatibility.CheckPassage(edge, pig, world);
        }

        var unverified = Check(new PassageRequirement(PassageTags.Crowd));
        Assert.False(unverified.IsPassable);
        Assert.Equal(PassageDenialReason.CrowdNotVerified, unverified.Reason);
        Assert.True(Check(new PassageRequirement(PassageTags.Crowd, crowdVerified: true)).IsPassable);
    }

    [Fact]
    public void CheckPassage_CrowdMandatoryGuarantee_RequiresVerifiedAndFourPlayerGuarantee()
    {
        var permissions = PassageCompatibility.ComputeEffectivePermissions(
            breedPermissionTags: new[] { PassageTags.Crowd });
        var pig = new PigPassageProfile("profile.medium", widthMm: 600, heightMm: 700, permissions);

        var optionalCrowdEdge = new PassageEdgeSpec(
            new PassageAddress("pen", "crowd_lane"),
            new ClearanceMm(1500, 1200),
            new[] { new PassageRequirement(PassageTags.Crowd, crowdVerified: true, crowdGuarantee: false, maxPlayersSupported: 4) });

        var nonMandatoryWorld = new PassageWorldContext(requireMandatoryRouteGuarantee: false);
        Assert.True(PassageCompatibility.CheckPassage(optionalCrowdEdge, pig, nonMandatoryWorld).IsPassable);

        var mandatoryWorld = new PassageWorldContext(requireMandatoryRouteGuarantee: true);
        var mandatoryResult = PassageCompatibility.CheckPassage(optionalCrowdEdge, pig, mandatoryWorld);
        Assert.False(mandatoryResult.IsPassable);
        Assert.Equal(PassageDenialReason.CrowdNotGuaranteed, mandatoryResult.Reason);
    }

    [Fact]
    public void ComputeEffectivePermissions_IsDeterministicAcrossInputOrder()
    {
        var p1 = PassageCompatibility.ComputeEffectivePermissions(
            new[] { PassageTags.SoftGround, PassageTags.NarrowGap },
            abilityGrantedTags: new[] { PassageTags.Latch, PassageTags.Crowd });

        var p2 = PassageCompatibility.ComputeEffectivePermissions(
            new[] { PassageTags.NarrowGap, PassageTags.SoftGround },
            abilityGrantedTags: new[] { PassageTags.Crowd, PassageTags.Latch });

        Assert.Equal(p1.OrderedTags, p2.OrderedTags);
        Assert.Equal(
            new[] { PassageTags.Crowd, PassageTags.Latch, PassageTags.NarrowGap, PassageTags.SoftGround },
            p1.OrderedTags);
    }
}
