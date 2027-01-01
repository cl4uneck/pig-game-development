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
from urllib.request import HTTPRedirectHandler, Request, build_opener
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
    save_bytes(path, json.dumps(value).encode() + b"\n")


def save_bytes(path, data):
    outside(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staged = Path(tmp.name)
        tmp.write(data)
    try:
        restricted(staged).replace(path)
    finally:
        staged.unlink(missing_ok=True)


def release_pins(sha):
    name = ".orchestration/flow-release.json"
    pins = validate_pins(parse_json(git("show", sha + ":" + name)))
    require(pins == parse_json(regular(ROOT / name).read_bytes()), "REVIEW_RELEASE_PINS")
    return pins


def validate_pins(pins):
    require(isinstance(pins, dict) and set(pins) == {"version", "archiveSha256", "manifestSha256", "downloadPath"}
            and all(isinstance(v, str) for v in pins.values()) and pins["version"] == VERSION
            and all(re.fullmatch("[a-f0-9]{64}", pins[k]) for k in ("archiveSha256", "manifestSha256"))
            and re.fullmatch(r"/[A-Za-z0-9_.~-]+(?:/[A-Za-z0-9_.~-]+)*", pins["downloadPath"])
            and not {".", ".."}.intersection(pins["downloadPath"].split("/")), "INVALID_RELEASE_PINS")
    return pins


def https_origin(value):
    try:
        url = urlsplit(value)
        require(url.hostname and re.fullmatch(r"https://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]+)?", value)
                and url.port != 0, "HTTPS_ORIGIN_REQUIRED")
    except ValueError:
        raise Refused("HTTPS_ORIGIN_REQUIRED") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise Refused("RELEASE_REDIRECT")


def download_release(cfg, path, opener=None):
    https_origin(cfg["coordinator"])
    key = outside(cfg["coordinatorTokenFile"])
    restricted(key.parent)
    token = restricted(regular(key)).read_text(encoding="ascii").strip()
    require(re.fullmatch(r"[A-Za-z0-9._~+/-]{32,512}=*", token), "INVALID_CREDENTIAL")
    request = Request(cfg["coordinator"] + cfg["downloadPath"])
    request.add_unredirected_header("Authorization", "Bearer " + token)
    limit = 16 * 1024**2
    try:
        with (opener or build_opener(NoRedirect())).open(request, timeout=30) as response:
            if response.status != 200:
                raise OSError
            data = response.read(limit + 1)
    except Exception:
        # HTTP errors and injected transports can include headers or response bodies.
        raise Refused("RELEASE_DOWNLOAD_FAILED") from None
    require(len(data) <= limit, "ARCHIVE_TOO_LARGE")
    require(digest(data) == cfg["archiveSha256"], "ARCHIVE_MISMATCH")
    save_bytes(path, data)


def cached_archive(cfg, base):
    folder = outside(base / "releases")
    folder.mkdir(mode=0o700, exist_ok=True)
    restricted(folder)
    path = outside(folder / f"t3-multi-agent-workflow-{VERSION}.tar.gz")
    if not (path.exists() and regular(path).stat().st_size <= 16 * 1024**2
            and digest(path.read_bytes()) == cfg["archiveSha256"]):
        download_release(cfg, path)
    return str(path)


def configuration(args, sha):
    path = outside(args.config)
    restricted(path.parent)
    cfg = private_json(path)
    required = {"profile", "coordinator", "coordinatorTokenFile", "receiver", "receiverTokenFile",
                "recipient", "actor"}
    full = required | {"manifestSha256"}
    require(isinstance(cfg, dict) and set(cfg) in (required, full, full | {"archive", "archiveSha256"})
            and all(isinstance(v, str) and v for v in cfg.values()), "INVALID_CONFIG")
    if args.upgrade or set(cfg) == required:
        cfg.pop("archive", None)
        cfg.update(release_pins(sha))
    if args.archive:
        require("archiveSha256" in cfg, "NEED_TRUSTED_ARCHIVE")
        cfg["archive"] = args.archive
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
    if "archive" not in cfg:
        require("downloadPath" in cfg, "NEED_TRUSTED_ARCHIVE")
        cfg = dict(cfg, archive=cached_archive(cfg, base))
    with tempfile.TemporaryDirectory(dir=base) as stage:
        staged = Path(stage)
        extract(cfg, staged)
        flow.verify_release(staged, pin)
        if install:
            staged.rename(home)
        yield home if install else staged


def git(*args):
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "HOME", "USERPROFILE") if k in os.environ}
    return subprocess.run(["git", "--no-replace-objects", *args], env=env, cwd=ROOT,
                          capture_output=True, check=True, timeout=15).stdout


