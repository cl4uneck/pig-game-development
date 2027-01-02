"""Commands written in the documents of the branch must be runnable and pass the guard.

1. Every `python3 <path>` / `PY <path>` / `py -3 <path>` names an existing file that
   ast.parse reads (tools/install-agent-guards is a sh wrapper: python3 on it is a
   SyntaxError, the documents must say `tools/install-agent-guards --check`).
2. Every `tools/...` and `gh pr merge ...` command of flow/SKILL.md and
   AGENTS.md (placeholders <...> replaced by stubs) passes .claude/hooks/guard_bash.py
   with code 0 in a clean checkout.
"""
import ast
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
GUARD = REPO / ".claude/hooks/guard_bash.py"
_spec = importlib.util.spec_from_file_location("guard_bash_docs", GUARD)
guard_bash = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard_bash)

DOC_NAMES = ("AGENTS.md", "subagents.md", "skills.md", "library.md")
INTERP = re.compile(r"(?:\bPY|\bpython3?|\bpy -3)\s+([^\s`\"']+)")


def doc_files():
    files = [REPO / n for n in DOC_NAMES if (REPO / n).exists()]
    files += sorted((REPO / ".agents/skills").rglob("SKILL.md"))
    files += sorted(p for p in (REPO / "templates").rglob("*") if p.is_file())
    return files


def script_calls():
    """(document, path as written) of every interpreter call that names a file."""
    out = []
    for f in doc_files():
        text = f.read_text(encoding="utf-8")
        for m in INTERP.finditer(text):
            tok = m.group(1)
            if tok.startswith("-") or "…" in tok or "<" in tok or "$" in tok or "*" in tok:
                continue
            out.append((f.relative_to(REPO).as_posix(), tok))
    return out


def command_spans(path):
    """Inline code spans of a document that start with a tools/ command or gh pr merge."""
    text = (REPO / path).read_text(encoding="utf-8")
    spans = []
    for span in re.findall(r"`([^`\n]+)`", text):
        cmd = span.strip()
        cmd = re.sub(r"^(PY|python3?)\s+", "python3 ", cmd)
        if re.match(r"gh pr merge( |$)", cmd):
            spans.append(re.sub(r"<[^>]*>", "5", cmd))
            continue
        if not re.match(r"(python3 )?tools/[\w.-]+( |$)", cmd):
            continue
        if any(ch in cmd for ch in "…*") or re.match(r"(python3 )?tools/[\w-]+/? *$", cmd) \
                and not (REPO / cmd.split()[-1]).is_file() \
                and "install-agent-guards" not in cmd:
            continue
        cmd = re.sub(r"<[^>]*>", "5", cmd)
        spans.append(cmd)
    return spans


class DocCommandsTest(unittest.TestCase):
    def test_interpreter_calls_name_parsable_files(self):
        calls = script_calls()
        self.assertGreater(len(calls), 20)
        for doc, tok in calls:
            with self.subTest(doc=doc, path=tok):
                rel = tok.replace("\\", "/")
                if rel.startswith("pig-game-development/"):
                    rel = rel[len("pig-game-development/"):]
                target = REPO / rel
                self.assertTrue(target.is_file(), f"{doc}: {tok} не существует")
                ast.parse(target.read_text(encoding="utf-8"), filename=str(target))

    def test_install_agent_guards_is_written_as_wrapper(self):
        for doc in doc_files():
            text = doc.read_text(encoding="utf-8")
            for m in re.finditer(r"(?:python3?|PY|py -3)\s+tools[/\\]install-agent-guards(?!\.py)", text):
                self.fail(f"{doc.name}: {m.group(0)} (используйте tools/install-agent-guards --check)")
        agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`tools/install-agent-guards --check`", agents)
        self.assertIn("`tools\\install-agent-guards.cmd --check`", agents)


class DocCommandsPassGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env_patch = mock.patch.dict(os.environ, {"PIG_GUARD_FORCE": "1"})
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)
        os.environ.pop("PIG_GUARD_MAINTENANCE", None)
        cls.tmp = tempfile.mkdtemp()
        cls.repo = Path(cls.tmp) / "clean"
        cls.repo.mkdir()
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@example.invalid",
                   GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@example.invalid")
        for name in ("tools", ".agents", "AGENTS.md"):
            src = REPO / name
            if src.is_dir():
                shutil.copytree(src, cls.repo / name,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            elif src.is_file():
                shutil.copy2(src, cls.repo / name)
        for args in (["init", "-q", "-b", "task/1"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
            subprocess.run(["git", *args], cwd=cls.repo, env=env, check=True, capture_output=True, timeout=60)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_commands_pass_the_guard(self):
        total = 0
        for doc in ("AGENTS.md", ".agents/skills/flow/SKILL.md"):
            for cmd in command_spans(doc):
                total += 1
                with self.subTest(doc=doc, cmd=cmd):
                    self.assertEqual(guard_bash.evaluate(cmd, str(self.repo)), [], cmd)
        self.assertGreater(total, 30)

    def test_documented_merge_command_passes_the_guard(self):
        expected = {
            ("cl4uneck/pig-game-development", "--merge"),
            ("cl4uneck/pig-game-base", "--squash"),
        }
        for doc in ("AGENTS.md", ".agents/skills/flow/SKILL.md"):
            methods = set()
            for cmd in command_spans(doc):
                if not cmd.startswith("gh pr merge "):
                    continue
                with self.subTest(doc=doc, cmd=cmd):
                    self.assertEqual(guard_bash.evaluate(cmd, str(self.repo)), [], cmd)
                    argv = cmd.split()
                    self.assertIn("--match-head-commit", argv)
                    repo = argv[argv.index("--repo") + 1]
                    methods.update((repo, flag) for flag in argv if flag in {"--merge", "--squash", "--rebase"})
            self.assertEqual(methods, expected, doc)

    def test_install_agent_guards_check_passes(self):
        self.assertEqual(guard_bash.evaluate("tools/install-agent-guards --check",
                                             str(self.repo)), [])
        self.assertEqual(guard_bash.evaluate("python3 tools/install-agent-guards.py --check",
                                             str(self.repo)), [])


if __name__ == "__main__":
    unittest.main()
