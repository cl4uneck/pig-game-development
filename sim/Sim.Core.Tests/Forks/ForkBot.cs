using System;
using System.Collections.Generic;
using System.Linq;
using Sim.Core.Bots;

namespace Sim.Core.Tests.Forks;

internal sealed record BranchInput(string BranchId, long Tick);

/// <summary>Fork state shared by the run harness and the bots: the irreversible fork and the release schedule.</summary>
internal sealed class ForkGate(IrreversibleForkState fork, int staggerTicks)
{
    public IrreversibleForkState Fork { get; } = fork;
    public long LockTick { get; set; } = -1;

    /// <summary>Players enter the locked branch one after another, slot 1 first (the branch stays open behind them).</summary>
    public long ReleaseTick(int slot) => LockTick < 0 ? long.MaxValue : LockTick + (long)(slot - 1) * staggerTicks;
}

/// <summary>Fork-level game command kind, handled by <see cref="ForkCommandHandler"/> on the T0 command path.</summary>
internal static class ForkCommandKind
{
    /// <summary>Arg0: index of the branch in the fork's branch list. Proposes the branch and casts the sender's vote for it.</summary>
    public const int ChooseBranch = 101;
}

/// <summary>
/// The fork as a mission system of the T0 world (R28, ZR-15): registered with <see cref="T0World.SetCommandHandler"/>
/// for <see cref="ForkCommandKind.ChooseBranch"/>, so player input (<see cref="T0World.TryEnqueueInput"/>, Test API
/// <c>input</c>) and bot commands (<see cref="IController.CollectCommands"/>) reach it through the one world queue in
/// the canonical order. Each tick it opens the fork when every player pig stands still on the safe-area cell, advances
/// the irreversible_fork vote and locks the branch once the vote passes. A refused command is a rejected world command.
/// The harness neither opens, proposes, votes nor locks.
/// </summary>
internal sealed class ForkCommandHandler : IT0CommandHandler, IT0StatefulController
{
    private readonly T0World _world;
    private readonly ForkGate _gate;
    private readonly CoopVoteSession _vote;
    private readonly string _forkId;
    private readonly IReadOnlyList<string> _branchIds;
    private readonly int _safeAreaCell;

    public int Applied { get; private set; }
    public int Refused { get; private set; }
    public Dictionary<int, BranchInput> AcceptedInputs { get; } = new();

    public ForkCommandHandler(T0World world, ForkGate gate, CoopVoteSession vote, string forkId, IReadOnlyList<string> branchIds,
        T0KeyPoint safeArea)
    {
        _world = world ?? throw new ArgumentNullException(nameof(world));
        _gate = gate;
        _vote = vote;
        _forkId = forkId;
        _branchIds = branchIds;
        _safeAreaCell = world.Map.CellOf(safeArea.X, safeArea.Z);
    }

    public bool TryApply(T0Pig pig, SimCommand command, long tick)
    {
        if (command.Kind != ForkCommandKind.ChooseBranch || command.Arg0 < 0 || command.Arg0 >= _branchIds.Count ||
            !_gate.Fork.IsOpened || _gate.Fork.IsLocked || !_vote.IsEligibleVoter(pig.Slot))
            return Refuse();
        string target = _forkId + "/" + _branchIds[command.Arg0];
        if (_vote.Status == VoteStatus.Idle && !_vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, target)))
            return Refuse();
        bool yes = _vote.CurrentProposal.TargetId == target;
        if (!_vote.CastVote(pig.Slot, yes ? VoteChoice.Yes : VoteChoice.No)) return Refuse();
        AcceptedInputs[pig.Slot] = new BranchInput(_branchIds[command.Arg0], tick);
        Applied++;
        return true;
    }

    private bool Refuse()
    {
        Refused++;
        return false;
    }

    public void Step(long tick)
    {
        // R28: the choice opens only when every active player stands in the safe area.
        if (!_gate.Fork.IsOpened && !_gate.Fork.IsLocked)
            _gate.Fork.TryOpen(_world.Pigs.Where(p => p.IsPlayer).All(p => !p.IsMoving && _world.Map.CellOf(p.X, p.Z) == _safeAreaCell));
        if (_vote.Status == VoteStatus.Idle) return;
        _vote.Step(tick);
        if (_vote.Status != VoteStatus.Passed || _gate.Fork.IsLocked) return;
        string branch = _branchIds.FirstOrDefault(b => _forkId + "/" + b == _vote.CurrentProposal.TargetId) ?? "";
        if (_gate.Fork.TryLockBranch(branch)) _gate.LockTick = tick;
    }

    public void WriteState(T0StateWriter writer)
    {
        writer.Write("fork-handler");
        writer.Write(_forkId);
        writer.Write(_gate.Fork.IsOpened ? 1 : 0);
        writer.Write(_gate.Fork.LockedBranchId);
        writer.Write(_gate.LockTick);
        VoteSnapshot vote = _vote.GetSnapshot();
        writer.Write((int)vote.Status);
        writer.Write(vote.Proposal.TargetId ?? "");
        writer.Write(vote.RemainingCountdownTicks);
        writer.Write(vote.YesCount);
        writer.Write(vote.NoCount);
        writer.Write(Applied);
        writer.Write(Refused);
    }
}

/// <summary>
/// Fork bot of ZR-15.1 on the shared controller interface (ADR-003, ADR-008). It plays through game input only:
/// commands on its player slot, MoveTo and, once the fork is open (R28), ChooseBranch, all on the world queue. It walks to the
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
    private readonly int _branchIndex;
    private readonly bool _chooses;
    private uint _sequence;
    private bool _choiceSent;
    private int _waypoint;
    private long _entryDistanceMm;
    private (int X, int Z) _target;
    private string _targetId = "";

    public ControllerKind Kind => ControllerKind.Bot;
    public int PlayerSlot { get; }
    public string BranchId { get; }
    public Phase State { get; private set; }
    public long BranchEntryTick { get; private set; } = -1;
    public long BranchDistanceMm { get; private set; }
    public long ExitTick { get; private set; } = -1;
    public string? Error { get; private set; }

    public ForkBot(T0World world, int slot, ForkGate gate, string branchId, T0KeyPoint safeArea, T0KeyPoint exit,
        IReadOnlyList<(string Id, int X, int Z)> waypoints, int branchIndex, bool chooses = true)
    {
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
                    _choiceSent = queue.TryEnqueue(new SimCommand(tick, PlayerSlot, _sequence++, ForkCommandKind.ChooseBranch, _branchIndex));
                }
                if (!_gate.Fork.IsBranchOpen(BranchId) || tick < _gate.ReleaseTick(PlayerSlot)) break;
                BranchEntryTick = tick;
                _entryDistanceMm = pig.MovedMm;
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
                BranchDistanceMm = pig.MovedMm - _entryDistanceMm;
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
        writer.Write(_choiceSent ? 1 : 0);
        writer.Write(_waypoint);
        writer.Write(_target.X);
        writer.Write(_target.Z);
        writer.Write(_targetId);
        writer.Write(BranchEntryTick);
        writer.Write(ExitTick);
    }
}
