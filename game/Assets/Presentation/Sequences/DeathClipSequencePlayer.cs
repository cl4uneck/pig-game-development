#nullable enable
using System;
using System.Collections.Generic;
using Sim.Core;
using UnityEngine;

namespace Pig.Presentation.Sequences
{
    /// <summary>One line of the playback report: a step that started, the skip request or the transition.</summary>
    public readonly struct DeathClipLogEntry
    {
        public readonly int Frame;
        public readonly string Type;
        public readonly string Ref;

        public DeathClipLogEntry(int frame, string type, string @ref)
        {
            Frame = frame;
            Type = type;
            Ref = @ref;
        }

        public override string ToString() => $"{Frame}:{Type}:{Ref}";
    }

    /// <summary>
    /// SequencePlayer for one DeathClipSpec (roadmap 2.7, ADR-005 section 5). Steps one frame per sim tick
    /// (<see cref="SimTick.Hz"/>), so the frame index is the only clock: the same spec, victim clip and seed give
    /// the same transforms in every run. Skip and natural end go through <see cref="DeathClipPlayback"/> from
    /// Sim.Core and both lead to the same <see cref="DeathClipEvent.ProceedToSiblingChoice"/> (R19, R34).
    /// Freeze only stops the victim clip time: the sim on the host keeps running (ADR-002).
    /// </summary>
    public sealed class DeathClipSequencePlayer
    {
        public const int FramesPerSecond = SimTick.Hz;
        private const double Eps = 1e-6;

        private readonly DeathClipSpec _spec;
        private readonly DeathClipStage _stage;
        private readonly AnimationClip? _victimClip;
        private readonly DeathClipPlayback _playback;
        private readonly List<DeathClipLogEntry> _log = new();
        private readonly DeathClipStep? _cut;
        private readonly double _shakePhaseA;
        private readonly double _shakePhaseB;
        private int _nextStep;

        public DeathClipSequencePlayer(DeathClipSpec spec, DeathClipStage stage, AnimationClip? victimClip,
            bool isLocalVictim = true)
        {
            _spec = spec ?? throw new ArgumentNullException(nameof(spec));
            _stage = stage ?? throw new ArgumentNullException(nameof(stage));
            _victimClip = victimClip;
            if (!spec.Skippable) throw new ArgumentException("death clips must be skippable (R34)", nameof(spec));
            if (spec.DurationS > DeathClipTimeline.DefaultTotalMaxSeconds + Eps)
                throw new ArgumentException($"duration_s {spec.DurationS} exceeds death_clip.total_max_s", nameof(spec));

            // The clip's own length is the end; skip and the block budget keep the R34 defaults.
            var timeline = new DeathClipTimeline(totalMaxSeconds: spec.DurationS);
            _playback = timeline.Start(spec.Cause, startTick: 0, isLocalVictim);
            foreach (var s in spec.Steps)
                if (s.Type == "cut") { _cut = s; break; }

            var rng = new SplitMix64(((ulong)spec.Seed << 1) ^ 0xD1B54A32D192ED03UL);
            _shakePhaseA = rng.Next01() * Math.PI * 2.0;
            _shakePhaseB = rng.Next01() * Math.PI * 2.0;
        }

        /// <summary>Next frame to show (0-based). Frame f shows time f / <see cref="FramesPerSecond"/>.</summary>
        public int Frame { get; private set; }

        /// <summary>Frames the clip shows when nobody skips: duration_s at 30 Hz.</summary>
        public int FrameCount => (int)(_playback.EndTick - _playback.StartTick);

        public bool IsFinished => _playback.IsFinished;
        public bool WasSkipped => _playback.WasSkipped;
        public int SkipAvailableFrame => (int)(_playback.SkipAvailableTick - _playback.StartTick);
        public int? TransitionFrame { get; private set; }
        public int? SkipRequestFrame { get; private set; }
        public IReadOnlyList<DeathClipLogEntry> Log => _log;
        public DeathClipSpec Spec => _spec;
        public DeathClipStage Stage => _stage;

