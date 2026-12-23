"""Prevent reconnecting the retired dispatcher to the development checkout."""

from contextlib import redirect_stderr
import importlib.util
import io
from pathlib import Path
import shlex
import sys
import re
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
ACTIVE_DIRS = (
    ".agents", ".claude", ".codex", ".githooks", ".github", ".orchestration",
    "tools", "templates", "docs/flow", "scripts", "config", "workflows",
)
TEXT = {
    "", ".md", ".py", ".sh", ".cmd", ".ps1", ".bat", ".json", ".jsonc", ".toml",
    ".yaml", ".yml", ".js", ".ts", ".mjs", ".cjs", ".rules", ".service", ".timer",
    ".plist", ".xml", ".cfg", ".ini", ".conf", ".cron", ".txt",
}
RETIRED = re.compile(
    r"(?<![\w-])(?:swarm_(?:claim|queue|seed|ops|snapshot|github_setup|lib|rules|stats|config|labels)"
    r"|continue-work|pig-sync\.(?:sh|cmd)|review-queue|merge-queue)(?![\w-])"
    r"|tools[/\\]+swarm_\*"
    r"|(?:git\s+push\b|git\s+update-ref\b)[^\n]*?(?:refs/heads/)?claim/\d+",
    re.IGNORECASE,
)


def find_retired(root):
    """Check the working tree as well as tracked paths, including newly added hooks."""
    paths = [p for p in root.iterdir() if p.is_file()]
    for name in ACTIVE_DIRS:
        paths.extend((root / name).rglob("*"))
    for path in paths:
        relative = path.relative_to(root)
        if not path.is_file() or {"node_modules", "__pycache__", ".venv"} & set(relative.parts):
            continue
        if RETIRED.search(relative.as_posix()):
            yield relative.as_posix()
        if path.suffix.lower() not in TEXT:
            continue
        text = path.read_text(encoding="utf-8-sig")
        if relative.as_posix() == "README.md":
            # The generated report displays historical invocations verbatim.
            text = re.sub(r"(?ms)^<!-- STATS:START -->$.*?^<!-- STATS:END -->$", "", text)
        for number, line in enumerate(text.splitlines(), 1):
            if RETIRED.search(line):
                yield f"{relative.as_posix()}:{number}"


class FlowRetirement(unittest.TestCase):
    def test_only_flow_is_wired_into_the_live_project(self):
        for path in ("tools/flow.py", ".agents/skills/flow/SKILL.md", ".orchestration/team.json"):
            self.assertTrue((ROOT / path).is_file(), path)
        self.assertEqual(sorted(find_retired(ROOT)), [])

    def test_documented_flow_commands_parse_without_running_the_runtime(self):
        path = ROOT / "tools/flow.py"
        spec = importlib.util.spec_from_file_location("flow_entry", path)
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        seen = set()
        for source in ("AGENTS.md", ".agents/skills/flow/SKILL.md", "docs/flow/README.md",
                       "docs/flow/cutover.md"):
            text = (ROOT / source).read_text(encoding="utf-8")
            for command in re.findall(r"`python3 tools/flow\.py ([^`\n]+)`", text):
                with self.subTest(document=source, command=command):
                    args = shlex.split(command)
                    with patch.object(sys, "argv", [str(path), *args]), redirect_stderr(io.StringIO()), \
                            patch.object(launcher, "verify_release", side_effect=launcher.Refused("TEST")) as stop:
                        launcher.main()
                        stop.assert_called_once()
                    seen.add(args[0])
        self.assertTrue({"doctor", "list", "resume", "next", "start", "renew", "submit",
                         "review", "evidence", "approve", "finish"} <= seen)

    def test_reconnection_is_detected_even_without_a_python_extension(self):
        examples = {
            "AGENTS.md": "Use continue-work",
            ".githooks/pre-push": "python3 tools/swarm_claim.py heartbeat 2",
            ".github/workflows/job.yml": "run: python -m tools.swarm_queue next",
            ".codex/hooks.json": r'{"command":"py -3 tools\\swarm_ops.py"}',
            ".claude/settings.json": '["Bash(python3 tools/swarm_*)"]',
            ".agents/skills/new/SKILL.md": "run pig-sync.sh",
            "tools/bridge.py": "from swarm_lib import GitHub",
            "tools/swarm_seed.py": "",
            ".orchestration/agent.toml": 'source="swarm_config.json"',
            "scripts/lease.timer": "ExecStart=git update-ref refs/heads/claim/12 HEAD",
            "templates/card.md": "run merge-queue",
            "README.md": "python3 tools/swarm_snapshot.py",
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, contents in examples.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(contents, encoding="utf-8")
            self.assertCountEqual([hit.split(":")[0] for hit in find_retired(root)], examples)

    def test_preserve_read_only_history_and_protected_refs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("logs/sessions/session.json", "docs/decisions/history.md"):
                path = root / name
                path.parent.mkdir(parents=True)
                path.write_text("continue-work", encoding="utf-8")
            (root / "README.md").write_text(
                "<!-- STATS:START -->\n| tools/swarm_queue.py | 3 |\n<!-- STATS:END -->\n",
                encoding="utf-8",
            )
            (root / "guards.rules").write_text(
                "deny refs/heads/claim/*\nread swarm:task and swarm_events", encoding="utf-8",
            )
            self.assertEqual(list(find_retired(root)), [])


if __name__ == "__main__":
    unittest.main()
