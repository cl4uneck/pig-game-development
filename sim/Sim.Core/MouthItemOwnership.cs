#nullable enable

using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Text;

namespace Sim.Core
{
    /// <summary>Where an authoritative world item currently resides (R6).</summary>
    public enum MouthItemLocation
    {
        InWorld = 0,
        InMouth = 1,
    }

    /// <summary>Confirmed mouth ownership actions ordered through <see cref="CommandQueue"/>.</summary>
    public enum MouthItemCommandKind
    {
        Take = 1,
        Release = 2,
    }

    /// <summary>Host outcome status for a processed mouth ownership command.</summary>
    public enum MouthItemCommandStatus
    {
        Applied = 0,
        Rejected = 1,
    }

    /// <summary>Reason a mouth ownership command did not change state.</summary>
    public enum MouthItemRejectionReason
    {
        None = 0,
        UnknownPlayerSlot = 1,
        UnknownPig = 2,
        InvalidItemId = 3,
        UnknownItem = 4,
        NoContact = 5,
        MouthOccupied = 6,
        AlreadyHeldByPig = 7,
        ItemAlreadyCarried = 8,
        MouthEmpty = 9,
        NotItemOwner = 10,
        PlacementRejected = 11,
        UnsupportedCommandKind = 12,
        TargetPigMismatch = 13,
    }

