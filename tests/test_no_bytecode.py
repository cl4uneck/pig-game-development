"""Тулзы не должны оставлять __pycache__: его отвергает проверка целостности tools/merge."""
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINE = "sys.dont_write_bytecode = True"


def scripts():
    return sorted(list((ROOT / "tools").glob("*.py")) + list(ROOT.glob(".agents/skills/*/scripts/*.py")))


class NoBytecode(unittest.TestCase):
    def test_static_order(self):
        for p in scripts():
            src = p.read_text(encoding="utf-8")
            tree = ast.parse(src)
            lines = src.splitlines()
            at = next((i for i, l in enumerate(lines) if l.startswith(LINE)), None)
            self.assertIsNotNone(at, f"{p}: нет {LINE}")
            for n in tree.body:
                if isinstance(n, (ast.Import, ast.ImportFrom)) and n.lineno - 1 < at:
                    names = [n.module] if isinstance(n, ast.ImportFrom) else [a.name for a in n.names]
                    for nm in names:
                        self.assertTrue(nm in ("sys", "__future__"), f"{p}: импорт {nm} раньше {LINE}")

    def test_run_leaves_no_pycache(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            shutil.copytree(ROOT / "tools", tmp / "tools", ignore=shutil.ignore_patterns("__pycache__"))
            for p in ROOT.glob(".agents/skills/*/scripts"):
                shutil.copytree(p, tmp / p.relative_to(ROOT), ignore=shutil.ignore_patterns("__pycache__"))
            for p in sorted(list((tmp / "tools").glob("*.py")) + list(tmp.glob(".agents/skills/*/scripts/*.py"))):
                subprocess.run([sys.executable, str(p), "--help"], cwd=tmp, env=env,
                               capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
            found = [str(x) for x in tmp.rglob("__pycache__")] + [str(x) for x in tmp.rglob("*.pyc")]
            self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
