using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using NUnit.Framework;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using UnityEngine;

namespace Pig.LevelValidation
{
    public sealed class LevelValidationAgreementTests
    {
        private static ValidationPairInput MakeInput(LayoutDescriptor layout, string layoutHash, string sizeClass) =>
            new(layout.RunSeed, layoutHash, sizeClass, 1, LayoutDescriptor.GeneratorVersion,
                layout.ContentVersion, layout.GenerationContextHash, layout.StageId);

        [Test]
        public void ControlPairs_AgreeAndDiverge_MatchSpecification()
        {
            var fixture = LevelContentLoader.LoadStageOne();
            var layout = fixture.Generator.Generate(0, fixture.GenerationContextHash, fixture.T0Validator.Validate).Layout;
            var l2 = new LevelValidatorL2(fixture.Skeleton, fixture.Modules, fixture.Rules);

            // 1. agree-pass
            var l1Pass = fixture.L1.Validate(layout, fixture.Context);
            var l2Pass = l2.Validate(layout, fixture.Context);
            if (!l2Pass.Passed)
                TestContext.WriteLine("L2 DIAG:\n" + l2.Diagnose(layout, fixture.Context));
            Assert.IsTrue(l1Pass.Passed, "agree-pass L1");
            Assert.IsTrue(l2Pass.Passed, "agree-pass L2: " + Encoding.UTF8.GetString(l2Pass.CanonicalBytes()));
            var agreePass = CompareSidePair("agree-pass", layout, "large", l1Pass, l2Pass);
            Assert.AreEqual(AgreementComparison.Agree, agreePass.Comparison);

            // 2. agree-fail (closed corridor in both graph and engine)
            var closedCtx = new ValidationContext(fixture.Context.Profiles, closedEdges: new[] { "lane_a/west_to_east", "lane_a/east_to_west" });
            var l1Fail = fixture.L1.Validate(layout, closedCtx);
            var l2Fail = l2.Validate(layout, closedCtx);
            Assert.IsFalse(l1Fail.Passed, "agree-fail L1");
            Assert.IsFalse(l2Fail.Passed, "agree-fail L2");
            var agreeFail = CompareSidePair("agree-fail", layout, "large", l1Fail, l2Fail);
            Assert.AreEqual(AgreementComparison.Agree, agreeFail.Comparison);
            Assert.AreEqual("fail/fail", agreeFail.Reason);

            // 3a. graph-pass-engine-fail (navigation subcase: NavMesh obstacle / blocked edge in L2 only)
            var navOverrides = new L2GeometryOverrides();
            navOverrides.BlockedEdges.Add("lane_a/west_to_east");
            navOverrides.BlockedEdges.Add("lane_a/east_to_west");
            var l2Blocked = l2.Validate(layout, fixture.Context, navOverrides);
            Assert.IsFalse(l2Blocked.Passed, "graph-pass-engine-fail (nav) L2 must fail");
            var gpefNav = CompareSidePair("graph-pass-engine-fail-nav", layout, "large", l1Pass, l2Blocked);
            Assert.AreEqual(AgreementComparison.Disagree, gpefNav.Comparison);
            Assert.AreEqual("pass/fail", gpefNav.Reason);

            // 3b. graph-pass-engine-fail (navigation subcase 2: corridor narrowed below large agentRadius in L2 only)
            var narrowOverrides = new L2GeometryOverrides();
            narrowOverrides.EdgeWidthOverridesMm["fence_gap/west_to_east"] = 350;
            narrowOverrides.EdgeWidthOverridesMm["fence_gap/east_to_west"] = 350;
            var l2Narrowed = l2.Validate(layout, fixture.Context, narrowOverrides);
            Assert.IsFalse(l2Narrowed.Passed, "graph-pass-engine-fail (narrowed clearance) L2 must fail");
            Assert.IsTrue(l2Narrowed.Issues.Any(i => i.Code == "profile.no_exit" && i.Subject == "breed.large_white"));

            // 3c. graph-pass-engine-fail (visibility subcase: 3D BoxCollider occludes raycast between watch and spawn)
            var visOverrides = new L2GeometryOverrides();
            visOverrides.Occluders.Add(("start", new Vector3(2.5f, 0.5f, 0f), new Vector3(0.4f, 1.5f, 2.0f)));
            var l2Occluded = l2.Validate(layout, fixture.Context, visOverrides);
            Assert.IsFalse(l2Occluded.Passed, "graph-pass-engine-fail (visibility) L2 must fail");
            Assert.IsTrue(l2Occluded.Issues.Any(i => i.Code == "keypoint.unguarded" && i.Subject == "start/spawn"));
            var gpefVis = CompareSidePair("graph-pass-engine-fail-vis", layout, "large", l1Pass, l2Occluded);
            Assert.AreEqual(AgreementComparison.Disagree, gpefVis.Comparison);
            Assert.AreEqual("pass/fail", gpefVis.Reason);

            // 4a. graph-fail-engine-pass (navigation subcase: test copy of graph drops lane_a edges, geometry intact)
            var brokenNavModules = CloneWithMutation(fixture.Modules, "module.lane", v =>
                new VariationDef(v.VariationId, v.AllowedRotations, v.Nodes, Array.Empty<EdgeDef>(), v.KeyPoints, v.GuardVisibility));
            var l1BrokenNav = new LevelValidatorL1(fixture.Skeleton, brokenNavModules, fixture.Rules).Validate(layout, fixture.Context);
            Assert.IsFalse(l1BrokenNav.Passed, "graph-fail-engine-pass (nav) L1 must fail");
            var gfepNav = CompareSidePair("graph-fail-engine-pass-nav", layout, "large", l1BrokenNav, l2Pass);
            Assert.AreEqual(AgreementComparison.Disagree, gfepNav.Comparison);
            Assert.AreEqual("fail/pass", gfepNav.Reason);

            // 4b. graph-fail-engine-pass (visibility subcase: test copy drops guardVisibility, raycast intact)
            var brokenVisModules = CloneWithMutation(fixture.Modules, "module.start", v =>
                new VariationDef(v.VariationId, v.AllowedRotations, v.Nodes, v.Edges, v.KeyPoints, Array.Empty<GuardVisibilityDef>()));
            var l1BrokenVis = new LevelValidatorL1(fixture.Skeleton, brokenVisModules, fixture.Rules).Validate(layout, fixture.Context);
            Assert.IsFalse(l1BrokenVis.Passed, "graph-fail-engine-pass (vis) L1 must fail");
            Assert.IsTrue(l1BrokenVis.Issues.Any(i => i.Code == "keypoint.unguarded"));
            var gfepVis = CompareSidePair("graph-fail-engine-pass-vis", layout, "large", l1BrokenVis, l2Pass);
            Assert.AreEqual(AgreementComparison.Disagree, gfepVis.Comparison);
            Assert.AreEqual("fail/pass", gfepVis.Reason);

            TestContext.WriteLine(
                $"Control pairs: agree-pass={agreePass.Reason}, agree-fail={agreeFail.Reason}, " +
                $"gpef-nav={gpefNav.Reason}, gpef-vis={gpefVis.Reason}, " +
                $"gfep-nav={gfepNav.Reason}, gfep-vis={gfepVis.Reason}");
        }

