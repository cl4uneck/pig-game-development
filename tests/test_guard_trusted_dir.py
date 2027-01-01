"""Regression tests for the directory check in the guard's tool trust decision."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_guard_main import GUARD, git_env, guard_bash, make_repo  # noqa: E402


class TrustedToolDirectoryTest(unittest.TestCase):
    def setUp(self):
        tmp_obj = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_obj.cleanup)
        tmp = tmp_obj.name
        self.env = git_env(tmp)
        self.repo = make_repo(tmp, "repo", "task/test", env=self.env)
        self.write(".gitignore", "__pycache__/\n*.pyc\nignored/\n")
        self.write("tools/report.py")
        self.write("tools/helpers.py")
        self.write(".agents/skills/report/scripts/run.py")
        self.git("add", ".")
        self.git("commit", "-qm", "Add trusted scripts")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env,
                              check=True, capture_output=True, timeout=60)

    def write(self, rel, text=""):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def trusted(self, script="tools/report.py"):
        return guard_bash.is_trusted_tool(str(self.repo), script)

    def test_clean_tools_and_unrelated_files_stay_trusted(self):
        self.assertTrue(self.trusted())
        self.write("tools/notes.txt")
        self.write("tools/ignored/local.txt")
        (self.repo / "tools/__pycache__").mkdir()
        self.write("outside/helper.py")
        self.assertTrue(self.trusted())

    def test_untracked_import_files_revoke_trust(self):
        for rel in ("module.py", "package/nested/__init__.py", "file with spaces.pyw",
                    "local.pyc", "extra.pth", "native.so", "native.pyd"):
            with self.subTest(path=rel):
                entry = self.write(f"tools/{rel}")
                try:
                    self.assertFalse(self.trusted())
                finally:
                    entry.unlink()

    def test_hook_scans_tracked_script_when_neighbor_revokes_trust(self):
        # A harmless string triggers the content scanner; the script is never run.
        self.git("rm", "tools/helpers.py")
        self.write("tools/report.py", "example = 'git push origin main'\n")
        self.git("add", "tools/report.py")
        self.git("commit", "-qm", "Add content scanner fixture")
        payload = json.dumps({
            "tool_name": "Bash", "cwd": str(self.repo),
            "tool_input": {"command": "python3 tools/report.py"},
        })

        def run_hook():
            return subprocess.run(
                [sys.executable, str(GUARD)], input=payload, cwd=self.repo,
                env=dict(self.env, PIG_GUARD_FORCE="1", PYTHONIOENCODING="utf-8"),
                capture_output=True, encoding="utf-8", check=False,
                timeout=60,
            )

        clean = run_hook()
        self.assertEqual((clean.returncode, clean.stderr), (0, ""))
        self.write("tools/local.py", "# Untracked neighboring module\n")
        untrusted = run_hook()
        self.assertEqual(untrusted.returncode, 2, untrusted.stderr)
        self.assertIn("скрипт tools/report.py (python3) содержит слияние через API мимо gh pr merge, push в main",
                      untrusted.stderr)

    def test_ignored_source_revokes_trust(self):
        self.write("tools/ignored/local.py")
        self.assertFalse(self.trusted())

    def test_ignored_bytecode_cache_revokes_trust(self):
        self.write("tools/__pycache__/helpers.cpython-312.pyc")
        self.assertFalse(self.trusted())

    def test_modified_tracked_import_revokes_trust(self):
        self.write("tools/helpers.py", "# updated\n")
        self.assertFalse(self.trusted())
        self.git("add", "tools/helpers.py")
        self.assertFalse(self.trusted())

    def test_skill_checks_its_own_script_directory(self):
        script = ".agents/skills/report/scripts/run.py"
        self.write("tools/local.py")
        self.assertTrue(self.trusted(script))
        self.write(".agents/skills/report/scripts/package/helper.py")
        self.assertFalse(self.trusted(script))

    def test_status_failure_revokes_trust(self):
        run_git = subprocess.run

        def fail_status(args, **kwargs):
            if "status" in args:
                return subprocess.CompletedProcess(args, 128, stdout=b"")
            return run_git(args, **kwargs)

        with patch.object(guard_bash.subprocess, "run", side_effect=fail_status):
            self.assertFalse(self.trusted())


if __name__ == "__main__":
    unittest.main()
