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
            value != null && Regex.IsMatch(value, @"\A" + pattern + @"\z")
                ? value
                : throw new ArgumentException("Invalid layout field: " + value);
    }

    public sealed class LayoutCondition
    {
        public const string WeatherRainId = "weather.rain";

        public string Id { get; }
        public int? Intensity { get; }
        public string? SlotId { get; }

        private LayoutCondition(string id, int? intensity, string? slotId)
        {
            Id = id;
            Intensity = intensity;
            SlotId = slotId;
        }

        public static LayoutCondition WeatherRain(int intensity) =>
            new LayoutCondition(WeatherRainId, intensity, null);

        public static LayoutCondition Countermeasure(string id, string slotId) =>
            new LayoutCondition(
                SlotPlacement.Require(id, @"countermeasure\.[a-z0-9_]+"),
                null,
                SlotPlacement.Require(slotId, @"[a-z0-9_]+"));
    }

    public sealed class LayoutDescriptor
    {
        public const string GeneratorVersion = "levelgen_v1";
        public ulong RunSeed { get; }
        public string StageId { get; }
        public string ContentVersion { get; }
        public string GenerationContextHash { get; }
        public IReadOnlyList<SlotPlacement> Slots { get; }
        public IReadOnlyList<LayoutCondition> Conditions { get; }
        public int? RainIntensity { get; }

        internal LayoutDescriptor(ulong seed, string stage, string version, string context, SlotPlacement[] slots,
            int? rain, IEnumerable<LayoutCondition>? conditions = null)
        {
            RunSeed = seed;
            StageId = stage;
            ContentVersion = version;
            GenerationContextHash = context;
            Slots = Array.AsReadOnly((SlotPlacement[])slots.Clone());

            var list = new List<LayoutCondition>();
            int? rainFromConditions = null;
            if (conditions != null)
            {
                foreach (LayoutCondition condition in conditions)
                {
                    if (condition == null) throw new ArgumentNullException(nameof(conditions));
                    if (condition.Id == LayoutCondition.WeatherRainId) rainFromConditions = condition.Intensity;
                    list.Add(condition);
                }
            }
            if (rain.HasValue)
            {
                if (rainFromConditions.HasValue && rainFromConditions.Value != rain.Value)
                    throw new ArgumentException("Conflicting weather.rain intensity");
                if (!rainFromConditions.HasValue)
                    list.Add(LayoutCondition.WeatherRain(rain.Value));
            }
            list.Sort((a, b) => string.CompareOrdinal(a.Id, b.Id));
            for (int i = 1; i < list.Count; i++)
                if (string.Equals(list[i - 1].Id, list[i].Id, StringComparison.Ordinal))
                    throw new ArgumentException("Duplicate layout condition " + list[i].Id);
            Conditions = Array.AsReadOnly(list.ToArray());
            RainIntensity = rain ?? rainFromConditions;
        }

        // A guest consumes the host's ordered placements without running the generator.
        public static LayoutDescriptor FromPlacements(ulong seed, string stage, string version, string context,
            SlotPlacement[] slots, int? rain) =>
            FromPlacements(seed, stage, version, context, slots, rain, null);

        public static LayoutDescriptor FromPlacements(ulong seed, string stage, string version, string context,
            SlotPlacement[] slots, int? rain, IEnumerable<LayoutCondition>? conditions)
        {
            SlotPlacement.Require(stage, @"stage(\.[a-z0-9_]+)+");
            SlotPlacement.Require(version, "[0-9a-f]{64}");
            SlotPlacement.Require(context, "[0-9a-f]{64}");
            if (slots == null) throw new ArgumentNullException(nameof(slots));
            if (slots.Length == 0) throw new ArgumentException("Missing slots");
            for (int i = 0; i < slots.Length; ++i)
            {
                if (slots[i] == null) throw new ArgumentNullException(nameof(slots));
                if (i > 0 && string.CompareOrdinal(slots[i - 1].SlotId, slots[i].SlotId) >= 0)
                    throw new ArgumentException("Expected unique slots in canonical order");
            }
            return new LayoutDescriptor(seed, stage, version, context, slots, rain, conditions);
        }

        public byte[] CanonicalBytes()
        {
            var json = new StringBuilder("{\"conditions\":[");
            for (int i = 0; i < Conditions.Count; i++)
            {
                if (i > 0) json.Append(',');
                LayoutCondition condition = Conditions[i];
                json.Append("{\"id\":\"").Append(condition.Id).Append("\",\"params\":{");
                if (condition.Id == LayoutCondition.WeatherRainId)
                    json.Append("\"intensity\":").Append(condition.Intensity!.Value.ToString(CultureInfo.InvariantCulture));
                else
                    json.Append("\"slotId\":\"").Append(condition.SlotId).Append('"');
                json.Append("}}");
            }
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