        [Test]
        public void TwoHundredSeeds_L1AndL2ConvergeAtLeast99Percent()
        {
            var sw = Stopwatch.StartNew();
            var fixture = LevelContentLoader.LoadStageOne();
            var l2 = new LevelValidatorL2(fixture.Skeleton, fixture.Modules, fixture.Rules);

            const int seedCount = 200;
            var seeds = Enumerable.Range(0, seedCount).Select(i => (ulong)i).ToArray();
            var sizeClasses = fixture.Context.Profiles
                .Select(p => p.SizeClass)
                .Distinct(StringComparer.Ordinal)
                .OrderBy(s => s, StringComparer.Ordinal)
                .ToArray();

            var pairs = new List<ValidationPairRecord>(seedCount * sizeClasses.Length);
            var uniqueLayouts = new HashSet<string>(StringComparer.Ordinal);
            int routeMismatchCount = 0;

            foreach (ulong seed in seeds)
            {
                var generated = fixture.Generator.Generate(seed, fixture.GenerationContextHash, fixture.T0Validator.Validate);
                var layout = generated.Layout;
                var l1Report = fixture.L1.Validate(layout, fixture.Context);
                var l2Report = l2.Validate(layout, fixture.Context);

                Assert.AreEqual(l1Report.LayoutHash, l2Report.LayoutHash, $"LayoutHash mismatch on seed {seed}");
                uniqueLayouts.Add(l1Report.LayoutHash);

                var divergent = new List<string>();
                foreach (var l1Profile in l1Report.Profiles)
                {
                    var l2Profile = l2Report.Profiles.FirstOrDefault(p => p.ProfileId == l1Profile.ProfileId);
                    if (l2Profile == null)
                    {
                        divergent.Add("missing_profile:" + l1Profile.ProfileId);
                        continue;
                    }
                    if (l1Profile.ReachesExit != l2Profile.ReachesExit)
                        divergent.Add("reaches_exit:" + l1Profile.ProfileId);
                    if (!l1Profile.MandatoryRoutes.SequenceEqual(l2Profile.MandatoryRoutes, StringComparer.Ordinal))
                        divergent.Add($"mandatory_routes:{l1Profile.ProfileId}:L1=[{string.Join(",", l1Profile.MandatoryRoutes)}],L2=[{string.Join(",", l2Profile.MandatoryRoutes)}]");
                    if (!l1Profile.OptionalRoutes.SequenceEqual(l2Profile.OptionalRoutes, StringComparer.Ordinal))
                        divergent.Add($"optional_routes:{l1Profile.ProfileId}:L1=[{string.Join(",", l1Profile.OptionalRoutes)}],L2=[{string.Join(",", l2Profile.OptionalRoutes)}]");
                }
                if (divergent.Count > 0) routeMismatchCount++;

                foreach (string sizeClass in sizeClasses)
                {
                    var input = MakeInput(layout, l1Report.LayoutHash, sizeClass);
                    var l1Side = SideResultForSize(input, l1Report, fixture.Context, sizeClass);
                    var l2Side = SideResultForSize(input, l2Report, fixture.Context, sizeClass);
                    pairs.Add(ValidatorAgreementEvaluator.ComparePair(
                        $"seed-{seed:D3}-{sizeClass}", input, l1Side, l2Side, divergent));
                }
            }

            sw.Stop();
            var batch = ValidatorAgreementEvaluator.EvaluateBatch(
                "m2-2.4-200-seeds", seeds, sizeClasses, pairs, minAgreedSeeds: 198);

            string reportsDir = Path.GetFullPath(Path.Combine(Application.dataPath, "..", "..", "Reports"));
            Directory.CreateDirectory(reportsDir);
            string reportPath = Path.Combine(reportsDir, "m2-level-validation-200-seeds.json");
            File.WriteAllBytes(reportPath, batch.CanonicalBytes());

            TestContext.WriteLine(
                $"Batch={batch.BatchId} Outcome={batch.Outcome} AgreedSeeds={batch.AgreedSeeds}/{batch.ExpectedSeedCount} " +
                $"({batch.AgreementPercent:0.00}%) PassPass={batch.PassPassCount} FailFail={batch.FailFailCount} " +
                $"PassFail={batch.PassFailCount} FailPass={batch.FailPassCount} NotComparable={batch.NotComparableCount} " +
                $"UniqueLayouts={uniqueLayouts.Count} RouteMismatches={routeMismatchCount} ElapsedMs={sw.ElapsedMilliseconds}");

            Assert.AreEqual(BatchOutcome.Pass, batch.Outcome, batch.Summary);
            Assert.GreaterOrEqual(batch.AgreedSeeds, 198, batch.Summary);
            Assert.AreEqual(0, routeMismatchCount, "Expected L1 and L2 MandatoryRoutes/OptionalRoutes to match across all 200 seeds.");
            Assert.Greater(uniqueLayouts.Count, 100, "Expected diverse layouts across 200 seeds.");
        }

