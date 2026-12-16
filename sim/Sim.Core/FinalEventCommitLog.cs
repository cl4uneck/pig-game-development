using System;
using System.Collections.Generic;
using System.Linq;

namespace Sim.Core
{
    /// <summary>The stored outcome of one committed final event; returned unchanged on every replay.</summary>
    public sealed class FinalEventRecord
    {
        public FinalEventId EventId { get; }
        public long ScoreAdded { get; }
        public long DeltaXp { get; }
        public IReadOnlyList<string> NewDiscoveries { get; }
        public IReadOnlyList<string> Guests { get; }

        internal FinalEventRecord(FinalEventId eventId, long scoreAdded, long deltaXp,
            IReadOnlyList<string> newDiscoveries, IReadOnlyList<string> guests)
        {
            EventId = eventId;
            ScoreAdded = scoreAdded;
            DeltaXp = deltaXp;
            NewDiscoveries = newDiscoveries;
            Guests = guests;
        }
    }

    /// <summary>A pending delivery to a guest, keyed by (eventId, stableGuestProfileId).</summary>
    public readonly struct FinalEventDelivery : IEquatable<FinalEventDelivery>
    {
        public FinalEventId EventId { get; }
        public string StableGuestProfileId { get; }

        public FinalEventDelivery(FinalEventId eventId, string stableGuestProfileId)
        {
            EventId = eventId ?? throw new ArgumentNullException(nameof(eventId));
            StableGuestProfileId = stableGuestProfileId ?? throw new ArgumentNullException(nameof(stableGuestProfileId));
        }

        public bool Equals(FinalEventDelivery other) =>
            EventId.Equals(other.EventId) && StableGuestProfileId == other.StableGuestProfileId;

        public override bool Equals(object? obj) => obj is FinalEventDelivery d && Equals(d);
        public override int GetHashCode() =>
            (int)StableHash.Fnv1a64(EventId.ToCanonicalBytes(), StableHash.Fnv1a64(StableGuestProfileId));
    }

    /// <summary>The host owner profile slice that a final event changes. Copyable so a commit works on a copy.</summary>
    public sealed class FinalEventProfile
    {
        public HashSet<string> Discoveries { get; } = new HashSet<string>(StringComparer.Ordinal);
        public long Xp { get; set; }
        public long Score { get; set; }
        internal Dictionary<string, FinalEventRecord> Committed { get; } = new Dictionary<string, FinalEventRecord>();
        internal List<FinalEventDelivery> PendingDeliveries { get; } = new List<FinalEventDelivery>();

        public IReadOnlyCollection<FinalEventRecord> CommittedEvents => Committed.Values;
        public IReadOnlyList<FinalEventDelivery> Deliveries => PendingDeliveries;

        public FinalEventProfile Clone()
        {
            var copy = new FinalEventProfile { Xp = Xp, Score = Score };
            foreach (var d in Discoveries) copy.Discoveries.Add(d);
            foreach (var pair in Committed) copy.Committed[pair.Key] = pair.Value;
            copy.PendingDeliveries.AddRange(PendingDeliveries);
            return copy;
        }
    }

    public enum FinalEventCommitStatus
    {
        /// <summary>New event applied once and published.</summary>
        Committed,
        /// <summary>Same event ID replayed: stored result returned, nothing added.</summary>
        Duplicate,
        /// <summary>Same pig already has another outcomeKind: nothing added.</summary>
        Conflict,
        /// <summary>Invalid input or a failure before publication: profile unchanged.</summary>
        Rejected
    }

    public sealed class FinalEventCommitResult
    {
        public FinalEventCommitStatus Status { get; }
        public FinalEventRecord? Record { get; }
        public long ScoreAdded => Status == FinalEventCommitStatus.Committed ? Record!.ScoreAdded : 0;
        public long DeltaXp => Status == FinalEventCommitStatus.Committed ? Record!.DeltaXp : 0;
        public int NewDiscoveryCount => Status == FinalEventCommitStatus.Committed ? Record!.NewDiscoveries.Count : 0;

