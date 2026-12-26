using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using Sim.Core.Snapshot;
using Sim.Core.Validator;

namespace Sim.Core.LevelGen
{
    /// <summary>Bind a stage's compatible placements and catalog to the ledger snapshot for one run.</summary>
    public sealed class CountermeasureSlotBinder
    {
        private readonly LayoutGenerator _generator;
        private readonly SlotPlacement[] _reserve;
        private readonly SlotPlacement? _reserveMarker;
        private readonly LayoutCondition? _appliedCondition;
        public IReadOnlyList<SlotPlacement> Candidates { get; }

        public string? MissingTargetId { get; }

        /// <summary>
        /// Q4: bind to an already drawn base layout using only the actual litter's pre-effect paths.
        /// The caller validates substitutions and the fallback with the full profile matrix.
        /// Diagnostics travel with the result, outside the canonical layout and applied history.
        /// </summary>
        public static (LayoutDescriptor Layout, string? AppliedId, IReadOnlyList<string> MissingTargetIds,
            RunFlowInput Input, RunCountermeasureSnapshot Snapshot)
            ApplyForLitter(LayoutDescriptor baseline, FarmMemoryLedger ledger,
                IEnumerable<(CountermeasureRule Rule, string ModuleId, string VariationId,
                    IReadOnlyList<string> PassageEdgeIds, string ReplacementVariationId)> stageCatalog,
                SkeletonDef skeleton, IEnumerable<ModuleDef> modules, ValidationContext litter,
                Func<LayoutDescriptor, LayoutRejection?> validate)
        {
            var catalog = stageCatalog.ToArray();
            var candidates = ledger.M3CandidatesForNextRun(catalog.Select(entry => entry.Rule));
            return Bind(baseline, new RunCountermeasureSnapshot(ledger.NextRunOrdinal), candidates, catalog,
                skeleton, modules, litter, validate);
        }

        public static (LayoutDescriptor Layout, string? AppliedId, IReadOnlyList<string> MissingTargetIds,
            RunFlowInput Input, RunCountermeasureSnapshot Snapshot)
            ReplayForLitter(LayoutDescriptor baseline, RunCountermeasureSnapshot snapshot,
                IEnumerable<(CountermeasureRule Rule, string ModuleId, string VariationId,
                    IReadOnlyList<string> PassageEdgeIds, string ReplacementVariationId)> stageCatalog,
                SkeletonDef skeleton, IEnumerable<ModuleDef> modules, ValidationContext litter,
                Func<LayoutDescriptor, LayoutRejection?> validate)
        {
            var candidates = snapshot.Active is ActiveCountermeasure active
                ? new[] { active } : Array.Empty<ActiveCountermeasure>();
            return Bind(baseline, snapshot, candidates, stageCatalog, skeleton, modules, litter, validate);
        }

