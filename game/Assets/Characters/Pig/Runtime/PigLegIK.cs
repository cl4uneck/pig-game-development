#nullable enable
using UnityEngine;

namespace Pig.Characters
{
    /// <summary>
    /// Ground adaptation for the D2 pig (roadmap 2.6): runs after the clip pose (flat ground) is applied.
    /// <list type="number">
    /// <item>Projects every animated sole down onto the ground along the world vertical and keeps its lift
    /// above the flat floor, so a planted hoof stays where the clip planted it.</item>
    /// <item>Tilts and lifts the skeleton root to the plane through the four ground points
    /// (pitch and roll weights), then lowers it if a leg cannot reach.</item>
    /// <item>Solves each leg as an analytic two-bone chain (upper, lower, hoof) and turns a planted hoof to
    /// the ground normal.</item>
    /// </list>
    /// No allocations per frame. At runtime <see cref="LateUpdate"/> runs after the Animator; probes and tests
    /// call <see cref="Solve"/> directly after sampling a clip.
    /// </summary>
    [DefaultExecutionOrder(100)]
    [DisallowMultipleComponent]
    public sealed class PigLegIK : MonoBehaviour
    {
        public sealed class Leg
        {
            public string Id = "";
            public Transform Upper = null!;
            public Transform Lower = null!;
            public Transform Foot = null!;
            /// <summary>Sole point in the hoof's local space (rest: straight below the hoof head, on the floor).</summary>
            public Vector3 SoleLocal;
            public float UpperLength;
            public float LowerLength;
            /// <summary>Bend axis of the rest pose in skeleton-root space: fallback for a straight leg.</summary>
            public Vector3 BendAxisRoot;

            // Results of the last Solve (world space).
            public float AnimHeight;
            public bool Grounded;
            public Vector3 GroundPoint;
            public Vector3 GroundNormal = Vector3.up;
            public Vector3 SoleTarget;
            public Vector3 SoleFinal;
            public float ReachError;

            internal Vector3 FootBase;
            internal Vector3 AnkleOffset;
            internal Quaternion FootRotation;
        }

        [Tooltip("0 = clip only, 1 = full ground adaptation.")]
        [Range(0f, 1f)] public float weight = 1f;
        [Tooltip("Share of the ground pitch (along the body) given to the skeleton root.")]
        [Range(0f, 1f)] public float pitchWeight = 1f;
        [Tooltip("Share of the ground roll (across the body) given to the skeleton root.")]
        [Range(0f, 1f)] public float rollWeight = 0.6f;
        [Tooltip("Hoof lift (m) above which the hoof keeps the clip rotation instead of the ground normal.")]
        public float alignFadeHeight = 0.02f;
        [Tooltip("Legs stop at this share of their full length.")]
        [Range(0.9f, 1f)] public float maxReach = 0.995f;
        public LayerMask groundMask = ~0;
        [Tooltip("Solve in LateUpdate in play mode. Off when a probe drives the pose itself.")]
        public bool solveInLateUpdate = true;

        public IPigGround? Ground { get; set; }
        public PigSkeleton? Skeleton { get; private set; }
        public Leg[] Legs { get; private set; } = System.Array.Empty<Leg>();
        public bool IsBound => Skeleton != null;
        /// <summary>Root lift along world up (m) and body tilt applied by the last Solve.</summary>
        public float BodyLift { get; private set; }
        public Quaternion BodyTilt { get; private set; } = Quaternion.identity;
        public float BodyDrop { get; private set; }

        private PhysicsGround? _physicsGround;

        public void Bind()
        {
            var sk = PigSkeleton.Bind(transform);
            var legs = new Leg[PigSkeleton.LegBones.Length];
            var up = transform.up;
            for (int i = 0; i < legs.Length; i++)
            {
                var (id, upperName, lowerName, footName) = PigSkeleton.LegBones[i];
                var leg = new Leg
                {
                    Id = id,
                    Upper = sk.Bone(upperName),
                    Lower = sk.Bone(lowerName),
                    Foot = sk.Bone(footName),
                };
                var a = sk.RestWorld(leg.Upper);
                var b = sk.RestWorld(leg.Lower);
                var c = sk.RestWorld(leg.Foot);
                var pa = PigSkeleton.RestPosition(a);
                var pb = PigSkeleton.RestPosition(b);
                var pc = PigSkeleton.RestPosition(c);
                // rig.json "sole": the hoof head dropped onto the floor of the model (rest pose).
                var floor = transform.position;
                var sole = pc - up * Vector3.Dot(pc - floor, up);
                leg.SoleLocal = c.inverse.MultiplyPoint3x4(sole);
                leg.UpperLength = Vector3.Distance(pa, pb);
                leg.LowerLength = Vector3.Distance(pb, pc);
                var axis = Vector3.Cross(pc - pa, pb - pa);
                if (axis.sqrMagnitude < 1e-12f) axis = Vector3.Cross(up, sk.RestForward());
                leg.BendAxisRoot = sk.Root.InverseTransformDirection(axis.normalized);
                legs[i] = leg;
            }
            Skeleton = sk;
            Legs = legs;
        }

