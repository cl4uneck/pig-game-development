#nullable enable
using System;
using UnityEngine;
using Object = UnityEngine.Object;

namespace Pig.Characters.Editor
{
    /// <summary>One pig in a probe: model instance, leg IK, clip sampler and a mesh for skinned readback.</summary>
    public sealed class PigRigInstance : IDisposable
    {
        public GameObject Go { get; }
        public PigLegIK Ik { get; }
        public PigClipSampler Sampler { get; }
        public SkinnedMeshRenderer Skin { get; }
        public PigSkeleton Skeleton { get; }
        public Vector3 Forward { get; }

        private readonly Mesh _baked;
        private Vector3[] _verts = Array.Empty<Vector3>();

        public PigRigInstance(string name)
        {
            Go = PigAssets.InstantiatePig(name);
            Ik = Go.AddComponent<PigLegIK>();
            Ik.solveInLateUpdate = false;
            Ik.Bind();
            Skeleton = Ik.Skeleton!;
            Skin = Skeleton.Skin;
            Forward = Skeleton.RestForward();
            Sampler = new PigClipSampler(Go);
            _baked = new Mesh { name = name + " baked", hideFlags = HideFlags.DontSave };
        }

        /// <summary>Skinned vertices of the current pose in world space (reused buffer).</summary>
        public Vector3[] WorldVertices()
        {
            Skin.BakeMesh(_baked, true);
            var local = _baked.vertices;
            if (_verts.Length != local.Length) _verts = new Vector3[local.Length];
            var t = Skin.transform;
            var m = Matrix4x4.TRS(t.position, t.rotation, Vector3.one);
            for (int i = 0; i < local.Length; i++) _verts[i] = m.MultiplyPoint3x4(local[i]);
            return _verts;
        }

        public void Dispose()
        {
            Sampler.Dispose();
            Object.DestroyImmediate(_baked);
            Object.DestroyImmediate(Go);
        }
    }
}
