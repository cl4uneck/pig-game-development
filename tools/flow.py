#!/usr/bin/env python3
"""Verify an external Flow package and invoke its Team CLI without a shell."""

import sys
sys.dont_write_bytecode = True

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

PROJECT = "pig-game-development"
VERSION = "1.6.3"
SETTINGS = ("FLOW_HOME", "FLOW_MANIFEST_SHA256", "T3_FLOW_PROFILE")
PILOT = "synthetic-pilot"
SOURCE = "github:github.com:999001:10001"
OPERATIONS = ("doctor", "status", "telemetry-test", "list", "next", "resume", "renew", "release", "transfer",
              "checkpoint", "start", "submit", "review", "evidence", "approve",
              "finish", "pause", "activate", "defer-handoff", "resolve", "migrate", "ingest")
RUNTIME = {"engine", "workflows", "paths", "shared", "cli", "telemetry", "server",
           "collab", "isolation", "unity", "examples", "tools"}
REQUIRED = {"cli/main.ts", "cli/coordinate.ts", "cli/ingest.ts", "collab/dispatch.ts",
            "flow.json", "triage.ts"}


class Refused(Exception):
    """A fixed diagnostic suitable for display without paths, payloads or tokens."""

    def __init__(self, code, failed=None):
        super().__init__(code)
        # Never discard an unknown failure and accidentally leave a version-only diagnosis.
        known = {"project.policy.FLOW_VERSION_MISMATCH", "journal.local", "journal.executor",
                 "flow.integrity", "flow.install", "policy.server", "project.team-rules",
                 "project.policy.ROLE_UNASSIGNED", "project.models", "state.dir", "profile"}
        self.failed = tuple(item if isinstance(item, str) and item in known else "unknown"
                            for item in failed) if isinstance(failed, list) else ()


def require(condition, code="INVALID_RESPONSE"):
    if not condition:
        raise Refused(code)


def parse_json(data):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "DUPLICATE_JSON_KEY")
        return result
    return json.loads(data, object_pairs_hook=unique)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked_path(path, *, external=False):
    path = Path(path)
    require(".." not in path.parts, "UNSAFE_PATH")
    path = path.absolute()
    allowed_darwin_links = {"/tmp": "/private/tmp", "/var": "/private/var"}
    for entry in (path, *path.parents):
        is_allowed_darwin_root = (
            sys.platform == "darwin"
            and str(entry) in allowed_darwin_links
            and os.path.realpath(str(entry)) == allowed_darwin_links[str(entry)]
        )
        require(
            (is_allowed_darwin_root or not entry.is_symlink())
            and not getattr(entry, "is_junction", lambda: False)(),
            "UNSAFE_PATH",
        )
        if external:
            require(not os.path.lexists(entry / ".git") and entry.name != ".git", "GIT_STATE_FORBIDDEN")
    return path


def regular(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1, "UNSAFE_FILE")
    return path


def settings():
    # Never mix an explicit environment with a different stored installation.
    if any(name in os.environ for name in SETTINGS):
        return os.environ
    path = checked_path(Path.home() / ".180-days-flow" / "active.json", external=True)
    if not path.exists():
        return {}
    for entry in (path.parent, regular(path)):
        st = entry.stat()
        require(os.name == "nt" or (st.st_uid == os.getuid() and not st.st_mode & 0o077),
                "PRIVATE_FILE_REQUIRED")
    data = parse_json(path.read_bytes())
    require(isinstance(data, dict) and data.keys() == set(SETTINGS), "INVALID_SETTINGS")
    return data


def configured(name, *, external=False):
    path = Path(settings().get(name, ""))
    require(path.is_absolute(), "MISSING_" + name)
    path = checked_path(path, external=external)
    require(path.is_dir(), "INVALID_" + name)
    return path


