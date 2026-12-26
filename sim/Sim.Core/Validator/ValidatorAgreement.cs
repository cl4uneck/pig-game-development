using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;

namespace Sim.Core.Validator
{
    public enum ValidatorExecutionStatus
    {
        Completed = 0,
        MissingReport = 1,
        RunError = 2
    }

    public enum ValidatorVerdict
    {
        Pass = 0,
        Fail = 1
    }

    public enum AgreementComparison
    {
        Agree = 0,
        Disagree = 1,
        NotComparable = 2
    }

    public enum BatchOutcome
    {
        Pass = 0,
        Fail = 1,
        Incomplete = 2
    }

    /// <summary>Canonical input tuple shared by L1 and L2 for one (seed, sizeClass) pair.</summary>
    public sealed class ValidationPairInput
    {
        public ulong RunSeed { get; }
        public string LayoutHash { get; }
        public string SizeClass { get; }
        public int SchemaVersion { get; }
        public string GeneratorVersion { get; }
        public string ContentVersion { get; }
        public string GenerationContextHash { get; }
        public string StageId { get; }

        public ValidationPairInput(ulong runSeed, string layoutHash, string sizeClass, int schemaVersion,
            string generatorVersion, string contentVersion, string generationContextHash, string stageId)
        {
            RunSeed = runSeed;
            LayoutHash = layoutHash ?? throw new ArgumentNullException(nameof(layoutHash));
            SizeClass = sizeClass ?? throw new ArgumentNullException(nameof(sizeClass));
            SchemaVersion = schemaVersion;
            GeneratorVersion = generatorVersion ?? throw new ArgumentNullException(nameof(generatorVersion));
            ContentVersion = contentVersion ?? throw new ArgumentNullException(nameof(contentVersion));
            GenerationContextHash = generationContextHash ?? throw new ArgumentNullException(nameof(generationContextHash));
            StageId = stageId ?? throw new ArgumentNullException(nameof(stageId));
        }

        public bool Matches(ValidationPairInput? other)
        {
            if (other == null) return false;
            return RunSeed == other.RunSeed
                && SchemaVersion == other.SchemaVersion
                && string.Equals(LayoutHash, other.LayoutHash, StringComparison.Ordinal)
                && string.Equals(SizeClass, other.SizeClass, StringComparison.Ordinal)
                && string.Equals(GeneratorVersion, other.GeneratorVersion, StringComparison.Ordinal)
                && string.Equals(ContentVersion, other.ContentVersion, StringComparison.Ordinal)
                && string.Equals(GenerationContextHash, other.GenerationContextHash, StringComparison.Ordinal)
                && string.Equals(StageId, other.StageId, StringComparison.Ordinal);
        }
    }

    /// <summary>Execution record of one validator side (L1 or L2) on a pair.</summary>
    public sealed class SideExecutionResult
    {
        public ValidationPairInput? Input { get; }
        public ValidatorExecutionStatus ExecutionStatus { get; }
        public int? ExitCode { get; }
        public ValidatorVerdict? Verdict { get; }
        public IReadOnlyList<string> FailureReasons { get; }
        public string? ReportRef { get; }
        public bool ChecksComplete => ExecutionStatus == ValidatorExecutionStatus.Completed
            && ExitCode == 0 && Input != null && Verdict.HasValue;

        public SideExecutionResult(ValidationPairInput? input, ValidatorExecutionStatus executionStatus,
            int? exitCode, ValidatorVerdict? verdict, IEnumerable<string>? failureReasons = null, string? reportRef = null)
        {
            Input = input;
            ExecutionStatus = executionStatus;
            ExitCode = exitCode;
            Verdict = verdict;
            FailureReasons = Array.AsReadOnly((failureReasons ?? Array.Empty<string>()).ToArray());
            ReportRef = reportRef;
        }

