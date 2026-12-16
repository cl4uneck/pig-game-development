#nullable enable
using System;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

namespace Pig.Characters
{
    /// <summary>
    /// Samples one D2 clip on a pig instance at an exact time through a manual PlayableGraph (the Animator path
    /// the game uses). The clips carry root motion on the <c>root</c> bone; a looping clip is continued past its
    /// end by shifting the root by whole cycles of its travel, so planted hooves stay put across the loop seam.
    /// </summary>
    public sealed class PigClipSampler : IDisposable
    {
        public Animator Animator { get; }
        public AnimationClip? Clip { get; private set; }
        public bool Loop { get; private set; }
        /// <summary>Root travel of one cycle in world space (measured when the clip is set).</summary>
        public Vector3 CycleTravel { get; private set; }

        private PlayableGraph _graph;
        private AnimationPlayableOutput _output;
        private AnimationClipPlayable _playable;
        private readonly Transform _root;
        private readonly Transform[] _bones;
        private readonly Vector3[] _restPos;
        private readonly Quaternion[] _restRot;
        private readonly Vector3[] _restScale;

        public PigClipSampler(GameObject pig)
        {
            // Unity's missing-component placeholder is not C# null: test with ==, not ??.
            var animator = pig.GetComponent<Animator>();
            if (animator == null) animator = pig.AddComponent<Animator>();
            Animator = animator;
            Animator.applyRootMotion = false;
            Animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            _root = PigSkeleton.Require(pig.transform, PigSkeleton.RootBone);
            // Default pose of the model: restored before every sample, so a property the clip does not key
            // (and anything IK wrote last frame) never leaks into the next pose.
            _bones = _root.GetComponentsInChildren<Transform>(true);
            _restPos = new Vector3[_bones.Length];
            _restRot = new Quaternion[_bones.Length];
            _restScale = new Vector3[_bones.Length];
            for (int i = 0; i < _bones.Length; i++)
            {
                _bones[i].GetLocalPositionAndRotation(out _restPos[i], out _restRot[i]);
                _restScale[i] = _bones[i].localScale;
            }
            _graph = PlayableGraph.Create("pig " + pig.name);
            _graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            _output = AnimationPlayableOutput.Create(_graph, "pose", Animator);
        }

        public void SetClip(AnimationClip clip, bool loop)
        {
            if (_playable.IsValid()) _playable.Destroy();
            Clip = clip;
            Loop = loop;
            _playable = AnimationClipPlayable.Create(_graph, clip);
            _playable.SetApplyFootIK(false);
            _playable.SetApplyPlayableIK(false);
            _output.SetSourcePlayable(_playable);
            Evaluate(clip.length);
            var end = _root.position;
            Evaluate(0.0);
            CycleTravel = loop ? end - _root.position : Vector3.zero;
        }

        /// <summary>Raw clip pose at <paramref name="time"/> (clamped to the clip, no cycle shift).</summary>
        public void Evaluate(double time)
        {
            for (int i = 0; i < _bones.Length; i++)
            {
                _bones[i].SetLocalPositionAndRotation(_restPos[i], _restRot[i]);
                _bones[i].localScale = _restScale[i];
            }
            _playable.SetTime(time);
            _graph.Evaluate(0f);
        }

        /// <summary>Pose at <paramref name="time"/>; a loop continues with the root shifted by whole cycles.</summary>
        public void Sample(double time)
        {
            if (Clip == null) throw new InvalidOperationException("no clip");
            double len = Clip.length;
            if (!Loop || len <= 0)
            {
                Evaluate(Math.Min(time, len));
                return;
            }
            double cycles = Math.Floor(time / len);
            Evaluate(time - cycles * len);
            if (cycles != 0) _root.position += (float)cycles * CycleTravel;
        }

        public void Dispose()
        {
            if (_graph.IsValid()) _graph.Destroy();
        }
    }
}
