using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using NUnit.Framework;
using UnityEditor;
using UnityEditor.Rendering;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.TestTools;

namespace Pig.Shaders.Tests
{
    // Roadmap 2.5+ (B10): the palette shader must compile cleanly in URP, stay SRP Batcher
    // compatible and keep a DOTS_INSTANCING_ON variant in every pass, otherwise the
    // GPU Resident Drawer falls back to the slow path. The negative controls feed known
    // broken copies of the same source to the same checks, so the suite proves it can fail.
    public sealed class PigToonShaderTests
    {
        const string ShaderPath = "Assets/Shaders/PigToon.shader";
        const string ShaderName = "Pig/PigToon";
        const string DotsKeyword = "DOTS_INSTANCING_ON";

        // Negative controls are imported as real assets: a shader built in memory with
        // ShaderUtil.CreateShaderAsset reports "SRP Batcher: Not initialized" and would prove nothing.
        const string ScratchFolder = "Assets/Shaders/Tests/PigToonScratch";

        static readonly string[] ExpectedPasses = { "ForwardLit", "ShadowCaster", "DepthOnly", "DepthNormals" };

        // Keywords switched on together for the "everything on" variant; each pass keeps only the ones it declares.
        static readonly string[] FullFeatureKeywords =
        {
            "_PALETTE_INDEXED", "_MAIN_LIGHT_SHADOWS_CASCADE", "_ADDITIONAL_LIGHTS", "_CLUSTER_LIGHT_LOOP",
            "_LIGHT_LAYERS", "_ADDITIONAL_LIGHT_SHADOWS", "_SHADOWS_SOFT", "_LIGHT_COOKIES", "LOD_FADE_CROSSFADE",
            "FOG_EXP2", "_CASTING_PUNCTUAL_LIGHT_SHADOW", "_GBUFFER_NORMALS_OCT",
        };

        static readonly string[][] VariantSets =
        {
            new string[0],
            new[] { DotsKeyword },
            new[] { DotsKeyword, "_PALETTE_INDEXED" },
            new[] { DotsKeyword, "_PALETTE_INDEXED", "_ADDITIONAL_LIGHTS_VERTEX", "_MAIN_LIGHT_SHADOWS", "FOG_LINEAR" },
            new[] { DotsKeyword }.Concat(FullFeatureKeywords).ToArray(),
            new[] { "INSTANCING_ON" }.Concat(FullFeatureKeywords).ToArray(),
        };

        // Steam targets: macOS (Metal), Windows and Proton on Steam Deck (D3D), native Linux (Vulkan).
        static readonly (ShaderCompilerPlatform platform, BuildTarget target)[] Targets =
        {
            (ShaderCompilerPlatform.Metal, BuildTarget.StandaloneOSX),
            (ShaderCompilerPlatform.D3D, BuildTarget.StandaloneWindows64),
            (ShaderCompilerPlatform.Vulkan, BuildTarget.StandaloneLinux64),
        };

        static readonly ShaderType[] Stages = { ShaderType.Vertex, ShaderType.Fragment };

        public enum Defect
        {
            // _BaseColor leaves UnityPerMaterial: the SRP Batcher must reject the shader.
            PropertyOutsidePerMaterialBuffer,
            // ShadowCaster forgets DOTS.hlsl: that pass has no DOTS_INSTANCING_ON variant.
            ShadowCasterWithoutDots,
            // Only the DOTS variant reads an undeclared property: it fails to compile, the others pass.
            DotsOnlyCompileError,
        }

        [TearDown]
        public void DeleteScratchAssets()
        {
            if (AssetDatabase.IsValidFolder(ScratchFolder))
                AssetDatabase.DeleteAsset(ScratchFolder);
        }

        [Test]
        public void ShaderAsset_ImportsWithoutMessages()
        {
            var shader = LoadShader();
            Assert.That(Problems.ImportMessages(shader), Is.Empty);
        }

        [Test]
        public void ShaderAsset_HasExpectedUrpPasses()
        {
            var shader = LoadShader();
            var data = ShaderUtil.GetShaderData(shader);
            Assert.That(data.SubshaderCount, Is.EqualTo(1));
            var names = PassNames(data.GetSubshader(0));
            Assert.That(names, Is.EqualTo(ExpectedPasses));
        }

        [Test]
        public void ShaderAsset_EveryPassHasDotsInstancingVariant()
        {
            var shader = LoadShader();
            Assert.That(Problems.MissingDotsKeyword(shader), Is.Empty);
        }

        [Test]
        public void ShaderAsset_IsSrpBatcherCompatible()
        {
            var shader = LoadShader();
            Assert.That(Problems.SrpBatcher(shader), Is.Empty);
        }

        [Test]
        public void ShaderAsset_VariantsCompileWithoutErrorsOrWarnings()
        {
            var shader = LoadShader();
            Assert.That(Problems.VariantCompilation(shader), Is.Empty);
        }