def supported_version(spec):
    # Match the stable exact, tilde and caret forms understood by Flow Team.
    match = re.fullmatch(r"([=~^]?)([0-9]+)\.([0-9]+)\.([0-9]+)", spec)
    if not match:
        return False
    installed = tuple(map(int, VERSION.split(".")))
    minimum = tuple(map(int, match.groups()[1:]))
    width = {"~": 2, "^": 1}.get(match[1], 3)
    return installed >= minimum and installed[:width] == minimum[:width]


def checkout():
    sha = git("rev-parse", "HEAD").decode().strip()
    require(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha), "UNPINNED_REPOSITORY")
    rules = parse_json(git("show", sha + ":.orchestration/team.json"))
    require(rules == parse_json(regular(ROOT / ".orchestration/team.json").read_bytes())
            and rules["projectId"] == PROJECT and supported_version(rules["flowVersion"])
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


def watch_installed(profile):
    label = "org.flow.delivery." + fingerprint([os.path.realpath(profile), PROJECT])[:20]
    if sys.platform == "win32":
        exe = Path(os.environ["SystemRoot"]) / "System32/schtasks.exe"
        return subprocess.run([exe, "/Query", "/TN", label], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=15).returncode == 0
    if sys.platform == "linux":
        path = Path.home() / ".config/systemd/user" / (label + ".service")
    elif sys.platform == "darwin":
        path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    else:
        return False
    return path.exists() and bool(restricted(regular(outside(path))))


def discover(args, sha):
    active = outside(Path.home() / ".180-days-flow/active.json")
    if args.upgrade and active.exists():
        restricted(active.parent)
        current = private_json(active)
        profile = restricted(outside(current["T3_FLOW_PROFILE"]))
        home = outside(current["FLOW_HOME"])
        base = restricted(home.parent)
        manifest = regular(outside(home / "flow-manifest.json")).read_bytes()
        require(digest(manifest) == current["FLOW_MANIFEST_SHA256"], "MANIFEST_MISMATCH")
        version = parse_json(manifest)["version"]
        require(re.fullmatch(r"\d+\.\d+\.\d+", version), "INVALID_PREVIOUS_VERSION")
        if not args.config:
            meta = active.with_name("setup-meta.json")
            remembered = private_json(meta).get("settingsPath") if meta.exists() else None
            for candidate in (remembered, profile.parent / "settings.json"):
                if candidate and outside(candidate).exists():
                    args.config = str(candidate)
                    break
        if not args.config:
            connection = private_json(profile / "coordinator.json")
            receipt = private_json(profile / "participant.json")
            cfg = dict(release_pins(sha), coordinator=connection["endpoint"],
                       coordinatorTokenFile=connection["tokenFile"], actor=receipt.get("actor"))
            https_origin(cfg["coordinator"])
            if args.archive:
                cfg["archive"] = args.archive
            return cfg, profile, None, base, version
        cfg, selected, key_hash = configuration(args, sha)
        require(selected == profile, "PROFILE_MISMATCH")
        return cfg, profile, key_hash, base, version
    require(args.config, "SETTINGS_REQUIRED")
    cfg, profile, key_hash = configuration(args, sha)
    previous_version = None
    if args.upgrade:
        previous_version = private_json(profile / "profile.json").get("flow", {}).get("version")
    return cfg, profile, key_hash, outside(Path(args.config).parent), previous_version


def activate(args, home, cfg, profile):
    active = outside(Path.home() / ".180-days-flow")
    active.mkdir(mode=0o700, exist_ok=True)
    restricted(active)
    values = dict(FLOW_HOME=str(home), FLOW_MANIFEST_SHA256=cfg["manifestSha256"],
                  T3_FLOW_PROFILE=str(profile))
    if args.config:
        save(active / "setup-meta.json", dict(settingsPath=str(args.config)))
    save(active / "active.json", values)


def verify_doctor(run, target, pin):
    doctor = run("coordinate", "--op", "doctor", *target)
    require(doctor["rulesHash"] == pin and doctor["version"] == VERSION, "CHECK_RELEASE_AND_RULES")


def contract_review(run, target, rules, pin, profile, cfg, key_hash):
    contract = run("telemetry", "contract", *target)
    contract.pop("ok", None)
    contract.pop("command", None)
    differences = contract.pop("changes")
    require(contract["teamRequiresDelivery"] is True and contract["rulesHash"] == pin
            and contract["projectId"] == PROJECT and type(differences["needsConsent"]) is bool
            and contract["retentionDays"] == rules["journal"]["retentionDays"], "INVALID_CONTRACT")
    installation = private_json(profile / "profile.json")["installationId"]
    consent = None
    if key_hash:
        consent = fingerprint([installation, pin, cfg["actor"], cfg["receiver"], cfg["recipient"], contract,
                               key_hash])
    return contract, differences, installation, consent


def probe_t3_offline(profile_dir):
    """Mirror Flow's isolated workflow list. Never create a missing T3 data directory."""
    profile = private_json(profile_dir / "profile.json")
    home = profile.get("paths", {}).get("t3Home")
    if not home or not Path(home).is_absolute() or not (outside(home) / "userdata").exists():
        return 0
    exe = (profile.get("t3") or {}).get("executable")
    if not exe or not Path(exe).is_absolute() or not Path(exe).is_file():
        exe = shutil.which("t3")
    if not exe or not Path(exe).is_absolute():
        return "unknown"
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USERPROFILE", "SystemRoot", "TEMP", "TMP",
                                      "LOCALAPPDATA") if k in os.environ}
    env.update(T3CODE_HOME=home, ELECTRON_RUN_AS_NODE="1", T3CODE_DESKTOP_CLI_LAUNCHER="1")
    command = [exe]
    try:
        # Resolve the desktop launcher without passing profile paths through cmd.exe.
        if os.name == "nt" and exe.lower().endswith(".cmd"):
            match = re.search(r'^\s*"([^"\r\n]+\.exe)"\s+"([^"\r\n]+bin\.mjs)"\s+%\*\s*$',
                              Path(exe).read_text(encoding="utf-8"), re.I | re.M)
            if not match:
                return "unknown"
            command = [re.sub("%~dp0", lambda _: str(Path(exe).parent) + os.sep, part, flags=re.I)
                       for part in match.groups()]
        elif os.name == "nt" and not exe.lower().endswith(".exe"):
            return "unknown"
        for status in ("running", "waiting", "paused"):
            result = subprocess.run([*command, "workflow", "list", "--json", "--status", status,
                                     "--limit", "500", "--base-dir", home], env=env, stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=5, check=True)
            runs = parse_json(result.stdout)
            if not isinstance(runs, list) or not all(isinstance(run, dict) for run in runs):
                return "unknown"
            names = [run.get("workflow") or run.get("workflowName") or run.get("name") for run in runs]
            count = sum(not name or "t3_multi_agent" in str(name) for name in names)
            if count:
                return count
            if len(runs) >= 500:
                return "unknown"
    except (OSError, ValueError, Refused, subprocess.SubprocessError):
        return "unknown"
    return 0


