#nullable enable
using System;
using System.Collections.Generic;
using Sim.Core;
using UnityEngine;

namespace Pig.Audio
{
    /// <summary>
    /// Unity adapter over AudioCueRouter output: pooled AudioSources, code-driven buses (no AudioMixer, ADR-013),
    /// 3D attenuation for mono SFX and single-ray occlusion.
    /// </summary>
    public sealed class M2AudioPlayer : MonoBehaviour
    {
        private sealed class Voice
        {
            public long VoiceId;
            public M2AudioEvent Event = null!;
            public M3Bus Bus;
            public float BaseGain;
            public Vector3? Position;
            public AudioSource Source = null!;
            public AudioLowPassFilter Filter = null!;
            public bool Occluded;
        }

        public const float OccludedGain = 0.35f;
        public const float OccludedCutoffHz = 1200f;
        public const float ClearCutoffHz = 22000f;

        private readonly Dictionary<long, Voice> _voices = new Dictionary<long, Voice>();
        private readonly Stack<(AudioSource, AudioLowPassFilter)> _free = new Stack<(AudioSource, AudioLowPassFilter)>();
        private M2AudioBank _bank = null!;
        private Func<string, AudioClip?> _clipLoader = _ => null;
        private Func<Vector3, Vector3, bool>? _occlusion;
        private M2VoiceTable _table = null!;

        public M2BusMix Mix { get; } = new M2BusMix();
        public int EventsMissing { get; private set; }
        public int StealsOfCritical => _table.StealsOfCritical;
        public int ActiveVoiceCount => _voices.Count;
        public Vector3 ListenerPosition { get; set; }

        /// <param name="occlusion">(listener, source) -> true when blocked. Defaults to one Physics.Linecast.</param>
        public void Init(M2AudioBank bank, Func<string, AudioClip?> clipLoader, int maxVoices = 32,
            Func<Vector3, Vector3, bool>? occlusion = null)
        {
            _bank = bank;
            _clipLoader = clipLoader;
            _table = new M2VoiceTable(maxVoices);
            _occlusion = occlusion ?? ((from, to) => Physics.Linecast(from, to));
            EventsMissing = bank.EventsMissing;
        }

        public bool TryGetVoice(long voiceId, out AudioSource? source)
        {
            bool ok = _voices.TryGetValue(voiceId, out var v);
            source = ok ? v!.Source : null;
            return ok;
        }

        public float ExpectedVolume(long voiceId) => _voices.TryGetValue(voiceId, out var v) ? Gain(v) : 0f;

        public void Apply(AudioTickResult result, Func<AudioPlayCommand, Vector3?>? positionOf = null)
        {
            HashSet<long>? stoppedIds = null;
            foreach (var stop in result.StopCommands)
            {
                (stoppedIds ??= new HashSet<long>()).Add(stop.VoiceId);
                Stop(stop);
            }

            foreach (var play in result.PlayCommands)
            {
                if (stoppedIds != null && stoppedIds.Contains(play.VoiceId)) continue;
                Play(play, positionOf?.Invoke(play));
            }
        }

        public void Play(AudioPlayCommand cmd, Vector3? worldPosition = null)
        {
            if (!_bank.TryGet(cmd.CueId, out var ev) || _bank.MissingReason(cmd.CueId) != null)
            {
                EventsMissing++;
                return;
            }

            var clip = _clipLoader(ev.Clip);
            if (clip == null)
            {
                EventsMissing++;
                return;
            }

            bool critical = cmd.IsGameplayCritical || ev.GameplayCritical;
            if (!_table.Admit(cmd.VoiceId, critical, cmd.Priority, out long evicted)) return;
            if (evicted >= 0) Release(evicted);

            var (src, filter) = Rent();
            var voice = new Voice
            {
                VoiceId = cmd.VoiceId,
                Event = ev,
                Bus = M2AudioBusMapper.Map(cmd.Bus, critical, ev.Class),
                BaseGain = M2AudioBusMapper.DbToLinear(cmd.VolumeDb),
                Position = worldPosition,
                Source = src,
                Filter = filter,
            };
            _voices[cmd.VoiceId] = voice;

            src.clip = clip;
            src.loop = ev.Loops;
            if (worldPosition.HasValue)
            {
                src.transform.position = worldPosition.Value;
                src.spatialBlend = 1f;
                src.rolloffMode = AudioRolloffMode.Logarithmic;
                src.minDistance = 1f;
                src.maxDistance = 30f;
            }
            else
            {
                src.spatialBlend = 0f;
            }

            Refresh(voice);
            src.Play();
        }

        public void Stop(AudioStopCommand cmd)
        {
            if (_voices.ContainsKey(cmd.VoiceId)) Release(cmd.VoiceId);
        }

        private void Update() => Tick(Time.unscaledDeltaTime);

        /// <summary>Advances ducking, occlusion and volumes; voice end comes from the router's stop commands.</summary>
        public void Tick(float deltaSeconds)
        {
            Mix.Update(deltaSeconds);
            foreach (var v in _voices.Values) Refresh(v);
        }

        private float Gain(Voice v) => v.BaseGain * Mix.GetVolume(v.Bus) * (v.Occluded ? OccludedGain : 1f);

        private void Refresh(Voice v)
        {
            v.Occluded = v.Position.HasValue && _occlusion != null && _occlusion(ListenerPosition, v.Position.Value);
            v.Source.volume = Mathf.Clamp01(Gain(v));
            v.Filter.cutoffFrequency = v.Occluded ? OccludedCutoffHz : ClearCutoffHz;
        }

        private void Release(long voiceId)
        {
            if (!_voices.TryGetValue(voiceId, out var v)) return;
            v.Source.Stop();
            v.Source.clip = null;
            _free.Push((v.Source, v.Filter));
            _voices.Remove(voiceId);
            _table.Release(voiceId);
        }

        private (AudioSource, AudioLowPassFilter) Rent()
        {
            if (_free.Count > 0) return _free.Pop();
            var go = new GameObject("M2AudioVoice");
            go.transform.SetParent(transform, false);
            var src = go.AddComponent<AudioSource>();
            src.playOnAwake = false;
            var filter = go.AddComponent<AudioLowPassFilter>();
            return (src, filter);
        }
    }
}
