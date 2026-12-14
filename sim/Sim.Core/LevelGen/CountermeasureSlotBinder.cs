using System;
using System.Collections.Generic;
using System.Linq;

namespace Sim.Core.LevelGen
{
    /// <summary>Bind a stage's compatible placements and catalog to the ledger snapshot for one run.</summary>
    public sealed class CountermeasureSlotBinder
    {
        private readonly LayoutGenerator _generator;
        private readonly SlotPlacement[] _reserve;
        private readonly SlotPlacement? _reserveMarker;
        public IReadOnlyList<SlotPlacement> Candidates { get; }

        public CountermeasureSlotBinder(string stageId, string contentVersion,
            IEnumerable<SlotPlacement> placements, IEnumerable<SlotPlacement> reserve,
            IReadOnlyList<ActiveCountermeasure> active,
            IEnumerable<(string Id, string ModuleId, string VariationId, string ReplacementVariationId)> catalog)
        {
            if (active.Count > FarmMemoryLedger.M3MaxActiveCountermeasures)
                throw new ArgumentException("Too many active countermeasures for M3.", nameof(active));

            var entries = catalog.ToDictionary(e => e.Id, StringComparer.Ordinal);
            var excluded = new HashSet<(string, string)>(entries.Values.Select(e => (e.ModuleId, e.ReplacementVariationId)));
            var pool = placements.ToArray();
            var choices = pool.Where(p => !excluded.Contains((p.ModuleId, p.VariationId))).ToList();
            _reserve = reserve.OrderBy(p => p.SlotId, StringComparer.Ordinal).ToArray();
            // Validate the original reserve against the base pool before narrowing any slot.
            _generator = new LayoutGenerator(stageId, contentVersion, choices, _reserve);
            Candidates = choices.AsReadOnly();
            if (active.Count == 0) return;

            if (!entries.TryGetValue(active[0].Id, out var entry))
                throw new ArgumentException("Unknown active countermeasure.", nameof(active));
            var target = choices.Single(p => p.ModuleId == entry.ModuleId && p.VariationId == entry.VariationId);
            var replacement = pool.Single(p => p.SlotId == target.SlotId && p.Rotation == target.Rotation &&
                p.ModuleId == entry.ModuleId && p.VariationId == entry.ReplacementVariationId);
            choices.RemoveAll(p => p.SlotId == target.SlotId);
            choices.Add(replacement);

            // LayoutGenerator requires reserve values to belong to the narrowed pool.
            // Its snapshots retain placement references, so a distinct, value-equivalent
            // placement identifies the fallback before Generate returns UsedReserve.
            _reserveMarker = new SlotPlacement(target.SlotId, target.ModuleId, replacement.VariationId, target.Rotation);
            var boundReserve = _reserve.Select(p => p.SlotId == target.SlotId ? _reserveMarker : p);
            _generator = new LayoutGenerator(stageId, contentVersion, Candidates, boundReserve);
        }

        public (LayoutDescriptor Layout, int Attempts, bool UsedReserve, RunFlowInput Input) Generate(
            ulong seed, string contextHash, Func<LayoutDescriptor, LayoutRejection?> validate, int? rainIntensity = null)
        {
            LayoutDescriptor? fallback = null;
            LayoutRejection? Validate(LayoutDescriptor layout)
            {
                if (_reserveMarker == null || !layout.Slots.Any(p => ReferenceEquals(p, _reserveMarker)))
                    return validate(layout);

                fallback = new LayoutDescriptor(seed, layout.StageId, layout.ContentVersion, contextHash, _reserve, rainIntensity);
                return validate(fallback);
            }

            var result = _generator.Generate(seed, contextHash, Validate, rainIntensity);
            var input = result.UsedReserve ? RunFlowInput.ReserveWithoutCountermeasure() : RunFlowInput.LayoutAccepted();
            return (fallback ?? result.Layout, result.Attempts, result.UsedReserve, input);
        }
    }
}