class Deferred(Refused):
    def __init__(self, t3_runs, active_runs=0):
        offline = t3_runs == "unknown" and active_runs == 0
        super().__init__("DEFERRED_T3_OFFLINE" if offline else "DEFERRED_ACTIVE_RUNS")
        self.t3_runs = t3_runs
        self.recovery = ("Isolated T3 server for this profile is offline, so Flow deferred the bundle upgrade. "
                         "Confirm personally that this profile has no active T3 runs and retry with "
                         "--no-active-t3-runs (or start the profile's T3 server)." if offline else
                         "Finish open T3 runs and any other active Flow runs first, then retry the upgrade.")


def run_setup(args, run, profile, previous_profile_version, *options):
    try:
        result = run("setup", *options, *(["--no-active-t3-runs"] if args.no_active_t3_runs else []))
    except Refused as exc:
        # Flow 1.6.1 rolls back a deferred version change during its own doctor check.
        if (str(exc) == "SELF_CHECK_FAILED" and not args.no_active_t3_runs
                and exc.failed == ("project.policy.FLOW_VERSION_MISMATCH",)
                and previous_profile_version and previous_profile_version != VERSION):
            t3_runs = probe_t3_offline(profile)
            if t3_runs == "unknown" or t3_runs > 0:
                raise Deferred(t3_runs) from exc
        raise
    install = result.get("install", {})
    if install.get("deferred") is True:
        # Runtime updates have an outer checkpoint. Rules acceptance keeps the committed policy.
        raise Deferred(install.get("t3Runs"), install.get("activeRuns", 0))
    return result


