using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Logical audio mix buses defined by ADR-013 (engine-free).</summary>
    public enum AudioBus
    {
        Master = 0,
        Music = 1,
        Ambience = 2,
        Sfx = 3,
        Ui = 4
    }

    /// <summary>Reason an active voice stopped playing.</summary>
    public enum AudioStopReason
    {
        Completed = 0,
        Evicted = 1
    }

    /// <summary>Immutable audio cue trigger request submitted to <see cref="AudioCueRouter"/>.</summary>
    public readonly struct AudioCueRequest
    {
        public readonly string CueId;
        public readonly AudioBus Bus;
        public readonly int Priority;
        public readonly int DurationTicks;
        public readonly bool IsGameplayCritical;
        public readonly string? SubtitleKey;
        public readonly float VolumeDb;

        public AudioCueRequest(
            string cueId,
            AudioBus bus,
            int priority,
            int durationTicks,
            bool isGameplayCritical = false,
            string? subtitleKey = null,
            float volumeDb = 0f)
        {
            if (string.IsNullOrWhiteSpace(cueId))
            {
                throw new ArgumentException("CueId must be non-empty.", nameof(cueId));
            }

            if (!Enum.IsDefined(typeof(AudioBus), bus))
            {
                throw new ArgumentOutOfRangeException(nameof(bus));
            }

            if (durationTicks < 1)
            {
                throw new ArgumentOutOfRangeException(nameof(durationTicks), "DurationTicks must be >= 1.");
            }

            CueId = cueId;
            Bus = bus;
            Priority = priority;
            DurationTicks = durationTicks;
            IsGameplayCritical = isGameplayCritical;
            SubtitleKey = string.IsNullOrWhiteSpace(subtitleKey) ? null : subtitleKey;
            VolumeDb = volumeDb;
        }
    }

    /// <summary>Deterministic playback command emitted by <see cref="AudioCueRouter"/> for presentation.</summary>
    public readonly struct AudioPlayCommand
    {
        public readonly long Tick;
        public readonly long VoiceId;
        public readonly string CueId;
        public readonly AudioBus Bus;
        public readonly int Priority;
        public readonly bool IsGameplayCritical;
        public readonly string? SubtitleKey;
        public readonly float VolumeDb;

        public AudioPlayCommand(
            long tick,
            long voiceId,
            string cueId,
            AudioBus bus,
            int priority,
            bool isGameplayCritical,
            string? subtitleKey,
            float volumeDb)
        {
            Tick = tick;
            VoiceId = voiceId;
            CueId = cueId;
            Bus = bus;
            Priority = priority;
            IsGameplayCritical = isGameplayCritical;
            SubtitleKey = subtitleKey;
            VolumeDb = volumeDb;
        }
    }

    /// <summary>Deterministic stop/eviction command emitted when a voice finishes or is stolen.</summary>
    public readonly struct AudioStopCommand
    {
        public readonly long Tick;
        public readonly long VoiceId;
        public readonly string CueId;
        public readonly AudioBus Bus;
        public readonly AudioStopReason Reason;

        public AudioStopCommand(long tick, long voiceId, string cueId, AudioBus bus, AudioStopReason reason)
        {
            Tick = tick;
            VoiceId = voiceId;
            CueId = cueId;
            Bus = bus;
            Reason = reason;
        }
    }

    /// <summary>Subtitle event paired with an accepted audio cue (ZR-20.7).</summary>
    public readonly struct SubtitleCueEvent
    {
        public readonly long Tick;
        public readonly long VoiceId;
        public readonly string CueId;
        public readonly string SubtitleKey;
        public readonly AudioBus Bus;
        public readonly bool IsGameplayCritical;

        public SubtitleCueEvent(
            long tick,
            long voiceId,
            string cueId,
            string subtitleKey,
            AudioBus bus,
            bool isGameplayCritical)
        {
            Tick = tick;
            VoiceId = voiceId;
            CueId = cueId;
            SubtitleKey = subtitleKey;
            Bus = bus;
            IsGameplayCritical = isGameplayCritical;
        }
    }

    /// <summary>Per-tick paired output of audio playback commands, stops, and subtitle events.</summary>
    public sealed class AudioTickResult
    {
        public long Tick { get; }
        public IReadOnlyList<AudioPlayCommand> PlayCommands { get; }
        public IReadOnlyList<AudioStopCommand> StopCommands { get; }
        public IReadOnlyList<SubtitleCueEvent> SubtitleEvents { get; }

        public AudioTickResult(
            long tick,
            IReadOnlyList<AudioPlayCommand> playCommands,
            IReadOnlyList<AudioStopCommand> stopCommands,
            IReadOnlyList<SubtitleCueEvent> subtitleEvents)
        {
            Tick = tick;
            PlayCommands = playCommands;
            StopCommands = stopCommands;
            SubtitleEvents = subtitleEvents;
        }
    }

    /// <summary>Voice concurrency limits per bus and for the overall mix (M2/M3 defaults).</summary>
    public sealed class AudioMixLimits
    {
        public int MaxTotalVoices { get; }
        public int MasterLimit { get; }
        public int MusicLimit { get; }
        public int AmbienceLimit { get; }
        public int SfxLimit { get; }
        public int UiLimit { get; }

        public AudioMixLimits(
            int maxTotalVoices = 64,
            int masterLimit = 64,
            int musicLimit = 2,
            int ambienceLimit = 4,
            int sfxLimit = 48,
            int uiLimit = 8)
        {
            if (maxTotalVoices < 0) throw new ArgumentOutOfRangeException(nameof(maxTotalVoices));
            if (masterLimit < 0) throw new ArgumentOutOfRangeException(nameof(masterLimit));
            if (musicLimit < 0) throw new ArgumentOutOfRangeException(nameof(musicLimit));
            if (ambienceLimit < 0) throw new ArgumentOutOfRangeException(nameof(ambienceLimit));
            if (sfxLimit < 0) throw new ArgumentOutOfRangeException(nameof(sfxLimit));
            if (uiLimit < 0) throw new ArgumentOutOfRangeException(nameof(uiLimit));

            MaxTotalVoices = maxTotalVoices;
            MasterLimit = masterLimit;
            MusicLimit = musicLimit;
            AmbienceLimit = ambienceLimit;
            SfxLimit = sfxLimit;
            UiLimit = uiLimit;
        }

        public int GetBusLimit(AudioBus bus)
        {
            switch (bus)
            {
                case AudioBus.Master: return MasterLimit;
                case AudioBus.Music: return MusicLimit;
                case AudioBus.Ambience: return AmbienceLimit;
                case AudioBus.Sfx: return SfxLimit;
                case AudioBus.Ui: return UiLimit;
                default: throw new ArgumentOutOfRangeException(nameof(bus));
            }
        }
    }

    /// <summary>
    /// Deterministic, engine-free audio cue router and voice-stealing arbiter (ADR-013, ZR-20.7).
    /// Guarantees <see cref="StealsOfCritical"/> == 0 and emits paired playback and subtitle events per tick.
    /// </summary>
    public sealed class AudioCueRouter
    {
        private readonly struct ActiveVoice
        {
            public readonly long VoiceId;
            public readonly long StartTick;
            public readonly long EndTick;
            public readonly string CueId;
            public readonly AudioBus Bus;
            public readonly int Priority;
            public readonly bool IsGameplayCritical;

            public ActiveVoice(
                long voiceId,
                long startTick,
                long endTick,
                string cueId,
                AudioBus bus,
                int priority,
                bool isGameplayCritical)
            {
                VoiceId = voiceId;
                StartTick = startTick;
                EndTick = endTick;
                CueId = cueId;
                Bus = bus;
                Priority = priority;
                IsGameplayCritical = isGameplayCritical;
            }
        }

        private readonly struct QueuedRequest
        {
            public readonly AudioCueRequest Request;
            public readonly long ArrivalSequence;

            public QueuedRequest(in AudioCueRequest request, long arrivalSequence)
            {
                Request = request;
                ArrivalSequence = arrivalSequence;
            }
        }

        private sealed class RequestOrderComparer : IComparer<QueuedRequest>
        {
            public static readonly RequestOrderComparer Instance = new RequestOrderComparer();

            public int Compare(QueuedRequest a, QueuedRequest b)
            {
                // Critical cues first, then higher priority, then Ordinal CueId, then arrival sequence.
                int c = b.Request.IsGameplayCritical.CompareTo(a.Request.IsGameplayCritical);
                if (c != 0) return c;
                c = b.Request.Priority.CompareTo(a.Request.Priority);
                if (c != 0) return c;
                c = StringComparer.Ordinal.Compare(a.Request.CueId, b.Request.CueId);
                return c != 0 ? c : a.ArrivalSequence.CompareTo(b.ArrivalSequence);
            }
        }

        private readonly AudioMixLimits _limits;
        private readonly List<ActiveVoice> _activeVoices = new List<ActiveVoice>();
        private readonly List<QueuedRequest> _pending = new List<QueuedRequest>();
        private long _nextVoiceId = 1;
        private long _nextArrivalSequence = 1;

        public int StealsOfCritical { get; private set; }
        public int StealsOfNonCritical { get; private set; }
        public int DroppedNonCritical { get; private set; }
        public int ActiveVoiceCount => _activeVoices.Count;

        public AudioCueRouter() : this(new AudioMixLimits())
        {
        }

        public AudioCueRouter(AudioMixLimits limits)
        {
            _limits = limits ?? throw new ArgumentNullException(nameof(limits));
        }

        public int GetActiveVoiceCount(AudioBus bus)
        {
            int count = 0;
            for (int i = 0; i < _activeVoices.Count; i++)
            {
                if (_activeVoices[i].Bus == bus) count++;
            }
            return count;
        }

        public void Enqueue(in AudioCueRequest request)
        {
            _pending.Add(new QueuedRequest(in request, _nextArrivalSequence++));
        }

        public AudioTickResult ProcessTick(long tick)
        {
            if (tick < 0)
            {
                throw new ArgumentOutOfRangeException(nameof(tick), "Tick must be >= 0.");
            }

            var playCommands = new List<AudioPlayCommand>();
            var stopCommands = new List<AudioStopCommand>();
            var subtitleEvents = new List<SubtitleCueEvent>();

            // 1. Retire completed voices deterministically (ordered by VoiceId).
            for (int i = 0; i < _activeVoices.Count; i++)
            {
                ActiveVoice v = _activeVoices[i];
                if (v.EndTick <= tick)
                {
                    stopCommands.Add(new AudioStopCommand(tick, v.VoiceId, v.CueId, v.Bus, AudioStopReason.Completed));
                    _activeVoices.RemoveAt(i);
                    i--;
                }
            }

            // 2. Sort pending requests deterministically for this tick.
            _pending.Sort(RequestOrderComparer.Instance);

            for (int i = 0; i < _pending.Count; i++)
            {
                AudioCueRequest req = _pending[i].Request;
                int busLimit = _limits.GetBusLimit(req.Bus);

                if (req.IsGameplayCritical)
                {
                    // Critical cues must remain audible and must never steal another critical voice.
                    while (GetActiveVoiceCount(req.Bus) >= busLimit)
                    {
                        int victimIndex = FindVictimIndex(filterByBus: true, req.Bus);
                        if (victimIndex < 0) break;
                        EvictVoiceAt(victimIndex, tick, stopCommands);
                    }

                    while (_activeVoices.Count >= _limits.MaxTotalVoices)
                    {
                        int victimIndex = FindVictimIndex(filterByBus: false, req.Bus);
                        if (victimIndex < 0) break;
                        EvictVoiceAt(victimIndex, tick, stopCommands);
                    }

                    StartVoice(in req, tick, playCommands, subtitleEvents);
                    continue;
                }

                bool needBusEvict = GetActiveVoiceCount(req.Bus) >= busLimit;
                if (needBusEvict)
                {
                    if (busLimit <= 0)
                    {
                        DroppedNonCritical++;
                        continue;
                    }

                    int busVictimIndex = FindVictimIndex(filterByBus: true, req.Bus);
                    if (busVictimIndex < 0 || req.Priority < _activeVoices[busVictimIndex].Priority)
                    {
                        DroppedNonCritical++;
                        continue;
                    }

                    EvictVoiceAt(busVictimIndex, tick, stopCommands);
                }
                else if (_activeVoices.Count >= _limits.MaxTotalVoices)
                {
                    if (_limits.MaxTotalVoices <= 0)
                    {
                        DroppedNonCritical++;
                        continue;
                    }

                    int globalVictimIndex = FindVictimIndex(filterByBus: false, req.Bus);
                    if (globalVictimIndex < 0 || req.Priority < _activeVoices[globalVictimIndex].Priority)
                    {
                        DroppedNonCritical++;
                        continue;
                    }

                    EvictVoiceAt(globalVictimIndex, tick, stopCommands);
                }

                StartVoice(in req, tick, playCommands, subtitleEvents);
            }

            _pending.Clear();
            return new AudioTickResult(tick, playCommands, stopCommands, subtitleEvents);
        }

        private int FindVictimIndex(bool filterByBus, AudioBus bus)
        {
            int bestIndex = -1;
            for (int i = 0; i < _activeVoices.Count; i++)
            {
                ActiveVoice candidate = _activeVoices[i];
                if (candidate.IsGameplayCritical) continue;
                if (filterByBus && candidate.Bus != bus) continue;

                if (bestIndex < 0 || IsBetterVictim(in candidate, _activeVoices[bestIndex]))
                {
                    bestIndex = i;
                }
            }
            return bestIndex;
        }

        private static bool IsBetterVictim(in ActiveVoice candidate, in ActiveVoice currentBest)
        {
            // Eviction order: lowest Priority -> earliest StartTick -> Ordinal CueId -> lowest VoiceId.
            int c = candidate.Priority.CompareTo(currentBest.Priority);
            if (c != 0) return c < 0;

            c = candidate.StartTick.CompareTo(currentBest.StartTick);
            if (c != 0) return c < 0;

            c = StringComparer.Ordinal.Compare(candidate.CueId, currentBest.CueId);
            if (c != 0) return c < 0;

            return candidate.VoiceId < currentBest.VoiceId;
        }

        private void EvictVoiceAt(int index, long tick, List<AudioStopCommand> stopCommands)
        {
            ActiveVoice victim = _activeVoices[index];
            _activeVoices.RemoveAt(index);
            StealsOfNonCritical++;
            stopCommands.Add(new AudioStopCommand(tick, victim.VoiceId, victim.CueId, victim.Bus, AudioStopReason.Evicted));
        }

        private void StartVoice(
            in AudioCueRequest req,
            long tick,
            List<AudioPlayCommand> playCommands,
            List<SubtitleCueEvent> subtitleEvents)
        {
            long voiceId = _nextVoiceId++;
            long endTick = tick + req.DurationTicks;
            _activeVoices.Add(new ActiveVoice(
                voiceId,
                tick,
                endTick,
                req.CueId,
                req.Bus,
                req.Priority,
                req.IsGameplayCritical));

            playCommands.Add(new AudioPlayCommand(
                tick,
                voiceId,
                req.CueId,
                req.Bus,
                req.Priority,
                req.IsGameplayCritical,
                req.SubtitleKey,
                req.VolumeDb));

            if (req.SubtitleKey != null)
            {
                subtitleEvents.Add(new SubtitleCueEvent(
                    tick,
                    voiceId,
                    req.CueId,
                    req.SubtitleKey,
                    req.Bus,
                    req.IsGameplayCritical));
            }
        }
    }
}
