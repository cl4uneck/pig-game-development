"""no-secrets: no credentials, license files or Steam login caches in the repository."""
from __future__ import annotations

import re
from pathlib import Path

from .common import candidate_files, finding, git, split_z

MAX_BYTES = 5 * 1024 * 1024  # larger files are scanned in overlapping chunks
CHUNK_OVERLAP = 64 * 1024
FORBIDDEN_NAMES = re.compile(r"(^|/)(config\.vdf|[^/]*\.ulf|[^/]*\.alf|id_rsa|id_ed25519|id_ecdsa)$", re.I)
# A value is a secret when it is not a placeholder or an expansion like ${{ secrets.X }} or $X.
_PLAIN = r"""(?![$<{]|\*\*\*|xxx)[^\s"'#]{8,}"""
# NAME=value, NAME: value, "NAME": "value", and YAML block scalars (NAME: | with the value on the next line).
_VALUE = r"""["']?\s*(?:[:=]\s*["']?""" + _PLAIN + r"""|:\s*[|>][+-]?[0-9]?[ \t]*\r?\n[ \t]+""" + _PLAIN + ")"
PATTERNS = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("GitHub fine-grained token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI-style key", re.compile(r"\bsk-(?!ant-)(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,}")),
    ("Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Unity license file", re.compile(r"<DeveloperData\s+Value=|<License id=\"Terminal\">")),
    ("Steam login cache", re.compile(r"\"ConnectCache\"\s*\{|\"MTBF\"\s*\"\d+\"")),
    ("credential assignment", re.compile(
        r"\b(?:UNITY_LICENSE|UNITY_PASSWORD|UNITY_SERIAL|CLAUDE_CODE_OAUTH_TOKEN|ANTHROPIC_API_KEY|OPENAI_API_KEY"
        r"|STEAM_PASSWORD|STEAM_CONFIG_VDF)" + _VALUE)),
]


def scan_text(text: str) -> list[tuple[int, str]]:
    hits = []
    for label, pattern in PATTERNS:
        for m in pattern.finditer(text):
            hits.append((text.count("\n", 0, m.start()) + 1, label))
    return hits


def scan_large(path: Path) -> list[tuple[int, str]]:
    """Scan a big file chunk by chunk; the overlap catches a secret that straddles a boundary."""
    hits: set[tuple[int, str]] = set()
    line_base = 0
    tail = ""
    with open(path, "rb") as f:
        while True:
            chunk = f.read(MAX_BYTES)
            if not chunk:
                break
            text = tail + chunk.decode("utf-8", errors="replace")
            for line, label in scan_text(text):
                hits.add((line_base + line, label))
            tail = text[-CHUNK_OVERLAP:]
            line_base += text.count("\n") - tail.count("\n")
    return sorted(hits)


def _lfs_paths(repo: Path, paths: list[str]) -> set[str]:
    """Paths routed to LFS: their content is binary art, never committed as text."""
    if not paths:
        return set()
    out = split_z(git(repo, "check-attr", "-z", "--stdin", "filter",
                      input=b"\0".join(p.encode("utf-8", errors="surrogateescape") for p in paths) + b"\0"))
    return {out[i] for i in range(0, len(out) - 2, 3) if out[i + 2] == "lfs"}


def run(repo: Path, ci: bool) -> list[dict]:
    findings = []
    files = candidate_files(repo)
    big = [rel for rel in files if (repo / rel).stat().st_size > MAX_BYTES]
    lfs_big = _lfs_paths(repo, big)
    for rel in files:
        if FORBIDDEN_NAMES.search(rel):
            findings.append(finding("error", "secret-bearing file name (license, Steam config or SSH key)", rel))
        path = repo / rel
        if rel in lfs_big:
            continue  # stored as an LFS object; the pointer in git holds no text
        if rel in big:
            hits = scan_large(path)
        else:
            hits = scan_text(path.read_bytes().decode("utf-8", errors="replace"))
        for line, label in hits:
            # Never echo the match itself: the report is uploaded as a CI artifact.
            findings.append(finding("error", f"looks like a {label}", f"{rel}:{line}"))
    findings.append(finding("info", f"{len(files)} file(s) scanned"))
    return findings
