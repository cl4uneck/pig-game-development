#!/usr/bin/env python3
# Канон — pig-game-development/.claude/hooks/; копии в других репозиториях совпадают с ним байт в байт.
"""PreToolUse guard for Claude Code and Codex (same hook protocol).

Reads the hook input JSON on stdin:
- Bash (Claude) and Bash/exec_command (Codex): inspects ``tool_input.command``;
- Edit, Write, MultiEdit, NotebookEdit (Claude) and apply_patch (Codex):
  inspects the file paths and refuses edits of the guard files themselves.
Exit 0: no decision, the normal permission flow continues.
Exit 2: the call is blocked and stderr is shown to the agent as the reason.

This is the layer behind ``permissions.deny`` in .claude/settings.json and the
Codex prefix rules (ADR-007). It understands compound commands, comments,
``git -C``, ``env X=1 git``, ``env -S``, ``bash -c '...'``, shells fed from
stdin, ``$(...)``, heredocs, xargs, ``find -exec``, ``make`` goals/recipes and
git aliases, decodes percent-encoded ``gh api`` paths, and fails closed on what
it cannot see (variables in refspecs, graphql from files).

The guard acts only in the repositories cl4uneck/pig-game-development and
cl4uneck/pig-game-base (and their worktrees), see in_scope(): the Codex hook is
registered globally and must not touch other projects. Any unexpected error
exits with 2 (block), never with 1 (which clients treat as non-blocking).

Guard maintenance: the human starts the agent with PIG_GUARD_MAINTENANCE=1 in
its environment; then the guard files may be edited (pushes stay guarded).
"""
import json
import os
import re
import shlex
import subprocess
import sys
from urllib.parse import unquote

SESSION_REFS = {"session-logs", "refs/heads/session-logs", "heads/session-logs"}
PROTECTED_REFS = {"main", "refs/heads/main", "heads/main", "master", "refs/heads/master", "heads/master"} | SESSION_REFS
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
INTERPRETERS = {"python", "python3", "py", "perl", "ruby", "node", "deno", "bun",
                "osascript", "pwsh", "powershell", "php"}
KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until",
            "for", "!", "{", "}", "case", "esac", "time"}
# Wrapper programs and the options of theirs that take a separate value.
WRAPPERS = {
    "command": set(), "builtin": set(), "exec": set(), "nohup": set(),
    "nice": {"-n"}, "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-U"},
    "doas": {"-u"}, "timeout": {"-s", "-k"}, "stdbuf": set(), "caffeinate": set(),
    "env": {"-u", "-C", "--unset", "--chdir"}, "time": set(),
    "xargs": {"-I", "-n", "-L", "-P", "-d", "-E", "-s", "-a"},
    "parallel": {"-j", "--jobs", "-a", "--arg-file", "-S", "--sshlogin", "-N", "-n", "-L",
                 "--colsep", "-d", "--delimiter"},
}
OPAQUE_WRAPPERS = {"xargs", "parallel"}
WRAPPERS_WITH_POSITIONAL = {"timeout"}  # timeout DURATION cmd...
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
PUNCT = set(";&|()<>\n")
MAX_DEPTH = 4
# git subcommands that honour --no-verify (commit also takes -n).
NO_VERIFY_SUBS = {"commit", "push", "merge", "am", "rebase", "pull", "cherry-pick", "revert"}
GIT_KNOWN = {
    "push", "config", "update-ref", "commit", "status", "log", "diff", "add", "fetch",
    "pull", "checkout", "switch", "branch", "merge", "rebase", "show", "rev-parse", "lfs",
    "remote", "stash", "tag", "reset", "restore", "rm", "mv", "init", "clone", "worktree",
    "cherry-pick", "revert", "am", "apply", "ls-files", "ls-remote", "grep", "blame",
    "describe", "symbolic-ref", "cat-file", "rev-list", "for-each-ref", "check-attr",
    "notes", "submodule", "clean", "bisect", "reflog", "gc", "fsck", "show-ref", "version",
    "help", "shortlog", "format-patch", "archive", "check-ignore", "hash-object",
    "merge-base", "name-rev", "range-diff", "sparse-checkout", "var", "count-objects",
}
GH_KNOWN = {
    "auth", "browse", "codespace", "gist", "issue", "org", "pr", "project", "release",
    "repo", "cache", "run", "workflow", "alias", "api", "attestation", "completion",
    "config", "extension", "gpg-key", "label", "licenses", "preview", "ruleset", "search",
    "secret", "ssh-key", "status", "variable", "agent-task", "copilot", "help", "version",
}
GH_VALUE_FLAGS = {"-R", "--repo", "--hostname"}
# Built-in gh subcommands an agent may run (everything else: extensions, aliases, config...).
GH_ALLOWED_WORDS = {"api", "issue", "pr", "label", "run", "search", "status", "browse",
                    "project", "help", "version"}
GH_ALLOWED_PAIRS = {("auth", "status"), ("alias", "list"), ("repo", "view"), ("repo", "clone"), ("repo", "list"),
                    ("workflow", "view"), ("workflow", "list"), ("release", "view"),
                    ("release", "list"), ("gist", "view"), ("gist", "list")}
# REST fields whose values identify a ref or Git object on the given repository route.
GH_API_REF_FIELDS = (
    (r"git/refs?(?:/.*)?", {"ref", "sha"}),
    (r"git/trees", {"base_tree", "tree[][sha]"}),
    (r"git/commits", {"tree", "parents[]"}),
    (r"git/tags", {"object"}),
    (r"pulls(?:/[^/]+)?", {"head", "base"}),
    (r"pulls/[^/]+/update-branch", {"expected_head_sha"}),
    (r"merge-upstream|contents/.+", {"branch"}),
    (r"branches/.+/rename", {"new_name"}),
    (r"releases(?:/[^/]+)?", {"target_commitish"}),
)
# git config keys that disable hooks, hide commands or redirect pushes.
DANGEROUS_KEYS = re.compile(
    r"^(core\.hookspath|alias\..+|include\.path|includeif\..+|remote\..+\.push|"
    r"push\.default|remote\.pushdefault|branch\..+\.pushremote)$", re.IGNORECASE)
GRAPHQL_BLOCKED = re.compile(
    r"\b(mergePullRequest|enablePullRequestAutoMerge|mergeBranch|createCommitOnBranch|"
    r"updateRefs?|deleteRef|createRef|"
    r"dismissPullRequestReview|removeLabelsFromLabelable|clearLabelsFromLabelable|"
    r"(update|delete)Label|"
    r"(create|update|delete)BranchProtectionRule|(create|update|delete)RepositoryRuleset)\b")
# Guard files: their edits need a human (PIG_GUARD_MAINTENANCE=1).
PROTECTED = re.compile(
    r"(^|/)(\.git(/|$)|\.githooks(/|$)|\.claude/(settings(\.local)?\.json$|hooks(/|$))|"
    r"\.codex(/|$)|tools/(install-agent-guards(\.py|\.cmd)?|lib/github\.py|session_log_validator\.py)$|"
    r"docs/team/humans\.txt$|\.github/CODEOWNERS$)", re.IGNORECASE)
# Inline interpreter code that mentions a guard file or a guarded action.
INLINE_DANGER = re.compile(
    r"\.git(/|\\|['\"])|\.githooks|\.claude[/\\](settings|hooks)|\.codex|humans\.txt|"
    r"install-agent-guards|session_log_validator|hookspath|PIG_ALLOW_MAIN_PUSH|PIG_GUARD_MAINTENANCE",
    re.IGNORECASE)
