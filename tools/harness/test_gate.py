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
import stop_gate as sg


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
        # Each scenario can set its own comparison point in this disposable repo.
        if args == ("branch", "main"):
            args = ("branch", "-f", "main")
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

    git("branch", "main")  # Stop compares the fixture branch against this initial commit.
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

    # Record actual invocations, including retries, without starting an editor.
    stub = ["{python}", "-c", (
        "import json, os, sys\n"
        "with open(sys.argv[1], 'a') as trace: print(sys.argv[2], file=trace)\n"
        "rc, code = json.loads(os.environ['GATE_REPLIES']).get(sys.argv[2], [0, None])\n"
        "print(json.dumps(dict(errors=[dict(code=code)] if code else [])))\n"
        "sys.exit(rc)"
    ), "{evidence}/trace.txt"]
    first = {"id": "unity.first", "title": "First", "impl": "ready", "lane": "unity-batch",
             "cmd": [*stub, "first"], "red_test": "editor blocked",
             "on_error_code": {"12": "retry", "17": "retry", "18": "needs_human",
                               "OPEN_BLOCKED_BY_DIALOG*": "needs_human"},
             "until_ready_cmd": [*stub, "wait"]}
    second = {"id": "unity.second", "title": "Second", "impl": "ready", "lane": "unity-batch",
              "cmd": [*stub, "second"], "red_test": "editor blocked"}
    other = {**second, "id": "unity.other", "lane": "unity-gui", "cmd": [*stub, "other"]}
    # Keep the Unity profile outside Git so the following checks use the original clean fixture.
    unity_dod = repo.parent / "unity-dod"
    unity_dod.mkdir()
    write_json(unity_dod / "tooling.yaml", {**definition, "checks": [first, other, second]})
    unity_run = ("run_gate.py", "--type", "tooling", "--task", "fixture", "--dod-dir", unity_dod, "--base", "HEAD")
    trace = evidence / "trace.txt"

    def run_unity(name, replies, calls, rc=4, overall="needs_human"):
        trace.unlink(missing_ok=True)
        env = dict(os.environ, GATE_REPLIES=json.dumps(replies), PYTHONIOENCODING="utf-8")
        expect(report, name, invoke(*unity_run, cwd=repo, env=env), rc, "overall", overall)
        actual = trace.read_text(encoding="utf-8").splitlines()
        if actual != calls:
            raise ValueError(f"{name}: expected calls {calls}, got {actual}")
        return {c["id"]: c for c in read_manifest()["checks"]}

    for busy, rc, code in ((None, 18, None), (None, 6, "OPEN_BLOCKED_BY_DIALOG_SAFE_MODE"),
                           (12, 18, None), (17, 6, "OPEN_BLOCKED_BY_DIALOG")):
        name = f"unity_modal_{busy or 'direct'}_{rc}"
        source = "until_ready_cmd" if busy else "cmd"
        replies = {"first": [busy, "BUSY"], "wait": [rc, code]} if busy else {"first": [rc, code]}
        checks = run_unity(name, replies, ["first", "wait", "other"] if busy else ["first", "other"])
        blocked, skipped = checks["unity.first"], checks["unity.second"]
        if (blocked["status"] != "needs_human" or blocked["exit"] != rc or blocked.get("errors0_code") != code
                or blocked["detail"]["source"] != source or checks["unity.other"]["status"] != "pass"
                or skipped["status"] != "skipped" or blocked["id"] not in skipped["reason"]):
            raise ValueError(f"{name}: wrong lane results: {checks}")
        if busy:
            attempt = blocked["attempts"][0]
            if attempt["exit"] != busy or attempt["until_ready"]["exit"] != rc:
                raise ValueError(f"{name}: lost original command or readiness result")
        stop = invoke(*hook, cwd=repo)
        expect(report, name + "_hook", stop, 0, "continue", False)
        decision = json.loads(stop["stdout"])
        if "[needs_human]" not in decision["stopReason"] or "decision" in decision:
            raise ValueError(f"{name}: expected final Stop without retry")

    # A modal dialog also blocks a lane without an explicit policy. Preserve independent failures.
    checks = run_unity("unity_modal_no_policy", {"other": [18, None], "second": [1, None]},
                       ["first", "other", "second"])
    if (checks["unity.other"]["status"] != "needs_human" or checks["unity.second"]["status"] != "fail"
            or read_manifest()["red"] != ["unity.second"]):
        raise ValueError("lost the independent failure alongside a blocked editor")

    run_unity("unity_recovered", {}, ["first", "other", "second"], 0, "green")
    expect(report, "unity_recovered_verify", invoke(*verify, cwd=repo), 0, "code", "green")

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

    # Keep all result mutations on the same clean HEAD, including a committed deletion.
    command = {"title": "Check inputs", "impl": "ready", "lane": "any",
               "cmd": ["{python}", "-c", "pass"], "red_test": "unexpected exit"}
    result_checks = [
        {**definition["checks"][0], "ok_exits": [0, 1]},
        {**command, "id": "fixture.empty", "inputs": {"globs": ["missing.txt"], "if_empty": "skip"}},
        {**command, "id": "fixture.always", "inputs": {"globs": ["missing.txt"], "if_empty": "run"},
         "cmd": ["{python}", "-c", "raise SystemExit(7)"], "ok_exits": [7]},
        {**command, "id": "fixture.deleted", "inputs": {"globs": ["deleted.txt"], "if_empty": "skip"}},
        {**command, "id": "fixture.existing", "inputs": {"globs": ["fixture.txt"], "changed_only": False}},
    ]
    result_dod = repo / "result-dod/tooling.yaml"
    result_dod.parent.mkdir()
    write_json(result_dod, {**definition, "checks": result_checks, "applies_to": ["deleted.txt"]})
    (repo / "deleted.txt").write_text("input", encoding="utf-8")
    git("add", "result-dod", "deleted.txt")
    commit("Add input checks")
    git("branch", "main")
    git("rm", "deleted.txt")
    commit("Delete matching input")
    expect(report, "green_results", invoke("run_gate.py", "--type", "tooling", "--task", "fixture",
           "--dod-dir", result_dod.parent, "--base", "main", cwd=repo), 0, "overall", "green")
    clean = read_manifest()
    report["results_repo"] = clean["repo"]
    checks = {c["id"]: c for c in clean["checks"]}
    if (clean["repo"]["dirty"] or checks["fixture.empty"]["status"] != "skipped"
            or checks["fixture.always"]["exit"] != 7 or checks["fixture.deleted"]["status"] != "pass"):
        raise ValueError("expected a clean run with a valid skip, exit 7 and a checked deletion")

    for cid, field, value in [
        ("fixture.present", "status", "skipped"),
        ("fixture.present", "exit", 1),
        ("gate.scope", "exit", 1),
        ("fixture.always", "exit", 0),
        ("fixture.always", "status", "skipped"),
        ("fixture.deleted", "exit", 1),
        ("fixture.deleted", "status", "skipped"),
        ("fixture.existing", "status", "skipped"),
    ]:
        name = f"red_{cid}_{field}"
        modified = [{**c, field: value} if c["id"] == cid else c for c in clean["checks"]]
        write_json(manifest, {**clean, "checks": modified})
        expect(report, name + "_verify", invoke(*verify, cwd=repo), 1, "code", "bad_manifest", cid)
        expect(report, name + "_hook", invoke(*hook, cwd=repo), 0, "decision", "block")
    write_json(manifest, clean)
    expect(report, "green_results_verify", invoke(*verify, cwd=repo), 0, "code", "green")
    expect(report, "green_results_hook", invoke(*hook, cwd=repo), 0, "decision", None)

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

    # Start a new scenario on the rebuilt HEAD. Losing the comparison point
    # must block even this fresh green manifest.
    git("branch", "main")
    expect(report, "green_before_base_loss", invoke(*verify, cwd=repo), 0, "code", "green")
    git("branch", "-d", "main")
    expect(report, "green_without_base_verify", invoke(*verify, cwd=repo), 1, "code", "unknown_base")
    expect(report, "green_without_base_hook", invoke(*hook, cwd=repo), 0, "decision", "block")

    modal = {"id": "unity.modal", "title": "Modal dialog", "impl": "ready", "lane": "unity-batch",
             "cmd": ["{python}", "-c", "raise SystemExit(18)"], "on_error_code": {"18": "needs_human"},
             "red_test": "editor blocked"}
    write_json(dod, {**definition, "checks": [modal]})
    git("add", "dod")
    commit("Simulate a blocked editor")
    git("branch", "main")
    expect(report, "modal_run", invoke(*run, cwd=repo), 4, "overall", "needs_human")
    blocked = read_manifest()
    expect(report, "modal_before_base_loss", invoke(*verify, cwd=repo), 1, "code", "needs_human", "unity.modal")
    git("branch", "-d", "main")
    expect(report, "modal_without_base_verify", invoke(*verify, cwd=repo), 1, "code", "needs_human", "unity.modal")
    for vendor in ("codex", "claude"):
        stop = invoke("stop_gate.py", "--task", "fixture", "--vendor", vendor, cwd=repo)
        expect(report, "modal_without_base_" + vendor, stop, 0, "continue", False)
        result = json.loads(stop["stdout"])
        state = gl.load_json(evidence / sg.STATE_FILE)
        if ("decision" in result or "[needs_human]" not in result["stopReason"]
                or not state["needs_human"] or state["last_code"] != "needs_human" or state["consecutive_blocks"]):
            raise ValueError(f"{vendor}: lost the modal dialog or requested a retry")

    for name, invalid in (("foreign", {**blocked, "task": "other"}), ("invalid", {"overall": "needs_human"})):
        write_json(manifest, invalid)
        expect(report, name + "_modal_verify", invoke(*verify, cwd=repo), 1, "code", "bad_manifest")
        expect(report, name + "_modal_hook", invoke(*hook, cwd=repo), 0, "decision", "block")

    git("branch", "main")
    # Two checks refer to different lists in the same report. The optional one failed,
    # so its custom list still carries required evidence, just as in run_gate.
    summary = "models/summary.json"
    definition["checks"][0]["report_attachments"] = {"report": summary}
    definition["checks"].append({
        "id": "fixture.optional", "title": "Optional", "impl": "ready", "lane": "any",
        "builtin": {"kind": "files_exist", "paths": ["absent"]}, "required": False,
        "report_attachments": {"report": summary, "key": "images"}, "red_test": "missing file",
    })
    command = {"title": "Optional report", "impl": "ready", "lane": "any", "required": False,
               "cmd": ["{python}", "-c", "pass"], "red_test": "missing report",
               "report_attachments": {"report": summary}}
    definition["checks"].extend([
        {**command, "id": "fixture.no_inputs"},
        {**command, "id": "fixture.force_run", "inputs": {"globs": ["absent"], "if_empty": "run"}},
        {**command, "id": "fixture.match", "inputs": {"globs": ["fixture.txt"], "changed_only": False}},
        {**command, "id": "fixture.skip", "inputs": {"globs": ["absent"]},
         "report_attachments": {"report": "unused.json"}},
    ])
    write_json(dod, definition)
    git("add", "dod")
    commit("Add report attachments")
    exercise_reports(report, repo, run, verify, hook, evidence, summary)


