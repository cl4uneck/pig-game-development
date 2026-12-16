"""tools-tests: the unittest suite for the gates and guards themselves (tests/game_tools)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .common import finding

NESTED_ENV = "PIG_CHECK_NESTED"


def run(repo: Path, ci: bool) -> list[dict]:
    if os.environ.get(NESTED_ENV):
        return [finding("skipped", "already inside tools-tests")]
    env = dict(os.environ, **{NESTED_ENV: "1", "PYTHONDONTWRITEBYTECODE": "1"})
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/game_tools"],
        cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900,
    )
    tail = "\n".join(proc.stdout.strip().splitlines()[-25:])
    if proc.returncode != 0:
        return [finding("error", "unittest failed", "tests/game_tools", output_tail=tail)]
    return [finding("info", tail.splitlines()[-1] if tail else "ok", "tests/game_tools", output_tail=tail)]
