#nullable enable
using System;
using UnityEngine;

namespace Pig.Characters
{
    /// <summary>
    /// Bone names and rest pose of the D2 pig rig (assets/source/pig/rig.json, rig.v1 "pig.grower").
    /// Rest matrices come from the skin bind poses, so binding works in any animated pose.
    /// </summary>
    public sealed class PigSkeleton
    {
        public const string RootBone = "root";
        public const string PelvisBone = "pelvis";
        public const string HeadBone = "head";
        public const string HeadCamBone = "head_cam";
        public const string MouthSocketBone = "mouth_socket";

        /// <summary>Leg ids and bones as in rig.json "legs" (FL, FR, HL, HR); upper is the parent of lower.</summary>
        public static readonly (string Id, string Upper, string Lower, string Foot)[] LegBones =
        {
            ("FL", "front_upper.L", "front_lower.L", "front_hoof.L"),
            ("FR", "front_upper.R", "front_lower.R", "front_hoof.R"),
            ("HL", "hind_upper.L", "hind_lower.L", "hind_hoof.L"),
            ("HR", "hind_upper.R", "hind_lower.R", "hind_hoof.R"),
        };

        public Transform Model { get; }
        public Transform Root { get; }
        public Transform Pelvis { get; }
        public Transform Head { get; }
        public Transform? HeadCam { get; }
        public SkinnedMeshRenderer Skin { get; }

        private readonly Matrix4x4[] _bindPoses;
        private readonly Transform[] _skinBones;

        private PigSkeleton(Transform model, SkinnedMeshRenderer skin)
        {
            Model = model;
            Skin = skin;
            Root = Require(model, RootBone);
            Pelvis = Require(model, PelvisBone);
            Head = Require(model, HeadBone);
            HeadCam = FindDeep(model, HeadCamBone);
            _bindPoses = skin.sharedMesh.bindposes;
            _skinBones = skin.bones;
        }

        public static PigSkeleton Bind(Transform model)
        {
            var skin = model.GetComponentInChildren<SkinnedMeshRenderer>(true);
            if (skin == null) throw new InvalidOperationException($"{model.name}: no SkinnedMeshRenderer");
            if (skin.sharedMesh == null) throw new InvalidOperationException($"{model.name}: skin has no mesh");
            return new PigSkeleton(model, skin);
        }

        public Transform Bone(string name) => Require(Model, name);

        /// <summary>World matrix of a skinned bone in the bind (rest) pose, relative to the current skin transform.</summary>
        public Matrix4x4 RestWorld(Transform bone)
        {
            int i = Array.IndexOf(_skinBones, bone);
            if (i >= 0 && i < _bindPoses.Length) return Skin.transform.localToWorldMatrix * _bindPoses[i].inverse;
            // Non-deforming sockets (head_cam, mouth_socket) carry no bind pose: use the parent's rest pose and the
            // socket's own local transform (sockets are not animated relative to their parent; the root bone is).
            var parent = bone.parent;
            if (parent == null || parent == Model) return bone.localToWorldMatrix;
            return RestWorld(parent) * Matrix4x4.TRS(bone.localPosition, bone.localRotation, bone.localScale);
        }

        public static Vector3 RestPosition(Matrix4x4 m) => m.GetColumn(3);

        /// <summary>Horizontal forward of the rest pose: from the pelvis towards the head.</summary>
        public Vector3 RestForward()
        {
            var d = RestPosition(RestWorld(Head)) - RestPosition(RestWorld(Pelvis));
            var f = Vector3.ProjectOnPlane(d, Model.up);
            return f.sqrMagnitude > 1e-10f ? f.normalized : Model.forward;
        }

        public static Transform Require(Transform t, string name) =>
            FindDeep(t, name) ?? throw new InvalidOperationException($"{t.name}: bone '{name}' not found");

        public static Transform? FindDeep(Transform t, string name)
        {
            if (t.name == name) return t;
            for (int i = 0; i < t.childCount; i++)
            {
                var r = FindDeep(t.GetChild(i), name);
                if (r != null) return r;
            }
            return null;
        }
    }
}
