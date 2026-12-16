#!/usr/bin/env python3
"""Validate the shipped DoDs and exercise the real gate CLIs in a temporary Git repository."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import gate_contract as contract
import gatelib as gl
import run_gate as rg


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")


def invoke(script, *args, cwd, env=None):
    command = [sys.executable, str(Path(__file__).with_name(script)), *map(str, args)]
    result = subprocess.run(command, cwd=cwd, input="", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                            env=env or dict(os.environ, PYTHONIOENCODING="utf-8"))
    if env and env.get("PYTHONIOENCODING") == "cp1251" and not result.stdout.isascii():
        raise ValueError("CLI JSON must be ASCII-safe under cp1251")
    return {"command": command, "exit": result.returncode, "stdout": result.stdout, "stderr": result.stderr}


def expect(report, name, result, rc, field, value, stderr_contains=""):
    report["runs"][name] = result
    output = json.loads(result["stdout"])
    if (result["exit"] != rc or output.get(field) != value
            or stderr_contains not in result["stderr"]):
        raise ValueError(f"{name}: expected exit {rc}, {field}={value!r} and stderr containing {stderr_contains!r}")


def exercise(report, repo):
    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")

    def commit(message):
        git("-c", "user.name=Harness test", "-c", "user.email=harness@example.invalid",
            "-c", "core.hooksPath=" + str(repo / "no-hooks"), "-c", "commit.gpgsign=false",
            "commit", "--quiet", "-m", message)

    git("init", "--quiet")
    git("symbolic-ref", "HEAD", "refs/heads/ветка")
    (repo / ".gitignore").write_text(".evidence/\n", encoding="utf-8")
    (repo / "fixture.txt").write_text("fixture\n", encoding="utf-8")
    (repo / "dod").mkdir()
    dod = repo / "dod/tooling.yaml"
    definition = {
        "type": "tooling", "version": 1, "title": "Harness fixture", "dod_owner": "C",
        "applies_to": ["fixture.txt"],
        "checks": [{
            "id": "fixture.present", "title": "Fixture exists", "impl": "ready", "lane": "any",
            "builtin": {"kind": "files_exist", "paths": ["fixture.txt"]},
            "red_test": "missing fixture",
        }],
        "attachments": [{"path": "proof.txt", "title": "Required proof", "who": "agent"}],
        "human_acceptance": {"who": ["none"], "checklist": []},
    }
    write_json(dod, definition)
    git("add", ".")
    git("-c", "user.name=Harness test", "-c", "user.email=harness@example.invalid",
        "-c", "core.hooksPath=" + str(repo / "no-hooks"), "-c", "commit.gpgsign=false",
        "commit", "--quiet", "-m", "Fixture")

    run = ("run_gate.py", "--type", "tooling", "--task", "fixture", "--dod-dir", dod.parent, "--base", "HEAD")
    verify = ("stop_gate.py", "--task", "fixture", "--verify")
    hook = ("stop_gate.py", "--task", "fixture", "--vendor", "codex")
    evidence = repo / ".evidence/fixture"
    manifest = evidence / "manifest.json"

    def read_manifest():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        errors = contract.manifest_errors(data)
        if errors:
            raise ValueError("runner wrote an invalid manifest: " + "; ".join(errors))
        return data

    expect(report, "red_missing_attachment", invoke(*run, cwd=repo), 1, "overall", "red", "attachment:proof.txt")
    read_manifest()
    expect(report, "red_hook", invoke(*hook, cwd=repo), 0, "decision", "block")
    proof = evidence / "proof.txt"
    proof.write_text("test proof\n", encoding="utf-8")
    expect(report, "green_attachment", invoke(*run, cwd=repo), 0, "overall", "green")
    clean = read_manifest()
    if clean["repo"]["dirty"]:
        raise ValueError("fixture commit should be clean")
    expect(report, "green_verify", invoke(*verify, cwd=repo), 0, "code", "green")
    expect(report, "green_hook", invoke(*hook, cwd=repo), 0, "decision", None)

    # A dirty run is useful while developing, but cannot prove the committed HEAD.
    (repo / "fixture.txt").write_text("uncommitted fixture\n", encoding="utf-8")
    expect(report, "dirty_intermediate_run", invoke(*run, cwd=repo), 0, "overall", "green")
    if not read_manifest()["repo"]["dirty"]:
        raise ValueError("dirty fixture should be recorded as dirty")
    expect(report, "red_dirty_verify", invoke(*verify, cwd=repo), 1, "code", "dirty_tree")
    expect(report, "red_dirty_hook", invoke(*hook, cwd=repo), 0, "decision", "block")
    # The tree hash must enforce the rule even if the boolean is tampered with.
    dirty = read_manifest()
    write_json(manifest, {**dirty, "repo": {**dirty["repo"], "dirty": False}})
    expect(report, "red_hidden_dirty_verify", invoke(*verify, cwd=repo), 1, "code", "dirty_tree")
    git("add", "fixture.txt")
    commit("Commit tested fixture")
    expect(report, "green_committed_run", invoke(*run, cwd=repo), 0, "overall", "green")
    expect(report, "green_committed_verify", invoke(*verify, cwd=repo), 0, "code", "green")
    clean = read_manifest()

    # Simulate Windows' default text decoder independently of this host's locale.
    with patch("locale.getencoding", return_value="cp1251", create=True):
        if Path(gl.repo_root(str(repo))) != repo.resolve():
            raise ValueError("Git output must decode Cyrillic paths as UTF-8")
        if gl.current_branch(str(repo)) != "ветка":
            raise ValueError("Git output must decode Cyrillic branch names as UTF-8")
        gl.head_commit(str(repo))
        gl.worktree_fingerprint(str(repo))
        gl.changed_files(str(repo), "HEAD")
    cp1251 = dict(os.environ, PYTHONIOENCODING="cp1251", PYTHONUTF8="0")
    expect(report, "green_cp1251_fingerprint",
           invoke("run_gate.py", "--fingerprint", cwd=repo, env=cp1251), 0, "tool", "run_gate")
    expect(report, "green_cp1251_verify", invoke(*verify, cwd=repo, env=cp1251), 0, "code", "green")
    # Exercise JSON containing characters outside cp1251, including hook reasons.
    expect(report, "red_cp1251_error_json",
           invoke("run_gate.py", "--type", "несуществующий😀", cwd=repo, env=cp1251),
           2, "status", "error")
    proof.unlink()
    expect(report, "red_cp1251_hook_json", invoke(*hook, cwd=repo, env=cp1251), 0, "decision", "block")
    proof.write_text("test proof\n", encoding="utf-8")

    write_json(manifest, {k: v for k, v in clean.items() if k != "runner"})
    expect(report, "red_missing_manifest_field", invoke(*verify, cwd=repo), 1, "code", "bad_manifest", "/runner: required")
    write_json(manifest, {**clean, "attachments": []})
    expect(report, "red_omitted_attachment", invoke(*verify, cwd=repo), 1, "code", "bad_manifest", "обязательные вложения")
    write_json(manifest, clean)
    proof.unlink()
    expect(report, "red_removed_evidence", invoke(*verify, cwd=repo), 1, "code", "evidence_changed", "proof.txt")
    proof.write_text("test proof\n", encoding="utf-8")
    expect(report, "green_restored_manifest", invoke(*verify, cwd=repo), 0, "code", "green")
    git("-c", "user.name=Harness test", "-c", "user.email=harness@example.invalid",
        "-c", "core.hooksPath=" + str(repo / "no-hooks"), "-c", "commit.gpgsign=false",
        "commit", "--quiet", "--allow-empty", "-m", "New HEAD, same tree")
    expect(report, "red_stale_commit", invoke(*verify, cwd=repo), 1, "code", "stale_commit", "HEAD")
    write_json(dod, {**definition, "checks": []})
    expect(report, "red_invalid_dod", invoke(*run, cwd=repo), 2, "status", "error", "/checks:")
    write_json(dod, definition)
    expect(report, "green_rebuilt_manifest", invoke(*run, cwd=repo), 0, "overall", "green")
    fresh = read_manifest()
    if fresh["repo"]["commit"] == clean["repo"]["commit"]:
        raise ValueError("manifest commit should change even for identical trees")


def exercise_acceptance(report, repo):
    people = repo / "people.json"
    recorded = repo / "recorded.json"
    write_json(people, {"humans": [{"login": "fixture-reviewer", "role": "O", "confirmed": True}]})
    pr = {"user": {"login": "fixture-author"}, "head": {"sha": "current"}}
    review = {"user": {"login": "fixture-reviewer"}, "commit_id": "previous",
              "state": "APPROVED", "submitted_at": "2026-12-12T12:00:00Z"}
    args = ("accept_check.py", "--people", people, "--from-file", recorded, "--require-role", "O")
    write_json(recorded, {"pr": pr, "reviews": [review]})
    expect(report, "red_stale_approval", invoke(*args, cwd=repo), 1, "status", "fail")
    write_json(recorded, {"pr": pr, "reviews": [{**review, "commit_id": "current"}]})
    expect(report, "green_current_approval", invoke(*args, cwd=repo), 0, "status", "pass")


def exercise_run_inputs(report, repo):
    """Reject a run whose HEAD, tree or DoD changes while its checks are running."""
    # A separate repository: other scenarios may extend the tail of exercise() independently.
    def git(*args):
        subprocess.run(["git", "-c", "user.name=Harness test", "-c", "user.email=harness@example.invalid",
                        "-c", "core.hooksPath=no-hooks", "-c", "commit.gpgsign=false", *args],
                       cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")

    repo.mkdir()
    git("init", "--quiet")
    git("symbolic-ref", "HEAD", "refs/heads/main")
    (repo / ".gitignore").write_text(".evidence/\n", encoding="utf-8")
    (repo / "fixture.txt").write_text("fixture\n", encoding="utf-8")
    git("add", ".")
    git("commit", "--quiet", "-m", "Fixture")
    git("checkout", "--quiet", "-b", "ветка")  # main stays the comparison point for Stop.
    present = {"id": "fixture.present", "title": "Fixture exists", "impl": "ready", "lane": "any",
               "builtin": {"kind": "files_exist", "paths": ["fixture.txt"]}, "red_test": "missing fixture"}
    definition = {"type": "tooling", "version": 1, "title": "Harness fixture", "dod_owner": "C",
                  "applies_to": ["fixture.txt"], "checks": [present], "attachments": [],
                  "human_acceptance": {"who": ["none"], "checklist": []}}
    # Keep both DoDs outside Git so their hashes are tested independently of the tree.
    dod_dir = repo.parent / (repo.name + "-dod")
    dod_dir.mkdir()
    primary, extra = dod_dir / "tooling.yaml", dod_dir / "design-data.yaml"
    stub = """
