using static Sim.Core.Validator.WorldQueryContract;
using System;
using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core.Tests.Contracts
{
    public sealed class IWorldQueryGridContractTests : IWorldQueryContractTests
    {
        protected override IWorldQuery CreateWorld(Passage passage)
        {
            int middleCapacity = passage switch
            {
                Passage.Open => 1,
                Passage.Wall => -1,
                Passage.Narrow => 0,
                _ => throw new ArgumentOutOfRangeException(nameof(passage)),
            };
            var grid = new GridWorldQuery(new[,] { { 1 }, { middleCapacity }, { 1 } });

            // Opt in to running the same contract against a deliberately broken implementation.
            return Environment.GetEnvironmentVariable("PIG_GAME_WORLD_QUERY_MUTANT") == "ignore-size"
                ? new SizeIgnoringWorldQuery(grid)
                : grid;
        }

        private sealed class SizeIgnoringWorldQuery : IWorldQuery
        {
            private readonly IWorldQuery _world;

            public SizeIgnoringWorldQuery(IWorldQuery world) => _world = world;

            public bool TryFindPath(Vector3 start, Vector3 goal, int sizeClass, List<Vector3> path) =>
                _world.TryFindPath(start, goal, 0, path);

            public bool HasLineOfSight(Vector3 from, Vector3 to) =>
                _world.HasLineOfSight(from, to);

            public bool HasLineOfSight(Vector3 from, Vector3 to, int sizeClass) =>
                _world.HasLineOfSight(from, to, 0);

            public bool TryGetNearestWalkable(Vector3 point, float maxDistance, int sizeClass, out Vector3 walkable) =>
                _world.TryGetNearestWalkable(point, maxDistance, 0, out walkable);
        }
    }
}