        public static SideExecutionResult FromReport(ValidationPairInput input, ValidationReport report,
            string? reportRef = null)
        {
            if (input == null) throw new ArgumentNullException(nameof(input));
            if (report == null) throw new ArgumentNullException(nameof(report));
            // Always stamp the side result with the report's actual identity fields so ComparePair
            // rejects a foreign report (mismatched RunSeed, LayoutHash, or StageId) as not_comparable/input_mismatch.
            var actualInput = new ValidationPairInput(
                report.RunSeed,
                report.LayoutHash,
                input.SizeClass,
                1,
                Sim.Core.LevelGen.LayoutDescriptor.GeneratorVersion,
                report.ContentVersion,
                report.GenerationContextHash,
                report.StageId);
            var verdict = report.Passed ? ValidatorVerdict.Pass : ValidatorVerdict.Fail;
            var reasons = report.Issues.Select(i => i.Code + ":" + i.Subject).ToArray();
            return new SideExecutionResult(actualInput, ValidatorExecutionStatus.Completed, 0, verdict, reasons, reportRef);
        }
    }

    /// <summary>Comparison record for one L1/L2 pair.</summary>
    public sealed class ValidationPairRecord
    {
        public string FixtureId { get; }
        public ValidationPairInput ExpectedInput { get; }
        public SideExecutionResult L1 { get; }
        public SideExecutionResult L2 { get; }
        public AgreementComparison Comparison { get; }
        public string Reason { get; }
        public IReadOnlyList<string> DivergentChecks { get; }

        internal ValidationPairRecord(string fixtureId, ValidationPairInput expectedInput,
            SideExecutionResult l1, SideExecutionResult l2, AgreementComparison comparison, string reason,
            IReadOnlyList<string> divergentChecks)
        {
            FixtureId = fixtureId;
            ExpectedInput = expectedInput;
            L1 = l1;
            L2 = l2;
            Comparison = comparison;
            Reason = reason;
            DivergentChecks = divergentChecks;
        }
    }

    /// <summary>Aggregated 200-seed L1/L2 agreement batch result (m2-validator-agreement.md).</summary>
    public sealed class AgreementBatchReport
    {
        public string BatchId { get; }
        public int ExpectedSeedCount { get; }
        public int MinAgreedSeeds { get; }
        public int UniqueSeedsEvaluated { get; }
        public int AgreedSeeds { get; }
        public int DisagreedSeeds { get; }
        public int IncompleteSeeds { get; }
        public int PassPassCount { get; }
        public int FailFailCount { get; }
        public int PassFailCount { get; }
        public int FailPassCount { get; }
        public int NotComparableCount { get; }
        public BatchOutcome Outcome { get; }
        public string Summary { get; }
        public IReadOnlyList<ValidationPairRecord> Pairs { get; }

        internal AgreementBatchReport(string batchId, int expectedSeedCount, int minAgreedSeeds,
            int uniqueSeedsEvaluated, int agreedSeeds, int disagreedSeeds, int incompleteSeeds,
            int passPassCount, int failFailCount, int passFailCount, int failPassCount, int notComparableCount,
            BatchOutcome outcome, string summary, IReadOnlyList<ValidationPairRecord> pairs)
        {
            BatchId = batchId;
            ExpectedSeedCount = expectedSeedCount;
            MinAgreedSeeds = minAgreedSeeds;
            UniqueSeedsEvaluated = uniqueSeedsEvaluated;
            AgreedSeeds = agreedSeeds;
            DisagreedSeeds = disagreedSeeds;
            IncompleteSeeds = incompleteSeeds;
            PassPassCount = passPassCount;
            FailFailCount = failFailCount;
            PassFailCount = passFailCount;
            FailPassCount = failPassCount;
            NotComparableCount = notComparableCount;
            Outcome = outcome;
            Summary = summary;
            Pairs = pairs;
        }

        public double AgreementPercent => ExpectedSeedCount <= 0
            ? 0.0
            : 100.0 * AgreedSeeds / ExpectedSeedCount;

