using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;

namespace Sim.Core.LevelGen
{
    // Schema-restricted strings can be written directly into canonical JSON (no escapes).
    public sealed class SlotPlacement
    {
        public string SlotId { get; }
        public string ModuleId { get; }
        public string VariationId { get; }
        public int Rotation { get; }

        public SlotPlacement(string slotId, string moduleId, string variationId, int rotation)
        {
            SlotId = Require(slotId, @"[a-z0-9_]+");
            ModuleId = Require(moduleId, @"module(\.[a-z0-9_]+)+");
            VariationId = Require(variationId, @"[a-z0-9_]+");
            Rotation = rotation >= 0 && rotation <= 3 ? rotation : throw new ArgumentOutOfRangeException(nameof(rotation));
        }

        internal static string Require(string value, string pattern) =>
            Regex.IsMatch(value, @"\A" + pattern + @"\z") ? value : throw new ArgumentException("Invalid layout field: " + value);
    }

    public sealed class LayoutDescriptor
    {
        public const string GeneratorVersion = "levelgen_v1";
        public ulong RunSeed { get; }
        public string StageId { get; }
        public string ContentVersion { get; }
        public string GenerationContextHash { get; }
        public IReadOnlyList<SlotPlacement> Slots { get; }
        public int? RainIntensity { get; }

        internal LayoutDescriptor(ulong seed, string stage, string version, string context, SlotPlacement[] slots, int? rain)
        {
            RunSeed = seed;
            StageId = stage;
            ContentVersion = version;
            GenerationContextHash = context;
            Slots = Array.AsReadOnly((SlotPlacement[])slots.Clone());
            RainIntensity = rain;
        }

        // A guest consumes the host's ordered placements without running the generator.
        public static LayoutDescriptor FromPlacements(ulong seed, string stage, string version, string context,
            SlotPlacement[] slots, int? rain)
        {
            SlotPlacement.Require(stage, @"stage(\.[a-z0-9_]+)+");
            SlotPlacement.Require(version, "[0-9a-f]{64}");
            SlotPlacement.Require(context, "[0-9a-f]{64}");
            if (slots.Length == 0) throw new ArgumentException("Missing slots");
            for (int i = 1; i < slots.Length; ++i)
                if (string.CompareOrdinal(slots[i - 1].SlotId, slots[i].SlotId) >= 0)
                    throw new ArgumentException("Expected unique slots in canonical order");
            return new LayoutDescriptor(seed, stage, version, context, slots, rain);
        }

        public byte[] CanonicalBytes()
        {
            var json = new StringBuilder("{\"conditions\":[");
            if (RainIntensity.HasValue)
                json.Append("{\"id\":\"weather.rain\",\"params\":{\"intensity\":")
                    .Append(RainIntensity.Value.ToString(CultureInfo.InvariantCulture)).Append("}}");
            json.Append("],\"contentVersion\":\"").Append(ContentVersion)
                .Append("\",\"generationContextHash\":\"").Append(GenerationContextHash)
                .Append("\",\"generatorVersion\":\"").Append(GeneratorVersion)
                .Append("\",\"runSeed\":\"").Append(RunSeed.ToString(CultureInfo.InvariantCulture))
                .Append("\",\"schemaVersion\":1,\"slots\":[");
            for (int i = 0; i < Slots.Count; i++)
            {
                var slot = Slots[i];
                if (i > 0) json.Append(',');
                json.Append("{\"moduleId\":\"").Append(slot.ModuleId)
                    .Append("\",\"rotation\":").Append(slot.Rotation.ToString(CultureInfo.InvariantCulture))
                    .Append(",\"slotId\":\"").Append(slot.SlotId)
                    .Append("\",\"variationId\":\"").Append(slot.VariationId).Append("\"}");
            }
            return Encoding.UTF8.GetBytes(json.Append("],\"stageId\":\"").Append(StageId).Append("\"}").ToString());
        }
    }
}