@contextlib.contextmanager
def runtime_checkpoint(profile, paths):
    # Mirror Flow 1.6.1 checkpointSetup. Immutable bundles and append-only journals stay intact.
    policy = outside(paths["stateDir"]) / "config/policy.json"
    workflows = outside(paths.get("installRoot", profile / "install")) / "workflows"
    t3_home = outside(paths.get("t3Home", profile / "t3-home"))
    files = [profile / "profile.json", profile / "profile.json.bak", profile / "participant.json",
             profile / "coordinator.json", policy, policy.with_suffix(".json.bak"),
             Path.home() / ".180-days-flow/setup-meta.json", Path.home() / ".180-days-flow/active.json"]
    files.extend(workflows / name for name in ("triage.ts", "fix.ts", "lib/research.ts", "lib/snapshot.ts",
                                               "VERSION.json", "PENDING_UPDATE.json"))
    new_t3_home = not t3_home.exists()
    if new_t3_home:
        files.append(t3_home / "userdata/settings.json")

    def read(path):
        outside(path)
        return regular(path).read_bytes() if path.exists() else None

    original = {path: read(path) for path in files}

    def commit_receipt():
        # Flow commits the delivery agreement independently of the runtime.
        original.pop(profile / "participant.json")

    try:
        yield commit_receipt
    except BaseException:
        failed = False
        for path, data in original.items():
            try:
                if read(path) != data:
                    if data is None:
                        path.unlink()
                    else:
                        save_bytes(path, data)
            except (OSError, Refused, subprocess.SubprocessError):
                failed = True
        if new_t3_home:
            # ensureT3Home skips initialization if an empty home already exists.
            for directory in (t3_home / "userdata", t3_home):
                try:
                    if outside(directory).exists():
                        directory.rmdir()
                except (OSError, Refused):
                    failed = True
        if failed:
            raise Refused("PROFILE_RESTORE_FAILED") from None
        raise


