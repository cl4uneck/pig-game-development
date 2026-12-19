namespace Sim.Core
{
    /// <summary>One pig's single mouth-carried item (R6). The host owns the slot.</summary>
    public sealed class MouthItemSlot
    {
        /// <summary>The carried item's opaque ID, or null when empty.</summary>
        public string? ItemId { get; private set; }
        public bool IsEmpty => ItemId == null;

        /// <summary>Rejects blank IDs and occupied slots without changing the carried item.</summary>
        public bool TryTake(string? itemId)
        {
            if (!IsEmpty || string.IsNullOrWhiteSpace(itemId)) return false;

            ItemId = itemId;
            return true;
        }

        /// <summary>Empties the slot and returns its item once; an empty slot returns false and null.</summary>
        public bool TryRelease(out string? itemId)
        {
            itemId = ItemId;
            if (IsEmpty) return false;

            ItemId = null;
            return true;
        }
    }
}
