using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using Newtonsoft.Json.Linq;
using Sim.Core;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using UnityEngine;

namespace Pig.LevelValidation
{
    internal sealed class LevelCatalogFixture
    {
        public string ContentDir { get; }
        public string ContentVersion { get; }
        public string GenerationContextHash { get; }
        public string GenerationContextJson { get; }
        public SkeletonDef Skeleton { get; }
        public ModuleDef[] Modules { get; }
        public SlotPlacement[] Reserve { get; }
        public CountermeasureVariant[] Countermeasures { get; }
        public ValidatorRules Rules { get; }
        public ValidationContext Context { get; }
        public LayoutGenerator Generator { get; }
        public LevelValidatorL1 L1 { get; }
        public T0LevelValidator T0Validator { get; }

        public LevelCatalogFixture(string contentDir, string contentVersion, string generationContextHash, string generationContextJson,
            SkeletonDef skeleton, ModuleDef[] modules, SlotPlacement[] reserve, CountermeasureVariant[] countermeasures,
            ValidatorRules rules, ValidationContext context, LayoutGenerator generator)
        {
            ContentDir = contentDir;
            ContentVersion = contentVersion;
            GenerationContextHash = generationContextHash;
            GenerationContextJson = generationContextJson;
            Skeleton = skeleton;
            Modules = modules;
            Reserve = reserve;
            Countermeasures = countermeasures;
            Rules = rules;
            Context = context;
            Generator = generator;
            L1 = new LevelValidatorL1(skeleton, modules, rules);
            T0Validator = new T0LevelValidator(L1, context, countermeasures);
        }
    }

    internal static class LevelContentLoader
    {
        public static LevelCatalogFixture LoadStageOne(int players = 1)
        {
            string content = Path.GetFullPath(Path.Combine(Application.dataPath, "..", "..", "content"));
            if (!Directory.Exists(content))
                throw new DirectoryNotFoundException("content/ directory not found");

            string modulesDir = Path.Combine(content, "data", "modules");
            var skeletonJson = ReadJson(Path.Combine(modulesDir, "stage1.skeleton.json"));
            string stageId = (string)skeletonJson["stageId"];

            var moduleFiles = Directory.GetFiles(modulesDir, "*.module.json")
                .OrderBy(p => p, StringComparer.Ordinal)
                .Select(ReadJson)
                .ToArray();
            var modules = moduleFiles.Select(ToModuleDef).ToArray();
            var skeleton = ToSkeletonDef(skeletonJson);

            var reserveJson = ReadJson(Path.Combine(modulesDir, "stage1-skeleton-example.layout.json"));
            var reserve = reserveJson["slots"].Select(s => new SlotPlacement(
                (string)s["slotId"], (string)s["moduleId"], (string)s["variationId"], (int)s["rotation"])).ToArray();

            string measuresDir = Path.Combine(content, "data", "countermeasures");
            var measures = Directory.Exists(measuresDir)
                ? Directory.GetFiles(measuresDir, "*.json").OrderBy(p => p, StringComparer.Ordinal).Select(ReadJson).ToArray()
                : Array.Empty<JObject>();
            var countermeasures = measures.Select(c => new CountermeasureVariant(
                (string)c["target"]["moduleId"],
                (string)c["target"]["variationId"],
                (string)c["effect"]["replacementVariationId"], (string)c["id"], (string)c["target"]["stageId"])).ToArray();

            string version = ComputeContentVersion(content);
            double Tunable(string group, string name) =>
                (double)ReadJson(Path.Combine(content, "tunables", group, name + ".json"))["value"];

            int WidthMm(string breed) => (int)Math.Round(Tunable("breed", breed + "_capsule_width_m") * 1000.0);
            var profiles = new[]
            {
                new TraversalProfile("breed.large_white", "large", WidthMm("large_white"), 0,
                    new[] { "tag.passage.latch", "tag.passage.soft_ground", "tag.passage.high_threshold" }),
                new TraversalProfile("breed.pot_bellied", "small", WidthMm("pot_bellied"), 0,
                    new[] { "tag.passage.narrow_gap", "tag.passage.soft_ground", "tag.passage.high_threshold" }),
            };
            var rules = new ValidatorRules((int)Tunable("layout", "min_routes_per_breed"),
                new[] { "tag.passage.crowd", "tag.passage.electric_fence" },
                Array.Empty<string>(),
                new[] { "spawn", "exit" },
                true);
            var context = new ValidationContext(profiles);
            string contextJson = Newtonsoft.Json.JsonConvert.SerializeObject(new
            {
                players, stageId, skeletonId = (string)skeletonJson["skeletonId"], contentVersion = version,
                farmMemory = Array.Empty<string>(), conditions = Array.Empty<string>(), context, rules
            });
            string contextHash = Sha256Hex(Encoding.UTF8.GetBytes(contextJson));

            var skeletonSlots = skeleton.Slots
                .Select(s => (s.SlotId, s.Rotation, s.AllowedModuleIds.ToArray()))
                .ToArray();
            var moduleMap = modules.ToDictionary(
                m => m.Id,
                m => m.Variations.Select(v => (v.VariationId, v.AllowedRotations.ToArray())).ToArray(),
                StringComparer.Ordinal);
            var generator = LayoutGenerator.FromSkeleton(stageId, version, skeletonSlots, moduleMap, reserve,
                excludedFromBasePool: countermeasures.Select(m => (m.ModuleId, m.ReplacementVariationId)));

            return new LevelCatalogFixture(content, version, contextHash, contextJson, skeleton, modules, reserve,
                countermeasures, rules, context, generator);
        }

