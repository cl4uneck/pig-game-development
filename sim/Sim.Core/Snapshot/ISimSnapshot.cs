using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core.Snapshot
{
    /// <summary>K-snapshot v1. A stable, read-only view taken after completing a simulation tick.</summary>
    public interface ISimSnapshot
    {
        long Tick { get; }

        /// <summary>Public pig state in ascending order by stable pig ID.</summary>
        IReadOnlyList<PigSnapshot> Pigs { get; }

        /// <summary>
        /// Events emitted during this tick, in deterministic emission order. Reads are repeatable.
        /// Consumers that need the full event stream retain the events from each tick.
        /// </summary>
        IReadOnlyList<SimEvent> Events { get; }

        /// <summary>
        /// The latest input tick applied by the host for the specified pig's current controller,
        /// or null when none has been applied. The tick cannot exceed <see cref="Tick"/>.
        /// A controller change starts a new acknowledgement history.
        /// </summary>
        long? GetConfirmedInputTick(int pigId);

        /// <summary>
        /// Deterministic hash of the authoritative world state at <see cref="Tick"/>, including
        /// every field of every pig, private simulation state and shared RNG state. Checkpoint
        /// callers choose when to compare it. Hashing leaves the snapshot and simulation unchanged.
        /// </summary>
        ulong ComputeWorldHash();
    }

    public readonly struct PigSnapshot
    {
        public int Id { get; }
        public Vector3 Position { get; }
        public Vector3 Velocity { get; }

        /// <summary>Peer authorized to control this pig. Zero denotes simulation-controlled AI.</summary>
        public ulong ControllerPeerId { get; }

        public PigSnapshot(int id, Vector3 position, Vector3 velocity, ulong controllerPeerId)
        {
            Id = id;
            Position = position;
            Velocity = velocity;
            ControllerPeerId = controllerPeerId;
        }
    }

    public enum SimEventKind
    {
        PigDied = 0,
        PigCaught = 1,
        DoorChanged = 2,
        AlarmChanged = 3,
        VoteChanged = 4,
    }

    /// <summary>A tick-local event. The containing snapshot supplies its tick.</summary>
    public readonly struct SimEvent
    {
        public SimEventKind Kind { get; }

        /// <summary>The affected pig, door, alarm or vote ID, according to <see cref="Kind"/>.</summary>
        public int SubjectId { get; }

        /// <summary>Stable code for the cause, state or outcome, interpreted by event kind.</summary>
        public string DetailId { get; }

        public SimEvent(SimEventKind kind, int subjectId, string detailId)
        {
            Kind = kind;
            SubjectId = subjectId;
            DetailId = detailId;
        }
    }
}