    /// <summary>Read-only authoritative snapshot of one item tracked by <see cref="MouthItemOwnership"/>.</summary>
    public readonly struct MouthItemState : IEquatable<MouthItemState>
    {
        public string ItemId { get; }
        public MouthItemLocation Location { get; }
        public IntVector3Mm? WorldPosition { get; }
        public int? HolderPigId { get; }

        public MouthItemState(
            string itemId,
            MouthItemLocation location,
            IntVector3Mm? worldPosition,
            int? holderPigId)
        {
            ItemId = itemId;
            Location = location;
            WorldPosition = worldPosition;
            HolderPigId = holderPigId;
        }

        public bool Equals(MouthItemState other) =>
            string.Equals(ItemId, other.ItemId, StringComparison.Ordinal) &&
            Location == other.Location &&
            Nullable.Equals(WorldPosition, other.WorldPosition) &&
            HolderPigId == other.HolderPigId;

        public override bool Equals(object? obj) => obj is MouthItemState other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                ulong h = StableHash.Fnv1a64(ItemId ?? string.Empty);
                int hash = (int)(h ^ (h >> 32));
                hash = (hash * 397) ^ (int)Location;
                if (WorldPosition.HasValue)
                {
                    IntVector3Mm pos = WorldPosition.Value;
                    hash = (hash * 397) ^ pos.X;
                    hash = (hash * 397) ^ pos.Y;
                    hash = (hash * 397) ^ pos.Z;
                }
                return (hash * 397) ^ (HolderPigId ?? -1);
            }
        }

        public static bool operator ==(MouthItemState left, MouthItemState right) => left.Equals(right);
        public static bool operator !=(MouthItemState left, MouthItemState right) => !left.Equals(right);

        public override string ToString() => Location == MouthItemLocation.InMouth
            ? $"{ItemId}@Pig({HolderPigId})"
            : $"{ItemId}@World{WorldPosition}";
    }

    /// <summary>
    /// Host-confirmed mouth take/release command paired with its <see cref="SimCommand"/> key
    /// for canonical <see cref="CommandQueue"/> ordering and deterministic conflict resolution.
    /// </summary>
    public readonly struct MouthItemCommand
    {
        public SimCommand QueueCommand { get; }
        public int? TargetPigId { get; }
        public string? ItemId { get; }
        public bool HasConfirmedContact { get; }
        public IntVector3Mm ConfirmedWorldPosition { get; }
        public bool PlacementConfirmed { get; }

        private MouthItemCommand(
            SimCommand queueCommand,
            int? targetPigId,
            string? itemId,
            bool hasConfirmedContact,
            IntVector3Mm confirmedWorldPosition,
            bool placementConfirmed)
        {
            QueueCommand = queueCommand;
            TargetPigId = targetPigId;
            ItemId = itemId;
            HasConfirmedContact = hasConfirmedContact;
            ConfirmedWorldPosition = confirmedWorldPosition;
            PlacementConfirmed = placementConfirmed;
        }

        /// <summary>Creates a confirmed take request backed by a deterministic <see cref="SimCommand"/> payload.</summary>
        public static MouthItemCommand Take(
            long tick,
            int playerSlot,
            uint sequence,
            string? itemId,
            bool hasConfirmedContact,
            int? targetPigId = null)
        {
            (int arg0, int arg1) = HashPayload("take", itemId, hasConfirmedContact, default, targetPigId);
            var cmd = new SimCommand(tick, playerSlot, sequence, (int)MouthItemCommandKind.Take, arg0, arg1);
            return new MouthItemCommand(cmd, targetPigId, itemId, hasConfirmedContact, default, false);
        }

        /// <summary>Creates a confirmed release request backed by a deterministic <see cref="SimCommand"/> payload.</summary>
        public static MouthItemCommand Release(
            long tick,
            int playerSlot,
            uint sequence,
            IntVector3Mm confirmedWorldPosition,
            bool placementConfirmed = true,
            string? expectedItemId = null,
            int? targetPigId = null)
        {
            (int arg0, int arg1) = HashPayload("release", expectedItemId, placementConfirmed, confirmedWorldPosition, targetPigId);
            var cmd = new SimCommand(tick, playerSlot, sequence, (int)MouthItemCommandKind.Release, arg0, arg1);
            return new MouthItemCommand(cmd, targetPigId, expectedItemId, false, confirmedWorldPosition, placementConfirmed);
        }

        /// <summary>Wraps an existing <see cref="SimCommand"/> from an external <see cref="CommandQueue"/>.</summary>
        public static MouthItemCommand FromSimCommand(
            SimCommand queueCommand,
            string? itemId = null,
            bool hasConfirmedContact = false,
            IntVector3Mm confirmedWorldPosition = default,
            bool placementConfirmed = false,
            int? targetPigId = null) =>
            new MouthItemCommand(queueCommand, targetPigId, itemId, hasConfirmedContact, confirmedWorldPosition, placementConfirmed);

        private static (int Arg0, int Arg1) HashPayload(
            string tag,
            string? itemId,
            bool flag,
            IntVector3Mm pos,
            int? targetPigId)
        {
            ulong h = StableHash.FnvOffsetBasis;
            h = StableHash.Fnv1a64(Encoding.UTF8.GetBytes(tag), h);
            h = StableHash.Fnv1a64(Encoding.UTF8.GetBytes(itemId ?? string.Empty), h);

            Span<byte> buf = stackalloc byte[19];
            buf[0] = flag ? (byte)1 : (byte)0;
            buf[1] = itemId == null ? (byte)0 : (byte)1;
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(2, 4), pos.X);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(6, 4), pos.Y);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(10, 4), pos.Z);
            buf[14] = targetPigId.HasValue ? (byte)1 : (byte)0;
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(15, 4), targetPigId ?? 0);

            h = StableHash.Mix64(StableHash.Fnv1a64(buf, h));
            return (unchecked((int)(h >> 32)), unchecked((int)h));
        }
    }

    /// <summary>Result of applying one <see cref="MouthItemCommand"/> on the host.</summary>
    public readonly struct MouthItemCommandOutcome : IEquatable<MouthItemCommandOutcome>
    {
        public SimCommand QueueCommand { get; }
        public int? PigId { get; }
        public string? ItemId { get; }
        public MouthItemCommandStatus Status { get; }
        public MouthItemRejectionReason RejectionReason { get; }
        public IntVector3Mm? WorldPosition { get; }

        public bool Applied => Status == MouthItemCommandStatus.Applied;

        internal MouthItemCommandOutcome(
            SimCommand queueCommand,
            int? pigId,
            string? itemId,
            MouthItemCommandStatus status,
            MouthItemRejectionReason rejectionReason,
            IntVector3Mm? worldPosition)
        {
            QueueCommand = queueCommand;
            PigId = pigId;
            ItemId = itemId;
            Status = status;
            RejectionReason = rejectionReason;
            WorldPosition = worldPosition;
        }

        public bool Equals(MouthItemCommandOutcome other) =>
            QueueCommand.Equals(other.QueueCommand) &&
            PigId == other.PigId &&
            string.Equals(ItemId, other.ItemId, StringComparison.Ordinal) &&
            Status == other.Status &&
            RejectionReason == other.RejectionReason &&
            Nullable.Equals(WorldPosition, other.WorldPosition);

        public override bool Equals(object? obj) => obj is MouthItemCommandOutcome other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int hash = (int)QueueCommand.Tick ^ (int)(QueueCommand.Tick >> 32);
                hash = (hash * 31) + QueueCommand.PlayerSlot;
                hash = (hash * 31) + (int)QueueCommand.Sequence;
                hash = (hash * 31) + QueueCommand.Kind;
                hash = (hash * 31) + QueueCommand.Arg0;
                hash = (hash * 31) + QueueCommand.Arg1;
                hash = (hash * 397) ^ (PigId ?? -1);
                if (ItemId != null)
                {
                    ulong itemHash = StableHash.Fnv1a64(ItemId);
                    hash = (hash * 397) ^ (int)(itemHash ^ (itemHash >> 32));
                }
                hash = (hash * 397) ^ (int)Status;
                hash = (hash * 397) ^ (int)RejectionReason;
                if (WorldPosition.HasValue)
                {
                    IntVector3Mm pos = WorldPosition.Value;
                    hash = (hash * 397) ^ pos.X;
                    hash = (hash * 397) ^ pos.Y;
                    hash = (hash * 397) ^ pos.Z;
                }
                return hash;
            }
        }
    }

    /// <summary>
    /// Host-authoritative item ownership ledger connecting each pig's <see cref="MouthItemSlot"/>
    /// to shared world item state (R6, killtest-mechanics/snout.md §2, ADR-003).
    /// Every item exists either in the world at a position or in exactly one pig's mouth.
    /// Commands execute in canonical <see cref="CommandQueue"/> order.
    /// </summary>
    public sealed class MouthItemOwnership
    {
        private sealed class ItemRecord
        {
            public string ItemId { get; }
            public int Handle { get; }
            public MouthItemLocation Location;
            public IntVector3Mm? WorldPosition;
            public int? HolderPigId;

            public ItemRecord(string itemId, int handle, IntVector3Mm worldPosition)
            {
                ItemId = itemId;
                Handle = handle;
                Location = MouthItemLocation.InWorld;
                WorldPosition = worldPosition;
                HolderPigId = null;
            }

            public MouthItemState ToState() => new MouthItemState(ItemId, Location, WorldPosition, HolderPigId);
        }

        private readonly SortedDictionary<int, MouthItemSlot> _slots = new SortedDictionary<int, MouthItemSlot>();
        private readonly SortedDictionary<int, int> _playerSlotToPig = new SortedDictionary<int, int>();
        private readonly SortedDictionary<string, ItemRecord> _items =
            new SortedDictionary<string, ItemRecord>(StringComparer.Ordinal);
        private readonly Dictionary<int, string> _handleToItemId = new Dictionary<int, string>();
        private readonly CommandQueue _queue = new CommandQueue();
        private readonly Dictionary<(long Tick, int PlayerSlot, uint Sequence), MouthItemCommand> _pendingPayloads =
            new Dictionary<(long Tick, int PlayerSlot, uint Sequence), MouthItemCommand>();
        private readonly List<SimCommand> _drainedBuffer = new List<SimCommand>();
        private int _nextItemHandle = 1;
        private long _lastProcessedTick = -1;

        public int PigCount => _slots.Count;
        public int ItemCount => _items.Count;
        public int PendingCommandCount => _queue.Count;
        public long LastProcessedTick => _lastProcessedTick;

        /// <summary>Registers a pig with an empty <see cref="MouthItemSlot"/>.</summary>
        public void RegisterPig(int pigId)
        {
            if (_slots.ContainsKey(pigId))
                throw new ArgumentException($"Pig {pigId} is already registered.", nameof(pigId));

            _slots.Add(pigId, new MouthItemSlot());
        }

        public bool IsPigRegistered(int pigId) => _slots.ContainsKey(pigId);

        /// <summary>
        /// Binds <paramref name="playerSlot"/> to control <paramref name="pigId"/>.
        /// Any previous slot bound to the same pig is unbound so at most one slot steers it.
        /// </summary>
        public void BindPlayerSlot(int playerSlot, int pigId)
        {
            if (!_slots.ContainsKey(pigId))
                throw new KeyNotFoundException($"No registered pig {pigId}.");

            int? previousSlot = null;
            foreach (KeyValuePair<int, int> entry in _playerSlotToPig)
            {
                if (entry.Value == pigId && entry.Key != playerSlot)
                {
                    previousSlot = entry.Key;
                    break;
                }
            }

            if (previousSlot.HasValue)
                _playerSlotToPig.Remove(previousSlot.Value);

            _playerSlotToPig[playerSlot] = pigId;
        }

        public bool UnbindPlayerSlot(int playerSlot) => _playerSlotToPig.Remove(playerSlot);

        public bool TryGetBoundPig(int playerSlot, out int pigId) =>
            _playerSlotToPig.TryGetValue(playerSlot, out pigId);

        /// <summary>Registers a unique world item at <paramref name="worldPosition"/> and returns its numeric handle.</summary>
        public int RegisterItem(string itemId, IntVector3Mm worldPosition)
        {
            if (string.IsNullOrWhiteSpace(itemId))
                throw new ArgumentException("Item ID must not be null or whitespace.", nameof(itemId));
            if (_items.ContainsKey(itemId))
                throw new ArgumentException($"Duplicate item ID '{itemId}'.", nameof(itemId));

            int handle = _nextItemHandle++;
            _items.Add(itemId, new ItemRecord(itemId, handle, worldPosition));
            _handleToItemId.Add(handle, itemId);
            return handle;
        }

        public bool TryGetItemHandle(string? itemId, out int handle)
        {
            if (itemId != null && _items.TryGetValue(itemId, out ItemRecord? record))
            {
                handle = record.Handle;
                return true;
            }

            handle = 0;
            return false;
        }

        public bool TryGetItemId(int handle, out string? itemId) =>
            _handleToItemId.TryGetValue(handle, out itemId);

        public bool IsMouthEmpty(int pigId)
        {
            if (!_slots.TryGetValue(pigId, out MouthItemSlot? slot))
                throw new KeyNotFoundException($"No registered pig {pigId}.");

            return slot.IsEmpty;
        }

        public bool TryGetCarriedItem(int pigId, out string? itemId)
        {
            if (_slots.TryGetValue(pigId, out MouthItemSlot? slot) && !slot.IsEmpty)
            {
                itemId = slot.ItemId;
                return true;
            }

            itemId = null;
            return false;
        }

        public bool TryGetItemState(string? itemId, out MouthItemState state)
        {
            if (itemId != null && _items.TryGetValue(itemId, out ItemRecord? record))
            {
                state = record.ToState();
                return true;
            }

            state = default;
            return false;
        }

        /// <summary>Returns all registered items in deterministic ordinal ID order.</summary>
        public IReadOnlyList<MouthItemState> GetItemStates()
        {
            var result = new List<MouthItemState>(_items.Count);
            foreach (ItemRecord record in _items.Values)
                result.Add(record.ToState());

            return result;
        }

        /// <summary>
        /// Enqueues a confirmed command into the internal <see cref="CommandQueue"/>.
        /// Duplicates, losing conflicting payloads for the same (Tick, PlayerSlot, Sequence),
        /// and commands targeting drained ticks return false without mutating state.
        /// </summary>
        public bool TryEnqueue(in MouthItemCommand command)
        {
            SimCommand simCmd = command.QueueCommand;
            if (!_queue.TryEnqueue(simCmd))
                return false;

            _pendingPayloads[(simCmd.Tick, simCmd.PlayerSlot, simCmd.Sequence)] = command;
            return true;
        }

        /// <summary>
        /// Drains and applies all queued commands up to <paramref name="tick"/> in canonical
        /// <see cref="CommandQueue"/> order: (Tick, PlayerSlot, Sequence).
        /// </summary>
        public IReadOnlyList<MouthItemCommandOutcome> StepThrough(long tick)
        {
            if (tick < 0)
                throw new ArgumentOutOfRangeException(nameof(tick), tick, "Tick must not be negative.");

            _drainedBuffer.Clear();
            _queue.DrainThrough(tick, _drainedBuffer);
            if (tick > _lastProcessedTick)
                _lastProcessedTick = tick;

            var outcomes = new List<MouthItemCommandOutcome>(_drainedBuffer.Count);
            foreach (SimCommand simCmd in _drainedBuffer)
            {
                var key = (simCmd.Tick, simCmd.PlayerSlot, simCmd.Sequence);
                if (!_pendingPayloads.TryGetValue(key, out MouthItemCommand command))
                    throw new InvalidOperationException($"Missing pending payload for queued command {simCmd}.");

                _pendingPayloads.Remove(key);
                outcomes.Add(ApplyCore(in command));
            }

            return outcomes;
        }

        /// <summary>
        /// Applies commands already drained from an external <see cref="CommandQueue"/> in their drained order.
        /// </summary>
        public IReadOnlyList<MouthItemCommandOutcome> ApplyDrained(
            IReadOnlyList<SimCommand> drainedCommands,
            Func<SimCommand, MouthItemCommand> resolve)
        {
            if (drainedCommands == null) throw new ArgumentNullException(nameof(drainedCommands));
            if (resolve == null) throw new ArgumentNullException(nameof(resolve));

            var outcomes = new List<MouthItemCommandOutcome>(drainedCommands.Count);
            for (int i = 0; i < drainedCommands.Count; i++)
            {
                SimCommand simCmd = drainedCommands[i];
                if (i > 0 && CommandQueue.Order.Compare(drainedCommands[i - 1], simCmd) > 0)
                {
                    throw new ArgumentException(
                        "Commands must already be ordered by CommandQueue.Order.",
                        nameof(drainedCommands));
                }

                MouthItemCommand resolved = resolve(simCmd);
                if (!resolved.QueueCommand.Equals(simCmd))
                {
                    throw new ArgumentException(
                        $"Resolved MouthItemCommand must preserve QueueCommand {simCmd}.",
                        nameof(resolve));
                }

                outcomes.Add(ApplyCore(in resolved));
            }

            return outcomes;
        }

        /// <summary>Applies a single host-confirmed command immediately.</summary>
        public MouthItemCommandOutcome Apply(in MouthItemCommand command) => ApplyCore(in command);

        /// <summary>
        /// Verifies the global ownership invariants:
        /// every pig holds 0 or 1 registered item, and every registered item is either in the world
        /// or in the mouth of exactly one pig whose <see cref="MouthItemSlot"/> matches.
        /// </summary>
        public void VerifyInvariants()
        {
            var carriedItems = new HashSet<string>(StringComparer.Ordinal);
            foreach (KeyValuePair<int, MouthItemSlot> entry in _slots)
            {
                int pigId = entry.Key;
                MouthItemSlot slot = entry.Value;
                if (slot.IsEmpty) continue;

                string? itemId = slot.ItemId;
                if (string.IsNullOrWhiteSpace(itemId))
                    throw new InvalidOperationException($"Pig {pigId} slot holds a blank item ID.");
                if (!_items.TryGetValue(itemId, out ItemRecord? record))
                    throw new InvalidOperationException($"Pig {pigId} holds unregistered item '{itemId}'.");
                if (!carriedItems.Add(itemId))
                    throw new InvalidOperationException($"Item '{itemId}' is held by multiple pigs.");
                if (record.Location != MouthItemLocation.InMouth || record.HolderPigId != pigId || record.WorldPosition.HasValue)
                    throw new InvalidOperationException($"Item '{itemId}' ledger state disagrees with pig {pigId} slot.");
            }

            foreach (ItemRecord record in _items.Values)
            {
                if (record.Location == MouthItemLocation.InWorld)
                {
                    if (!record.WorldPosition.HasValue || record.HolderPigId.HasValue)
                        throw new InvalidOperationException($"World item '{record.ItemId}' has inconsistent location fields.");
                    if (carriedItems.Contains(record.ItemId))
                        throw new InvalidOperationException($"Item '{record.ItemId}' is both in world and carried.");
                }
                else if (record.Location == MouthItemLocation.InMouth)
                {
                    if (record.WorldPosition.HasValue || !record.HolderPigId.HasValue)
                        throw new InvalidOperationException($"Carried item '{record.ItemId}' has inconsistent location fields.");
                    if (!_slots.TryGetValue(record.HolderPigId.Value, out MouthItemSlot? slot) ||
                        !string.Equals(slot.ItemId, record.ItemId, StringComparison.Ordinal))
                    {
                        throw new InvalidOperationException(
                            $"Item '{record.ItemId}' claims holder pig {record.HolderPigId.Value} whose slot does not match.");
                    }
                }
                else
                {
                    throw new InvalidOperationException($"Unknown item location {record.Location} for '{record.ItemId}'.");
                }
            }
        }

        private MouthItemCommandOutcome ApplyCore(in MouthItemCommand command)
        {
            SimCommand queueCmd = command.QueueCommand;
            if (!TryResolvePigId(command, out int pigId, out MouthItemRejectionReason resolveError))
            {
                return Rejected(queueCmd, command.TargetPigId, command.ItemId, resolveError);
            }

            return queueCmd.Kind switch
            {
                (int)MouthItemCommandKind.Take => ApplyTake(queueCmd, pigId, command.ItemId, command.HasConfirmedContact),
                (int)MouthItemCommandKind.Release => ApplyRelease(
                    queueCmd,
                    pigId,
                    command.ConfirmedWorldPosition,
                    command.PlacementConfirmed,
                    command.ItemId),
                _ => Rejected(queueCmd, pigId, command.ItemId, MouthItemRejectionReason.UnsupportedCommandKind),
            };
        }

        /// <summary>
        /// Resolves the pig a command acts on. The issuing <see cref="SimCommand.PlayerSlot"/> must be
        /// bound first; an explicit <see cref="MouthItemCommand.TargetPigId"/> may only restate that bound pig,
        /// so a slot can never take or release through another pig's mouth.
        /// </summary>
        private bool TryResolvePigId(
            in MouthItemCommand command,
            out int pigId,
            out MouthItemRejectionReason rejectionReason)
        {
            if (!_playerSlotToPig.TryGetValue(command.QueueCommand.PlayerSlot, out pigId))
            {
                rejectionReason = MouthItemRejectionReason.UnknownPlayerSlot;
                return false;
            }

            if (command.TargetPigId.HasValue)
            {
                int targetPigId = command.TargetPigId.Value;
                if (!_slots.ContainsKey(targetPigId))
                {
                    rejectionReason = MouthItemRejectionReason.UnknownPig;
                    return false;
                }

                if (targetPigId != pigId)
                {
                    rejectionReason = MouthItemRejectionReason.TargetPigMismatch;
                    return false;
                }
            }

            if (!_slots.ContainsKey(pigId))
            {
                rejectionReason = MouthItemRejectionReason.UnknownPig;
                return false;
            }

            rejectionReason = MouthItemRejectionReason.None;
            return true;
        }

        private MouthItemCommandOutcome ApplyTake(
            SimCommand queueCmd,
            int pigId,
            string? itemId,
            bool hasConfirmedContact)
        {
            if (!_slots.TryGetValue(pigId, out MouthItemSlot? slot))
                return Rejected(queueCmd, pigId, itemId, MouthItemRejectionReason.UnknownPig);
            if (string.IsNullOrWhiteSpace(itemId))
                return Rejected(queueCmd, pigId, itemId, MouthItemRejectionReason.InvalidItemId);
            if (!_items.TryGetValue(itemId, out ItemRecord? item))
                return Rejected(queueCmd, pigId, itemId, MouthItemRejectionReason.UnknownItem);

            if (!slot.IsEmpty)
            {
                MouthItemRejectionReason reason = string.Equals(slot.ItemId, item.ItemId, StringComparison.Ordinal)
                    ? MouthItemRejectionReason.AlreadyHeldByPig
                    : MouthItemRejectionReason.MouthOccupied;
                return Rejected(queueCmd, pigId, item.ItemId, reason);
            }

            if (item.Location == MouthItemLocation.InMouth)
                return Rejected(queueCmd, pigId, item.ItemId, MouthItemRejectionReason.ItemAlreadyCarried);

            if (!hasConfirmedContact)
                return Rejected(queueCmd, pigId, item.ItemId, MouthItemRejectionReason.NoContact);

            if (!slot.TryTake(item.ItemId))
                throw new InvalidOperationException($"MouthItemSlot for pig {pigId} refused valid take of '{item.ItemId}'.");

            item.Location = MouthItemLocation.InMouth;
            item.WorldPosition = null;
            item.HolderPigId = pigId;

            return Applied(queueCmd, pigId, item.ItemId, worldPosition: null);
        }

        private MouthItemCommandOutcome ApplyRelease(
            SimCommand queueCmd,
            int pigId,
            IntVector3Mm confirmedWorldPosition,
            bool placementConfirmed,
            string? expectedItemId)
        {
            if (!_slots.TryGetValue(pigId, out MouthItemSlot? slot))
                return Rejected(queueCmd, pigId, expectedItemId, MouthItemRejectionReason.UnknownPig);

            if (expectedItemId != null)
            {
                if (string.IsNullOrWhiteSpace(expectedItemId))
                    return Rejected(queueCmd, pigId, expectedItemId, MouthItemRejectionReason.InvalidItemId);
                if (!_items.ContainsKey(expectedItemId))
                    return Rejected(queueCmd, pigId, expectedItemId, MouthItemRejectionReason.UnknownItem);
            }

            if (slot.IsEmpty)
                return Rejected(queueCmd, pigId, expectedItemId, MouthItemRejectionReason.MouthEmpty);

            string carriedItemId = slot.ItemId!;
            if (expectedItemId != null && !string.Equals(carriedItemId, expectedItemId, StringComparison.Ordinal))
                return Rejected(queueCmd, pigId, expectedItemId, MouthItemRejectionReason.NotItemOwner);

            if (!placementConfirmed)
                return Rejected(queueCmd, pigId, carriedItemId, MouthItemRejectionReason.PlacementRejected);

            if (!slot.TryRelease(out string? releasedItemId) ||
                releasedItemId == null ||
                !_items.TryGetValue(releasedItemId, out ItemRecord? item))
            {
                throw new InvalidOperationException($"Failed to release item '{carriedItemId}' from pig {pigId}.");
            }

            item.Location = MouthItemLocation.InWorld;
            item.WorldPosition = confirmedWorldPosition;
            item.HolderPigId = null;

            return Applied(queueCmd, pigId, releasedItemId, confirmedWorldPosition);
        }

        private static MouthItemCommandOutcome Applied(
            SimCommand queueCmd,
            int pigId,
            string itemId,
            IntVector3Mm? worldPosition) =>
            new MouthItemCommandOutcome(
                queueCmd,
                pigId,
                itemId,
                MouthItemCommandStatus.Applied,
                MouthItemRejectionReason.None,
                worldPosition);

        private static MouthItemCommandOutcome Rejected(
            SimCommand queueCmd,
            int? pigId,
            string? itemId,
            MouthItemRejectionReason reason) =>
            new MouthItemCommandOutcome(
                queueCmd,
                pigId,
                itemId,
                MouthItemCommandStatus.Rejected,
                reason,
                worldPosition: null);
    }
}