@contextlib.contextmanager
def update_runtime(args, run, target, cfg, profile, pin):
    connection = private_json(profile / "coordinator.json")
    require(connection["endpoint"] == cfg["coordinator"]
            and connection["tokenFile"] == cfg["coordinatorTokenFile"], "REVIEW_COORDINATOR_SETTINGS")
    require(cfg["actor"] and re.fullmatch("[a-z0-9][a-z0-9-]{0,62}", cfg["actor"]), "SETTINGS_REQUIRED")
    restricted(regular(outside(connection["tokenFile"])))
    existing = private_json(profile / "profile.json")
    # coordinate rejects a different source SHA before contacting the server. In that case
    # use the fully verified active release for this read-only operation only.
    try:
        current = run("coordinate", "--op", "list", *target)
    except Refused as exc:
        if str(exc) != "VERIFY_RELEASE":
            raise
        record = outside(Path.home() / ".180-days-flow/active.json")
        # sourceSha alone cannot authenticate a cached release.
        require(record.exists(), "MISSING_PREVIOUS_ACTIVATION")
        active = private_json(record)
        require(outside(active["T3_FLOW_PROFILE"]) == profile, "PROFILE_MISMATCH")
        previous_home = flow.verify_release(outside(active["FLOW_HOME"]), active["FLOW_MANIFEST_SHA256"],
                                            version=existing["flow"]["version"])
        current = flow.runtime(previous_home)("coordinate", "--op", "list", *target)
    require(current.get("actor") == cfg["actor"], "ACTOR_MISMATCH")
    # Flow 1.6.1 list omits version. Reject any explicit mismatch and verify the local doctor below.
    require(current.get("active") is True and not current.get("paused")
            and current.get("version", VERSION) == VERSION, "CHECK_COORDINATOR")
    with runtime_checkpoint(profile, existing["paths"]) as commit_receipt:
        previous_profile_version = existing.get("flow", {}).get("version")
        update = run_setup(args, run, profile, previous_profile_version, "--update", "--profile", profile,
                           "--expect-manifest", cfg["manifestSha256"])
        install = update["install"]
        if install["activeRuns"] == 0 and install["t3Runs"] == "unknown" and not args.no_active_t3_runs:
            raise Deferred("unknown")
        require(not install.get("deferred") and not update.get("policy", {}).get("deferred")
                and install["activeRuns"] == 0 and (install["t3Runs"] == 0 or
                (install["t3Runs"] == "unknown" and args.no_active_t3_runs)), "FINISH_ACTIVE_RUNS_AND_RETRY")
        verify_doctor(run, target, pin)
        yield commit_receipt


def runtime_upgrade(args, run, target, cfg, profile, home, version, pin):
    refresh = watch_installed(profile)
    if not refresh and args.interactive:
        refresh = confirm("Install login watch service?")
    with update_runtime(args, run, target, cfg, profile, pin):
        activate(args, home, cfg, profile)
        if refresh:
            install_watch(home, profile)
    return dict(status="upgraded", mode="runtime-only", previousVersion=version, version=VERSION,
                consentUnchanged=True, ready=True, watchInstalled=refresh, rulesHash=pin)


