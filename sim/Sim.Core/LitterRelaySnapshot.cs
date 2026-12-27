#nullable enable

using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// Host assignments for a resumable litter. Pass this instance to PlayerLifecycle
    /// and drive ticks through BeginTick. Only accepted next-tick changes can be saved.
    /// </summary>
    public sealed class LitterControllerAssignments : IControllerAssignments
    {
        private readonly SimWorldState _world;
        private readonly ControllerAssignments _inner;
        private readonly Dictionary<int, (ulong From, ulong To)> _pending = new Dictionary<int, (ulong, ulong)>();
        private int _generation;
        private long _scheduledTick;

        public LitterControllerAssignments(SimWorldState world)
        {
            _world = world ?? throw new ArgumentNullException(nameof(world));
            _inner = new ControllerAssignments(world);
            _generation = world.ApplyGeneration;
        }

        public void Bind(int pigId, IController controller) => _inner.Bind(pigId, controller);
        public IController GetController(int pigId) => _inner.GetController(pigId);
        public void CollectCommands(CommandQueue queue) => _inner.CollectCommands(queue);

        public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
        {
            if (tick <= _world.Tick || tick - _world.Tick != 1 || !_world.TryGetPig(pigId, out var pig))
                return false;
            if (!_inner.TryScheduleControllerChange(tick, pigId, controllerPeerId, controller)) return false;
            if (_generation != _world.ApplyGeneration || tick != _scheduledTick) _pending.Clear();
            _generation = _world.ApplyGeneration;
            _scheduledTick = tick;
            _pending.Add(pigId, (pig.ControllerPeerId, controllerPeerId));
            return true;
        }

        public long BeginTick()
        {
            long tick = _inner.BeginTick();
            _pending.Clear();
            _world.RemovePrivateState(LitterRelaySnapshot.ChangesKey);
            return tick;
        }

        internal void Validate(SimWorldState world, SimSnapshot snapshot, LitterRelayState relay)
        {
            if (world != _world) throw new ArgumentException("Assignments belong to a different world.");
            int count = 0;
            foreach (var pig in snapshot.Pigs)
            {
                var sibling = relay.GetSibling(pig.Id);
                if (sibling == null || pig.ControllerPeerId == sibling.ControllerPeerId) continue;
                if (_generation != world.ApplyGeneration || _scheduledTick != snapshot.Tick + 1 ||
                    !_pending.TryGetValue(pig.Id, out var change) ||
                    change != (pig.ControllerPeerId, sibling.ControllerPeerId))
                    throw new InvalidOperationException("Unconfirmed litter controller change.");
                count++;
            }
            if (_generation == world.ApplyGeneration && count != _pending.Count)
                throw new InvalidOperationException("Pending changes do not match the litter.");
        }

        // Prepare every runtime binding before Apply invalidates the old world and queue.
        internal Action Prepare(SimWorldState world, SimSnapshot snapshot, LitterRelayState relay,
            Func<int, ulong, IController> create)
        {
            if (world != _world) throw new ArgumentException("Assignments belong to a different world.");
            var bindings = new List<(int Id, IController Current, ulong Peer, IController? Next)>();
            foreach (var pig in snapshot.Pigs)
            {
                ulong peer = relay.GetSibling(pig.Id)?.ControllerPeerId ?? pig.ControllerPeerId;
                var current = create(pig.Id, pig.ControllerPeerId);
                var next = peer == pig.ControllerPeerId ? null : create(pig.Id, peer);
                if (current == null || (peer != pig.ControllerPeerId && next?.PlayerSlot != current.PlayerSlot))
                    throw new FormatException("Missing controller or incompatible player slot.");
                bindings.Add((pig.Id, current, peer, next));
            }
            return () =>
            {
                _pending.Clear();
                _generation = world.ApplyGeneration;
                foreach (var binding in bindings)
                {
                    Bind(binding.Id, binding.Current);
                    if (binding.Next != null &&
                        !TryScheduleControllerChange(snapshot.Tick + 1, binding.Id, binding.Peer, binding.Next))
                        throw new InvalidOperationException("Could not replay validated litter change.");
                }
            };
        }
    }

    /// <summary>
    /// Host-only snapshot section for <see cref="LitterRelayState"/> (R16, R18-R23, ADR-006).
    /// The canonical byte layout carries living and dead siblings, weights, skills, threshold
    /// indices, litter traits, growth/selection configuration, owner and choice bindings by peer
    /// ID (never controller instances) and the PCG32 state that continues the skill choice stream.
    /// Restore validates the whole section, including binding relationships and unique owners,
    /// before any live state is replaced.
    /// </summary>
    public sealed class LitterRelaySnapshot
    {
        public const string SectionKey = "litter.relay.v1";
        internal const string ChangesKey = "litter.controllers.v1";
        public const byte FormatVersion = 1;

        private const int ThresholdMinBytes = 4;
        private const int StringMinBytes = 4;
        private const int SiblingMinBytes = 25;
        private const int LastBindingMinBytes = 12;
        private const int PendingMinBytes = 16;
        private const int EliminatedMinBytes = 8;

        private readonly byte[] _bytes;

        private LitterRelaySnapshot(byte[] bytes) => _bytes = bytes;

        /// <summary>Canonical section bytes; equal states always produce equal bytes.</summary>
        public ReadOnlyMemory<byte> Bytes => _bytes;

        /// <summary>Encodes the live litter relay state in canonical order.</summary>
        public static LitterRelaySnapshot Capture(LitterRelayState state)
        {
            if (state == null) throw new ArgumentNullException(nameof(state));

            using var stream = new MemoryStream();
            using (var writer = new BinaryWriter(stream, SnapshotRules.Utf8, leaveOpen: true))
            {
                Write(writer, state);
            }
            return new LitterRelaySnapshot(stream.ToArray());
        }

        /// <summary>
        /// Stores the private litter section. Between choice and BeginTick supply the same
        /// assignments used by PlayerLifecycle. An unconfirmed mismatch leaves the world untouched.
        /// </summary>
        public void StoreIn(SimWorldState world, LitterControllerAssignments? assignments = null)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            var snapshot = world.Capture();
            var relay = Decode(_bytes);
            byte[] changes = ControllerChanges(snapshot, relay);
            if (changes.Length != 0 && assignments == null)
                throw new InvalidOperationException("Save with the lifecycle assignments or wait for BeginTick.");
            assignments?.Validate(world, snapshot, relay);
            world.SetPrivateState(SectionKey, _bytes);
            if (changes.Length == 0) world.RemovePrivateState(ChangesKey);
            else world.SetPrivateState(ChangesKey, changes);
        }

        // The private record must exactly describe the difference, in ascending pig ID
        // order. No other tick, owner, extra entry or missing transition is accepted.
        private static byte[] ControllerChanges(SimSnapshot snapshot, LitterRelayState relay)
        {
            foreach (var sibling in relay.Siblings)
                if (sibling.ControllerPeerId != 0 && snapshot.IndexOf(sibling.Id) < 0)
                    throw new FormatException("Owned sibling missing from world.");

            var owners = new HashSet<ulong>();
            using var stream = new MemoryStream();
            using var writer = new BinaryWriter(stream, SnapshotRules.Utf8, leaveOpen: true);
            foreach (var pig in snapshot.Pigs)
            {
                ulong before = pig.ControllerPeerId;
                var sibling = relay.GetSibling(pig.Id);
                if (before != 0 && (sibling == null || !owners.Add(before)))
                    throw new FormatException("Unknown or duplicate world owner.");
                if (sibling == null || sibling.ControllerPeerId == before) continue;
                if (snapshot.Tick == long.MaxValue || (before != 0 && sibling.ControllerPeerId != 0))
                    throw new FormatException("Invalid litter controller transition.");
                if (stream.Length == 0) writer.Write(snapshot.Tick + 1);
                writer.Write(pig.Id);
                writer.Write(before);
                writer.Write(sibling.ControllerPeerId);
            }
            return stream.ToArray();
        }

        /// <summary>
        /// Restores a working <see cref="LitterRelayState"/> from the snapshot's private section.
        /// Malformed, non-canonical or inconsistent sections throw <see cref="FormatException"/>
        /// without touching any live state.
        /// </summary>
        public static LitterRelayState Restore(SimSnapshot snapshot)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));

            LitterRelayState? relay = null;
            SimStateSection? sharedRng = null;
            SimStateSection? changes = null;
            foreach (SimStateSection section in snapshot.PrivateState)
            {
                if (section.Key == SectionKey) relay = Decode(section.Data.Span);
                if (section.Key == SimWorldState.RngSectionKey) sharedRng = section;
                if (section.Key == ChangesKey) changes = section;
            }
            if (relay == null) throw new FormatException("Missing litter relay snapshot section.");
            byte[] expected = ControllerChanges(snapshot, relay);
            if (changes.HasValue != (expected.Length != 0) ||
                (changes.HasValue && !changes.Value.Data.Span.SequenceEqual(expected)))
                throw new FormatException("Controller changes do not match the world and litter.");

            // LitterSpawn derives the relay stream from the world's run seed. Validate the
            // shared section on a scratch generator without advancing any live streams.
            if (sharedRng.HasValue)
                new RngStreams(relay.RunSeed).RestoreState(sharedRng.Value.Data.Span);
            return relay;
        }

        /// <summary>
        /// Restores a RunSave with its litter. RunSaveSnapshot treats private sections as opaque,
        /// so stage the world until the relay and any escape run have passed validation.
        /// With pending changes supply the target world's assignments and a factory for
        /// fresh controllers (pig ID, peer ID). The factory must not mutate the live world.
        /// </summary>
        public static SaveOperationResult<string> RestoreRunSave(
            SaveEnvelope envelope, SimWorldState world, LitterRelayState target,
            LitterControllerAssignments? assignments = null, Func<int, ulong, IController>? createController = null)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            if (target == null) throw new ArgumentNullException(nameof(target));

            var staged = new SimWorldState(rng: world.Rng == null ? null : new RngStreams(world.Rng.RunSeed));
            var result = RunSaveSnapshot.Restore(envelope, staged);
            if (!result.IsSuccess) return result;

            SimSnapshot snapshot = staged.Capture();
            LitterRelayState restored;
            Action? bind = null;
            try
            {
                restored = Restore(snapshot);
                foreach (var section in snapshot.PrivateState)
                {
                    if (section.Key == ChangesKey && assignments == null)
                        throw new FormatException("Pending changes require lifecycle assignments.");
                    if (section.Key != EscapeRunSnapshot.SectionKey) continue;
                    if (staged.Rng == null) throw new FormatException("Escape run requires shared RNG.");
                    var escape = EscapeRunSnapshot.RestoreRunSave(envelope, staged);
                    if (!escape.IsSuccess) return SaveOperationResult<string>.Failure(escape.ErrorCode, escape.ErrorMessage);
                }
                if (assignments != null)
                    bind = assignments.Prepare(world, snapshot, restored,
                        createController ?? throw new ArgumentNullException(nameof(createController)));
            }
            catch (FormatException error)
            {
                return SaveOperationResult<string>.Failure(SaveErrorCode.InvariantViolation, error.Message);
            }

            world.Apply(snapshot);
            bind?.Invoke();
            target.Adopt(restored);
            return result;
        }

        /// <summary>
        /// Restores into an existing live state. The section is fully decoded and validated first,
        /// so a corrupted section leaves <paramref name="target"/> unchanged.
        /// </summary>
        public static void RestoreInto(SimSnapshot snapshot, LitterRelayState target)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (target == null) throw new ArgumentNullException(nameof(target));

            LitterRelayState restored = Restore(snapshot);
            target.Adopt(restored);
        }

        private static void Write(BinaryWriter writer, LitterRelayState state)
        {
            writer.Write(FormatVersion);
            writer.Write(state.RunSeed);
            writer.Write(state.RngState);
            WriteCanonicalFloat(writer, state.OffscreenGrowthFactor);
            writer.Write(state.ChoiceTimeoutTicks);

            IReadOnlyList<float> thresholds = state.WeightThresholdsKg;
            writer.Write(thresholds.Count);
            for (int i = 0; i < thresholds.Count; i++)
            {
                WriteCanonicalFloat(writer, thresholds[i]);
            }

            WriteTexts(writer, state.BreedSkillPool);
            WriteTexts(writer, state.LitterTraits);

            IReadOnlyList<SiblingState> siblings = state.Siblings;
            writer.Write(siblings.Count);
            for (int i = 0; i < siblings.Count; i++)
            {
                SiblingState sibling = siblings[i];
                writer.Write(sibling.Id);
                writer.Write(sibling.IsAlive);
                writer.Write(sibling.ControllerPeerId);
                WriteCanonicalFloat(writer, sibling.WeightKg);
                writer.Write(sibling.NextThresholdIndex);
                WriteTexts(writer, sibling.Skills);
            }

            WriteLastPigBindings(writer, state.LastPigByPeer);
            WritePendingDeadlines(writer, state.PendingChoiceDeadlines);
            WriteEliminatedPeers(writer, state.EliminatedPeers);
        }

        private static void WriteTexts(BinaryWriter writer, IReadOnlyList<string> values)
        {
            writer.Write(values.Count);
            for (int i = 0; i < values.Count; i++)
            {
                WriteText(writer, values[i]);
            }
        }

        private static void WriteText(BinaryWriter writer, string value)
        {
            byte[] bytes = SnapshotRules.Utf8.GetBytes(value);
            writer.Write(bytes.Length);
            writer.Write(bytes);
        }

        private static void WriteLastPigBindings(BinaryWriter writer, IReadOnlyDictionary<ulong, int> bindings)
        {
            var peers = new List<ulong>(bindings.Keys);
            peers.Sort();
            writer.Write(peers.Count);
            for (int i = 0; i < peers.Count; i++)
            {
                writer.Write(peers[i]);
                writer.Write(bindings[peers[i]]);
            }
        }

        private static void WritePendingDeadlines(BinaryWriter writer, IReadOnlyDictionary<ulong, long> deadlines)
        {
            var peers = new List<ulong>(deadlines.Keys);
            peers.Sort();
            writer.Write(peers.Count);
            for (int i = 0; i < peers.Count; i++)
            {
                writer.Write(peers[i]);
                writer.Write(deadlines[peers[i]]);
            }
        }

        private static void WriteEliminatedPeers(BinaryWriter writer, IReadOnlyCollection<ulong> eliminated)
        {
            var peers = new List<ulong>(eliminated);
            peers.Sort();
            writer.Write(peers.Count);
            for (int i = 0; i < peers.Count; i++)
            {
                writer.Write(peers[i]);
            }
        }

        private static void WriteCanonicalFloat(BinaryWriter writer, float value) =>
            writer.Write(value == 0f ? 0f : value);

        private static LitterRelayState Decode(ReadOnlySpan<byte> data)
        {
            try
            {
                using var stream = new MemoryStream(data.ToArray(), writable: false);
                using var reader = new BinaryReader(stream, SnapshotRules.Utf8, leaveOpen: true);

                byte version = reader.ReadByte();
                if (version != FormatVersion)
                {
                    throw new FormatException($"Unsupported litter relay snapshot version {version}.");
                }

                ulong runSeed = reader.ReadUInt64();
                ulong rngState = reader.ReadUInt64();
                float offscreenFactor = reader.ReadSingle();
                if (!SnapshotRules.IsFinite(offscreenFactor) || offscreenFactor < 0f)
                {
                    throw new FormatException("Invalid offscreen growth factor in litter relay snapshot.");
                }
                if (offscreenFactor == 0f) offscreenFactor = 0f;
                long choiceTimeoutTicks = reader.ReadInt64();
                if (choiceTimeoutTicks <= 0)
                {
                    throw new FormatException("Invalid choice timeout in litter relay snapshot.");
                }

                int thresholdCount = ReadCount(reader, stream, ThresholdMinBytes);
                var thresholds = new float[thresholdCount];
                for (int i = 0; i < thresholdCount; i++)
                {
                    float threshold = reader.ReadSingle();
                    if (!SnapshotRules.IsFinite(threshold) || threshold <= 0f)
                    {
                        throw new FormatException("Invalid weight threshold in litter relay snapshot.");
                    }
                    if (i > 0 && threshold < thresholds[i - 1])
                    {
                        throw new FormatException("Weight thresholds must be in ascending order.");
                    }
                    thresholds[i] = threshold;
                }

                List<string> skillPool = ReadDistinctTexts(reader, stream, "breed skill pool");
                List<string> traits = ReadDistinctTexts(reader, stream, "litter traits");

                int siblingCount = ReadCount(reader, stream, SiblingMinBytes);
                var siblings = new List<SiblingState>(siblingCount);
                var siblingIds = new HashSet<int>();
                var controlledPigs = new Dictionary<ulong, int>();
                int previousId = 0;
                for (int i = 0; i < siblingCount; i++)
                {
                    int id = reader.ReadInt32();
                    if (id <= 0) throw new FormatException("Sibling ID must be positive.");
                    if (id <= previousId) throw new FormatException("Siblings must be in ascending ID order.");
                    if (!siblingIds.Add(id)) throw new FormatException($"Duplicate sibling ID {id}.");
                    previousId = id;

                    bool isAlive = reader.ReadBoolean();
                    ulong controllerPeerId = reader.ReadUInt64();
                    float weightKg = reader.ReadSingle();
                    if (!SnapshotRules.IsFinite(weightKg) || weightKg < 0f)
                    {
                        throw new FormatException("Invalid sibling weight in litter relay snapshot.");
                    }
                    if (weightKg == 0f) weightKg = 0f;

                    int nextThresholdIndex = reader.ReadInt32();
                    if (nextThresholdIndex < 0 || nextThresholdIndex > thresholds.Length)
                    {
                        throw new FormatException("Threshold index is out of range in litter relay snapshot.");
                    }

                    List<string> skills = ReadDistinctTexts(reader, stream, "sibling skills");
                    if (!isAlive)
                    {
                        if (controllerPeerId != 0)
                            throw new FormatException("Dead sibling cannot have an owner.");
                        if (weightKg != 0f)
                            throw new FormatException("Dead sibling weight must be zero.");
                        if (skills.Count != 0)
                            throw new FormatException("Dead sibling cannot keep skills.");
                    }
                    else if (controllerPeerId != 0)
                    {
                        if (!controlledPigs.TryAdd(controllerPeerId, id))
                            throw new FormatException($"Duplicate owner peer {controllerPeerId} in litter relay snapshot.");
                    }

                    siblings.Add(new SiblingState(id, isAlive, controllerPeerId, weightKg, nextThresholdIndex, skills));
                }

                int lastBindingCount = ReadCount(reader, stream, LastBindingMinBytes);
                var lastPigByPeer = new List<KeyValuePair<ulong, int>>(lastBindingCount);
                ulong previousPeer = 0;
                for (int i = 0; i < lastBindingCount; i++)
                {
                    ulong peerId = reader.ReadUInt64();
                    int pigId = reader.ReadInt32();
                    if (peerId == 0) throw new FormatException("Last-pig binding peer must be non-zero.");
                    if (i > 0 && peerId <= previousPeer)
                        throw new FormatException("Last-pig bindings must be unique and in ascending peer order.");
                    previousPeer = peerId;
                    if (!siblingIds.Contains(pigId))
                    {
                        throw new FormatException($"Last-pig binding refers to unknown sibling {pigId}.");
                    }
                    lastPigByPeer.Add(new KeyValuePair<ulong, int>(peerId, pigId));
                }

                int pendingCount = ReadCount(reader, stream, PendingMinBytes);
                var pendingDeadlines = new List<KeyValuePair<ulong, long>>(pendingCount);
                var pendingPeers = new HashSet<ulong>();
                previousPeer = 0;
                for (int i = 0; i < pendingCount; i++)
                {
                    ulong peerId = reader.ReadUInt64();
                    long deadline = reader.ReadInt64();
                    if (peerId == 0) throw new FormatException("Pending choice peer must be non-zero.");
                    if (deadline < choiceTimeoutTicks) throw new FormatException("Choice deadline precedes the earliest possible timeout.");
                    if (i > 0 && peerId <= previousPeer)
                        throw new FormatException("Pending choices must be unique and in ascending peer order.");
                    previousPeer = peerId;
                    pendingPeers.Add(peerId);
                    pendingDeadlines.Add(new KeyValuePair<ulong, long>(peerId, deadline));
                }

                int eliminatedCount = ReadCount(reader, stream, EliminatedMinBytes);
                var eliminatedPeers = new List<ulong>(eliminatedCount);
                var eliminatedSet = new HashSet<ulong>();
                previousPeer = 0;
                for (int i = 0; i < eliminatedCount; i++)
                {
                    ulong peerId = reader.ReadUInt64();
                    if (peerId == 0) throw new FormatException("Eliminated peer must be non-zero.");
                    if (!eliminatedSet.Add(peerId))
                        throw new FormatException("Eliminated peers must be unique.");
                    if (i > 0 && peerId <= previousPeer)
                        throw new FormatException("Eliminated peers must be in ascending order.");
                    previousPeer = peerId;
                    eliminatedPeers.Add(peerId);
                }

                ValidateRelationships(controlledPigs, lastPigByPeer, pendingPeers, eliminatedSet);

                var restored = new LitterRelayState(
                    runSeed, rngState, offscreenFactor, choiceTimeoutTicks,
                    thresholds, skillPool, traits,
                    siblings, lastPigByPeer, pendingDeadlines, eliminatedPeers);

                using var canonical = new MemoryStream();
                using (var writer = new BinaryWriter(canonical, SnapshotRules.Utf8, leaveOpen: true))
                {
                    Write(writer, restored);
                }
                if (!data.SequenceEqual(canonical.ToArray()))
                {
                    throw new FormatException("Litter relay snapshot is not canonical.");
                }
                return restored;
            }
            catch (Exception error) when (error is ArgumentException || error is IOException)
            {
                throw new FormatException("Invalid litter relay snapshot.", error);
            }
        }

        private static void ValidateRelationships(
            Dictionary<ulong, int> controlledPigs,
            List<KeyValuePair<ulong, int>> lastPigByPeer,
            HashSet<ulong> pendingPeers,
            HashSet<ulong> eliminatedPeers)
        {
            // Last-pig bindings are history, not reservations. A previous pig may become
            // free while its former owner is already choosing a sibling.
            var lastByPeer = new Dictionary<ulong, int>(lastPigByPeer.Count);
            for (int i = 0; i < lastPigByPeer.Count; i++)
            {
                KeyValuePair<ulong, int> binding = lastPigByPeer[i];
                if (eliminatedPeers.Contains(binding.Key))
                    throw new FormatException($"Eliminated peer {binding.Key} cannot keep a last-pig binding.");
                lastByPeer.Add(binding.Key, binding.Value);
            }

            foreach (ulong peer in pendingPeers)
            {
                if (eliminatedPeers.Contains(peer))
                    throw new FormatException($"Eliminated peer {peer} cannot await a sibling choice.");
                if (controlledPigs.ContainsKey(peer))
                    throw new FormatException($"Peer {peer} awaiting choice cannot own a pig.");
            }

            foreach (KeyValuePair<ulong, int> control in controlledPigs)
            {
                if (eliminatedPeers.Contains(control.Key))
                    throw new FormatException($"Eliminated peer {control.Key} cannot own a pig.");
                if (!lastByPeer.TryGetValue(control.Key, out int lastPigId) || lastPigId != control.Value)
                    throw new FormatException($"Owner peer {control.Key} does not match its last-pig binding.");
            }
        }

        private static int ReadCount(BinaryReader reader, Stream stream, int minItemBytes)
        {
            int count = reader.ReadInt32();
            long remaining = stream.Length - stream.Position;
            if (count < 0 || remaining < 0 || count > remaining / minItemBytes)
            {
                throw new FormatException("Invalid collection length in litter relay snapshot.");
            }
            return count;
        }

        private static List<string> ReadDistinctTexts(BinaryReader reader, Stream stream, string what)
        {
            int count = ReadCount(reader, stream, StringMinBytes);
            var values = new List<string>(count);
            var seen = new HashSet<string>(StringComparer.Ordinal);
            for (int i = 0; i < count; i++)
            {
                string value = ReadText(reader, stream);
                if (value.Length == 0) throw new FormatException($"{what} must not contain empty entries.");
                if (!seen.Add(value)) throw new FormatException($"{what} must be unique.");
                values.Add(value);
            }
            return values;
        }

        private static string ReadText(BinaryReader reader, Stream stream)
        {
            int length = reader.ReadInt32();
            long remaining = stream.Length - stream.Position;
            if (length < 0 || remaining < 0 || length > remaining)
            {
                throw new FormatException("Invalid string length in litter relay snapshot.");
            }
            byte[] bytes = reader.ReadBytes(length);
            if (bytes.Length != length)
            {
                throw new FormatException("Truncated string in litter relay snapshot.");
            }
            try
            {
                return SnapshotRules.Utf8.GetString(bytes);
            }
            catch (DecoderFallbackException error)
            {
                throw new FormatException("Invalid UTF-8 text in litter relay snapshot.", error);
            }
        }
    }
}