import os, subprocess, sys
from pathlib import Path
action = os.environ['GATE_TEST_ACTION']
if action == 'head':
    subprocess.run(['git', '-c', 'user.name=Harness test', '-c', 'user.email=harness@example.invalid',
                    '-c', 'core.hooksPath=no-hooks', '-c', 'commit.gpgsign=false',
                    'commit', '--quiet', '--allow-empty', '-m', 'New HEAD'], check=True)
elif action == 'input':
    Path(sys.argv[1]).write_text('changed', encoding='utf-8')
elif action == 'evidence':
    Path(sys.argv[2], 'result.txt').write_text('proof', encoding='utf-8')
elif action == 'remove':
    Path(sys.argv[3], 'design-data.yaml').unlink()
else:
    path = Path(sys.argv[3], action + '.yaml')
    path.write_bytes(path.read_bytes() + b' ')
"""
    check = {"id": "fixture.mutate", "title": "Change gate inputs", "impl": "ready", "lane": "any",
             "inputs": {"globs": ["fixture.txt"], "changed_only": False},
             "cmd": ["{python}", "-c", stub, "{inputs}", "{evidence}", str(dod_dir)],
             "red_test": "inputs changed during checks"}
    run = ("run_gate.py", "--type", "tooling,design-data", "--task", "fixture", "--dod-dir", dod_dir, "--base", "HEAD")
    verify = ("stop_gate.py", "--task", "fixture", "--verify")
    for action in ("head", "evidence", "tooling", "design-data", "remove", "input"):
        write_json(primary, {**definition, "checks": [check]})
        write_json(extra, {**definition, "type": "design-data"})
        before = (gl.head_commit(repo), gl.worktree_fingerprint(repo))
        hashes = [gl.sha256_file(p) for p in (primary, extra)]
        result = invoke(*run, cwd=repo, env=dict(os.environ, GATE_TEST_ACTION=action))
        after = (gl.head_commit(repo), gl.worktree_fingerprint(repo))
        manifest = gl.load_json(repo / ".evidence/fixture/manifest.json")
        recorded = manifest["repo"]
        report.setdefault("input_changes", {})[action] = {"before": before, "after": after, "manifest": manifest}
        stable = action == "evidence"
        rc, status = (0, "green") if stable else (1, "red")
        expect(report, f"run_during_{action}", result, rc, "overall", status, "" if stable else "gate.inputs")
        expect(report, f"verify_during_{action}", invoke(*verify, cwd=repo), rc, "code", status)
        if (contract.manifest_errors(manifest) or any(c["status"] != "pass" for c in manifest["checks"])
                or recorded["dirty"] or (recorded["commit"], recorded["worktree_tree"]) != before
                or [ref["sha256"] for ref in [manifest["dod"], *manifest["extra_dods"]]] != hashes):
            raise ValueError(f"{action}: expected successful command and original manifest inputs")
        if (before[0] != after[0], before[1] != after[1]) != (action == "head", action == "input"):
            raise ValueError(f"{action}: unexpected change of HEAD or tree")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="also save the raw subprocess results as JSON")
    args = parser.parse_args()
    report = {"tool": "test_gate", "ok": False, "types": [], "runs": {}}
    try:
        index = contract.load_dods(contract.DOD_DIR, complete=True)
        for key in ("type", "types"):
            schema = contract.MANIFEST_SCHEMA["properties"][key]
            if key == "types":
                schema = schema["items"]
            if set(schema["enum"]) != set(index):
                raise ValueError(f"manifest schema {key} has a different set of types")
        report["types"] = list(index)
        with tempfile.TemporaryDirectory(prefix="pig-harness-") as directory:
            repo = Path(directory) / "Кириллица"
            repo.mkdir()
            exercise(report, repo)
            exercise_run_inputs(report, Path(directory) / "run-inputs")
            exercise_acceptance(report, repo)
        report["ok"] = True
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
        print(exc, file=sys.stderr)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["ok"] else 1


class ChangedFilesAndRenamesTest(unittest.TestCase):
    def _git(self, repo, *args):
        return subprocess.run(
            ["git", *args],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        ).stdout

    def _commit(self, repo, message):
        self._git(
            repo,
            "-c", "user.name=Harness test",
            "-c", "user.email=harness@example.invalid",
            "-c", "core.hooksPath=" + str(repo / "no-hooks"),
            "-c", "commit.gpgsign=false",
            "commit", "--quiet", "-m", message,
        )

    def _init_repo(self, tmp):
        repo = Path(tmp) / "Кириллица репо"
        repo.mkdir()
        self._git(repo, "init", "--quiet")
        self._git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
        self._git(repo, "config", "core.quotePath", "true")
        self._git(repo, "config", "diff.renames", "copies")
        (repo / ".gitignore").write_text(".evidence/\n", encoding="utf-8")
        (repo / "data").mkdir()
        (repo / "other").mkdir()
        src = repo / "data" / "модель с пробелом (v1)!.txt"
        src.write_text("line1\nline2\nline3\n", encoding="utf-8")
        self._git(repo, "add", ".")
        self._commit(repo, "Initial")
        return repo

    def test_committed_rename_and_copy_keep_both_sides_and_literal_names(self):
        with tempfile.TemporaryDirectory(prefix="pig-rename-") as tmp:
            repo = self._init_repo(tmp)
            self._git(repo, "checkout", "-q", "-b", "task/1374-test")
            old_rel = "data/модель с пробелом (v1)!.txt"
            new_rel = "other/новая модель [копия] #1.txt"
            self._git(repo, "mv", old_rel, new_rel)
            copy_rel = "other/дубль @2+3.txt"
            (repo / copy_rel).write_text((repo / new_rel).read_text(encoding="utf-8"), encoding="utf-8")
            self._git(repo, "add", copy_rel)
            self._commit(repo, "Rename and copy")

            changed = gl.changed_files(str(repo), "main")
            self.assertEqual(changed, sorted([old_rel, new_rel, copy_rel]))

    def test_index_and_working_tree_renames_untracked_and_evidence_excluded(self):
        with tempfile.TemporaryDirectory(prefix="pig-wt-") as tmp:
            repo = self._init_repo(tmp)
            old_rel = "data/модель с пробелом (v1)!.txt"
            staged_rel = "other/индекс имя (тест)!.txt"
            self._git(repo, "mv", old_rel, staged_rel)
            # Also add an untracked file with Cyrillic, spaces, and special chars, plus .evidence file
            untracked_rel = "other/неотслеживаемый файл #2 [ok].txt"
            (repo / untracked_rel).write_text("u\n", encoding="utf-8")
            ev_file = repo / ".evidence" / "1374" / "лог файл.txt"
            ev_file.parent.mkdir(parents=True)
            ev_file.write_text("ev\n", encoding="utf-8")

            changed = gl.changed_files(str(repo), "main")
            self.assertEqual(changed, sorted([old_rel, staged_rel, untracked_rel]))
            self.assertFalse(any(p.startswith(".evidence") for p in changed))

            # Now test working-tree-only rename (unstaged delete + untracked target)
            self._commit(repo, "Commit staged rename")
            wt_target = "data/рабочее дерево [new].txt"
            (repo / wt_target).write_text((repo / staged_rel).read_text(encoding="utf-8"), encoding="utf-8")
            (repo / staged_rel).unlink()
            changed_wt = gl.changed_files(str(repo), "HEAD")
            self.assertEqual(changed_wt, sorted([staged_rel, untracked_rel, wt_target]))

    def test_deleted_file_in_matched_not_existing_and_does_not_skip_if_empty(self):
        with tempfile.TemporaryDirectory(prefix="pig-del-") as tmp:
            repo = self._init_repo(tmp)
            # DoDs ship on main; the branch under test carries only the rename,
            # otherwise dod/*.yaml would (correctly) trip gate.scope as outside applies_to.
            dod_dir = repo / "dod"
            dod_dir.mkdir()
            write_json(dod_dir / "design-data.yaml", {
                "type": "design-data", "version": 1, "title": "Data", "dod_owner": "C",
                "applies_to": ["data/**"],
                "owns": ["data/**"],
                "checks": [{
                    "id": "data.check", "title": "Check data", "impl": "ready", "lane": "any",
                    "inputs": {"globs": ["data/*.txt"], "changed_only": True, "if_empty": "skip"},
                    "cmd": ["{python}", "-c", "print('ran')"],
                    "red_test": "data check failed",
                }],
                "attachments": [],
                "human_acceptance": {"who": ["none"], "checklist": []},
            })
            write_json(dod_dir / "tooling.yaml", {
                "type": "tooling", "version": 1, "title": "Tooling", "dod_owner": "C",
                "applies_to": ["other/**"],
                "owns": ["other/**"],
                "checks": [{
                    "id": "tooling.ok", "title": "Tooling ok", "impl": "ready", "lane": "any",
                    "cmd": ["{python}", "-c", "print('ok')"],
                    "red_test": "tooling failed",
                }],
                "attachments": [],
                "human_acceptance": {"who": ["none"], "checklist": []},
            })
            self._git(repo, "add", "dod")
            self._commit(repo, "Add DoDs")
            self._git(repo, "checkout", "-q", "-b", "task/1374-del")

            # Rename data/модель... -> other/перенос.txt across globs
            old_rel = "data/модель с пробелом (v1)!.txt"
            new_rel = "other/перенос файл.txt"
            self._git(repo, "mv", old_rel, new_rel)
            self._commit(repo, "Rename across globs")

            changed = gl.changed_files(str(repo), "main")
            matched, existing = rg.collect_inputs(
                str(repo), {"globs": ["data/*.txt"], "changed_only": True, "if_empty": "skip"}, changed
            )
            self.assertEqual(matched, [old_rel])
            self.assertEqual(existing, [])

            # gate.scope with only --type design-data must fail because new_rel is outside & owned by tooling
            res_data = invoke(
                "run_gate.py", "--type", "design-data", "--task", "1374",
                "--dod-dir", dod_dir, "--base", "main", cwd=repo,
            )
            out_data = json.loads(res_data["stdout"])
            self.assertEqual(res_data["exit"], 1)
            self.assertIn("gate.scope", out_data["red"])

            # gate.scope with only --type tooling must also fail because old_rel is owned by design-data
            res_tool = invoke(
                "run_gate.py", "--type", "tooling", "--task", "1374",
                "--dod-dir", dod_dir, "--base", "main", cwd=repo,
            )
            out_tool = json.loads(res_tool["stdout"])
            self.assertEqual(res_tool["exit"], 1)
            self.assertIn("gate.scope", out_tool["red"])

            # With both types, gate.scope passes and data.check runs (NOT skipped!)
            res_both = invoke(
                "run_gate.py", "--type", "design-data,tooling", "--task", "1374",
                "--dod-dir", dod_dir, "--base", "main", cwd=repo,
            )
            out_both = json.loads(res_both["stdout"])
            self.assertEqual(res_both["exit"], 0)
            self.assertEqual(out_both["overall"], "green")
            manifest = json.loads((repo / ".evidence/1374/manifest.json").read_text(encoding="utf-8"))
            checks_by_id = {c["id"]: c for c in manifest["checks"]}
            self.assertEqual(checks_by_id["data.check"]["status"], "pass")


if __name__ == "__main__":
    sys.exit(main())
