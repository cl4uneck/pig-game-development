using System;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core.Snapshot;

namespace Sim.Core.Herd
{
    /// <summary>Repeatable player input for the two seats in the Gate A probe.</summary>
    public sealed class HerdProbeBot : IController
    {
        public ControllerKind Kind => ControllerKind.Bot;
        public int PlayerSlot { get; }
        public HerdProbeBot(int slot) => PlayerSlot = slot;

        public static SimCommand Move(int slot, long tick) =>
            new(tick, slot, (uint)tick, 1, (tick / SimTick.Hz + slot) % 2 == 0 ? 1 : -1);

        public void CollectCommands(long tick, CommandQueue queue) => queue.TryEnqueue(Move(PlayerSlot, tick));
    }

    /// <summary>Fixed Gate A roster. NGO reserves peer 0 for the server, the simulation reserves 0 for AI.</summary>
    public sealed class HerdProbeWorld
    {
        public const int Host = 1, Guest = 2, Npcs = 30;
        public const ulong HostPeer = ulong.MaxValue;
        public static readonly VoteProposal Proposal = new(VoteCategory.StageTransition, "stage.2");
        public static IPigMotion Motion => ProbeMotion.Instance;
        private readonly ulong _guest;
        private readonly SimWorldState _world = new();
        private readonly ControllerAssignments _players;
        private readonly CommandQueue _commands = new();
        private readonly List<SimCommand> _due = new();
        private readonly Dictionary<long, SimCommand> _pending = new();
        private readonly CoopVoteSession _vote = new();
        private readonly HerdSimulation _herd = new(new GridWorldQuery(new int[64, 32]),
            HerdTunables.FromValues(new Dictionary<string, double> { ["herd.max_speed_mps"] = 3 }));
        public VoteSnapshot Vote => _vote.GetSnapshot();

        public HerdProbeWorld(ulong guest)
        {
            if (guest == 0 || guest == HostPeer) throw new ArgumentOutOfRangeException(nameof(guest));
            _guest = guest;
            _world.AddPig(new PigSnapshot(Host, Vector3.Zero, Vector3.Zero, HostPeer));
            _world.AddPig(new PigSnapshot(Guest, Vector3.UnitZ, Vector3.Zero, guest));
            _players = new ControllerAssignments(_world);
            _players.Bind(Host, new HerdProbeBot(Host));
            for (int i = 0; i < Npcs; i++)
            {
                var spawn = new Vector3(3.5f + i % 5, 0, Lane(i / 5));
                _herd.AddPig(spawn, i / 5, i % 5, 0);
                _world.AddPig(new PigSnapshot(i + 3, spawn, Vector3.Zero, 0));
            }
            _vote.SetParticipant(Host, ControllerKind.Bot);
            _vote.SetParticipant(Guest, ControllerKind.Remote);
            _vote.TryStartVote(Proposal);
            _vote.CastVote(Host, VoteChoice.Yes);
        }

        public bool TryVote(ulong sender, VoteChoice choice) =>
            sender == _guest && choice is VoteChoice.Yes or VoteChoice.No && _vote.CastVote(Guest, choice);

        public static bool IsGuestMove(SimCommand command) =>
            command.PlayerSlot == Guest && command.Kind == 1 &&
            command.Arg0 is >= -1 and <= 1 && command.Arg1 is >= -1 and <= 1;

        public bool TryMove(ulong sender, SimCommand command)
        {
            if (sender != _guest || !IsGuestMove(command) || command.Tick <= _world.Tick ||
                command.Tick - _world.Tick > SimTick.Hz ||
                (_pending.TryGetValue(command.Tick, out var prev) && prev.Sequence >= command.Sequence))
                return false;
            _pending[command.Tick] = command;
            return true;
        }

        private static float Lane(int group) => 3.5f + group * 5;

        public SimSnapshot Step()
        {
            long tick = _players.BeginTick();
            _players.CollectCommands(_commands);
            if (_pending.Remove(tick, out var input)) _commands.TryEnqueue(input);
            _due.Clear();
            _commands.DrainThrough(tick, _due);
            for (int id = Host; id <= Guest; ++id)
            {
                _world.TryGetPig(id, out var pig);
                bool present = id <= _due.Count; // The host bot emits exactly one command per tick.
                var moved = Motion.Step(pig, tick, present ? new[] { _due[id - 1] } : Array.Empty<SimCommand>());
                _world.SetKinematics(id, moved.Position, moved.Velocity);
                if (present) _world.ConfirmInput(id, tick);
            }
            for (int group = 0; group < Npcs / 5; ++group)
            {
                if (tick != 1 && !_herd.IsGroupArrived(group)) continue;
                float x = _herd.GetPig(_herd.GetLeader(group)).Position.X;
                _herd.SetGroupGoal(group, new Vector3(x < 32 ? 60.5f : 3.5f, 0, Lane(group)));
            }
            _herd.Step();
            for (int i = 0; i < Npcs; ++i)
            {
                var npc = _herd.GetPig(i);
                _world.SetKinematics(i + 3, npc.Position, npc.Velocity);
            }
            _vote.Step(tick);
            return _world.Capture();
        }
    }
}