        private static string ComputeContentVersion(string contentDir)
        {
            var files = Directory.EnumerateFiles(contentDir, "*", SearchOption.AllDirectories)
                .Select(path => new KeyValuePair<string, byte[]>(
                    GetRelativePath(contentDir, path),
                    File.ReadAllBytes(path)));
            return ContentVersion.Compute(files);
        }

        private static string GetRelativePath(string rootDir, string fullPath)
        {
            string root = Path.GetFullPath(rootDir).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)
                + Path.DirectorySeparatorChar;
            string full = Path.GetFullPath(fullPath);
            if (!full.StartsWith(root, StringComparison.Ordinal))
                throw new ArgumentException("Path outside content root");
            return full.Substring(root.Length).Replace('\\', '/');
        }

        private static string Sha256Hex(byte[] bytes)
        {
            using var sha = SHA256.Create();
            byte[] hash = sha.ComputeHash(bytes);
            var sb = new StringBuilder(hash.Length * 2);
            foreach (byte b in hash) sb.Append(b.ToString("x2"));
            return sb.ToString();
        }

        private static JObject ReadJson(string path) => JObject.Parse(File.ReadAllText(path, Encoding.UTF8));

        private static MmPoint Point(JToken token)
        {
            var a = (JArray)token;
            return new MmPoint((int)a[0], (int)a[1], (int)a[2]);
        }

        private static SocketDirection Direction(string value) => value switch
        {
            "east" => SocketDirection.East,
            "south" => SocketDirection.South,
            "west" => SocketDirection.West,
            "north" => SocketDirection.North,
            _ => throw new ArgumentException("Unknown socket direction " + value),
        };

        private static ModuleDef ToModuleDef(JObject m) => new(
            (string)m["id"],
            Point(m["footprint"]["minMm"]),
            Point(m["footprint"]["maxMm"]),
            m["sockets"].Select(s => new SocketDef((string)s["id"], (string)s["type"], Point(s["positionMm"]), Direction((string)s["direction"]))),
            m["variations"].Select(v => new VariationDef(
                (string)v["variationId"],
                v["allowedRotations"].Select(r => (int)r),
                v["graph"]["nodes"].Select(n => new NodeDef(
                    (string)n["id"],
                    n["socketId"]?.Type == JTokenType.String ? (string)n["socketId"] : null,
                    Point(n["positionMm"]))),
                v["graph"]["edges"].Select(e => new EdgeDef(
                    (string)e["id"],
                    (string)e["from"],
                    (string)e["to"],
                    e["requirements"].Select(ToRequirement),
                    (int)e["clearanceMm"]["width"],
                    (int)e["clearanceMm"]["height"],
                    e["routeIds"].Select(r => (string)r))),
                v["keyPoints"].Select(k => new KeyPointDef((string)k["id"], (string)k["nodeId"], (string)k["type"])),
                v["guardVisibility"].Select(g => new GuardVisibilityDef((string)g["guardId"], g["visiblePointIds"].Select(p => (string)p))))));

        private static RequirementDef ToRequirement(JToken r)
        {
            string tag = (string)r["tagId"];
            var p = r["params"];
            if (p == null || p.Type != JTokenType.Object) return new RequirementDef(tag);
            return new RequirementDef(tag,
                verified: p["crowd_verified"]?.Value<bool>() ?? false,
                latchSplint: p["latch_splint"]?.Value<bool>() ?? false);
        }

        private static SkeletonDef ToSkeletonDef(JObject s) => new(
            (string)s["stageId"],
            (string)s["entrySlotId"],
            (string)s["exitSlotId"],
            s["slots"].Select(x => new SkeletonSlotDef(
                (string)x["slotId"],
                x["allowedModuleIds"].Select(id => (string)id),
                Point(x["originMm"]),
                (int)x["rotation"])),
            s["connections"].Select(c => new SkeletonConnectionDef(
                (string)c["id"],
                (string)c["from"]["slotId"],
                (string)c["from"]["socketId"],
                (string)c["to"]["slotId"],
                (string)c["to"]["socketId"],
                (string)c["type"])));
    }
}
