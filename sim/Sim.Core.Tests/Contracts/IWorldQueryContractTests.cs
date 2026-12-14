using System.Collections.Generic;
using System.Numerics;
using Xunit;

namespace Sim.Core.Tests.Contracts
{
    public abstract class IWorldQueryContractTests
    {
        private const int Small = 0;
        private const int Large = 1;

        private static readonly Vector3 Start = new(0.5f, 0, 0.5f);
        private static readonly Vector3 Middle = new(1.5f, 0, 0.5f);
        private static readonly Vector3 Goal = new(2.5f, 0, 0.5f);

        public enum Passage
        {
            Open,
            Wall,
            Narrow,
        }

        // Sentinel outside every corridor: a path that still holds it was appended to, not replaced.
        private static readonly Vector3 Stale = new(-100f, -100f, -100f);

        // Build a straight corridor with no detour. Both ends admit both sizes.
        // At Middle the corridor admits both sizes, neither, or only Small, respectively.
        // No size class below Small is valid.
        // The grid fixture lives in IWorldQueryGridContractTests; the engine adapter joins in 2.4.
        protected abstract IWorldQuery CreateWorld(Passage passage);

        [Fact]
        public void PathReachesGoalThroughOpenPassage()
        {
            var world = CreateWorld(Passage.Open);
            var path = new List<Vector3>();

            Assert.True(world.TryFindPath(Start, Goal, Large, path));
            Assert.NotEmpty(path);
            Assert.InRange(Vector3.Distance(path[path.Count - 1], Goal), 0f, 0.01f);
        }

        [Fact]
        public void WallBlocksPathBetweenWalkableEndpoints()
        {
            var world = CreateWorld(Passage.Wall);

            Assert.False(world.TryFindPath(Start, Goal, Small, new List<Vector3>()));
        }

        [Fact]
        public void PathRespectsSizeInNarrowPassage()
        {
            var world = CreateWorld(Passage.Narrow);
            var path = new List<Vector3>();

            Assert.True(world.TryFindPath(Start, Goal, Small, path));
            Assert.False(world.TryFindPath(Start, Goal, Large, path));
        }

        [Fact]
        public void WallBlocksBothSightOverloads()
        {
            var open = CreateWorld(Passage.Open);
            var blocked = CreateWorld(Passage.Wall);

            Assert.True(open.HasLineOfSight(Start, Goal));
            Assert.True(open.HasLineOfSight(Start, Goal, Large));
            Assert.False(blocked.HasLineOfSight(Start, Goal));
            Assert.False(blocked.HasLineOfSight(Start, Goal, Small));
        }

        [Fact]
        public void SightWithSizeChecksTheNarrowPassage()
        {
            var world = CreateWorld(Passage.Narrow);

            Assert.True(world.HasLineOfSight(Start, Goal));
            Assert.True(world.HasLineOfSight(Start, Goal, Small));
            Assert.False(world.HasLineOfSight(Start, Goal, Large));
        }

        [Fact]
        public void ProjectionRespectsRadius()
        {
            var world = CreateWorld(Passage.Wall);
            const float tooSmall = 0.25f;
            const float radius = 0.75f;

            Assert.False(world.TryGetNearestWalkable(Middle, tooSmall, Small, out _));
            Assert.True(world.TryGetNearestWalkable(Middle, radius, Small, out var walkable));
            Assert.InRange(Vector3.Distance(Middle, walkable), tooSmall, radius);
        }

        [Fact]
        public void ProjectionRespectsSizeInNarrowPassage()
        {
            var world = CreateWorld(Passage.Narrow);
            const float radius = 0.25f;

            Assert.True(world.TryGetNearestWalkable(Middle, radius, Small, out var walkable));
            Assert.InRange(Vector3.Distance(Middle, walkable), 0f, radius);
            Assert.False(world.TryGetNearestWalkable(Middle, radius, Large, out _));
        }

        // HerdSimulation reuses one buffer per group and per replan, so a query must replace its output.
        [Fact]
        public void PathReplacesBufferContents()
        {
            var world = CreateWorld(Passage.Open);
            var path = new List<Vector3> { Stale, Stale };

            Assert.True(world.TryFindPath(Start, Goal, Large, path));
            var first = new List<Vector3>(path);
            Assert.DoesNotContain(Stale, first);

            Assert.True(world.TryFindPath(Start, Goal, Large, path));
            Assert.Equal(first, path);
        }

        // HerdSimulation.Replan relies on this: a failed query never leaves an old route behind.
        [Theory]
        [InlineData(Passage.Wall, Small)]
        [InlineData(Passage.Narrow, Large)]
        public void FailedPathLeavesBufferEmpty(Passage passage, int sizeClass)
        {
            var world = CreateWorld(passage);
            var path = new List<Vector3> { Stale };

            Assert.False(world.TryFindPath(Start, Goal, sizeClass, path));
            Assert.Empty(path);
        }

        // Agents walk straight between waypoints, so every leg must be clear for the size that asked.
        [Theory]
        [InlineData(Passage.Open, Large)]
        [InlineData(Passage.Narrow, Small)]
        public void PathLegsAreClearForTheSize(Passage passage, int sizeClass)
        {
            var world = CreateWorld(passage);
            var path = new List<Vector3>();

            Assert.True(world.TryFindPath(Start, Goal, sizeClass, path));
            var previous = Start;
            foreach (var waypoint in path)
            {
                Assert.True(world.HasLineOfSight(previous, waypoint, sizeClass));
                previous = waypoint;
            }
        }

        [Fact]
        public void PathToOwnPositionSucceeds()
        {
            var world = CreateWorld(Passage.Wall);
            var path = new List<Vector3>();

            Assert.True(world.TryFindPath(Start, Start, Large, path));
            Assert.NotEmpty(path);
            Assert.InRange(Vector3.Distance(path[path.Count - 1], Start), 0f, 0.01f);
        }

        // The simulation hash must not depend on the order in which agents ask (ADR-003).
        [Theory]
        [InlineData(Passage.Open)]
        [InlineData(Passage.Wall)]
        [InlineData(Passage.Narrow)]
        public void SightIsSymmetric(Passage passage)
        {
            var world = CreateWorld(passage);

            Assert.Equal(world.HasLineOfSight(Start, Goal), world.HasLineOfSight(Goal, Start));
            Assert.Equal(world.HasLineOfSight(Start, Goal, Small), world.HasLineOfSight(Goal, Start, Small));
            Assert.Equal(world.HasLineOfSight(Start, Goal, Large), world.HasLineOfSight(Goal, Start, Large));
        }

        [Fact]
        public void ProjectionKeepsWalkablePoint()
        {
            var world = CreateWorld(Passage.Narrow);

            Assert.True(world.TryGetNearestWalkable(Start, 0.25f, Large, out var walkable));
            Assert.InRange(Vector3.Distance(Start, walkable), 0f, 0.01f);
        }

        // An unknown size must not fall back to the smallest one.
        [Fact]
        public void NegativeSizeClassFindsNothing()
        {
            var world = CreateWorld(Passage.Open);
            var path = new List<Vector3> { Stale };

            Assert.False(world.TryFindPath(Start, Goal, -1, path));
            Assert.Empty(path);
            Assert.False(world.HasLineOfSight(Start, Goal, -1));
            Assert.False(world.TryGetNearestWalkable(Start, 1f, -1, out _));
        }
    }
}
