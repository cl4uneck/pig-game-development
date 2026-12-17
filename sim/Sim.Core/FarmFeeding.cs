#nullable enable

using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Text;

namespace Sim.Core
{
    /// <summary>Outcome reason when <see cref="FarmFeeding"/> rejects a feeding event.</summary>
    public enum FarmFeedingRejection
    {
        None = 0,
        NotInFeedingPhase = 1,
        DuplicateEvent = 2,
        AlreadyFedToday = 3,
        UnknownOrDeadPig = 4,
        NotControlledByActor = 5
    }

    /// <summary>Result of processing a controlled or farm-wide feeding event.</summary>
    public readonly struct FarmFeedingResult
    {
        public bool Accepted => Rejection == FarmFeedingRejection.None;
        public FarmFeedingRejection Rejection { get; }
        public int CalendarDay { get; }

        /// <summary>
        /// Weight added to the target pig (controlled feeding) or to each living free NPC sibling
        /// (farm feeding). Zero when rejected.
        /// </summary>
        public double AppliedGainKg { get; }

        internal FarmFeedingResult(FarmFeedingRejection rejection, int calendarDay, double appliedGainKg)
        {
            Rejection = rejection;
            CalendarDay = calendarDay;
            AppliedGainKg = appliedGainKg;
        }
    }

    /// <summary>
    /// Authoritative host bridge connecting <see cref="RunFlowSnapshot"/> day/phase,
    /// <see cref="BodyResources.TryFeed"/>, and <see cref="LitterRelayState"/> off-screen growth
    /// (killtest-spec R10, R13, R23, RA-11).
    /// </summary>
    public sealed class FarmFeeding
    {
        private readonly LitterRelayState _relay;
        private readonly HashSet<string> _processedFarmEventIds = new HashSet<string>(StringComparer.Ordinal);
        private readonly HashSet<int> _farmFedDays = new HashSet<int>();
        private readonly Dictionary<int, HashSet<string>> _controlledEventsByPig = new Dictionary<int, HashSet<string>>();
        private readonly Dictionary<int, HashSet<int>> _controlledDaysByPig = new Dictionary<int, HashSet<int>>();
        private readonly Dictionary<int, HashSet<int>> _offscreenFedDaysByPig = new Dictionary<int, HashSet<int>>();

        public LitterRelayState Relay => _relay;

        public FarmFeeding(LitterRelayState relay)
        {
            _relay = relay ?? throw new ArgumentNullException(nameof(relay));
        }

        public bool HasFarmFedOnDay(int calendarDay) => _farmFedDays.Contains(calendarDay);

        public bool HasControlledPigFedOnDay(int pigId, int calendarDay) =>
            _controlledDaysByPig.TryGetValue(pigId, out HashSet<int>? days) && days.Contains(calendarDay);

        public bool HasOffscreenPigFedOnDay(int pigId, int calendarDay) =>
            _offscreenFedDaysByPig.TryGetValue(pigId, out HashSet<int>? days) && days.Contains(calendarDay);

        public bool HasPigFedOnDay(int pigId, int calendarDay) =>
            HasControlledPigFedOnDay(pigId, calendarDay) || HasOffscreenPigFedOnDay(pigId, calendarDay);

        /// <summary>
        /// Applies a confirmed feeding event for a player-controlled pig during the host's active
        /// <see cref="DayPhase.Feeding"/> phase, updating <paramref name="body"/> and <see cref="Relay"/>
        /// together. Rejects duplicates, dead pigs, NPCs, and pigs controlled by another peer without
        /// modifying either model.
        /// </summary>
        public FarmFeedingResult TryFeedControlledPig(
            RunFlowSnapshot snapshot,
            ulong actorPeerId,
            int pigId,
            BodyResources body,
            string eventId)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (body == null) throw new ArgumentNullException(nameof(body));
            RequireEventId(eventId, nameof(eventId));

            float gainKg = (float)body.FeedWeightGainKg;
            if (float.IsNaN(gainKg) || float.IsInfinity(gainKg) || gainKg < 0f)
            {
                throw new ArgumentOutOfRangeException(nameof(body), body.FeedWeightGainKg,
                    "Feed weight gain must convert to a finite non-negative float.");
            }

            if (!IsFeedingActive(snapshot))
            {
                return Rejected(FarmFeedingRejection.NotInFeedingPhase, snapshot.Day);
            }

            SiblingState? pig = _relay.GetSibling(pigId);
            if (pig == null || !pig.IsAlive)
            {
                return Rejected(FarmFeedingRejection.UnknownOrDeadPig, snapshot.Day);
            }

