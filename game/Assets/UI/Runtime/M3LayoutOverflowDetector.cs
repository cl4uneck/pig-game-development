using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UIElements;

namespace Pig.UI.M3
{
    [Serializable]
    public sealed class M3LayoutIssue
    {
        public string kind;   // viewport_overflow | panel_overflow | text_overflow | zero_size | min_height | overlap
        public string element;
        public string detail;
    }

    [Serializable]
    public sealed class M3LayoutReport
    {
        public int overflows;
        public int otherIssues;
        public int checkedElements;
        public List<M3LayoutIssue> issues = new List<M3LayoutIssue>();
        public int Total => overflows + otherIssues;
    }

    /// <summary>Geometric layout check on a resolved UI Toolkit tree (run after a layout pass).</summary>
    public static class M3LayoutOverflowDetector
    {
        const float Tolerance = 1.0f;
        public const float MinButtonHeight = 44f;

        public static M3LayoutReport Analyze(VisualElement root)
        {
            var report = new M3LayoutReport();
            var viewport = root.worldBound;
            Visit(root, root, viewport, report);
            return report;
        }

        static bool IsShown(VisualElement e) =>
            e.resolvedStyle.display != DisplayStyle.None && e.resolvedStyle.visibility != Visibility.Hidden;

        static string Describe(VisualElement e) => string.IsNullOrEmpty(e.name) ? e.GetType().Name : e.name;

        static void Add(M3LayoutReport r, bool overflow, string kind, VisualElement e, string detail)
        {
            if (overflow) r.overflows++; else r.otherIssues++;
            r.issues.Add(new M3LayoutIssue { kind = kind, element = Describe(e), detail = detail });
        }

        static bool InsideScroll(VisualElement e, VisualElement root)
        {
            for (var p = e.parent; p != null && p != root; p = p.parent)
                if (p is ScrollView) return true;
            return false;
        }

        static VisualElement NearestPanel(VisualElement e)
        {
            for (var p = e.parent; p != null; p = p.parent)
                if (p.ClassListContains("m3-panel")) return p;
            return null;
        }

        static bool Outside(Rect inner, Rect outer, bool checkVertical)
        {
            if (inner.xMin < outer.xMin - Tolerance || inner.xMax > outer.xMax + Tolerance) return true;
            return checkVertical && (inner.yMin < outer.yMin - Tolerance || inner.yMax > outer.yMax + Tolerance);
        }

        static void Visit(VisualElement e, VisualElement root, Rect viewport, M3LayoutReport r)
        {
            if (!IsShown(e)) return; // hidden subtrees do not take part in layout
            r.checkedElements++;
            var wb = e.worldBound;
            bool isText = e is TextElement te && !string.IsNullOrEmpty(te.text);
            bool isButton = e is Button;

            if (float.IsNaN(wb.width) || float.IsNaN(wb.height) || float.IsNaN(wb.x) || float.IsNaN(wb.y))
                Add(r, false, "zero_size", e, "NaN bounds");
            else if ((isText || isButton) && (wb.width <= 0.5f || wb.height <= 0.5f))
                Add(r, false, "zero_size", e, $"size {wb.width}x{wb.height}");
            else
            {
                bool scrolled = InsideScroll(e, root);
                if (e != root && Outside(wb, viewport, !scrolled))
                    Add(r, true, "viewport_overflow", e, $"{wb} outside {viewport}");
                var panel = e != root ? NearestPanel(e) : null;
                if (panel != null && !panel.ClassListContains("m3-hidden") && Outside(wb, panel.worldBound, !scrolled))
                    Add(r, true, "panel_overflow", e, $"{wb} outside panel {panel.worldBound}");
                if (isButton && wb.height < MinButtonHeight - 0.5f)
                    Add(r, false, "min_height", e, $"height {wb.height} < {MinButtonHeight}");
            }

            if (isText)
            {
                var t = (TextElement)e;
                var content = t.contentRect;
                bool wrap = t.resolvedStyle.whiteSpace == WhiteSpace.Normal;
                var m = t.MeasureTextSize(t.text, wrap ? content.width : 0f,
                    wrap ? VisualElement.MeasureMode.Exactly : VisualElement.MeasureMode.Undefined, 0f,
                    VisualElement.MeasureMode.Undefined);
                if (m.x > content.width + 2f || m.y > content.height + 2f)
                    Add(r, true, "text_overflow", e, $"text {m.x}x{m.y} > content {content.width}x{content.height}");
            }

            // Overlap between visible in-flow siblings.
            var shown = new List<VisualElement>();
            foreach (var c in e.Children())
                if (IsShown(c) && c.resolvedStyle.position != Position.Absolute) shown.Add(c);
            for (int i = 0; i < shown.Count; i++)
                for (int j = i + 1; j < shown.Count; j++)
                {
                    var a = shown[i].worldBound; var b = shown[j].worldBound;
                    float ox = Mathf.Min(a.xMax, b.xMax) - Mathf.Max(a.xMin, b.xMin);
                    float oy = Mathf.Min(a.yMax, b.yMax) - Mathf.Max(a.yMin, b.yMin);
                    if (ox > Tolerance && oy > Tolerance && a.width > 0 && b.width > 0)
                        Add(r, false, "overlap", shown[j], $"overlaps {Describe(shown[i])} by {ox}x{oy}");
                }

            foreach (var c in e.Children()) Visit(c, root, viewport, r);
        }
    }
}
