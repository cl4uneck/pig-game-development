using System;
using System.Collections.Generic;

namespace Sim.Core
{
    public enum PrologueCordState
    {
        Unregistered = 0,
        Tethered = 1,
        Free = 2,
    }

    /// <summary>Host-confirmed action aimed at a cord. Only Tug and Bite release it (R1).</summary>
    public enum PrologueCordAction
    {
        Tug = 0,
        Bite = 1,
        /// <summary>A snout exercise contact: confirmed, but never a release action.</summary>
        Snout = 2,
    }

    /// <summary>The free player's one R2 choice about a tethered NPC sibling.</summary>
    public enum PrologueSiblingChoice
    {
        None = 0,
        Helped = 1,
        Left = 2,
    }

    /// <summary>
    /// Host model of the prologue cord (prologue card R1, R2). The host registers each pig's actual
    /// cord state and passes only confirmed actions; contact parameters stay with the caller.
    /// A tethered pig has no access to the feeding place until it is released. Every pig that becomes
    /// free, including one that starts free, is reported to the freedom callback exactly once.
    /// No RNG: the same command sequence gives the same state.
    /// </summary>
    public sealed class PrologueCord
    {
        private readonly Action<int> _confirmFreed;
        private readonly SortedDictionary<int, PrologueCordState> _stateByPig =
            new SortedDictionary<int, PrologueCordState>();
        private readonly SortedDictionary<int, PrologueSiblingChoice> _choiceByHelper =
            new SortedDictionary<int, PrologueSiblingChoice>();

        /// <param name="layoutId">Accepted stage 1 layout. The cord never changes it (R2).</param>
        /// <param name="confirmFreed">Receives each freed pig once, e.g. PrologueReadiness.ConfirmFreed.</param>
        public PrologueCord(string layoutId, Action<int> confirmFreed)
        {
            if (string.IsNullOrWhiteSpace(layoutId))
                throw new ArgumentException("Layout ID must not be blank.", nameof(layoutId));
            LayoutId = layoutId;
            _confirmFreed = confirmFreed ?? throw new ArgumentNullException(nameof(confirmFreed));
        }

        public PrologueCord(string layoutId, PrologueReadiness readiness)
            : this(layoutId, (readiness ?? throw new ArgumentNullException(nameof(readiness))).ConfirmFreed)
        {
        }

        public string LayoutId { get; }

        /// <summary>
        /// Registers the pig's actual cord state once. A pig that starts free skips the tether and is
        /// confirmed free immediately. A repeated registration returns false and changes nothing.
        /// </summary>
        public bool Register(int pigId, bool startsTethered)
        {
            if (_stateByPig.ContainsKey(pigId)) return false;

            if (startsTethered)
            {
                _stateByPig.Add(pigId, PrologueCordState.Tethered);
            }
            else
            {
                _stateByPig.Add(pigId, PrologueCordState.Free);
                _confirmFreed(pigId);
            }
            return true;
        }

        public PrologueCordState GetState(int pigId) =>
            _stateByPig.TryGetValue(pigId, out PrologueCordState state) ? state : PrologueCordState.Unregistered;

        /// <summary>Only a registered free pig may reach the feeding place; the place is shared.</summary>
        public bool HasFeedingAccess(int pigId) => GetState(pigId) == PrologueCordState.Free;

        /// <summary>
        /// Releases a tethered pig by its own confirmed tug or bite. An invalid action, an unregistered
        /// pig or a pig that is already free returns false and changes nothing.
        /// </summary>
        public bool TryRelease(int pigId, PrologueCordAction action)
        {
            if (!IsReleaseAction(action) || GetState(pigId) != PrologueCordState.Tethered) return false;

            Free(pigId);
            return true;
        }

        /// <summary>
        /// R2 help branch: a free pig that has not chosen yet releases another tethered pig by a
        /// confirmed tug or bite. The sibling gets access to the same feeding place.
        /// </summary>
        public bool TryHelpSibling(int helperPigId, int siblingPigId, PrologueCordAction action)
        {
            if (!IsReleaseAction(action) || !CanChoose(helperPigId, siblingPigId) ||
                GetState(siblingPigId) != PrologueCordState.Tethered)
                return false;

            _choiceByHelper.Add(helperPigId, PrologueSiblingChoice.Helped);
            Free(siblingPigId);
            return true;
        }

        /// <summary>
        /// R2 leave branch: a free pig that has not chosen yet goes on to the feeding place. The
        /// sibling's cord state is not changed by this choice.
        /// </summary>
        public bool TryLeaveSibling(int helperPigId, int siblingPigId)
        {
            if (!CanChoose(helperPigId, siblingPigId)) return false;

            _choiceByHelper.Add(helperPigId, PrologueSiblingChoice.Left);
            return true;
        }

        public PrologueSiblingChoice GetSiblingChoice(int helperPigId) =>
            _choiceByHelper.TryGetValue(helperPigId, out PrologueSiblingChoice choice)
                ? choice
                : PrologueSiblingChoice.None;

        /// <summary>Stable FNV-1a hash of layout, cord states and choices in pig ID order.</summary>
        public ulong ComputeStateHash()
        {
            ulong h = StableHash.Fnv1a64(LayoutId);
            h = Fold(h, (ulong)_stateByPig.Count);
            foreach (KeyValuePair<int, PrologueCordState> entry in _stateByPig)
            {
                h = Fold(h, (ulong)(uint)entry.Key);
                h = Fold(h, (ulong)entry.Value);
            }
            h = Fold(h, (ulong)_choiceByHelper.Count);
            foreach (KeyValuePair<int, PrologueSiblingChoice> entry in _choiceByHelper)
            {
                h = Fold(h, (ulong)(uint)entry.Key);
                h = Fold(h, (ulong)entry.Value);
            }
            return h;
        }

        private static bool IsReleaseAction(PrologueCordAction action) =>
            action == PrologueCordAction.Tug || action == PrologueCordAction.Bite;

        private bool CanChoose(int helperPigId, int siblingPigId) =>
            helperPigId != siblingPigId &&
            GetState(helperPigId) == PrologueCordState.Free &&
            GetState(siblingPigId) != PrologueCordState.Unregistered &&
            !_choiceByHelper.ContainsKey(helperPigId);

        private void Free(int pigId)
        {
            _stateByPig[pigId] = PrologueCordState.Free;
            _confirmFreed(pigId);
        }

        private static ulong Fold(ulong hash, ulong value)
        {
            Span<byte> buf = stackalloc byte[8];
            for (int i = 0; i < 8; i++) buf[i] = (byte)(value >> (8 * i));
            return StableHash.Fnv1a64(buf, hash);
        }
    }
}