        /// <summary>
        /// Shows the current frame and advances. Returns the transition once, on the frame the clip ran out;
        /// that frame is not drawn.
        /// </summary>
        public DeathClipEvent Tick()
        {
            if (IsFinished) return DeathClipEvent.None;
            var ev = _playback.Update(_playback.StartTick + Frame);
            if (ev != DeathClipEvent.None)
            {
                Transition(Frame);
                return ev;
            }
            Apply(Frame);
            Frame++;
            return DeathClipEvent.None;
        }

        /// <summary>Skip request at the current frame (before it is drawn). Rejected before skip_after_s.</summary>
        public DeathClipEvent RequestSkip()
        {
            if (IsFinished) return DeathClipEvent.None;
            _log.Add(new DeathClipLogEntry(Frame, "skip_request", ""));
            var ev = _playback.Skip(_playback.StartTick + Frame);
            if (ev != DeathClipEvent.None)
            {
                SkipRequestFrame = Frame;
                Transition(Frame);
            }
            return ev;
        }

        private void Transition(int frame)
        {
            TransitionFrame = frame;
            _log.Add(new DeathClipLogEntry(frame, "transition",
                DeathClipEvent.ProceedToSiblingChoice + (WasSkipped ? " (skip)" : " (end)")));
        }

        /// <summary>Victim clip time at sequence time t: freezes slow it by their time_scale.</summary>
        public double ClipTimeAt(double t)
        {
            double lost = 0;
            foreach (var s in _spec.Steps)
            {
                if (s.Type != "freeze" || s.T >= t) continue;
                double overlap = Math.Min(t, s.End) - s.T;
                if (overlap > 0) lost += overlap * (1.0 - s.TimeScale);
            }
            return t - lost;
        }

        private static int FrameOf(double seconds) => (int)Math.Round(seconds * FramesPerSecond, MidpointRounding.AwayFromZero);

        private void Apply(int frame)
        {
            double t = (double)frame / FramesPerSecond;

            // Events that start on this frame, in authoring order.
            while (_nextStep < _spec.Steps.Count && FrameOf(_spec.Steps[_nextStep].T) <= frame)
            {
                var s = _spec.Steps[_nextStep++];
                _log.Add(new DeathClipLogEntry(frame, s.Type, s.Id ?? s.Key ?? s.Set ?? ""));
            }

            bool afterCut = _cut != null && frame >= FrameOf(_cut.T);
            _stage.World.gameObject.SetActive(!afterCut);
            _stage.Camera.backgroundColor = afterCut ? new Color(0.16f, 0.16f, 0.18f) : new Color(0.62f, 0.74f, 0.82f);

            if (!afterCut)
            {
                if (_victimClip != null)
                {
                    float ct = (float)Math.Min(ClipTimeAt(t), _victimClip.length);
                    _victimClip.SampleAnimation(_stage.Victim, ct);
                }
                ApplySquash(t);
                foreach (var v in _stage.Vfx)
                {
                    bool on = frame >= FrameOf(v.T0);
                    v.Root.SetActive(on);
                    if (on) v.Update(t - v.T0);
                }
            }

            ApplyCamera(t);
            ApplyFinale(frame, t);
        }

        private void ApplySquash(double t)
        {
            double v = 1.0;
            foreach (var s in _spec.Steps)
            {
                if (s.Type != "squash" || s.T > t + Eps || s.Curve.Count == 0) continue;
                v = Sample(s.Curve, t - s.T);
            }
            float y = (float)Math.Max(0.05, v);
            float xz = 1f / Mathf.Sqrt(y);
            _stage.VictimPivot.localScale = new Vector3(xz, y, xz);
        }

        private static double Sample(IReadOnlyList<(double t, double v)> curve, double u)
        {
            if (u <= curve[0].t) return curve[0].v;
            for (int i = 1; i < curve.Count; i++)
            {
                if (u <= curve[i].t)
                {
                    var (t0, v0) = curve[i - 1];
                    var (t1, v1) = curve[i];
                    return t1 - t0 <= 0 ? v1 : v0 + (v1 - v0) * (u - t0) / (t1 - t0);
                }
            }
            return curve[curve.Count - 1].v;
        }