        /// <summary>Deterministic JSON report (UTF-8, ordinal keys) suitable for QA evidence.</summary>
        public byte[] CanonicalBytes()
        {
            var sb = new StringBuilder();
            sb.Append('{');
            Field(sb, "agreedSeeds").Append(AgreedSeeds.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "agreementPercent"); Str(sb, AgreementPercent.ToString("0.00", CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "batchId"); Str(sb, BatchId).Append(',');
            Field(sb, "disagreedSeeds").Append(DisagreedSeeds.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "expectedSeedCount").Append(ExpectedSeedCount.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "failFailCount").Append(FailFailCount.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "failPassCount").Append(FailPassCount.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "incompleteSeeds").Append(IncompleteSeeds.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "minAgreedSeeds").Append(MinAgreedSeeds.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "notComparableCount").Append(NotComparableCount.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "outcome"); Str(sb, Outcome.ToString().ToLowerInvariant()).Append(',');
            Field(sb, "pairCount").Append(Pairs.Count.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "passFailCount").Append(PassFailCount.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "passPassCount").Append(PassPassCount.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "summary"); Str(sb, Summary).Append(',');
            Field(sb, "uniqueSeedsEvaluated").Append(UniqueSeedsEvaluated.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "pairs").Append('[');
            for (int i = 0; i < Pairs.Count; i++)
            {
                if (i > 0) sb.Append(',');
                AppendPair(sb, Pairs[i]);
            }
            sb.Append("]}");
            return Encoding.UTF8.GetBytes(sb.ToString());
        }

        private static void AppendPair(StringBuilder sb, ValidationPairRecord pair)
        {
            sb.Append('{');
            Field(sb, "comparison"); Str(sb, ComparisonName(pair.Comparison)).Append(',');
            Field(sb, "divergentChecks"); StrArray(sb, pair.DivergentChecks).Append(',');
            Field(sb, "fixtureId"); Str(sb, pair.FixtureId).Append(',');
            Field(sb, "input"); AppendInput(sb, pair.ExpectedInput).Append(',');
            Field(sb, "L1"); AppendSide(sb, pair.L1).Append(',');
            Field(sb, "L2"); AppendSide(sb, pair.L2).Append(',');
            Field(sb, "reason"); Str(sb, pair.Reason);
            sb.Append('}');
        }

        private static StringBuilder AppendInput(StringBuilder sb, ValidationPairInput input)
        {
            sb.Append('{');
            Field(sb, "contentVersion"); Str(sb, input.ContentVersion).Append(',');
            Field(sb, "generationContextHash"); Str(sb, input.GenerationContextHash).Append(',');
            Field(sb, "generatorVersion"); Str(sb, input.GeneratorVersion).Append(',');
            Field(sb, "layoutHash"); Str(sb, input.LayoutHash).Append(',');
            Field(sb, "runSeed").Append(input.RunSeed.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "schemaVersion").Append(input.SchemaVersion.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "sizeClass"); Str(sb, input.SizeClass).Append(',');
            Field(sb, "stageId"); Str(sb, input.StageId);
            return sb.Append('}');
        }

        private static StringBuilder AppendSide(StringBuilder sb, SideExecutionResult side)
        {
            sb.Append('{');
            Field(sb, "executionStatus"); Str(sb, StatusName(side.ExecutionStatus)).Append(',');
            Field(sb, "checksComplete").Append(side.ChecksComplete ? "true" : "false").Append(',');
            Field(sb, "input");
            if (side.Input == null) sb.Append("null"); else AppendInput(sb, side.Input);
            sb.Append(',');
            if (side.ExitCode.HasValue)
                Field(sb, "exitCode").Append(side.ExitCode.Value.ToString(CultureInfo.InvariantCulture)).Append(',');
            Field(sb, "failureReasons"); StrArray(sb, side.FailureReasons).Append(',');
            Field(sb, "reportRef");
            if (side.ReportRef == null) sb.Append("null"); else Str(sb, side.ReportRef);
            sb.Append(',');
            Field(sb, "verdict");
            if (!side.Verdict.HasValue) sb.Append("null");
            else Str(sb, side.Verdict.Value == ValidatorVerdict.Pass ? "pass" : "fail");
            return sb.Append('}');
        }

        private static string ComparisonName(AgreementComparison c) => c switch
        {
            AgreementComparison.Agree => "agree",
            AgreementComparison.Disagree => "disagree",
            _ => "not_comparable"
        };

        private static string StatusName(ValidatorExecutionStatus s) => s switch
        {
            ValidatorExecutionStatus.Completed => "completed",
            ValidatorExecutionStatus.MissingReport => "missing_report",
            _ => "run_error"
        };

        private static StringBuilder Field(StringBuilder sb, string name) => Str(sb, name).Append(':');

        private static StringBuilder StrArray(StringBuilder sb, IReadOnlyList<string> values)
        {
            sb.Append('[');
            for (int i = 0; i < values.Count; i++)
            {
                if (i > 0) sb.Append(',');
                Str(sb, values[i]);
            }
            return sb.Append(']');
        }

        private static StringBuilder Str(StringBuilder sb, string value)
        {
            sb.Append('"');
            foreach (char c in value)
            {
                if (c == '"' || c == '\\') sb.Append('\\').Append(c);
                else if (c < 0x20) sb.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                else sb.Append(c);
            }
            return sb.Append('"');
        }
    }

