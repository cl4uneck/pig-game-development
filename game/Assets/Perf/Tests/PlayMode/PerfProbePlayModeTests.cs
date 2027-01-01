using System;
using System.Collections;
using System.IO;
using System.Text.RegularExpressions;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;
using Object = UnityEngine.Object;

namespace Pig.Perf.Tests
{
    public sealed class PerfProbePlayModeTests
    {
        private const string Sha = "abcdef0123456789";
        private string _tempDir;

        [SetUp]
        public void SetUp()
        {
            _tempDir = Path.Combine(Path.GetTempPath(), "PigPerfPlayMode-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_tempDir);
        }

        [TearDown]
        public void TearDown()
        {
            var existing = Object.FindAnyObjectByType<PerfProbe>();
            if (existing != null)
                Object.Destroy(existing.gameObject);
            if (Directory.Exists(_tempDir))
                Directory.Delete(_tempDir, true);
        }

        [Test]
        public void Create_WithoutFlag_ReturnsNullAndCreatesNoObject()
        {
            var probe = PerfProbe.Create(new[] { "-batchmode", "-nographics" });
            Assert.IsNull(probe);
            Assert.IsNull(Object.FindAnyObjectByType<PerfProbe>());
        }

        [Test]
        public void Create_WithoutBuildSha_ReturnsNullAndCreatesNoObject()
        {
            string outPath = Path.Combine(_tempDir, "perf-no-sha.json");
            LogAssert.Expect(LogType.Error, new Regex("Missing or invalid build SHA"));
            var probe = PerfProbe.Create(new[]
            {
                "-perf-probe",
                "-perf-out", outPath,
                "-perf-no-quit"
            });
            Assert.IsNull(probe);
            Assert.IsNull(Object.FindAnyObjectByType<PerfProbe>());
        }

        [Test]
        public void Create_WithAllZeroBuildSha_ReturnsNullAndCreatesNoObject()
        {
            string outPath = Path.Combine(_tempDir, "perf-zero-sha.json");
            foreach (var zeroSha in new[] { "0000000", new string('0', 40) })
            {
                LogAssert.Expect(LogType.Error, new Regex("Invalid arguments:"));
                var probe = PerfProbe.Create(new[]
                {
                    "-perf-probe",
                    "-perf-out", outPath,
                    "-perf-build-sha", zeroSha,
                    "-perf-no-quit"
                });
                Assert.IsNull(probe, $"Expected null for build SHA '{zeroSha}'");
                Assert.IsNull(Object.FindAnyObjectByType<PerfProbe>());
            }
        }

        [UnityTest]
        public IEnumerator ThreeRuns_CompleteAndEmitPerfJsonAndTelemetry()
        {
            string outPath = Path.Combine(_tempDir, "perf.json");
            string workDir = Path.Combine(_tempDir, "runs");
            string telemetryPath = Path.Combine(_tempDir, "run-1.telemetry.json");

            for (int run = 1; run <= 3; run++)
            {
                var args = new[]
                {
                    "-perf-probe",
                    "-perf-out", outPath,
                    "-perf-work-dir", workDir,
                    "-perf-build-sha", Sha,
                    "-perf-scenario", "playmode-smoke",
                    "-perf-seed", "122",
                    "-perf-warmup-s", "0.02",
                    "-perf-window-s", "0.08",
                    "-perf-tail-s", "0.02",
                    "-perf-run-index", run.ToString(),
                    "-perf-no-quit"
                };
                if (run == 1)
                {
                    Array.Resize(ref args, args.Length + 2);
                    args[args.Length - 2] = "-perf-telemetry-out";
                    args[args.Length - 1] = telemetryPath;
                }

                var probe = PerfProbe.Create(args);
                Assert.IsNotNull(probe);
                yield return WaitUntilComplete(probe);
                Assert.AreEqual(0, probe.ExitCode, probe.LastError);
                Assert.IsNotNull(probe.LastRunPath);
                Assert.IsTrue(File.Exists(probe.LastRunPath));
                Object.Destroy(probe.gameObject);
                yield return null;
            }

            Assert.IsTrue(File.Exists(outPath));
            Assert.IsTrue(File.Exists(telemetryPath));
            string json = File.ReadAllText(outPath);
            StringAssert.Contains("\"schema_version\":1", json);
            StringAssert.Contains("\"scenario\":\"playmode-smoke\"", json);
            StringAssert.Contains($"\"build_sha\":\"{Sha}\"", json);
        }

        [UnityTest]
        public IEnumerator InjectedDelay_MeasurablyShiftsFrameDurations()
        {
            string outPath = Path.Combine(_tempDir, "perf-red.json");
            string workDir = Path.Combine(_tempDir, "runs-red");
            var probe = PerfProbe.Create(new[]
            {
                "-perf-probe",
                "-perf-out", outPath,
                "-perf-work-dir", workDir,
                "-perf-build-sha", Sha,
                "-perf-scenario", "playmode-delay",
                "-perf-warmup-s", "0.01",
                "-perf-window-s", "0.06",
                "-perf-tail-s", "0.02",
                "-perf-run-index", "1",
                "-perf-inject-delay-ms", "10",
                "-perf-no-quit"
            });
            Assert.IsNotNull(probe);
            yield return WaitUntilComplete(probe);
            Assert.AreEqual(0, probe.ExitCode, probe.LastError);
            Assert.IsNotNull(probe.LastTelemetrySummary);
            Assert.IsTrue(probe.LastTelemetrySummary.WindowP95Ms.HasValue);
            Assert.GreaterOrEqual(probe.LastTelemetrySummary.WindowP95Ms.Value, 9.5);
            Object.Destroy(probe.gameObject);
        }

        private static IEnumerator WaitUntilComplete(PerfProbe probe)
        {
            double deadline = Time.realtimeSinceStartupAsDouble + 10.0;
            while (!probe.Completed)
            {
                Assert.Less(Time.realtimeSinceStartupAsDouble, deadline, "PerfProbe PlayMode capture timed out.");
                yield return null;
            }
        }
    }
}
