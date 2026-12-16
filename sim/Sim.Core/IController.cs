namespace Sim.Core
{
    public enum ControllerKind
    {
        Local = 0,
        Remote = 1,
        Ai = 2,
        Bot = 3,
    }

    /// <summary>
    /// One interface for every command source: local player, remote guest, sibling AI, test bot.
    /// Death, join and leave swap the controller of a pig on the host (ADR-003).
    /// </summary>
    public interface IController
    {
        ControllerKind Kind { get; }

        int PlayerSlot { get; }

        /// <summary>
        /// Enqueue commands stamped with the requested tick and this controller's player slot.
        /// The same captured inputs and controller state yield the same commands and sequence
        /// numbers. Collecting commands leaves authoritative world state unchanged.
        /// </summary>
        void CollectCommands(long tick, CommandQueue queue);
    }

    /// <summary>Authoritative assignments of command sources to pigs (ADR-002 and ADR-003).</summary>
    public interface IControllerAssignments
    {
        IController GetController(int pigId);

        /// <summary>
        /// Schedule a controller and its authorized peer to take effect together at the start of
        /// the specified tick, before collecting input. The controller's player slot must match
        /// the pig's command slot. Use peer ID zero for AI. Only the assigned peer may supply
        /// network input for this pig.
        /// </summary>
        /// <returns>
        /// False for an unknown pig, a slot mismatch, an already started tick, or a duplicate
        /// change for the same pig and tick. Rejected changes leave the assignment unchanged.
        /// </returns>
        bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller);
    }
}