def exercise_reports(report, repo, run, verify, hook, evidence, summary):
    manifest = evidence / "manifest.json"
    source = evidence / summary
    preview = "models/sheets/preview.png"
    image = evidence / preview
    image.parent.mkdir(parents=True)
    image.write_bytes(b"preview")
    other = source.parent / "other.png"
    other.write_bytes(b"other")
    write_json(source, {"attachments": ["sheets/preview.png"] * 2, "images": ["other.png"]})
    digest = gl.sha256_file(source)
    report["fixture_report_sha256"] = digest
    expect(report, "green_report_run", invoke(*run, cwd=repo), 0, "overall", "green")
    clean = gl.load_json(manifest)
    statuses = {c["id"]: c["status"] for c in clean["checks"]}
    if statuses["fixture.optional"] != "fail" or statuses["fixture.skip"] != "skipped":
        raise ValueError("expected an optional failure and a skipped command without a report")
    expect(report, "green_report_verify", invoke(*verify, cwd=repo), 0, "code", "green")
    expect(report, "green_report_hook", invoke(*hook, cwd=repo), 0, "decision", None)

    def without(path):
        return {**clean, **{key: [a for a in clean[key] if a["path"] != path]
                            for key in ("attachments", "files")}}

    image.unlink()
    write_json(manifest, without(preview))
    expect(report, "red_omitted_preview", invoke(*verify, cwd=repo), 1, "code", "bad_manifest", preview)
    write_json(manifest, clean)
    expect(report, "red_missing_preview", invoke(*verify, cwd=repo), 1, "code", "evidence_changed", preview)
    image.write_bytes(b"changed")
    expect(report, "red_changed_preview", invoke(*verify, cwd=repo), 1, "code", "evidence_changed", preview)
    image.write_bytes(b"preview")
    expect(report, "green_restored_preview", invoke(*verify, cwd=repo), 0, "code", "green")
    if gl.sha256_file(source) != digest:
        raise ValueError("fixture report changed during preview checks")
    for name, change in (("optional", {"required": False}), ("hash", {"sha256": "0" * 64})):
        entries = [{**a, **change} if a["path"] == preview else a for a in clean["attachments"]]
        write_json(manifest, {**clean, "attachments": entries})
        expect(report, "red_preview_" + name, invoke(*verify, cwd=repo), 1, "code", "bad_manifest", preview)

    def reject_status(original, cid, status):
        checks = [{**c, "status": status} if c["id"] == cid else c for c in original["checks"]]
        write_json(manifest, {**original, "checks": checks})
        name = f"red_report_{cid}_{status}"
        expect(report, name + "_verify", invoke(*verify, cwd=repo), 1, "code", "bad_manifest", cid)
        expect(report, name + "_hook", invoke(*hook, cwd=repo), 0, "decision", "block")

    other.unlink()
    omitted = without("models/other.png")
    write_json(manifest, omitted)
    expect(report, "red_custom_key", invoke(*verify, cwd=repo), 1, "code", "bad_manifest", "models/other.png")
    for status in ("skipped", "not_run", "needs_human"):
        reject_status(omitted, "fixture.optional", status)
    other.write_bytes(b"other")
    for cid in ("fixture.no_inputs", "fixture.force_run", "fixture.match"):
        reject_status(clean, cid, "skipped")
    write_json(manifest, clean)
    expect(report, "green_restored_report_verify", invoke(*verify, cwd=repo), 0, "code", "green")
    expect(report, "green_restored_report_hook", invoke(*hook, cwd=repo), 0, "decision", None)
    write_json(manifest, without(summary))
    expect(report, "red_unindexed_report", invoke(*verify, cwd=repo), 1, "code", "bad_manifest", summary)

    write_json(manifest, clean)
    # Identical bytes outside the task directory must not satisfy the file index.
    for target in (image, source):
        outside = evidence.parent / target.name
        target.rename(outside)
        try:
            target.symlink_to(outside)
        except OSError:
            outside.rename(target)  # Windows may require privileges to create symlinks.
            break
        expect(report, "red_link_" + target.name, invoke(*verify, cwd=repo),
               1, "code", "evidence_changed", target.name)
        target.unlink()
        outside.rename(target)
    source.write_bytes(b"invalid JSON")
    expect(report, "red_changed_report", invoke(*verify, cwd=repo), 1, "code", "evidence_changed", summary)
    for name, raw in (("invalid_json", b"invalid JSON"), ("missing_list", b"{}"),
                      ("escape", b'{"attachments":["../proof.txt"],"images":[]}')):
        source.write_bytes(raw)
        files = [{**f, "sha256": gl.sha256_file(source), "bytes": len(raw)} if f["path"] == summary else f
                 for f in clean["files"]]
        write_json(manifest, {**clean, "files": files})
        expect(report, "red_report_" + name, invoke(*verify, cwd=repo), 1, "code", "bad_manifest", summary)


