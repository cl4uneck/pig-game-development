using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using Sim.Core.LevelGen;

namespace Sim.Core.Validator
{
    /// <summary>One validator finding. Slot-scoped issues let the generator redraw only that slot.</summary>
    public sealed class ValidationIssue
    {
        public string Code { get; }
        public string? SlotId { get; }
        public string Subject { get; }
        public string Detail { get; }
        public ValidationIssue(string code, string? slotId, string subject, string detail) =>
            (Code, SlotId, Subject, Detail) = (code, slotId, subject, detail);

        internal static int Compare(ValidationIssue a, ValidationIssue b)
        {
            int c = string.CompareOrdinal(a.Code, b.Code);
            if (c == 0) c = string.CompareOrdinal(a.SlotId ?? "", b.SlotId ?? "");
            if (c == 0) c = string.CompareOrdinal(a.Subject, b.Subject);
            return c != 0 ? c : string.CompareOrdinal(a.Detail, b.Detail);
        }
    }

    public sealed class ProfileRoutes
    {
        public string ProfileId { get; }
        public bool ReachesExit { get; }
        public int? FirstObjectiveMm { get; }
        /// <summary>Routes that count toward guarantees (no unverified conditional edges).</summary>
        public IReadOnlyList<string> MandatoryRoutes { get; }
        /// <summary>Routes usable when conditional edges happen to be open.</summary>
        public IReadOnlyList<string> OptionalRoutes { get; }
        public ProfileRoutes(string id, bool reachesExit, IEnumerable<string> mandatory, IEnumerable<string> optional,
            int? firstObjectiveMm = null)
        {
            FirstObjectiveMm = firstObjectiveMm;
            (ProfileId, ReachesExit) = (id, reachesExit);
            MandatoryRoutes = Array.AsReadOnly(mandatory.OrderBy(r => r, StringComparer.Ordinal).ToArray());
            OptionalRoutes = Array.AsReadOnly(optional.OrderBy(r => r, StringComparer.Ordinal).ToArray());
        }
    }

    /// <summary>Deterministic, machine-readable Validator result for one layout and context.</summary>
    public sealed class ValidationReport
    {
        public const string ValidatorVersion = "validator_l1_v1";
        public string Version { get; }
        public string StageId { get; }
        public ulong RunSeed { get; }
        public string GenerationContextHash { get; }
        public string ContentVersion { get; }
        /// <summary>FNV-1a 64 of the layout's canonical JSON (StableHash), lower-case hex.</summary>
        public string LayoutHash { get; }
        public IReadOnlyList<ValidationIssue> Issues { get; }
        public IReadOnlyList<ProfileRoutes> Profiles { get; }
        public bool Passed => Issues.Count == 0;

        public ValidationReport(LayoutDescriptor layout, IEnumerable<ValidationIssue> issues,
            IEnumerable<ProfileRoutes> profiles, string version = ValidatorVersion)
        {
            Version = version ?? throw new ArgumentNullException(nameof(version));
            StageId = layout.StageId;
            RunSeed = layout.RunSeed;
            GenerationContextHash = layout.GenerationContextHash;
            ContentVersion = layout.ContentVersion;
            LayoutHash = StableHash.Fnv1a64(layout.CanonicalBytes()).ToString("x16", CultureInfo.InvariantCulture);
            var sorted = issues.ToArray();
            Array.Sort(sorted, ValidationIssue.Compare);
            Issues = Array.AsReadOnly(sorted);
            Profiles = Array.AsReadOnly(profiles.OrderBy(p => p.ProfileId, StringComparer.Ordinal).ToArray());
        }

        /// <summary>Null when the layout passed. A slot-scoped issue asks the generator to redraw that slot only.</summary>
        public LayoutRejection? ToRejection()
        {
            if (Passed) return null;
            var slotIssue = Issues.FirstOrDefault(i => i.SlotId != null);
            var first = slotIssue ?? Issues[0];
            return new LayoutRejection(first.Code + ": " + first.Subject, slotIssue?.SlotId);
        }

        /// <summary>Canonical JSON: UTF-8, no whitespace, ordinal key order, sorted arrays.</summary>
        public byte[] CanonicalBytes()
        {
            var json = new StringBuilder("{\"issues\":[");
            for (int i = 0; i < Issues.Count; i++)
            {
                var issue = Issues[i];
                if (i > 0) json.Append(',');
                json.Append("{\"code\":");
                Str(json, issue.Code).Append(",\"detail\":");
                Str(json, issue.Detail).Append(",\"slotId\":");
                if (issue.SlotId == null) json.Append("null"); else Str(json, issue.SlotId);
                json.Append(",\"subject\":");
                Str(json, issue.Subject).Append('}');
            }
            json.Append("],\"layoutHash\":");
            Str(json, LayoutHash).Append(",\"passed\":").Append(Passed ? "true" : "false").Append(",\"profiles\":[");
            for (int i = 0; i < Profiles.Count; i++)
            {
                var profile = Profiles[i];
                if (i > 0) json.Append(',');
                json.Append('{');
                if (profile.FirstObjectiveMm.HasValue)
                    json.Append("\"firstObjectiveMm\":").Append(profile.FirstObjectiveMm.Value.ToString(CultureInfo.InvariantCulture)).Append(',');
                json.Append("\"id\":");
                Str(json, profile.ProfileId).Append(",\"mandatoryRoutes\":");
                Arr(json, profile.MandatoryRoutes).Append(",\"optionalRoutes\":");
                Arr(json, profile.OptionalRoutes).Append(",\"reachesExit\":").Append(profile.ReachesExit ? "true" : "false").Append('}');
            }
            json.Append("],\"runSeed\":");
            Str(json, RunSeed.ToString(CultureInfo.InvariantCulture)).Append(",\"stageId\":");
            Str(json, StageId).Append(",\"validatorVersion\":");
            Str(json, Version).Append('}');
            return Encoding.UTF8.GetBytes(json.ToString());
        }

        private static StringBuilder Arr(StringBuilder json, IReadOnlyList<string> values)
        {
            json.Append('[');
            for (int i = 0; i < values.Count; i++)
            {
                if (i > 0) json.Append(',');
                Str(json, values[i]);
            }
            return json.Append(']');
        }

        private static StringBuilder Str(StringBuilder json, string value)
        {
            json.Append('"');
            foreach (char c in value)
            {
                if (c == '"' || c == '\\') json.Append('\\').Append(c);
                else if (c < 0x20) json.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                else json.Append(c);
            }
            return json.Append('"');
        }
    }
}
