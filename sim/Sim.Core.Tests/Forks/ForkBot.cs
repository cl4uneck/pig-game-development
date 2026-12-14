using System;
using System.Collections.Generic;
using Sim.Core.Bots;

namespace Sim.Core.Tests.Forks;

/// <summary>Fork state shared by the run harness and the bots: the irreversible fork and the release schedule.</summary>
internal sealed class ForkGate(IrreversibleForkState fork, int staggerTicks)
{
    public IrreversibleForkState Fork { get; } = fork;
    public long LockTick { get; set; } = -1;

    /// <summary>Players enter the locked branch one after another, slot 1 first (the branch stays open behind them).</summary>
    public long ReleaseTick(int slot) => LockTick < 0 ? long.MaxValue : LockTick + (long)(slot - 1) * staggerTicks;
}

/// <summary>
/// Fork bot of ZR-15.1 on the shared controller interface (ADR-003, ADR-008). It plays through game input only:
/// MoveTo commands on its player slot. It walks to the fork's safe area, waits until the fork is locked on its branch
/// (the harness runs the irreversible_fork vote with the bot's Yes), walks the branch waypoints, then the exit.
/// A goal the pig cannot reach ends the bot with an error instead of a retry.
/// </summary>
internal sealed class ForkBot : IController, IT0StatefulController
{
    public enum Phase { Start, ToSafeArea, InSafeArea, InBranch, ToExit, Done, Failed }

    private readonly T0World _world;
    private readonly ForkGate _gate;
    private readonly T0KeyPoint _safeArea;
    private readonly T0KeyPoint _exit;
    private readonly IReadOnlyList<(string Id, int X, int Z)> _waypoints;
    private uint _sequence;
    private int _waypoint;
    private (int X, int Z) _target;
    private string _targetId = "";

    public ControllerKind Kind => ControllerKind.Bot;
    public int PlayerSlot { get; }
    public string BranchId { get; }
    public Phase State { get; private set; }
    public long BranchEntryTick { get; private set; } = -1;
    public long ExitTick { get; private set; } = -1;
    public string? Error { get; private set; }

    public ForkBot(T0World world, int slot, ForkGate gate, string branchId, T0KeyPoint safeArea, T0KeyPoint exit,
        IReadOnlyList<(string Id, int X, int Z)> waypoints)
    {
        _world = world ?? throw new ArgumentNullException(nameof(world));
        if (world.GetPigBySlot(slot) is not { IsPlayer: true }) throw new ArgumentException("Not a player slot: " + slot);
        PlayerSlot = slot;
        _gate = gate;
        BranchId = branchId;
        _safeArea = safeArea;
        _exit = exit;
        _waypoints = waypoints;
    }

    public void CollectCommands(long tick, CommandQueue queue)
    {
        T0Pig pig = _world.GetPigBySlot(PlayerSlot)!;
        if (pig.IsMoving || State is Phase.Done or Phase.Failed) return;
        switch (State)
        {
            case Phase.Start:
                MoveTo(queue, tick, _safeArea.Id, _safeArea.X, _safeArea.Z);
                State = Phase.ToSafeArea;
                break;
            case Phase.ToSafeArea:
                if (Arrived(pig)) State = Phase.InSafeArea;
                break;
            case Phase.InSafeArea:
                if (!_gate.Fork.IsBranchOpen(BranchId) || tick < _gate.ReleaseTick(PlayerSlot)) break;
                BranchEntryTick = tick;
                State = Phase.InBranch;
                _waypoint = 0;
                MoveTo(queue, tick, _waypoints[0].Id, _waypoints[0].X, _waypoints[0].Z);
                break;
            case Phase.InBranch:
                if (!Arrived(pig)) break;
                if (++_waypoint < _waypoints.Count)
                {
                    MoveTo(queue, tick, _waypoints[_waypoint].Id, _waypoints[_waypoint].X, _waypoints[_waypoint].Z);
                    break;
                }
                State = Phase.ToExit;
                MoveTo(queue, tick, _exit.Id, _exit.X, _exit.Z);
                break;
            case Phase.ToExit:
                if (!Arrived(pig)) break;
                State = Phase.Done;
                ExitTick = tick;
                break;
        }
    }

    /// <summary>The pig stopped: either on the goal cell or because the goal was unreachable.</summary>
    private bool Arrived(T0Pig pig)
    {
        if (_world.Map.CellOf(pig.X, pig.Z) == _world.Map.CellOf(_target.X, _target.Z)) return true;
        Error = FormattableString.Invariant($"player {PlayerSlot}: goal {_targetId} unreachable");
        State = Phase.Failed;
        return false;
    }

    private void MoveTo(CommandQueue queue, long tick, string id, int x, int z)
    {
        _target = (x, z);
        _targetId = id;
        queue.TryEnqueue(new SimCommand(tick, PlayerSlot, _sequence++, T0CommandKind.MoveTo, x, z));
    }

    public void WriteState(T0StateWriter writer)
    {
        writer.Write("fork-bot");
        writer.Write(BranchId);
        writer.Write((int)State);
        writer.Write(_sequence);
        writer.Write(_waypoint);
        writer.Write(_target.X);
        writer.Write(_target.Z);
        writer.Write(_targetId);
        writer.Write(BranchEntryTick);
        writer.Write(ExitTick);
    }
}