            if (actorPeerId == 0 || pig.ControllerPeerId == 0 || pig.ControllerPeerId != actorPeerId)
            {
                return Rejected(FarmFeedingRejection.NotControlledByActor, snapshot.Day);
            }

            if (_controlledEventsByPig.TryGetValue(pigId, out HashSet<string>? seenEvents) &&
                seenEvents.Contains(eventId))
            {
                return Rejected(FarmFeedingRejection.DuplicateEvent, snapshot.Day);
            }

            if (HasPigFedOnDay(pigId, snapshot.Day))
            {
                return Rejected(FarmFeedingRejection.AlreadyFedToday, snapshot.Day);
            }

            if (!body.TryFeed(eventId, snapshot.Day))
            {
                return Rejected(FarmFeedingRejection.DuplicateEvent, snapshot.Day);
            }

            // Preconditions above guarantee the pig is alive and controlled, and gainKg is finite >= 0.
            _relay.TryAddControlledPigWeight(pigId, gainKg);

            if (seenEvents == null)
            {
                seenEvents = new HashSet<string>(StringComparer.Ordinal);
                _controlledEventsByPig.Add(pigId, seenEvents);
            }
            seenEvents.Add(eventId);

            RecordDayForPig(_controlledDaysByPig, pigId, snapshot.Day);

            return new FarmFeedingResult(FarmFeedingRejection.None, snapshot.Day, body.FeedWeightGainKg);
        }

        /// <summary>
        /// Applies the single daily farm feeding event for free off-screen NPC siblings using the
        /// reference gain of one active piglet. Calls <see cref="LitterRelayState.ApplyOffscreenGrowthFromPlayerGain"/>
        /// at most once per host feeding day and per event ID so client retries do not stack and
        /// <see cref="LitterRelayState.OffscreenGrowthFactor"/> is applied exactly once.
        /// </summary>
        public FarmFeedingResult TryApplyFarmFeeding(
            RunFlowSnapshot snapshot,
            string eventId,
            float referencePlayerGainKg = (float)BodyResources.DefaultFeedWeightGainKg)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            RequireEventId(eventId, nameof(eventId));
            if (float.IsNaN(referencePlayerGainKg) || float.IsInfinity(referencePlayerGainKg) || referencePlayerGainKg < 0f)
            {
                throw new ArgumentOutOfRangeException(nameof(referencePlayerGainKg), referencePlayerGainKg,
                    "Reference player gain must be finite and non-negative.");
            }

            if (!IsFeedingActive(snapshot))
            {
                return Rejected(FarmFeedingRejection.NotInFeedingPhase, snapshot.Day);
            }

            if (_processedFarmEventIds.Contains(eventId))
            {
                return Rejected(FarmFeedingRejection.DuplicateEvent, snapshot.Day);
            }

            if (_farmFedDays.Contains(snapshot.Day))
            {
                return Rejected(FarmFeedingRejection.AlreadyFedToday, snapshot.Day);
            }

            var eligibleNpcIds = new List<int>();
            IReadOnlyList<SiblingState> siblings = _relay.Siblings;
            for (int i = 0; i < siblings.Count; i++)
            {
                SiblingState sibling = siblings[i];
                if (sibling.IsAlive && sibling.ControllerPeerId == 0 && !HasPigFedOnDay(sibling.Id, snapshot.Day))
                {
                    eligibleNpcIds.Add(sibling.Id);
                }
            }

            var eligibleSet = new HashSet<int>(eligibleNpcIds);
            _relay.ApplyOffscreenGrowthFromPlayerGain(referencePlayerGainKg, eligibleSet.Contains);

            _processedFarmEventIds.Add(eventId);
            _farmFedDays.Add(snapshot.Day);
            for (int i = 0; i < eligibleNpcIds.Count; i++)
            {
                RecordDayForPig(_offscreenFedDaysByPig, eligibleNpcIds[i], snapshot.Day);
            }

