"""Команды из скилла `continue-work` разбираются CLI тулз без ошибок (без сети).

Из SKILL.md берутся команды в обратных кавычках с путём `tools/…` или `…/scripts/…`; вместо `<…>`
подставляются заглушки; аргументы разбирает настоящий argparse тулзы. Разбор перехватывается на
первом `ArgumentParser.parse_args`, сама команда не выполняется.
"""

import argparse
import contextlib
import importlib.util
import io
import re
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".agents" / "skills" / "continue-work" / "SKILL.md"
SCRIPT_RE = re.compile(r"^(?:tools/[\w.-]+|\.agents/skills/[\w-]+/scripts/[\w.-]+)$")
SPAN_RE = re.compile(r"`([^`\n]+)`")
PLACEHOLDER_RE = re.compile(r"<[^<>\n]*>")
NUMERIC = re.compile(r"^(N|PR|P|SESSION_PCT|WEEKLY_PCT|START_PCT|U|номер.*|текущий|текущий.*|issue|число)$", re.IGNORECASE)
LOG_FLAG_SUBCOMMANDS = {"swarm_claim.py": {"claim", "heartbeat", "release", "takeover", "reap"},
                        "swarm_seed.py": {"apply"}, "swarm_queue.py": {"unblock"}, "merge.py": None}


class Parsed(Exception):
    def __init__(self, ns):
        self.ns = ns


def stub(match):
    inner = match.group(0)[1:-1].strip()
    if "|" in inner:
        return inner.split("|")[0].strip()
    if NUMERIC.match(inner):
        return "12"
    return "x"


def script_path(token):
    for cand in (ROOT / token, ROOT / (token + ".py")):
        if cand.is_file() and cand.suffix == ".py":
            return cand
    return None


def extract_commands(text=None):
    """[(исходный текст, путь скрипта, argv после подстановки заглушек, неполная?)]."""
    text = text if text is not None else SKILL.read_text(encoding="utf-8")
    found = []
    for raw in SPAN_RE.findall(text):
        span = re.sub(r"^(?:PY|python3|py -3)\s+", "", raw.strip())
        if "\\" in span or ".cmd" in span or span.startswith(("gh ", "git ", "~/", "bash ")):
            continue
        if re.match(r"^(?:validate|plan|apply)\s+--seed\b", span):  # хвост цепочки `swarm_seed.py validate → plan → apply`
            span = "tools/swarm_seed.py " + span
        head = span.split(None, 1)[0] if span else ""
        if not SCRIPT_RE.match(head):
            continue
        rest = span[len(head):].strip()
        if not rest:
            continue  # упоминание тулзы, не команда
        incomplete = "…" in rest
        rest = rest.replace("…", " ")
        argv = shlex.split(PLACEHOLDER_RE.sub(stub, rest))
        found.append((raw, head, argv, incomplete))
    return found


def parse_with(path, argv):
    """Разобрать argv настоящим argparse тулзы; вернуть Namespace верхнего парсера."""
    name = "cw_" + re.sub(r"\W", "_", str(path.relative_to(ROOT)))
    sys.path.insert(0, str(ROOT / "tools"))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    original = argparse.ArgumentParser.parse_args

    def capture(self, args=None, namespace=None):
        raise Parsed(original(self, args, namespace))

    err = io.StringIO()
    try:
        spec.loader.exec_module(module)
        with mock.patch.object(argparse.ArgumentParser, "parse_args", capture), \
                mock.patch.object(sys, "argv", [str(path), *argv]), contextlib.redirect_stderr(err):
            try:
                module.main(argv) if _takes_argv(module.main) else module.main()
            except Parsed as done:
                return done.ns
            except SystemExit as exc:
                raise AssertionError(f"{path.name} {' '.join(argv)}: argparse отказал (код {exc.code}): "
                                     f"{err.getvalue().strip().splitlines()[-1:]}") from None
        raise AssertionError(f"{path.name}: разбор аргументов не вызван")
    finally:
        sys.modules.pop(name, None)
        if str(ROOT / "tools") in sys.path:
            sys.path.remove(str(ROOT / "tools"))


def _takes_argv(func):
    import inspect
    return bool(inspect.signature(func).parameters)


class TestContinueWorkCommands(unittest.TestCase):
    def test_commands_are_found(self):
        commands = extract_commands()
        scripts = {Path(h).name for _, h, _, _ in commands}
        for expected in ("swarm_queue.py", "swarm_claim.py", "swarm_seed.py", "swarm_stats.py", "log_session.py",
                         "t3_limits.py", "merge", "whoami.py", "timer.py", "contributor.py"):
            self.assertIn(expected, scripts)
        self.assertGreater(len(commands), 30)

    def test_every_command_parses(self):
        for raw, head, argv, incomplete in extract_commands():
            path = script_path(head)
            with self.subTest(raw):
                self.assertIsNotNone(path, f"скрипт {head} не найден")
                if incomplete:
                    # команда с «…» неполная: проверяем только, что подкоманда и флаги известны
                    try:
                        parse_with(path, argv)
                    except AssertionError as exc:
                        if "required" not in str(exc):
                            raise
                    continue
                parse_with(path, argv)

    def test_session_log_flag_is_where_the_skill_says(self):
        """Шаг «Обозначения»: `--session-log` стоит в каждой команде, которая пишет событие."""
        writes = {"swarm_claim.py": {"claim", "heartbeat", "release", "takeover", "reap"},
                  "swarm_seed.py": {"apply"}, "swarm_queue.py": {"unblock"}, "merge": {None}}
        seen = 0
        for raw, head, argv, _ in extract_commands():
            name = Path(head).name
            if name not in writes:
                continue
            first = argv[0] if name != "merge" else None
            if first not in writes[name] or (name == "swarm_queue.py" and "--apply" not in argv):
                continue
            seen += 1
            with self.subTest(raw):
                self.assertIn("--session-log", argv)
        self.assertGreater(seen, 8)

    def test_parsed_values_match_the_skill_flags(self):
        ns = parse_with(ROOT / "tools/swarm_claim.py",
                        shlex.split("claim --session-log L 12 --handle h --session s --machine m --letter L "
                                    "--vendor anthropic --branch task/12-x --kind revision"))
        self.assertEqual((ns.command, ns.kind, ns.session_log), ("claim", "revision", "L"))
        ns = parse_with(ROOT / "tools/swarm_claim.py",
                        shlex.split("release --session-log L 12 --handle h --machine m --to in-review"))
        self.assertEqual(ns.to, "in-review")

    def test_a_wrong_flag_is_caught(self):
        with self.assertRaises(AssertionError):
            parse_with(ROOT / "tools/swarm_queue.py", ["mine", "--nonexistent", "x"])


if __name__ == "__main__":
    unittest.main()
