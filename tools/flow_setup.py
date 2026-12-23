#!/usr/bin/env python3
"""Preview, install or update a private 180 DAYS Team profile. See docs/flow/README.md."""

import sys
sys.dont_write_bytecode = True

import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import flow
from flow import PROJECT, VERSION, Refused, checked_path, digest, parse_json, regular, require


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def outside(value):
    require(Path(value).is_absolute(), "ABSOLUTE_PATH_REQUIRED")
    return checked_path(value, external=True)


def restricted(path):
    """Only trust private files and directories owned by this participant."""
    if os.name == "nt":
        # Windows mode bits do not reflect DACLs. Pass the path as data, never as script text.
        # S-1-3-4 (OWNER RIGHTS) stands for the owner, who is checked first. Python 3.12+ grants it on
        # the directories of tempfile and mkdir(mode=0o700).
        check = """
$ErrorActionPreference='Stop'
$acl=Get-Acl -LiteralPath $env:FLOW_ACL_PATH
$me=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$sid=[Security.Principal.SecurityIdentifier]
if ($acl.GetOwner($sid).Value -ne $me) {exit 1}
foreach ($r in $acl.GetAccessRules($true,$true,$sid)) {
  if ($r.AccessControlType -eq 'Allow' -and $r.IdentityReference.Value -notin @($me,'S-1-5-18','S-1-5-32-544','S-1-3-0','S-1-3-4')) {exit 1}
}
"""
        powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        # Windows PowerShell cannot load Get-Acl with the module path of PowerShell 7. Let it use its own.
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", check],
                                env={**env, "FLOW_ACL_PATH": str(path)}, capture_output=True, timeout=15)
        require(result.returncode == 0, "PRIVATE_ACL_REQUIRED")
    else:
        st = path.stat()
        require(st.st_uid == os.getuid() and not st.st_mode & 0o077, "PRIVATE_FILE_REQUIRED")
    return path


def private_json(path):
    return parse_json(restricted(regular(outside(path))).read_bytes())


def save(path, value):
    outside(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staged = Path(tmp.name)
        tmp.write(json.dumps(value).encode() + b"\n")
    try:
        restricted(staged).replace(path)
    finally:
        staged.unlink(missing_ok=True)


def configuration(args):
    path = outside(args.config)
    restricted(path.parent)
    cfg = private_json(path)
    required = {"profile", "coordinator", "coordinatorTokenFile", "receiver", "receiverTokenFile",
                "recipient", "actor", "manifestSha256"}
    require(isinstance(cfg, dict) and set(cfg) in (required, required | {"archive", "archiveSha256"})
            and all(isinstance(v, str) and v for v in cfg.values()), "INVALID_CONFIG")
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,62}", cfg["actor"]) and
            re.fullmatch(r"[\w .-]{1,80}", cfg["recipient"]), "INVALID_IDENTITY")
    require(re.fullmatch("[a-f0-9]{64}", cfg["manifestSha256"]), "INVALID_DIGEST")
    tokens = []
    for name in ("coordinator", "receiver"):
        url = urlsplit(cfg[name])
        require(url.hostname and url.netloc.isascii() and re.fullmatch(r"[a-zA-Z0-9.\-:\[\]]+", url.netloc)
                and url.port != 0 and not url.query and not url.fragment and url.path in ("", "/")
                and (url.scheme == "https" or (args.allow_loopback and url.scheme == "http"
                                               and url.hostname == "127.0.0.1")), "HTTPS_ORIGIN_REQUIRED")
        key = outside(cfg[name + "TokenFile"])
        restricted(key.parent)
        token = restricted(regular(key)).read_text(encoding="ascii").strip()
        require(re.fullmatch(r"[A-Za-z0-9._~+/-]{32,512}=*", token)
                and not any(token in cfg[k] for k in ("coordinator", "receiver", "actor", "recipient")),
                "INVALID_CREDENTIAL")
        tokens.append(token)
    require(tokens[0] != tokens[1], "SEPARATE_CREDENTIALS_REQUIRED")
    profile = outside(cfg["profile"])
    restricted(profile if profile.exists() else profile.parent)
    return cfg, profile, digest(tokens[1].encode())


