#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using Newtonsoft.Json.Linq;
using Sim.Core;

namespace Pig.Presentation.Sequences
{
    /// <summary>One step of a death clip (deathclip.v1, tools/anim/deathclip/deathclip.schema.json).</summary>
    public sealed class DeathClipStep
    {
        public int Index { get; internal set; }
        public double T { get; internal set; }
        public string Type { get; internal set; } = "";
        public double Dur { get; internal set; }
        public double TimeScale { get; internal set; } = 1.0;
        public string? Id { get; internal set; }
        public string? Key { get; internal set; }
        public string? Set { get; internal set; }
        public string? Gore { get; internal set; }

        /// <summary>Squash curve: pairs (seconds from step start, vertical scale).</summary>
        public IReadOnlyList<(double t, double v)> Curve { get; internal set; } = Array.Empty<(double, double)>();

        public double End => T + Dur;
    }

    /// <summary>
    /// DeathClipSpec v1 read from content/deathclips/&lt;cause&gt;.&lt;gore_level&gt;.json. Presentation data only:
    /// the cause comes from the Sim.Core DeathCause enum (ADR-003), the clip never feeds back into the sim.
    /// </summary>
    public sealed class DeathClipSpec
    {
        public const string SchemaId = "deathclip.v1";

        public string Id { get; private set; } = "";
        public string CauseId { get; private set; } = "";
        public DeathCause Cause { get; private set; }
        public string GoreLevel { get; private set; } = "";
        public double DurationS { get; private set; }
        public bool Skippable { get; private set; }
        public string? Finale { get; private set; }
        public int Seed { get; private set; }
        public string CameraPreset { get; private set; } = "";

        /// <summary>Camera offset in spec axes (x right, y forward, z up; Blender convention of the clip sources).</summary>
        public double[] CameraOffset { get; private set; } = { 0, 0, 0 };

        public double FovDeg { get; private set; } = 45;
        public string VictimMode { get; private set; } = "";

        /// <summary>Clip id, baked ragdoll id or pose id, depending on <see cref="VictimMode"/>.</summary>
        public string VictimRef { get; private set; } = "";

        public string CoopVisibility { get; private set; } = "";
        public IReadOnlyList<DeathClipStep> Steps { get; private set; } = Array.Empty<DeathClipStep>();

        public static DeathClipSpec Parse(string json)
        {
            var o = JObject.Parse(json);
            var schema = Str(o, "schema");
            if (schema != SchemaId) throw new FormatException($"schema must be {SchemaId}, got '{schema}'");

            var spec = new DeathClipSpec
            {
                Id = Req(o, "id"),
                CauseId = Req(o, "cause"),
                GoreLevel = Req(o, "gore_level"),
                DurationS = Num(o, "duration_s") ?? throw new FormatException("duration_s missing"),
                Skippable = o.Value<bool?>("skippable") ?? false,
                Finale = Str(o, "finale"),
                Seed = o.Value<int?>("seed") ?? 0,
                CoopVisibility = Str(o, "coop_visibility") ?? "",
            };

            if (!DeathCauses.TryParse(spec.CauseId, out var cause))
                throw new FormatException($"cause '{spec.CauseId}' is not a Sim.Core DeathCause");
            spec.Cause = cause;
            if (spec.Id != spec.CauseId + "." + spec.GoreLevel)
                throw new FormatException($"id '{spec.Id}' must be <cause>.<gore_level>");

            var cam = o["camera"] as JObject ?? throw new FormatException("camera missing");
            spec.CameraPreset = Req(cam, "preset");
            spec.FovDeg = Num(cam, "fov_deg") ?? 45;
            if (cam["offset_m"] is JArray off && off.Count == 3)
                spec.CameraOffset = new[] { off[0].Value<double>(), off[1].Value<double>(), off[2].Value<double>() };

            var victim = o["victim"] as JObject ?? throw new FormatException("victim missing");
            spec.VictimMode = Req(victim, "mode");
            spec.VictimRef = spec.VictimMode switch
            {
                "clip" => Req(victim, "clip"),
                "baked_ragdoll" => Req(victim, "ragdoll"),
                "pose" => Req(victim, "pose"),
                _ => throw new FormatException($"victim.mode '{spec.VictimMode}' is unknown"),
            };

            var steps = new List<DeathClipStep>();
            if (o["steps"] is not JArray arr) throw new FormatException("steps missing");
            for (int i = 0; i < arr.Count; i++)
            {
                if (arr[i] is not JObject s) throw new FormatException($"steps[{i}] is not an object");
                var step = new DeathClipStep
                {
                    Index = i,
                    T = Num(s, "t") ?? throw new FormatException($"steps[{i}].t missing"),
                    Type = Req(s, "type"),
                    Dur = Num(s, "dur") ?? 0,
                    TimeScale = Num(s, "time_scale") ?? 1.0,
                    Id = Str(s, "id"),
                    Key = Str(s, "key"),
                    Set = Str(s, "set"),
                    Gore = Str(s, "gore"),
                };
                if (s["curve"] is JArray curve)
                {
                    var points = new List<(double, double)>();
                    foreach (var p in curve)
                        if (p is JArray pair && pair.Count == 2)
                            points.Add((pair[0].Value<double>(), pair[1].Value<double>()));
                    step.Curve = points;
                }
                steps.Add(step);
            }

            // Stable order: by time, then by position in the file (same frame events keep authoring order).
            steps.Sort((a, b) => a.T != b.T ? a.T.CompareTo(b.T) : a.Index.CompareTo(b.Index));
            spec.Steps = steps;
            return spec;
        }

        private static string Req(JObject o, string name) =>
            Str(o, name) ?? throw new FormatException($"{name} missing");

        private static string? Str(JObject o, string name) =>
            o.TryGetValue(name, out var v) && v.Type == JTokenType.String ? (string?)v : null;

        private static double? Num(JObject o, string name)
        {
            if (!o.TryGetValue(name, out var v)) return null;
            if (v.Type == JTokenType.Integer || v.Type == JTokenType.Float) return v.Value<double>();
            if (v.Type == JTokenType.String &&
                double.TryParse((string?)v, NumberStyles.Float, CultureInfo.InvariantCulture, out var d)) return d;
            return null;
        }
    }
}
