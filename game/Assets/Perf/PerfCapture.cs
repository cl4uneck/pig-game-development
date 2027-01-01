using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Numerics;
using System.Text;
using System.Text.RegularExpressions;

namespace Pig.Perf
{
    /// <summary>Writes the v1 performance report from three completed host runs of one build.</summary>
    public static class PerfCapture
    {
        private static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;
        private static readonly Regex ShaPattern = new Regex(@"\A(?!0+\z)[0-9a-f]{7,64}\z");

        /// <summary>Returns true for 7–64 lowercase hex SHAs that are not all zeros.</summary>
        public static bool IsValidBuildSha(string value) =>
            value != null && ShaPattern.IsMatch(value);

        /// <summary>
        /// Writes frame durations in milliseconds, in acquisition order from scenario start,
        /// including warm-up. The measurement window is in seconds. A null end means the
        /// caller has already determined that each run is complete.
        /// </summary>
        public static void Write(
            string path, IReadOnlyList<IReadOnlyList<double>> runs,
            string buildSha, string scenario, long seed, string device,
            int width, int height, double startSeconds, double? endSeconds)
        {
            if (runs == null)
                throw new ArgumentNullException(nameof(runs));
            if (runs.Count != 3)
                throw new ArgumentException("Exactly three completed runs are required.", nameof(runs));
            if (!IsValidBuildSha(buildSha))
                throw new ArgumentException("Expected 7 to 64 lowercase hexadecimal characters (all-zero SHA is not allowed).", nameof(buildSha));
            if (string.IsNullOrWhiteSpace(scenario))
                throw new ArgumentException("A scenario is required.", nameof(scenario));
            if (string.IsNullOrWhiteSpace(device))
                throw new ArgumentException("A device is required.", nameof(device));
            if (width <= 0)
                throw new ArgumentOutOfRangeException(nameof(width));
            if (height <= 0)
                throw new ArgumentOutOfRangeException(nameof(height));
            if (!double.IsFinite(startSeconds) || startSeconds < 0)
                throw new ArgumentOutOfRangeException(nameof(startSeconds));
            if (endSeconds is double end && (!double.IsFinite(end) || end <= startSeconds))
                throw new ArgumentOutOfRangeException(nameof(endSeconds));

            string startNumber = JsonNumber(startSeconds);
            string endNumber = endSeconds.HasValue ? JsonNumber(endSeconds.Value) : "null";
            BigInteger windowStart = DecimalUnits(startNumber, 3);
            BigInteger? windowEnd = endSeconds.HasValue ? DecimalUnits(endNumber, 3) : (BigInteger?)null;

            var report = new StringBuilder("{\"schema_version\":1,\"scenario\":");
            AppendString(report, scenario);
            report.Append(",\"seed\":").Append(seed.ToString(Invariant)).Append(",\"device\":");
            AppendString(report, device);
            report.Append(",\"resolution\":{\"width\":").Append(width.ToString(Invariant))
                .Append(",\"height\":").Append(height.ToString(Invariant))
                .Append("},\"percentile\":{\"method\":\"nearest_rank\",\"q_percent\":95}")
                .Append(",\"window\":{\"start_s\":").Append(startNumber)
                .Append(",\"end_s\":").Append(endNumber).Append("},\"runs\":[");

            for (int i = 0; i < runs.Count; i++)
            {
                if (i > 0)
                    report.Append(',');
                AppendRun(report, runs[i], buildSha, windowStart, windowEnd, i);
            }
            report.Append("]}\n");

            Publish(Path.GetFullPath(path), report.ToString());
        }

        private static void AppendRun(
            StringBuilder report, IReadOnlyList<double> frames, string buildSha,
            BigInteger windowStart, BigInteger? windowEnd, int runIndex)
        {
            if (frames == null || frames.Count == 0)
                throw new ArgumentException($"Run {runIndex + 1} must contain frames.", "runs");

            report.Append("{\"build_sha\":\"").Append(buildSha).Append("\",\"frames_ms\":[");
            BigInteger elapsed = BigInteger.Zero;
            bool hasFrameInWindow = false;
            for (int i = 0; i < frames.Count; i++)
            {
                double duration = frames[i];
                if (!double.IsFinite(duration) || duration <= 0)
                    throw new ArgumentException($"Run {runIndex + 1}, frame {i + 1}: expected a finite duration > 0 ms.", "runs");
                string number = JsonNumber(duration);
                if (i > 0)
                    report.Append(',');
                report.Append(number);

                if (hasFrameInWindow && (!windowEnd.HasValue || elapsed >= windowEnd.Value))
                    continue;

                BigInteger frameStart = elapsed;
                elapsed += DecimalUnits(number, 0);
                if (frameStart >= windowStart && (!windowEnd.HasValue || elapsed <= windowEnd.Value))
                    hasFrameInWindow = true;
            }

            if (windowEnd.HasValue && elapsed < windowEnd.Value)
                throw new ArgumentException($"Run {runIndex + 1} ends before the measurement window closes.", "runs");
            if (!hasFrameInWindow)
                throw new ArgumentException($"Run {runIndex + 1} has no full frame inside the measurement window.", "runs");
            report.Append("]}");
        }

        private static string JsonNumber(double value) => value.ToString("R", Invariant);

        // compare.py sums JSON decimals exactly. Use the same printed values in units of
        // 10^-340 ms, enough for even a 17-digit significand at double's smallest exponent.
        private static BigInteger DecimalUnits(string number, int exponentShift)
        {
            int scale = 340 + exponentShift;
            int exponentIndex = number.IndexOf('E');
            if (exponentIndex >= 0)
            {
                scale += int.Parse(number.Substring(exponentIndex + 1), Invariant);
                number = number.Substring(0, exponentIndex);
            }

            int pointIndex = number.IndexOf('.');
            if (pointIndex >= 0)
            {
                scale -= number.Length - pointIndex - 1;
                number = number.Remove(pointIndex, 1);
            }

            return BigInteger.Parse(number, Invariant) * BigInteger.Pow(10, scale);
        }

        private static void AppendString(StringBuilder report, string value)
        {
            report.Append('"');
            foreach (char character in value)
            {
                if (character == '"' || character == '\\')
                    report.Append('\\').Append(character);
                else if (character < ' ' || char.IsSurrogate(character))
                    report.Append("\\u").Append(((int)character).ToString("x4", Invariant));
                else
                    report.Append(character);
            }
            report.Append('"');
        }

        private static void Publish(string path, string json)
        {
            string temporary = path + $".{Guid.NewGuid():N}.tmp";
            try
            {
                File.WriteAllText(temporary, json);
                try
                {
                    File.Move(temporary, path);
                }
                catch (IOException) when (File.Exists(path))
                {
                    File.Replace(temporary, path, null);
                }
            }
            finally
            {
                File.Delete(temporary);
            }
        }
    }
}
