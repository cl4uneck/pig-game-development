#!/usr/bin/env python3
"""Validate the shipped DoDs and exercise the real gate CLIs in a temporary Git repository."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
import gate_contract as contract
import gatelib as gl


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


if __name__ == "__main__":
    sys.exit(main())