def exercise_comparison(report, repo):
    """Compare both Stop interfaces on the same clean task branch without a manifest."""
    env = dict(os.environ, PIG_TASK="", PYTHONIOENCODING="utf-8")
    hook = ("stop_gate.py", "--vendor", "codex")

    def git(*args):
        return gl.git(str(repo), *args)

    def compare(name, code):
        if git("status", "--porcelain"):
            raise ValueError(f"{name}: expected a clean tree")
        verify = invoke("stop_gate.py", "--verify", cwd=repo, env=env)
        expect(report, name + "_verify", verify, 1, "code", code or "no_manifest")
        stop = invoke(*hook, cwd=repo, env=env)
        expect(report, name + "_hook", stop, 0, "decision", "block" if code else None)
        if code and not json.loads(stop["stdout"])["reason"].startswith(f"[stop_gate:{code}]"):
            raise ValueError(f"{name}: wrong Stop reason")

    expect(report, "outside_git", invoke(*hook, cwd=repo.parent, env=env), 0, "decision", None)
    git("init", "--quiet")
    git("symbolic-ref", "HEAD", "refs/heads/main")
    git("config", "user.name", "Harness test")
    git("config", "user.email", "harness@example.invalid")
    git("config", "commit.gpgsign", "false")
    git("config", "core.hooksPath", str(repo / "no-hooks"))
    (repo / ".gitignore").write_text(".evidence/\n", encoding="utf-8")
    git("add", ".gitignore")
    git("commit", "--quiet", "-m", "Initial")
    git("checkout", "-qb", "task/1392-test")
    if sg.evaluate(str(repo), "1392", False)[:2] != (True, "no_changes"):
        raise ValueError("empty comparison should allow Stop with no_changes")
    compare("empty_diff", None)  # --verify always requires a manifest, even when Stop allows.
    (repo / "change.txt").write_text("changed\n", encoding="utf-8")
    git("add", "change.txt")
    git("commit", "--quiet", "-m", "Task change")
    compare("local_main", "no_manifest")
    git("branch", "-m", "main", "trunk")
    compare("missing_base", "unknown_base")
    git("update-ref", "refs/tags/main", "HEAD")
    compare("tag_only", "unknown_base")
    git("update-ref", "refs/remotes/origin/main", "trunk")
    compare("remote_main", "no_manifest")
    unrelated = git("commit-tree", "HEAD^{tree}", "-m", "Unrelated root")
    git("update-ref", "refs/remotes/origin/main", unrelated)
    compare("unrelated_history", "unknown_base")
    git("checkout", "-q", "trunk")
    expect(report, "non_task", invoke(*hook, cwd=repo, env=env), 0, "decision", None)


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