def extract(cfg, dest):
    archive = regular(outside(cfg["archive"]))
    require(archive.stat().st_size <= 64 * 1024**2, "ARCHIVE_TOO_LARGE")
    data = archive.read_bytes()
    require(digest(data) == cfg["archiveSha256"], "ARCHIVE_MISMATCH")
    prefix = "t3-multi-agent-workflow-" + VERSION
    budget = 128 * 1024**2
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive:
            parts = member.name.split("/")
            budget -= member.size
            require(member.isreg() and not member.issparse() and 0 <= member.size and budget >= 0
                    and len(seen) < 4096 and member.name.lower() not in seen
                    and len(parts) >= 2 and parts[0] == prefix
                    and all(re.fullmatch(r"[A-Za-z0-9_.-]+", p) and not p.endswith(".")
                            and not re.fullmatch(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", p)
                            for p in parts), "UNSAFE_ARCHIVE")
            seen.add(member.name.lower())
            # Install only manifest-covered runtime files. Documentation stays in the archive.
            if parts[1] in {"tests", "docs", ".gitignore", "README.md"}:
                continue
            file = dest.joinpath(*parts[1:])
            file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with archive.extractfile(member) as source, file.open("xb") as target:
                target.write(source.read())


@contextlib.contextmanager
def release(cfg, base, install):
    pin = cfg["manifestSha256"]
    home = outside(base / ("flow-" + pin))
    if home.exists():
        yield flow.verify_release(restricted(home), pin)
        return
    require("archive" in cfg, "NEED_TRUSTED_ARCHIVE")
    with tempfile.TemporaryDirectory(dir=base) as stage:
        staged = Path(stage)
        extract(cfg, staged)
        flow.verify_release(staged, pin)
        if install:
            staged.rename(home)
        yield home if install else staged


def checkout():
    def git(*args):
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "HOME", "USERPROFILE") if k in os.environ}
        return subprocess.run(["git", "--no-replace-objects", *args], env=env, cwd=ROOT,
                              capture_output=True, check=True, timeout=15).stdout

    sha = git("rev-parse", "HEAD").decode().strip()
    require(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha), "UNPINNED_REPOSITORY")
    rules = parse_json(git("show", sha + ":.orchestration/team.json"))
    require(rules == parse_json(regular(ROOT / ".orchestration/team.json").read_bytes())
            and rules["projectId"] == PROJECT and rules["flowVersion"] == "=" + VERSION
            and rules["journal"]["delivery"] == "team-receiver", "REVIEW_TEAM_RULES")
    answers = parse_json(git("show", sha + ":docs/flow/setup.example.json"))
    require(answers["project"]["id"] == PROJECT and answers["project"]["mode"] == "team", "TEAM_REQUIRED")
    answers["project"].update(repo=str(ROOT), sha=sha)
    return sha, rules, answers


def changed(old, new):
    return sorted(key for key in old.keys() | new.keys() if old.get(key) != new.get(key))


def previous(profile):
    if not (profile / "profile.json").exists():
        return None, {}
    data = private_json(profile / "profile.json")
    require(set(data["projects"]) == {PROJECT} and data["projects"][PROJECT]["mode"] == "team",
            "DEDICATED_TEAM_PROFILE_REQUIRED")
    pin = data["projects"][PROJECT]["team"]["rulesHash"]
    require(re.fullmatch("[a-f0-9]{64}", pin), "UNSAFE_PIN")
    rules = private_json(outside(data["paths"]["stateDir"]) / "config/team" / PROJECT / (pin + ".json"))
    require(fingerprint(rules) == pin, "INVALID_PREVIOUS_RULES")
    return pin, rules


def install_watch(home, profile):
    node = shutil.which("node")
    require(node and Path(node).is_absolute() and not node.lower().endswith((".bat", ".cmd")), "NODE_REQUIRED")
    # The service manager needs the participant's login session and system bus.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USERPROFILE", "SystemRoot", "LOCALAPPDATA",
           "APPDATA", "TEMP", "TMP", "LANG", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") if k in os.environ}
    result = subprocess.run([node, regular(home / "tools/watch-service.ts"), "install", "--project",
                             PROJECT, "--profile", profile], env=env, cwd=home, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=60, check=False)
    require(result.returncode == 0, "WATCH_INSTALL_FAILED")


