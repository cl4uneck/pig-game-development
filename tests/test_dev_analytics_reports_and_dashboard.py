"""Rendering contracts and the CLI, including all report scope/format pairs."""
import sys
sys.dont_write_bytecode = True

import csv
import io
import json
import re
from unittest.mock import patch

from tests.test_dev_analytics_core import AT, Sandbox
from tools.dev_analytics import cli, dashboard, reports
from tools.dev_analytics.storage import write_json, read_json


class RenderingTests(Sandbox):
    def test_report_matrix(self):
        record = dict(kind="agent_run", ts=AT, session_id="s", milestone="M1", contributor="tester",
                      model="demo", module="sim", tokens=50, cost=1, status="success", run_id="r")
        snapshot = dict(records=[record, dict(record, ts="2025-01-01T00:00:00Z", session_id="other",
                                              milestone="M2", contributor="other", model="other",
                                              module="tools", run_id="other")],
                        facts=["Observed"], hypotheses=["Potential"], forecasts=["Expected"])
        scopes = dict(session="s", day=AT[:10], week=AT[:10], month=AT[:7], range=None,
                      milestone="M1", contributor="tester", model="demo", area="sim", all=None)
        for scope, value in scopes.items():
            for fmt in ["html", "md", "json", "csv"]:
                with self.subTest(scope=scope, fmt=fmt):
                    text = reports.generate_report(snapshot, scope=scope, scope_value=value, fmt=fmt,
                                                   date_from=AT[:10], date_to=AT[:10])
                    for marker in ("[ФАКТ]", "[ГИПОТЕЗА]", "[ПРОГНОЗ]"):
                        self.assertIn(marker, text)
                    if fmt == "json":
                        data = json.loads(text)
                        self.assertEqual(data["scope"], scope)
                        self.assertEqual(data["n_records"], 2 if scope == "all" else 1)
                        self.assertFalse(data["comparison"])
                    else:
                        self.assertIn("Нет сопоставимого периода", text)
                    if fmt == "html":
                        self.assertIn("@media print", text)
                        self.assertIn("page-break-inside:avoid", text)
                    elif fmt == "csv":
                        rows = list(csv.reader(io.StringIO(text)))
                        self.assertGreater(len(rows), 10)
                        self.assertTrue(all(len(row) == len(rows[0]) for row in rows))
                    elif fmt == "md":
                        self.assertIn("## ", text)

    def test_dashboard_sections_filters_and_offline_assets(self):
        html = dashboard.render_dashboard_html(dict(records=[], coverage=dict(report_complete=False)))
        ids = ("overview progress milestones tasks team agents tokens git review ci quality debt "
               "errors tools process risks dataquality").split()
        self.assertEqual(re.findall(r'<section id="sec-([^"]+)"', html), ids)
        self.assertEqual(re.findall(r'href="#sec-([^"]+)"', html), ids)
        self.assertNotRegex(html, r'''(?i)(?:src|href)\s*=\s*["'](?:https?:)?//|@import|url\(["']?https?://''')
        self.assertIn('id="banner" role="alert"', html)
        self.assertIn("Отчёт неполный", html)
        fields = re.search(r"var FIELDS=(.*?);", html).group(1)
        self.assertEqual(re.findall(r"\['(\w+)',", fields),
                         "repo milestone contributor role model provider task_type complexity status module".split())
        for key in ["from", "to"]:
            self.assertIn("['" + key + "','Период:", html)

    def test_insufficient_data_notice(self):
        html = dashboard.render_dashboard_html(dict(records=[], coverage=dict(report_complete=True)))
        self.assertNotIn('id="banner"', html)
        self.assertIn("Недостаточно данных для построения графика", html)
        self.assertIn("Недостаточно данных для раздела (n=0)", html)

    def test_dashboard_preserves_untrusted_text_without_markup(self):
        for payload in ["</script><script>alert(1)</script>", "<img src=x onerror=alert(1)>"]:
            with self.subTest(payload=payload):
                html = dashboard.render_dashboard_html(dict(records=[dict(model=payload)]), title=payload)
                self.assertNotIn(payload, html)
                self.assertEqual(html.count("<script"), 3)
                embedded = re.search(r'id="snapshot">(.*?)</script>', html, re.S).group(1)
                self.assertEqual(json.loads(embedded)["records"][0]["model"], payload)


class CommandTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(cli, "_paths", return_value=self.paths))
        self.command("init", "--contributor", "tester", "--machine", "lab")

    def test_lifecycle_and_diagnostics(self):
        self.command("activate", "--source", "github_issues", "--at", AT)
        self.command("activate", "--metric", "tasks.completed", "--at", AT, "--post-merge")
        self.command("sync")
        self.command("validate")
        self.assertIn("active", self.command("status"))
        self.assertEqual(len(self.command("status", "--oneline").splitlines()), 1)
        metrics = json.loads(self.command("metrics", "--category", "tasks", "--json",
                                          "--offline", "--no-t3", "--no-git", "--no-quality", "--no-reports", "--no-github"))
        self.assertIn("tasks.completed", [row["metric_id"] for row in metrics["rows"]])
        self.assertTrue(json.loads(self.command("doctor", "--json"))["ok"])

    def test_manifest_commands(self):
        with patch("tools.dev_analytics.collectors.manifest.subprocess.run") as run:
            run.return_value.stdout = "a" * 40
            self.command("manifest", "export", "--build-id", "sample", "--game-version", "1.2")
        self.command("manifest", "validate")
        self.assertIn("sample", self.command("manifest", "list"))

    def test_collect_views_report_dashboard_export(self):
        # Keep this CLI matrix fast while retaining both session schema versions.
        path = self.state / "metric-registry.json"
        registry = read_json(path, {})
        registry["metrics"] = [m for m in registry["metrics"] if m["category"] == "historical"]
        write_json(path, registry)
        write_json(self.logs / "test.json", dict(schema_version=2, contributor="tester", date="2026-12-10",
                   tasks=[dict(task_id=42, runs=[dict(run_id="r", model="demo", tokens=10)])]))
        result = json.loads(self.command("collect", "--offline", "--no-t3", "--no-git", "--no-quality", "--json"))
        self.assertEqual(result["collectors"]["sessions"]["inserted"], 3)
        for name in "agents costs progress quality incidents frictions coverage".split():
            with self.subTest(command=name):
                data = json.loads(self.command(name, "--json"))
                self.assertIn(name, data)
                self.assertIsInstance(data["rows"], list)
        report = self.root / "report.md"
        self.command("report", "--format", "md", "--out", str(report))
        self.assertIn("180 DAYS", report.read_text("utf-8"))
        self.command("dashboard")
        self.assertIn('id="snapshot"', (self.local / "dashboard.html").read_text("utf-8"))
        exported = json.loads(self.command("export", "--format", "json"))
        self.assertEqual(exported["summary"]["event_count"], 3)

