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

        protected enum Passage
        {
            Open,
            Wall,
            Narrow,
        }

        // Build a straight corridor with no detour. Both ends admit both sizes.
        // At Middle the corridor admits both sizes, neither, or only Small, respectively.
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
    }
}
