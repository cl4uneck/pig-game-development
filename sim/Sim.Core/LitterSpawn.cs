#nullable enable

using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Outcome of <see cref="LitterSpawn.Spawn"/>. Anything but Spawned leaves no litter.</summary>
    public enum LitterSpawnStatus
    {
        Spawned = 0,
        /// <summary>litter.size &lt; 2 x players: fewer free siblings than players at the start (RA-9, strict reading).</summary>
        LitterTooSmall = 1,
        /// <summary>Player count outside 1..<see cref="LitterSpawn.MaxPlayers"/>.</summary>
        InvalidPlayerCount = 2,
        /// <summary>A player peer ID is zero or repeated.</summary>
        InvalidPeerId = 3,
        /// <summary>No non-blank breed ID among the candidates.</summary>
        InvalidBreed = 4,
        /// <summary>Initial sibling weight is NaN, infinite or not positive.</summary>
        InvalidInitialWeight = 5,
    }

    /// <summary>Prologue litter: one breed, active player pigs and the free sibling pool (R8, R21).</summary>
    public sealed class LitterSpawnResult
    {
        private static readonly int[] NoPigs = new int[0];

        private LitterSpawnResult(
            LitterSpawnStatus status,
            string? reason,
            int litterSize,
            int playerCount,
            string? breedId,
            LitterRelayState? relay,
            IReadOnlyList<int> activePigIds,
            IReadOnlyList<int> freePigIds)
        {
            Status = status;
            Reason = reason;
            LitterSize = litterSize;
            PlayerCount = playerCount;
            BreedId = breedId;
            Relay = relay;
            ActivePigIds = activePigIds;
            FreePigIds = freePigIds;
        }

        public LitterSpawnStatus Status { get; }
        public bool IsSpawned => Status == LitterSpawnStatus.Spawned;

        /// <summary>Why the spawn was refused; null when spawned.</summary>
        public string? Reason { get; }

        public int LitterSize { get; }
        public int PlayerCount { get; }

        /// <summary>The single breed of every pig in the litter (R8); null when refused.</summary>
        public string? BreedId { get; }

        /// <summary>Relay state of the litter with the players already holding their pigs; null when refused.</summary>
        public LitterRelayState? Relay { get; }

        /// <summary>Active pig of each player, in the order of the player peer IDs given to the spawn.</summary>
        public IReadOnlyList<int> ActivePigIds { get; }

        /// <summary>Free NPC siblings at the start, ascending pig ID.</summary>
        public IReadOnlyList<int> FreePigIds { get; }

        /// <summary>Current free siblings; changes as the relay hands pigs over.</summary>
        public int FreeSiblingCount => Relay?.FreeSiblingCount ?? 0;

        /// <summary>Lobby seats shown to joining guests (R21): one per free sibling.</summary>
        public int LobbyFreeSlots => SafeJoinGate.FreeSlots(FreeSiblingCount);

        internal static LitterSpawnResult Refused(LitterSpawnStatus status, string reason, int litterSize, int playerCount) =>
            new LitterSpawnResult(status, reason, litterSize, playerCount, null, null, NoPigs, NoPigs);

        internal static LitterSpawnResult Spawned(
            int litterSize, int playerCount, string breedId, LitterRelayState relay, int[] activePigIds, int[] freePigIds) =>
            new LitterSpawnResult(LitterSpawnStatus.Spawned, null, litterSize, playerCount, breedId, relay, activePigIds, freePigIds);
    }

    /// <summary>
    /// Prologue litter generation (litter-size card Q6 sections 3 and 7; killtest-spec R8, R19-R21, R24).
    /// Creates litter.size pigs of one breed with IDs 1..litter.size; the "litter.spawn" stream of
    /// <see cref="RngStreams"/> picks the breed among the candidates and which pigs the players hold.
    /// The rest form the free sibling pool of <see cref="LitterRelayState"/>. A litter smaller than
    /// 2 x players is refused with <see cref="LitterSpawnStatus.LitterTooSmall"/>, without an exception.
    /// The relay rules R19-R24 are untouched: players take their pigs through JoinPlayer and TrySelectSibling.
    /// </summary>
    public static class LitterSpawn
    {
        /// <summary>Tunable key; content/tunables/litter/size.json.</summary>
        public const string LitterSizeKey = "litter.size";

        /// <summary>litter.size value from the Q6 card (base PR #168).</summary>
        public const int DefaultLitterSize = 8;

        /// <summary>Lower bound of the tunable: 2 x <see cref="MaxPlayers"/> (strict reading of RA-9).</summary>
        public const int MinLitterSize = 2 * MaxPlayers;

        /// <summary>Upper bound of the tunable; a hypothesis (control size 12 of the 2.15 model run), not a team decision.</summary>
        public const int MaxLitterSize = 12;

        /// <summary>Coop player limit (ADR-002, T0Config.MaxPlayers).</summary>
        public const int MaxPlayers = 4;

        /// <summary>RNG stream of the spawn; separate from "litter.relay" so the relay draws do not shift.</summary>
        public const string StreamName = "litter.spawn";

        /// <summary>Smallest litter that leaves at least one free sibling per player at the start.</summary>
        public static int MinLitterSizeFor(int playerCount) => 2 * playerCount;

        /// <summary>
        /// Spawns the prologue litter. The first draw of the stream picks the breed among the distinct
        /// non-blank candidates in ordinal order; then a Fisher-Yates shuffle of 1..litterSize gives the
        /// pigs of the players in the order of <paramref name="playerPeerIds"/>. All pigs start at
        /// <paramref name="initialWeightKg"/> with no skills. Same streams seed, same inputs: same litter.
        /// </summary>
        /// <param name="streams">Run RNG streams; the relay gets <see cref="RngStreams.RunSeed"/>.</param>
        /// <param name="breedCandidates">Breeds the run may use; one entry fixes the breed.</param>
        /// <param name="litterSize">litter.size tunable.</param>
        /// <param name="playerPeerIds">Non-zero, distinct peer IDs of the players at the start (1..4).</param>
        /// <param name="initialWeightKg">Start weight of every sibling; there is no data source for it yet.</param>
        /// <param name="startTick">Tick of the spawn, used for the relay join calls.</param>
        public static LitterSpawnResult Spawn(
            RngStreams streams,
            IReadOnlyList<string> breedCandidates,
            int litterSize,
            IReadOnlyList<ulong> playerPeerIds,
            float initialWeightKg,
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

            int players = playerPeerIds.Count;
            if (players < 1 || players > MaxPlayers)
            {
                return LitterSpawnResult.Refused(LitterSpawnStatus.InvalidPlayerCount,
                    $"Player count {players} is outside 1..{MaxPlayers}.", litterSize, players);
            }

            var seenPeers = new HashSet<ulong>();
            for (int i = 0; i < players; i++)
            {
                ulong peer = playerPeerIds[i];
                if (peer == 0 || !seenPeers.Add(peer))
                {
                    return LitterSpawnResult.Refused(LitterSpawnStatus.InvalidPeerId,
                        $"Player peer ID {peer} at index {i} is zero or repeated.", litterSize, players);
                }
            }

            int minSize = MinLitterSizeFor(players);
            if (litterSize < minSize)
            {
                return LitterSpawnResult.Refused(LitterSpawnStatus.LitterTooSmall,
                    $"litter.size {litterSize} is below 2 x {players} players = {minSize}: " +
                    "fewer free siblings than players at the start.", litterSize, players);
            }

            var breeds = new List<string>();
            for (int i = 0; i < breedCandidates.Count; i++)
            {
                string breed = breedCandidates[i];
                if (!string.IsNullOrWhiteSpace(breed) && !breeds.Contains(breed)) breeds.Add(breed);
            }
            if (breeds.Count == 0)
            {
                return LitterSpawnResult.Refused(LitterSpawnStatus.InvalidBreed,
                    "No breed candidate for the litter.", litterSize, players);
            }
            breeds.Sort(string.CompareOrdinal);

            if (float.IsNaN(initialWeightKg) || float.IsInfinity(initialWeightKg) || initialWeightKg <= 0f)
            {
                return LitterSpawnResult.Refused(LitterSpawnStatus.InvalidInitialWeight,
                    $"Initial sibling weight {initialWeightKg} kg must be positive and finite.", litterSize, players);
            }

            Pcg32 rng = streams.Get(StreamName);
            string breedId = breeds[rng.NextInt(breeds.Count)];

            var order = new int[litterSize];
            for (int i = 0; i < litterSize; i++) order[i] = i + 1;
            for (int i = litterSize - 1; i > 0; i--)
            {
                int j = rng.NextInt(i + 1);
                int swap = order[i];
                order[i] = order[j];
                order[j] = swap;
            }

            var seeds = new SiblingSeed[litterSize];
            for (int i = 0; i < litterSize; i++) seeds[i] = new SiblingSeed(i + 1, initialWeightKg);

            var relay = new LitterRelayState(seeds, streams.RunSeed, weightThresholdsKg, breedSkillPool, litterTraits,
                offscreenGrowthFactor, choiceTimeoutTicks);

            var active = new int[players];
            for (int i = 0; i < players; i++)
            {
                active[i] = order[i];
                JoinResult join = relay.JoinPlayer(playerPeerIds[i], startTick);
                if (join.Outcome != JoinOutcome.AwaitingChoice || !relay.TrySelectSibling(playerPeerIds[i], active[i]))
                {
                    throw new InvalidOperationException($"Relay refused start pig {active[i]} for peer {playerPeerIds[i]}.");
                }
            }

            var free = new int[litterSize - players];
            for (int i = 0; i < free.Length; i++) free[i] = order[players + i];
            Array.Sort(free);

            return LitterSpawnResult.Spawned(litterSize, players, breedId, relay, active, free);
        }
    }
}