        private void LateUpdate()
        {
            if (solveInLateUpdate && Application.isPlaying) Solve();
        }

        public Vector3 SoleWorld(Leg leg) => leg.Foot.TransformPoint(leg.SoleLocal);

        /// <summary>Applies the ground adaptation to the current (clip) pose.</summary>
        public void Solve()
        {
            if (Skeleton == null) Bind();
            var sk = Skeleton!;
            var ground = Ground ?? (_physicsGround ??= new PhysicsGround(groundMask));
            var up = Vector3.up;
            var floorPoint = transform.position;
            var floorUp = transform.up;

            // 1. Clip pose on the flat floor of the model, and the ground under each sole.
            bool allGrounded = true;
            foreach (var leg in Legs)
            {
                var sole = SoleWorld(leg);
                leg.AnimHeight = Vector3.Dot(sole - floorPoint, floorUp);
                leg.FootBase = sole - floorUp * leg.AnimHeight;
                leg.Grounded = ground.Sample(leg.FootBase, out leg.GroundPoint, out leg.GroundNormal);
                leg.AnkleOffset = leg.Foot.position - sole;
                leg.FootRotation = leg.Foot.rotation;
                allGrounded &= leg.Grounded;
            }

            BodyLift = 0f;
            BodyTilt = Quaternion.identity;
            BodyDrop = 0f;
            if (!allGrounded || weight <= 0f)
            {
                foreach (var leg in Legs)
                {
                    leg.SoleTarget = leg.SoleFinal = SoleWorld(leg);
                    leg.ReachError = 0f;
                }
                return;
            }

            // 2. Body: least-squares plane through the four ground points (exact on a planar slope),
            // given to the skeleton root with pitch and roll weights.
            Leg fl = Legs[0], fr = Legs[1], hl = Legs[2], hr = Legs[3];
            var fwd0 = Flat(0.5f * (fl.FootBase + fr.FootBase - hl.FootBase - hr.FootBase), up);
            if (fwd0 == Vector3.zero) fwd0 = Flat(transform.forward, up);
            var side0 = Vector3.Cross(fwd0, up);
            var center = 0.25f * (fl.FootBase + fr.FootBase + hl.FootBase + hr.FootBase);
            float hMean = 0f;
            foreach (var leg in Legs) hMean += 0.25f * Vector3.Dot(leg.GroundPoint - center, up);
            float sxx = 0f, sxs = 0f, sss = 0f, sxh = 0f, ssh = 0f;
            foreach (var leg in Legs)
            {
                var d = leg.FootBase - center;
                float x = Vector3.Dot(d, fwd0), s = Vector3.Dot(d, side0);
                float h = Vector3.Dot(leg.GroundPoint - center, up) - hMean;
                sxx += x * x; sxs += x * s; sss += s * s; sxh += x * h; ssh += s * h;
            }
            float det = sxx * sss - sxs * sxs;
            float gradF = 0f, gradS = 0f;
            if (Mathf.Abs(det) > 1e-10f)
            {
                gradF = (sxh * sss - ssh * sxs) / det;
                gradS = (ssh * sxx - sxh * sxs) / det;
            }
            else if (sxx > 1e-8f)
            {
                gradF = sxh / sxx;
            }
            var bodyUp = (up - weight * (pitchWeight * gradF * fwd0 + rollWeight * gradS * side0)).normalized;
            var tilt = Quaternion.FromToRotation(up, bodyUp);
            float lift = weight * hMean;
            var root = sk.Root;
            root.SetPositionAndRotation(center + up * lift + tilt * (root.position - center), tilt * root.rotation);
            BodyLift = lift;
            BodyTilt = tilt;

            // 3. Targets: the clip lift above the ground point, hoof turned to the normal while planted.
            foreach (var leg in Legs)
            {
                float align = weight * (1f - Mathf.Clamp01(leg.AnimHeight / Mathf.Max(alignFadeHeight, 1e-4f)));
                var turn = Quaternion.Slerp(Quaternion.identity, Quaternion.FromToRotation(up, leg.GroundNormal), align);
                var animSole = leg.FootBase + floorUp * leg.AnimHeight;
                var groundSole = leg.GroundPoint + up * leg.AnimHeight;
                leg.SoleTarget = Vector3.Lerp(animSole, groundSole, weight);
                leg.FootRotation = turn * leg.FootRotation;
                leg.AnkleOffset = turn * leg.AnkleOffset;
            }

            // 4. Lower the body if a leg would have to stretch past its reach (two passes are enough: vertical moves).
            for (int pass = 0; pass < 2; pass++)
            {
                float drop = 0f;
                foreach (var leg in Legs)
                {
                    float reach = maxReach * (leg.UpperLength + leg.LowerLength);
                    float dist = Vector3.Distance(leg.Upper.position, leg.SoleTarget + leg.AnkleOffset);
                    drop = Mathf.Max(drop, dist - reach);
                }
                if (drop <= 1e-6f) break;
                root.position -= up * drop;
                BodyDrop += drop;
            }

            // 5. Legs.
            foreach (var leg in Legs)
            {
                var ankle = leg.SoleTarget + leg.AnkleOffset;
                SolveTwoBone(leg.Upper, leg.Lower, leg.Foot, ankle, root.TransformDirection(leg.BendAxisRoot), maxReach);
                leg.Foot.rotation = leg.FootRotation;
                leg.SoleFinal = SoleWorld(leg);
                leg.ReachError = Vector3.Distance(leg.SoleFinal, leg.SoleTarget);
            }
        }

