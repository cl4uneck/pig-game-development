"""sim-boundary: Sim.Core stays engine-free, deterministic and Unity 6.3 compatible (ADR-003).

Source rules work on C# code with comments and string text removed, so prose and messages never fail,
while 'global::', '@', unicode escapes and spaces around dots never hide a reference.
Project rules read the files and, when dotnet is present, the evaluated project, so Import,
Directory.* files and MSBuild properties cannot smuggle in a package, a DLL or outside sources.
"""
from __future__ import annotations

import json
import os
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from .common import find_dotnet, finding
from .csharp_tokens import qualified_names, strip_literals

ENGINE_ROOTS = {"UnityEngine", "UnityEditor", "Godot"}
SKIP_DIRS = {"bin", "obj", "TestResults"}
CORE = "sim/Sim.Core"
CORE_PROJECT = CORE + "/Sim.Core.csproj"
EXPECTED_PROPERTIES = {"TargetFramework": "netstandard2.1", "LangVersion": "9.0", "TargetFrameworks": ""}

# Nondeterministic APIs banned in Sim.Core: lockstep co-op and replays need identical results everywhere.
# Matched as a contiguous run of name parts, so System.DateTime.Now.Ticks hits DateTime.Now.
BANNED = [
    (("Random",), "System.Random: use RngStreams"),
    (("RandomNumberGenerator",), "crypto RNG is not reproducible: use RngStreams"),
    (("HashCode",), "System.HashCode is seeded per process: use StableHash"),
    (("DateTime", "Now"), "wall clock: use SimTick"),
    (("DateTime", "UtcNow"), "wall clock: use SimTick"),
    (("DateTime", "Today"), "wall clock: use SimTick"),
    (("DateTimeOffset", "Now"), "wall clock: use SimTick"),
    (("DateTimeOffset", "UtcNow"), "wall clock: use SimTick"),
    (("Stopwatch",), "wall clock: use SimTick"),
    (("Environment", "TickCount"), "wall clock: use SimTick"),
    (("Environment", "TickCount64"), "wall clock: use SimTick"),
    (("Guid", "NewGuid"), "random Guid: derive ids from RngStreams"),
]


def _sources(sim: Path):
    for path in sorted(sim.rglob("*")):
        # MSBuild compiles Foo.CS on case-insensitive disks, so match the extension case-insensitively.
        if path.suffix.lower() == ".cs" and path.is_file() and not SKIP_DIRS.intersection(path.relative_to(sim).parts):
            yield path


def _contains(parts: list[str], needle: tuple[str, ...]) -> bool:
    return any(tuple(parts[i:i + len(needle)]) == needle for i in range(len(parts) - len(needle) + 1))


def scan_source(text: str, core: bool) -> list[tuple[int, str]]:
    """(line, message) for engine references anywhere in sim/, plus banned APIs when core is True."""
    code = strip_literals(text)
    hits = []
    for offset, parts, prev in qualified_names(code):
        line = code.count("\n", 0, offset) + 1
        dotted = ".".join(parts)
        if ENGINE_ROOTS.intersection(parts) or (parts[0] == "Unity" and (len(parts) > 1 or prev == "using")):
            hits.append((line, f"engine reference '{dotted}' in sim/"))
            continue
        if not core:
            continue
        for needle, why in BANNED:
            if _contains(parts, needle):
                hits.append((line, f"nondeterministic API '{dotted}' in Sim.Core ({why})"))
                break
        else:
            # Declaring 'override int GetHashCode()' is fine; calling it seeds nothing reproducible.
            if "GetHashCode" in parts and not (parts == ["GetHashCode"] and prev in ("int", "Int32")):
                hits.append((line, f"'{dotted}' in Sim.Core: string/object hashes differ per process, use StableHash"))
    return hits


def _local(el) -> str:
    return el.tag.split("}")[-1]


def _inside(base: Path, value: str, root: Path) -> bool:
    if "$(" in value or "%(" in value or "@(" in value:
        return False  # MSBuild expressions resolve differently from Python: never trust them here
    target = (base / value.replace("\\", "/")).resolve()
    return target == root.resolve() or root.resolve() in target.parents