def exercise_code_scope(report, repo):
    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")

    def commit(message):
        git("-c", "user.name=Harness test", "-c", "user.email=harness@example.invalid",
            "-c", "core.hooksPath=" + str(repo / "no-hooks"), "-c", "commit.gpgsign=false",
            "commit", "--quiet", "-m", message)

    git("init", "--quiet")
    git("symbolic-ref", "HEAD", "refs/heads/main")
    (repo / ".gitignore").write_text(".evidence/\nReports/\n", encoding="utf-8")
    git("add", ".gitignore")
    commit("Initial")

    assets = repo / "game/Assets"
    evidence = repo / ".evidence/code-fixture"

    def meta(path, guid):
        path.with_name(path.name + ".meta").write_text(f"guid: {guid:032x}\n", encoding="utf-8")

    def check(name, *, base="HEAD", outside=(), error=""):
        # Only inspect these checks. Planned Unity steps and playtest attachments are independent.
        result = invoke("run_gate.py", "--type", "code", "--task", "code-fixture", "--base", base,
                        "--only", "unity.meta_pairs", cwd=repo)
        report["runs"][name] = result
        if result["exit"] not in (1, 3):
            raise ValueError(f"{name}: unexpected gate result {result}")
        manifest = gl.load_json(evidence / "manifest.json")
        checks = {c["id"]: c for c in manifest["checks"]}
        if not {"gate.scope", "unity.meta_pairs"} <= checks.keys():
            raise ValueError(f"{name}: missing scope or meta check")
        scope, pairs = checks["gate.scope"], checks["unity.meta_pairs"]
        result.update(repo=manifest["repo"], scope=scope, pairs=pairs)
        expected = sorted("game/Assets/" + path for path in outside)
        if scope["exit"] != int(bool(outside)) or scope["detail"]["outside"] != expected:
            raise ValueError(f"{name}: unexpected scope {scope}")
        if pairs.get("exit") != int(bool(error)):
            raise ValueError(f"{name}: unexpected meta check {pairs}")
        result["meta_output"] = (evidence / pairs["log"]).read_text(encoding="utf-8")
        if error and error not in result["meta_output"]:
            raise ValueError(f"{name}: missing diagnostic {error}")

    code = assets / "Code/Runtime"
    code.mkdir(parents=True)
    (assets / "Root.cs").write_text("class Root {}\n", encoding="utf-8")
    meta(assets / "Root.cs", 5)
    meta(code.parent, 1)
    meta(code, 2)
    (code / "New.cs").write_text("class New {}\n", encoding="utf-8")
    write_json(code / "New.asmdef", {"name": "New"})
    meta(code / "New.asmdef", 3)
    check("code_missing_meta", error="asset without .meta")
    meta(code / "New.cs", 3)
    check("code_duplicate_guid", error="duplicate Unity GUID")
    meta(code / "New.cs", 4)
    check("code_added")
    git("add", "game")
    commit("Add code and metadata")
    git("mv", "game/Assets/Code", "game/Assets/Moved")
    git("mv", "game/Assets/Code.meta", "game/Assets/Moved.meta")
    commit("Move code and metadata")
    check("code_moved", base="HEAD^")
    git("rm", "-r", "game/Assets/Moved", "game/Assets/Moved.meta")
    commit("Delete code and metadata")
    check("code_deleted", base="HEAD^")

    meta(assets / "Orphan.cs", 6)
    check("code_orphan", outside=["Orphan.cs.meta"], error=".meta without its asset")
    (assets / "Orphan.cs.meta").unlink()
    (assets / "Root.cs").write_text("class Root { int value; }\n", encoding="utf-8")
    (assets / "Art").mkdir()
    meta(assets / "Art", 7)
    for guid, path in enumerate(("Art/Room.unity", "Art/Pig.prefab"), 8):
        (assets / path).touch()
        meta(assets / path, guid)
    check("code_unrelated_assets", outside=["Art.meta", "Art/Room.unity", "Art/Room.unity.meta",
                                            "Art/Pig.prefab", "Art/Pig.prefab.meta"])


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
            comparison = Path(directory) / "comparison"
            comparison.mkdir()
            exercise_comparison(report, comparison)
            code_scope = Path(directory) / "code-scope"
            code_scope.mkdir()
            exercise_code_scope(report, code_scope)
        report["ok"] = True
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
        print(exc, file=sys.stderr)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["ok"] else 1


class ReportPathsTest(unittest.TestCase):
    def test_invalid_report_entries(self):
        spec = {"report": "models/summary.json"}
        for item in (None, "", "../outside", "/abs", "a//b", "a/./b", "C:/file", "a\\b", "a\0b", "\ud800"):
            with self.subTest(item=item), self.assertRaises(ValueError):
                contract.report_attachment_paths(spec, json.dumps({"attachments": [item]}).encode())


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
