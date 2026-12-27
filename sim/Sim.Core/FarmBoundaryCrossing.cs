using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// One instance per oriented exit per run. In the XZ plane the farm is to the left of the segment
    /// from start to end. The two posts are excluded. Share the run's commit across exits.
    /// </summary>
    public sealed class FarmBoundaryCrossing
    {
        private readonly EscapeAttemptCommit _commit;
        private readonly Vector3 _start;
        private readonly Vector3 _end;
        private readonly SimWorldState _world;
        private readonly IControllerAssignments _assignments;
        private readonly Dictionary<int, (long Tick, ulong Peer, int Generation)> _insideContact =
            new Dictionary<int, (long, ulong, int)>();

        /// <summary>Bind to the host world and its controller assignments for this run.</summary>
        public FarmBoundaryCrossing(EscapeAttemptCommit commit, Vector3 start, Vector3 end,
            SimWorldState world, IControllerAssignments assignments)
        {
            _commit = commit ?? throw new ArgumentNullException(nameof(commit));
            _world = world ?? throw new ArgumentNullException(nameof(world));
            _assignments = assignments ?? throw new ArgumentNullException(nameof(assignments));
            Validate(start, nameof(start));
            Validate(end, nameof(end));
            if (start.X == end.X && start.Z == end.Z)
                throw new ArgumentException("Exit posts must be distinct in XZ.", nameof(end));
            _start = start;
            _end = end;
        }

        /// <summary>
        /// Supply consecutive confirmed host positions during the movement tick after controller
        /// changes have been applied. A restored world requires a new approach from inside.
        /// Returns null for no crossing. Commit reports duplicates and RunFlow rejections.
        /// </summary>
        public EscapeAttemptCommitResult? Observe(RunFlowSnapshot snapshot, SiblingState pig,
            long tick, Vector3 before, Vector3 after)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (pig == null) throw new ArgumentNullException(nameof(pig));
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick));
            Validate(before, nameof(before));
            Validate(after, nameof(after));
            if (!HasAppliedControl(pig, tick)) return null;

            double from = Side(_start, _end, before);
            double to = Side(_start, _end, after);
            // Only contact within the opening carries an inside approach across ticks.
            // A touch from outside (or a spawn on the line) cannot arm another exit.
            bool fromInside = from > 0 || (from == 0 &&
                _insideContact.TryGetValue(pig.Id, out var contact) && contact.Tick == tick - 1 &&
                contact.Peer == pig.ControllerPeerId && contact.Generation == _world.ApplyGeneration);
            if (!fromInside) return null;
            if (to == 0)
            {
                if (!BetweenPosts(after)) return null;
                _insideContact[pig.Id] = (tick, pig.ControllerPeerId, _world.ApplyGeneration);
                return null;
            }

            // For an outward sweep the start post must lie strictly to the right of
            // the motion and the end post to its left. No division or endpoint sampling.
            if (to > 0 || Side(before, after, _start) >= 0 || Side(before, after, _end) <= 0)
                return null;

            // One confirmed motion per pig per tick, independent of delivery or exit order.
            Span<byte> id = stackalloc byte[12];
            BinaryPrimitives.WriteInt64LittleEndian(id, tick);
            BinaryPrimitives.WriteInt32LittleEndian(id.Slice(8), pig.Id);
            return _commit.Commit(snapshot, unchecked((long)StableHash.Fnv1a64(id)));
        }

        private bool HasAppliedControl(SiblingState pig, long tick)
        {
            // The litter reserves a sibling before the host can schedule (and apply) a handoff.
            if (tick != _world.Tick || !pig.IsAlive || pig.ControllerPeerId == 0 ||
                !_world.TryGetPig(pig.Id, out var current) || current.ControllerPeerId != pig.ControllerPeerId)
                return false;

            try
            {
                var kind = _assignments.GetController(pig.Id).Kind;
                return kind == ControllerKind.Local || kind == ControllerKind.Remote || kind == ControllerKind.Bot;
            }
            catch (KeyNotFoundException)
            {
                // Bindings are dropped on restore, even if the saved peer is still present.
                return false;
            }
        }

        // On the exit line the vectors to the posts point in opposite directions
        // only in the open segment. A post or the fence beyond it breaks contact.
        private bool BetweenPosts(Vector3 point) =>
            ((double)_start.X - point.X) * ((double)_end.X - point.X) +
            ((double)_start.Z - point.Z) * ((double)_end.Z - point.Z) < 0;

        private static double Side(Vector3 a, Vector3 b, Vector3 p) =>
            ((double)b.X - a.X) * ((double)p.Z - a.Z) -
            ((double)b.Z - a.Z) * ((double)p.X - a.X);

        private static void Validate(Vector3 point, string name)
        {
            if (!float.IsFinite(point.X) || !float.IsFinite(point.Z))
                throw new ArgumentException("Expected a finite XZ position.", name);
        }
    }
}