        private static (LayoutDescriptor Layout, string? AppliedId, IReadOnlyList<string> MissingTargetIds,
            RunFlowInput Input, RunCountermeasureSnapshot Snapshot)
            Bind(LayoutDescriptor baseline, RunCountermeasureSnapshot initial, IEnumerable<ActiveCountermeasure> candidates,
                IEnumerable<(CountermeasureRule Rule, string ModuleId, string VariationId,
                    IReadOnlyList<string> PassageEdgeIds, string ReplacementVariationId)> stageCatalog,
                SkeletonDef skeleton, IEnumerable<ModuleDef> modules, ValidationContext litter,
                Func<LayoutDescriptor, LayoutRejection?> validate)
        {
            if (litter.Profiles.Count != 1)
                throw new ArgumentException("Supply only the current litter profile.", nameof(litter));

            LayoutDescriptor WithContext(RunCountermeasureSnapshot snapshot, IEnumerable<SlotPlacement> slots,
                LayoutCondition? condition) =>
                new LayoutDescriptor(baseline.RunSeed, baseline.StageId, baseline.ContentVersion,
                    ContextHash(baseline.GenerationContextHash, litter, snapshot), slots.ToArray(), baseline.RainIntensity,
                    condition == null
                        ? baseline.Conditions
                        : baseline.Conditions.Where(c => c.Id != condition.Id).Append(condition));

            var entries = stageCatalog.ToDictionary(e => e.Rule.Id, StringComparer.Ordinal);
            var missing = new List<string>();
            HashSet<string>? reachable = null;
            string? rejection = null;
            foreach (var measure in candidates)
            {
                if (!entries.TryGetValue(measure.Id, out var entry))
                {
                    missing.Add(measure.Id);
                    continue;
                }
                var targets = baseline.Slots.Where(p => p.ModuleId == entry.ModuleId && p.VariationId == entry.VariationId)
                    .OrderBy(p => p.SlotId, StringComparer.Ordinal).ToArray();
                if (targets.Length == 0)
                {
                    missing.Add(measure.Id);
                    continue;
                }

                reachable ??= ReachableEdges(baseline, skeleton, modules, litter);
                foreach (var target in targets)
                {
                    if (!entry.PassageEdgeIds.Any(edge => reachable.Contains(target.SlotId + "/" + edge))) continue;
                    var replacement = new SlotPlacement(target.SlotId, target.ModuleId, entry.ReplacementVariationId, target.Rotation);
                    var snapshot = new RunCountermeasureSnapshot(initial.RunOrdinal, measure);
                    var layout = WithContext(snapshot, baseline.Slots.Select(p => p == target ? replacement : p),
                        LayoutCondition.Countermeasure(measure.Id, target.SlotId));
                    var failure = validate(layout);
                    if (failure == null)
                        return (layout, measure.Id, missing.AsReadOnly(), RunFlowInput.LayoutAccepted(), snapshot);
                    rejection = failure.Reason;
                }
                // One selected measure per run. Exhaust its slots, then fall back without another measure.
                if (rejection != null) break;
            }

            var fallback = WithContext(initial, baseline.Slots, null);
            var fallbackFailure = validate(fallback);
            if (fallbackFailure != null)
                throw new LayoutGenerationException(baseline.RunSeed, rejection ?? "No applicable countermeasure", fallbackFailure.Reason);
            return (fallback, null, missing.AsReadOnly(), RunFlowInput.ReserveWithoutCountermeasure(), initial);
        }

        private static string ContextHash(string baseHash, ValidationContext litter, RunCountermeasureSnapshot snapshot)
        {
            using var stream = new MemoryStream();
            using var writer = new BinaryWriter(stream, SnapshotRules.Utf8, leaveOpen: true);
            void WriteSet(IEnumerable<string> values)
            {
                var sorted = new SortedSet<string>(values, StringComparer.Ordinal);
                writer.Write(sorted.Count);
                foreach (var value in sorted) writer.Write(value);
            }

            var profile = litter.Profiles[0];
            writer.Write(RunCountermeasureSnapshot.SectionKey);
            writer.Write(baseHash);
            writer.Write(profile.Id);
            writer.Write(profile.SizeClass);
            writer.Write(profile.WidthMm);
            writer.Write(profile.HeightMm);
            WriteSet(profile.PermissionTags);
            WriteSet(litter.ClosedEdges);
            WriteSet(litter.BlockedTags);
            snapshot.WriteCanonical(writer);
            writer.Flush();
            using var sha = SHA256.Create();
            return BitConverter.ToString(sha.ComputeHash(stream.ToArray())).Replace("-", "").ToLowerInvariant();
        }

        private static LayoutDescriptor WithSlots(LayoutDescriptor layout, IEnumerable<SlotPlacement> slots) =>
            new LayoutDescriptor(layout.RunSeed, layout.StageId, layout.ContentVersion, layout.GenerationContextHash,
                slots.ToArray(), layout.RainIntensity);

