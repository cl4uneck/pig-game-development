#nullable enable

using System;
using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core
{
    /// <summary>Personal progress and location at the time of sibling choice (R19–R21).</summary>
    public sealed class SiblingCard
    {
        public int PigId { get; }
        public float WeightKg { get; }
        public IReadOnlyList<string> Skills { get; }

        /// <summary>Null when the host has no position for this pig.</summary>
        public Vector3? Position { get; }

        internal SiblingCard(SiblingState sibling, Vector3? position)
        {
            PigId = sibling.Id;
            WeightKg = sibling.WeightKg;
            Skills = new List<string>(sibling.Skills).AsReadOnly();
            Position = position;
        }
    }

    public static class SiblingCardProjection
    {
        /// <summary>Snapshots available NPCs in litter order without reserving them.</summary>
        public static IReadOnlyList<SiblingCard> Capture(
            LitterRelayState state, IReadOnlyDictionary<int, Vector3> pigPositions)
        {
            if (state == null) throw new ArgumentNullException(nameof(state));
            if (pigPositions == null) throw new ArgumentNullException(nameof(pigPositions));

            var cards = new List<SiblingCard>();
            foreach (SiblingState sibling in state.Siblings)
            {
                if (!sibling.IsAlive || sibling.ControllerPeerId != 0) continue;

                Vector3? position = pigPositions.TryGetValue(sibling.Id, out Vector3 value)
                    ? value
                    : (Vector3?)null;
                cards.Add(new SiblingCard(sibling, position));
            }

            return cards.AsReadOnly();
        }
    }
}