            return new FarmFeedingResult(
                FarmFeedingRejection.None,
                snapshot.Day,
                (double)referencePlayerGainKg * _relay.OffscreenGrowthFactor);
        }

        /// <summary>Stable FNV-1a 64-bit hash of feeding history and relay litter state.</summary>
        public ulong ComputeStateHash()
        {
            ulong h = StableHash.FnvOffsetBasis;

            var farmDays = new List<int>(_farmFedDays);
            farmDays.Sort();
            h = FoldInt32(h, farmDays.Count);
            for (int i = 0; i < farmDays.Count; i++)
            {
                h = FoldInt32(h, farmDays[i]);
            }

            var farmEvents = new List<string>(_processedFarmEventIds);
            farmEvents.Sort(StringComparer.Ordinal);
            h = FoldInt32(h, farmEvents.Count);
            for (int i = 0; i < farmEvents.Count; i++)
            {
                h = FoldString(h, farmEvents[i]);
            }

            var pigIds = new List<int>(_controlledDaysByPig.Keys);
            pigIds.Sort();
            h = FoldInt32(h, pigIds.Count);
            for (int i = 0; i < pigIds.Count; i++)
            {
                int pigId = pigIds[i];
                h = FoldInt32(h, pigId);

                var days = new List<int>(_controlledDaysByPig[pigId]);
                days.Sort();
                h = FoldInt32(h, days.Count);
                for (int j = 0; j < days.Count; j++)
                {
                    h = FoldInt32(h, days[j]);
                }

                if (_controlledEventsByPig.TryGetValue(pigId, out HashSet<string>? events))
                {
                    var sortedEvents = new List<string>(events);
                    sortedEvents.Sort(StringComparer.Ordinal);
                    h = FoldInt32(h, sortedEvents.Count);
                    for (int j = 0; j < sortedEvents.Count; j++)
                    {
                        h = FoldString(h, sortedEvents[j]);
                    }
                }
                else
                {
                    h = FoldInt32(h, 0);
                }
            }

            var offscreenPigIds = new List<int>(_offscreenFedDaysByPig.Keys);
            offscreenPigIds.Sort();
            h = FoldInt32(h, offscreenPigIds.Count);
            for (int i = 0; i < offscreenPigIds.Count; i++)
            {
                int pigId = offscreenPigIds[i];
                h = FoldInt32(h, pigId);

                var days = new List<int>(_offscreenFedDaysByPig[pigId]);
                days.Sort();
                h = FoldInt32(h, days.Count);
                for (int j = 0; j < days.Count; j++)
                {
                    h = FoldInt32(h, days[j]);
                }
            }

            IReadOnlyList<SiblingState> siblings = _relay.Siblings;
            h = FoldInt32(h, siblings.Count);
            for (int i = 0; i < siblings.Count; i++)
            {
                SiblingState s = siblings[i];
                h = FoldInt32(h, s.Id);
                h = FoldInt32(h, s.IsAlive ? 1 : 0);
                h = FoldUInt64(h, s.ControllerPeerId);
                h = FoldUInt64(h, (ulong)BitConverter.DoubleToInt64Bits(s.WeightKg));
                h = FoldInt32(h, s.NextThresholdIndex);
                h = FoldInt32(h, s.Skills.Count);
                for (int j = 0; j < s.Skills.Count; j++)
                {
                    h = FoldString(h, s.Skills[j]);
                }
            }

            return h;
        }

        private static void RecordDayForPig(Dictionary<int, HashSet<int>> map, int pigId, int calendarDay)
        {
            if (!map.TryGetValue(pigId, out HashSet<int>? days))
            {
                days = new HashSet<int>();
                map.Add(pigId, days);
            }
            days.Add(calendarDay);
        }

        private static bool IsFeedingActive(RunFlowSnapshot snapshot) =>
            snapshot.State == RunFlowState.StageDay &&
            snapshot.Day >= 1 &&
            snapshot.Phase == DayPhase.Feeding;

        private static FarmFeedingResult Rejected(FarmFeedingRejection reason, int calendarDay) =>
            new FarmFeedingResult(reason, calendarDay, 0.0);

        private static void RequireEventId(string eventId, string paramName)
        {
            if (string.IsNullOrWhiteSpace(eventId))
            {
                throw new ArgumentException("Event id must be non-empty.", paramName);
            }
        }

        private static ulong FoldInt32(ulong hash, int value)
        {
            Span<byte> buf = stackalloc byte[4];
            BinaryPrimitives.WriteInt32LittleEndian(buf, value);
            return StableHash.Fnv1a64(buf, hash);
        }

        private static ulong FoldUInt64(ulong hash, ulong value)
        {
            Span<byte> buf = stackalloc byte[8];
            BinaryPrimitives.WriteUInt64LittleEndian(buf, value);
            return StableHash.Fnv1a64(buf, hash);
        }

        private static ulong FoldString(ulong hash, string text)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(text);
            hash = FoldInt32(hash, bytes.Length);
            return StableHash.Fnv1a64(bytes, hash);
        }
    }
}
