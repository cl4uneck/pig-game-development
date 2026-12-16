using System;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public class WorkerSightTests
{
    [Theory]
    [InlineData(false, false)]
    [InlineData(true, false)]
    [InlineData(false, true)]
    [InlineData(true, true)]
    public void OpenGapAllowsQuietTargetFromBothSidesUntilSealed(bool sealedGap, bool reverse)
    {
        IWorldQuery world = new GridWorldQuery(new[,] { { 0, 0, 0 }, { -1, sealedGap ? -1 : 0, -1 }, { 0, 0, 0 } });
        var left = new Vector3(.5f, .5f, 1.5f);
        var right = new Vector3(2.5f, .5f, 1.5f);
        var eye = reverse ? right : left;
        var target = reverse ? left : right;
        var body = new[] { target - new Vector3(0, .2f, .15f), target + new Vector3(0, .2f, .15f) };

        for (int repeat = 0; repeat < 3; repeat++)
            Assert.Equal(!sealedGap, WorkerSight.CanSee(world, eye, target - eye, 3, 30, body));
    }

    [Fact]
    public void SolidCoverBlocksEvenTheTopOfTheBody()
    {
        IWorldQuery world = new GridWorldQuery(new[,] { { 0 }, { -1 }, { 0 } });
        var eye = new Vector3(.5f, 1, .5f);
        var body = new[] { new Vector3(2.5f, .3f, .5f), new Vector3(2.5f, .6f, .5f) };

        Assert.False(WorkerSight.CanSee(world, eye, Vector3.UnitX, 3, 30, body));
    }

    [Fact]
    public void LowCoverAllowsTheExposedTopOfTheTallerProfile()
    {
        var world = new LowCover();
        var eye = new Vector3(0, 1, 0);
        var low = new Vector3(2, .3f, 0);
        var high = new Vector3(2, .6f, 0);

        Assert.False(WorkerSight.CanSee(world, eye, Vector3.UnitX, 3, 30, new[] { low }));
        Assert.True(WorkerSight.CanSee(world, eye, Vector3.UnitX, 3, 30, new[] { low, high }));
    }

    [Theory]
    [InlineData(5, 0, 3, 5, 90, true)]  // 3D distance equals 5 from the eye.
    [InlineData(5, 0, 3, 4.99f, 90, false)]
    [InlineData(4, 3, 0, 5, 45, true)]  // Exactly on either side of the sector.
    [InlineData(4, -3, 0, 5, 45, true)]
    [InlineData(4, 3.01f, 0, 5, 45, false)]
    [InlineData(0, 0, 0, 5, 90, false)] // Directly behind the worker.
    [InlineData(0, 0, 0, 5, 180, true)]
    public void RangeAndHorizontalSectorHaveInclusiveCallerSuppliedLimits(
        float x, float z, float y, float range, float halfAngle, bool expected)
    {
        IWorldQuery world = new GridWorldQuery(new int[8, 8]);
        var eye = new Vector3(1, 0, 4);
        var target = new Vector3(x, y, 4 + z);

        Assert.Equal(expected, WorkerSight.CanSee(world, eye, new Vector3(2, 4, 0), range, halfAngle, new[] { target }));
    }

    [Fact]
    public void ABlockedPointInsideTheSectorCannotBorrowVisibilityFromAnExposedPointOutside()
    {
        IWorldQuery world = new GridWorldQuery(new[,] { { 0, 0, 0 }, { -1, 0, 0 }, { 0, 0, 0 } });
        var eye = new Vector3(.75f, 0, .95f);
        var blocked = new Vector3(2.5f, 0, .5f);
        var exposed = new Vector3(2.5f, 0, 1.75f);
        Assert.True(world.HasLineOfSight(eye, exposed));
        Assert.False(world.HasLineOfSight(eye, blocked));

        Assert.False(WorkerSight.CanSee(world, eye, Vector3.UnitX, 3, 15, new[] { blocked, exposed }));
    }

    [Fact]
    public void EmptyBodyHasNoVisiblePoint()
    {
        IWorldQuery world = new GridWorldQuery(new int[1, 1]);

        Assert.False(WorkerSight.CanSee(world, Vector3.Zero, Vector3.UnitX, 3, 30, Array.Empty<Vector3>()));
    }

    private sealed class LowCover : IWorldQuery
    {
        // A wall of height .7 at x=1, halfway between the eye and the targets.
        public bool HasLineOfSight(Vector3 from, Vector3 to) => (from.Y + to.Y) / 2 > .7f;

        public bool HasLineOfSight(Vector3 from, Vector3 to, int sizeClass) => throw new NotSupportedException();

        public bool TryFindPath(Vector3 start, Vector3 goal, int sizeClass, List<Vector3> path) =>
            throw new NotSupportedException();

        public bool TryGetNearestWalkable(Vector3 point, float maxDistance, int sizeClass, out Vector3 walkable) =>
            throw new NotSupportedException();
    }
}