        [Test]
        public void UnmodifiedSource_PassesAllChecks()
        {
            // Same path as the negative controls, without a defect: keeps them honest.
            var shader = CreateShaderFromSource(ReadSource(), "Hidden/PigToonControl");
            Assert.That(Problems.All(shader), Is.Empty);
        }

        [TestCase(Defect.PropertyOutsidePerMaterialBuffer, "SRP Batcher: not compatible")]
        [TestCase(Defect.ShadowCasterWithoutDots, "ShadowCaster: no DOTS_INSTANCING_ON")]
        [TestCase(Defect.DotsOnlyCompileError, "DOTS_INSTANCING_ON")]
        public void NegativeControl_IsDetected(Defect defect, string expectedProblem)
        {
            LogAssert.ignoreFailingMessages = true;
            var shader = CreateShaderFromSource(Inject(ReadSource(), defect), "Hidden/PigToonDefect" + defect);
            var problems = Problems.All(shader);
            TestContext.Out.WriteLine(defect + " -> " + string.Join("\n", problems));
            Assert.That(problems, Has.Some.Contains(expectedProblem),
                "Checks did not catch defect " + defect + ". Reported: " + string.Join("\n", problems));
            Assert.That(problems, Has.None.Contains("Not initialized"), "SRP Batcher state was never computed");
        }

        [Test]
        public void NegativeControl_DotsOnlyCompileError_LeavesOtherVariantsGreen()
        {
            LogAssert.ignoreFailingMessages = true;
            var shader = CreateShaderFromSource(Inject(ReadSource(), Defect.DotsOnlyCompileError), "Hidden/PigToonDotsOnly");
            var failures = Problems.VariantCompilation(shader);
            Assert.That(failures, Is.Not.Empty);
            Assert.That(failures, Has.All.Contains(DotsKeyword), string.Join("\n", failures));
            Assert.That(failures, Has.All.StartWith("ForwardLit"), string.Join("\n", failures));
            Assert.That(Problems.SrpBatcher(shader), Is.Empty, "Only the DOTS variant should break");
        }

        static class Problems
        {
            public static List<string> All(Shader shader)
            {
                var problems = new List<string>();
                problems.AddRange(ImportMessages(shader));
                problems.AddRange(MissingDotsKeyword(shader));
                problems.AddRange(SrpBatcher(shader));
                problems.AddRange(VariantCompilation(shader));
                return problems;
            }

            public static List<string> ImportMessages(Shader shader)
            {
                var problems = new List<string>();
                if (ShaderUtil.ShaderHasError(shader))
                    problems.Add("Shader has errors");
                foreach (var message in ShaderUtil.GetShaderMessages(shader))
                    problems.Add("Import " + message.severity + ": " + Describe(message));
                return problems;
            }

            public static List<string> MissingDotsKeyword(Shader shader)
            {
                var problems = new List<string>();
                var subshader = ShaderUtil.GetShaderData(shader).GetSubshader(0);
                for (var pass = 0; pass < subshader.PassCount; pass++)
                {
                    var keywords = PassKeywords(shader, pass);
                    if (!keywords.Contains(DotsKeyword))
                        problems.Add(subshader.GetPass(pass).Name + ": no " + DotsKeyword + " variant");
                }

                return problems;
            }