        // L1 reports reachable route names, not individual edges. Give each placed edge its own
        // route in a private projection so a shared route name or a second gap cannot vouch for it.
        // Only the path witnesses are used here. Full L1 acceptance uses the original definitions.
        private static HashSet<string> ReachableEdges(LayoutDescriptor layout, SkeletonDef skeleton,
            IEnumerable<ModuleDef> modules, ValidationContext litter)
        {
            var definitions = modules.ToDictionary(m => m.Id, StringComparer.Ordinal);
            var projected = new List<ModuleDef>();
            foreach (var group in layout.Slots.GroupBy(p => p.ModuleId))
            {
                var module = definitions[group.Key];
                var variations = new List<VariationDef>();
                foreach (var slot in group)
                {
                    var v = module.Variations.Single(x => x.VariationId == slot.VariationId);
                    var edges = v.Edges.Select(e => new EdgeDef(e.Id, e.From, e.To, e.Requirements,
                        e.ClearanceWidthMm, e.ClearanceHeightMm, new[] { slot.SlotId + "/" + e.Id }));
                    variations.Add(new VariationDef(slot.SlotId, v.AllowedRotations, v.Nodes, edges, v.KeyPoints, v.GuardVisibility));
                }
                projected.Add(new ModuleDef(module.Id, module.FootprintMin, module.FootprintMax, module.Sockets, variations));
            }
            var probe = WithSlots(layout, layout.Slots.Select(p => new SlotPlacement(p.SlotId, p.ModuleId, p.SlotId, p.Rotation)));
            var none = Array.Empty<string>();
            var validator = new LevelValidatorL1(skeleton, projected, new ValidatorRules(0, none, none, none, false));
            var report = validator.Validate(probe, litter);
            return new HashSet<string>(report.Profiles.SelectMany(p => p.OptionalRoutes), StringComparer.Ordinal);
        }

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
            var target = choices.SingleOrDefault(p => p.ModuleId == entry.ModuleId && p.VariationId == entry.VariationId);
            if (target == null)
            {
                MissingTargetId = entry.Id;
                return;
            }
            var replacement = pool.Single(p => p.SlotId == target.SlotId && p.Rotation == target.Rotation &&
                p.ModuleId == entry.ModuleId && p.VariationId == entry.ReplacementVariationId);
            choices.RemoveAll(p => p.SlotId == target.SlotId);
            choices.Add(replacement);

            // LayoutGenerator requires reserve values to belong to the narrowed pool.
            // Its snapshots retain placement references, so a distinct, value-equivalent
            // placement identifies the fallback before Generate returns UsedReserve.
            _reserveMarker = new SlotPlacement(target.SlotId, target.ModuleId, replacement.VariationId, target.Rotation);
            _appliedCondition = LayoutCondition.Countermeasure(entry.Id, target.SlotId);
            var boundReserve = _reserve.Select(p => p.SlotId == target.SlotId ? _reserveMarker : p);
            _generator = new LayoutGenerator(stageId, contentVersion, Candidates, boundReserve);
        }

        public (LayoutDescriptor Layout, int Attempts, bool UsedReserve, RunFlowInput Input) Generate(
            ulong seed, string contextHash, Func<LayoutDescriptor, LayoutRejection?> validate, int? rainIntensity = null)
        {
            LayoutDescriptor? fallback = null;
            LayoutDescriptor? applied = null;
            LayoutRejection? Validate(LayoutDescriptor layout)
            {
                if (_reserveMarker != null && layout.Slots.Any(p => ReferenceEquals(p, _reserveMarker)))
                {
                    fallback = new LayoutDescriptor(seed, layout.StageId, layout.ContentVersion, contextHash, _reserve, rainIntensity);
                    return validate(fallback);
                }

                if (_appliedCondition == null) return validate(layout);
                applied = new LayoutDescriptor(seed, layout.StageId, layout.ContentVersion, contextHash,
                    layout.Slots.ToArray(), rainIntensity, new[] { _appliedCondition });
                return validate(applied);
            }

            var result = _generator.Generate(seed, contextHash, Validate, rainIntensity);
            var input = result.UsedReserve || MissingTargetId != null
                ? RunFlowInput.ReserveWithoutCountermeasure() : RunFlowInput.LayoutAccepted();
            return (fallback ?? applied ?? result.Layout, result.Attempts, result.UsedReserve, input);
        }
    }
}
