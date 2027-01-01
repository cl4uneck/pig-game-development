using System;
using System.Collections.Generic;
using System.Text;
using System.Text.RegularExpressions;

namespace Pig.UI.M3
{
    public enum ControlPromptSegmentKind
    {
        Text = 0,
        InputAction = 1
    }

    public readonly struct ControlPromptSegment
    {
        public readonly ControlPromptSegmentKind Kind;
        public readonly string Value;

        public ControlPromptSegment(ControlPromptSegmentKind kind, string value)
        {
            Kind = kind;
            Value = value ?? string.Empty;
        }
    }

    /// <summary>
    /// Parses and formats localized prompt strings containing {input:&lt;action&gt;} tokens (ADR-013, L-12).
    /// Non-input placeholders such as {weight} or {seconds} are left untouched.
    /// </summary>
    public static class ControlGlyphFormatter
    {
        public static readonly Regex InputTokenRegex =
            new Regex(@"\{input:([a-zA-Z0-9_]*)\}", RegexOptions.Compiled);

        public static List<ControlPromptSegment> Tokenize(string template)
        {
            var segments = new List<ControlPromptSegment>();
            if (string.IsNullOrEmpty(template)) return segments;

            int cursor = 0;
            foreach (Match match in InputTokenRegex.Matches(template))
            {
                if (match.Index > cursor)
                    segments.Add(new ControlPromptSegment(ControlPromptSegmentKind.Text, template.Substring(cursor, match.Index - cursor)));

                segments.Add(new ControlPromptSegment(ControlPromptSegmentKind.InputAction, match.Groups[1].Value));
                cursor = match.Index + match.Length;
            }

            if (cursor < template.Length)
                segments.Add(new ControlPromptSegment(ControlPromptSegmentKind.Text, template.Substring(cursor)));

            return segments;
        }

        public static string FormatPlainText(
            string template,
            ControlDeviceFamily deviceFamily,
            IControlGlyphProvider provider = null)
        {
            if (string.IsNullOrEmpty(template)) return string.Empty;
            var resolver = provider ?? LocalControlGlyphProvider.Default;
            return InputTokenRegex.Replace(template, match =>
                resolver.Resolve(match.Groups[1].Value, deviceFamily).Label);
        }

        public static string FormatAccessibleText(
            string template,
            ControlDeviceFamily deviceFamily,
            IControlGlyphProvider provider = null)
        {
            if (string.IsNullOrEmpty(template)) return string.Empty;
            var resolver = provider ?? LocalControlGlyphProvider.Default;
            var sb = new StringBuilder(template.Length + 16);
            int cursor = 0;
            foreach (Match match in InputTokenRegex.Matches(template))
            {
                if (match.Index > cursor)
                    sb.Append(template, cursor, match.Index - cursor);
                sb.Append(resolver.Resolve(match.Groups[1].Value, deviceFamily).AccessibleText);
                cursor = match.Index + match.Length;
            }
            if (cursor < template.Length)
                sb.Append(template, cursor, template.Length - cursor);
            return sb.ToString();
        }
    }
}