    /// <summary>
    /// Strict L1/L2 agreement evaluator implementing m2-validator-agreement.md:
    /// - Missing reports, run errors, and input mismatches are <c>not_comparable</c> (never counted as fail/agree).
    /// - Missing seeds, duplicate seeds, or missing size-class matrix entries make the batch <c>incomplete</c>.
    /// - Threshold is strictly integer <c>agreedSeeds &gt;= minAgreedSeeds</c> (198 for 200 seeds) without rounding up.
    /// </summary>
    public static class ValidatorAgreementEvaluator
    {
        public static ValidationPairRecord ComparePair(string fixtureId, ValidationPairInput expectedInput,
            SideExecutionResult l1, SideExecutionResult l2, IEnumerable<string>? divergentChecks = null)
        {
            if (string.IsNullOrEmpty(fixtureId)) throw new ArgumentException("fixtureId required", nameof(fixtureId));
            if (expectedInput == null) throw new ArgumentNullException(nameof(expectedInput));
            if (l1 == null) throw new ArgumentNullException(nameof(l1));
            if (l2 == null) throw new ArgumentNullException(nameof(l2));

            if (!l1.ChecksComplete)
            {
                string reason = l1.ExecutionStatus == ValidatorExecutionStatus.MissingReport
                    ? "L1 report missing; agreement threshold unconfirmed"
                    : "L1 execution incomplete (" + l1.ExecutionStatus + ")";
                return new ValidationPairRecord(fixtureId, expectedInput, l1, l2,
                    AgreementComparison.NotComparable, reason, Array.Empty<string>());
            }

            if (!l2.ChecksComplete)
            {
                string reason = l2.ExecutionStatus == ValidatorExecutionStatus.MissingReport
                    ? "L2 report missing; agreement threshold unconfirmed"
                    : "L2 execution incomplete (" + l2.ExecutionStatus + ")";
                return new ValidationPairRecord(fixtureId, expectedInput, l1, l2,
                    AgreementComparison.NotComparable, reason, Array.Empty<string>());
            }

            if (!expectedInput.Matches(l1.Input) || !expectedInput.Matches(l2.Input))
            {
                return new ValidationPairRecord(fixtureId, expectedInput, l1, l2,
                    AgreementComparison.NotComparable, "input_mismatch", Array.Empty<string>());
            }

            var divs = Array.AsReadOnly((divergentChecks ?? Array.Empty<string>()).ToArray());
            if (l1.Verdict == l2.Verdict)
            {
                string label = l1.Verdict == ValidatorVerdict.Pass ? "pass/pass" : "fail/fail";
                return new ValidationPairRecord(fixtureId, expectedInput, l1, l2,
                    AgreementComparison.Agree, label, divs);
            }

            string diffLabel = l1.Verdict == ValidatorVerdict.Pass ? "pass/fail" : "fail/pass";
            return new ValidationPairRecord(fixtureId, expectedInput, l1, l2,
                AgreementComparison.Disagree, diffLabel, divs);
        }

