#nullable enable
using System;
using System.Collections.Generic;
using Pig.Presentation.Sequences;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace Pig.Presentation.Editor
{
    /// <summary>
    /// Bakes a ragdoll death clip in the editor (skill death-clip, ADR-005 section 5): the 2.7.2 pose probe plays
    /// up to the launch frame, then a 7-body ragdoll flies out of the stampede with a seeded launch and spin.
    /// Physics runs in an isolated preview scene with fixed substeps (PhysicsScene.Simulate); the result is recorded
    /// with GameObjectRecorder at 30 fps, so playback never simulates physics and never sees NaN.
    /// </summary>
    public static class DeathClipRagdollBaker
    {
        public const int Fps = DeathClipSequencePlayer.FramesPerSecond;
        public const int Substeps = 4;

        /// <summary>Rubric ZR-16, stampede: the flight starts at 0.40 s.</summary>
        public const int LaunchFrame = 12;

        public static readonly int[] ProbeSeeds = { 7, 13, 29 };

        public sealed class BakeResult
        {
            public AnimationClip Clip = null!;
            public string RagdollId = "";
            public int Seed;
            public int Frames;
            public List<int> NaNFrames = new();
            public ulong ClipHash;
            public bool IsolatedPhysics;
            public float MaxPelvisHeight;
        }

        private sealed class BodyDef
        {
            public string Bone = "";
            public string? Parent;
            public float Mass;
            public float Radius;
        }

        // Pig piglet (D2 rig, about 0.7 m long, 10 kg). Bodies hang on the rig bones; the rest follow their parent.
        private static readonly BodyDef[] Bodies =
        {
            new() { Bone = "pelvis", Parent = null, Mass = 3.5f, Radius = 0.1f },
            new() { Bone = "chest", Parent = "pelvis", Mass = 3.5f, Radius = 0.1f },
            new() { Bone = "head", Parent = "chest", Mass = 1.4f, Radius = 0.08f },
            new() { Bone = "hind_upper.L", Parent = "pelvis", Mass = 0.4f, Radius = 0.035f },
            new() { Bone = "hind_upper.R", Parent = "pelvis", Mass = 0.4f, Radius = 0.035f },
            new() { Bone = "front_upper.L", Parent = "chest", Mass = 0.4f, Radius = 0.035f },
            new() { Bone = "front_upper.R", Parent = "chest", Mass = 0.4f, Radius = 0.035f },
        };

        public static BakeResult Bake(string ragdollId, int seed, int frames)
        {
            var poseClip = DeathClipAssets.LoadFbxClip(ragdollId);
            var victim = DeathClipAssets.InstantiateVictim(ragdollId);
            var ground = new GameObject("Ground");
            var box = ground.AddComponent<BoxCollider>();
            box.size = new Vector3(20f, 0.2f, 20f);
            box.center = new Vector3(0f, -0.1f, 0f);

            var preview = EditorSceneManager.NewPreviewScene();
            var result = new BakeResult { RagdollId = ragdollId, Seed = seed, Frames = frames };
            try
            {
                SceneManager.MoveGameObjectToScene(victim, preview);
                SceneManager.MoveGameObjectToScene(ground, preview);
                var physics = preview.GetPhysicsScene();
                result.IsolatedPhysics = physics != Physics.defaultPhysicsScene;

                var bones = new Dictionary<string, Transform>();
                foreach (var t in victim.GetComponentsInChildren<Transform>(true)) bones[t.name] = t;
                List<Rigidbody>? bodies = null;

                var recorder = new GameObjectRecorder(victim);
                recorder.BindComponentsOfType<Transform>(victim, true);

                var rng = new SplitMix64(0xC0FFEEUL ^ (ulong)seed * 0x9E3779B97F4A7C15UL);
                float side = rng.Next01() < 0.5f ? -1f : 1f;
                // Comic arc out of the cloud: about 0.5 m sideways and a 200-300 degree roll before the freeze at 0.6 s.
                var launch = new Vector3(side * rng.Range(2.4f, 2.9f), rng.Range(1.05f, 1.25f), rng.Range(-0.3f, 0.3f));
                float spin = -side * rng.Range(18f, 26f);
                const float dt = 1f / (Fps * Substeps);

                for (int f = 0; f < frames; f++)
                {
                    if (f < LaunchFrame)
                    {
                        poseClip.SampleAnimation(victim, Mathf.Min((float)f / Fps, poseClip.length));
                    }
                    else
                    {
                        if (bodies == null)
                        {
                            // Joints are built on the launch pose, so they start relaxed.
                            poseClip.SampleAnimation(victim, Mathf.Min((float)f / Fps, poseClip.length));
                            bodies = BuildRagdoll(bones);
                            Physics.SyncTransforms();
                            var axis = bones["chest"].position - bones["pelvis"].position;
                            axis.y = 0f;
                            axis = axis.sqrMagnitude > 1e-6f ? axis.normalized : Vector3.forward;
                            foreach (var rb in bodies)
                            {
                                rb.isKinematic = false;
                                rb.linearVelocity = launch;
                                rb.angularVelocity = axis * spin;
                            }
                        }
                        for (int s = 0; s < Substeps; s++) physics.Simulate(dt);
                    }

                    if (HasNaN(victim.transform)) result.NaNFrames.Add(f);
                    result.MaxPelvisHeight = Mathf.Max(result.MaxPelvisHeight, bones["pelvis"].position.y);
                    recorder.TakeSnapshot(f == 0 ? 0f : 1f / Fps);
                }

                var clip = new AnimationClip { name = $"{ragdollId}.seed{seed}", frameRate = Fps };
                recorder.SaveToClip(clip, Fps);
                recorder.ResetRecording();
                result.Clip = clip;
            }
            finally
            {
                Object.DestroyImmediate(victim);
                Object.DestroyImmediate(ground);
                EditorSceneManager.ClosePreviewScene(preview);
            }

            result.ClipHash = HashClip(result.Clip, ragdollId, frames, result.NaNFrames);
            return result;
        }

        /// <summary>Saves the baked clip next to the victims; overwrites an earlier bake of the same id and seed.</summary>
        public static string Save(BakeResult bake)
        {
            var path = DeathClipAssets.RagdollClipPath(bake.RagdollId, bake.Seed);
            var existing = AssetDatabase.LoadAssetAtPath<AnimationClip>(path);
            if (existing != null)
            {
                EditorUtility.CopySerialized(bake.Clip, existing);
                existing.name = bake.Clip.name;
                EditorUtility.SetDirty(existing);
            }
            else
            {
                AssetDatabase.CreateAsset(Object.Instantiate(bake.Clip), path);
            }
            AssetDatabase.SaveAssets();
            return path;
        }

        private static List<Rigidbody> BuildRagdoll(Dictionary<string, Transform> bones)
        {
            var map = new Dictionary<string, Rigidbody>();
            var list = new List<Rigidbody>();
            foreach (var def in Bodies)
            {
                if (!bones.TryGetValue(def.Bone, out var bone))
                    throw new InvalidOperationException($"ragdoll bone '{def.Bone}' is missing in the victim rig");
                var rb = bone.gameObject.AddComponent<Rigidbody>();
                rb.mass = def.Mass;
                rb.isKinematic = true; // released at launch
                rb.interpolation = RigidbodyInterpolation.None;
                rb.collisionDetectionMode = CollisionDetectionMode.Discrete;
                rb.solverIterations = 12;
                rb.solverVelocityIterations = 4;
                rb.linearDamping = 0.05f;
                rb.angularDamping = 0.4f;

                var col = bone.gameObject.AddComponent<SphereCollider>();
                // Centre the sphere on the bone segment (bone -> first child), in the bone's local space.
                var center = Vector3.zero;
                if (bone.childCount > 0) center = bone.InverseTransformPoint(bone.GetChild(0).position) * 0.5f;
                col.center = center;
                // The collider radius is in local units: undo the bone's scale (FBX import keeps 1, but be safe).
                float scale = Mathf.Max(1e-4f, bone.lossyScale.x);
                col.radius = def.Radius / scale;

                if (def.Parent != null)
                {
                    var joint = bone.gameObject.AddComponent<CharacterJoint>();
                    joint.connectedBody = map[def.Parent];
                    joint.enableProjection = true;
                    joint.lowTwistLimit = new SoftJointLimit { limit = -20f };
                    joint.highTwistLimit = new SoftJointLimit { limit = 20f };
                    joint.swing1Limit = new SoftJointLimit { limit = 30f };
                    joint.swing2Limit = new SoftJointLimit { limit = 30f };
                }
                map[def.Bone] = rb;
                list.Add(rb);
            }
            // Bodies of one ragdoll never collide with each other.
            for (int i = 0; i < list.Count; i++)
            for (int j = i + 1; j < list.Count; j++)
                Physics.IgnoreCollision(list[i].GetComponent<Collider>(), list[j].GetComponent<Collider>());
            return list;
        }

        private static bool HasNaN(Transform root)
        {
            foreach (var t in root.GetComponentsInChildren<Transform>(true))
            {
                var p = t.localPosition;
                var q = t.localRotation;
                if (Bad(p.x) || Bad(p.y) || Bad(p.z) || Bad(q.x) || Bad(q.y) || Bad(q.z) || Bad(q.w)) return true;
            }
            return false;
        }

        private static bool Bad(float v) => float.IsNaN(v) || float.IsInfinity(v);

        /// <summary>Hash of the baked clip as it plays: sampled on a fresh victim at every frame.</summary>
        public static ulong HashClip(AnimationClip clip, string ragdollId, int frames, List<int>? nanFrames = null)
        {
            var victim = DeathClipAssets.InstantiateVictim(ragdollId);
            var camGo = new GameObject("hash camera");
            var cam = camGo.AddComponent<Camera>();
            try
            {
                ulong h = 14695981039346656037UL;
                for (int f = 0; f < frames; f++)
                {
                    clip.SampleAnimation(victim, Mathf.Min((float)f / Fps, clip.length));
                    var fh = DeathClipFrameHasher.Hash(victim, cam, out bool nan);
                    if (nan && nanFrames != null && !nanFrames.Contains(f)) nanFrames.Add(f);
                    h = (h ^ fh) * 1099511628211UL;
                }
                return h;
            }
            finally
            {
                Object.DestroyImmediate(victim);
                Object.DestroyImmediate(camGo);
            }
        }
    }
}
