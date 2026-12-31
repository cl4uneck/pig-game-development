using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using NUnit.Framework;

namespace Pig.Perf.Tests
{
    public sealed class PerfProbeTests
    {
        private const string Sha = "abcdef0123456789";
        private string _tempDir;

        [SetUp]
        public void SetUp()
        {
            _tempDir = Path.Combine(Path.GetTempPath(), "PigPerfProbe-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_tempDir);
        }

        [TearDown]
        public void TearDown()
        {
            if (Directory.Exists(_tempDir))
                Directory.Delete(_tempDir, true);
        }

        private string OutPath => Path.Combine(_tempDir, "perf.json");
        private string WorkDir => Path.Combine(_tempDir, "runs");

        [Test]
        public void TryParse_WithoutEnableFlag_IsDisabledNoOp()
        {
            Assert.AreEqual(PerfProbeParseStatus.Disabled, PerfProbeOptions.TryParse(Array.Empty<string>(), out var a, out var errA));
            Assert.IsNull(a);
            Assert.IsNull(errA);

            var unrelated = new[] { "-batchmode", "-nographics", "--test-session", "qa-01", "-perf-out", OutPath };
            Assert.AreEqual(PerfProbeParseStatus.Disabled, PerfProbeOptions.TryParse(unrelated, out var b, out var errB));
            Assert.IsNull(b);
            Assert.IsNull(errB);
        }

        [Test]
        public void TryParse_DefaultsAndCustomFlags_WorkForSingleAndDoubleDash()
        {
            var defaultArgs = new[] { "-perf-probe", "-perf-out", OutPath };
            Assert.AreEqual(PerfProbeParseStatus.Enabled, PerfProbeOptions.TryParse(defaultArgs, out var defaults, out var err));
            Assert.IsNull(err);
            Assert.AreEqual(Path.GetFullPath(OutPath), defaults.OutputPath);
            Assert.AreEqual(Path.Combine(Path.GetFullPath(_tempDir), "perf.runs"), defaults.WorkDir);
            Assert.IsNull(defaults.BuildSha);
            Assert.IsFalse(defaults.HasExplicitBuildSha);
            Assert.AreEqual(PerfProbeOptions.DefaultScenario, defaults.Scenario);
            Assert.AreEqual(0L, defaults.Seed);
            Assert.AreEqual(60.0, defaults.WarmupSeconds);
            Assert.AreEqual(900.0, defaults.WindowSeconds);
            Assert.AreEqual(1.0, defaults.TailSeconds);
            Assert.AreEqual(960.0, defaults.EndSeconds);
            Assert.AreEqual(961.0, defaults.TargetEndSeconds);
            Assert.AreEqual(0, defaults.RunIndex);
            Assert.AreEqual(3, defaults.TotalRuns);
            Assert.IsTrue(defaults.DisableVSync);
            Assert.AreEqual(0.0, defaults.InjectDelayMs);
            Assert.IsTrue(defaults.QuitOnComplete);

            string telemetry = Path.Combine(_tempDir, "telemetry.json");
            var customArgs = new[]
            {
                "--perf-probe",
                "--perf-out", OutPath,
                "--perf-work-dir", WorkDir,
                "--perf-telemetry-out", telemetry,
                "-perf-build-sha", Sha,
                "--perf-scenario", "farm-60",
                "-perf-seed", "-42",
                "--perf-device", "ref-mac",
                "--perf-warmup-s", "1.5",
                "--perf-window-s", "2.5",
                "--perf-tail-s", "0.25",
                "--perf-run-index", "2",
                "--perf-runs", "3",
                "--perf-keep-vsync",
                "--perf-inject-delay-ms", "10",
                "--perf-no-quit"
            };
            Assert.AreEqual(PerfProbeParseStatus.Enabled, PerfProbeOptions.TryParse(customArgs, out var custom, out var customErr));
            Assert.IsNull(customErr);
            Assert.AreEqual(Path.GetFullPath(WorkDir), custom.WorkDir);
            Assert.AreEqual(Path.GetFullPath(telemetry), custom.TelemetryOutputPath);
            Assert.AreEqual(Sha, custom.BuildSha);
            Assert.IsTrue(custom.HasExplicitBuildSha);
            Assert.AreEqual("farm-60", custom.Scenario);
            Assert.AreEqual(-42L, custom.Seed);
            Assert.AreEqual("ref-mac", custom.DeviceOverride);
            Assert.AreEqual(1.5, custom.WarmupSeconds);
            Assert.AreEqual(2.5, custom.WindowSeconds);
            Assert.AreEqual(0.25, custom.TailSeconds);
            Assert.AreEqual(2, custom.RunIndex);
            Assert.AreEqual(3, custom.TotalRuns);
            Assert.IsFalse(custom.DisableVSync);
            Assert.AreEqual(10.0, custom.InjectDelayMs);
            Assert.IsFalse(custom.QuitOnComplete);
        }

        [Test]
        public void TryParse_InvalidArguments_ReturnsError()
        {
            var cases = new[]
            {
                new[] { "-perf-probe" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-build-sha", "unknown" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-build-sha", "ABCDEF1" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-build-sha", "abc123" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-build-sha", "0000000" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-build-sha", new string('0', 40) },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-build-sha", new string('0', 64) },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-warmup-s", "-1" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-window-s", "0" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-window-s", "NaN" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-tail-s", "-0.5" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-run-index", "4" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-runs", "2" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-inject-delay-ms", "-10" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-inject-delay-ms", "Infinity" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-unknown-flag" },
                new[] { "-perf-probe", "-perf-out", OutPath, "-perf-out", OutPath },
                new[] { "-perf-probe", "-perf-out", "-perf-build-sha", Sha }
            };

            foreach (var args in cases)
            {
                Assert.AreEqual(
                    PerfProbeParseStatus.Error,
                    PerfProbeOptions.TryParse(args, out var opts, out var err),
                    $"Expected error for: {string.Join(" ", args)}");
                Assert.IsNull(opts);
                Assert.IsFalse(string.IsNullOrWhiteSpace(err));
            }
        }

        [Test]
        public void FilterWindow_AndP95NearestRank_MatchFixtureSpec()
        {
            // 1500 ms crosses start_s=2 (excluded); 1000..2000 excluded; 2500..3500 crosses?
            // Frame durations: [1500, 1000, 1000, 1000] -> [0,1500], [1500,2500], [2500,3500], [3500,4500]
            var (inside, crossing) = PerfProbeMath.FilterWindow(new[] { 1500.0, 1000.0, 1000.0, 1000.0 }, 2.0, 4.0);
            Assert.AreEqual(new[] { 1000.0 }, inside);
            Assert.AreEqual(2, crossing);

            var samples = Enumerable.Repeat(10.0, 18).Concat(new[] { 16.7, 100.0 }).ToArray();
            Assert.AreEqual(16.7, PerfProbeMath.P95NearestRank(samples));
        }

        [Test]
        public void RunStore_OutOfOrderThreeRuns_AggregatesIntoPerfJson()
        {
            double[] warmup = { 500.0, 500.0 }; // 1 s warm-up (excluded from p95)
            double[] tail = { 10.0, 10.0 };
            double[] RunFrames(double p95) =>
                warmup.Concat(Enumerable.Repeat(10.0, 18)).Concat(new[] { p95, 100.0 }).Concat(tail).ToArray();

            var run3 = MakeRun(3, RunFrames(16.7), warmupS: 1.0, windowS: 0.2967, injectDelayMs: 0.0);
            var run1 = MakeRun(1, RunFrames(16.5), warmupS: 1.0, windowS: 0.2967, injectDelayMs: 0.0);
            var run2 = MakeRun(2, RunFrames(16.6), warmupS: 1.0, windowS: 0.2967, injectDelayMs: 0.0);

            PerfProbeRunStore.SaveRun(WorkDir, run3);
            Assert.IsTrue(PerfProbeRunStore.TryAggregateAndWrite(WorkDir, OutPath, 3, out var pending1, out var err1));
            Assert.IsNull(err1);
            Assert.IsFalse(pending1.Complete);
            Assert.AreEqual(1, pending1.RunsPresent);
            Assert.IsFalse(File.Exists(OutPath));

            PerfProbeRunStore.SaveRun(WorkDir, run1);
            Assert.IsTrue(PerfProbeRunStore.TryAggregateAndWrite(WorkDir, OutPath, 3, out var pending2, out var err2));
            Assert.IsNull(err2);
            Assert.IsFalse(pending2.Complete);
            Assert.AreEqual(2, pending2.RunsPresent);
            Assert.IsFalse(File.Exists(OutPath));

            PerfProbeRunStore.SaveRun(WorkDir, run2);
            Assert.IsTrue(PerfProbeRunStore.TryAggregateAndWrite(WorkDir, OutPath, 3, out var done, out var err3));
            Assert.IsNull(err3);
            Assert.IsTrue(done.Complete);
            Assert.AreEqual(3, done.RunsPresent);
            Assert.IsTrue(File.Exists(OutPath));
            Assert.That(done.SpreadFraction, Is.EqualTo(2.0 / 165.0).Within(1e-9));

            string json = File.ReadAllText(OutPath);
            StringAssert.Contains("\"schema_version\":1", json);
            StringAssert.Contains("\"method\":\"nearest_rank\",\"q_percent\":95", json);
            StringAssert.Contains($"\"build_sha\":\"{Sha}\"", json);
        }

        [Test]
        public void RunStore_AutoSlot_AndMetadataEscaping_WorkCleanly()
        {
            Assert.AreEqual(1, PerfProbeRunStore.ResolveRunIndex(WorkDir, 0, 3));
            var r1 = MakeRun(1, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02);
            r1.Scenario = "Сцена \"A\"\nline2\\end";
            r1.Device = "Mac\\M4\nOS";
            PerfProbeRunStore.SaveRun(WorkDir, r1);
            var loaded = PerfProbeRunStore.LoadRun(PerfProbeRunStore.RunFilePath(WorkDir, 1));
            Assert.AreEqual(r1.Scenario, loaded.Scenario);
            Assert.AreEqual(r1.Device, loaded.Device);

            Assert.AreEqual(2, PerfProbeRunStore.ResolveRunIndex(WorkDir, 0, 3));
            PerfProbeRunStore.SaveRun(WorkDir, MakeRun(2, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02));
            Assert.AreEqual(3, PerfProbeRunStore.ResolveRunIndex(WorkDir, 0, 3));
            PerfProbeRunStore.SaveRun(WorkDir, MakeRun(3, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02));
            Assert.Throws<InvalidOperationException>(() => PerfProbeRunStore.ResolveRunIndex(WorkDir, 0, 3));
        }

        [Test]
        public void RunStore_MismatchedMetadata_RejectsWithoutWritingPerfJson()
        {
            PerfProbeRunStore.SaveRun(WorkDir, MakeRun(1, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02));
            PerfProbeRunStore.SaveRun(WorkDir, MakeRun(2, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02));
            var mismatch = MakeRun(3, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02);
            mismatch.QualityLevel = "Mobile";
            PerfProbeRunStore.SaveRun(WorkDir, mismatch);

            Assert.IsFalse(PerfProbeRunStore.TryAggregateAndWrite(WorkDir, OutPath, 3, out _, out var error));
            StringAssert.Contains("do not match", error);
            Assert.IsFalse(File.Exists(OutPath));
        }

        [Test]
        public void RunStore_DifferentInjectDelayAcrossRuns_AllowedForRedRunCheck()
        {
            var r1 = MakeRun(1, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02, injectDelayMs: 0.0);
            var r2 = MakeRun(2, new[] { 20.0, 20.0, 20.0 }, warmupS: 0.0, windowS: 0.02, injectDelayMs: 10.0);
            var r3 = MakeRun(3, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02, injectDelayMs: 0.0);
            PerfProbeRunStore.SaveRun(WorkDir, r1);
            PerfProbeRunStore.SaveRun(WorkDir, r2);
            PerfProbeRunStore.SaveRun(WorkDir, r3);

            Assert.IsTrue(PerfProbeRunStore.TryAggregateAndWrite(WorkDir, OutPath, 3, out var result, out var error));
            Assert.IsNull(error);
            Assert.IsTrue(result.Complete);
            Assert.AreEqual(new[] { 10.0, 20.0, 10.0 }, result.RunP95Ms);
            Assert.That(result.SpreadFraction, Is.EqualTo(1.0).Within(1e-9));
        }

        [Test]
        public void Accumulator_AndTelemetryJson_RecordFrameTimingAndProfilerMetrics()
        {
            var acc = new PerfProbeAccumulator();
            acc.SetFrameTimingEnabled(true);
            acc.RecordFrameTimingZero();
            acc.RecordFrameTimingSample(100, 12.5, 9.0, 3.5, 5.2);
            acc.RecordFrameTimingSample(100, 12.5, 9.0, 3.5, 5.2); // duplicate timestamp ignored
            acc.RecordFrameTimingSample(200, 15.0, 11.0, 4.0, 6.0);
            acc.RecordMainThreadMs(11.5);
            acc.RecordSystemUsedMemory(1000);
            acc.RecordSystemUsedMemory(2000);
            acc.RecordGcReservedMemory(500);
            acc.RecordGcReservedMemory(700);
            acc.RecordGcUsedMemory(300);

            acc.RecordFrame(10.0);
            acc.RecordFrame(12.0);
            acc.RecordFrame(14.0);
            Assert.IsTrue(acc.HasReachedEnd(0.036));
            Assert.Throws<ArgumentException>(() => acc.RecordFrame(double.NaN));

            var summary = acc.BuildSummary(0.0, 0.03);
            Assert.AreEqual(3, summary.FramesTotal);
            Assert.AreEqual(2, summary.FramesInWindow);
            Assert.AreEqual(1, summary.FramesDroppedCrossingWindow);
            Assert.AreEqual(12.0, summary.WindowP95Ms);
            Assert.AreEqual(2, summary.FrameTimingSamples);
            Assert.AreEqual(1, summary.FrameTimingZeroReturns);
            Assert.AreEqual(1, summary.FrameTimingDuplicateReturns);
            Assert.AreEqual(2000L, summary.SystemUsedMemoryPeakBytes);
            Assert.AreEqual(500L, summary.GcReservedMemoryStartBytes);
            Assert.AreEqual(700L, summary.GcReservedMemoryEndBytes);

            var run = MakeRun(1, acc.FramesMs.ToArray(), warmupS: 0.0, windowS: 0.03);
            run.Telemetry = summary;
            string telemetryPath = Path.Combine(_tempDir, "telemetry.json");
            PerfProbeRunStore.WriteTelemetryJson(telemetryPath, run);
            string json = File.ReadAllText(telemetryPath);
            StringAssert.Contains("\"frame_source\": \"stopwatch_monotonic_wall_ms\"", json);
            StringAssert.Contains("\"zero_returns\": 1", json);
            StringAssert.Contains("\"duplicate_returns\": 1", json);
            StringAssert.Contains("\"system_used_memory_peak_bytes\": 2000", json);
        }

        [Test]
        public void BuildSha_RejectsMissingEmptyAndAllZeroAcrossPerfLayer()
        {
            var invalidShas = new[] { null, "", "   ", "0000000", new string('0', 40), new string('0', 64) };
            foreach (var invalid in invalidShas)
            {
                Assert.IsFalse(PerfProbeOptions.IsValidBuildSha(invalid), $"Expected invalid SHA: '{invalid}'");
                Assert.Throws<ArgumentException>(
                    () => PerfCapture.Write(
                        OutPath,
                        new IReadOnlyList<double>[] { new[] { 10.0, 10.0 }, new[] { 10.0, 10.0 }, new[] { 10.0, 10.0 } },
                        invalid, "unit-test", 1, "test-device", 1280, 720, 0.0, 0.02),
                    $"PerfCapture.Write should reject '{invalid}'");
                Assert.IsFalse(File.Exists(OutPath));

                var run = MakeRun(1, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02);
                run.BuildSha = invalid;
                Assert.Throws<ArgumentException>(
                    () => PerfProbeRunStore.SaveRun(WorkDir, run),
                    $"SaveRun should reject '{invalid}'");
            }

            Assert.IsTrue(PerfProbeOptions.IsValidBuildSha("abcdef0"));
            Assert.IsTrue(PerfProbeOptions.IsValidBuildSha("0000001"));
            Assert.IsTrue(PerfProbeOptions.IsValidBuildSha(Sha));

            // Staging files tampered with an all-zero or empty build_sha must be rejected on load and aggregation.
            PerfProbeRunStore.SaveRun(WorkDir, MakeRun(1, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02));
            PerfProbeRunStore.SaveRun(WorkDir, MakeRun(2, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02));
            PerfProbeRunStore.SaveRun(WorkDir, MakeRun(3, new[] { 10.0, 10.0, 10.0 }, warmupS: 0.0, windowS: 0.02));
            string run2Path = PerfProbeRunStore.RunFilePath(WorkDir, 2);
            foreach (var bad in new[] { "0000000", new string('0', 40), "" })
            {
                string tampered = File.ReadAllText(run2Path).Replace($"build_sha={Sha}", $"build_sha={bad}");
                File.WriteAllText(run2Path, tampered);
                Assert.Throws<InvalidDataException>(() => PerfProbeRunStore.LoadRun(run2Path), $"LoadRun should reject '{bad}'");
                Assert.IsFalse(PerfProbeRunStore.TryAggregateAndWrite(WorkDir, OutPath, 3, out _, out var err));
                Assert.IsFalse(string.IsNullOrWhiteSpace(err));
                Assert.IsFalse(File.Exists(OutPath));
                File.WriteAllText(run2Path, tampered.Replace($"build_sha={bad}", $"build_sha={Sha}"));
            }
        }

        [Test]
        public void Delay_SpinWaitMs_MeasurablyDelaysExecution()
        {
            Assert.AreEqual(0L, PerfProbeDelay.SpinWaitMs(0.0));
            var sw = Stopwatch.StartNew();
            long ticks = PerfProbeDelay.SpinWaitMs(10.0);
            sw.Stop();
            Assert.Greater(ticks, 0L);
            Assert.GreaterOrEqual(sw.Elapsed.TotalMilliseconds, 9.0);
        }

        private static PerfProbeRunData MakeRun(
            int index, double[] frames, double warmupS, double windowS, double injectDelayMs = 0.0) =>
            new PerfProbeRunData
            {
                RunIndex = index,
                TotalRuns = 3,
                BuildSha = Sha,
                Scenario = "unit-test",
                Seed = 7,
                Device = "test-device",
                Width = 1280,
                Height = 720,
                WarmupSeconds = warmupS,
                WindowSeconds = windowS,
                TailSeconds = 0.01,
                VSyncCount = 0,
                TargetFrameRate = -1,
                QualityLevel = "PC",
                FullScreenMode = "Windowed",
                DisableVSync = true,
                InjectDelayMs = injectDelayMs,
                FrameTimingEnabled = true,
                MeasuredUtc = "2026-12-31T14:00:00Z",
                FramesMs = new List<double>(frames)
            };
    }
}
