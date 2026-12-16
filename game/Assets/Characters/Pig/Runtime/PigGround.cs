#nullable enable
using UnityEngine;

namespace Pig.Characters
{
    /// <summary>
    /// Ground under a point for <see cref="PigLegIK"/>. Sampling is along the world vertical through the point:
    /// the leg IK keeps a planted hoof at the same horizontal position as in the flat-ground clip.
    /// </summary>
    public interface IPigGround
    {
        /// <summary>Ground point and normal on the vertical line through <paramref name="worldPoint"/>.</summary>
        bool Sample(Vector3 worldPoint, out Vector3 point, out Vector3 normal);
    }

    /// <summary>Analytic infinite plane. Deterministic and allocation free: used by the 2.6 probe and tests.</summary>
    public sealed class PlaneGround : IPigGround
    {
        public Vector3 Point { get; }
        public Vector3 Normal { get; }

        public PlaneGround(Vector3 point, Vector3 normal)
        {
            Point = point;
            Normal = normal.normalized;
        }

        /// <summary>Plane through <paramref name="origin"/> that rises by <paramref name="slopeDeg"/> along <paramref name="uphill"/>.</summary>
        public static PlaneGround Slope(Vector3 origin, Vector3 uphill, float slopeDeg)
        {
            var flat = Vector3.ProjectOnPlane(uphill, Vector3.up).normalized;
            var axis = Vector3.Cross(Vector3.up, flat);
            // Tilt the up vector backwards (away from the uphill direction).
            var normal = Quaternion.AngleAxis(-slopeDeg, axis) * Vector3.up;
            return new PlaneGround(origin, normal);
        }

        public bool Sample(Vector3 worldPoint, out Vector3 point, out Vector3 normal)
        {
            normal = Normal;
            float ny = Normal.y;
            if (ny < 1e-4f)
            {
                point = worldPoint;
                return false;
            }
            // Vertical line p + t*up meets dot(n, x - P) = 0.
            float t = Vector3.Dot(Normal, Point - worldPoint) / ny;
            point = worldPoint + new Vector3(0f, t, 0f);
            return true;
        }

        /// <summary>Signed distance from the plane along its normal (negative = below the ground).</summary>
        public float SignedDistance(Vector3 worldPoint) => Vector3.Dot(Normal, worldPoint - Point);
    }

    /// <summary>Raycast against colliders: the runtime ground. Casts down from <see cref="CastHeight"/> above the point.</summary>
    public sealed class PhysicsGround : IPigGround
    {
        public LayerMask Mask { get; set; }
        public float CastHeight { get; set; }
        public float CastDepth { get; set; }
        public PhysicsScene Scene { get; set; }

        public PhysicsGround(LayerMask mask, float castHeight = 0.6f, float castDepth = 1.2f)
            : this(Physics.defaultPhysicsScene, mask, castHeight, castDepth)
        {
        }

        public PhysicsGround(PhysicsScene scene, LayerMask mask, float castHeight = 0.6f, float castDepth = 1.2f)
        {
            Scene = scene;
            Mask = mask;
            CastHeight = castHeight;
            CastDepth = castDepth;
        }

        public bool Sample(Vector3 worldPoint, out Vector3 point, out Vector3 normal)
        {
            var origin = worldPoint + Vector3.up * CastHeight;
            if (Scene.Raycast(origin, Vector3.down, out var hit, CastHeight + CastDepth, Mask, QueryTriggerInteraction.Ignore))
            {
                point = hit.point;
                normal = hit.normal;
                return true;
            }
            point = worldPoint;
            normal = Vector3.up;
            return false;
        }
    }
}
