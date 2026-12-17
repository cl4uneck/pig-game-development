using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Address of one death clip: player slot plus episode id (R34).</summary>
    public readonly struct DeathClipKey : IEquatable<DeathClipKey>, IComparable<DeathClipKey>
    {
        public int Slot { get; }
        public long EpisodeId { get; }

        public DeathClipKey(int slot, long episodeId)
        {
            Slot = slot;
            EpisodeId = episodeId;
        }

        public bool Equals(DeathClipKey other) => Slot == other.Slot && EpisodeId == other.EpisodeId;
        public override bool Equals(object obj) => obj is DeathClipKey other && Equals(other);
        public override int GetHashCode() => unchecked((int)StableHash.Mix64(StableHash.Mix64((ulong)Slot) ^ (ulong)EpisodeId));

        public int CompareTo(DeathClipKey other)
        {
            int bySlot = Slot.CompareTo(other.Slot);
            return bySlot != 0 ? bySlot : EpisodeId.CompareTo(other.EpisodeId);
        }
    }

    /// <summary>The single transition signal of one clip, addressed by its (slot, episode) pair.</summary>
    public readonly struct DeathClipOwnedEvent
    {
        public DeathClipKey Key { get; }
        public DeathClipEvent Event { get; }

        public DeathClipOwnedEvent(DeathClipKey key, DeathClipEvent clipEvent)
        {
            Key = key;
            Event = clipEvent;
        }
    }

    /// <summary>Read-only state of a started clip. Update and Skip stay with the registry only.</summary>
    public readonly struct DeathClipSnapshot
    {
        public DeathCause Cause { get; }
        public long StartTick { get; }
        public bool IsLocalVictim { get; }
        public long EndTick { get; }
        public long SkipAvailableTick { get; }

        internal DeathClipSnapshot(DeathClipPlayback playback)
        {
            Cause = playback.Cause;
            StartTick = playback.StartTick;
            IsLocalVictim = playback.IsLocalVictim;
            EndTick = playback.EndTick;
            SkipAvailableTick = playback.SkipAvailableTick;
        }
    }

    /// <summary>
    /// Routes skips to overlapping death clips by (slot, episode id). A skip only ever touches the clip
    /// with exactly that pair; early, foreign, unknown or late skips of an earlier episode change nothing.
    /// Never assigns a sibling and never touches PlayerLifecycle (R34, R19).
    /// </summary>
    public sealed class DeathClipOwnership
    {
        private readonly DeathClipTimeline _timeline;
        private readonly SortedDictionary<DeathClipKey, DeathClipPlayback> _active =
            new SortedDictionary<DeathClipKey, DeathClipPlayback>();
        private readonly HashSet<DeathClipKey> _retired = new HashSet<DeathClipKey>();

        public DeathClipOwnership(DeathClipTimeline timeline)
        {
            _timeline = timeline ?? throw new ArgumentNullException(nameof(timeline));
        }

        public int ActiveCount => _active.Count;

        public bool IsActive(DeathClipKey key) => _active.ContainsKey(key);

        /// <summary>Returns a read-only snapshot; the mutable playback never leaves the registry.</summary>
        public DeathClipSnapshot Start(DeathClipKey key, DeathCause cause, long startTick, bool isLocalVictim)
        {
            if (key.Slot < 0) throw new ArgumentOutOfRangeException(nameof(key));
            if (_active.ContainsKey(key) || _retired.Contains(key))
                throw new ArgumentException("Episode ids must be unique per slot and never reused.", nameof(key));
            DeathClipPlayback playback = _timeline.Start(cause, startTick, isLocalVictim);
            _active.Add(key, playback);
            return new DeathClipSnapshot(playback);
        }

        /// <summary>Skip for exactly this pair. Unknown or already finished pairs yield None.</summary>
        public DeathClipEvent Skip(DeathClipKey key, long tick)
        {
            if (!_active.TryGetValue(key, out DeathClipPlayback playback)) return DeathClipEvent.None;
            if (tick < playback.StartTick) return DeathClipEvent.None;
            DeathClipEvent result = playback.Skip(tick);
            if (result != DeathClipEvent.None) Retire(key);
            return result;
        }

        /// <summary>Ends every clip whose time has run out; one signal each, in slot then episode order.</summary>
        public IReadOnlyList<DeathClipOwnedEvent> Update(long tick)
        {
            var events = new List<DeathClipOwnedEvent>();
            foreach (KeyValuePair<DeathClipKey, DeathClipPlayback> entry in _active)
            {
                if (tick < entry.Value.StartTick) continue;
                DeathClipEvent result = entry.Value.Update(tick);
                if (result != DeathClipEvent.None) events.Add(new DeathClipOwnedEvent(entry.Key, result));
            }
            foreach (DeathClipOwnedEvent finished in events) Retire(finished.Key);
            return events;
        }

        private void Retire(DeathClipKey key)
        {
            _active.Remove(key);
            _retired.Add(key);
        }
    }
}