def verify_release(home=None, expected=None, *, version=VERSION):
    if home is None:
        home = configured("FLOW_HOME")
        expected = settings().get("FLOW_MANIFEST_SHA256", "")
    require(re.fullmatch("[0-9a-f]{64}", expected), "MISSING_MANIFEST_DIGEST")
    raw = regular(home / "flow-manifest.json").read_bytes()
    require(digest(raw) == expected, "MANIFEST_MISMATCH")
    manifest = parse_json(raw)
    require(manifest["schemaVersion"] == 1 and manifest["name"] == "t3-multi-agent-workflow"
            and manifest["version"] == version
            and re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", manifest["sourceSha"]), "UNSUPPORTED_RELEASE")
    files = manifest["files"]
    require(isinstance(files, dict) and REQUIRED <= files.keys(), "INCOMPLETE_RELEASE")
    # Walk the actual release. Never use a manifest entry as a filesystem path.
    found = set()

    def fail_walk(_error):
        raise Refused("UNREADABLE_RELEASE")

    for parent, dirs, names in os.walk(home, onerror=fail_walk):
        directory = Path(parent)
        for name in dirs:
            checked_path(directory / name)
            if directory == home:
                require(name in RUNTIME | {"tests", "docs"}, "UNLISTED_DIRECTORY")
        for name in names:
            path = regular(directory / name)
            rel = path.relative_to(home).as_posix()
            if rel in {"README.md", ".gitignore", "flow-manifest.json"} or rel.startswith(("docs/", "tests/")):
                continue
            require(rel in files and digest(path.read_bytes()) == files[rel], "RUNTIME_MISMATCH")
            found.add(rel)
    require(found == files.keys() and RUNTIME <= {p.split("/")[0] for p in found}, "INCOMPLETE_RELEASE")
    info = parse_json((home / "flow.json").read_bytes())
    require(info["name"] == manifest["name"] and info["version"] == manifest["version"], "UNSUPPORTED_RELEASE")
    return home


def runtime(home):
    # Do not inherit Node preloads, Git overrides or credentials from the shell.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USERPROFILE", "SystemRoot", "TEMP", "TMP", "LANG")
           if k in os.environ}
    node = shutil.which("node")
    require(node and Path(node).is_absolute() and not node.lower().endswith((".cmd", ".bat")), "NODE_REQUIRED")

    def invoke(args, timeout):
        return subprocess.run([node, *map(str, args)], cwd=home, env=env, shell=False,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=False)

    version = invoke(["--version"], 10)
    match = re.fullmatch(rb"v([0-9]+)\.[0-9]+\.[0-9]+", version.stdout.strip())
    require(version.returncode == 0 and match and int(match[1]) >= 24, "NODE_24_REQUIRED")

    def run(command, *args):
        proc = invoke(["cli/main.ts", command, *args, "--json"], 60)
        result = parse_json(proc.stdout)
        require(isinstance(result, dict) and result.get("command") == command, "INVALID_RESPONSE")
        if proc.returncode or result.get("ok") is not True:
            code = result.get("code")
            check = result.get("selfCheck")
            failed = check.get("failed") if isinstance(check, dict) and check.get("ok") is False else None
            raise Refused(code if isinstance(code, str) and re.fullmatch("[A-Z][A-Z_0-9]{1,62}", code)
                          else "FLOW_FAILED", failed)
        return result
    return run


