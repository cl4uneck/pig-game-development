using System;
using System.Numerics;

namespace Sim.Core
{
    /// <summary>Visibility of a pig from a worker's eye position.</summary>
    public static class WorkerSight
    {
        /// <summary>
        /// True when any world-space body point is within the inclusive 3D distance and
        /// horizontal sector limits and has an unobstructed ray from the eye.
        /// </summary>
        /// <param name="world">Geometry used for line-of-sight queries.</param>
        /// <param name="eye">Worker's eye position in world space.</param>
        /// <param name="forward">Worker's facing direction with a finite, nonzero XZ projection.</param>
        /// <param name="maxDistance">Finite, nonnegative distance from the eye.</param>
        /// <param name="halfAngleDegrees">Angle to either side of forward, from 0 to 180 degrees.</param>
        /// <param name="bodyPoints">World-space points sampling the pig's body.</param>
        public static bool CanSee(IWorldQuery world, Vector3 eye, Vector3 forward,
            float maxDistance, float halfAngleDegrees, ReadOnlySpan<Vector3> bodyPoints)
        {
            if (world == null)
                throw new ArgumentNullException(nameof(world));

            double forwardX = forward.X;
            double forwardZ = forward.Z;
            if (!float.IsFinite(maxDistance) || maxDistance < 0 ||
                !(halfAngleDegrees >= 0 && halfAngleDegrees <= 180) ||
                !double.IsFinite(forwardX) || !double.IsFinite(forwardZ) ||
                (forwardX == 0 && forwardZ == 0))
                return false;

            double maxDistanceSquared = (double)maxDistance * maxDistance;
            double halfAngle = halfAngleDegrees * (Math.PI / 180);
            foreach (var point in bodyPoints)
            {
                double x = (double)point.X - eye.X;
                double y = (double)point.Y - eye.Y;
                double z = (double)point.Z - eye.Z;
                if (!(x * x + y * y + z * z <= maxDistanceSquared))
                    continue;

                // Atan2 of the horizontal cross and dot products needs no normalization.
                // A point directly above or below the eye has no horizontal angle.
                double cross = forwardX * z - forwardZ * x;
                double dot = forwardX * x + forwardZ * z;
                if ((x != 0 || z != 0) && Math.Atan2(Math.Abs(cross), dot) > halfAngle)
                    continue;

                if (world.HasLineOfSight(eye, point))
                    return true;
            }

            return false;
        }
    }
}