        internal FinalEventCommitResult(FinalEventCommitStatus status, FinalEventRecord? record)
        {
            Status = status;
            Record = record;
        }
    }

    /// <summary>
    /// Q3: commits a final event once. Works on a copy of the profile in the order
    /// (1) merge discoveries and compute delta_xp, (2) add the whole score, (3) write committed and the guest
    /// delivery queue; the copy is published as one replacement only after every step succeeds.
    /// Callers serialize access (one host simulation thread).
    /// </summary>
    public sealed class FinalEventCommitLog
    {
        private FinalEventProfile _profile;

        public FinalEventCommitLog(FinalEventProfile? profile = null)
        {
            _profile = profile ?? new FinalEventProfile();
        }

        /// <summary>The last published profile.</summary>
        public FinalEventProfile Profile => _profile;

        /// <param name="discoveries">Discovery ID to its xp value; only IDs not yet in the profile give xp.</param>
        /// <param name="score">Already-computed whole score, added once.</param>
        /// <param name="guests">Stable guest profile IDs that need a delivery.</param>
        /// <param name="beforePublish">Hook run on the copy after all steps; a throw rolls back.</param>
        public FinalEventCommitResult Commit(FinalEventId eventId, long score,
            IReadOnlyDictionary<string, long>? discoveries = null,
            IReadOnlyList<string>? guests = null, Action<FinalEventProfile>? beforePublish = null)
        {
            if (eventId == null) throw new ArgumentNullException(nameof(eventId));

            if (_profile.Committed.TryGetValue(eventId.PigKey, out var existing))
            {
                return existing.EventId.Equals(eventId)
                    ? new FinalEventCommitResult(FinalEventCommitStatus.Duplicate, existing)
                    : new FinalEventCommitResult(FinalEventCommitStatus.Conflict, existing);
            }

            if (score < 0) return new FinalEventCommitResult(FinalEventCommitStatus.Rejected, null);
            var guestList = (guests ?? Array.Empty<string>()).Distinct(StringComparer.Ordinal).ToList();
            if (guestList.Any(string.IsNullOrWhiteSpace) ||
                (discoveries != null && discoveries.Any(d => string.IsNullOrWhiteSpace(d.Key) || d.Value < 0)))
                return new FinalEventCommitResult(FinalEventCommitStatus.Rejected, null);

            var copy = _profile.Clone();
            try
            {
                var added = new List<string>();
                long deltaXp = 0;
                if (discoveries != null)
                {
                    foreach (var pair in discoveries.OrderBy(p => p.Key, StringComparer.Ordinal))
                    {
                        if (!copy.Discoveries.Add(pair.Key)) continue;
                        added.Add(pair.Key);
                        deltaXp = checked(deltaXp + pair.Value);
                    }
                }
                copy.Xp = checked(copy.Xp + deltaXp);

                copy.Score = checked(copy.Score + score);

                var record = new FinalEventRecord(eventId, score, deltaXp, added, guestList);
                copy.Committed[eventId.PigKey] = record;
                foreach (var guest in guestList) copy.PendingDeliveries.Add(new FinalEventDelivery(eventId, guest));

                beforePublish?.Invoke(copy);
                _profile = copy;
                return new FinalEventCommitResult(FinalEventCommitStatus.Committed, record);
            }
            catch (Exception)
            {
                return new FinalEventCommitResult(FinalEventCommitStatus.Rejected, null);
            }
        }

        /// <summary>Returns true when a pending delivery was removed; a repeated ACK returns false and changes nothing.</summary>
        public bool AcknowledgeGuest(FinalEventId eventId, string stableGuestProfileId)
        {
            if (eventId == null) throw new ArgumentNullException(nameof(eventId));
            if (stableGuestProfileId == null) throw new ArgumentNullException(nameof(stableGuestProfileId));
            var key = new FinalEventDelivery(eventId, stableGuestProfileId);
            int index = _profile.PendingDeliveries.IndexOf(key);
            if (index < 0) return false;
            var copy = _profile.Clone();
            copy.PendingDeliveries.RemoveAt(index);
            _profile = copy;
            return true;
        }
    }
}