def synthetic(path):
    item = parse_json(regular(path).read_bytes())
    require(isinstance(item, dict) and set(item) == {
        "id", "number", "state", "labels", "user", "html_url", "title", "body", "repository", "updated_at"
    } and type(item["id"]) is int and item["id"] == 10001 and type(item["number"]) is int and item["number"] == 42
        and item["state"] == "open" and item["html_url"] == "https://github.com/example/synthetic/issues/42"
        and item["repository"] == {"id": 999001, "full_name": "example/synthetic"}
        and item["user"] == {"login": "synthetic-user"}
        and item["labels"] == [{"name": "type:task"}, {"name": "status:ready"}]
        and all(isinstance(item[k], str) and item[k].startswith("[SYNTHETIC] ")
                and item[k] == item[k].strip() and len(item[k]) <= 1024 for k in ("title", "body"))
        and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", item["updated_at"]), "SYNTHETIC_ONLY")
    markers = re.findall(r"<!--\s*(?:swarm|flow):task\s+(\{.*?\})\s*-->", item["body"], re.DOTALL)
    require(len(markers) == 1 and item["body"].count("<!--") == 1, "TASK_MARKER_REQUIRED")
    meta = parse_json(markers[0])
    require(meta == {"id": "SYNTHETIC", "depends_on": [], "files": ["tools/demo.py"],
                     "unity_editor": False, "repo": "development", "role": "tool-engineer",
                     "size": "S", "for": None} and meta["unity_editor"] is False
            and item["title"].startswith("[" + meta["id"] + "] "), "INVALID_TASK_META")
    datetime.datetime.strptime(item["updated_at"], "%Y-%m-%dT%H:%M:%SZ")
    return item


def ingest(run, home, args):
    require(args.input and args.state_dir and not args.worktree, "INGEST_ARGS")
    item = synthetic(checked_path(args.input))
    state = checked_path(args.state_dir, external=True)
    require(state != home and home not in state.parents, "UNSAFE_PATH")
    queue = checked_path(state / "queues" / (digest(PILOT.encode()) + ".json"), external=True)
    for suffix in ("", ".lock.db", ".lock.db-wal", ".lock.db-shm", ".lock.db-journal"):
        file = Path(str(queue) + suffix)
        if os.path.lexists(file):
            regular(file)
    before = None
    if queue.exists():
        previous = parse_json(queue.read_bytes())
        require(previous["schemaVersion"] == 1 and previous["project"] == PILOT
                and set(previous["records"]) == {SOURCE}, "FOREIGN_QUEUE")
        before = previous["records"][SOURCE]
    # The CLI receives the validated bytes even if the supplied file changes.
    with tempfile.TemporaryDirectory(prefix="flow fixture ") as tmp:
        source = Path(tmp) / "issue.json"
        source.write_text(json.dumps(item), encoding="utf-8")
        result = run("ingest", "--input", source, "--state-dir", state, "--project", PILOT,
                     "--host", "github.com", "--repo-id", "999001")
    require(result["project"] == PILOT and Path(result["queuePath"]) == queue and
            len(result["identities"]) == 1, "QUEUE_MISMATCH")
    identity = result["identities"][0]
    current = parse_json(regular(queue).read_bytes())
    require(current["schemaVersion"] == 1 and current["project"] == PILOT and
            set(current["records"]) == {SOURCE}, "QUEUE_MISMATCH")
    record = current["records"][SOURCE]
    require(all(row["sourceId"] == SOURCE and row["kind"] == "github" and row["issueId"] == "10001"
                for row in (record, identity)) and record["repoId"] == "999001" and
            record["host"] == "github.com", "IDENTITY_MISMATCH")
    require(record["needsRefetch"] is False and identity["needsRefetch"] is False
            and result["totals"]["staleEvents"] == 0, "REFETCH_REQUIRED")
    content = dict(title=item["title"], body=item["body"], labels=["status:ready", "type:task"],
                   state=item["state"], url=item["html_url"])
    fingerprint = digest(json.dumps(content, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode())
    changed = before is None or before["snapshotHash"] != fingerprint
    revision = (before["revision"] if before else 0) + int(changed)
    require(record["snapshot"] == dict(content, updatedAt=item["updated_at"], author=item["user"]["login"])
            and record["snapshotHash"] == fingerprint and identity["title"] == item["title"]
            and record["revision"] == identity["revision"] == revision and identity["changed"] is changed
            and result["totals"] == dict(inQueue=1, imported=1, staleEvents=0, pullRequestsSkipped=0,
                                         changed=int(changed), revisionsBumped=int(changed)), "QUEUE_MISMATCH")
    return dict(ok=True, command="ingest", project=PILOT, sourceId=SOURCE, revision=revision,
                changed=changed, needsRefetch=False, queuePath=queue.relative_to(state).as_posix(),
                totals=result["totals"])


def delivery(run, profile, probe=False):
    report = run("telemetry", "test" if probe else "status", "--project", PROJECT, "--profile", profile)
    if probe:
        require(report["projectId"] == PROJECT and report["status"] == "verified", "PROBE_NOT_VERIFIED")
        totals = report["comparison"]
        return dict(status="verified", eventId=report["eventId"], totalsMatch=totals["matches"],
                    localEvents=totals["events"], received=totals["receiver"]["count"],
                    probes=totals["receiver"]["probes"])
    project, = report["projects"]
    require(project["projectId"] == PROJECT and project["mode"] == "team", "PROJECT_MISMATCH")
    keys = ("queued", "delivered", "overflow", "conflicts", "oldestPendingAgeMs", "lastDeliveryAgeMs",
            "nextAttemptAt", "lastError")
    queue = project["queue"] or {}
    return dict(enabled=project["enabled"], journalOk=project["journal"]["ok"],
                queue={k: queue[k] for k in keys if k in queue})


def coordinate(run, args):
    require(not args.state_dir and bool(args.worktree) == (args.op in ("start", "submit")), "COORDINATE_ARGS")
    profile = configured("T3_FLOW_PROFILE", external=True)
    if args.op in ("status", "telemetry-test"):
        require(not args.input, "COORDINATE_ARGS")
        return dict(ok=True, command=args.op, project=PROJECT,
                    delivery=delivery(run, profile, probe=args.op == "telemetry-test"))
    command = ["--project", PROJECT, "--op", args.op, "--profile", profile]
    if args.input:
        command.extend(["--input", regular(checked_path(args.input))])
    if args.worktree:
        command.extend(["--worktree", checked_path(args.worktree)])
    result = run("coordinate", *command)
    require(result.get("project") == PROJECT, "PROJECT_MISMATCH")
    if args.op == "doctor":
        require(result.get("version") == VERSION, "UNSUPPORTED_RELEASE")
    else:
        require(result.get("op") == args.op, "OP_MISMATCH")
    # Exclude arbitrary issue metadata, inherited history and service diagnostics.
    public = {k: result[k] for k in ("ok", "command", "project", "op", "actor", "version", "rulesHash",
                                    "active", "imported", "ttlMs") if k in result}
    keys = ("id", "number", "issueId", "status", "owner", "fence", "expiresAt", "handoffRequired",
            "depends", "zones", "unity", "priority", "checkpoint", "baseSha", "branch", "sha", "pr",
            "reviewer", "approvedBy", "recipient", "humanOnly")
    for key in ("tasks", "task"):
        if key in result:
            rows = result[key] if key == "tasks" else [result[key]]
            brief = [{k: row[k] for k in keys if k in row} for row in rows]
            public[key] = brief if key == "tasks" else brief[0]
    if args.op == "doctor":
        public["delivery"] = delivery(run, profile)
    return public


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused("INVALID_ARGUMENTS")


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("op", choices=OPERATIONS)
    parser.add_argument("--input")
    parser.add_argument("--worktree")
    parser.add_argument("--state-dir", help="external state for synthetic ingest only")
    failed = ()
    try:
        args = parser.parse_args()
        home = verify_release()
        run = runtime(home)
        result = ingest(run, home, args) if args.op == "ingest" else coordinate(run, args)
        print(json.dumps(result))
        return 0
    except Refused as exc:
        code = str(exc)
        failed = exc.failed
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError, subprocess.SubprocessError):
        code = "FLOW_UNAVAILABLE_OR_INVALID"
    recovery = ("Review tools/flow_setup.py --help. Check Flow " + VERSION + ", FLOW_HOME, FLOW_MANIFEST_SHA256 "
                "and Node.js 24+. For Team, check T3_FLOW_PROFILE and the coordinator, then run "
                "python3 tools/flow.py doctor and list before retrying a write.")
    error = dict(ok=False, code=code, recovery=recovery)
    if failed:
        error["failed"] = list(failed)
    if code == "UNSUPPORTED_RELEASE":
        error["hint"] = "Run: python3 tools/flow_setup.py --upgrade"
    print(json.dumps(error), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