        private void ApplyCamera(double t)
        {
            var cam = _stage.Camera.transform;
            var center = _stage.VictimPivot.position + new Vector3(0f, DeathClipStage.VictimCenterHeight, 0f);
            var o = _spec.CameraOffset;
            // Spec axes are x right, y forward, z up (Blender); Unity is x right, y up, z forward.
            var offset = new Vector3((float)o[0], (float)o[2], (float)o[1]);
            if (_spec.CameraPreset == "top_down")
            {
                cam.position = _stage.VictimPivot.position + offset;
                cam.rotation = Quaternion.LookRotation(center - cam.position, Vector3.forward);
            }
            else
            {
                if (offset.sqrMagnitude < 1e-6f) offset = new Vector3(1.2f, 0.8f, -1.2f);
                cam.position = center + offset;
                cam.rotation = Quaternion.LookRotation(center - cam.position, Vector3.up);
            }

            foreach (var s in _spec.Steps)
            {
                if (s.Type != "shake" || t < s.T - Eps || t >= s.End - Eps || s.Dur <= 0) continue;
                double u = t - s.T;
                float amp = (float)(0.04 * (1.0 - u / s.Dur));
                var local = new Vector3((float)Math.Sin(2 * Math.PI * 17 * u + _shakePhaseA),
                    (float)Math.Sin(2 * Math.PI * 23 * u + _shakePhaseB), 0f) * amp;
                cam.position += cam.rotation * local;
            }
            _stage.Camera.fieldOfView = (float)_spec.FovDeg;
        }

        private void ApplyFinale(int frame, double t)
        {
            bool tag = false, card = false, caption = false;
            double fade = 0;
            double stampAge = -1;
            foreach (var s in _spec.Steps)
            {
                bool on = frame >= FrameOf(s.T) && frame < FrameOf(s.End);
                switch (s.Type)
                {
                    case "tag":
                        if (on) { tag = true; stampAge = t - s.T; }
                        break;
                    case "card":
                        card |= on;
                        break;
                    case "caption":
                        caption |= on;
                        break;
                    case "fade":
                        if (frame >= FrameOf(s.T))
                            fade = Math.Max(fade, s.Dur <= 0 ? 1.0 : Math.Min(1.0, (t - s.T) / s.Dur));
                        break;
                }
            }
            _stage.Tag!.SetActive(tag);
            if (tag && _stage.Stamp != null)
            {
                // The stamp slams down in 0.1 s (rubric R4/R6: the cut lands on the stamp).
                float k = Mathf.Lerp(1.5f, 1f, Mathf.Clamp01((float)stampAge / 0.1f));
                _stage.Stamp.localScale = new Vector3(0.24f * k, 0.05f * k, 1f);
            }
            _stage.Card!.SetActive(card);
            _stage.Caption!.SetActive(caption);
            float f = (float)fade;
            _stage.FadeQuad!.localScale = f > 0 ? new Vector3(f * 2f, f * 2f, 1f) : Vector3.zero;
        }
    }

    /// <summary>Frame hash for replay determinism: FNV-1a over every transform, active flag and the camera FOV.</summary>
    public static class DeathClipFrameHasher
    {
        public static ulong Hash(GameObject root, Camera camera, out bool hasNaN)
        {
            ulong h = 14695981039346656037UL;
            hasNaN = false;
            foreach (var tr in root.GetComponentsInChildren<Transform>(true))
            {
                h = Mix(h, tr.gameObject.activeInHierarchy ? 1u : 0u);
                var p = tr.localPosition;
                var q = tr.localRotation;
                var s = tr.localScale;
                hasNaN |= Add(ref h, p.x) | Add(ref h, p.y) | Add(ref h, p.z);
                hasNaN |= Add(ref h, q.x) | Add(ref h, q.y) | Add(ref h, q.z) | Add(ref h, q.w);
                hasNaN |= Add(ref h, s.x) | Add(ref h, s.y) | Add(ref h, s.z);
            }
            hasNaN |= Add(ref h, camera.fieldOfView);
            return h;
        }

        private static bool Add(ref ulong h, float v)
        {
            h = Mix(h, (uint)BitConverter.SingleToInt32Bits(v));
            return float.IsNaN(v) || float.IsInfinity(v);
        }

        private static ulong Mix(ulong h, uint v)
        {
            for (int i = 0; i < 4; i++)
            {
                h ^= (v >> (8 * i)) & 0xFF;
                h *= 1099511628211UL;
            }
            return h;
        }
    }
}
