using System;

namespace Sim.Core
{
    /// <summary>
    /// A player or bot input stamped with the tick it applies to.
    /// (PlayerSlot, Sequence) must be unique per tick; the queue rejects duplicates.
    /// </summary>
    public readonly struct SimCommand : IEquatable<SimCommand>
    {
        public readonly long Tick;
        public readonly int PlayerSlot;
        public readonly uint Sequence;
        public readonly int Kind;
        public readonly int Arg0;
        public readonly int Arg1;

        public SimCommand(long tick, int playerSlot, uint sequence, int kind, int arg0 = 0, int arg1 = 0)
        {
            Tick = tick;
            PlayerSlot = playerSlot;
            Sequence = sequence;
            Kind = kind;
            Arg0 = arg0;
            Arg1 = arg1;
        }

        public bool Equals(SimCommand other) =>
            Tick == other.Tick && PlayerSlot == other.PlayerSlot && Sequence == other.Sequence &&
            Kind == other.Kind && Arg0 == other.Arg0 && Arg1 == other.Arg1;

        public override bool Equals(object? obj) => obj is SimCommand other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int h = (int)Tick ^ (int)(Tick >> 32);
                h = h * 31 + PlayerSlot;
                h = h * 31 + (int)Sequence;
                h = h * 31 + Kind;
                h = h * 31 + Arg0;
                return h * 31 + Arg1;
            }
        }

        public override string ToString() => $"t{Tick} p{PlayerSlot} #{Sequence} k{Kind}({Arg0},{Arg1})";
    }
}
