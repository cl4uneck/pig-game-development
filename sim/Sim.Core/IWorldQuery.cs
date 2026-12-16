using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core
{
    /// <summary>
    /// Spatial questions the sim asks the engine adapter (ADR-003). A grid stub implements it in tests;
    /// the engine implements it over its navmesh. sizeClass picks the agent size (piglet, sow, human).
    /// </summary>
    public interface IWorldQuery
    {
        /// <summary>Fills path with waypoints from start to goal. False when unreachable.</summary>
        bool TryFindPath(Vector3 start, Vector3 goal, int sizeClass, List<Vector3> path);

        bool HasLineOfSight(Vector3 from, Vector3 to);

        /// <summary>Like <see cref="HasLineOfSight(Vector3, Vector3)"/>, and every crossed cell must also admit sizeClass.</summary>
        bool HasLineOfSight(Vector3 from, Vector3 to, int sizeClass);

        bool TryGetNearestWalkable(Vector3 point, float maxDistance, int sizeClass, out Vector3 walkable);
    }
}
