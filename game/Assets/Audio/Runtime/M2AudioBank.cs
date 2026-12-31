#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;

namespace Pig.Audio
{
    /// <summary>One bound audio event of the M2 stub bank (stub-m2.json).</summary>
    public sealed class M2AudioEvent
    {
        public string Id { get; }
        public string SoundId { get; }
        public string Class { get; }
        public string Clip { get; }
        public bool GameplayCritical { get; }
        public string? CaptionKey { get; }

        public M2AudioEvent(string id, string soundId, string cls, string clip, bool gameplayCritical, string? captionKey)
        {
            Id = id;
            SoundId = soundId;
            Class = cls;
            Clip = clip;
            GameplayCritical = gameplayCritical;
            CaptionKey = captionKey;
        }

        /// <summary>The proximity voice loops until the router stops it.</summary>
        public bool Loops => Class == "worker_near";
    }

    /// <summary>Loads and validates the M2 stub audio bank (ADR-013, no AudioMixer).</summary>
    public sealed class M2AudioBank
    {
        /// <summary>The ten accepted M2 events (m2-audio-stub-coverage).</summary>
        public static readonly string[] RequiredEvents =
        {
            "worker.alarm", "worker.near", "vote.open", "vote.result", "worker.shout",
            "worker.passage", "worker.conversation_occluded",
            "death_clip.electric_fence", "death_clip.stampede", "death_clip.fight"
        };

        private readonly Dictionary<string, M2AudioEvent> _events = new Dictionary<string, M2AudioEvent>();

        /// <summary>Directory used to resolve clip files; null skips the on-disk check.</summary>
        public string? ClipsDirectory { get; private set; }

        public IReadOnlyDictionary<string, M2AudioEvent> Events => _events;

        public static M2AudioBank Load(string jsonPath)
        {
            var bank = Parse(File.ReadAllText(jsonPath));
            bank.ClipsDirectory = Path.GetDirectoryName(Path.GetFullPath(jsonPath));
            return bank;
        }

        public static M2AudioBank Parse(string json)
        {
            var bank = new M2AudioBank();
            var map = JObject.Parse(json)["event-map"] as JObject;
            if (map == null) return bank;
            foreach (var prop in map.Properties())
            {
                if (!(prop.Value is JObject o)) continue;
                bank._events[prop.Name] = new M2AudioEvent(
                    prop.Name,
                    (string?)o["sound_id"] ?? "",
                    (string?)o["class"] ?? "",
                    (string?)o["clip"] ?? "",
                    (bool?)o["gameplay_critical"] ?? false,
                    (string?)o["caption"]?["key"]);
            }
            return bank;
        }

        public bool Remove(string eventId) => _events.Remove(eventId);

        public bool TryGet(string eventId, out M2AudioEvent audioEvent) => _events.TryGetValue(eventId, out audioEvent!);

        /// <summary>Why an event counts as missing, or null when it is fully bound.</summary>
        public string? MissingReason(string eventId)
        {
            if (!_events.TryGetValue(eventId, out var e)) return "event not bound";
            if (string.IsNullOrWhiteSpace(e.SoundId) || string.IsNullOrWhiteSpace(e.Clip)) return "no sound_id or clip";
            if (ClipsDirectory != null && !File.Exists(Path.Combine(ClipsDirectory, e.Clip))) return "clip file not found";
            if (e.GameplayCritical && string.IsNullOrWhiteSpace(e.CaptionKey)) return "critical event without caption.key";
            return null;
        }

        public List<string> MissingEvents(IEnumerable<string>? required = null)
        {
            var list = new List<string>();
            foreach (var id in required ?? RequiredEvents)
            {
                if (MissingReason(id) != null) list.Add(id);
            }
            return list;
        }

        /// <summary>Number of required events with no valid binding (0 on a full bank).</summary>
        public int EventsMissing => MissingEvents().Count;
    }
}