def configure(args):
    require(not args.install_watch or args.accept_telemetry, "WATCH_REQUIRES_TELEMETRY_CONSENT")
    require(not args.no_active_t3_runs or args.accept_rules, "CONFIRM_RUNS_AT_RULES_STEP")
    cfg, profile, key_hash = configuration(args)
    sha, rules, answers = checkout()
    pin = fingerprint(rules)
    review = fingerprint([cfg, sha, rules, answers])
    receipt = outside(profile / "participant.json")
    saved = private_json(receipt) if receipt.exists() else {}
    base = outside(Path(args.config).parent)
    old_pin, old_rules = previous(profile)
    with release(cfg, base, bool(args.accept_rules)) as home:
        run = flow.runtime(home)
        if not args.accept_rules and not args.accept_telemetry:
            return dict(ready=False, step="review-rules", gameSha=sha, actor=cfg["actor"],
                        coordinator=cfg["coordinator"], previousRulesHash=old_pin, rulesHash=pin,
                        changedSections=changed(old_rules, rules), rules=rules, rulesDigest=review,
                        testSuites=answers["testSuites"], next="--accept-rules")
        if args.accept_rules:
            require(args.accept_rules == review, "REVIEW_RULES_AGAIN")
            if not profile.exists():
                profile.mkdir(mode=0o700)
            restricted(profile)
            if saved.get("rulesDigest") != review or old_pin != pin:
                with tempfile.TemporaryDirectory(dir=profile) as tmp:
                    source = Path(tmp) / "answers.json"
                    if old_pin:
                        # Flow protects registered test commands from redefinition, even if identical.
                        existing = private_json(profile / "profile.json")["testSuites"]
                        for name, suite in list(answers["testSuites"].items()):
                            if name in existing:
                                require(existing[name] == suite, "REVIEW_CHANGED_TEST_SUITE")
                                del answers["testSuites"][name]
                    save(source, answers)
                    installed = run("setup", "--profile", profile, "--answers", source, "--expect-manifest",
                                    cfg["manifestSha256"], "--accept-team-rules", "--yes",
                                    *(["--replace"] if old_pin else []),
                                    *(["--no-active-t3-runs"] if args.no_active_t3_runs else []))
                    require(not installed.get("install", {}).get("deferred"), "FINISH_ACTIVE_RUNS_AND_RETRY")
                saved["rulesDigest"] = review
                save(receipt, saved)
        else:
            require(saved.get("rulesDigest") == review and old_pin == pin, "REVIEW_RULES_AGAIN")
        target = ["--profile", profile, "--project", PROJECT]
        doctor = run("coordinate", "--op", "doctor", *target)
        require(doctor["rulesHash"] == pin and doctor["version"] == VERSION, "CHECK_RELEASE_AND_RULES")
        contract = run("telemetry", "contract", *target)
        contract.pop("ok", None)
        contract.pop("command", None)
        differences = contract.pop("changes")
        require(contract["teamRequiresDelivery"] is True and contract["rulesHash"] == pin
                and contract["projectId"] == PROJECT
                and contract["retentionDays"] == rules["journal"]["retentionDays"], "INVALID_CONTRACT")
        installation = private_json(profile / "profile.json")["installationId"]
        consent = fingerprint([installation, pin, cfg["actor"], cfg["receiver"], cfg["recipient"], contract,
                               key_hash])
        if args.accept_rules:
            prior = saved.get("contract", {})
            return dict(ready=False, step="review-telemetry", previousContract=prior, contract=contract, changes=differences,
                        changedSections=changed(prior, contract), receiver=cfg["receiver"],
                        recipient=cfg["recipient"], telemetryDigest=consent, next="--accept-telemetry")
        require(args.accept_telemetry == consent, "REVIEW_TELEMETRY_AGAIN")
        coordinator = profile / "coordinator.json"
        previous_endpoint = private_json(coordinator) if coordinator.exists() else None
        save(coordinator, dict(endpoint=cfg["coordinator"], tokenFile=cfg["coordinatorTokenFile"]))
        try:
            current = run("coordinate", "--op", "list", *target)
            require(current.get("actor") == cfg["actor"], "ACTOR_MISMATCH")
        except Exception:
            if previous_endpoint is None:
                coordinator.unlink(missing_ok=True)
            else:
                save(coordinator, previous_endpoint)
            raise
        # Never advance the consent boundary on a retry after a lost acknowledgement.
        if differences["needsConsent"] or saved.get("telemetryDigest") != consent:
            run("telemetry", "enable", *target, "--endpoint", cfg["receiver"], "--recipient",
                cfg["recipient"], "--token-file", cfg["receiverTokenFile"], "--accept-data-contract", "--yes")
            saved.update(contract=contract, telemetryDigest=consent)
            save(receipt, saved)
        result = run("telemetry", "test", *target)
        require(result["status"] == "verified" and result["eventId"], "PROBE_NOT_VERIFIED")
        active = outside(Path.home() / ".180-days-flow")
        active.mkdir(mode=0o700, exist_ok=True)
        restricted(active)
        save(active / "active.json", dict(FLOW_HOME=str(home), FLOW_MANIFEST_SHA256=cfg["manifestSha256"],
                                          T3_FLOW_PROFILE=str(profile)))
        if args.install_watch:
            install_watch(home, profile)
        return dict(ready=current["active"] is True, active=current["active"], actor=current["actor"],
                    watchInstalled=bool(args.install_watch),
                    eventId=result["eventId"], totalsMatch=result["comparison"]["matches"],
                    rulesHash=pin, version=VERSION, environmentOverride=any(k in os.environ for k in flow.SETTINGS))


def main():
    parser = flow.Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--config", required=True, help="Absolute path to the private participant JSON")
    parser.add_argument("--allow-loopback", action="store_true", help="Synthetic HTTP fixtures on 127.0.0.1 only")
    parser.add_argument("--no-active-t3-runs", action="store_true",
                        help="Participant confirms this profile has no open T3 runs when T3 is offline")
    parser.add_argument("--install-watch", action="store_true", help="Also install automatic retry at login")
    consent = parser.add_mutually_exclusive_group()
    consent.add_argument("--accept-rules", metavar="RULES_DIGEST", help="After reviewing the pinned Team rules")
    consent.add_argument("--accept-telemetry", metavar="TELEMETRY_DIGEST", help="After separate data contract review")
    try:
        print(json.dumps(configure(parser.parse_args()), indent=2))
        return 0
    except Refused as exc:
        code = str(exc)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, tarfile.TarError,
            EOFError, subprocess.SubprocessError):
        code = "CHECK_PRIVATE_CONFIG_PACKAGE_AND_CHECKOUT"
    print(json.dumps(dict(ready=False, code=code, recovery="Check docs/flow/README.md and retry the same step. "
                          "If terms changed, start from preview.")), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
