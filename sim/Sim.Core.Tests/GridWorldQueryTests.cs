using System.Collections.Generic;
using System.Numerics;
using Xunit;

namespace Sim.Core.Tests;

public class GridWorldQueryTests
{
    private static Vector3 Cell(int x, int z) => new(x + .5f, 0, z + .5f);

    [Fact]
    public void ShortestPathHonoursSizeAndClearsReusedBuffer()
    {
        IWorldQuery grid = new GridWorldQuery(new[,] { { 1, 1 }, { 0, 1 }, { 1, 1 } });
        var path = new List<Vector3>();
        var a = Cell(0, 0);
        var b = Cell(2, 0);
        Assert.True(grid.TryFindPath(a, b, 0, path));
        Assert.Equal(new[] { a, Cell(1, 0), b }, path);
        Assert.True(grid.TryFindPath(a, b, 1, path));
        Assert.Equal(new[] { a, Cell(0, 1), Cell(1, 1), Cell(2, 1), b }, path);
        Assert.True(grid.TryFindPath(a, a, 1, path));
        Assert.Equal(a, Assert.Single(path));
        Assert.False(grid.TryFindPath(a, b, 2, path));
        Assert.Empty(path);
        Assert.False(grid.TryFindPath(a, Cell(-1, 0), 0, path));
    }

    [Fact]
    public void SightUsesSegmentAndCannotCutBlockedCorners()
    {
        var grid = new GridWorldQuery(new[,] { { 0, -1 }, { -1, 0 } });
        var a = Cell(0, 0);
        var b = Cell(1, 1);
        Assert.False(grid.TryFindPath(a, b, 0, new()));
        Assert.False(grid.HasLineOfSight(a, b));
        Assert.False(grid.HasLineOfSight(b, a));
        Assert.False(grid.HasLineOfSight(a, Cell(-1, 0)));
        Assert.False(grid.HasLineOfSight(a, Cell(0, 1)));
        var lane = new GridWorldQuery(new[,] { { 0, -1 }, { 0, 0 }, { 0, 0 } });
        Assert.True(lane.HasLineOfSight(a, Cell(2, 0)));
        Assert.True(lane.HasLineOfSight(a, Cell(2, 1)));
        Assert.False(lane.HasLineOfSight(new(.1f, 0, .99f), Cell(2, 1)));
    }

    [Fact]
    public void ProjectionRespectsRadiusHeightAndHalfOpenCells()
    {
        var grid = new GridWorldQuery(new[,] { { 1 }, { -1 }, { 0 } });
        var point = Cell(1, 0);
        Assert.False(grid.TryGetNearestWalkable(point, .49f, 0, out _));
        Assert.True(grid.TryGetNearestWalkable(point, .5f, 0, out var right));
        Assert.Equal(new Vector3(2, 0, .5f), right);
        Assert.True(grid.TryGetNearestWalkable(point, .51f, 1, out var left));
        Assert.True(grid.TryFindPath(left, Cell(0, 0), 1, new()));
        Assert.True(grid.TryGetNearestWalkable(left, 0, 1, out var same));
        Assert.Equal(left, same);
        Assert.False(grid.TryGetNearestWalkable(left + Vector3.UnitY, .9f, 1, out _));
        Assert.False(grid.TryGetNearestWalkable(point, 10, 2, out _));
    }
}
