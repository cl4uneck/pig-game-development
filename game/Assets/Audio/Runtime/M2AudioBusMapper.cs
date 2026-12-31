#nullable enable
using System;
using System.Collections.Generic;
using Sim.Core;

namespace Pig.Audio
{
    /// <summary>The M3 mix buses; implemented in code, no AudioMixer (ADR-013).</summary>
    public enum M3Bus { Master = 0, Sfx = 1, Ambient = 2, Alert = 3, Ui = 4 }

    public enum MixSnapshot { Menu = 0, Explore = 1, Alarm = 2, DeathClip = 3, Pause = 4 }

    /// <summary>Maps the engine-free router buses onto the M3 buses without touching AudioCueRouter.</summary>
    public static class M2AudioBusMapper
    {
        public static M3Bus Map(AudioBus bus, bool gameplayCritical, string? cueClass = null)
        {
            if (gameplayCritical || cueClass == "alarm") return M3Bus.Alert;
            switch (bus)
            {
                case AudioBus.Master: return M3Bus.Master;
                case AudioBus.Music:
                case AudioBus.Ambience: return M3Bus.Ambient;
                case AudioBus.Ui: return M3Bus.Ui;
                default: return M3Bus.Sfx;
            }
        }

        public static float DbToLinear(float db) => (float)Math.Pow(10.0, db / 20.0);
    }

    /// <summary>Programmatic bus volumes, state snapshots and alarm / death-clip ducking.</summary>
    public sealed class M2BusMix
    {
        private const int BusCount = 5;

        // Target linear volume per snapshot, indexed [snapshot, bus] = master, sfx, ambient, alert, ui.
        private static readonly float[,] Targets =
        {
            /* Menu      */ { 1f, 0.5f, 0.4f, 1f, 1f },
            /* Explore   */ { 1f, 1f, 1f, 1f, 1f },
            /* Alarm     */ { 1f, 0.6f, 0.35f, 1f, 0.8f },
            /* DeathClip */ { 1f, 0.8f, 0.15f, 0.7f, 0.4f },
            /* Pause     */ { 1f, 0f, 0.2f, 1f, 1f }, // Alert stays 1f for gameplay_critical cues in co-op pause (ADR-013/ЗР-20).
        };

        private readonly float[] _current = new float[BusCount];
        private readonly float[] _user = { 1f, 1f, 1f, 1f, 1f };

        public MixSnapshot Snapshot { get; private set; } = MixSnapshot.Explore;

        /// <summary>Volume change per second when a snapshot changes (ducking attack / release).</summary>
        public float Slew { get; set; } = 4f;

        public M2BusMix()
        {
            SetSnapshot(MixSnapshot.Explore, immediate: true);
        }

        public void SetSnapshot(MixSnapshot snapshot, bool immediate = false)
        {
            Snapshot = snapshot;
            if (immediate)
            {
                for (int i = 0; i < BusCount; i++) _current[i] = Targets[(int)snapshot, i];
            }
        }

        public static float TargetVolume(MixSnapshot snapshot, M3Bus bus) => Targets[(int)snapshot, (int)bus];

        public void SetUserVolume(M3Bus bus, float linear) => _user[(int)bus] = Math.Max(0f, Math.Min(1f, linear));

        /// <summary>Advances ducking towards the active snapshot.</summary>
        public void Update(float deltaSeconds)
        {
            float step = Slew * Math.Max(0f, deltaSeconds);
            for (int i = 0; i < BusCount; i++)
            {
                float target = Targets[(int)Snapshot, i];
                float d = target - _current[i];
                _current[i] = Math.Abs(d) <= step ? target : _current[i] + Math.Sign(d) * step;
            }
        }

        /// <summary>Effective volume: snapshot level x user level x master.</summary>
        public float GetVolume(M3Bus bus)
        {
            float v = _current[(int)bus] * _user[(int)bus];
            return bus == M3Bus.Master ? v : v * _current[(int)M3Bus.Master] * _user[(int)M3Bus.Master];
        }
    }

    /// <summary>
    /// Pure voice-admission policy used by the player pool: gameplay-critical (alert) voices are never evicted.
    /// </summary>
    public sealed class M2VoiceTable
    {
        private sealed class Entry
        {
            public long VoiceId;
            public bool Critical;
            public int Priority;
            public long Order;
        }

        private readonly List<Entry> _entries = new List<Entry>();
        private long _order;

        public int MaxVoices { get; }
        public int StealsOfCritical { get; private set; }
        public int Dropped { get; private set; }
        public int Count => _entries.Count;

        public M2VoiceTable(int maxVoices)
        {
            if (maxVoices < 1) throw new ArgumentOutOfRangeException(nameof(maxVoices));
            MaxVoices = maxVoices;
        }

        /// <summary>
        /// Admits a voice. Returns false when a non-critical voice is dropped. <paramref name="evicted"/> is the
        /// voice stolen to make room (or -1). Critical voices may exceed MaxVoices rather than steal a critical one.
        /// </summary>
        public bool Admit(long voiceId, bool critical, int priority, out long evicted)
        {
            evicted = -1;
            if (_entries.Count >= MaxVoices)
            {
                int victim = -1;
                for (int i = 0; i < _entries.Count; i++)
                {
                    var e = _entries[i];
                    if (e.Critical) continue;
                    if (victim < 0 || e.Priority < _entries[victim].Priority
                        || (e.Priority == _entries[victim].Priority && e.Order < _entries[victim].Order)) victim = i;
                }

                if (victim >= 0 && (critical || _entries[victim].Priority <= priority))
                {
                    evicted = _entries[victim].VoiceId;
                    _entries.RemoveAt(victim);
                }
                else if (!critical)
                {
                    Dropped++;
                    return false;
                }
                // else: critical with only critical voices playing -> over-allocate, never steal.
            }

            _entries.Add(new Entry { VoiceId = voiceId, Critical = critical, Priority = priority, Order = _order++ });
            return true;
        }

        public void Release(long voiceId) => _entries.RemoveAll(e => e.VoiceId == voiceId);
    }
}
