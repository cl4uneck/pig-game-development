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

        /// <summary>Enqueue this controller's commands for the given tick.</summary>
        void CollectCommands(long tick, CommandQueue queue);
    }
}