        private static ValidationPairRecord CompareSidePair(string fixtureId, LayoutDescriptor layout, string sizeClass,
            ValidationReport l1Report, ValidationReport l2Report)
        {
            var input = MakeInput(layout, l1Report.LayoutHash, sizeClass);
            return ValidatorAgreementEvaluator.ComparePair(fixtureId, input,
                SideExecutionResult.FromReport(input, l1Report),
                SideExecutionResult.FromReport(input, l2Report));
        }

        private static SideExecutionResult SideResultForSize(ValidationPairInput input, ValidationReport report,
            ValidationContext context, string sizeClass)
        {
            var profileIds = context.Profiles
                .Where(p => p.SizeClass == sizeClass)
                .Select(p => p.Id)
                .ToHashSet(StringComparer.Ordinal);

            bool hasFailure = report.Issues.Any(i =>
                i.Subject == sizeClass ||
                profileIds.Any(pid => i.Subject == pid || i.Subject.StartsWith(pid + "@", StringComparison.Ordinal)) ||
                (i.Code != "profile.no_exit" && i.Code != "profile.routes_below_min" &&
                 i.Code != "profile.trap" && i.Code != "objective.unreachable" &&
                 i.Code != "sizeclass.no_exclusive_route"));

            var verdict = hasFailure ? ValidatorVerdict.Fail : ValidatorVerdict.Pass;
            var reasons = report.Issues.Select(i => i.Code + ":" + i.Subject).ToArray();
            return new SideExecutionResult(input, ValidatorExecutionStatus.Completed, 0, verdict, reasons);
        }

        private static ModuleDef[] CloneWithMutation(ModuleDef[] modules, string targetModuleId,
            Func<VariationDef, VariationDef> mutateVariation)
        {
            return modules.Select(m => m.Id != targetModuleId
                ? m
                : new ModuleDef(m.Id, m.FootprintMin, m.FootprintMax, m.Sockets, m.Variations.Select(mutateVariation)))
                .ToArray();
        }
    }
}
