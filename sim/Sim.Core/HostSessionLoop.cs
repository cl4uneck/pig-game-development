#nullable enable

using System;
using System.Collections.Generic;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// Single-threaded host boundary. Use the same world and assignments as the player lifecycle.
    /// Submit flow events between ticks. Only the command handler knows which inputs to acknowledge.
    /// </summary>
    public sealed class HostSessionLoop
    {
        private readonly ulong _hostPeerId;
        private readonly SimWorldState _world;
        private readonly ControllerAssignments _assignments;
        private readonly PlayerLifecycle _players;
        private readonly Action<SimCommand> _applyCommand;
        private readonly CommandQueue _commands = new CommandQueue();
        private readonly List<SimCommand> _due = new List<SimCommand>();

        public HostSessionLoop(SimWorldState world, ControllerAssignments assignments,
            PlayerLifecycle players, ulong hostPeerId, Action<SimCommand> applyCommand, RunFlowSnapshot? initialFlow = null)
        {
            if (hostPeerId == 0) throw new ArgumentOutOfRangeException(nameof(hostPeerId));
            _hostPeerId = hostPeerId;
            _world = world ?? throw new ArgumentNullException(nameof(world));
            _assignments = assignments ?? throw new ArgumentNullException(nameof(assignments));
            _players = players ?? throw new ArgumentNullException(nameof(players));
            _applyCommand = applyCommand ?? throw new ArgumentNullException(nameof(applyCommand));
            Flow = initialFlow ?? RunFlow.Start();
        }

        public RunFlowSnapshot Flow { get; private set; }
        private bool Open => Flow.State != RunFlowState.SessionClosed;

        public RunFlowStep Apply(RunFlowInput input)
        {
            var step = RunFlow.Apply(Flow, input);
            Flow = step.Snapshot;
            return step;
        }

        public bool TryEnqueue(SimCommand command) => Open && _commands.TryEnqueue(command);

        public bool TryScheduleControllerChange(long tick, int pigId, ulong peerId, IController controller) =>
            Open && _assignments.TryScheduleControllerChange(tick, pigId, peerId, controller);

        public SafeJoinDecision? RequestJoin(ulong peerId) =>
            Open ? _players.RequestJoin(peerId, _world.Tick) : null;

        public IReadOnlyList<SafeJoinResolution> ResolveJoins(JoinUnsafeFlags unsafeFlags) =>
            Open ? _players.ResolveJoins(_world.Tick, unsafeFlags) : Array.Empty<SafeJoinResolution>();

        /// <summary>Only a confirmed HostExited flow input can remove the host from the session.</summary>
        public bool DisconnectGuest(ulong peerId) =>
            Open && peerId != _hostPeerId && _players.Disconnect(peerId, _world.Tick);

        /// <summary>After host exit even queued work stays frozen. No synthetic final tick or snapshot.</summary>
        public SimSnapshot? Tick()
        {
            if (!Open) return null;
            long tick = _assignments.BeginTick();
            _assignments.CollectCommands(_commands);
            _due.Clear();
            _commands.DrainThrough(tick, _due);
            foreach (var command in _due) _applyCommand(command);
            return _world.Capture();
        }
    }
}
