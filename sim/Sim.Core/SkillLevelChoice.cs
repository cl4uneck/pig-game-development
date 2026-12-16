using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Host-side, run-local manual skill choices (R21). The caller supplies eligible
    /// levels and options; this rule does not calculate weight thresholds or NPC skills.
    /// </summary>
    public sealed class SkillLevelChoice
    {
        private readonly Dictionary<int, HashSet<string>> _catalog = new Dictionary<int, HashSet<string>>();
        private readonly Dictionary<string, Dictionary<int, string>> _choices =
            new Dictionary<string, Dictionary<int, string>>(StringComparer.Ordinal);

        /// <summary>Copies a catalog of positive level IDs and non-empty, unique option IDs per level.</summary>
        public SkillLevelChoice(IReadOnlyDictionary<int, IReadOnlyList<string>> catalog)
        {
            if (catalog == null) throw new ArgumentNullException(nameof(catalog));
            foreach (var level in catalog)
            {
                if (level.Key <= 0 || level.Value == null || level.Value.Count == 0)
                    throw new ArgumentException("Each positive level must have skill options.", nameof(catalog));

                var options = new HashSet<string>(StringComparer.Ordinal);
                foreach (string id in level.Value)
                {
                    if (string.IsNullOrWhiteSpace(id) || !options.Add(id))
                        throw new ArgumentException("Skill IDs must be non-empty and unique within a level.", nameof(catalog));
                }

                _catalog.Add(level.Key, options);
            }
        }

        /// <summary>
        /// Returns true only for a newly committed choice: the caller may grant a skill once.
        /// Repeated, conflicting and unknown choices return false without changing state.
        /// Pig and skill IDs are case-sensitive; the host supplies a stable pig identity.
        /// </summary>
        public bool TryChoose(string? pigId, int level, string? skillId)
        {
            if (string.IsNullOrWhiteSpace(pigId) || string.IsNullOrWhiteSpace(skillId)
                || !_catalog.TryGetValue(level, out var options) || !options.Contains(skillId))
                return false;

            if (!_choices.TryGetValue(pigId, out var levels))
            {
                levels = new Dictionary<int, string>();
                _choices.Add(pigId, levels);
            }

            if (levels.ContainsKey(level)) return false;
            levels.Add(level, skillId);
            return true;
        }

        /// <summary>Reads a committed choice without reserving a level. Missing choices return null.</summary>
        public bool TryGetChoice(string? pigId, int level, out string? skillId)
        {
            skillId = null;
            return !string.IsNullOrWhiteSpace(pigId)
                && _choices.TryGetValue(pigId, out var levels)
                && levels.TryGetValue(level, out skillId);
        }
    }
}