        private static Vector3 Flat(Vector3 v, Vector3 up)
        {
            var f = Vector3.ProjectOnPlane(v, up);
            return f.sqrMagnitude > 1e-12f ? f.normalized : Vector3.zero;
        }

        /// <summary>
        /// Analytic two-bone IK (law of cosines). Rotates <paramref name="a"/> and <paramref name="b"/> so that
        /// <paramref name="c"/> reaches <paramref name="target"/> (clamped to the chain length) and keeps the bend plane
        /// of the current pose; <paramref name="fallbackBendAxis"/> is used when the chain is straight.
        /// </summary>
        public static void SolveTwoBone(Transform a, Transform b, Transform c, Vector3 target, Vector3 fallbackBendAxis,
            float maxReach = 0.995f)
        {
            var pa = a.position;
            var pb = b.position;
            var pc = c.position;
            float lab = Vector3.Distance(pa, pb);
            float lcb = Vector3.Distance(pc, pb);
            if (lab < 1e-6f || lcb < 1e-6f) return;
            float lat = Mathf.Clamp(Vector3.Distance(pa, target), Mathf.Abs(lab - lcb) + 1e-4f, maxReach * (lab + lcb));

            float acAb0 = Angle(pc - pa, pb - pa);
            float baBc0 = Angle(pa - pb, pc - pb);
            float acAt0 = Angle(pc - pa, target - pa);
            float acAb1 = Mathf.Acos(Mathf.Clamp((lcb * lcb - lab * lab - lat * lat) / (-2f * lab * lat), -1f, 1f));
            float baBc1 = Mathf.Acos(Mathf.Clamp((lat * lat - lab * lab - lcb * lcb) / (-2f * lab * lcb), -1f, 1f));

            var axis0 = Vector3.Cross(pc - pa, pb - pa);
            axis0 = axis0.sqrMagnitude > 1e-12f ? axis0.normalized : fallbackBendAxis.normalized;
            var axis1 = Vector3.Cross(pc - pa, target - pa);
            var r0 = Quaternion.AngleAxis((acAb1 - acAb0) * Mathf.Rad2Deg, axis0);
            var r1 = Quaternion.AngleAxis((baBc1 - baBc0) * Mathf.Rad2Deg, axis0);
            var r2 = axis1.sqrMagnitude > 1e-12f
                ? Quaternion.AngleAxis(acAt0 * Mathf.Rad2Deg, axis1.normalized)
                : Quaternion.identity;

            var aRot = a.rotation;
            var bRot = b.rotation;
            var bLocal = b.localRotation;
            a.rotation = r2 * r0 * aRot;
            b.localRotation = bLocal * (Quaternion.Inverse(bRot) * r1 * bRot);
        }

        private static float Angle(Vector3 u, Vector3 v)
        {
            float d = u.magnitude * v.magnitude;
            return d < 1e-12f ? 0f : Mathf.Acos(Mathf.Clamp(Vector3.Dot(u, v) / d, -1f, 1f));
        }
    }
}
