using System;
using System.Collections.Generic;
using System.Linq;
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

/// <summary>Fork-level game input (ChooseBranch) that T0World does not know: it travels in its own command queue.</summary>
internal static class ForkCommandKind
{
    /// <summary>Arg0: index of the branch in the fork's branch list. Proposes the branch and casts the sender's vote for it.</summary>
    public const int ChooseBranch = 101;
}

/// <summary>
/// The only way to open the irreversible_fork vote and to lock a branch in the harness: it drains ChooseBranch commands
/// of the players (same canonical order as the sim queue) and runs CoopVoteSession from them. Without a command the
/// fork is never locked.
/// </summary>
internal sealed class ForkInputRouter(ForkGate gate, CoopVoteSession vote, string forkId, IReadOnlyList<string> branchIds)
{
    private readonly List<SimCommand> _drained = [];
    public CommandQueue Queue { get; } = new();
    public int Rejected { get; private set; }

    public void Step(long tick)
    {
        _drained.Clear();
        Queue.DrainThrough(tick, _drained);
        foreach (SimCommand command in _drained)
        {
            if (command.Kind != ForkCommandKind.ChooseBranch || command.Arg0 < 0 || command.Arg0 >= branchIds.Count ||
                !gate.Fork.IsOpened || gate.Fork.IsLocked)
            {
                Rejected++;
                continue;
            }
            string branch = branchIds[command.Arg0];
            if (vote.Status == VoteStatus.Idle)
                vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, forkId + "/" + branch));
            bool yes = vote.CurrentProposal.TargetId == forkId + "/" + branch;
            vote.CastVote(command.PlayerSlot, yes ? VoteChoice.Yes : VoteChoice.No);
        }
        vote.Step(tick);
        if (vote.Status == VoteStatus.Passed && !gate.Fork.IsLocked)
        {
            string target = vote.CurrentProposal.TargetId;
            string branch = branchIds.FirstOrDefault(b => forkId + "/" + b == target) ?? "";
            if (gate.Fork.TryLockBranch(branch)) gate.LockTick = tick;
        }
    }
}

/// <summary>
/// Fork bot of ZR-15.1 on the shared controller interface (ADR-003, ADR-008). It plays through game input only:
/// commands on its player slot: MoveTo, and ChooseBranch on the fork queue once the fork is open (R28). It walks to the
/// fork's safe area, chooses its branch, waits until the vote locks it, walks the branch waypoints, then the exit.
/// A bot built with chooses=false never sends the choice (negative run: the fork must not lock).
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
    private readonly ForkInputRouter _router;
    private readonly int _branchIndex;
    private readonly bool _chooses;
    private uint _sequence;
    private uint _forkSequence;
    private bool _choiceSent;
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
        IReadOnlyList<(string Id, int X, int Z)> waypoints, ForkInputRouter router, int branchIndex, bool chooses = true)
    {
        _router = router;
        _branchIndex = branchIndex;
        _chooses = chooses;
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
                if (_chooses && !_choiceSent && _gate.Fork.IsOpened)
                {
                    _router.Queue.TryEnqueue(new SimCommand(tick, PlayerSlot, _forkSequence++, ForkCommandKind.ChooseBranch, _branchIndex));
                    _choiceSent = true;
                }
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
        writer.Write(_forkSequence);
        writer.Write(_choiceSent ? 1 : 0);
        writer.Write(_waypoint);
        writer.Write(_target.X);
        writer.Write(_target.Z);
        writer.Write(_targetId);
        writer.Write(BranchEntryTick);
        writer.Write(ExitTick);
    }
}