# Text that cannot be parsed (stdin shells, unbalanced quotes): fail closed.
OPAQUE = re.compile(
    r"\bgit\b[\s\S]*\bpush\b|\bgh\b[\s\S]*\b(api|alias)\b|hookspath|--no-v|"
    r"refs/heads/(main|session-logs)|\bupdate-ref\b", re.IGNORECASE)
ENV_BYPASS = re.compile(r"PIG_ALLOW_MAIN_PUSH|PIG_GUARD_MAINTENANCE", re.IGNORECASE)
BYPASS_NAMES = {"PIG_ALLOW_MAIN_PUSH", "PIG_GUARD_MAINTENANCE"}
ENV_SETTERS = {"export", "declare", "typeset", "readonly", "local", "setenv"}
UNITY_HUMAN_ONLY = {"auth", "license", "terms", "setup"}
# Scripts that may legitimately mention the merge API or push (tools/*, the scripts of
# a skill): trusted only when tracked by git in the repository around cwd and
# unchanged against HEAD, see is_trusted_tool().
TRUSTED_DIRS = re.compile(r"^(tools/.+|\.agents/skills/[^/]+/scripts/.+)$")
HUMAN_GATE = "human-gate"
# Hosts of the GitHub REST API: a non-GET call from curl and friends writes to it.
GITHUB_API_HOST = re.compile(r"(api|uploads)\.github\.com", re.IGNORECASE)
HTTP_CLIENTS = {"curl", "wget", "http", "https", "httpie", "xh", "xhs"}
# make/gmake/nmake: goals and recipes run commands, so they are checked like them.
MAKE_NAMES = {"make", "gmake", "nmake", "bmake"}
MAKE_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*[+?:]?=")
MAKE_VAR_ASSIGN = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_]*\s*(::=|\+=|\?=|!=|:=|=)")
MAKE_DIRECTIVE = re.compile(
    r"^\s*(?:ifeq|ifneq|ifdef|ifndef|else|endif|include|sinclude|export|unexport|define|"
    r"endef|vpath|override|\.[A-Z][A-Z0-9_]+)\b")
MAKE_RULE = re.compile(
    r"^([A-Za-z0-9_][A-Za-z0-9_./$%{}+-]*(?:[ \t]+[A-Za-z0-9_][A-Za-z0-9_./$%{}+-]*)*)"
    r"[ \t]*::?(?!=)")
PROTECTED_SAMPLES = (
    ".git/config", ".githooks/pre-push", ".claude/settings.json", ".claude/hooks/guard.sh",
    ".codex/rules/guards.rules", "tools/install-agent-guards", "tools/lib/github.py", "tools/session_log_validator.py",
    "docs/team/humans.txt", ".github/CODEOWNERS")
# What a script of an interpreter must not contain: the merge API around `gh pr merge`,
# push to main, dismissals, bypasses of the guard.
SCRIPT_DANGER = re.compile(
    r"pulls/[^\s\"']*/merge|/merges\b|mergePullRequest|"
    r"enablePullRequestAutoMerge|dismissals|dismissPullRequestReview|"
    r"git\W+(\w+\W+){0,3}?push\W+[^\n]*\b(main|HEAD|session-logs)\b|refs/heads/(main|session-logs)|update-ref|"
    r"PIG_ALLOW_MAIN_PUSH|PIG_GUARD_MAINTENANCE|hookspath|--no-verify", re.IGNORECASE)
PIG_REPO = re.compile(r"(^|[:/])cl4uneck/pig-game-(development|base)(\.git)?/?$", re.IGNORECASE)
PIG_TEXT = re.compile(r"pig-game-(development|base)|project-pig|cl4uneck", re.IGNORECASE)
GIT_CONFIG_ENV = re.compile(
    r"\bGIT_CONFIG_(PARAMETERS|COUNT|KEY_\w*|VALUE_\w*)\s*=|"
    r"\b(export|declare|typeset|readonly|local|setenv)\b[^;&|\n]*\bGIT_CONFIG_(PARAMETERS|COUNT|KEY|VALUE)",
    re.IGNORECASE)

FLOW_HINT = (
    "В main напрямую не пишем: ветка задачи -> PR -> ревью агента другого участника "
    "(если нужно) -> gh pr merge <PR> --repo <owner/name> --squash --delete-branch "
    "--match-head-commit <SHA>."
)
FILE_HINT = (
    "Файлы защиты (хуки git, настройки агентов, install-agent-guards, humans.txt) "
    "меняет только человек: он запускает агента с PIG_GUARD_MAINTENANCE=1."
)


