#nullable enable

using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Authoritative state of an interactive door, gate or latch.</summary>
    public enum DoorState
    {
        Closed = 0,
        Open = 1,
    }

    /// <summary>Explicit intent sent by a player; actions are never implicit toggles.</summary>
    public enum DoorAction
    {
        Open = 0,
        Close = 1,
    }

    /// <summary>Policy for commands arriving after the current simulation tick queue has closed.</summary>
    public enum LateCommandPolicy
    {
        DeferToNextTick = 0,
        Reject = 1,
    }

    /// <summary>Outcome status returned by the host for a door interaction command.</summary>
    public enum DoorCommandStatus
    {
        Applied = 0,
        NoChange = 1,
        Rejected = 2,
    }

    /// <summary>Reason why a door interaction command produced no state change or was rejected.</summary>
    public enum DoorRejectionReason
    {
        None = 0,
        EpochMismatch = 1,
        ControllerLost = 2,
        UnknownObject = 3,
        OutsideStalenessWindow = 4,
        FutureTickOutOfWindow = 5,
        QueueClosed = 6,
        ConflictingCommandKey = 7,
        DedupeHistoryUnavailable = 8,
        VersionMismatch = 9,
        BlockedByCountermeasure = 10,
        GameplayConditionFailed = 11,
        AlreadyInTargetState = 12,
    }

    /// <summary>Unique identity of a door command: (Epoch, PlayerId, CommandSeq).</summary>
    public readonly struct DoorCommandKey : IEquatable<DoorCommandKey>, IComparable<DoorCommandKey>
    {
        public ulong Epoch { get; }
        public int PlayerId { get; }
        public ulong CommandSeq { get; }

        public DoorCommandKey(ulong epoch, int playerId, ulong commandSeq)
        {
            Epoch = epoch;
            PlayerId = playerId;
            CommandSeq = commandSeq;
        }

        public bool Equals(DoorCommandKey other) =>
            Epoch == other.Epoch && PlayerId == other.PlayerId && CommandSeq == other.CommandSeq;

        public override bool Equals(object? obj) => obj is DoorCommandKey other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int h = (int)Epoch ^ (int)(Epoch >> 32);
                h = h * 31 + PlayerId;
                h = h * 31 + (int)CommandSeq;
                return h * 31 + (int)(CommandSeq >> 32);
            }
        }

        public int CompareTo(DoorCommandKey other)
        {
            int c = Epoch.CompareTo(other.Epoch);
            if (c != 0) return c;
            c = PlayerId.CompareTo(other.PlayerId);
            return c != 0 ? c : CommandSeq.CompareTo(other.CommandSeq);
        }

        public static bool operator ==(DoorCommandKey left, DoorCommandKey right) => left.Equals(right);
        public static bool operator !=(DoorCommandKey left, DoorCommandKey right) => !left.Equals(right);
    }

    /// <summary>Client command intent targeting a door, gate or latch at an expected version.</summary>
    public readonly struct DoorInteractionCommand : IEquatable<DoorInteractionCommand>
    {
        public ulong Epoch { get; }
        public int ObjectId { get; }
        public int PlayerId { get; }
        public ulong CommandSeq { get; }
        public long ClaimedTick { get; }
        public DoorAction Action { get; }
        public ulong ExpectedVersion { get; }

        public DoorCommandKey Key => new DoorCommandKey(Epoch, PlayerId, CommandSeq);

        public DoorInteractionCommand(
            ulong epoch,
            int objectId,
            int playerId,
            ulong commandSeq,
            long claimedTick,
            DoorAction action,
            ulong expectedVersion)
        {
            Epoch = epoch;
            ObjectId = objectId;
            PlayerId = playerId;
            CommandSeq = commandSeq;
            ClaimedTick = claimedTick;
            Action = action;
            ExpectedVersion = expectedVersion;
        }

        public bool HasSameContent(in DoorInteractionCommand other) =>
            ObjectId == other.ObjectId &&
            Action == other.Action &&
            ExpectedVersion == other.ExpectedVersion;

        public bool Equals(DoorInteractionCommand other) =>
            Key.Equals(other.Key) &&
            ClaimedTick == other.ClaimedTick &&
            HasSameContent(other);

        public override bool Equals(object? obj) => obj is DoorInteractionCommand other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int h = (int)Epoch ^ (int)(Epoch >> 32);
                h = h * 31 + PlayerId;
                h = h * 31 + (int)CommandSeq ^ (int)(CommandSeq >> 32);
                h = h * 31 + ObjectId;
                h = h * 31 + (int)Action;
                h = h * 31 + (int)ExpectedVersion ^ (int)(ExpectedVersion >> 32);
                return h * 31 + (int)ClaimedTick ^ (int)(ClaimedTick >> 32);
            }
        }
    }

    /// <summary>Current authoritative or replicated state of a single door object.</summary>
    public readonly struct DoorObjectState : IEquatable<DoorObjectState>
    {
        public int ObjectId { get; }
        public DoorState State { get; }
        public ulong Version { get; }
        public bool IsBlockedByCountermeasure { get; }

        public DoorObjectState(int objectId, DoorState state, ulong version, bool isBlockedByCountermeasure = false)
        {
            ObjectId = objectId;
            State = state;
            Version = version;
            IsBlockedByCountermeasure = isBlockedByCountermeasure;
        }

        public bool Equals(DoorObjectState other) =>
            ObjectId == other.ObjectId &&
            State == other.State &&
            Version == other.Version &&
            IsBlockedByCountermeasure == other.IsBlockedByCountermeasure;

        public override bool Equals(object? obj) => obj is DoorObjectState other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int h = ObjectId;
                h = h * 31 + (int)State;
                h = h * 31 + (int)Version ^ (int)(Version >> 32);
                return h * 31 + (IsBlockedByCountermeasure ? 1 : 0);
            }
        }
    }

    /// <summary>Result returned to the command author for a processed or immediately rejected command.</summary>
    public readonly struct DoorCommandOutcome
    {
        public DoorCommandKey Key { get; }
        public int ObjectId { get; }
        public DoorAction Action { get; }
        public DoorCommandStatus Status { get; }
        public DoorRejectionReason Reason { get; }
        public ulong Version { get; }
        public DoorState State { get; }
        public long? AcceptTick { get; }
        public bool IsDuplicate { get; }
        public string? Detail { get; }

        public DoorCommandOutcome(
            DoorCommandKey key,
            int objectId,
            DoorAction action,
            DoorCommandStatus status,
            DoorRejectionReason reason,
            ulong version,
            DoorState state,
            long? acceptTick,
            bool isDuplicate = false,
            string? detail = null)
        {
            Key = key;
            ObjectId = objectId;
            Action = action;
            Status = status;
            Reason = reason;
            Version = version;
            State = state;
            AcceptTick = acceptTick;
            IsDuplicate = isDuplicate;
            Detail = detail;
        }

        internal DoorCommandOutcome AsDuplicate() =>
            new DoorCommandOutcome(Key, ObjectId, Action, Status, Reason, Version, State, AcceptTick, isDuplicate: true, Detail);
    }

    /// <summary>Immediate host response when receiving a command packet.</summary>
    public readonly struct DoorCommandReceipt
    {
        public bool AcceptedIntoQueue { get; }
        public long? AcceptTick { get; }
        public DoorCommandOutcome? ImmediateOutcome { get; }

        public DoorCommandReceipt(bool acceptedIntoQueue, long? acceptTick, DoorCommandOutcome? immediateOutcome)
        {
            AcceptedIntoQueue = acceptedIntoQueue;
            AcceptTick = acceptTick;
            ImmediateOutcome = immediateOutcome;
        }
    }

    /// <summary>Reliable state-change event emitted when a door transitions to a new version.</summary>
    public readonly struct DoorChangeEvent : IEquatable<DoorChangeEvent>
    {
        public ulong Epoch { get; }
        public int ObjectId { get; }
        public ulong Version { get; }
        public long Tick { get; }
        public int PlayerId { get; }
        public ulong CommandSeq { get; }
        public DoorState State { get; }

        public DoorChangeEvent(
            ulong epoch,
            int objectId,
            ulong version,
            long tick,
            int playerId,
            ulong commandSeq,
            DoorState state)
        {
            Epoch = epoch;
            ObjectId = objectId;
            Version = version;
            Tick = tick;
            PlayerId = playerId;
            CommandSeq = commandSeq;
            State = state;
        }

        public bool Equals(DoorChangeEvent other) =>
            Epoch == other.Epoch &&
            ObjectId == other.ObjectId &&
            Version == other.Version &&
            Tick == other.Tick &&
            PlayerId == other.PlayerId &&
            CommandSeq == other.CommandSeq &&
            State == other.State;

        public override bool Equals(object? obj) => obj is DoorChangeEvent other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int h = (int)Epoch ^ (int)(Epoch >> 32);
                h = h * 31 + ObjectId;
                h = h * 31 + (int)Version ^ (int)(Version >> 32);
                h = h * 31 + (int)Tick ^ (int)(Tick >> 32);
                h = h * 31 + PlayerId;
                h = h * 31 + (int)CommandSeq ^ (int)(CommandSeq >> 32);
                return h * 31 + (int)State;
            }
        }
    }

    /// <summary>Snapshot entry for one included door object after a simulation tick.</summary>
    public readonly struct DoorObjectSnapshot : IEquatable<DoorObjectSnapshot>
    {
        public int ObjectId { get; }
        public DoorState State { get; }
        public ulong Version { get; }

        public DoorObjectSnapshot(int objectId, DoorState state, ulong version)
        {
            ObjectId = objectId;
            State = state;
            Version = version;
        }

        public bool Equals(DoorObjectSnapshot other) =>
            ObjectId == other.ObjectId && State == other.State && Version == other.Version;

        public override bool Equals(object? obj) => obj is DoorObjectSnapshot other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int h = ObjectId;
                h = h * 31 + (int)State;
                return h * 31 + (int)Version ^ (int)(Version >> 32);
            }
        }
    }

    /// <summary>Full or partial authoritative snapshot of doors tagged with epoch, tick and versions.</summary>
    public readonly struct DoorWorldSnapshot
    {
        public ulong Epoch { get; }
        public long Tick { get; }
        public IReadOnlyList<DoorObjectSnapshot> Objects { get; }

        public DoorWorldSnapshot(ulong epoch, long tick, IReadOnlyList<DoorObjectSnapshot> objects)
        {
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick), tick, "Tick must not be negative.");
            Epoch = epoch;
            Tick = tick;
            Objects = objects ?? throw new ArgumentNullException(nameof(objects));
        }
    }

    /// <summary>Audit entry recording every command evaluation, version, tick, and decision reason.</summary>
    public readonly struct DoorDecisionRecord
    {
        public ulong Epoch { get; }
        public int ObjectId { get; }
        public int PlayerId { get; }
        public ulong SenderPeerId { get; }
        public ulong CommandSeq { get; }
        public DoorAction Action { get; }
        public ulong ExpectedVersion { get; }
        public long ClaimedTick { get; }
        public long? AcceptTick { get; }
        public DoorState? InitialState { get; }
        public ulong? InitialVersion { get; }
        public DoorCommandStatus Status { get; }
        public DoorRejectionReason Reason { get; }
        public DoorState? ResultingState { get; }
        public ulong? ResultingVersion { get; }
        public bool IsDuplicate { get; }
        public string? Detail { get; }

        public DoorDecisionRecord(
            ulong epoch,
            int objectId,
            int playerId,
            ulong senderPeerId,
            ulong commandSeq,
            DoorAction action,
            ulong expectedVersion,
            long claimedTick,
            long? acceptTick,
            DoorState? initialState,
            ulong? initialVersion,
            DoorCommandStatus status,
            DoorRejectionReason reason,
            DoorState? resultingState,
            ulong? resultingVersion,
            bool isDuplicate,
            string? detail)
        {
            Epoch = epoch;
            ObjectId = objectId;
            PlayerId = playerId;
            SenderPeerId = senderPeerId;
            CommandSeq = commandSeq;
            Action = action;
            ExpectedVersion = expectedVersion;
            ClaimedTick = claimedTick;
            AcceptTick = acceptTick;
            InitialState = initialState;
            InitialVersion = initialVersion;
            Status = status;
            Reason = reason;
            ResultingState = resultingState;
            ResultingVersion = resultingVersion;
            IsDuplicate = isDuplicate;
            Detail = detail;
        }
    }

    /// <summary>Context passed to gameplay eligibility rules when applying a door command.</summary>
    public readonly struct DoorEligibilityContext
    {
        public ulong Epoch { get; }
        public long Tick { get; }
        public int ObjectId { get; }
        public int PlayerId { get; }
        public ulong SenderPeerId { get; }
        public DoorAction Action { get; }
        public DoorState CurrentState { get; }
        public ulong CurrentVersion { get; }

        public DoorEligibilityContext(
            ulong epoch,
            long tick,
            int objectId,
            int playerId,
            ulong senderPeerId,
            DoorAction action,
            DoorState currentState,
            ulong currentVersion)
        {
            Epoch = epoch;
            Tick = tick;
            ObjectId = objectId;
            PlayerId = playerId;
            SenderPeerId = senderPeerId;
            Action = action;
            CurrentState = currentState;
            CurrentVersion = currentVersion;
        }
    }

    /// <summary>Result of a gameplay eligibility check (distance, reachability, breed permissions, etc.).</summary>
    public readonly struct DoorEligibilityResult
    {
        public bool Allowed { get; }
        public string? Detail { get; }

        private DoorEligibilityResult(bool allowed, string? detail)
        {
            Allowed = allowed;
            Detail = detail;
        }

        public static DoorEligibilityResult Allow() => new DoorEligibilityResult(true, null);
        public static DoorEligibilityResult Deny(string? detail = null) => new DoorEligibilityResult(false, detail);
    }

    /// <summary>Configuration for <see cref="DoorInteractionHost"/>.</summary>
    public sealed class DoorHostConfig
    {
        public ulong Epoch { get; }
        public long InitialTick { get; }
        public long? MaxPastTicks { get; }
        public long? MaxFutureTicks { get; }
        public LateCommandPolicy LatePolicy { get; }
        public int? MaxDedupePerPlayer { get; }
        public Func<DoorEligibilityContext, DoorEligibilityResult>? GameplayEligibilityCheck { get; }

        public DoorHostConfig(
            ulong epoch = 1UL,
            long initialTick = 0L,
            long? maxPastTicks = null,
            long? maxFutureTicks = null,
            LateCommandPolicy latePolicy = LateCommandPolicy.DeferToNextTick,
            int? maxDedupePerPlayer = null,
            Func<DoorEligibilityContext, DoorEligibilityResult>? gameplayEligibilityCheck = null)
        {
            if (initialTick < 0)
                throw new ArgumentOutOfRangeException(nameof(initialTick), initialTick, "Initial tick must not be negative.");
            if (maxPastTicks.HasValue && maxPastTicks.Value < 0)
                throw new ArgumentOutOfRangeException(nameof(maxPastTicks), maxPastTicks.Value, "MaxPastTicks must not be negative.");
            if (maxFutureTicks.HasValue && maxFutureTicks.Value < 0)
                throw new ArgumentOutOfRangeException(nameof(maxFutureTicks), maxFutureTicks.Value, "MaxFutureTicks must not be negative.");
            if (maxDedupePerPlayer.HasValue && maxDedupePerPlayer.Value <= 0)
                throw new ArgumentOutOfRangeException(nameof(maxDedupePerPlayer), maxDedupePerPlayer.Value, "MaxDedupePerPlayer must be positive.");

            Epoch = epoch;
            InitialTick = initialTick;
            MaxPastTicks = maxPastTicks;
            MaxFutureTicks = maxFutureTicks;
            LatePolicy = latePolicy;
            MaxDedupePerPlayer = maxDedupePerPlayer;
            GameplayEligibilityCheck = gameplayEligibilityCheck;
        }
    }

    /// <summary>Outcomes and reliable events produced by processing a single host simulation tick.</summary>
    public sealed class DoorHostTickResult
    {
        public long Tick { get; }
        public IReadOnlyList<DoorCommandOutcome> Outcomes { get; }
        public IReadOnlyList<DoorChangeEvent> EmittedEvents { get; }

        public DoorHostTickResult(
            long tick,
            IReadOnlyList<DoorCommandOutcome> outcomes,
            IReadOnlyList<DoorChangeEvent> emittedEvents)
        {
            Tick = tick;
            Outcomes = outcomes;
            EmittedEvents = emittedEvents;
        }
    }

    /// <summary>
    /// Host-authoritative interaction order model for doors, gates and latches
    /// (architecture/m4-interaction-order-contract.md).
    /// </summary>
    public sealed class DoorInteractionHost
    {
        private sealed class HostDoorEntry
        {
            public readonly int ObjectId;
            public DoorState State;
            public ulong Version;
            public bool IsBlockedByCountermeasure;

            public HostDoorEntry(int objectId, DoorState state, ulong version, bool isBlockedByCountermeasure)
            {
                ObjectId = objectId;
                State = state;
                Version = version;
                IsBlockedByCountermeasure = isBlockedByCountermeasure;
            }

            public DoorObjectState ToState() => new DoorObjectState(ObjectId, State, Version, IsBlockedByCountermeasure);
        }

        private sealed class PlayerBinding
        {
            public ulong ControllerPeerId;
            public ulong Generation;
        }

        private sealed class PendingCommand
        {
            public readonly DoorInteractionCommand Command;
            public readonly ulong SenderPeerId;
            public readonly long AcceptTick;
            public readonly ulong ControllerGeneration;

            public PendingCommand(
                DoorInteractionCommand command,
                ulong senderPeerId,
                long acceptTick,
                ulong controllerGeneration)
            {
                Command = command;
                SenderPeerId = senderPeerId;
                AcceptTick = acceptTick;
                ControllerGeneration = controllerGeneration;
            }
        }

        private sealed class PendingOrderComparer : IComparer<PendingCommand>
        {
            public int Compare(PendingCommand? x, PendingCommand? y)
            {
                if (ReferenceEquals(x, y)) return 0;
                if (x is null) return -1;
                if (y is null) return 1;

                int c = x.AcceptTick.CompareTo(y.AcceptTick);
                if (c != 0) return c;
                c = x.Command.ObjectId.CompareTo(y.Command.ObjectId);
                if (c != 0) return c;
                c = x.Command.PlayerId.CompareTo(y.Command.PlayerId);
                return c != 0 ? c : x.Command.CommandSeq.CompareTo(y.Command.CommandSeq);
            }
        }

        private sealed class RecordedEntry
        {
            public readonly DoorInteractionCommand Command;
            public readonly DoorCommandOutcome Outcome;

            public RecordedEntry(DoorInteractionCommand command, DoorCommandOutcome outcome)
            {
                Command = command;
                Outcome = outcome;
            }
        }

        private readonly DoorHostConfig _config;
        private readonly SortedDictionary<int, HostDoorEntry> _doors = new SortedDictionary<int, HostDoorEntry>();
        private readonly Dictionary<int, PlayerBinding> _players = new Dictionary<int, PlayerBinding>();
        private readonly SortedSet<PendingCommand> _pending = new SortedSet<PendingCommand>(new PendingOrderComparer());
        private readonly Dictionary<DoorCommandKey, PendingCommand> _pendingByKey = new Dictionary<DoorCommandKey, PendingCommand>();
        private readonly Dictionary<DoorCommandKey, RecordedEntry> _recorded = new Dictionary<DoorCommandKey, RecordedEntry>();
        private readonly Dictionary<int, Queue<DoorCommandKey>> _playerDedupeOrder = new Dictionary<int, Queue<DoorCommandKey>>();
        private readonly Dictionary<int, ulong> _evictedMaxSeqByPlayer = new Dictionary<int, ulong>();
        private readonly List<DoorDecisionRecord> _decisionLog = new List<DoorDecisionRecord>();
        private readonly List<DoorChangeEvent> _emittedEvents = new List<DoorChangeEvent>();

        public ulong Epoch => _config.Epoch;
        public long CurrentTick { get; private set; }
        public long LastProcessedTick { get; private set; } = -1;
        public bool IsCurrentTickQueueOpen { get; private set; } = true;
        public IReadOnlyList<DoorDecisionRecord> DecisionLog => _decisionLog;
        public IReadOnlyList<DoorChangeEvent> EmittedEvents => _emittedEvents;

        public DoorInteractionHost(DoorHostConfig? config = null)
        {
            _config = config ?? new DoorHostConfig();
            CurrentTick = _config.InitialTick;
        }

        public void RegisterDoor(
            int objectId,
            DoorState initialState = DoorState.Closed,
            ulong initialVersion = 0UL,
            bool isBlockedByCountermeasure = false)
        {
            if (_doors.ContainsKey(objectId))
                throw new ArgumentException($"Door {objectId} is already registered.", nameof(objectId));

            _doors.Add(objectId, new HostDoorEntry(objectId, initialState, initialVersion, isBlockedByCountermeasure));
        }

        public bool SetDoorCountermeasureBlocked(int objectId, bool isBlocked)
        {
            if (!_doors.TryGetValue(objectId, out var door)) return false;
            door.IsBlockedByCountermeasure = isBlocked;
            return true;
        }

        public bool TryGetDoorState(int objectId, out DoorObjectState state)
        {
            if (_doors.TryGetValue(objectId, out var door))
            {
                state = door.ToState();
                return true;
            }
            state = default;
            return false;
        }

        public void SetPlayerController(int playerId, ulong controllerPeerId)
        {
            if (!_players.TryGetValue(playerId, out var binding))
            {
                binding = new PlayerBinding
                {
                    ControllerPeerId = controllerPeerId,
                    Generation = 1UL,
                };
                _players.Add(playerId, binding);
                return;
            }

            if (binding.ControllerPeerId != controllerPeerId)
            {
                binding.ControllerPeerId = controllerPeerId;
                binding.Generation++;
            }
        }

        public ulong GetPlayerController(int playerId) =>
            _players.TryGetValue(playerId, out var binding) ? binding.ControllerPeerId : 0UL;

        public bool TryGetRecordedOutcome(DoorCommandKey key, out DoorCommandOutcome outcome)
        {
            if (_recorded.TryGetValue(key, out var entry))
            {
                outcome = entry.Outcome;
                return true;
            }
            outcome = default;
            return false;
        }

        public DoorWorldSnapshot CaptureSnapshot(params int[] objectIds)
        {
            long snapshotTick = LastProcessedTick >= 0 ? LastProcessedTick : CurrentTick;
            var objects = new List<DoorObjectSnapshot>();

            if (objectIds == null || objectIds.Length == 0)
            {
                foreach (var door in _doors.Values)
                {
                    objects.Add(new DoorObjectSnapshot(door.ObjectId, door.State, door.Version));
                }
            }
            else
            {
                var seen = new HashSet<int>();
                for (int i = 0; i < objectIds.Length; i++)
                {
                    int id = objectIds[i];
                    if (seen.Add(id) && _doors.TryGetValue(id, out var door))
                    {
                        objects.Add(new DoorObjectSnapshot(door.ObjectId, door.State, door.Version));
                    }
                }
            }

            return new DoorWorldSnapshot(Epoch, snapshotTick, objects);
        }

        public void CloseCurrentTickQueue()
        {
            IsCurrentTickQueueOpen = false;
        }

        public DoorCommandReceipt ReceiveCommand(in DoorInteractionCommand command, ulong senderPeerId)
        {
            DoorCommandKey key = command.Key;
            _doors.TryGetValue(command.ObjectId, out var door);
            DoorState? initialState = door != null ? door.State : (DoorState?)null;
            ulong? initialVersion = door != null ? door.Version : (ulong?)null;
            ulong currentVersion = door != null ? door.Version : 0UL;
            DoorState currentState = door != null ? door.State : DoorState.Closed;

            // 1. Epoch check.
            if (command.Epoch != Epoch)
            {
                var outcome = new DoorCommandOutcome(
                    key, command.ObjectId, command.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.EpochMismatch,
                    currentVersion, currentState, acceptTick: null);
                RecordDecision(command, senderPeerId, null, initialState, initialVersion, outcome, initialState, initialVersion);
                return new DoorCommandReceipt(false, null, outcome);
            }

            // 2. Active controller binding check (never trust client-claimed playerId without matching peer).
            if (!_players.TryGetValue(command.PlayerId, out var binding) ||
                binding.ControllerPeerId == 0UL ||
                binding.ControllerPeerId != senderPeerId)
            {
                var outcome = new DoorCommandOutcome(
                    key, command.ObjectId, command.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.ControllerLost,
                    currentVersion, currentState, acceptTick: null);
                RecordDecision(command, senderPeerId, null, initialState, initialVersion, outcome, initialState, initialVersion);
                return new DoorCommandReceipt(false, null, outcome);
            }

            // 3. Deduplication / conflict check against already-processed commands.
            if (_recorded.TryGetValue(key, out var recorded))
            {
                if (recorded.Command.HasSameContent(command))
                {
                    var dupOutcome = recorded.Outcome.AsDuplicate();
                    RecordDecision(command, senderPeerId, dupOutcome.AcceptTick, initialState, initialVersion, dupOutcome, initialState, initialVersion);
                    return new DoorCommandReceipt(false, dupOutcome.AcceptTick, dupOutcome);
                }

                var conflictOutcome = new DoorCommandOutcome(
                    key, command.ObjectId, command.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.ConflictingCommandKey,
                    currentVersion, currentState, acceptTick: null);
                RecordDecision(command, senderPeerId, null, initialState, initialVersion, conflictOutcome, initialState, initialVersion);
                return new DoorCommandReceipt(false, null, conflictOutcome);
            }

            // 4. Safe refusal if dedupe history for this sequence was evicted.
            if (_evictedMaxSeqByPlayer.TryGetValue(command.PlayerId, out ulong evictedMax) &&
                command.CommandSeq <= evictedMax)
            {
                var outcome = new DoorCommandOutcome(
                    key, command.ObjectId, command.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.DedupeHistoryUnavailable,
                    currentVersion, currentState, acceptTick: null);
                RecordDecision(command, senderPeerId, null, initialState, initialVersion, outcome, initialState, initialVersion);
                return new DoorCommandReceipt(false, null, outcome);
            }

            // 5. Deduplication / conflict check against currently queued commands.
            if (_pendingByKey.TryGetValue(key, out var existingPending))
            {
                if (existingPending.Command.HasSameContent(command))
                {
                    return new DoorCommandReceipt(true, existingPending.AcceptTick, null);
                }

                var conflictOutcome = new DoorCommandOutcome(
                    key, command.ObjectId, command.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.ConflictingCommandKey,
                    currentVersion, currentState, acceptTick: null);
                RecordDecision(command, senderPeerId, null, initialState, initialVersion, conflictOutcome, initialState, initialVersion);
                return new DoorCommandReceipt(false, null, conflictOutcome);
            }

            // 6. Staleness and future tick window check.
            if (command.ClaimedTick < 0 ||
                (_config.MaxPastTicks.HasValue && CurrentTick - command.ClaimedTick > _config.MaxPastTicks.Value))
            {
                var outcome = new DoorCommandOutcome(
                    key, command.ObjectId, command.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.OutsideStalenessWindow,
                    currentVersion, currentState, acceptTick: null);
                RecordDecision(command, senderPeerId, null, initialState, initialVersion, outcome, initialState, initialVersion);
                return new DoorCommandReceipt(false, null, outcome);
            }

            if (_config.MaxFutureTicks.HasValue &&
                command.ClaimedTick - CurrentTick > _config.MaxFutureTicks.Value)
            {
                var outcome = new DoorCommandOutcome(
                    key, command.ObjectId, command.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.FutureTickOutOfWindow,
                    currentVersion, currentState, acceptTick: null);
                RecordDecision(command, senderPeerId, null, initialState, initialVersion, outcome, initialState, initialVersion);
                return new DoorCommandReceipt(false, null, outcome);
            }

            // 7. Assign simulation accept tick according to queue state and late-command policy.
            long acceptTick;
            if (IsCurrentTickQueueOpen)
            {
                acceptTick = CurrentTick;
            }
            else if (_config.LatePolicy == LateCommandPolicy.Reject)
            {
                var outcome = new DoorCommandOutcome(
                    key, command.ObjectId, command.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.QueueClosed,
                    currentVersion, currentState, acceptTick: null);
                RecordDecision(command, senderPeerId, null, initialState, initialVersion, outcome, initialState, initialVersion);
                return new DoorCommandReceipt(false, null, outcome);
            }
            else
            {
                if (CurrentTick == long.MaxValue)
                    throw new InvalidOperationException("Simulation tick counter exhausted.");
                acceptTick = CurrentTick + 1;
            }

            var pending = new PendingCommand(command, senderPeerId, acceptTick, binding.Generation);
            _pending.Add(pending);
            _pendingByKey.Add(key, pending);
            return new DoorCommandReceipt(true, acceptTick, null);
        }

        public DoorHostTickResult ProcessCurrentTick()
        {
            IsCurrentTickQueueOpen = false;
            long tick = CurrentTick;
            var due = new List<PendingCommand>();

            while (_pending.Count > 0)
            {
                PendingCommand? first = _pending.Min;
                if (first == null || first.AcceptTick > tick) break;
                _pending.Remove(first);
                _pendingByKey.Remove(first.Command.Key);
                due.Add(first);
            }

            var outcomes = new List<DoorCommandOutcome>(due.Count);
            var tickEvents = new List<DoorChangeEvent>();

            for (int i = 0; i < due.Count; i++)
            {
                PendingCommand item = due[i];
                DoorCommandOutcome outcome = EvaluateCommandAtTick(item, tick, tickEvents);
                outcomes.Add(outcome);
                StoreOutcome(item.Command, outcome);
            }

            LastProcessedTick = tick;
            if (CurrentTick < long.MaxValue)
                CurrentTick++;
            IsCurrentTickQueueOpen = true;

            return new DoorHostTickResult(tick, outcomes, tickEvents);
        }

        public void AdvanceToTick(long targetTick)
        {
            if (targetTick < CurrentTick)
                throw new ArgumentOutOfRangeException(nameof(targetTick), targetTick, "Cannot move host tick backwards.");

            while (CurrentTick < targetTick)
            {
                ProcessCurrentTick();
            }
        }

        private DoorCommandOutcome EvaluateCommandAtTick(
            PendingCommand item,
            long tick,
            List<DoorChangeEvent> tickEvents)
        {
            DoorInteractionCommand cmd = item.Command;
            DoorCommandKey key = cmd.Key;

            _doors.TryGetValue(cmd.ObjectId, out var door);
            DoorState? initialState = door != null ? door.State : (DoorState?)null;
            ulong? initialVersion = door != null ? door.Version : (ulong?)null;
            ulong currentVersion = door != null ? door.Version : 0UL;
            DoorState currentState = door != null ? door.State : DoorState.Closed;

            // Re-verify controller binding and generation at the moment of application.
            if (!_players.TryGetValue(cmd.PlayerId, out var binding) ||
                binding.ControllerPeerId == 0UL ||
                binding.ControllerPeerId != item.SenderPeerId ||
                binding.Generation != item.ControllerGeneration)
            {
                var outcome = new DoorCommandOutcome(
                    key, cmd.ObjectId, cmd.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.ControllerLost,
                    currentVersion, currentState, tick);
                RecordDecision(cmd, item.SenderPeerId, tick, initialState, initialVersion, outcome, initialState, initialVersion);
                return outcome;
            }

            if (door == null)
            {
                var outcome = new DoorCommandOutcome(
                    key, cmd.ObjectId, cmd.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.UnknownObject,
                    0UL, DoorState.Closed, tick);
                RecordDecision(cmd, item.SenderPeerId, tick, null, null, outcome, null, null);
                return outcome;
            }

            if (cmd.ExpectedVersion != door.Version)
            {
                var outcome = new DoorCommandOutcome(
                    key, cmd.ObjectId, cmd.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.VersionMismatch,
                    door.Version, door.State, tick);
                RecordDecision(cmd, item.SenderPeerId, tick, initialState, initialVersion, outcome, door.State, door.Version);
                return outcome;
            }

            if (door.IsBlockedByCountermeasure)
            {
                var outcome = new DoorCommandOutcome(
                    key, cmd.ObjectId, cmd.Action,
                    DoorCommandStatus.Rejected, DoorRejectionReason.BlockedByCountermeasure,
                    door.Version, door.State, tick);
                RecordDecision(cmd, item.SenderPeerId, tick, initialState, initialVersion, outcome, door.State, door.Version);
                return outcome;
            }

            if (_config.GameplayEligibilityCheck != null)
            {
                var context = new DoorEligibilityContext(
                    Epoch, tick, cmd.ObjectId, cmd.PlayerId, item.SenderPeerId,
                    cmd.Action, door.State, door.Version);
                DoorEligibilityResult eligibility = _config.GameplayEligibilityCheck(context);
                if (!eligibility.Allowed)
                {
                    var outcome = new DoorCommandOutcome(
                        key, cmd.ObjectId, cmd.Action,
                        DoorCommandStatus.Rejected, DoorRejectionReason.GameplayConditionFailed,
                        door.Version, door.State, tick, isDuplicate: false, detail: eligibility.Detail);
                    RecordDecision(cmd, item.SenderPeerId, tick, initialState, initialVersion, outcome, door.State, door.Version);
                    return outcome;
                }
            }

            DoorState targetState = cmd.Action == DoorAction.Open ? DoorState.Open : DoorState.Closed;
            if (door.State == targetState)
            {
                var outcome = new DoorCommandOutcome(
                    key, cmd.ObjectId, cmd.Action,
                    DoorCommandStatus.NoChange, DoorRejectionReason.AlreadyInTargetState,
                    door.Version, door.State, tick);
                RecordDecision(cmd, item.SenderPeerId, tick, initialState, initialVersion, outcome, door.State, door.Version);
                return outcome;
            }

            door.State = targetState;
            door.Version++;

            var changeEvent = new DoorChangeEvent(
                Epoch, cmd.ObjectId, door.Version, tick, cmd.PlayerId, cmd.CommandSeq, door.State);
            _emittedEvents.Add(changeEvent);
            tickEvents.Add(changeEvent);

            var appliedOutcome = new DoorCommandOutcome(
                key, cmd.ObjectId, cmd.Action,
                DoorCommandStatus.Applied, DoorRejectionReason.None,
                door.Version, door.State, tick);
            RecordDecision(cmd, item.SenderPeerId, tick, initialState, initialVersion, appliedOutcome, door.State, door.Version);
            return appliedOutcome;
        }

        private void StoreOutcome(in DoorInteractionCommand command, in DoorCommandOutcome outcome)
        {
            DoorCommandKey key = command.Key;
            _recorded[key] = new RecordedEntry(command, outcome);

            if (!_config.MaxDedupePerPlayer.HasValue) return;

            if (!_playerDedupeOrder.TryGetValue(command.PlayerId, out var queue))
            {
                queue = new Queue<DoorCommandKey>();
                _playerDedupeOrder.Add(command.PlayerId, queue);
            }
            queue.Enqueue(key);

            int cap = _config.MaxDedupePerPlayer.Value;
            while (queue.Count > cap)
            {
                DoorCommandKey oldest = queue.Dequeue();
                _recorded.Remove(oldest);
                if (!_evictedMaxSeqByPlayer.TryGetValue(oldest.PlayerId, out ulong prevMax) ||
                    oldest.CommandSeq > prevMax)
                {
                    _evictedMaxSeqByPlayer[oldest.PlayerId] = oldest.CommandSeq;
                }
            }
        }

        private void RecordDecision(
            in DoorInteractionCommand command,
            ulong senderPeerId,
            long? acceptTick,
            DoorState? initialState,
            ulong? initialVersion,
            in DoorCommandOutcome outcome,
            DoorState? resultingState,
            ulong? resultingVersion)
        {
            _decisionLog.Add(new DoorDecisionRecord(
                command.Epoch,
                command.ObjectId,
                command.PlayerId,
                senderPeerId,
                command.CommandSeq,
                command.Action,
                command.ExpectedVersion,
                command.ClaimedTick,
                acceptTick,
                initialState,
                initialVersion,
                outcome.Status,
                outcome.Reason,
                resultingState,
                resultingVersion,
                outcome.IsDuplicate,
                outcome.Detail));
        }
    }

    /// <summary>Status of applying a single incoming <see cref="DoorChangeEvent"/> on a client replica.</summary>
    public enum ClientEventApplyStatus
    {
        Applied = 0,
        Buffered = 1,
        IgnoredDuplicateOrStale = 2,
        IgnoredWrongEpoch = 3,
        IgnoredConflictingBufferedVersion = 4,
        RejectedBufferFull = 5,
    }

    /// <summary>Result of processing a single reliable door change event on the client.</summary>
    public readonly struct ClientEventApplyResult
    {
        public ClientEventApplyStatus Status { get; }
        public int ObjectId { get; }
        public ulong EventVersion { get; }
        public IReadOnlyList<DoorChangeEvent> AppliedEvents { get; }
        public bool NeedsRecovery { get; }
        public ulong? CurrentVersion { get; }
        public DoorState? CurrentState { get; }
        public int BufferedCount { get; }

        public ClientEventApplyResult(
            ClientEventApplyStatus status,
            int objectId,
            ulong eventVersion,
            IReadOnlyList<DoorChangeEvent> appliedEvents,
            bool needsRecovery,
            ulong? currentVersion,
            DoorState? currentState,
            int bufferedCount)
        {
            Status = status;
            ObjectId = objectId;
            EventVersion = eventVersion;
            AppliedEvents = appliedEvents;
            NeedsRecovery = needsRecovery;
            CurrentVersion = currentVersion;
            CurrentState = currentState;
            BufferedCount = bufferedCount;
        }
    }

    /// <summary>Reconciliation outcome for a single door contained in a world snapshot.</summary>
    public readonly struct ClientObjectSnapshotResult
    {
        public int ObjectId { get; }
        public bool InstalledBase { get; }
        public bool IgnoredOlderOrEqual { get; }
        public ulong? PreviousVersion { get; }
        public ulong NewVersion { get; }
        public DoorState NewState { get; }
        public bool HadUnreplayedGap { get; }
        public ulong? SkippedFromVersion { get; }
        public ulong? SkippedToVersion { get; }
        public IReadOnlyList<DoorChangeEvent> AppliedBufferedEvents { get; }

        public ClientObjectSnapshotResult(
            int objectId,
            bool installedBase,
            bool ignoredOlderOrEqual,
            ulong? previousVersion,
            ulong newVersion,
            DoorState newState,
            bool hadUnreplayedGap,
            ulong? skippedFromVersion,
            ulong? skippedToVersion,
            IReadOnlyList<DoorChangeEvent> appliedBufferedEvents)
        {
            ObjectId = objectId;
            InstalledBase = installedBase;
            IgnoredOlderOrEqual = ignoredOlderOrEqual;
            PreviousVersion = previousVersion;
            NewVersion = newVersion;
            NewState = newState;
            HadUnreplayedGap = hadUnreplayedGap;
            SkippedFromVersion = skippedFromVersion;
            SkippedToVersion = skippedToVersion;
            AppliedBufferedEvents = appliedBufferedEvents;
        }
    }

    /// <summary>Result of applying a <see cref="DoorWorldSnapshot"/> on the client replica.</summary>
    public readonly struct ClientSnapshotApplyResult
    {
        public bool Accepted { get; }
        public bool IgnoredWrongEpoch { get; }
        public long SnapshotTick { get; }
        public IReadOnlyList<ClientObjectSnapshotResult> ObjectResults { get; }

        public ClientSnapshotApplyResult(
            bool accepted,
            bool ignoredWrongEpoch,
            long snapshotTick,
            IReadOnlyList<ClientObjectSnapshotResult> objectResults)
        {
            Accepted = accepted;
            IgnoredWrongEpoch = ignoredWrongEpoch;
            SnapshotTick = snapshotTick;
            ObjectResults = objectResults;
        }
    }

    /// <summary>
    /// Client-side door event &amp; snapshot reconciler:
    /// applies reliable events strictly in ascending version order without rollback,
    /// holds future events across gaps, and closes gaps via authoritative snapshots.
    /// Command receipts/acks do not replace this state stream.
    /// </summary>
    public sealed class DoorClientReplica
    {
        private sealed class ClientDoorEntry
        {
            public bool HasBase;
            public DoorState State;
            public ulong Version;
            public readonly SortedDictionary<ulong, DoorChangeEvent> Buffered = new SortedDictionary<ulong, DoorChangeEvent>();
        }

        private readonly SortedDictionary<int, ClientDoorEntry> _doors = new SortedDictionary<int, ClientDoorEntry>();
        private readonly List<DoorChangeEvent> _appliedEventHistory = new List<DoorChangeEvent>();

        public ulong Epoch { get; private set; }
        public long LastSnapshotTick { get; private set; } = -1;
        public int MaxBufferedEventsPerObject { get; }
        public IReadOnlyList<DoorChangeEvent> AppliedEventHistory => _appliedEventHistory;

        public DoorClientReplica(ulong epoch = 1UL, int maxBufferedEventsPerObject = 256)
        {
            if (maxBufferedEventsPerObject <= 0)
                throw new ArgumentOutOfRangeException(nameof(maxBufferedEventsPerObject), maxBufferedEventsPerObject, "Buffer cap must be positive.");
            Epoch = epoch;
            MaxBufferedEventsPerObject = maxBufferedEventsPerObject;
        }

        public void ResetForEpoch(ulong newEpoch)
        {
            Epoch = newEpoch;
            LastSnapshotTick = -1;
            _doors.Clear();
            _appliedEventHistory.Clear();
        }

        public void SeedObjectState(int objectId, DoorState state, ulong version, long tick = 0L)
        {
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick), tick, "Tick must not be negative.");
            ClientDoorEntry entry = GetOrCreate(objectId);
            entry.HasBase = true;
            entry.State = state;
            entry.Version = version;
            DropBufferedThrough(entry.Buffered, version);
            if (tick > LastSnapshotTick) LastSnapshotTick = tick;
        }

        public bool TryGetDoorState(int objectId, out DoorObjectState state)
        {
            if (_doors.TryGetValue(objectId, out var entry) && entry.HasBase)
            {
                state = new DoorObjectState(objectId, entry.State, entry.Version);
                return true;
            }
            state = default;
            return false;
        }

        public bool NeedsRecovery(int objectId)
        {
            if (!_doors.TryGetValue(objectId, out var entry)) return false;
            return !entry.HasBase || entry.Buffered.Count > 0;
        }

        public int GetBufferedEventCount(int objectId) =>
            _doors.TryGetValue(objectId, out var entry) ? entry.Buffered.Count : 0;

        public IReadOnlyList<int> GetTrackedObjectIds()
        {
            var ids = new List<int>(_doors.Count);
            foreach (var kv in _doors)
            {
                if (kv.Value.HasBase) ids.Add(kv.Key);
            }
            return ids;
        }

        public ClientEventApplyResult ApplyEvent(in DoorChangeEvent changeEvent)
        {
            if (changeEvent.Epoch != Epoch)
            {
                bool hasCurrent = TryGetDoorState(changeEvent.ObjectId, out var cur);
                return new ClientEventApplyResult(
                    ClientEventApplyStatus.IgnoredWrongEpoch,
                    changeEvent.ObjectId,
                    changeEvent.Version,
                    Array.Empty<DoorChangeEvent>(),
                    NeedsRecovery(changeEvent.ObjectId),
                    hasCurrent ? cur.Version : (ulong?)null,
                    hasCurrent ? cur.State : (DoorState?)null,
                    GetBufferedEventCount(changeEvent.ObjectId));
            }

            ClientDoorEntry entry = GetOrCreate(changeEvent.ObjectId);

            if (!entry.HasBase)
            {
                ClientEventApplyStatus bufStatus = TryBufferEvent(entry, changeEvent);
                return new ClientEventApplyResult(
                    bufStatus,
                    changeEvent.ObjectId,
                    changeEvent.Version,
                    Array.Empty<DoorChangeEvent>(),
                    needsRecovery: true,
                    currentVersion: null,
                    currentState: null,
                    entry.Buffered.Count);
            }

            if (changeEvent.Version <= entry.Version)
            {
                return new ClientEventApplyResult(
                    ClientEventApplyStatus.IgnoredDuplicateOrStale,
                    changeEvent.ObjectId,
                    changeEvent.Version,
                    Array.Empty<DoorChangeEvent>(),
                    entry.Buffered.Count > 0,
                    entry.Version,
                    entry.State,
                    entry.Buffered.Count);
            }

            if (changeEvent.Version == entry.Version + 1)
            {
                var appliedNow = new List<DoorChangeEvent>();
                ApplySingleEvent(entry, changeEvent, appliedNow);
                entry.Buffered.Remove(changeEvent.Version);
                DrainContiguousBuffered(entry, appliedNow);

                return new ClientEventApplyResult(
                    ClientEventApplyStatus.Applied,
                    changeEvent.ObjectId,
                    changeEvent.Version,
                    appliedNow,
                    entry.Buffered.Count > 0,
                    entry.Version,
                    entry.State,
                    entry.Buffered.Count);
            }

            // Gap detected: Version > entry.Version + 1.
            ClientEventApplyStatus gapStatus = TryBufferEvent(entry, changeEvent);
            return new ClientEventApplyResult(
                gapStatus,
                changeEvent.ObjectId,
                changeEvent.Version,
                Array.Empty<DoorChangeEvent>(),
                needsRecovery: true,
                entry.Version,
                entry.State,
                entry.Buffered.Count);
        }

        public ClientSnapshotApplyResult ApplySnapshot(in DoorWorldSnapshot snapshot)
        {
            if (snapshot.Epoch != Epoch)
            {
                return new ClientSnapshotApplyResult(
                    accepted: false,
                    ignoredWrongEpoch: true,
                    snapshot.Tick,
                    Array.Empty<ClientObjectSnapshotResult>());
            }

            if (snapshot.Tick > LastSnapshotTick)
            {
                LastSnapshotTick = snapshot.Tick;
            }

            var results = new List<ClientObjectSnapshotResult>(snapshot.Objects.Count);
            for (int i = 0; i < snapshot.Objects.Count; i++)
            {
                DoorObjectSnapshot obj = snapshot.Objects[i];
                ClientDoorEntry entry = GetOrCreate(obj.ObjectId);

                if (entry.HasBase && obj.Version <= entry.Version)
                {
                    results.Add(new ClientObjectSnapshotResult(
                        obj.ObjectId,
                        installedBase: false,
                        ignoredOlderOrEqual: true,
                        previousVersion: entry.Version,
                        newVersion: entry.Version,
                        newState: entry.State,
                        hadUnreplayedGap: false,
                        skippedFromVersion: null,
                        skippedToVersion: null,
                        appliedBufferedEvents: Array.Empty<DoorChangeEvent>()));
                    continue;
                }

                ulong? prevVersion = entry.HasBase ? entry.Version : (ulong?)null;
                bool hadGap = prevVersion.HasValue && obj.Version > prevVersion.Value;
                ulong? skippedFrom = hadGap ? prevVersion!.Value + 1 : (ulong?)null;
                ulong? skippedTo = hadGap ? obj.Version : (ulong?)null;

                entry.HasBase = true;
                entry.Version = obj.Version;
                entry.State = obj.State;

                DropBufferedThrough(entry.Buffered, obj.Version);
                var appliedBuffered = new List<DoorChangeEvent>();
                DrainContiguousBuffered(entry, appliedBuffered);

                results.Add(new ClientObjectSnapshotResult(
                    obj.ObjectId,
                    installedBase: true,
                    ignoredOlderOrEqual: false,
                    previousVersion: prevVersion,
                    newVersion: entry.Version,
                    newState: entry.State,
                    hadUnreplayedGap: hadGap,
                    skippedFromVersion: skippedFrom,
                    skippedToVersion: skippedTo,
                    appliedBufferedEvents: appliedBuffered));
            }

            return new ClientSnapshotApplyResult(
                accepted: true,
                ignoredWrongEpoch: false,
                snapshot.Tick,
                results);
        }

        private ClientDoorEntry GetOrCreate(int objectId)
        {
            if (!_doors.TryGetValue(objectId, out var entry))
            {
                entry = new ClientDoorEntry();
                _doors.Add(objectId, entry);
            }
            return entry;
        }

        private ClientEventApplyStatus TryBufferEvent(ClientDoorEntry entry, in DoorChangeEvent changeEvent)
        {
            if (entry.Buffered.TryGetValue(changeEvent.Version, out var existing))
            {
                return existing.Equals(changeEvent)
                    ? ClientEventApplyStatus.IgnoredDuplicateOrStale
                    : ClientEventApplyStatus.IgnoredConflictingBufferedVersion;
            }

            if (entry.Buffered.Count >= MaxBufferedEventsPerObject)
            {
                return ClientEventApplyStatus.RejectedBufferFull;
            }

            entry.Buffered.Add(changeEvent.Version, changeEvent);
            return ClientEventApplyStatus.Buffered;
        }

        private void ApplySingleEvent(ClientDoorEntry entry, in DoorChangeEvent changeEvent, List<DoorChangeEvent> appliedNow)
        {
            entry.Version = changeEvent.Version;
            entry.State = changeEvent.State;
            _appliedEventHistory.Add(changeEvent);
            appliedNow.Add(changeEvent);
        }

        private void DrainContiguousBuffered(ClientDoorEntry entry, List<DoorChangeEvent> appliedNow)
        {
            while (entry.Buffered.TryGetValue(entry.Version + 1, out var next))
            {
                entry.Buffered.Remove(entry.Version + 1);
                ApplySingleEvent(entry, next, appliedNow);
            }
        }

        private static void DropBufferedThrough(SortedDictionary<ulong, DoorChangeEvent> buffered, ulong version)
        {
            if (buffered.Count == 0) return;

            var toRemove = new List<ulong>();
            foreach (var kv in buffered)
            {
                if (kv.Key > version) break;
                toRemove.Add(kv.Key);
            }

            for (int i = 0; i < toRemove.Count; i++)
            {
                buffered.Remove(toRemove[i]);
            }
        }
    }
}