def confirm(question):
    print(question + " [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def preview(args, report):
    if args.upgrade:
        report.update(status="consent_required", next="python3 tools/flow_setup.py --upgrade --interactive")
    return report


def model_options(existing, rules):
    if not existing:
        return []
    project = existing["projects"][PROJECT]
    modes = project.get("executionModes")
    if modes == ["deterministic"]:
        return []
    # --model always enables both modes. Reject anything the CLI cannot reproduce exactly.
    roles = {"research_reproduction", "research_impact", "author", "reviewer"}
    models = project.get("models")
    catalog = existing.get("modelCatalog")
    require(modes in (["deterministic", "agent"], ["agent", "deterministic"])
            and isinstance(models, dict) and models.keys() == roles and isinstance(catalog, list)
            and set(rules["roles"]["required"]) <= roles, "REVIEW_MODEL_SETTINGS")
    choices = []
    for role, choice in models.items():
        require(isinstance(choice, dict) and set(choice) == {"model", "family"}
                and isinstance(choice["model"], str) and choice["model"] in catalog
                and re.fullmatch(r"[^,:\s]+", choice["model"]) and isinstance(choice["family"], str)
                and re.fullmatch(r"[A-Za-z0-9._-]+", choice["family"]), "REVIEW_MODEL_SETTINGS")
        choices.append(f"{role}={choice['model']}:{choice['family']}")
    return ["--model", ",".join(choices)]


class ReviewConflict(Refused):
    def __init__(self, previous, proposed):
        super().__init__("REVIEW_LOCAL_RESTRICTIONS")
        self.changes = dict(previous=previous, proposed=proposed)


def preserve_project(answers, project, old_rules, rules):
    # Flow 1.6.1 accepts actions under a different name and disallows review in answers.
    target = answers["project"]
    for key in ("allowedPaths", "blockedPaths", "snapshotPaths", "testSuites", "limits"):
        target[key] = project[key]
    target["actions"] = project["allowedActions"]
    if "repository" in project:
        target["repository"] = project["repository"]
    defaults = dict(independent=True, distinctModelFamily=True, minReviewers=1)
    local = project["review"]
    if local != defaults:
        def effective(team, review):
            return dict(independent=team["independent"] or review["independent"],
                        distinctModelFamily=team["distinctModelFamily"] or review["distinctModelFamily"],
                        minReviewers=max(team["minReviewers"], review["minReviewers"]))

        raise ReviewConflict(effective(old_rules["review"], local), effective(rules["review"], defaults))


def configure(args):
    require(not args.interactive or sys.stdin.isatty(), "INTERACTIVE_TTY_REQUIRED")
    require(not args.interactive or args.upgrade, "UPGRADE_REQUIRED")
    require(args.config or args.upgrade, "SETTINGS_REQUIRED")
    require(not args.install_watch or args.accept_telemetry or args.upgrade, "WATCH_REQUIRES_TELEMETRY_CONSENT")
    require(not args.no_active_t3_runs or args.accept_rules or args.upgrade, "CONFIRM_RUNS_AT_RULES_STEP")
    sha, rules, answers = checkout()
    cfg, profile, key_hash, base, version = discover(args, sha)
    pin = fingerprint(rules)
    # The transport path may disappear after installation. Bind upgrade consent to the pins.
    reviewed = {k: v for k, v in cfg.items() if k != "archive"} if args.upgrade else cfg
    review = fingerprint([reviewed, sha, rules, answers])
    receipt = outside(profile / "participant.json")
    saved = private_json(receipt) if receipt.exists() else {}
    old_pin, old_rules = previous(profile)
    require(not args.upgrade or old_pin, "EXISTING_PROFILE_REQUIRED")
    existing = private_json(profile / "profile.json") if old_pin else {}
    sections = changed(old_rules, rules)
    suites_changed = existing.get("testSuites") != answers["testSuites"]
    same = old_pin == pin and not suites_changed
    stale = (args.upgrade and saved.get("pendingTelemetry")
             and (saved.get("checkout") != sha or saved.get("rulesDigest") != review or not same))
    if existing and (args.accept_rules or stale or not same):
        preserve_project(answers, existing["projects"][PROJECT], old_rules, rules)
    only_version = sections == ["flowVersion"] and not suites_changed
    target = ["--profile", profile, "--project", PROJECT]
    # The runtime installed at rules acceptance may be gone by the telemetry step.
    install = args.upgrade or bool(args.accept_rules or args.accept_telemetry)
    with release(cfg, base, install) as home, contextlib.ExitStack() as updates:
        run = flow.runtime(home)
        if not args.accept_rules and (stale or (not args.accept_telemetry and not (args.upgrade and same))):
            report = dict(ready=False, step="review-rules", gameSha=sha, actor=cfg["actor"],
                          coordinator=cfg["coordinator"], previousRulesHash=old_pin, rulesHash=pin,
                          changedSections=sections + (["testSuites"] if suites_changed and old_pin else []),
                          onlyFlowVersionChanged=only_version, rules=rules, rulesDigest=review,
                          testSuites=answers["testSuites"], next="--accept-rules")
            if not args.interactive:
                return preview(args, report)
            require(args.config, "SETTINGS_REQUIRED")
            if report["onlyFlowVersionChanged"]:
                print("Only flowVersion changed in Team rules:", old_rules["flowVersion"], "->",
                      rules["flowVersion"], file=sys.stderr)
            print(json.dumps(report, indent=2), file=sys.stderr)
            require(confirm("Accept Team rules?"), "RULES_DECLINED")
            args.accept_rules = review
        if args.accept_rules or args.accept_telemetry:
            require(args.config, "SETTINGS_REQUIRED")
        if args.accept_rules:
            require(args.accept_rules == review, "REVIEW_RULES_AGAIN")
            if not profile.exists():
                profile.mkdir(mode=0o700)
            restricted(profile)
            if stale or saved.get("rulesDigest") != review or not same:
                with tempfile.TemporaryDirectory(dir=profile) as tmp:
                    source = Path(tmp) / "answers.json"
                    if old_pin:
                        # Flow protects registered test commands from redefinition, even if identical.
                        registered = existing["testSuites"]
                        require(not args.upgrade or registered.keys() <= answers["testSuites"].keys(),
                                "REVIEW_CHANGED_TEST_SUITE")
                        for name, suite in list(answers["testSuites"].items()):
                            if name in registered:
                                require(registered[name] == suite, "REVIEW_CHANGED_TEST_SUITE")
                                del answers["testSuites"][name]
                    save(source, answers)
                    previous_profile_version = existing.get("flow", {}).get("version")
                    options = ["--profile", profile, "--answers", source, "--expect-manifest",
                               cfg["manifestSha256"], "--accept-team-rules", "--yes",
                               *model_options(existing, rules), *(["--replace"] if old_pin else [])]
                    try:
                        run_setup(args, run, profile, previous_profile_version, *options)
                    except Deferred as exc:
                        if (str(exc) != "DEFERRED_T3_OFFLINE" or args.no_active_t3_runs
                                or not args.interactive or not sys.stdin.isatty()):
                            raise
                        print("The profile's isolated T3 server is offline (t3Runs: unknown), "
                              "so Flow deferred the bundle upgrade.", file=sys.stderr)
                        if not confirm("Confirm personally that this profile has NO active T3 runs "
                                       "and retry with --no-active-t3-runs?"):
                            raise
                        args.no_active_t3_runs = True
                        run_setup(args, run, profile, previous_profile_version, *options)
                saved.update(checkout=sha, rulesDigest=review, pendingTelemetry=True)
                save(receipt, saved)
        elif not args.upgrade:
            require(saved.get("rulesDigest") == review and old_pin == pin, "REVIEW_RULES_AGAIN")
        else:
            require(same, "REVIEW_RULES_AGAIN")
        if args.accept_rules or not args.upgrade:
            verify_doctor(run, target, pin)
        contract, differences, installation, consent = contract_review(run, target, rules, pin, profile, cfg, key_hash)
        prior = saved.get("contract", {})
        if args.upgrade and not args.accept_rules and not args.accept_telemetry:
            valid = (saved.get("telemetryDigest") == consent if consent else
                     saved.get("installationId") == installation and
                     re.fullmatch("[a-f0-9]{64}", saved.get("telemetryDigest", "")))
            if valid and prior == contract and not differences["needsConsent"]:
                if saved.get("pendingProbe") and consent:
                    args.accept_telemetry = consent
                    args.install_watch = watch_installed(profile)
                elif not saved.get("pendingTelemetry") and not saved.get("pendingProbe"):
                    return runtime_upgrade(args, run, target, cfg, profile, home, version, pin)
        require(args.config, "SETTINGS_REQUIRED")
        if not args.accept_telemetry:
            report = dict(ready=False, step="review-telemetry", previousContract=prior, contract=contract,
                          changes=differences, onlyFlowVersionChanged=only_version,
                          changedSections=changed(prior, contract), receiver=cfg["receiver"],
                          recipient=cfg["recipient"], telemetryDigest=consent, next="--accept-telemetry")
            if not args.interactive:
                return preview(args, report)
            print(json.dumps(report, indent=2), file=sys.stderr)
            require(confirm("Accept telemetry delivery?"), "TELEMETRY_DECLINED")
            args.accept_telemetry = consent
            args.install_watch = confirm("Install/refresh login watch service?")
        require(args.accept_telemetry == consent, "REVIEW_TELEMETRY_AGAIN")
        commit_receipt = None
        if args.upgrade and not args.accept_rules:
            if saved.get("pendingTelemetry"):
                verify_doctor(run, target, pin)
            else:
                commit_receipt = updates.enter_context(update_runtime(args, run, target, cfg, profile, pin))
        coordinator = profile / "coordinator.json"
        previous_endpoint = private_json(coordinator) if coordinator.exists() else None
        save(coordinator, dict(endpoint=cfg["coordinator"], tokenFile=cfg["coordinatorTokenFile"]))
        try:
            current = run("coordinate", "--op", "list", *target)
            require(current.get("actor") == cfg["actor"], "ACTOR_MISMATCH")
            require(current.get("active") is True and not current.get("paused")
                    and current.get("version", VERSION) == VERSION, "CHECK_COORDINATOR")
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
        saved.update(contract=contract, telemetryDigest=consent, actor=cfg["actor"], installationId=installation)
        saved["pendingProbe"] = True
        save(receipt, saved)
        if commit_receipt:
            commit_receipt()
        if args.upgrade:
            require(current["active"] is True and current.get("version", VERSION) == VERSION, "CHECK_COORDINATOR")
            status = flow.delivery(run, profile)
            require(status["enabled"] and status["journalOk"], "CHECK_TELEMETRY_STATUS")
        result = run("telemetry", "test", *target)
        require(result["status"] == "verified" and result["eventId"], "PROBE_NOT_VERIFIED")
        activate(args, home, cfg, profile)
        if args.install_watch:
            install_watch(home, profile)
        saved.pop("pendingTelemetry", None)
        saved.pop("pendingProbe", None)
        save(receipt, saved)
        return dict(ready=current["active"] is True, active=current["active"], actor=current["actor"],
                    watchInstalled=bool(args.install_watch),
                    eventId=result["eventId"], totalsMatch=result["comparison"]["matches"],
                    rulesHash=pin, version=VERSION, environmentOverride=any(k in os.environ for k in flow.SETTINGS))


def main():
    parser = flow.Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--upgrade", action="store_true", help="Use the active profile and repository release pins")
    parser.add_argument("--archive", help="Absolute path to an offline archive")
    parser.add_argument("--config", help="Absolute path to the private participant JSON")
    parser.add_argument("--allow-loopback", action="store_true", help="Synthetic HTTP fixtures on 127.0.0.1 only")
    parser.add_argument("--no-active-t3-runs", action="store_true",
                        help="Participant confirms this profile has no open T3 runs when T3 is offline")
    parser.add_argument("--install-watch", action="store_true", help="Also install automatic retry at login")
    consent = parser.add_mutually_exclusive_group()
    consent.add_argument("--interactive", action="store_true", help="Review upgrade decisions at a terminal")
    consent.add_argument("--accept-rules", metavar="RULES_DIGEST", help="After reviewing the pinned Team rules")
    consent.add_argument("--accept-telemetry", metavar="TELEMETRY_DIGEST", help="After separate data contract review")
    try:
        result = configure(parser.parse_args())
        print(json.dumps(result, indent=2))
        return int(result.get("status") == "consent_required")
    except ReviewConflict as exc:
        print(json.dumps(dict(ready=False, code=str(exc), onlyFlowVersionChanged=False,
                              effectiveReview=exc.changes, recovery="Review local settings before replacing the profile.")),
              file=sys.stderr)
        return 1
    except Deferred as exc:
        print(json.dumps(dict(ready=False, code=str(exc), deferred=True, t3Runs=exc.t3_runs,
                              recovery=exc.recovery)), file=sys.stderr)
        return 1
    except Refused as exc:
        code = str(exc)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, tarfile.TarError,
            EOFError, subprocess.SubprocessError):
        code = "CHECK_PRIVATE_CONFIG_PACKAGE_AND_CHECKOUT"
    recovery = ("Check docs/flow/README.md and retry the same step. "
                "If terms changed, start from preview.")
    if code == "MISSING_PREVIOUS_ACTIVATION":
        recovery = ("Restore active.json from a trusted private backup for this profile and retry --upgrade. "
                    "Without a backup, ask the operator to verify the previous release and restore activation.")
    print(json.dumps(dict(ready=False, code=code, recovery=recovery)), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
