#nullable enable

using System;
using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core
{
    public enum PlayerLifecycleState
    {
        Lobby,
        ChoosingSibling,
        Controlling,
        DeathClip,
        Eliminated,
        AwayFromSession,
        RunEndTag,
    }

    public enum PlayerLifecycleEvent
    {
        None,
        ChoosingSibling,
        Eliminated,
    }

    /// <summary>
    /// Host-side lifecycle of each player sharing a litter. The litter owns sibling availability
    /// and choice deadlines. The lifecycle controls when a player enters or leaves that choice.
    /// </summary>
    public sealed class PlayerLifecycle
    {
        public sealed class Player
        {
            public ulong PeerId { get; }
            public int PlayerSlot { get; }
            public PlayerLifecycleState State { get; internal set; }
            public int? PigId { get; internal set; }

            internal int? PreviousPigId;
            internal DeathClipPlayback? Clip;
            internal (long Tick, int PigId)? Choice;
            internal int? PendingAutomaticPigId;

            internal Player(ulong peerId, int playerSlot)
            {
                PeerId = peerId;
                PlayerSlot = playerSlot;
                State = PlayerLifecycleState.Lobby;
            }
        }

        private readonly LitterRelayState _litter;
        private readonly SafeJoinGate _joinGate;
        private readonly DeathClipTimeline _deathClips;
        private readonly IControllerAssignments _assignments;
        private readonly Func<int, ulong, IController> _controllerForPig;
        private readonly Dictionary<ulong, Player> _playersByPeer = new Dictionary<ulong, Player>();
        private readonly SortedDictionary<int, Player> _playersBySlot = new SortedDictionary<int, Player>();
        private long _lastChoiceTick = -1;
        private bool _runEnded;

        public PlayerLifecycle(LitterRelayState litter, SafeJoinGate joinGate, DeathClipTimeline deathClips,
            IControllerAssignments assignments, Func<int, ulong, IController> controllerForPig)
        {
            _litter = litter ?? throw new ArgumentNullException(nameof(litter));
            _joinGate = joinGate ?? throw new ArgumentNullException(nameof(joinGate));
            _deathClips = deathClips ?? throw new ArgumentNullException(nameof(deathClips));
            _assignments = assignments ?? throw new ArgumentNullException(nameof(assignments));
            _controllerForPig = controllerForPig ?? throw new ArgumentNullException(nameof(controllerForPig));
        }

        public int FreeSlots => SafeJoinGate.FreeSlots(_litter.FreeSiblingCount);

        /// <summary>Registered players ordered by slot, including late-joining guests.</summary>
        internal IReadOnlyCollection<Player> Players => _playersBySlot.Values;
        internal LitterRelayState Litter => _litter;

        public Player Register(ulong peerId, int playerSlot)
        {
            if (peerId == 0) throw new ArgumentOutOfRangeException(nameof(peerId));
            if (playerSlot < 0) throw new ArgumentOutOfRangeException(nameof(playerSlot));
            if (_playersByPeer.ContainsKey(peerId) || _playersBySlot.ContainsKey(playerSlot))
                throw new ArgumentException("Player peer IDs and slots must be unique within the run.");

            var player = new Player(peerId, playerSlot);
            _playersByPeer.Add(peerId, player);
            _playersBySlot.Add(playerSlot, player);
            return player;
        }

        /// <summary>
        /// Returns null when joining is disallowed or an immediate return could not schedule its
        /// controller change. A guest already waiting at the gate keeps their place if the change fails.
        /// </summary>
        public SafeJoinDecision? RequestJoin(ulong peerId, long tick)
        {
            ValidateTick(tick);
            Player player = _playersByPeer[peerId];
            if (_runEnded || (player.State != PlayerLifecycleState.Lobby &&
                player.State != PlayerLifecycleState.AwayFromSession))
                return null;

            SiblingState? previous = FindReturnPig(player);
            SafeJoinDecision decision = _joinGate.Request(peerId, tick, FreeSlots, previous != null);
            if (previous == null) return decision;
            if (!TryReturn(player, previous.Id, tick))
                return decision.Status == SafeJoinStatus.Waiting ? decision : (SafeJoinDecision?)null;

            _joinGate.Cancel(peerId);
            return Returning(decision);
        }

        public IReadOnlyList<SafeJoinResolution> ResolveJoins(long tick, JoinUnsafeFlags unsafeFlags)
        {
            ValidateTick(tick);
            if (_runEnded) return Array.Empty<SafeJoinResolution>();

            IReadOnlyList<SafeJoinResolution> decisions = _joinGate.Tick(tick, unsafeFlags, FreeSlots);
            List<SafeJoinResolution>? updated = null;
            for (int i = 0; i < decisions.Count; i++)
            {
                SafeJoinResolution resolution = decisions[i];
                if (resolution.Decision.Status != SafeJoinStatus.Admitted) continue;

                Player player = _playersByPeer[resolution.PeerId];
                SiblingState? previous = FindReturnPig(player);

                // A former pig may have become free while this guest waited at the gate.
                SafeJoinDecision decision = previous != null
                    ? TryReturn(player, previous.Id, tick)
                        ? Returning(resolution.Decision)
                        : _joinGate.Request(player.PeerId, tick, FreeSlots)
                    : EnterLitter(player, tick, resolution.Decision);
                if (decision.Equals(resolution.Decision)) continue;

                updated ??= new List<SafeJoinResolution>(decisions);
                updated[i] = new SafeJoinResolution(player.PeerId, decision);
            }
            return updated ?? decisions;
        }

        /// <summary>
        /// Records the player's first choice for the tick. Collect choices before calling
        /// <see cref="AdvanceChoices"/> so network arrival order cannot decide ownership.
        /// </summary>
        public void QueueChoice(ulong peerId, int pigId, long tick)
        {
            ValidateTick(tick);
            Player player = _playersByPeer[peerId];
            if (_runEnded || tick <= _lastChoiceTick || player.State != PlayerLifecycleState.ChoosingSibling ||
                player.PendingAutomaticPigId.HasValue || player.Choice is { } choice && choice.Tick >= tick)
                return;

            player.Choice = (tick, pigId);
        }

        /// <summary>
        /// Resolves this tick's explicit choices by player slot, then lets the litter process
        /// expired deadlines using its nearest-sibling rule.
        /// </summary>
        public void AdvanceChoices(long tick, IReadOnlyDictionary<int, Vector3> positions,
            Vector3? fallbackReferencePosition = null)
        {
            ValidateTick(tick);
            if (positions == null) throw new ArgumentNullException(nameof(positions));
            if (_runEnded || tick <= _lastChoiceTick) return;
            _lastChoiceTick = tick;

            foreach (Player player in _playersBySlot.Values)
            {
                if (player.Choice is not { } choice || choice.Tick > tick) continue;
                player.Choice = null;
                if (choice.Tick != tick || !_litter.IsAwaitingChoice(player.PeerId) ||
                    _litter.GetSibling(choice.PigId) is not { IsAlive: true, ControllerPeerId: 0 })
                    continue;

                if (!ScheduleChange(tick, choice.PigId, player.PeerId)) continue;
                if (!_litter.TrySelectSibling(player.PeerId, choice.PigId))
                    throw new InvalidOperationException("The litter changed outside sibling choice.");
                TakeControl(player, choice.PigId);
            }

            foreach (AutoSelectionEvent selection in _litter.AdvanceTick(tick, positions, fallbackReferencePosition))
            {
                Player player = _playersByPeer[selection.PeerId];
                player.Choice = null;
                player.PendingAutomaticPigId = selection.AssignedPigId;
            }

            foreach (Player player in _playersBySlot.Values)
            {
                if (player.State != PlayerLifecycleState.ChoosingSibling) continue;

                // The litter has reserved this pig. If the binding cannot be scheduled on this
                // tick, retry the same binding before exposing the player as controlling it.
                if (player.PendingAutomaticPigId is int pigId &&
                    _litter.GetSibling(pigId) is { IsAlive: true })
                {
                    if (ScheduleChange(tick, pigId, player.PeerId))
                        TakeControl(player, pigId);
                    continue;
                }

                player.PendingAutomaticPigId = null;
                if (_litter.IsPlayerEliminated(player.PeerId))
                {
                    player.Choice = null;
                    player.State = PlayerLifecycleState.Eliminated;
                }
            }
        }

        public bool Disconnect(ulong peerId, long tick)
        {
            ValidateTick(tick);
            Player player = _playersByPeer[peerId];
            if (_joinGate.Cancel(peerId)) return true;

            if (player.State == PlayerLifecycleState.Controlling)
            {
                if (!ScheduleChange(tick, player.PigId!.Value, 0)) return false;
            }
            else if (player.State != PlayerLifecycleState.ChoosingSibling &&
                player.State != PlayerLifecycleState.DeathClip)
            {
                return false;
            }

            _litter.DisconnectPlayer(peerId);
            player.Clip = null;
            // Leaving during a choice keeps the pig the litter still remembers for this peer.
            player.PreviousPigId = player.PigId ?? player.PendingAutomaticPigId ?? player.PreviousPigId;
            player.PigId = null;
            player.PendingAutomaticPigId = null;
            player.Choice = null;
            player.State = PlayerLifecycleState.AwayFromSession;
            return true;
        }

        public bool ReportDeath(ulong peerId, DeathCause cause, long tick)
        {
            ValidateTick(tick);
            Player player = _playersByPeer[peerId];
            if (player.State != PlayerLifecycleState.Controlling) return false;

            int pigId = player.PigId!.Value;
            DeathClipPlayback clip = _deathClips.Start(cause, tick, isLocalVictim: true);
            if (!ScheduleChange(tick, pigId, 0)) return false;

            // Relinquish ownership before recording the death. This keeps the litter from
            // starting a choice deadline or eliminating the player before the clip completes.
            _litter.DisconnectPlayer(peerId);
            _litter.ReportPigDeath(pigId, tick);
            player.PreviousPigId = null;
            player.PigId = null;
            player.Clip = clip;
            player.State = PlayerLifecycleState.DeathClip;
            return true;
        }

        /// <summary>
        /// Advances the victim's clip. Pass skip only for local playback. The host can accept
        /// a remote guest's choice once its own clip timer has completed.
        /// </summary>
        public PlayerLifecycleEvent AdvanceDeathClip(ulong peerId, long tick, bool skip = false)
        {
            ValidateTick(tick);
            Player player = _playersByPeer[peerId];
            if (player.Clip is not { } clip) return PlayerLifecycleEvent.None;

            DeathClipEvent result = skip ? clip.Skip(tick) : DeathClipEvent.None;
            if (result == DeathClipEvent.None) result = clip.Update(tick);
            if (result != DeathClipEvent.ProceedToSiblingChoice) return PlayerLifecycleEvent.None;

            player.Clip = null;
            if (!_runEnded && _litter.JoinPlayer(peerId, tick).Outcome == JoinOutcome.AwaitingChoice)
            {
                player.State = PlayerLifecycleState.ChoosingSibling;
                return PlayerLifecycleEvent.ChoosingSibling;
            }

            player.State = _runEnded ? PlayerLifecycleState.RunEndTag : PlayerLifecycleState.Eliminated;
            return PlayerLifecycleEvent.Eliminated;
        }

        public void EndRun()
        {
            _runEnded = true;
            foreach (Player player in _playersBySlot.Values)
            {
                _joinGate.Cancel(player.PeerId);
                if (player.State == PlayerLifecycleState.Eliminated)
                    player.State = PlayerLifecycleState.RunEndTag;
            }
        }

        private SiblingState? FindReturnPig(Player player) =>
            player.PreviousPigId is int pigId &&
            _litter.GetSibling(pigId) is { IsAlive: true, ControllerPeerId: 0 } previous
                ? previous
                : null;

        private bool TryReturn(Player player, int pigId, long tick)
        {
            JoinResult result = _litter.JoinPlayer(player.PeerId, tick);
            if (result.Outcome != JoinOutcome.ReconnectedToPrevious || result.AssignedPigId != pigId)
                throw new InvalidOperationException("The litter changed outside the player lifecycle.");
            return BindReturn(player, pigId, tick);
        }

        /// <summary>
        /// Admits a guest without a pig to return to. The litter decides whether the guest gets a
        /// remembered pig, a choice with its timer, or nothing; the decision and state follow it.
        /// </summary>
        private SafeJoinDecision EnterLitter(Player player, long tick, SafeJoinDecision admitted)
        {
            JoinResult result = _litter.JoinPlayer(player.PeerId, tick);
            switch (result.Outcome)
            {
                case JoinOutcome.AwaitingChoice:
                    player.State = PlayerLifecycleState.ChoosingSibling;
                    return admitted;
                case JoinOutcome.ReconnectedToPrevious:
                    int pigId = result.AssignedPigId!.Value;
                    player.PreviousPigId = pigId;
                    return BindReturn(player, pigId, tick)
                        ? Returning(admitted)
                        : _joinGate.Request(player.PeerId, tick, FreeSlots);
                case JoinOutcome.RejectedPoolEmpty:
                    return new SafeJoinDecision(SafeJoinStatus.Rejected, SafeJoinReason.NoFreeSiblings,
                        FreeSlots, admitted.WaitedTicks, false);
                default:
                    throw new InvalidOperationException("The litter changed outside the player lifecycle.");
            }
        }

        /// <summary>
        /// The litter has already given the pig back. Schedule the binding, or release the pig
        /// again so the guest, the litter and the world keep the same owner.
        /// </summary>
        private bool BindReturn(Player player, int pigId, long tick)
        {
            if (!ScheduleChange(tick, pigId, player.PeerId))
            {
                _litter.DisconnectPlayer(player.PeerId);
                return false;
            }

            TakeControl(player, pigId);
            return true;
        }

        private static SafeJoinDecision Returning(SafeJoinDecision admitted) =>
            new SafeJoinDecision(SafeJoinStatus.Admitted, SafeJoinReason.ReturningToOwnPig,
                admitted.FreeSlots, admitted.WaitedTicks, false);

        private bool ScheduleChange(long tick, int pigId, ulong peerId) =>
            _assignments.TryScheduleControllerChange(checked(tick + 1), pigId, peerId, _controllerForPig(pigId, peerId));

        private static void TakeControl(Player player, int pigId)
        {
            player.Choice = null;
            player.PendingAutomaticPigId = null;
            player.PigId = pigId;
            player.State = PlayerLifecycleState.Controlling;
        }

        private static void ValidateTick(long tick)
        {
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick));
        }
    }
}