        public static AgreementBatchReport EvaluateBatch(string batchId, IReadOnlyList<ulong> expectedSeeds,
            IReadOnlyList<string> requiredSizeClasses, IReadOnlyList<ValidationPairRecord> pairs,
            int minAgreedSeeds = 198)
        {
            if (string.IsNullOrEmpty(batchId)) throw new ArgumentException("batchId required", nameof(batchId));
            if (expectedSeeds == null || expectedSeeds.Count == 0)
                throw new ArgumentException("expectedSeeds required", nameof(expectedSeeds));
            if (requiredSizeClasses == null || requiredSizeClasses.Count == 0)
                throw new ArgumentException("requiredSizeClasses required", nameof(requiredSizeClasses));
            if (pairs == null) throw new ArgumentNullException(nameof(pairs));
            if (minAgreedSeeds < 0 || minAgreedSeeds > expectedSeeds.Count)
                throw new ArgumentOutOfRangeException(nameof(minAgreedSeeds));

            var uniqueSeeds = new HashSet<ulong>(expectedSeeds);
            var uniqueSizes = new HashSet<string>(requiredSizeClasses, StringComparer.Ordinal);
            bool duplicateInput = uniqueSeeds.Count != expectedSeeds.Count || uniqueSizes.Count != requiredSizeClasses.Count;

            int passPass = 0, failFail = 0, passFail = 0, failPass = 0, notComparable = 0;
            var bySeedSize = new Dictionary<(ulong Seed, string Size), List<ValidationPairRecord>>();
            foreach (var pair in pairs)
            {
                switch (pair.Comparison)
                {
                    case AgreementComparison.Agree:
                        if (pair.L1.Verdict == ValidatorVerdict.Pass) passPass++;
                        else failFail++;
                        break;
                    case AgreementComparison.Disagree:
                        if (pair.L1.Verdict == ValidatorVerdict.Pass) passFail++;
                        else failPass++;
                        break;
                    default:
                        notComparable++;
                        break;
                }

                var key = (pair.ExpectedInput.RunSeed, pair.ExpectedInput.SizeClass);
                if (!bySeedSize.TryGetValue(key, out var list))
                {
                    list = new List<ValidationPairRecord>();
                    bySeedSize.Add(key, list);
                }
                list.Add(pair);
            }

            int evaluatedSeeds = 0, agreedSeeds = 0, disagreedSeeds = 0, incompleteSeeds = 0;
            foreach (ulong seed in uniqueSeeds)
            {
                bool anyPresent = false;
                bool anyMissingOrDuplicate = false;
                bool anyNotComparable = false;
                bool anyDisagree = false;
                ValidationPairInput? first = null;

                foreach (string size in uniqueSizes)
                {
                    if (!bySeedSize.TryGetValue((seed, size), out var list) || list.Count == 0)
                    {
                        anyMissingOrDuplicate = true;
                        continue;
                    }
                    anyPresent = true;
                    if (list.Count > 1) anyMissingOrDuplicate = true;
                    foreach (var p in list)
                    {
                        var current = p.ExpectedInput;
                        first ??= current;
                        if (first.LayoutHash != current.LayoutHash || first.GenerationContextHash != current.GenerationContextHash
                            || first.StageId != current.StageId || first.SchemaVersion != current.SchemaVersion
                            || first.ContentVersion != current.ContentVersion || first.GeneratorVersion != current.GeneratorVersion)
                            anyNotComparable = true;
                        if (p.Comparison == AgreementComparison.NotComparable) anyNotComparable = true;
                        else if (p.Comparison == AgreementComparison.Disagree) anyDisagree = true;
                    }
                }

                if (anyPresent) evaluatedSeeds++;
                if (anyMissingOrDuplicate || anyNotComparable) incompleteSeeds++;
                else if (anyDisagree) disagreedSeeds++;
                else agreedSeeds++;
            }

            bool extraUnexpected = bySeedSize.Keys.Any(k => !uniqueSeeds.Contains(k.Seed) || !uniqueSizes.Contains(k.Size));
            BatchOutcome outcome;
            string summary;
            if (duplicateInput || incompleteSeeds > 0 || evaluatedSeeds != uniqueSeeds.Count || extraUnexpected)
            {
                outcome = BatchOutcome.Incomplete;
                summary = FormattableString.Invariant(
                    $"INCOMPLETE: agreed={agreedSeeds}/{uniqueSeeds.Count}, disagreed={disagreedSeeds}, incomplete={incompleteSeeds}, notComparable={notComparable}");
            }
            else if (agreedSeeds >= minAgreedSeeds)
            {
                outcome = BatchOutcome.Pass;
                summary = FormattableString.Invariant(
                    $"PASS: agreed={agreedSeeds}/{uniqueSeeds.Count} (>= {minAgreedSeeds}), pass/pass={passPass}, fail/fail={failFail}");
            }
            else
            {
                outcome = BatchOutcome.Fail;
                summary = FormattableString.Invariant(
                    $"FAIL: agreed={agreedSeeds}/{uniqueSeeds.Count} (< {minAgreedSeeds}), pass/fail={passFail}, fail/pass={failPass}");
            }

            return new AgreementBatchReport(batchId, uniqueSeeds.Count, minAgreedSeeds, evaluatedSeeds,
                agreedSeeds, disagreedSeeds, incompleteSeeds,
                passPass, failFail, passFail, failPass, notComparable,
                outcome, summary, Array.AsReadOnly(pairs.ToArray()));
        }
    }
}