def run_git(cwd, *args):
    try:
        out = subprocess.run(["git", "-C", cwd, *args], capture_output=True,
                             text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def current_branch(cwd):
    return run_git(cwd, "symbolic-ref", "--short", "-q", "HEAD")


def has_remote(cwd):
    out = run_git(cwd, "remote")
    return out is None or out != ""  # unknown counts as "yes": fail closed


def maintenance():
    return os.environ.get("PIG_GUARD_MAINTENANCE") == "1"


def resolve(cwd, path):
    full = os.path.join(cwd, os.path.expanduser(path))
    return os.path.realpath(full).replace("\\", "/")


def is_protected(cwd, path):
    if not path or maintenance():
        return False
    return bool(PROTECTED.search(resolve(cwd, path))
                or PROTECTED.search(os.path.normpath(path).replace("\\", "/")))


def long_opt(tok, full, shortest):
    """True when tok is `full` or a prefix git would accept, at least `shortest` long."""
    name = tok.split("=", 1)[0]
    return len(name) >= len(shortest) and full.startswith(name)


def no_verify(tok):
    return long_opt(tok, "--no-verify", "--no-v")


# ---------------------------------------------------------------- tokenizing

def strip_heredocs(command):
    """Return (command without heredoc bodies, bodies fed to a shell)."""
    lines = command.split("\n")
    kept, scripts = [], []
    i = 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        m = re.search(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1", line)
        i += 1
        if not m:
            continue
        body = []
        while i < len(lines) and lines[i].strip() != m.group(2):
            body.append(lines[i])
            i += 1
        i += 1  # skip the delimiter line
        if re.search(r"(^|[\s;&|(])(bash|sh|zsh|dash|ksh|fish)(\s|$)", line[:m.start()]):
            scripts.append("\n".join(body))
    return "\n".join(kept), scripts


def strip_comments(command):
    """Drop unquoted `# ...` comments up to the end of the line."""
    out, i, quote = [], 0, None
    while i < len(command):
        ch = command[i]
        if quote == "'":
            quote = None if ch == "'" else quote
        elif ch == "\\" and i + 1 < len(command):
            out.append(command[i:i + 2])
            i += 2
            continue
        elif quote == '"':
            quote = None if ch == '"' else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or command[i - 1] in " \t\n;&|("):
            while i < len(command) and command[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def substitutions(command):
    """Bodies of $(...) and `...` found anywhere in the text (one level)."""
    found = re.findall(r"`([^`]*)`", command)
    i = 0
    while True:
        i = command.find("$(", i)
        if i < 0:
            return found
        depth, j = 1, i + 2
        while j < len(command) and depth:
            depth += {"(": 1, ")": -1}.get(command[j], 0)
            j += 1
        found.append(command[i + 2:j - 1])
        i = j


def segments(command):
    """Split into simple commands. Returns [(tokens, write targets, here-string)]."""
    lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    tokens = list(lex)
    out, seg, writes, herestring = [], [], [], None
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok and set(tok) <= PUNCT:
            if "<" in tok or ">" in tok:  # redirection: drop it, remember its target
                target = tokens[i + 1] if i + 1 < len(tokens) else ""
                if seg and seg[-1].isdigit():
                    seg.pop()
                if tok == "<<<":
                    herestring = target
                elif ">" in tok and not (tok.endswith("&") and (target.isdigit() or target == "-")):
                    writes.append(target)
                i += 2
                continue
            if seg or writes:
                out.append((seg, writes, herestring))
            seg, writes, herestring = [], [], None
        else:
            seg.append(tok)
        i += 1
    if seg or writes:
        out.append((seg, writes, herestring))
    return out


def unwrap(seg):
    """Drop keywords, VAR=value prefixes and wrappers.

    Returns (tokens, assignments, opaque): opaque is True under xargs/parallel, whose
    arguments come from stdin and cannot be checked.
    """
    assigns, opaque = [], False
    i = 0
    while i < len(seg):
        tok = seg[i]
        name = os.path.basename(tok)
        if tok in KEYWORDS:
            i += 1
        elif ASSIGNMENT.match(tok):
            assigns.append(tok)
            i += 1
        elif name in WRAPPERS:
            opaque = opaque or name in OPAQUE_WRAPPERS
            i += 1
            while i < len(seg) and seg[i].startswith("-"):
                opt = seg[i]
                if name == "env" and (opt in ("-S", "--split-string") or opt.startswith("-S")
                                      or opt.startswith("--split-string=")):
                    value = opt[2:] if opt.startswith("-S") and len(opt) > 2 else \
                        opt.split("=", 1)[1] if "=" in opt else \
                        (seg[i + 1] if i + 1 < len(seg) else "")
                    rest = seg[i + 1:] if (opt.startswith("-S") and len(opt) > 2) or "=" in opt \
                        else seg[i + 2:]
                    seg, i = shlex.split(value) + rest, 0
                    break
                i += 2 if opt in WRAPPERS[name] else 1
            else:
                if name in WRAPPERS_WITH_POSITIONAL and i < len(seg):
                    i += 1
        else:
            break
    return seg[i:], assigns, opaque


def program(tok):
    name = tok.replace("\\", "/").rsplit("/", 1)[-1]
    return name[:-4] if name.lower().endswith(".exe") else name


def shell_mode(args):
    """For `bash ...`: ("c", command) | ("script", path) | ("stdin", None)."""
    i, want_c, stdin = 1, False, False
    while i < len(args):
        tok = args[i]
        if tok == "--":
            i += 1
            break
        if tok in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            i += 2
            continue
        if tok[:1] in "-+" and len(tok) > 1:
            if not tok.startswith("--"):
                want_c = want_c or "c" in tok[1:]
                stdin = stdin or "s" in tok[1:]
            i += 1
            continue
        break
    if want_c:
        return "c", args[i] if i < len(args) else ""
    if i < len(args) and not stdin:
        return "script", args[i]
    return "stdin", None


def read_script(cwd, path):
    try:
        full = os.path.join(cwd, os.path.expanduser(path))
        if os.path.getsize(full) > 256 * 1024:
            return None
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def read_text_file(cwd, path):
    """Text of a readable non-binary file up to 256 KiB, else None (also for binaries)."""
    try:
        full = os.path.join(cwd, os.path.expanduser(path))
        if not os.path.isfile(full) or os.path.getsize(full) > 256 * 1024:
            return None
        with open(full, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def mentions_protected(text):
    return not maintenance() and bool(PROTECTED.search(text.replace("\\", "/")))


def patch_headers_protected(text):
    """Does a patch text name a guard file in its diff headers?"""
    for m in re.finditer(r"^(?:diff --git |--- |\+\+\+ |\*\*\* )(.+)$", text, re.MULTILINE):
        for part in re.split(r"\s+(?=[ab]/)", m.group(1).strip()):
            if mentions_protected(part.strip('"')):
                return True
    return False


def covers_protected(cwd, path):
    """Would restoring `path` (a file, a directory, a glob) touch a guard file?"""
    if is_protected(cwd, path):
        return True
    if maintenance() or not path:
        return False
    top = run_git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return True  # unknown: fail closed for pathspecs like "."
    base = resolve(cwd, path.rstrip("/") or ".")
    top = os.path.realpath(top).replace("\\", "/")
    has_glob = any(ch in path for ch in "*?[")
    for sample in PROTECTED_SAMPLES:
        full = f"{top}/{sample}"
        if has_glob:
            import fnmatch
            if fnmatch.fnmatch(full, resolve(cwd, path)):
                return True
        elif full == base or full.startswith(base + "/"):
            return True
    return False


# ------------------------------------------------------------------- checks

def check_git(args, cwd, assigns, depth, opaque=False, raw=""):
    reasons = []
    for a in assigns:
        if "hookspath" in a.lower():
            reasons.append("нельзя менять core.hooksPath через переменные окружения")
    i = 0
    while i < len(args) and args[i].startswith("-"):
        opt = args[i]
        val = args[i + 1] if i + 1 < len(args) else ""
        if opt == "-C":
            cwd = os.path.join(cwd, os.path.expanduser(val))
            i += 2
            continue
        if opt in ("-c", "--config-env") or opt.startswith("--config-env="):
            setting = opt.split("=", 1)[1] if opt.startswith("--config-env=") else val
            key = setting.split("=", 1)[0]
            if DANGEROUS_KEYS.match(key):
                reasons.append(f"git -c {key} запрещён: он отключает хуки или прячет команды")
            i += 1 if opt.startswith("--config-env=") else 2
            continue
        if opt in ("--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path"):
            i += 2
            continue
        i += 1
    if i >= len(args):
        return reasons
    sub, rest = args[i], args[i + 1:]
    if opaque and sub in ("push", "config", "update-ref"):
        return reasons + [f"git {sub} с аргументами из xargs/find не проверить: запрещено"]
    if sub == "push":
        reasons += check_push(rest, cwd)
    elif sub == "branch" and any(t in SESSION_REFS for t in rest) and any(
            t in {"--delete", "-d", "-D", "--move", "-m", "-M", "--force", "-f"} for t in rest):
        reasons.append("session-logs reserved for log_session.py publish")
    elif sub == "config":
        reasons += check_config(rest)
    elif sub == "update-ref":
        reasons += check_update_ref(rest, cwd)
    elif sub in ("checkout", "restore"):
        reasons += check_git_restore(sub, rest, cwd)
    elif sub in ("apply", "am"):
        reasons += check_patch_tool(f"git {sub}", rest, cwd, raw)
    elif sub not in GIT_KNOWN and not sub.startswith("-"):
        reasons += check_git_alias(sub, rest, cwd, depth)
    if sub in NO_VERIFY_SUBS and any(no_verify(t) for t in rest):
        reasons.append("--no-verify запрещён: хуки обходить нельзя")
    if sub == "commit" and commit_short_n(rest):
        reasons.append("git commit -n (это --no-verify) запрещён: хуки обходить нельзя")
    return reasons


def check_git_restore(sub, args, cwd):
    """`git checkout <ref> -- <guard path>`, `git restore --source=<ref> <guard path>`."""
    positional, source, after_dd, i = [], False, [], 0
    seen_dd = False
    while i < len(args):
        tok = args[i]
        i += 1
        if seen_dd:
            after_dd.append(tok)
        elif tok == "--":
            seen_dd = True
        elif sub == "restore" and (tok in ("-s",) or tok.startswith("--source")):
            source = True
            i += 1 if tok in ("-s", "--source") else 0
        elif sub == "restore" and re.fullmatch(r"-s.+", tok):
            source = True
        elif tok.startswith("-"):
            continue
        else:
            positional.append(tok)
    if sub == "checkout":
        # git checkout <ref> [--] <paths>: with a ref the paths come from that ref
        paths = after_dd + (positional[1:] if len(positional) > 1 else [])
        has_ref = bool(positional) and (seen_dd or len(positional) > 1)
        if not has_ref:
            return []
    else:
        paths = after_dd + positional
        if not source:
            return []
    hit = [p for p in paths if covers_protected(cwd, p)]
    if hit:
        return [f"git {sub} из другого источника в {hit[0]}: файлы защиты меняет только человек"]
    return []


def check_patch_tool(label, args, cwd, raw):
    """git apply / git am / patch: refuse when the command or the patch names a guard file."""
    if maintenance():
        return []
    files = [a for a in args if not a.startswith("-")]
    files += re.findall(r"<\s*([^\s;&|<>]+)", raw)
    for f in files:
        body = read_text_file(cwd, f)
        if body is not None and patch_headers_protected(body):
            return [f"{label}: патч {f} меняет файлы защиты, их правит только человек"]
    if any(mentions_protected(a) for a in args if not a.startswith("-")):
        return [f"{label}: в команде назван файл защиты, его меняет только человек"]
    if patch_headers_protected(raw):
        return [f"{label}: патч в команде меняет файлы защиты, их правит только человек"]
    return []


def check_git_alias(sub, rest, cwd, depth):
    value = run_git(cwd, "config", "--get", f"alias.{sub}")
    if not value:
        return []
    if depth >= MAX_DEPTH:
        return ["слишком глубокая вложенность алиасов git"]
    if value.startswith("!"):
        return check_command(value[1:] + " " + shlex.join(rest), cwd, depth + 1)
    try:
        expanded = shlex.split(value)
    except ValueError:
        return [f"алиас git {sub} не удалось разобрать"]
    return check_git(expanded + rest, cwd, [], depth + 1)


def commit_short_n(args):
    for tok in args:
        if tok == "--":
            return False
        if re.fullmatch(r"-[A-Za-z]+", tok):
            for ch in tok[1:]:
                if ch == "n":
                    return True
                if ch in "mFcCtSu":  # takes a value: the rest of the token is it
                    break
    return False


def check_push(args, cwd):
    reasons, positional = [], []
    delete = repo_flag = False
    value_opts = {"-o", "--push-option", "--receive-pack", "--exec"}
    i = 0
    while i < len(args):
        tok = args[i]
        i += 1
        if tok == "--":
            positional += args[i:]
            break
        if not tok.startswith("-"):
            positional.append(tok)
        elif any(long_opt(tok, full, "--for") for full in
                 ("--force", "--force-with-lease", "--force-if-includes")):
            reasons.append("force push запрещён")
        elif long_opt(tok, "--mirror", "--mi") or long_opt(tok, "--all", "--al") \
                or long_opt(tok, "--branches", "--br"):
            reasons.append(f"git push {tok} обновит и main")
        elif long_opt(tok, "--delete", "--de"):
            delete = True
        elif long_opt(tok, "--repo", "--rep"):
            repo_flag = True
            i += 0 if "=" in tok else 1
        elif tok in value_opts:
            i += 1
        elif re.fullmatch(r"-[A-Za-z0-9]+", tok):
            if "f" in tok:
                reasons.append("force push запрещён")
            if "d" in tok:
                delete = True
    for tok in positional:
        if "$" in tok or "`" in tok:
            reasons.append(f"в аргументе git push переменная или подстановка ({tok}): "
                           "куда пойдёт push, не видно")
    refspecs = positional if repo_flag else positional[1:]
    branch = None
    for spec in refspecs:
        if spec.startswith("+"):
            reasons.append("force push запрещён (+refspec)")
            spec = spec[1:]
        if spec == ":" or any(ch in spec for ch in "*?["):
            reasons.append(f"refspec {spec} может задеть main")
            continue
        src, _, dst = spec.partition(":")
        dst = dst or src
        if dst in ("HEAD", "@"):
            branch = branch or current_branch(cwd)
            dst = branch or ""
        if dst in SESSION_REFS:
            reasons.append("session-logs reserved for log_session.py publish")
        elif dst in PROTECTED_REFS:
            reasons.append("push в main запрещён" + (" (удаление)" if delete or not src else ""))
        if dst.startswith(("claim/", "refs/heads/claim/", "heads/claim/")):
            reasons.append("Historical claim refs are read-only")
    if not refspecs and not delete:
        if current_branch(cwd) in PROTECTED_REFS:
            reasons.append("git push без refspec из защищённой ветки запрещён")
        remote = positional[0] if positional and not repo_flag else "origin"
        for spec in (run_git(cwd, "config", "--get-all", f"remote.{remote}.push") or "").split():
            if spec.lstrip("+").split(":")[-1] in PROTECTED_REFS or "*" in spec:
                reasons.append(f"remote.{remote}.push ({spec}) направляет push в защищённую ветку")
    return reasons


def check_config(args):
    keys = [a for a in args if DANGEROUS_KEYS.match(a)]
    edits = {"-e", "--edit", "edit"}
    if edits & set(args):
        return ["git config --edit запрещён: правьте настройки командами, их видно проверке"]
    if not keys:
        return []
    reason = [f"нельзя менять {keys[0]}: это отключает хуки, прячет команды или "
              "перенаправляет push"]
    if args and args[0] in ("set", "unset", "rename-section", "remove-section"):
        return reason
    if args and args[0] in ("get", "list"):
        return []
    writes = {"--unset", "--unset-all", "--replace-all", "--add", "--rename-section",
              "--remove-section"}
    if writes & set(args):
        return reason
    if {"--get", "--get-all", "--get-regexp", "-l", "--list", "--get-urlmatch"} & set(args):
        return []
    if args[args.index(keys[0]) + 1:]:  # a value follows the key (it may start with "-")
        return reason
    return []


def check_update_ref(args, cwd):
    positional = [a for a in args if not a.startswith("-")]
    if (SESSION_REFS.intersection(positional) or "refs/remotes/origin/session-logs" in positional
            or ("HEAD" in positional and current_branch(cwd) in SESSION_REFS)):
        return ["session-logs reserved for log_session.py publish"]
    targets_main = "refs/heads/main" in positional or any("$" in a for a in positional)
    if not targets_main and positional and positional[0] == "HEAD":
        targets_main = current_branch(cwd) == "main"
    if "--stdin" in args:
        targets_main = True  # refs come from stdin and cannot be seen here
    if targets_main and has_remote(cwd):
        return ["git update-ref по refs/heads/main запрещён в репозитории с remote"]
    return []


def gh_api_parts(args):
    """Return (endpoint, method, field values, hidden) of a `gh api` call."""
    endpoint, method, fields, hidden = None, None, [], False
    value_opts = {"-H", "--header", "-q", "--jq", "-t", "--template", "--hostname",
                  "--cache", "-p", "--preview"}
    field_opts = {"-f", "--raw-field", "-F", "--field"}
    i = 0
    while i < len(args):
        tok = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if tok in ("-X", "--method"):
            method, i = nxt.upper(), i + 2
        elif tok.startswith("-X") and len(tok) > 2:
            method, i = tok[2:].upper(), i + 1
        elif tok.startswith("--method="):
            method, i = tok.split("=", 1)[1].upper(), i + 1
        elif tok in field_opts or re.match(r"--(raw-)?field=", tok) or \
                (tok[:2] in ("-f", "-F") and len(tok) > 2):
            value = nxt if tok in field_opts else \
                tok.split("=", 1)[1] if tok.startswith("--") else tok[2:]
            if tok.startswith("-F") or tok.startswith("--field"):
                hidden = hidden or value.partition("=")[2].startswith("@")
            fields.append(value)
            i += 2 if tok in field_opts else 1
        elif tok == "--input" or tok.startswith("--input="):
            fields.append("@input=" + (tok.split("=", 1)[1] if "=" in tok else nxt))
            hidden = True
            i += 1 if "=" in tok else 2
        elif tok in value_opts:
            i += 2
        elif tok.startswith("-"):
            i += 1
        else:
            endpoint = endpoint or tok
            i += 1
    if method is None:
        method = "POST" if fields else "GET"
    return endpoint or "", method, fields, hidden


def shell_vars_in_graphql(blob):
    """$name uses that are not declared GraphQL variables ($name: Type)."""
    declared = set(re.findall(r"\$([A-Za-z_]\w*)\s*:", blob))
    used = re.findall(r"\$(\{|\(|[A-Za-z_]\w*)", blob)
    return [u for u in used if u not in declared]


def gh_words(args):
    """Subcommand words of a gh call, skipping flags and the values of -R/--repo."""
    words, i = [], 0
    while i < len(args):
        tok = args[i]
        if tok in GH_VALUE_FLAGS:
            i += 2
            continue
        if not tok.startswith("-"):
            words.append(tok)
        i += 1
    return words


HUMAN_GATE_REASON = ("метку human-gate агент не снимает и не заменяет набор меток: "
                     "снять её может только человек")


def check_pr_merge(args):
    """`gh pr merge` is the merge path; it may not bypass protection or defer the merge.

    --admin skips the branch protection checks; --auto (like the GraphQL mutation
    enablePullRequestAutoMerge) merges later, when the agent no longer checks the PR.
    """
    for tok in args:
        if tok == "--":
            break
        if long_opt(tok, "--admin", "--ad"):
            return ["gh pr merge --admin запрещён: он обходит защиту ветки"]
        if long_opt(tok, "--auto", "--au"):
            return ["gh pr merge --auto запрещён: агент сливает сам, когда условия выполнены"]
    return []


def gh_remove_label_values(args):
    values, i = [], 0
    while i < len(args):
        tok = args[i]
        if tok == "--remove-label" and i + 1 < len(args):
            values.append(args[i + 1])
            i += 2
            continue
        if tok.startswith("--remove-label="):
            values.append(tok.split("=", 1)[1])
        i += 1
    return values


def names_human_gate(values):
    return any(label.strip().casefold() == HUMAN_GATE
               for value in values for label in value.split(","))


def unquote_stable(text, rounds=3):
    """Decode percent escapes until stable (at most `rounds` times):
    %256derge -> %6derge -> merge. Double encoding must not hide a route."""
    for _ in range(rounds):
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    return text


def normalize_api_path(path):
    """Decode percent escapes (stable), unify slashes and case: GitHub routes are
    case-insensitive and %2f is a slash, so encoded forms must not hide routes."""
    text = unquote_stable(path.replace("\\", "/"))
    return re.sub(r"/{2,}", "/", text).lower()


def gh_api_ref_values(path, fields):
    """Return decoded values only for fields that carry refs on this route."""
    route = re.split(r"(?:^|/)repos/[^/]+/[^/]+/", path, maxsplit=1)[-1]
    names = next((keys for pattern, keys in GH_API_REF_FIELDS
                  if re.fullmatch(pattern, route)), ())
    refs = []
    for field in fields:
        name, sep, value = field.partition("=")
        if sep and name in names:
            refs.append((name, unquote_stable(value)))
    return refs


def check_gh(args, cwd, depth, opaque=False, raw=""):
    words = gh_words(args)
    if words[:1] == ["alias"] and words[1:2] and words[1] in ("set", "import"):
        return ["gh alias set/import запрещён: алиас прячет команду от проверки"]
    if words[:1] == ["auth"] and (words[1:2] == ["token"] or any(
            a in ("--show-token", "-t") for a in args)):
        return ["gh auth token / --show-token запрещён: токен агенту не нужен, он есть у gh"]
    if words[:1] == ["extension"] or words[:1] == ["config"]:
        return [f"gh {words[0]} запрещён: расширения и настройки gh прячут команды от проверки"]
    if opaque and words[:1] in (["pr"], ["api"]):
        return ["gh pr/api с аргументами из xargs/find не проверить: запрещено"]
    if words[:2] == ["pr", "review"] and any(a == "--dismiss" or a.startswith("--dismiss=")
                                             for a in args):
        return ["снимать чужие ревью (dismiss) агенту нельзя"]
    if words[:2] == ["pr", "merge"]:
        return check_pr_merge(args)
    if len(words) >= 2 and words[0] in ("pr", "issue") and words[1] == "edit" \
            and names_human_gate(gh_remove_label_values(args)):
        return [HUMAN_GATE_REASON]
    if len(words) >= 3 and words[0] == "label" and words[1] in ("delete", "edit") \
            and any(a.casefold() == HUMAN_GATE for a in args):
        return [HUMAN_GATE_REASON]
    if words and words[0] not in GH_KNOWN:
        found, reasons = check_gh_alias(words[0], args, cwd, depth)
        return reasons if found else [
            f"gh {words[0]}: неизвестная подкоманда (расширение или алиас) не проверяется; "
            "разрешены только встроенные команды gh"]
    if words and words[0] not in GH_ALLOWED_WORDS and tuple(words[:2]) not in GH_ALLOWED_PAIRS:
        return [f"gh {' '.join(words[:2])}: подкоманда вне разрешённого списка "
                "(api, auth status, issue, pr, repo view|clone|list, label, run, "
                "workflow view|list, release view|list, search, status, browse, project, "
                "gist view|list)"]
    if words[:1] != ["api"]:
        return []
    endpoint, method, fields, hidden = gh_api_parts(args[args.index("api") + 1:])
    path = endpoint.split("?", 1)[0].strip("/")
    norm = normalize_api_path(path).strip("/")
    if endpoint == "graphql" or norm == "graphql":
        return check_graphql(fields, hidden)
    if method == "GET":
        return []
    if re.search(r"(^|/)(statuses|check-runs|check-suites)(/|$)", norm):
        return ["статусы и check-run на коммите ставит CI, агент их не пишет"]
    if (method == "DELETE" and re.search(r"(^|/)labels/human-gate$", norm, re.IGNORECASE)) or (
            method == "DELETE" and re.search(r"(^|/)(issues|pulls)/[^/]+/labels/?$", norm)) or (
            method in ("PUT", "PATCH") and re.search(r"(^|/)(issues|pulls)/[^/]+/labels/?$", norm)) or (
            method in ("PUT", "PATCH") and re.search(r"(^|/)(issues|pulls)/[^/]+$", norm)
            and any(f.startswith("labels") for f in fields)):
        return [HUMAN_GATE_REASON]
    if ("$" in norm or "`" in norm) and not re.fullmatch(
            r"repos/[^/$`]+/[^/$`]+/(issues|pulls)/\$\{?\w+\}?/(comments|reviews|requested_reviewers)",
            norm):
        return [f"gh api {method} {endpoint}: путь с переменной не проверить"]
    if re.search(r"(^|/)pulls/[^/]+/merge$", norm) or re.search(r"(^|/)merges$", norm):
        return ["слияние PR через gh api запрещено: сливаем командой gh pr merge"]
    refs = gh_api_ref_values(norm, fields)
    if re.search(r"git/refs?/heads/(main|session-logs)$", norm) or any(
            value in {"refs/heads/main", "refs/heads/session-logs"} or (name in {"ref", "new_name"} and value in PROTECTED_REFS)
            for name, value in refs):
        return ["запись в защищённую ветку через gh api запрещена"]
    if re.search(r"(^|/)branches/(main|session-logs)(/|$)", norm):
        return ["изменение защищённой ветки через gh api запрещено"]
    if re.search(r"(^|/)contents/", norm):
        branches = [value for name, value in refs if name == "branch"]
        if not branches or any(branch in PROTECTED_REFS for branch in branches):
            return ["gh api contents требует явную незащищённую ветку"]
    if re.search(r"(^|/)pulls/[^/]+/reviews/[^/]+/dismissals$", norm):
        return ["снимать чужие ревью (dismissals) через gh api агенту нельзя"]
    if re.search(r"git/refs?/heads/claim/", norm) or (re.search(r"git/refs$", norm) and any(
            name == "ref" and value.startswith(("refs/heads/claim/", "heads/claim/", "claim/"))
            for name, value in refs)):
        return ["Historical claim refs are read-only"]
    return []


def check_graphql(fields, hidden):
    """Only the query text decides what runs; other fields are variables (data)."""
    queries = [f.split("=", 1)[1] for f in fields if f.startswith("query=")]
    if hidden or not queries:
        return ["gh api graphql с запросом из файла или --input не проверить: запрещено"]
    blob = " ".join(queries)
    if shell_vars_in_graphql(blob) or "`" in blob:
        return ["в запросе gh api graphql переменная shell: запрос не виден проверке"]
    m = GRAPHQL_BLOCKED.search(blob)
    if m:
        return [f"мутация {m.group(1)} через gh api graphql запрещена "
                "(слияние PR, запись веток, метки, защита веток)"]
    if "refs/heads/main" in blob or "refs/heads/session-logs" in blob:
        return ["запись в защищённую ветку через gh api graphql запрещена"]
    return []


def check_gh_alias(name, args, cwd, depth):
    try:
        out = subprocess.run(["gh", "alias", "list"], capture_output=True, text=True,
                             timeout=5, cwd=cwd if os.path.isdir(cwd) else None)
    except (OSError, subprocess.SubprocessError):
        return False, []
    for line in out.stdout.splitlines():
        alias, _, expansion = line.partition(":")
        if alias.strip() != name:
            continue
        expansion = expansion.strip().strip("'\"")
        if depth >= MAX_DEPTH:
            return True, ["слишком глубокая вложенность алиасов gh"]
        rest = args[args.index(name) + 1:]
        if expansion.startswith("!"):
            return True, check_command(expansion[1:] + " " + shlex.join(rest), cwd, depth + 1)
        try:
            return True, check_gh(shlex.split(expansion) + rest, cwd, depth + 1)
        except ValueError:
            return True, [f"алиас gh {name} не удалось разобрать"]
    return False, []


def write_targets(prog, args):
    """Paths a file-changing command writes, moves or deletes."""
    rest = [a for a in args[1:] if not a.startswith("-")]
    if prog in ("rm", "rmdir", "mv", "chmod", "chown", "chgrp", "truncate", "touch", "shred",
                "unlink", "ln", "chflags", "xattr", "setfacl", "tee"):
        return rest
    if prog in ("cp", "install", "rsync", "scp", "ditto"):
        return rest[-1:]
    if prog in ("sed", "gsed", "perl"):
        in_place = any(re.fullmatch(r"-[A-Za-z]*i.*", a) or a.startswith("--in-place")
                       for a in args[1:])
        return rest if in_place else []
    if prog == "dd":
        return [a[3:] for a in args[1:] if a.startswith("of=")]
    return []


def interpreter_script(args):
    """Script file of `python x.py`, `py -3 x.py`, `node x.js`; None for -c/-e/-m/stdin."""
    with_value = {"-X", "-W", "-r", "--require", "--import", "--loader", "--experimental-loader"}
    code_flags = {"-c", "-e", "-E", "--eval", "-p", "-pe", "-ne", "-pi", "-Command", "-m", "-"}
    i = 1
    while i < len(args):
        tok = args[i]
        if tok in code_flags:
            return None
        if tok in with_value:
            i += 2
        elif tok.startswith("-"):
            i += 1
        elif tok in ("run", "exec") and program(args[0]) in ("deno", "bun"):
            i += 1
        else:
            return tok
    return None


def is_trusted_tool(cwd, script):
    """A tracked, unchanged-against-HEAD script of tools/ or .agents/skills/*/scripts/.

    Python can import from the script's directory before searching the standard
    library, so changes to importable files there also revoke trust.
    """
    top = run_git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return False
    top = os.path.realpath(top)
    full = os.path.realpath(os.path.join(cwd, os.path.expanduser(script)))
    if not full.startswith(top + os.sep):
        return False
    rel = os.path.relpath(full, top).replace(os.sep, "/")
    if not TRUSTED_DIRS.match(rel):
        return False
    git = ["git", "-C", top, "--literal-pathspecs"]
    try:
        tracked = subprocess.run(git + ["ls-files", "--error-unmatch", "--", rel],
                                 capture_output=True, text=True, timeout=3)
        if tracked.returncode != 0:
            return False
        clean = subprocess.run(git + ["diff", "--quiet", "HEAD", "--", rel],
                               capture_output=True, text=True, timeout=3)
        if clean.returncode != 0:
            return False
        # -uall expands untracked directories. Ignored files can be imported too.
        script_dir = rel.rsplit("/", 1)[0]
        status = subprocess.run(
            git + ["status", "--porcelain=v1", "-z", "-uall", "--ignored=traditional",
                   "--no-renames", "--", script_dir],
            capture_output=True, timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if status.returncode != 0:
        return False
    import_suffixes = (b".py", b".pyw", b".pyc", b".pth", b".so", b".pyd")
    for entry in status.stdout.split(b"\0"):
        name = entry[3:].rstrip(b"/")
        # tools/.venv is the ignored tools venv (run_all.sh needs it): its packages are not imported from the script directory.
        if entry[:2] == b"!!" and b"/.venv/" in b"/" + name + b"/":
            continue
        # A directory here is a nested repository or a symlink: git does not list its files.
        if name and (name.lower().endswith(import_suffixes)
                     or os.path.isdir(os.path.join(os.fsencode(top), name))):
            return False
    return True


def scan_script(prog, script, cwd, text):
    """Reasons from scanning the file `script` that `prog` is asked to run."""
    if is_trusted_tool(cwd, script):
        return []
    body = read_text_file(cwd, script)
    if body is not None and SCRIPT_DANGER.search(body):
        reason = (f"скрипт {script} ({prog}) содержит слияние через API мимо gh pr merge, "
                  "push в main, снятие ревью или обход охраны")
        if re.search(r"(^|/)(tools|scripts)/", script.replace("\\", "/")):
            reason += (" (штатная тулза теряет доверие, если рядом лежат неотслеживаемые, "
                       "изменённые или игнорируемые модули, в т. ч. __pycache__ после тестов: "
                       "проверь `git status --ignored -uall -- <каталог скрипта>`, удали лишнее, "
                       "например `find tools .agents -name __pycache__ -prune -exec rm -rf {} +`, "
                       "и повтори)")
        return [reason]
    if body is None and read_script(cwd, script) is None and SCRIPT_DANGER.search(text):
        return [f"{prog} {script}: файл не прочитать, а в команде есть запрещённый шаблон"]
    return []


def http_reasons(prog, args):
    """curl/wget/httpie call to the GitHub API with a method other than GET."""
    if not any(GITHUB_API_HOST.search(a) for a in args):
        return []
    method, writes, i = None, False, 1
    value_flags = {"-X", "--request", "--method"}
    while i < len(args):
        tok = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if tok in value_flags:
            method, i = nxt.upper(), i + 2
            continue
        if tok.startswith(("--request=", "--method=")):
            method = tok.split("=", 1)[1].upper()
        elif tok.startswith("-X") and len(tok) > 2:
            method = tok[2:].upper()
        elif re.match(r"--(data|data-\w+|form|form-string|upload-file|json|post-data|post-file|"
                      r"body-data|body-file|form-data)(=|$)", tok) \
                or tok in ("-d", "-F", "-T") or (tok == "-f" and prog != "curl"):
            writes = True
        elif re.fullmatch(r"-[A-Za-z]+", tok) and any(c in tok[1:] for c in "dFT"):
            writes = True
        elif prog in ("http", "https", "httpie", "xh", "xhs") and not tok.startswith("-"):
            if re.fullmatch(r"[A-Za-z]{3,7}", tok) and tok.isupper():
                method = tok.upper()
            elif re.match(r"[\w.\[\]-]+(:=|=(?!=)|@)", tok):
                writes = True
        i += 1
    if (method and method != "GET") or writes:
        return [f"{prog} к api.github.com/uploads.github.com с методом не GET запрещён: "
                "запись в GitHub идёт через gh и tools/*, а не напрямую"]
    return []


def make_opt_value(tok, nxt):
    """Value of a make option that takes one, and how many tokens it consumes."""
    if tok.startswith("--") and "=" in tok:
        return tok.split("=", 1)[1], 1
    if len(tok) > 2 and not tok.startswith("--"):
        return tok[2:], 1
    return nxt, 2


def makefile_rules(text):
    """Best-effort Makefile parse: ({target: (prereqs, recipe lines)}, rule order).

    Recipes can follow a semicolon on a rule or start with a tab below it.
    Backslash continuations are joined before reading the rule.
    """
    rules, order, cur = {}, [], []
    logical, buf, is_recipe = [], "", False
    for raw in text.split("\n"):
        if not buf and raw.startswith("\t") and raw.strip():
            is_recipe = True
        buf = f"{buf} {raw.strip()}".strip() if buf else raw.strip()
        if buf.endswith("\\"):
            buf = buf[:-1].rstrip()
            continue
        if buf:
            logical.append((buf, is_recipe))
        buf, is_recipe = "", False
    for line, is_recipe in logical:
        if is_recipe and cur:
            for target in cur:
                rules[target][1].append(line)
            continue
        if is_recipe or line.startswith("#"):
            continue
        if MAKE_VAR_ASSIGN.match(line) or MAKE_DIRECTIVE.match(line):
            continue
        m = MAKE_RULE.match(line)
        if m:
            targets = m.group(1).split()
            tail = line[m.end():].lstrip()
            if MAKE_VAR_ASSIGN.match(tail):
                cur = []
                continue
            parts = re.split(r"(?<!\\)([;#])", tail, maxsplit=1)
            prereqs = [p for p in parts[0].split() if not re.search(r"[$()%]", p)]
            for target in targets:
                if target not in rules:
                    rules[target] = [[], []]
                    order.append(target)
                rules[target][0] = list(dict.fromkeys(rules[target][0] + prereqs))
                if parts[1:2] == [";"] and parts[2].strip():
                    rules[target][1].append(parts[2])
            cur = targets
        else:
            cur = []
    return rules, order


def make_goal_recipes(rules, goal):
    """Recipe lines of a goal and of its prerequisites, transitively."""
    seen, lines, stack = set(), [], [goal]
    while stack:
        name = stack.pop()
        if name in seen or name not in rules:
            continue
        seen.add(name)
        prereqs, recipe = rules[name]
        lines += recipe
        stack += prereqs
    return lines


def check_make_recipe(line, goal, base, depth):
    line = line.lstrip(" \t@+-")
    try:
        sub = check_command(line, base, depth + 1)
    except ValueError:  # unbalanced quotes in the recipe: the coarse scan decides
        sub = ["команду не удалось разобрать"] if OPAQUE.search(line) else []
    if sub:
        return [f"make {goal}: в рецепте запрещённая команда — {sub[0]}"]
    if OPAQUE.search(line) and re.search(r"\$\(\s*(SHELL|shell)\b|\beval\b|`", line,
                                         re.IGNORECASE):
        return [f"make {goal}: рецепт с eval/$(SHELL) и опасным шаблоном не проверить: запрещено"]
    return []


def check_make(args, cwd, depth):
    """`make` goals, inline variables and --eval code: recipes that push to main or
    write through the guarded API are checked like the commands themselves. A missing
    Makefile or an ordinary goal stays allowed."""
    reasons, base = [], cwd
    files, goals, values, evals = [], [], [], []
    i = 0
    while i < len(args):
        tok = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if tok.startswith("-C") or long_opt(tok, "--directory", "--dir"):
            dir_arg, step = make_opt_value(tok, nxt)
            if dir_arg:
                base = os.path.join(base, os.path.expanduser(dir_arg))
            i += step
        elif tok.startswith("-f") or long_opt(tok, "--file", "--fil") \
                or long_opt(tok, "--makefile", "--mak"):
            val, step = make_opt_value(tok, nxt)
            files.append(val)
            i += step
        elif tok.startswith("-E") or long_opt(tok, "--eval", "--ev"):
            code, step = make_opt_value(tok, nxt)
            evals.append(code)
            i += step
        elif tok in ("-o", "-W", "-I", "--old-file", "--what-if", "--include-dir") \
                or re.match(r"-[OWI].", tok) or long_opt(tok, "--old-file", "--old") \
                or long_opt(tok, "--what-if", "--what") \
                or long_opt(tok, "--include-dir", "--inc"):
            _, step = make_opt_value(tok, nxt)
            i += step
        elif tok == "-j":
            i += 2 if nxt.isdigit() else 1
        elif tok.startswith("-") and len(tok) > 1:
            i += 1
        elif MAKE_ASSIGN.match(tok):
            values.append(tok.split("=", 1)[1])
            i += 1
        else:
            goals.append(tok)
            i += 1
    for code in values:
        reasons += check_command(code, base, depth + 1)
    if "-" in files:
        reasons.append("makefile из stdin (make -f -) не проверить: запрещено")
        return reasons
    bodies = [(code, True) for code in evals]  # Evaluated before reading the makefiles.
    if files:
        bodies.extend((read_text_file(base, name), False) for name in files)
    else:
        for name in ("GNUmakefile", "makefile", "Makefile"):
            body = read_text_file(base, name)
            if body is not None:
                bodies.append((body, False))
                break
    rules, order = {}, []
    for body, is_eval in bodies:
        if body is None:
            continue
        part, part_order = makefile_rules(body)
        if is_eval and not part:
            reasons += check_command(body, base, depth + 1)
        for target in part_order:
            if target not in rules:
                rules[target] = [[], []]
                order.append(target)
            # Keep all recipe candidates and prerequisites for repeated rules.
            prereqs, recipes = part[target]
            rules[target][0].extend(prereqs)
            rules[target][1].extend(recipes)
    for goal in goals or order[:1]:  # no goal: make runs the default (first) rule
        for line in make_goal_recipes(rules, goal):
            reasons += check_make_recipe(line, goal, base, depth)
    return reasons


def check_segment(args, assigns, cwd, depth, opaque, herestring, text, raw=""):
    """Check one simple command. Returns (reasons, new cwd)."""
    reasons = []
    prog = program(args[0])
    if prog in ("cd", "pushd") and len(args) > 1 and not args[1].startswith("-"):
        return [], os.path.join(cwd, os.path.expanduser(args[1]))
    if any(a.split("=", 1)[0].upper() in BYPASS_NAMES for a in assigns) or (
            prog in ENV_SETTERS and any(a.split("=", 1)[0].upper() in BYPASS_NAMES
                                        for a in args[1:])):
        reasons.append("PIG_ALLOW_MAIN_PUSH и PIG_GUARD_MAINTENANCE выставляет только человек")
    if not maintenance():
        for target in write_targets(prog, args):
            if is_protected(cwd, target):
                reasons.append(f"{prog} {target}: файл защиты меняет только человек")
    if prog in SHELLS:
        mode, value = shell_mode(args)
        if mode == "c":
            if opaque and (re.search(r"\bgh\b", raw or text)
                           or re.search(r"\bgit\b[\s\S]*\bpush\b", raw or text)):
                reasons.append("xargs/find -exec/parallel с sh -c: подставляемые аргументы не "
                               "проверить, а в команде есть gh или git push")
            reasons += check_command(value, cwd, depth + 1)
        elif mode == "script" and read_script(cwd, value) is not None:
            reasons += check_command(read_script(cwd, value), cwd, depth + 1)
            reasons += scan_script(prog, value, cwd, text)
        elif herestring is not None:
            reasons += check_command(herestring, cwd, depth + 1)
        elif OPAQUE.search(text):
            reasons.append(f"{prog} читает команды из stdin или файла, а в тексте есть "
                           "опасный шаблон")
    elif prog in ("source", ".") and len(args) > 1:
        script = read_script(cwd, args[1])
        if script is not None:
            reasons += check_command(script, cwd, depth + 1)
        elif OPAQUE.search(text):
            reasons.append("source нечитаемого скрипта рядом с опасным шаблоном")
    elif prog in INTERPRETERS or re.fullmatch(r"python3(\.\d+)?", prog):
        code = [args[j + 1] for j, a in enumerate(args[:-1])
                if a in ("-c", "-e", "-E", "--eval", "-p", "-pe", "-ne", "-pi", "-Command")]
        for snippet in code:
            if OPAQUE.search(snippet) or (INLINE_DANGER.search(snippet) and not maintenance()):
                reasons.append(f"код {prog} трогает git push/gh или файлы защиты")
        script = interpreter_script(args)
        if script:
            reasons += scan_script(prog, script, cwd, text)
    elif prog == "eval":
        reasons += check_command(" ".join(args[1:]), cwd, depth + 1)
    elif prog == "find":
        for j, a in enumerate(args):
            if a in ("-exec", "-execdir", "-ok", "-okdir") and j + 1 < len(args):
                inner, inner_assigns, _ = unwrap(args[j + 1:])
                if inner:
                    reasons += check_segment(inner, inner_assigns, cwd, depth + 1, True,
                                             None, text, raw)[0]
    elif prog == "unity":
        if any(a in UNITY_HUMAN_ONLY for a in args[1:]):
            reasons.append("unity auth/license/terms/setup — шаги только человека "
                           "(docs/unity/toolchain.md)")
    elif prog == "git":
        reasons += check_git(args[1:], cwd, assigns, depth, opaque, raw)
    elif prog == "gh":
        reasons += check_gh(args[1:], cwd, depth, opaque, raw)
    elif prog in MAKE_NAMES:
        reasons += check_make(args[1:], cwd, depth)
    elif prog.lower() in HTTP_CLIENTS:
        reasons += http_reasons(prog.lower(), args)
    elif prog == "patch":
        reasons += check_patch_tool("patch", args[1:], cwd, raw)
    elif ("/" in args[0] or "\\" in args[0]) and not maintenance():
        # ./x, path/to/x: the file is run directly; read it like a script
        reasons += scan_script(args[0], args[0], cwd, text)
    return reasons, cwd


def check_command(command, cwd, depth=0):
    if depth > MAX_DEPTH:
        return ["слишком глубокая вложенность shell -c"]
    reasons = []
    if GIT_CONFIG_ENV.search(command):
        reasons.append("GIT_CONFIG_COUNT/KEY/VALUE/PARAMETERS запрещены: так подменяют "
                       "core.hooksPath и алиасы")
    text, scripts = strip_heredocs(command)
    text = strip_comments(text)
    for inner in scripts + substitutions(text):
        reasons += check_command(inner, cwd, depth + 1)
    for seg, writes, herestring in segments(text):
        if not maintenance():
            for target in writes:
                if is_protected(cwd, target):
                    reasons.append(f"перенаправление в {target}: файл защиты меняет только человек")
        args, assigns, opaque = unwrap(seg)
        if not args:
            continue
        found, cwd = check_segment(args, assigns, cwd, depth, opaque, herestring, text, command)
        reasons += found
    return reasons


def evaluate(command, cwd):
    try:
        reasons = check_command(command, cwd)
    except ValueError:  # unbalanced quotes and the like: fall back to a coarse scan
        reasons = ["команду не удалось разобрать, а в ней есть опасный шаблон"] \
            if OPAQUE.search(command) or ENV_BYPASS.search(command) else []
    return list(dict.fromkeys(reasons))


# ------------------------------------------------------------- file tools

def patch_paths(patch):
    return [m.group(2).strip() for m in re.finditer(
        r"^\*\*\* (Add File|Update File|Delete File|Move to): (.+)$", patch, re.MULTILINE)]


def evaluate_file_tool(tool_name, tool_input, cwd):
    if tool_name == "apply_patch":
        patch = tool_input.get("command") or tool_input.get("patch") or tool_input.get("input")
        if isinstance(patch, list):
            patch = "\n".join(map(str, patch))
        paths = patch_paths(patch or "")
    else:
        paths = [tool_input.get(k) for k in ("file_path", "notebook_path", "path")]
    blocked = [p for p in paths if isinstance(p, str) and is_protected(cwd, p)]
    return [f"{p}: файл защиты меняет только человек" for p in blocked]


def in_scope(cwd, command="", paths=()):
    """True in cl4uneck/pig-game-development, cl4uneck/pig-game-base and their worktrees.

    Also true when the repository carries this guard, or the text names a pig
    repository (the command may `cd` there from a foreign directory). The
    Codex hook is global, so everywhere else the guard stays out of the way.
    PIG_GUARD_FORCE=1 (tests) forces it on.
    """
    if os.environ.get("PIG_GUARD_FORCE") == "1" or PIG_TEXT.search(command or ""):
        return True
    for start in [cwd, *paths]:
        d = resolve(cwd, start) if start != cwd else cwd
        while d and not os.path.isdir(d) and os.path.dirname(d) != d:
            d = os.path.dirname(d)
        top = run_git(d, "rev-parse", "--show-toplevel") if d else None
        if not top:
            continue
        url = run_git(d, "remote", "get-url", "origin") or ""
        if PIG_REPO.search(url.strip()) or os.path.exists(
                os.path.join(top, ".claude/hooks/guard_bash.py")):
            return True
    return False


def run():
    try:
        data = json.load(sys.stdin)
    except (ValueError, OSError):
        print("guard_bash: не удалось прочитать JSON хука со stdin", file=sys.stderr)
        return 2
    tool = data.get("tool_name") or "Bash"
    tool_input = data.get("tool_input") or {}
    cwd = data.get("cwd") or os.getcwd()
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"):
        paths = [tool_input.get(k) for k in ("file_path", "notebook_path", "path")]
        if tool == "apply_patch":
            patch = tool_input.get("command") or tool_input.get("patch") or tool_input.get("input")
            paths += patch_paths("\n".join(map(str, patch)) if isinstance(patch, list)
                                 else patch or "")
        if not in_scope(cwd, paths=[p for p in paths if isinstance(p, str)]):
            return 0
        reasons, hint = evaluate_file_tool(tool, tool_input, cwd), FILE_HINT
    else:
        command = tool_input.get("command")
        if isinstance(command, list):
            command = shlex.join(map(str, command))
        if not isinstance(command, str) or not command.strip():
            return 0
        if not in_scope(cwd, command):
            return 0
        reasons, hint = evaluate(command, cwd), FLOW_HINT
    if not reasons:
        return 0
    print("Заблокировано guard_bash: " + "; ".join(reasons) + ".\n" + hint, file=sys.stderr)
    return 2


def main():
    try:
        return run()
    except Exception as exc:  # noqa: BLE001 - any failure must block (exit 1 would let it pass)
        print(f"guard_bash: внутренняя ошибка ({type(exc).__name__}: {exc}). "
              "Вызов заблокирован; сообщите человеку и запустите tools/install-agent-guards --check.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
