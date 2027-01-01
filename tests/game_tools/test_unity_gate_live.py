"""Red runs of the real Unity gate on a temporary copy of game/ (opt-in: PIG_UNITY_GATE_LIVE=1).

    PIG_UNITY_GATE_LIVE=1 python3 -B -m unittest tests.game_tools.test_unity_gate_live -v

Each case checks out the committed project and its EditMode data dependencies into a temporary repository, copies one
fixture from tests/game_tools/fixtures/unity_gate/<case>/ over it and runs tools/checks/unity_gate.py on that copy.
game/ in the worktree is never touched. Needs the Unity CLI, editor 6000.3.30f1 and a free Unity slot; each case
pays a cold import (~40 s, docs/team/unity-cold-import.md). Reports go to
Reports/runs/<HEAD sha>/unity-red/<case>-<unique id>/ so they can be attached to a PR.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "checks" / "unity_gate.py"
LIVE = os.environ.get("PIG_UNITY_GATE_LIVE") == "1"
SPARSE_PATHS = ("/.gitattributes", "/game/", "/sim/Sim.Core/", "/assets/source/pig/clips.json",
                "/content/deathclips/", "/tools/anim/anim-thresholds.json")
DATA_PATHS = ("assets/source/pig/clips.json", "content/deathclips/crush.none.json",
              "content/deathclips/electric_fence.none.json", "content/deathclips/fight.none.json",
              "tools/anim/anim-thresholds.json")


def head() -> str:
    return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()


def git(repo: Path, *args: str, env: dict | None = None) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          encoding="utf-8", check=True, env=env, timeout=60).stdout.strip()


def export_project(target: Path, sha: str, *, hydrate: bool = False) -> Path:
    # A private repository, not a linked worktree: gate sees the real source commit.
    common = Path(git(ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    git(target, "init", "-q")
    # Git for Windows reads unquoted alternates in the local code page. C-quoted
    # UTF-8 bytes keep non-ASCII source paths independent of that code page.
    path_bytes = common.joinpath("objects").as_posix().encode("utf-8")
    quoted = '"' + ''.join(chr(b) if 32 <= b < 127 and b not in (34, 92)
                           else f"\\{b:03o}" for b in path_bytes) + '"\n'
    (target / ".git/objects/info/alternates").write_bytes(quoted.encode("ascii"))
    git(target, "sparse-checkout", "init", "--no-cone")
    (target / ".git/info/sparse-checkout").write_text("\n".join(SPARSE_PATHS) + "\n", encoding="utf-8")
    git(target, "update-ref", "HEAD", sha)
    env = os.environ.copy()
    if not hydrate:
        env["GIT_LFS_SKIP_SMUDGE"] = "1"
    else:
        env.pop("GIT_LFS_SKIP_SMUDGE", None)
    git(target, "-c", "core.autocrlf=false", "-c", "core.eol=lf", "read-tree", "-mu", "HEAD", env=env)
    for path in DATA_PATHS:
        blob = subprocess.run(["git", "-C", str(ROOT), "show", f"{sha}:{path}"], capture_output=True, check=True, timeout=60).stdout
        if (target / path).read_bytes() != blob:
            raise RuntimeError(f"export dependency differs from source: {path}")
    lfs = json.loads(git(ROOT, "lfs", "ls-files", "--json", sha))["files"]
    for item in lfs:
        name = item["name"]
        if name.startswith(("game/", "sim/Sim.Core/")):
            content = (target / name).read_bytes()
            if hydrate:
                valid = hashlib.sha256(content).hexdigest() == item["oid"]
            else:
                pointer = subprocess.run(["git", "-C", str(ROOT), "show", f"{sha}:{name}"],
                                         capture_output=True, check=True, timeout=60).stdout
                valid = content == pointer
            if not valid:
                raise RuntimeError(f"missing or incorrect LFS content: {name}")
    if git(target, "rev-parse", "HEAD") != sha or git(target, "status", "--porcelain", "--untracked-files=all"):
        raise RuntimeError("export does not match the clean source commit")
    return target / "game"


def fixture_blobs(case: str, sha: str) -> dict[str, bytes]:
    prefix = f"tests/game_tools/fixtures/unity_gate/{case}/"
    paths = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only", "-z", sha, "--", prefix],
                           capture_output=True, check=True, timeout=60).stdout.split(b"\0")
    blobs = {}
    for raw in filter(None, paths):
        path = raw.decode("utf-8")
        if not path.startswith(prefix):
            raise RuntimeError("fixture path outside expected tree")
        blobs[path[len(prefix):]] = subprocess.run(["git", "-C", str(ROOT), "show", f"{sha}:{path}"],
                                                   capture_output=True, check=True, timeout=60).stdout
    if not blobs:
        raise RuntimeError("fixture is missing from source commit")
    return blobs


def fixture_evidence(repo: Path, project: Path, blobs: dict[str, bytes], sha: str) -> dict:
    hashes = {name: hashlib.sha256(content).hexdigest() for name, content in blobs.items()}
    actual = {name: hashlib.sha256((project / name).read_bytes()).hexdigest() for name in hashes}
    status = git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()
    expected = sorted("?? game/" + name for name in hashes)
    if not hashes or actual != hashes or sorted(status) != expected or git(repo, "rev-parse", "HEAD") != sha:
        raise RuntimeError("export fixture or Git status differs from expected")
    return {"source_head": sha, "export_head": sha, "clean_before_fixture": True,
            "fixture_sha256": hashes, "status_after_fixture": status}


def install_fixture(project: Path, blobs: dict[str, bytes]) -> None:
    for name, content in blobs.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def verify_runner(sha: str) -> None:
    for path in (GATE, Path(__file__).resolve()):
        relative = path.relative_to(ROOT).as_posix()
        expected = git(ROOT, "rev-parse", f"{sha}:{relative}")
        actual = git(ROOT, "hash-object", "--path", relative, str(path))
        if actual != expected:
            raise RuntimeError(f"runner differs from source commit: {relative}")


def new_report_dir(parent: Path, case: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{case}-", dir=parent))


class ExportProvenanceTest(unittest.TestCase):
    def test_modified_runner_is_rejected(self):
        from unittest import mock
        with mock.patch(__name__ + ".git", side_effect=["committed", "modified"]):
            with self.assertRaisesRegex(RuntimeError, "runner differs"):
                verify_runner("a" * 40)

    def test_red_fixtures_have_real_head_and_dirty_status(self):
        try:
            sha = head()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("source commit unavailable; Git checkout required")
        for case in ("cs0618", "failing_editmode"):
            with self.subTest(case=case), tempfile.TemporaryDirectory(prefix="unity-gate-offline-") as tmp:
                repo = Path(tmp).resolve()
                project = export_project(repo, sha)
                self.assertEqual(git(repo, "status", "--porcelain", "--untracked-files=all"), "")
                blob = subprocess.run(["git", "-C", str(ROOT), "show", f"{sha}:game/ProjectSettings/ProjectVersion.txt"],
                                      capture_output=True, check=True, timeout=60).stdout
                self.assertEqual((project / "ProjectSettings/ProjectVersion.txt").read_bytes(), blob)
                blobs = fixture_blobs(case, sha)
                install_fixture(project, blobs)
                evidence = fixture_evidence(repo, project, blobs, sha)
                self.assertEqual(evidence["export_head"], sha)
                self.assertTrue(evidence["status_after_fixture"])
                first = next(iter(evidence["fixture_sha256"]))
                (project / first).write_bytes(b"changed")
                with self.assertRaises(RuntimeError):
                    fixture_evidence(repo, project, blobs, sha)

    def test_repeated_reports_preserve_previous_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            first = new_report_dir(parent, "cs0618")
            (first / "gate.json").write_text("original", encoding="utf-8")
            second = new_report_dir(parent, "cs0618")
            self.assertNotEqual(first, second)
            self.assertEqual((first / "gate.json").read_text(encoding="utf-8"), "original")


@unittest.skipUnless(LIVE, "live Unity gate runs are opt-in: PIG_UNITY_GATE_LIVE=1")
class LiveRedGateTest(unittest.TestCase):
    def run_case(self, case: str, steps: str) -> tuple[int, dict, str]:
        sha = head()
        verify_runner(sha)
        report_dir = new_report_dir(ROOT / "Reports" / "runs" / sha / "unity-red", case)
        with tempfile.TemporaryDirectory(prefix=f"unity-gate-{case}-") as tmp:
            copy = Path(tmp).resolve()
            project = export_project(copy, sha, hydrate=True)
            blobs = fixture_blobs(case, sha)
            install_fixture(project, blobs)
            evidence = fixture_evidence(copy, project, blobs, sha)
            verify_runner(sha)
            try:
                proc = subprocess.run([sys.executable, "-B", str(GATE), "--repo", str(copy), "--project", str(project),
                                       "--steps", steps, "--report-dir", str(report_dir),
                                       *(["--red-fixture"] if case == "failing_editmode" else [])],
                                      capture_output=True, text=True, timeout=3600, encoding="utf-8", errors="replace")
            finally:
                verify_runner(sha)
            evidence["gate_exit_code"] = proc.returncode
            evidence["export_head_after"] = git(copy, "rev-parse", "HEAD")
            evidence["status_after_run"] = git(copy, "status", "--porcelain", "--untracked-files=all").splitlines()
            report_dir.mkdir(parents=True, exist_ok=True)
            (report_dir / "provenance.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
            if evidence["export_head_after"] != sha:
                raise RuntimeError("export HEAD changed during gate")
        record = json.loads((report_dir / "gate.json").read_text(encoding="utf-8"))
        self.assertEqual(record["head"], sha)
        self.assertTrue(record["dirty"])
        return proc.returncode, record, proc.stdout + proc.stderr

    def test_red_cs0618_fails_recompile_strict(self):
        code, record, output = self.run_case("cs0618", "recompile,editmode")
        self.assertEqual((code, record["status"]), (1, "fail"), output)
        recompile, editmode = record["steps"]
        self.assertEqual(recompile["status"], "fail", output)
        self.assertIn("CS0618", json.dumps(recompile), output)
        self.assertEqual(editmode["status"], "not-run")
        # The red exit leaves the report log redacted too (second review of PR #770).
        log = Path(record["report_dir"]) / "Editor.log"
        if log.is_file():
            leaked = re.findall(r"-(?:accessToken|hubSessionId)\s+(?!<redacted by unity-gate>)\S+",
                                log.read_text(encoding="utf-8", errors="replace"))
            self.assertEqual(leaked, [], "Hub token left in the red Editor.log")

    def test_red_failing_editmode_test(self):
        code, record, output = self.run_case("failing_editmode", "recompile,editmode")
        self.assertEqual((code, record["status"]), (1, "fail"), output)
        recompile, editmode = record["steps"]
        self.assertEqual(recompile["status"], "pass", output)
        self.assertEqual(editmode["status"], "fail", output)
        failed = [t["name"] for t in editmode["tests"]["failed_tests"]]
        expected = "Pig.GateFixtures.EditMode.GateRedFixture.FailsOnPurpose"
        self.assertIn(expected, failed)
        self.assertNotIn("Pig.GateFixtures.EditMode.GateRedFixture.PassesAlongside", failed)
        self.assertEqual(failed, [expected])
        self.assertEqual((editmode["tests"]["total"], editmode["tests"]["passed"], editmode["tests"]["failed"]), (2, 1, 1))
        cases = ET.parse(Path(record["report_dir"]) / "editmode.xml").findall(".//test-case")
        self.assertEqual(len(cases), 2)
        self.assertEqual({case.get("fullname"): case.get("result") for case in cases}, {
            expected: "Failed",
            "Pig.GateFixtures.EditMode.GateRedFixture.PassesAlongside": "Passed",
        })
        self.assertEqual(record["red_fixture_filter"], "Pig.GateFixtures.EditMode.GateRedFixture")


if __name__ == "__main__":
    unittest.main()