            public static List<string> SrpBatcher(Shader shader)
            {
                // The same internal query the Shader inspector uses for its "SRP Batcher" line.
                var getCode = typeof(ShaderUtil).GetMethod("GetSRPBatcherCompatibilityCode",
                    BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
                var getReason = typeof(ShaderUtil).GetMethod("GetSRPBatcherCompatibilityIssueReason",
                    BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
                if (getCode == null || getReason == null)
                    return new List<string> { "SRP Batcher: ShaderUtil query not found in this Unity version" };

                WarmUp(shader);
                var code = (int)getCode.Invoke(null, new object[] { shader, 0 });
                if (code == 0)
                    return new List<string>();
                var reason = (string)getReason.Invoke(null, new object[] { shader, 0, code });
                return new List<string> { "SRP Batcher: not compatible (code " + code + "): " + reason };
            }

            // The engine fills the SRP Batcher state when it loads a GPU variant; before that the
            // query answers "Not initialized". Load each pass synchronously, as a draw would.
            static void WarmUp(Shader shader)
            {
                var wasAsync = ShaderUtil.allowAsyncCompilation;
                ShaderUtil.allowAsyncCompilation = false;
                var material = new Material(shader);
                try
                {
                    for (var pass = 0; pass < material.passCount; pass++)
                        material.SetPass(pass);
                }
                finally
                {
                    UnityEngine.Object.DestroyImmediate(material);
                    ShaderUtil.allowAsyncCompilation = wasAsync;
                }
            }

            public static List<string> VariantCompilation(Shader shader)
            {
                var problems = new List<string>();
                var subshader = ShaderUtil.GetShaderData(shader).GetSubshader(0);
                for (var passIndex = 0; passIndex < subshader.PassCount; passIndex++)
                {
                    var pass = subshader.GetPass(passIndex);
                    var declared = PassKeywords(shader, passIndex);
                    var seen = new HashSet<string>();
                    foreach (var set in VariantSets)
                    {
                        var keywords = set.Where(declared.Contains).ToArray();
                        if (!seen.Add(string.Join(" ", keywords)))
                            continue;
                        foreach (var (platform, target) in Targets)
                        foreach (var stage in Stages)
                        {
                            var info = pass.CompileVariant(stage, keywords, platform, target);
                            var label = pass.Name + " " + stage + " " + platform + " [" + string.Join(" ", keywords) + "]";
                            if (!info.Success)
                                problems.Add(label + ": compile failed");
                            foreach (var message in info.Messages ?? Array.Empty<ShaderMessage>())
                                problems.Add(label + ": " + message.severity + ": " + Describe(message));
                        }
                    }
                }

                return problems;
            }
        }

        static HashSet<string> PassKeywords(Shader shader, int pass)
        {
            var id = new PassIdentifier(0, (uint)pass);
            return new HashSet<string>(ShaderUtil.GetPassKeywords(shader, id).Select(keyword => keyword.name));
        }

        static string[] PassNames(ShaderData.Subshader subshader)
        {
            var names = new string[subshader.PassCount];
            for (var i = 0; i < names.Length; i++)
                names[i] = subshader.GetPass(i).Name;
            return names;
        }

        static string Describe(ShaderMessage message)
        {
            return message.message + " (" + message.file + ":" + message.line + ", " + message.platform + ")";
        }

        static Shader LoadShader()
        {
            var shader = AssetDatabase.LoadAssetAtPath<Shader>(ShaderPath);
            Assert.That(shader, Is.Not.Null, ShaderPath + " is missing");
            Assert.That(shader.name, Is.EqualTo(ShaderName));
            return shader;
        }

        static string ReadSource()
        {
            return File.ReadAllText(Path.GetFullPath(ShaderPath));
        }

        static Shader CreateShaderFromSource(string source, string name)
        {
            source = ReplaceOnce(source, "Shader \"" + ShaderName + "\"", "Shader \"" + name + "\"");
            if (!AssetDatabase.IsValidFolder(ScratchFolder))
                AssetDatabase.CreateFolder(Path.GetDirectoryName(ScratchFolder), Path.GetFileName(ScratchFolder));
            var path = ScratchFolder + "/" + name.Replace("Hidden/", "") + ".shader";
            File.WriteAllText(Path.GetFullPath(path), source);
            AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceSynchronousImport);
            var shader = AssetDatabase.LoadAssetAtPath<Shader>(path);
            Assert.That(shader, Is.Not.Null, "Could not import " + path);
            return shader;
        }

        static string Inject(string source, Defect defect)
        {
            switch (defect)
            {
                case Defect.PropertyOutsidePerMaterialBuffer:
                    source = ReplaceOnce(source, "            float4 _BaseColor;\n", "");
                    return ReplaceOnce(source, "CBUFFER_START(UnityPerMaterial)", "float4 _BaseColor;\n        CBUFFER_START(UnityPerMaterial)");
                case Defect.ShadowCasterWithoutDots:
                    var shadowPass = source.IndexOf("Name \"ShadowCaster\"", StringComparison.Ordinal);
                    Assert.That(shadowPass, Is.GreaterThan(0), "ShadowCaster pass not found");
                    const string include = "#include_with_pragmas \"Packages/com.unity.render-pipelines.universal/ShaderLibrary/DOTS.hlsl\"";
                    var at = source.IndexOf(include, shadowPass, StringComparison.Ordinal);
                    Assert.That(at, Is.GreaterThan(shadowPass), "DOTS include not found in ShadowCaster");
                    return source.Remove(at, include.Length);
                case Defect.DotsOnlyCompileError:
                    return ReplaceOnce(source, "UNITY_ACCESS_DOTS_INSTANCED_PROP_WITH_DEFAULT(float4, _BaseColor)", "_PigToonUndeclared");
                default:
                    throw new ArgumentOutOfRangeException(nameof(defect), defect, null);
            }
        }

        static string ReplaceOnce(string source, string oldText, string newText)
        {
            var at = source.IndexOf(oldText, StringComparison.Ordinal);
            Assert.That(at, Is.GreaterThanOrEqualTo(0), "Anchor not found: " + oldText);
            Assert.That(source.IndexOf(oldText, at + 1, StringComparison.Ordinal), Is.EqualTo(-1), "Anchor not unique: " + oldText);
            return source.Substring(0, at) + newText + source.Substring(at + oldText.Length);
        }
    }
}
