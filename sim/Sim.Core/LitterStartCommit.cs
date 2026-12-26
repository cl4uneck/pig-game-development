#nullable enable

using System;
using System.Collections.Generic;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    public enum LitterStartCommitStatus
    {
        /// <summary>First valid run start: litter spawned and committed once.</summary>
        Committed = 0,
        /// <summary>Run start already committed: repeated call returned the existing litter without doubling.</summary>
        Duplicate = 1,
        /// <summary>Spawn refused by <see cref="LitterSpawn.Spawn"/>; no litter was created.</summary>
        Rejected = 2,
    }

    /// <summary>Active pig assigned to a player peer at the start of a run.</summary>
    public readonly struct LitterPlayerAssignment : IEquatable<LitterPlayerAssignment>
    {
        public ulong PeerId { get; }
        public int PigId { get; }

        public LitterPlayerAssignment(ulong peerId, int pigId)
        {
            PeerId = peerId;
            PigId = pigId;
        }

        public bool Equals(LitterPlayerAssignment other) => PeerId == other.PeerId && PigId == other.PigId;

        public override bool Equals(object? obj) => obj is LitterPlayerAssignment other && Equals(other);

        public override int GetHashCode()
        {
            ulong h = StableHash.FnvOffsetBasis;
            h = StableHash.Fnv1a64(BitConverter.GetBytes(PeerId), h);
            h = StableHash.Fnv1a64(BitConverter.GetBytes(PigId), h);
            return unchecked((int)StableHash.Mix64(h));
        }
    }

    /// <summary>Outcome of committing the starting litter for a run (R8, R20, R21).</summary>
    public sealed class LitterStartCommitResult
    {
        private static readonly IReadOnlyList<LitterPlayerAssignment> NoAssignments = Array.Empty<LitterPlayerAssignment>();
        private static readonly IReadOnlyList<int> NoPigs = Array.Empty<int>();

        private LitterStartCommitResult(
            LitterStartCommitStatus status,
            LitterSpawnStatus spawnStatus,
            string? reason,
            int litterSize,
            int playerCount,
            LitterSpawnResult? spawnResult,
            IReadOnlyList<LitterPlayerAssignment> activeAssignments,
            ulong stateHash)
        {
            Status = status;
            SpawnStatus = spawnStatus;
            Reason = reason;
            LitterSize = litterSize;
            PlayerCount = playerCount;
            SpawnResult = spawnResult;
            ActiveAssignments = activeAssignments;
            StateHash = stateHash;
        }

        public LitterStartCommitStatus Status { get; }
        public LitterSpawnStatus SpawnStatus { get; }
        public bool IsCommitted => Status == LitterStartCommitStatus.Committed;
        public bool IsDuplicate => Status == LitterStartCommitStatus.Duplicate;
        public bool IsReady => Status == LitterStartCommitStatus.Committed || Status == LitterStartCommitStatus.Duplicate;

        public string? Reason { get; }
        public int LitterSize { get; }
        public int PlayerCount { get; }
        public string? BreedId => SpawnResult?.BreedId;
        public LitterSpawnResult? SpawnResult { get; }
        public LitterRelayState? Relay => SpawnResult?.Relay;
        public IReadOnlyList<LitterPlayerAssignment> ActiveAssignments { get; }
        public IReadOnlyList<int> ActivePigIds => SpawnResult?.ActivePigIds ?? NoPigs;
        public IReadOnlyList<int> FreePigIds => SpawnResult?.FreePigIds ?? NoPigs;

        /// <summary>Current free lobby slots sourced from <see cref="LitterSpawnResult.LobbyFreeSlots"/> (R21).</summary>
        public int LobbyFreeSlots => SpawnResult?.LobbyFreeSlots ?? 0;

        /// <summary>Deterministic hash of the committed start litter state; 0 when rejected.</summary>
        public ulong StateHash { get; }

        internal static LitterStartCommitResult Committed(
            LitterSpawnResult spawnResult,
            IReadOnlyList<LitterPlayerAssignment> activeAssignments,
            ulong stateHash) =>
            new LitterStartCommitResult(
                LitterStartCommitStatus.Committed,
                spawnResult.Status,
                null,
                spawnResult.LitterSize,
                spawnResult.PlayerCount,
                spawnResult,
                activeAssignments,
                stateHash);

        internal static LitterStartCommitResult Duplicate(LitterStartCommitResult existing, ulong currentStateHash) =>
            new LitterStartCommitResult(
                LitterStartCommitStatus.Duplicate,
                existing.SpawnStatus,
                null,
                existing.LitterSize,
                existing.PlayerCount,
                existing.SpawnResult,
                existing.ActiveAssignments,
                currentStateHash);

        internal static LitterStartCommitResult Refused(LitterSpawnResult spawnResult) =>
            new LitterStartCommitResult(
                LitterStartCommitStatus.Rejected,
                spawnResult.Status,
                spawnResult.Reason,
                spawnResult.LitterSize,
                spawnResult.PlayerCount,
                null,
                NoAssignments,
                0UL);
    }

    /// <summary>
    /// Commits the prologue litter once at run start (R8, R20, R21).
    /// Connects <see cref="LitterSpawn.Spawn"/> to run start and lobby seat tracking:
    /// spawns <c>litter.size</c> pigs of a single breed, assigns active pigs to starting players,
    /// exposes live lobby capacity from <see cref="LitterSpawnResult.LobbyFreeSlots"/>,
    /// produces a deterministic state hash, and prevents duplicate start calls from doubling the litter.
    /// </summary>
    public sealed class LitterStartCommit
    {
        private static readonly IReadOnlyList<LitterPlayerAssignment> NoAssignments = Array.Empty<LitterPlayerAssignment>();
        private static readonly IReadOnlyList<int> NoPigs = Array.Empty<int>();

        private LitterStartCommitResult? _committed;
        // Peers that have ever held or requested a seat (start players and lobby guests).
        private readonly HashSet<ulong> _knownPeers = new HashSet<ulong>();

        public bool HasCommitted => _committed != null;
        public LitterStartCommitResult? Current => _committed;
        public LitterSpawnResult? SpawnResult => _committed?.SpawnResult;
        public LitterRelayState? Relay => _committed?.Relay;
        public string? BreedId => _committed?.BreedId;
        public int LitterSize => _committed?.LitterSize ?? 0;
        public int PlayerCount => _committed?.PlayerCount ?? 0;
        public int PoolCount => Relay?.Siblings.Count ?? 0;
        public int FreeSiblingCount => Relay?.FreeSiblingCount ?? 0;
        public IReadOnlyList<LitterPlayerAssignment> ActiveAssignments => _committed?.ActiveAssignments ?? NoAssignments;
        public IReadOnlyList<int> ActivePigIds => _committed?.ActivePigIds ?? NoPigs;
        public IReadOnlyList<int> FreePigIds => _committed?.FreePigIds ?? NoPigs;

        /// <summary>
        /// Current lobby free slots sourced from <see cref="LitterSpawnResult.LobbyFreeSlots"/> (R21).
        /// Returns 0 before commit or when no free siblings remain in the pool.
        /// </summary>
        public int LobbyFreeSlots
        {
            get
            {
                if (_committed?.SpawnResult == null) return 0;
                int slots = _committed.SpawnResult.LobbyFreeSlots;
                int maxSlots = _committed.LitterSize;
                if (slots < 0) return 0;
                return slots > maxSlots ? maxSlots : slots;
            }
        }

        /// <summary>
        /// Seats still admissible under the coop limit <see cref="LitterSpawn.MaxPlayers"/> (R21, ADR-002):
        /// <c>min(free siblings - pending choices, MaxPlayers - occupied seats)</c>, never below zero.
        /// Occupied seats are peers controlling a living pig plus known peers awaiting a sibling choice.
        /// Each pending choice also reserves one free sibling. <see cref="LobbyFreeSlots"/> only displays free siblings.
        /// </summary>
        public int JoinableSlots
        {
            get
            {
                LitterRelayState? relay = Relay;
                if (relay == null) return 0;
                int seats = LitterSpawn.MaxPlayers - OccupiedSeatCount(relay);
                if (seats < 0) seats = 0;
                int free = LobbyFreeSlots - PendingChoiceCount(relay);
                if (free < 0) free = 0;
                return seats < free ? seats : free;
            }
        }

        /// <summary>Peers holding a pig or awaiting a sibling choice (a reserved seat).</summary>
        public int OccupiedSeats => Relay == null ? 0 : OccupiedSeatCount(Relay);

        private static bool IsSeated(LitterRelayState relay, ulong peerId) =>
            relay.GetControlledPigId(peerId).HasValue || relay.IsAwaitingChoice(peerId);

        private int PendingChoiceCount(LitterRelayState relay)
        {
            int count = 0;
            foreach (ulong peer in _knownPeers)
            {
                if (relay.IsAwaitingChoice(peer)) count++;
            }

            return count;
        }

        private int OccupiedSeatCount(LitterRelayState relay)
        {
            var seated = new HashSet<ulong>();
            for (int i = 0; i < relay.Siblings.Count; i++)
            {
                SiblingState s = relay.Siblings[i];
                if (s.IsAlive && s.ControllerPeerId != 0) seated.Add(s.ControllerPeerId);
            }

            foreach (ulong peer in _knownPeers)
            {
                if (relay.IsAwaitingChoice(peer)) seated.Add(peer);
            }

            return seated.Count;
        }

        /// <summary>
        /// Starts a guest join in the shared relay and remembers the peer so its awaiting-choice seat stays reserved.
        /// Refuses (returns <see cref="JoinOutcome.RejectedPoolEmpty"/>) when no seat is joinable under R21.
        /// </summary>
        public JoinResult JoinGuest(ulong peerId, long currentTick)
        {
            LitterRelayState relay = Relay ?? throw new InvalidOperationException("Litter start is not committed.");
            if (peerId == 0) throw new ArgumentOutOfRangeException(nameof(peerId));
            if (!IsSeated(relay, peerId) && JoinableSlots == 0)
                return new JoinResult(JoinOutcome.RejectedPoolEmpty, null, FreeSiblingCount, "Coop player limit reached (R21).");

            JoinResult result = relay.JoinPlayer(peerId, currentTick);
            if (result.Outcome == JoinOutcome.AwaitingChoice) _knownPeers.Add(peerId);
            return result;
        }

        /// <summary>
        /// Commits the starting litter for <paramref name="playerPeerIds"/>.
        /// Repeated calls after a successful commit return <see cref="LitterStartCommitStatus.Duplicate"/>
        /// without modifying the litter or advancing <paramref name="streams"/>.
        /// </summary>
        public LitterStartCommitResult Commit(
            RngStreams streams,
            IReadOnlyList<string> breedCandidates,
            IReadOnlyList<ulong> playerPeerIds,
            float initialWeightKg,
            int litterSize = LitterSpawn.DefaultLitterSize,
            long startTick = 0,
            IReadOnlyList<float>? weightThresholdsKg = null,
            IReadOnlyList<string>? breedSkillPool = null,
            IReadOnlyList<string>? litterTraits = null,
            float offscreenGrowthFactor = LitterRelayState.DefaultOffscreenGrowthFactor,
            long choiceTimeoutTicks = LitterRelayState.DefaultChoiceTimeoutTicks)
        {
            if (streams == null) throw new ArgumentNullException(nameof(streams));
            if (breedCandidates == null) throw new ArgumentNullException(nameof(breedCandidates));
            if (playerPeerIds == null) throw new ArgumentNullException(nameof(playerPeerIds));
            if (startTick < 0) throw new ArgumentOutOfRangeException(nameof(startTick));

            if (_committed != null)
                return LitterStartCommitResult.Duplicate(_committed, ComputeStateHash());

            LitterSpawnResult spawn = LitterSpawn.Spawn(
                streams,
                breedCandidates,
                litterSize,
                playerPeerIds,
                initialWeightKg,
                startTick,
                weightThresholdsKg,
                breedSkillPool,
                litterTraits,
                offscreenGrowthFactor,
                choiceTimeoutTicks);

            if (!spawn.IsSpawned || spawn.Relay == null)
                return LitterStartCommitResult.Refused(spawn);

            if (spawn.Relay.Siblings.Count != spawn.LitterSize ||
                spawn.ActivePigIds.Count != spawn.PlayerCount ||
                spawn.ActivePigIds.Count + spawn.FreePigIds.Count != spawn.LitterSize ||
                spawn.LobbyFreeSlots > spawn.LitterSize)
            {
                throw new InvalidOperationException("Spawned litter violated R21 pool size invariants.");
            }

            var assignments = new LitterPlayerAssignment[spawn.PlayerCount];
            for (int i = 0; i < assignments.Length; i++)
                assignments[i] = new LitterPlayerAssignment(playerPeerIds[i], spawn.ActivePigIds[i]);

            IReadOnlyList<LitterPlayerAssignment> readOnlyAssignments = Array.AsReadOnly(assignments);
            ulong hash = ComputeHash(spawn, readOnlyAssignments);
            _committed = LitterStartCommitResult.Committed(spawn, readOnlyAssignments, hash);
            for (int i = 0; i < assignments.Length; i++) _knownPeers.Add(assignments[i].PeerId);
            return _committed;
        }

        /// <summary>
        /// Convenience overload when starting with a player count (1..<see cref="LitterSpawn.MaxPlayers"/>),
        /// assigning canonical peer IDs <c>1..playerCount</c>.
        /// </summary>
        public LitterStartCommitResult Commit(
            RngStreams streams,
            IReadOnlyList<string> breedCandidates,
            int playerCount,
            float initialWeightKg,
            int litterSize = LitterSpawn.DefaultLitterSize,
            long startTick = 0,
            IReadOnlyList<float>? weightThresholdsKg = null,
            IReadOnlyList<string>? breedSkillPool = null,
            IReadOnlyList<string>? litterTraits = null,
            float offscreenGrowthFactor = LitterRelayState.DefaultOffscreenGrowthFactor,
            long choiceTimeoutTicks = LitterRelayState.DefaultChoiceTimeoutTicks)
        {
            ulong[] peerIds = BuildDefaultPeerIds(playerCount);
            return Commit(
                streams,
                breedCandidates,
                peerIds,
                initialWeightKg,
                litterSize,
                startTick,
                weightThresholdsKg,
                breedSkillPool,
                litterTraits,
                offscreenGrowthFactor,
                choiceTimeoutTicks);
        }

        /// <summary>
        /// Forwards a lobby guest join request to <paramref name="gate"/> using <see cref="JoinableSlots"/>
        /// (free siblings capped by the coop limit, R21 / ADR-002). Pass <see cref="JoinableSlots"/> to
        /// <see cref="SafeJoinGate.Tick"/> as well so concurrent requests cannot exceed the limit.
        /// Both immediate returns and queued admissions claim the pig or start sibling choice
        /// before reporting admission. A subsequent <see cref="JoinGuest"/> returns
        /// <see cref="JoinOutcome.AlreadyActive"/> without restarting the choice deadline.
        /// </summary>
        public SafeJoinDecision RequestLobbyJoin(
            SafeJoinGate gate,
            ulong peerId,
            long requestTick,
            bool returningToLiveNpc = false)
        {
            if (gate == null) throw new ArgumentNullException(nameof(gate));
            if (peerId == 0) throw new ArgumentOutOfRangeException(nameof(peerId));
            // R21: a later disconnect can free a sibling, but an eliminated peer stays out for this run.
            LitterRelayState? relay = Relay;
            if (relay == null || relay.IsPlayerEliminated(peerId))
                return gate.Request(peerId, requestTick, 0);

            int slots = JoinableSlots;
            bool seated = IsSeated(relay, peerId);
            SafeJoinDecision decision = gate.Request(peerId, requestTick, slots,
                seated || (returningToLiveNpc && slots > 0), JoinGuest);
            if (decision.Status != SafeJoinStatus.Admitted)
                return decision;
            if (seated)
                return new SafeJoinDecision(decision.Status, decision.Reason, slots, 0, relay.IsAwaitingChoice(peerId));

            // The gate keeps no record of instant admissions. Claim the seat now so another
            // request in the same tick sees the updated capacity, even before JoinGuest.
            JoinResult join = relay.JoinPlayer(peerId, requestTick);
            if (join.Outcome == JoinOutcome.ReconnectedToPrevious)
                return decision;

            // The return hint may be stale. Undo the provisional choice and wait like a new guest.
            if (join.Outcome == JoinOutcome.AwaitingChoice)
                relay.DisconnectPlayer(peerId);
            return gate.Request(peerId, requestTick, JoinableSlots, false, JoinGuest);
        }

        public bool TryGetAssignedPigId(ulong peerId, out int pigId)
        {
            if (_committed != null && peerId != 0)
            {
                IReadOnlyList<LitterPlayerAssignment> assignments = _committed.ActiveAssignments;
                for (int i = 0; i < assignments.Count; i++)
                {
                    if (assignments[i].PeerId == peerId)
                    {
                        pigId = assignments[i].PigId;
                        return true;
                    }
                }
            }

            pigId = 0;
            return false;
        }

        /// <summary>Platform-stable FNV-1a/Mix64 hash of the committed litter and relay pool state; 0 before commit.</summary>
        public ulong ComputeStateHash() =>
            _committed?.SpawnResult == null
                ? 0UL
                : ComputeHash(_committed.SpawnResult, _committed.ActiveAssignments);

        private static ulong[] BuildDefaultPeerIds(int playerCount)
        {
            if (playerCount <= 0) return Array.Empty<ulong>();
            // Cap allocation for out-of-range counts; LitterSpawn.Spawn still returns InvalidPlayerCount.
            int count = playerCount > LitterSpawn.MaxPlayers ? LitterSpawn.MaxPlayers + 1 : playerCount;
            var peers = new ulong[count];
            for (int i = 0; i < count; i++) peers[i] = (ulong)(i + 1);
            return peers;
        }

        private static ulong ComputeHash(LitterSpawnResult spawn, IReadOnlyList<LitterPlayerAssignment> assignments)
        {
            LitterRelayState relay = spawn.Relay!;
            var hasher = WorldHasher.Start("Sim.Core.LitterStartCommit.v1");
            hasher.Add(spawn.LitterSize);
            hasher.Add(spawn.PlayerCount);
            hasher.Add(spawn.BreedId!);
            hasher.Add(spawn.LobbyFreeSlots);

            hasher.Add(assignments.Count);
            for (int i = 0; i < assignments.Count; i++)
            {
                hasher.Add(assignments[i].PeerId);
                hasher.Add(assignments[i].PigId);
            }

            hasher.Add(spawn.FreePigIds.Count);
            for (int i = 0; i < spawn.FreePigIds.Count; i++)
                hasher.Add(spawn.FreePigIds[i]);

            hasher.Add(relay.OffscreenGrowthFactor);
            hasher.Add(relay.ChoiceTimeoutTicks);
            AddStringList(ref hasher, relay.LitterTraits);

            hasher.Add(relay.WeightThresholdsKg.Count);
            for (int i = 0; i < relay.WeightThresholdsKg.Count; i++)
                hasher.Add(relay.WeightThresholdsKg[i]);

            AddStringList(ref hasher, relay.BreedSkillPool);

            hasher.Add(relay.Siblings.Count);
            for (int i = 0; i < relay.Siblings.Count; i++)
            {
                SiblingState s = relay.Siblings[i];
                hasher.Add(s.Id);
                hasher.Add(s.IsAlive ? (byte)1 : (byte)0);
                hasher.Add(s.ControllerPeerId);
                hasher.Add(s.WeightKg);
                hasher.Add(s.NextThresholdIndex);
                AddStringList(ref hasher, s.Skills);
            }

            return hasher.Finish();
        }

        private static void AddStringList(ref WorldHasher hasher, IReadOnlyList<string> values)
        {
            hasher.Add(values.Count);
            for (int i = 0; i < values.Count; i++)
                hasher.Add(values[i]);
        }
    }
}