def _project_file_rules(repo: Path) -> list[dict]:
    findings = []
    core_dir = repo / CORE
    project = repo / CORE_PROJECT
    rel = CORE_PROJECT
    root = ET.parse(project).getroot()
    props = {}
    for el in root.iter():
        tag = _local(el)
        include = el.get("Include") or el.get("Update") or ""
        if tag in ("PackageReference", "GlobalPackageReference", "PackageDownload", "Reference", "Analyzer"):
            findings.append(finding("error", f"Sim.Core must not have <{tag}> items: {include}", rel))
        elif tag == "Import":
            findings.append(finding("error", f"Sim.Core.csproj must not <Import> other files: {el.get('Project')}", rel))
        elif tag == "ProjectReference" and not _inside(core_dir, include, repo / "sim"):
            findings.append(finding("error", f"Sim.Core references a project outside sim/: {include}", rel))
        elif tag in ("Compile", "None", "Content", "EmbeddedResource", "AdditionalFiles"):
            for attr in ("Include", "Link"):
                value = el.get(attr)
                if value and not _inside(core_dir, value, core_dir):
                    findings.append(finding("error", f"<{tag} {attr}=\"{value}\"> points outside {CORE}", rel))
        elif tag in EXPECTED_PROPERTIES and el.text is not None:
            props[tag] = el.text.strip()
    for name, expected in EXPECTED_PROPERTIES.items():
        if expected and props.get(name) != expected:
            findings.append(finding("error", f"{name} must be {expected} (Unity 6.3), found {props.get(name)!r}", rel))
        if not expected and props.get(name):
            findings.append(finding("error", f"{name} must not be set in Sim.Core", rel))

    # Directory.* files above Sim.Core apply to it too.
    shared = [*sorted((repo / "sim").rglob("Directory.*")), *sorted(repo.glob("Directory.*"))]
    for path in shared:
        if path.suffix not in (".props", ".targets") or SKIP_DIRS.intersection(path.parts):
            continue
        prel = path.relative_to(repo).as_posix()
        for el in ET.parse(path).getroot().iter():
            tag = _local(el)
            if tag in ("PackageReference", "GlobalPackageReference", "Reference", "Analyzer", "Import", "Compile"):
                findings.append(finding("error", f"<{tag}> in {path.name} leaks into Sim.Core", prel))
            elif tag in EXPECTED_PROPERTIES and path.name.startswith("Directory.Build"):
                findings.append(finding("error", f"{tag} must be set only in Sim.Core.csproj", prel))
    return findings


def _lock_file_rule(repo: Path) -> list[dict]:
    lock = repo / CORE / "packages.lock.json"
    rel = lock.relative_to(repo).as_posix()
    if not lock.is_file():
        return [finding("error", "missing: Sim.Core must restore with a lock file", rel)]
    data = json.loads(lock.read_text(encoding="utf-8"))
    deps = {tfm: sorted(pkgs) for tfm, pkgs in (data.get("dependencies") or {}).items() if pkgs}
    if deps:
        return [finding("error", f"Sim.Core resolves packages: {deps}", rel)]
    return []


def _evaluated_rule(repo: Path) -> list[dict]:
    """What MSBuild really sees: catches anything the static file rules cannot resolve."""
    dotnet = find_dotnet()
    if dotnet is None:
        return [finding("info", "dotnet not found: evaluated-project rule skipped")]
    items = ["PackageReference", "Reference", "ProjectReference", "Compile", "Analyzer"]
    cmd = [dotnet, "msbuild", CORE_PROJECT, "-nologo",
           *[f"-getItem:{i}" for i in items], *[f"-getProperty:{p}" for p in EXPECTED_PROPERTIES]]
    env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1")
    proc = subprocess.run(cmd, cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=300)
    try:
        data = json.loads(proc.stdout[proc.stdout.index("{"):])
    except ValueError:
        return [finding("error", "could not evaluate Sim.Core.csproj", CORE_PROJECT,
                        output_tail="\n".join(proc.stdout.strip().splitlines()[-15:]))]
    findings = []
    props = data.get("Properties") or {}
    for name, expected in EXPECTED_PROPERTIES.items():
        if props.get(name, "") != expected:
            findings.append(finding("error", f"evaluated {name} is {props.get(name)!r}, expected {expected!r}", CORE_PROJECT))
    got = data.get("Items") or {}
    core = (repo / CORE).resolve()
    sim = (repo / "sim").resolve()
    for kind in ("PackageReference", "Reference", "Analyzer"):
        for item in got.get(kind) or []:
            findings.append(finding("error", f"evaluated Sim.Core has {kind} {item.get('Identity')}", CORE_PROJECT))
    for item in got.get("ProjectReference") or []:
        full = Path(item.get("FullPath") or (core / item.get("Identity", ""))).resolve()
        if sim not in full.parents:
            findings.append(finding("error", f"Sim.Core references a project outside sim/: {item.get('Identity')}", CORE_PROJECT))
    for item in got.get("Compile") or []:
        full = Path(item.get("FullPath") or (core / item.get("Identity", ""))).resolve()
        if core not in full.parents or SKIP_DIRS.intersection(full.relative_to(core).parts[:-1]):
            findings.append(finding("error", f"Sim.Core compiles a file outside {CORE}: {item.get('Identity')}", CORE_PROJECT))
    return findings


def run(repo: Path, ci: bool) -> list[dict]:
    sim = repo / "sim"
    if not sim.is_dir():
        return [finding("error", "sim/ is missing")]
    findings = []
    core_dir = (repo / CORE).resolve()
    for path in _sources(sim):
        rel = path.relative_to(repo).as_posix()
        core = core_dir in path.resolve().parents
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for line, message in scan_source(text, core):
            findings.append(finding("error", message, f"{rel}:{line}"))

    if not (repo / CORE_PROJECT).is_file():
        return findings + [finding("error", "missing", CORE_PROJECT)]
    project_findings = _project_file_rules(repo)
    findings += project_findings + _lock_file_rule(repo)
    if not project_findings:
        findings += _evaluated_rule(repo)
    return findings
