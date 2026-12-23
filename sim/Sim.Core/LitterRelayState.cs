#nullable enable

using System;
using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core
{
    /// <summary>Initial configuration for a single sibling in a litter pool.</summary>
    public readonly struct SiblingSeed
    {
        public int Id { get; }
        public float InitialWeightKg { get; }
        public IReadOnlyList<string>? InitialSkills { get; }

        public SiblingSeed(int id, float initialWeightKg, IReadOnlyList<string>? initialSkills = null)
        {
            if (id <= 0) throw new ArgumentOutOfRangeException(nameof(id), "Sibling ID must be positive.");
            if (float.IsNaN(initialWeightKg) || float.IsInfinity(initialWeightKg) || initialWeightKg < 0f)
            {
                throw new ArgumentOutOfRangeException(nameof(initialWeightKg));
            }

            Id = id;
            InitialWeightKg = initialWeightKg;
            InitialSkills = initialSkills;
        }
    }

    /// <summary>Runtime state of a sibling pig in the shared litter pool.</summary>
    public sealed class SiblingState
    {
        private readonly List<string> _skills;

        public int Id { get; }
        public bool IsAlive { get; internal set; }
        public ulong ControllerPeerId { get; internal set; }
        public float WeightKg { get; internal set; }
        public int NextThresholdIndex { get; internal set; }
        public IReadOnlyList<string> Skills => _skills;

        internal SiblingState(int id, float initialWeightKg, IReadOnlyList<string>? initialSkills, int nextThresholdIndex)
        {
            Id = id;
            IsAlive = true;
            ControllerPeerId = 0;
            WeightKg = initialWeightKg;
            NextThresholdIndex = nextThresholdIndex;
            _skills = new List<string>();

            if (initialSkills != null)
            {
                for (int i = 0; i < initialSkills.Count; i++)
                {
                    string skill = initialSkills[i];
                    if (!string.IsNullOrEmpty(skill) && !_skills.Contains(skill))
                    {
                        _skills.Add(skill);
                    }
                }
            }
        }

        internal SiblingState(int id, bool isAlive, ulong controllerPeerId, float weightKg, int nextThresholdIndex,
            IEnumerable<string> skills)
        {
            Id = id;
            IsAlive = isAlive;
            ControllerPeerId = controllerPeerId;
            WeightKg = weightKg;
            NextThresholdIndex = nextThresholdIndex;
            _skills = new List<string>(skills);
        }

        internal bool HasSkill(string skillId) => _skills.Contains(skillId);

        internal void AddSkill(string skillId)
        {
            if (!_skills.Contains(skillId))
            {
                _skills.Add(skillId);
            }
        }

        internal void ResetPersonalProgressOnDeath()
        {
            IsAlive = false;
            ControllerPeerId = 0;
            WeightKg = 0f;
            _skills.Clear();
        }
    }

    public enum JoinOutcome
    {
        ReconnectedToPrevious = 0,
        AwaitingChoice = 1,
        RejectedPoolEmpty = 2,
        AlreadyActive = 3,
    }

    public readonly struct JoinResult
    {
        public JoinOutcome Outcome { get; }
        public int? AssignedPigId { get; }
        public int FreeSiblingCount { get; }
        public string? Reason { get; }

        public JoinResult(JoinOutcome outcome, int? assignedPigId, int freeSiblingCount, string? reason = null)
        {
            Outcome = outcome;
            AssignedPigId = assignedPigId;
            FreeSiblingCount = freeSiblingCount;
            Reason = reason;
        }
    }

    public enum DeathOutcome
    {
        IgnoredUnknownOrAlreadyDead = 0,
        NpcDied = 1,
        AwaitingSiblingChoice = 2,
        PlayerEliminated = 3,
    }

    public readonly struct DeathResult
    {
        public DeathOutcome Outcome { get; }
        public int DeadPigId { get; }
        public ulong OwnerPeerId { get; }
        public int FreeSiblingCount { get; }
        public bool IsRunEnded { get; }

        public DeathResult(DeathOutcome outcome, int deadPigId, ulong ownerPeerId, int freeSiblingCount, bool isRunEnded)
        {
            Outcome = outcome;
            DeadPigId = deadPigId;
            OwnerPeerId = ownerPeerId;
            FreeSiblingCount = freeSiblingCount;
            IsRunEnded = isRunEnded;
        }
    }

    public readonly struct AutoSelectionEvent
    {
        public ulong PeerId { get; }
        public int AssignedPigId { get; }
        public long Tick { get; }
        public float DistanceSquared { get; }

        public AutoSelectionEvent(ulong peerId, int assignedPigId, long tick, float distanceSquared)
        {
            PeerId = peerId;
            AssignedPigId = assignedPigId;
            Tick = tick;
            DistanceSquared = distanceSquared;
        }
    }

    /// <summary>
    /// Deterministic litter pool relay model (R9, RA-9, RA-11, killtest-spec R18-R24):
    /// guest join/reconnect/leave, post-death sibling selection with timeout auto-pick,
    /// personal progress reset on death, and 0.7x off-screen sibling growth with PCG32 skill unlocks.
    /// </summary>
    public sealed class LitterRelayState
    {
        public const float DefaultOffscreenGrowthFactor = 0.7f;
        public const long DefaultChoiceTimeoutTicks = 20L * SimTick.Hz;

        /// <summary>RNG stream feeding the PCG32 skill choices on weight thresholds (R23).</summary>
        internal const string RelayStreamName = "litter.relay";

        private readonly List<SiblingState> _siblings = new List<SiblingState>();
        private readonly Dictionary<int, SiblingState> _siblingsById = new Dictionary<int, SiblingState>();
        private readonly Dictionary<ulong, int> _lastPigByPeer = new Dictionary<ulong, int>();
        private readonly Dictionary<ulong, long> _pendingChoiceDeadlines = new Dictionary<ulong, long>();
        private readonly HashSet<ulong> _eliminatedPeers = new HashSet<ulong>();
        private readonly List<float> _weightThresholdsKg = new List<float>();
        private readonly List<string> _breedSkillPool = new List<string>();
        private readonly List<string> _litterTraits = new List<string>();
        private Pcg32 _rng;

        public float OffscreenGrowthFactor { get; private set; }
        public long ChoiceTimeoutTicks { get; private set; }
        public IReadOnlyList<SiblingState> Siblings => _siblings;
        public IReadOnlyList<string> LitterTraits => _litterTraits;
        public IReadOnlyList<float> WeightThresholdsKg => _weightThresholdsKg;
        public IReadOnlyList<string> BreedSkillPool => _breedSkillPool;

        internal ulong RunSeed { get; private set; }
        internal ulong RngState => _rng.State;
        internal IReadOnlyDictionary<ulong, int> LastPigByPeer => _lastPigByPeer;
        internal IReadOnlyDictionary<ulong, long> PendingChoiceDeadlines => _pendingChoiceDeadlines;
        internal IReadOnlyCollection<ulong> EliminatedPeers => _eliminatedPeers;

        public int FreeSiblingCount
        {
            get
            {
                int count = 0;
                for (int i = 0; i < _siblings.Count; i++)
                {
                    SiblingState s = _siblings[i];
                    if (s.IsAlive && s.ControllerPeerId == 0) count++;
                }
                return count;
            }
        }

        public int AliveSiblingCount
        {
            get
            {
                int count = 0;
                for (int i = 0; i < _siblings.Count; i++)
                {
                    if (_siblings[i].IsAlive) count++;
                }
                return count;
            }
        }

        public bool IsRunEnded => AliveSiblingCount == 0;

        public LitterRelayState(
            IEnumerable<SiblingSeed> initialSiblings,
            ulong runSeed,
            IReadOnlyList<float>? weightThresholdsKg = null,
            IReadOnlyList<string>? breedSkillPool = null,
            IReadOnlyList<string>? litterTraits = null,
            float offscreenGrowthFactor = DefaultOffscreenGrowthFactor,
            long choiceTimeoutTicks = DefaultChoiceTimeoutTicks)
        {
            if (initialSiblings == null) throw new ArgumentNullException(nameof(initialSiblings));
            if (float.IsNaN(offscreenGrowthFactor) || float.IsInfinity(offscreenGrowthFactor) || offscreenGrowthFactor < 0f)
            {
                throw new ArgumentOutOfRangeException(nameof(offscreenGrowthFactor));
            }
            if (choiceTimeoutTicks <= 0)
            {
                throw new ArgumentOutOfRangeException(nameof(choiceTimeoutTicks));
            }

            OffscreenGrowthFactor = offscreenGrowthFactor;
            ChoiceTimeoutTicks = choiceTimeoutTicks;
            RunSeed = runSeed;
            _rng = RngStreams.Create(runSeed, RelayStreamName);

            if (weightThresholdsKg != null)
            {
                for (int i = 0; i < weightThresholdsKg.Count; i++)
                {
                    float t = weightThresholdsKg[i];
                    if (float.IsNaN(t) || float.IsInfinity(t) || t <= 0f)
                    {
                        throw new ArgumentOutOfRangeException(nameof(weightThresholdsKg));
                    }
                    _weightThresholdsKg.Add(t);
                }
                _weightThresholdsKg.Sort();
            }

            if (breedSkillPool != null)
            {
                for (int i = 0; i < breedSkillPool.Count; i++)
                {
                    string skill = breedSkillPool[i];
                    if (!string.IsNullOrEmpty(skill) && !_breedSkillPool.Contains(skill))
                    {
                        _breedSkillPool.Add(skill);
                    }
                }
            }

            if (litterTraits != null)
            {
                for (int i = 0; i < litterTraits.Count; i++)
                {
                    string trait = litterTraits[i];
                    if (!string.IsNullOrEmpty(trait) && !_litterTraits.Contains(trait))
                    {
                        _litterTraits.Add(trait);
                    }
                }
            }

            foreach (SiblingSeed seed in initialSiblings)
            {
                if (_siblingsById.ContainsKey(seed.Id))
                {
                    throw new ArgumentException($"Duplicate sibling ID {seed.Id}.", nameof(initialSiblings));
                }

                int nextThreshold = ComputeInitialThresholdIndex(seed.InitialWeightKg);
                var state = new SiblingState(seed.Id, seed.InitialWeightKg, seed.InitialSkills, nextThreshold);
                _siblings.Add(state);
                _siblingsById.Add(seed.Id, state);
            }

            _siblings.Sort((a, b) => a.Id.CompareTo(b.Id));
        }

        /// <summary>
        /// Rebuilds a validated snapshot state (see <see cref="LitterRelaySnapshot"/>): the caller
        /// checks ranges, canonical order, binding relationships and owner uniqueness first.
        /// </summary>
        internal LitterRelayState(
            ulong runSeed,
            ulong rngState,
            float offscreenGrowthFactor,
            long choiceTimeoutTicks,
            IEnumerable<float> weightThresholdsKg,
            IEnumerable<string> breedSkillPool,
            IEnumerable<string> litterTraits,
            IEnumerable<SiblingState> siblings,
            IEnumerable<KeyValuePair<ulong, int>> lastPigByPeer,
            IEnumerable<KeyValuePair<ulong, long>> pendingChoiceDeadlines,
            IEnumerable<ulong> eliminatedPeers)
        {
            RunSeed = runSeed;
            OffscreenGrowthFactor = offscreenGrowthFactor;
            ChoiceTimeoutTicks = choiceTimeoutTicks;
            _rng = RngStreams.Create(runSeed, RelayStreamName);
            _rng.Restore(rngState);

            _weightThresholdsKg.AddRange(weightThresholdsKg);
            _breedSkillPool.AddRange(breedSkillPool);
            _litterTraits.AddRange(litterTraits);
            foreach (SiblingState sibling in siblings)
            {
                _siblings.Add(sibling);
                _siblingsById.Add(sibling.Id, sibling);
            }
            foreach (KeyValuePair<ulong, int> binding in lastPigByPeer)
            {
                _lastPigByPeer.Add(binding.Key, binding.Value);
            }
            foreach (KeyValuePair<ulong, long> pending in pendingChoiceDeadlines)
            {
                _pendingChoiceDeadlines.Add(pending.Key, pending.Value);
            }
            foreach (ulong peer in eliminatedPeers)
            {
                _eliminatedPeers.Add(peer);
            }
        }

        /// <summary>Adopts an already validated state in place; used by snapshot restore into a live instance.</summary>
        internal void Adopt(LitterRelayState source)
        {
            RunSeed = source.RunSeed;
            OffscreenGrowthFactor = source.OffscreenGrowthFactor;
            ChoiceTimeoutTicks = source.ChoiceTimeoutTicks;
            _rng = source._rng;

            _weightThresholdsKg.Clear();
            _weightThresholdsKg.AddRange(source._weightThresholdsKg);
            _breedSkillPool.Clear();
            _breedSkillPool.AddRange(source._breedSkillPool);
            _litterTraits.Clear();
            _litterTraits.AddRange(source._litterTraits);

            _siblings.Clear();
            _siblingsById.Clear();
            for (int i = 0; i < source._siblings.Count; i++)
            {
                SiblingState sibling = source._siblings[i];
                _siblings.Add(sibling);
                _siblingsById.Add(sibling.Id, sibling);
            }

            _lastPigByPeer.Clear();
            foreach (KeyValuePair<ulong, int> binding in source._lastPigByPeer)
            {
                _lastPigByPeer.Add(binding.Key, binding.Value);
            }
            _pendingChoiceDeadlines.Clear();
            foreach (KeyValuePair<ulong, long> pending in source._pendingChoiceDeadlines)
            {
                _pendingChoiceDeadlines.Add(pending.Key, pending.Value);
            }
            _eliminatedPeers.Clear();
            foreach (ulong peer in source._eliminatedPeers)
            {
                _eliminatedPeers.Add(peer);
            }
        }

        public SiblingState? GetSibling(int pigId) =>
            _siblingsById.TryGetValue(pigId, out SiblingState? sibling) ? sibling : null;

        public int? GetControlledPigId(ulong peerId)
        {
            if (peerId == 0) return null;
            for (int i = 0; i < _siblings.Count; i++)
            {
                SiblingState s = _siblings[i];
                if (s.IsAlive && s.ControllerPeerId == peerId) return s.Id;
            }
            return null;
        }

        public bool IsAwaitingChoice(ulong peerId) =>
            peerId != 0 && _pendingChoiceDeadlines.ContainsKey(peerId);

        public bool IsPlayerEliminated(ulong peerId) =>
            peerId != 0 && _eliminatedPeers.Contains(peerId);

        /// <summary>
        /// Handles guest join or reconnect (R20, R21). Returning guests reclaim their previous
        /// alive NPC pig without choosing; new guests enter sibling selection or are rejected if empty.
        /// </summary>
        public JoinResult JoinPlayer(ulong peerId, long currentTick)
        {
            if (peerId == 0) throw new ArgumentOutOfRangeException(nameof(peerId), "Peer ID must be non-zero.");
            if (currentTick < 0) throw new ArgumentOutOfRangeException(nameof(currentTick));

            int? activePigId = GetControlledPigId(peerId);
            if (activePigId.HasValue)
            {
                return new JoinResult(JoinOutcome.AlreadyActive, activePigId.Value, FreeSiblingCount);
            }

            if (_pendingChoiceDeadlines.ContainsKey(peerId))
            {
                return new JoinResult(JoinOutcome.AlreadyActive, null, FreeSiblingCount);
            }

            if (_eliminatedPeers.Contains(peerId))
            {
                return new JoinResult(JoinOutcome.RejectedPoolEmpty, null, FreeSiblingCount, "Player already eliminated in this run.");
            }

            if (_lastPigByPeer.TryGetValue(peerId, out int previousPigId) &&
                _siblingsById.TryGetValue(previousPigId, out SiblingState? previousPig) &&
                previousPig.IsAlive &&
                previousPig.ControllerPeerId == 0)
            {
                previousPig.ControllerPeerId = peerId;
                return new JoinResult(JoinOutcome.ReconnectedToPrevious, previousPig.Id, FreeSiblingCount);
            }

            int freeCount = FreeSiblingCount;
            if (freeCount == 0)
            {
                return new JoinResult(JoinOutcome.RejectedPoolEmpty, null, 0, "No free siblings available in litter pool.");
            }

            _pendingChoiceDeadlines[peerId] = currentTick + ChoiceTimeoutTicks;
            return new JoinResult(JoinOutcome.AwaitingChoice, null, freeCount);
        }

        /// <summary>
        /// Assigns a free alive sibling to a player who is awaiting selection.
        /// Rejects if the sibling is already claimed, dead, or the player is not awaiting choice.
        /// </summary>
        public bool TrySelectSibling(ulong peerId, int siblingId)
        {
            if (peerId == 0 || !_pendingChoiceDeadlines.ContainsKey(peerId) || _eliminatedPeers.Contains(peerId))
            {
                return false;
            }

            if (!_siblingsById.TryGetValue(siblingId, out SiblingState? sibling) ||
                !sibling.IsAlive ||
                sibling.ControllerPeerId != 0)
            {
                return false;
            }

            sibling.ControllerPeerId = peerId;
            _pendingChoiceDeadlines.Remove(peerId);
            _lastPigByPeer[peerId] = sibling.Id;
            return true;
        }

        /// <summary>
        /// Releases the player's pig back to NPC control (R22), preserving their last pig ID for reconnect.
        /// </summary>
        public bool DisconnectPlayer(ulong peerId)
        {
            if (peerId == 0) return false;

            bool changed = _pendingChoiceDeadlines.Remove(peerId);
            int? activePigId = GetControlledPigId(peerId);
            if (activePigId.HasValue && _siblingsById.TryGetValue(activePigId.Value, out SiblingState? pig))
            {
                pig.ControllerPeerId = 0;
                _lastPigByPeer[peerId] = pig.Id;
                changed = true;
            }

            return changed;
        }

        /// <summary>
        /// Records pig death (R18, R19, R21, R24). Personal weight and skills are reset without transfer.
        /// If the pig had a player controller, they enter sibling selection or are eliminated if the pool is empty.
        /// </summary>
        public DeathResult ReportPigDeath(int pigId, long currentTick)
        {
            if (currentTick < 0) throw new ArgumentOutOfRangeException(nameof(currentTick));

            if (!_siblingsById.TryGetValue(pigId, out SiblingState? pig) || !pig.IsAlive)
            {
                return new DeathResult(DeathOutcome.IgnoredUnknownOrAlreadyDead, pigId, 0, FreeSiblingCount, IsRunEnded);
            }

            ulong ownerPeerId = pig.ControllerPeerId;
            pig.ResetPersonalProgressOnDeath();

            int freeCount = FreeSiblingCount;
            if (ownerPeerId == 0)
            {
                return new DeathResult(DeathOutcome.NpcDied, pigId, 0, freeCount, IsRunEnded);
            }

            if (_lastPigByPeer.TryGetValue(ownerPeerId, out int lastId) && lastId == pigId)
            {
                _lastPigByPeer.Remove(ownerPeerId);
            }

            if (freeCount > 0)
            {
                _pendingChoiceDeadlines[ownerPeerId] = currentTick + ChoiceTimeoutTicks;
                return new DeathResult(DeathOutcome.AwaitingSiblingChoice, pigId, ownerPeerId, freeCount, IsRunEnded);
            }

            _eliminatedPeers.Add(ownerPeerId);
            return new DeathResult(DeathOutcome.PlayerEliminated, pigId, ownerPeerId, 0, IsRunEnded);
        }

        /// <summary>
        /// Processes expired sibling selection timers (R19), auto-selecting the closest free alive sibling
        /// to active players (tie-break by smallest sibling ID).
        /// </summary>
        public IReadOnlyList<AutoSelectionEvent> AdvanceTick(
            long currentTick,
            IReadOnlyDictionary<int, Vector3> pigPositions,
            Vector3? fallbackReferencePosition = null)
        {
            if (currentTick < 0) throw new ArgumentOutOfRangeException(nameof(currentTick));
            if (pigPositions == null) throw new ArgumentNullException(nameof(pigPositions));

            if (_pendingChoiceDeadlines.Count == 0)
            {
                return Array.Empty<AutoSelectionEvent>();
            }

            List<ulong>? expiredPeers = null;
            foreach (KeyValuePair<ulong, long> kvp in _pendingChoiceDeadlines)
            {
                if (currentTick >= kvp.Value)
                {
                    expiredPeers ??= new List<ulong>();
                    expiredPeers.Add(kvp.Key);
                }
            }

            if (expiredPeers == null)
            {
                return Array.Empty<AutoSelectionEvent>();
            }

            expiredPeers.Sort();
            var events = new List<AutoSelectionEvent>(expiredPeers.Count);

            for (int i = 0; i < expiredPeers.Count; i++)
            {
                ulong peerId = expiredPeers[i];
                _pendingChoiceDeadlines.Remove(peerId);

                if (TryFindClosestFreeSibling(pigPositions, fallbackReferencePosition ?? Vector3.Zero, out SiblingState? chosen, out float bestDistSq) &&
                    chosen != null)
                {
                    chosen.ControllerPeerId = peerId;
                    _lastPigByPeer[peerId] = chosen.Id;
                    events.Add(new AutoSelectionEvent(peerId, chosen.Id, currentTick, bestDistSq));
                }
                else
                {
                    _lastPigByPeer.Remove(peerId);
                    _eliminatedPeers.Add(peerId);
                }
            }

            return events;
        }

        /// <summary>
        /// Applies off-screen weight accumulation (0.7x by default) to all alive NPC siblings (R23),
        /// granting deterministic PCG32 skills from the breed pool when weight thresholds are crossed.
        /// </summary>
        public void ApplyOffscreenGrowthFromPlayerGain(float activePlayerGainKg) =>
            ApplyOffscreenGrowthFromPlayerGain(activePlayerGainKg, isSiblingEligible: null);

        /// <summary>
        /// Applies off-screen weight accumulation (0.7x by default) to alive NPC siblings (R23)
        /// matching <paramref name="isSiblingEligible"/> (or all alive NPC siblings when null),
        /// granting deterministic PCG32 skills from the breed pool when weight thresholds are crossed.
        /// </summary>
        public void ApplyOffscreenGrowthFromPlayerGain(
            float activePlayerGainKg,
            Func<int, bool>? isSiblingEligible)
        {
            if (float.IsNaN(activePlayerGainKg) || float.IsInfinity(activePlayerGainKg) || activePlayerGainKg < 0f)
            {
                throw new ArgumentOutOfRangeException(nameof(activePlayerGainKg));
            }
            if (activePlayerGainKg == 0f) return;

            float offscreenGain = activePlayerGainKg * OffscreenGrowthFactor;
            for (int i = 0; i < _siblings.Count; i++)
            {
                SiblingState sibling = _siblings[i];
                if (!sibling.IsAlive || sibling.ControllerPeerId != 0) continue;
                if (isSiblingEligible != null && !isSiblingEligible(sibling.Id)) continue;

                sibling.WeightKg += offscreenGain;
                GrantThresholdSkills(sibling);
            }
        }

        public bool TryAddControlledPigWeight(int pigId, float gainKg)
        {
            if (float.IsNaN(gainKg) || float.IsInfinity(gainKg) || gainKg < 0f)
            {
                throw new ArgumentOutOfRangeException(nameof(gainKg));
            }

            if (!_siblingsById.TryGetValue(pigId, out SiblingState? pig) || !pig.IsAlive || pig.ControllerPeerId == 0)
            {
                return false;
            }

            pig.WeightKg += gainKg;
            return true;
        }

        public bool TrySpendControlledPigWeight(int pigId, float costKg)
        {
            if (float.IsNaN(costKg) || float.IsInfinity(costKg) || costKg < 0f)
            {
                throw new ArgumentOutOfRangeException(nameof(costKg));
            }

            if (!_siblingsById.TryGetValue(pigId, out SiblingState? pig) || !pig.IsAlive ||
                pig.ControllerPeerId == 0 || pig.WeightKg < costKg)
            {
                return false;
            }

            pig.WeightKg -= costKg;
            return true;
        }

        public bool TryAddControlledPigSkill(int pigId, string skillId)
        {
            if (string.IsNullOrEmpty(skillId)) throw new ArgumentException("Skill ID cannot be null or empty.", nameof(skillId));

            if (!_siblingsById.TryGetValue(pigId, out SiblingState? pig) || !pig.IsAlive || pig.ControllerPeerId == 0)
            {
                return false;
            }

            pig.AddSkill(skillId);
            return true;
        }

        private int ComputeInitialThresholdIndex(float initialWeightKg)
        {
            int idx = 0;
            while (idx < _weightThresholdsKg.Count && initialWeightKg >= _weightThresholdsKg[idx])
            {
                idx++;
            }
            return idx;
        }

        private void GrantThresholdSkills(SiblingState sibling)
        {
            while (sibling.NextThresholdIndex < _weightThresholdsKg.Count &&
                   sibling.WeightKg >= _weightThresholdsKg[sibling.NextThresholdIndex])
            {
                sibling.NextThresholdIndex++;
                if (_breedSkillPool.Count == 0) continue;

                var available = new List<string>(_breedSkillPool.Count);
                for (int i = 0; i < _breedSkillPool.Count; i++)
                {
                    string candidate = _breedSkillPool[i];
                    if (!sibling.HasSkill(candidate))
                    {
                        available.Add(candidate);
                    }
                }

                if (available.Count > 0)
                {
                    int picked = _rng.NextInt(available.Count);
                    sibling.AddSkill(available[picked]);
                }
            }
        }

        private bool TryFindClosestFreeSibling(
            IReadOnlyDictionary<int, Vector3> pigPositions,
            Vector3 fallbackReferencePosition,
            out SiblingState? chosen,
            out float bestDistanceSquared)
        {
            var activePlayerPositions = new List<Vector3>();
            for (int i = 0; i < _siblings.Count; i++)
            {
                SiblingState s = _siblings[i];
                if (s.IsAlive && s.ControllerPeerId != 0 && pigPositions.TryGetValue(s.Id, out Vector3 pos))
                {
                    activePlayerPositions.Add(pos);
                }
            }

            if (activePlayerPositions.Count == 0)
            {
                activePlayerPositions.Add(fallbackReferencePosition);
            }

            chosen = null;
            bestDistanceSquared = float.MaxValue;

            // _siblings is sorted by ascending Id, so strict '<' guarantees smaller Id wins ties.
            for (int i = 0; i < _siblings.Count; i++)
            {
                SiblingState candidate = _siblings[i];
                if (!candidate.IsAlive || candidate.ControllerPeerId != 0) continue;

                Vector3 candidatePos = pigPositions.TryGetValue(candidate.Id, out Vector3 pos)
                    ? pos
                    : Vector3.Zero;

                float minDistSq = float.MaxValue;
                for (int j = 0; j < activePlayerPositions.Count; j++)
                {
                    float distSq = Vector3.DistanceSquared(candidatePos, activePlayerPositions[j]);
                    if (distSq < minDistSq)
                    {
                        minDistSq = distSq;
                    }
                }

                if (chosen == null || minDistSq < bestDistanceSquared)
                {
                    chosen = candidate;
                    bestDistanceSquared = minDistSq;
                }
            }

            return chosen != null;
        }
    }
}
