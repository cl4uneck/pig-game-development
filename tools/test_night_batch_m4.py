"""Юнит-тесты ночного драйвера M4 (tools/night_batch_m4.py): шарды, возобновление, отчёт.

Настоящий Sim.Runner не нужен: фейковый раннер (скрипт ниже) читает манифест и пишет
детерминированные JSONL и отчёт v1 тем же контрактом, что `--mode corpus`.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import night_batch_m4 as nb  # noqa: E402
import verify_m4_seed_report  # noqa: E402

FAKE_RUNNER = textwrap.dedent('''
    import hashlib, json, os, sys, time
    a = sys.argv[1:]
    def opt(name):
        return a[a.index(name) + 1]
    first, last = (int(x) for x in opt("--seeds").split(".."))
    manifest = opt("--manifest")
    with open(os.environ["NB_FAKE_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps({"first": first, "last": last, "manifest": manifest}) + "\\n")
    if os.environ.get("NB_FAKE_PRINT_PATHS"):
        print("jsonl: " + opt("--jsonl") + " report: " + opt("--report") + " manifest: " + manifest)
    time.sleep(float(os.environ.get("NB_FAKE_SLEEP", "0")))
    fail_first = os.environ.get("NB_FAKE_FAIL_FIRST")
    if fail_first is not None and int(fail_first) == first:
        print("boom", file=sys.stderr)
        sys.exit(1)
    by_seed = {x["runSeed"]: x for x in json.load(open(manifest, encoding="utf-8"))["assignments"]}
    tech_fail = int(os.environ.get("NB_FAKE_TECH_FAIL_SEED", "-1"))
    lines, runs = [], []
    for seed in range(first, last + 1):
        m = by_seed[seed]
        h = int(hashlib.sha256(str(seed).encode()).hexdigest()[:8], 16)
        failed = seed == tech_fail
        rec = {k: m[k] for k in ("attemptId", "runSeed", "runSeedString", "breedId", "players", "composition",
                                  "controllerRoles", "traitSet", "ability", "botPolicy")}
        rec.update({"outcome": "technical_failure" if failed else ("escape" if h % 4 else "litter_exhausted"),
                    "firstRouteId": "route.main" if h % 3 else "route.ditch",
                    "availableRoutes": ["route.main", "route.ditch"], "attemptedRoutes": ["route.main"],
                    "winningRouteId": "route.main", "routeSwitched": False,
                    "escapeTimeSeconds": 60.0 + h % 50, "escapeDay": 1, "score": 100 + h % 40,
                    "deathsByCause": {}, "validRouteCount": 2, "invalidLayout": False, "stuck": False,
                    "hashMismatch": False, "forbiddenAction": False, "ticks": 1000 + h % 7,
                    "finalStateHash": format(h, "08x"), "errors": ["x"] if failed else []})
        lines.append(json.dumps(rec, separators=(",", ":")))
        runs.append({"seed": seed, "elapsed_clock_ticks": 1000000 + h % 1000})
    open(opt("--jsonl"), "w", encoding="utf-8", newline="\\n").write("\\n".join(lines) + "\\n")
    json.dump({"schema_version": 1, "run": {"mode": "game", "contentVersion": "c" * 64, "gameVersion": "1.0.0+fake",
               "clock_frequency_hz": 1000000000, "runs": runs}}, open(opt("--report"), "w", encoding="utf-8"))
    sys.exit(4 if tech_fail >= first and tech_fail <= last else 0)
''')


def make_repo(root: Path, name: str) -> Path:
    repo = root / name
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    for cmd in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "init"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True, env=env)
    return repo


class NightBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="night-batch-test-")
        self.addCleanup(self._td.cleanup)
        # Каталог НЕ резолвим: на macOS /var/... — симлинк на /private/var/..., драйвер обязан это пережить.
        self.root = Path(self._td.name)
        self.base = make_repo(self.root, "pig-game-base")
        self.dev = make_repo(self.root, "pig-game-development")
        self.fake = self.root / "fake_runner.py"
        self.fake.write_text(FAKE_RUNNER, encoding="utf-8")
        self.log = self.root / "invocations.log"
        os.environ["NB_FAKE_LOG"] = self.log.as_posix()
        for key in ("NB_FAKE_FAIL_FIRST", "NB_FAKE_TECH_FAIL_SEED", "NB_FAKE_PRINT_PATHS", "NB_FAKE_SLEEP"):
            os.environ.pop(key, None)
            self.addCleanup(os.environ.pop, key, None)
        self.addCleanup(os.environ.pop, "NB_FAKE_LOG", None)

    GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

    def git(self, repo: Path, *cmd: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True, text=True,
                              env={**os.environ, **self.GIT_ENV}).stdout.strip()

    def head(self, repo: Path) -> str:
        return self.git(repo, "rev-parse", "HEAD")

    def argv(self, out: Path, *extra: str, seeds: int = 40, shard: int = 10) -> list[str]:
        runner = f"{shlex.quote(sys.executable)} -B {shlex.quote(str(self.fake))}"
        return ["--out-dir", str(out), "--seeds", str(seeds), "--shard-size", str(shard), "--workers", "2",
                "--jobs", "1", "--runner-cmd", runner, "--runner-commit", self.head(self.dev),
                "--dev-repo", str(self.dev),
                "--base-repo", str(self.base), *extra]

    def drive(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = nb.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def invocations(self) -> list[dict]:
        if not self.log.is_file():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    # --- планирование

    def test_plan_shards_covers_range_without_gaps(self) -> None:
        shards = nb.plan_shards(100, 23, 10)
        self.assertEqual([(s["first"], s["last"]) for s in shards], [(100, 109), (110, 119), (120, 122)])
        self.assertEqual(sum(s["count"] for s in shards), 23)
        full = nb.plan_shards(0, 5000, 250)
        self.assertEqual(len(full), 20)
        self.assertEqual(full[-1]["last"], 4999)

    def test_plan_shards_rejects_bad_params(self) -> None:
        with self.assertRaises(nb.DriverError):
            nb.plan_shards(0, 0, 10)
        with self.assertRaises(nb.DriverError):
            nb.plan_shards(0, 10, 0)

    # --- dry-run

    def test_dry_run_prints_plan_and_runs_nothing(self) -> None:
        out_dir = self.root / "dry"
        args = ["--out-dir", str(out_dir), "--dry-run", "--workers", "4", "--jobs", "2",
                "--runner-cmd", "/nonexistent/runner"]
        code, out, _ = self.drive(*args)
        self.assertEqual(code, 0)
        self.assertIn("шардов: 20", out)
        self.assertIn("0..249", out)
        self.assertIn("4999", out)
        self.assertIn("ожидаемая длительность", out)
        self.assertFalse(out_dir.exists(), "dry-run не должен создавать каталог прогона")
        self.assertEqual(self.invocations(), [])

    # --- полный прогон и отчёт

    def test_full_run_builds_report_header_with_both_shas_and_clean_trees(self) -> None:
        out_dir = self.root / "run"
        code, out, err = self.drive(*self.argv(out_dir))
        self.assertEqual(code, 0, out + err)
        report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
        repro = report["reproducibility"]
        self.assertRegex(repro["repoBase"]["commitSha"], r"^[0-9a-f]{40}$")
        self.assertRegex(repro["repoDevelopment"]["commitSha"], r"^[0-9a-f]{40}$")
        self.assertFalse(repro["repoBase"]["treeDirty"])
        self.assertFalse(repro["repoDevelopment"]["treeDirty"])
        self.assertEqual(report["results"]["total"], 40)
        self.assertEqual(report["seeds"]["range"], {"start": 0, "end": 39})
        self.assertEqual(report["corpus"]["corpusSha256"],
                         nb.sha256_bytes(b"".join((out_dir / "shards" / f"shard-{i:04d}.jsonl").read_bytes()
                                                  for i in range(4))))
        for name in ("manifest.json", "corpus.jsonl", "analysis.json", "summary.csv", "runner.log", "failed-seeds.csv"):
            self.assertTrue((out_dir / name).is_file(), name)
        # 40 сидов — пробный прогон: verify обязан отклонить только несоответствие числу 5 000.
        errors = verify_m4_seed_report.verify_report(report)
        self.assertTrue(errors)
        for error in errors:
            self.assertRegex(error, r"seeds\.|distribution\.", error)
        self.assertEqual(report["verdict"]["status"], "FAIL")

    def test_report_contains_no_absolute_or_personal_paths(self) -> None:
        out_dir = self.root / "run"
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        for name in ("report.json", "night-config.json"):
            text = (out_dir / name).read_text(encoding="utf-8")
            self.assertNotIn(str(self.root), text)
            self.assertNotIn(os.path.realpath(self.root), text)
            self.assertNotIn(str(Path.home()), text)

    def test_full_5000_seed_report_passes_verify_script(self) -> None:
        out_dir = self.root / "run5000"
        code, out, err = self.drive(*self.argv(out_dir, "--recount-by", "test: независимый пересчёт",
                                               seeds=5000, shard=500))
        self.assertEqual(code, 0, out + err)
        self.assertIn("Шапка отчёта валидна", out)
        self.assertEqual(len(self.invocations()), 10)
        proc = subprocess.run([sys.executable, "-B", str(TOOLS / "verify_m4_seed_report.py"),
                               str(out_dir / "report.json")], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["verdict"]["status"], "PASS")

    # --- возобновление

    def test_resume_skips_done_shards_and_gives_same_hash(self) -> None:
        continuous = self.root / "continuous"
        self.assertEqual(self.drive(*self.argv(continuous))[0], 0)
        reference = json.loads((continuous / "report.json").read_text(encoding="utf-8"))["corpus"]["corpusSha256"]
        self.log.unlink()

        interrupted = self.root / "interrupted"
        code, _, _ = self.drive(*self.argv(interrupted, "--stop-after-shards", "2"))
        self.assertEqual(code, nb.EXIT_INTERRUPT)
        first_pass = self.invocations()
        self.assertEqual(len(first_pass), 2)
        self.assertFalse((interrupted / "report.json").exists())

        code, out, err = self.drive(*self.argv(interrupted))
        self.assertEqual(code, 0, out + err)
        second_pass = self.invocations()[len(first_pass):]
        self.assertEqual(len(second_pass), 2, "готовые шарды не должны запускаться повторно")
        ran = {(r["first"], r["last"]) for r in first_pass} & {(r["first"], r["last"]) for r in second_pass}
        self.assertEqual(ran, set())
        resumed = json.loads((interrupted / "report.json").read_text(encoding="utf-8"))["corpus"]["corpusSha256"]
        self.assertEqual(resumed, reference)
        self.assertEqual((interrupted / "corpus.jsonl").read_bytes(), (continuous / "corpus.jsonl").read_bytes())

    def test_second_run_on_finished_dir_runs_nothing(self) -> None:
        out_dir = self.root / "run"
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        count = len(self.invocations())
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        self.assertEqual(len(self.invocations()), count)

    def test_corrupted_done_shard_is_rerun(self) -> None:
        out_dir = self.root / "run"
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        reference = (out_dir / "corpus.jsonl").read_bytes()
        count = len(self.invocations())
        (out_dir / "shards" / "shard-0001.jsonl").write_text("{}\n", encoding="utf-8")
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        reruns = self.invocations()[count:]
        self.assertEqual([(r["first"], r["last"]) for r in reruns], [(10, 19)])
        self.assertEqual((out_dir / "corpus.jsonl").read_bytes(), reference)

    def test_missing_or_corrupted_raw_report_is_rerun(self) -> None:
        out_dir = self.root / "run"
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        reference = (out_dir / "corpus.jsonl").read_bytes()
        count = len(self.invocations())
        (out_dir / "shards" / "shard-0000.report.json").unlink()
        (out_dir / "shards" / "shard-0002.report.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        reruns = {(r["first"], r["last"]) for r in self.invocations()[count:]}
        self.assertEqual(reruns, {(0, 9), (20, 29)})
        self.assertTrue((out_dir / "shards" / "shard-0000.report.json").is_file())
        self.assertEqual((out_dir / "corpus.jsonl").read_bytes(), reference)

    def test_resume_on_other_sha_or_dirty_state_is_rejected(self) -> None:
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        out_dir = self.root / "run"
        # Прогон на грязном дереве, затем повтор на чистом дереве: шапка не должна стать «чистой».
        (self.dev / "scratch.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.drive(*self.argv(out_dir, "--allow-dirty"))[0], 0)
        count = len(self.invocations())
        (self.dev / "scratch.txt").unlink()
        code, _, err = self.drive(*self.argv(out_dir))
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("build-identity.json", err)
        self.assertEqual(len(self.invocations()), count)
        # Чистый прогон, затем новый коммит: другой SHA — тоже отказ, даже для полностью готового каталога.
        clean = self.root / "clean"
        self.assertEqual(self.drive(*self.argv(clean))[0], 0)
        subprocess.run(["git", "-C", str(self.base), "commit", "-q", "--allow-empty", "-m", "next"],
                       check=True, capture_output=True, env=env)
        count = len(self.invocations())
        code, _, err = self.drive(*self.argv(clean))
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("build-identity.json", err)
        self.assertEqual(len(self.invocations()), count)

    def test_verdict_is_not_pass_without_recount_or_with_dirty_tree(self) -> None:
        out_dir = self.root / "run"
        self.drive(*self.argv(out_dir, seeds=5000, shard=500))
        verdict = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))["verdict"]
        self.assertEqual(verdict["status"], "FAIL")
        self.assertIn("пересчёт", verdict["reason"])
        (self.dev / "scratch.txt").write_text("x", encoding="utf-8")
        dirty = self.root / "dirty"
        self.drive(*self.argv(dirty, "--allow-dirty", "--recount-by", "test", seeds=5000, shard=500))
        verdict = json.loads((dirty / "report.json").read_text(encoding="utf-8"))["verdict"]
        self.assertEqual(verdict["status"], "FAIL")
        self.assertIn("грязное дерево", verdict["reason"])

    def test_wall_time_counts_overlap_once(self) -> None:
        self.assertAlmostEqual(nb.merged_duration([(0, 10), (0, 10)]), 10)
        self.assertAlmostEqual(nb.merged_duration([(0, 10), (5, 12), (20, 25)]), 17)
        os.environ["NB_FAKE_SLEEP"] = "1.0"
        out_dir = self.root / "run"
        self.assertEqual(self.drive(*self.argv(out_dir, seeds=20, shard=10))[0], 0)
        wall = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))["performance"]["wallTimeSec"]
        shard_sum = sum(json.loads(p.read_text(encoding="utf-8"))["wallTimeSec"]
                        for p in (out_dir / "shards").glob("*.done.json"))
        self.assertLess(wall, shard_sum - 0.5, "параллельные шарды не должны суммироваться")
        self.assertGreaterEqual(wall, 1.0)

    def test_runner_log_has_no_absolute_paths(self) -> None:
        os.environ["NB_FAKE_PRINT_PATHS"] = "1"
        out_dir = self.root / "run"
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        text = (out_dir / "runner.log").read_text(encoding="utf-8")
        self.assertIn("jsonl:", text)
        for forbidden in (str(self.root), os.path.realpath(self.root), str(Path.home())):
            self.assertNotIn(forbidden, text)

    def test_changed_parameters_refuse_resume(self) -> None:
        out_dir = self.root / "run"
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        code, _, err = self.drive(*self.argv(out_dir, "--planner-seed", "7"))
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("другими параметрами", err)

    # --- каталог прогона внутри репозитория

    def run_in_repo_out_dir(self, repo: Path, out_arg: str, *extra: str, cwd: Path | None = None) -> tuple[int, str, str]:
        previous = Path.cwd()
        os.chdir(cwd or repo)
        try:
            return self.drive(*self.argv(Path(out_arg), *extra))
        finally:
            os.chdir(previous)

    def test_out_dir_inside_repo_does_not_make_tree_dirty(self) -> None:
        for repo in (self.dev, self.base):
            out_dir = repo / "night-out"
            code, out, err = self.drive(*self.argv(out_dir))
            self.assertEqual(code, 0, out + err)
            report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
            self.assertFalse(report["reproducibility"]["repoBase"]["treeDirty"])
            self.assertFalse(report["reproducibility"]["repoDevelopment"]["treeDirty"])
            self.assertTrue(self.git(repo, "status", "--porcelain"), "выходные файлы действительно лежат в репозитории")
            # Повторный запуск в том же каталоге внутри репозитория возобновляется (раньше падал на «грязном» дереве).
            count = len(self.invocations())
            self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
            self.assertEqual(len(self.invocations()), count)
            shutil.rmtree(out_dir)  # следующий репозиторий проверяем на чистом дереве

    def test_relative_out_dir_inside_repo_is_excluded(self) -> None:
        code, out, err = self.run_in_repo_out_dir(self.dev, "rel/out")
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.dev / "rel" / "out" / "report.json").is_file())
        shutil.rmtree(self.dev / "rel")
        # Относительный путь из подкаталога репозитория, указывающий внутрь него же через "..".
        (self.dev / "sub").mkdir()
        code, out, err = self.run_in_repo_out_dir(self.dev, "../rel2", cwd=self.dev / "sub")
        self.assertEqual(code, 0, out + err)

    def test_other_dirty_files_still_rejected_with_out_dir_inside_repo(self) -> None:
        (self.dev / "scratch.txt").write_text("x", encoding="utf-8")
        code, _, err = self.drive(*self.argv(self.dev / "night-out"))
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("грязное дерево", err)
        # Своё имя каталога не прячет посторонний файл с похожим префиксом.
        (self.dev / "scratch.txt").unlink()
        (self.dev / "night-out2").mkdir()
        (self.dev / "night-out2" / "x").write_text("x", encoding="utf-8")
        code, _, err = self.drive(*self.argv(self.dev / "night-out"))
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("грязное дерево", err)

    def test_dirty_flag_reported_with_allow_dirty_and_out_dir_inside_repo(self) -> None:
        (self.dev / "scratch.txt").write_text("x", encoding="utf-8")
        out_dir = self.dev / "night-out"
        self.assertEqual(self.drive(*self.argv(out_dir, "--allow-dirty"))[0], 0)
        report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
        self.assertTrue(report["reproducibility"]["repoDevelopment"]["treeDirty"])
        self.assertFalse(report["reproducibility"]["repoBase"]["treeDirty"])

    def test_unsafe_out_dirs_are_rejected(self) -> None:
        for bad in (self.dev, self.root):  # корень репозитория и каталог, содержащий репозиторий
            code, _, err = self.drive(*self.argv(bad))
            self.assertEqual(code, nb.EXIT_ENV, str(bad))
            self.assertIn("--out-dir", err)
        (self.dev / "tracked").mkdir()
        (self.dev / "tracked" / "f.txt").write_text("x", encoding="utf-8")
        self.git(self.dev, "add", "tracked/f.txt")
        self.git(self.dev, "commit", "-q", "-m", "tracked")
        code, _, err = self.drive(*self.argv(self.dev / "tracked"))
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("отслеживаемые файлы", err)
        self.assertEqual(self.invocations(), [])

    # --- происхождение раннера

    def test_runner_cmd_requires_matching_runner_commit(self) -> None:
        argv = self.argv(self.root / "run")
        index = argv.index("--runner-commit")
        without = argv[:index] + argv[index + 2:]
        code, _, err = self.drive(*without)
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("--runner-commit", err)
        stale = argv[:index + 1] + ["0" * 40] + argv[index + 2:]
        code, _, err = self.drive(*stale)
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("--runner-commit", err)
        self.assertEqual(self.invocations(), [])

    def test_runner_binary_change_between_runs_rejects_resume(self) -> None:
        out_dir = self.root / "run"
        self.assertEqual(self.drive(*self.argv(out_dir, "--stop-after-shards", "1"))[0], nb.EXIT_INTERRUPT)
        count = len(self.invocations())
        self.fake.write_text(FAKE_RUNNER + "\n# другая сборка\n", encoding="utf-8")
        code, _, err = self.drive(*self.argv(out_dir))
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("build-identity.json", err)
        self.assertEqual(len(self.invocations()), count)

    def make_dll_repo(self) -> Path:
        (self.dev / ".gitignore").write_text("/sim/.artifacts/\n", encoding="utf-8")
        (self.dev / "sim" / "Sim.Runner").mkdir(parents=True)
        (self.dev / "sim" / "Sim.Runner" / "Program.cs").write_text("// v1\n", encoding="utf-8")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "sim")
        dll = self.dev / nb.RUNNER_DLL_REL
        dll.parent.mkdir(parents=True)
        dll.write_bytes(b"runner-v1")
        dll.with_name("Sim.Core.dll").write_bytes(b"core-v1")
        return dll

    def dll_args(self, *extra: str) -> "argparse.Namespace":
        return nb.parse_args(["--out-dir", str(self.root / "o"), "--dev-repo", str(self.dev), "--no-build", *extra])

    @contextlib.contextmanager
    def patch_dotnet(self, dll: Path, build_rc: int = 0):
        real_run = subprocess.run
        dll_resolved = dll.resolve()

        def fake_run(cmd, *args, **kwargs):
            if isinstance(cmd, (list, tuple)) and len(cmd) >= 2 and cmd[1] == "build":
                if build_rc == 0:
                    src = (self.dev / "sim" / "Sim.Runner" / "Program.cs").read_bytes()
                    dll.parent.mkdir(parents=True, exist_ok=True)
                    dll.write_bytes(b"built:" + src)
                    dll.with_name("Sim.Core.dll").write_bytes(b"core-v1")
                return subprocess.CompletedProcess(cmd, build_rc, "", "build failed" if build_rc else "")
            if isinstance(cmd, (list, tuple)) and len(cmd) >= 2 and Path(cmd[1]).resolve() == dll_resolved:
                cmd = [sys.executable, "-B", str(self.fake), *cmd[2:]]
            return real_run(cmd, *args, **kwargs)

        with mock.patch.object(nb.subprocess, "run", side_effect=fake_run):
            yield

    def dll_drive_args(self, out: Path, *extra: str) -> list[str]:
        return ["--out-dir", str(out), "--seeds", "20", "--shard-size", "10", "--workers", "2", "--jobs", "1",
                "--dev-repo", str(self.dev), "--base-repo", str(self.base), *extra]

    def test_no_build_requires_stamp_matching_head_and_files(self) -> None:
        dll = self.make_dll_repo()
        args = self.dll_args()
        with self.assertRaisesRegex(nb.DriverError, "штамп"):  # бинарник неизвестного происхождения
            nb.runner_command(args, self.dev)
        stamp = nb.write_runner_stamp(dll, self.dev)
        self.assertFalse(stamp["treeDirty"])
        cmd, info = nb.runner_command(args, self.dev)
        self.assertEqual(cmd[-1], str(dll))
        self.assertEqual(info["simTree"], self.git(self.dev, "rev-parse", "HEAD:sim"))
        self.assertEqual(set(info["files"]), {"Sim.Runner.dll", "Sim.Core.dll"})
        # Штамп без явного treeDirty=false отклоняется.
        stamp_path = dll.with_name(nb.RUNNER_STAMP_NAME)
        legacy = json.loads(stamp_path.read_text(encoding="utf-8"))
        legacy.pop("treeDirty")
        nb.write_json(stamp_path, legacy)
        with self.assertRaisesRegex(nb.DriverError, "грязном дереве"):
            nb.runner_command(args, self.dev)
        nb.write_runner_stamp(dll, self.dev)
        # DLL подменён после сборки.
        dll.write_bytes(b"tampered")
        with self.assertRaisesRegex(nb.DriverError, "изменены после сборки"):
            nb.runner_command(args, self.dev)
        dll.write_bytes(b"runner-v1")
        nb.runner_command(args, self.dev)
        # Исходники sim/ ушли вперёд, а бинарник старый: устаревший раннер не принимается.
        (self.dev / "sim" / "Sim.Runner" / "Program.cs").write_text("// v2\n", encoding="utf-8")
        self.git(self.dev, "commit", "-q", "-am", "sim v2")
        with self.assertRaisesRegex(nb.DriverError, "устарел"):
            nb.runner_command(args, self.dev)
        # Коммит вне sim/ раннер не устаревает.
        nb.write_runner_stamp(dll, self.dev)
        (self.dev / "README.md").write_text("r\n", encoding="utf-8")
        self.git(self.dev, "add", "README.md")
        self.git(self.dev, "commit", "-q", "-m", "docs")
        nb.runner_command(args, self.dev)

    def test_dirty_build_then_revert_to_head_rejects_clean_no_build(self) -> None:
        dll = self.make_dll_repo()
        stamp_path = dll.with_name(nb.RUNNER_STAMP_NAME)
        sim_src = self.dev / "sim" / "Sim.Runner" / "Program.cs"
        with self.patch_dotnet(dll):
            # 1. Предшествующая чистая сборка оставляет валидный чистый штамп.
            self.assertEqual(self.drive(*self.dll_drive_args(self.root / "preclean"))[0], 0)
            self.assertFalse(json.loads(stamp_path.read_text(encoding="utf-8"))["treeDirty"])

            # 2. Незакоммиченная правка sim/ + сборка с --allow-dirty обязаны перезаписать старый чистый штамп.
            sim_src.write_text("// dirty uncommitted\n", encoding="utf-8")
            code, out, err = self.drive(*self.dll_drive_args(self.root / "dirty", "--allow-dirty"))
            self.assertEqual(code, 0, out + err)
            dirty_stamp = json.loads(stamp_path.read_text(encoding="utf-8"))
            self.assertTrue(dirty_stamp["treeDirty"])
            dirty_report = json.loads((self.root / "dirty" / "report.json").read_text(encoding="utf-8"))
            self.assertTrue(dirty_report["reproducibility"]["repoDevelopment"]["treeDirty"])

            # 3. Откат исходников до HEAD при сохранённых грязных DLL -> --no-build в новом --out-dir обязан падать.
            self.git(self.dev, "checkout", "--", "sim/Sim.Runner/Program.cs")
            self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")
            before = len(self.invocations())
            for extra in ((), ("--allow-dirty",)):
                out_dir = self.root / f"nobuild-{len(extra)}"
                code, _, err = self.drive(*self.dll_drive_args(out_dir, "--no-build", *extra))
                self.assertEqual(code, nb.EXIT_ENV)
                self.assertIn("грязном дереве", err)
                self.assertEqual(len(self.invocations()), before)

            # 4. Полноценная пересборка на чистом дереве восстанавливает валидный чистый штамп для --no-build.
            self.assertEqual(self.drive(*self.dll_drive_args(self.root / "rebuilt"))[0], 0)
            self.assertFalse(json.loads(stamp_path.read_text(encoding="utf-8"))["treeDirty"])
            self.assertEqual(self.drive(*self.dll_drive_args(self.root / "clean_nobuild", "--no-build"))[0], 0)

    def test_no_build_stamp_edge_cases(self) -> None:
        dll = self.make_dll_repo()
        stamp_path = dll.with_name(nb.RUNNER_STAMP_NAME)
        with self.patch_dotnet(dll):
            # --allow-dirty на фактически чистом дереве не портит штамп.
            self.assertEqual(self.drive(*self.dll_drive_args(self.root / "clean_flag", "--allow-dirty"))[0], 0)
            self.assertFalse(json.loads(stamp_path.read_text(encoding="utf-8"))["treeDirty"])
            self.assertEqual(self.drive(*self.dll_drive_args(self.root / "nb_after_flag", "--no-build"))[0], 0)

            # --out-dir внутри dev_repo исключается из проверки чистоты штампа.
            in_repo_out = self.dev / "night-out"
            self.assertEqual(self.drive(*self.dll_drive_args(in_repo_out))[0], 0)
            self.assertFalse(json.loads(stamp_path.read_text(encoding="utf-8"))["treeDirty"])
            shutil.rmtree(in_repo_out)

        # Упавший dotnet build не оставляет старый чистый штамп рядом с возможно затронутыми DLL.
        with self.patch_dotnet(dll, build_rc=1):
            code, _, err = self.drive(*self.dll_drive_args(self.root / "fail_build"))
            self.assertEqual(code, nb.EXIT_ENV)
            self.assertIn("dotnet build", err)
            self.assertFalse(stamp_path.exists())

    def test_no_build_without_dll_is_rejected_before_any_shard(self) -> None:
        argv = ["--out-dir", str(self.root / "run"), "--seeds", "20", "--shard-size", "10", "--no-build",
                "--dev-repo", str(self.dev), "--base-repo", str(self.base)]
        code, _, err = self.drive(*argv)
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("не найден", err)

    def test_runner_cmd_provenance_is_recorded_in_build_identity(self) -> None:
        out_dir = self.root / "run"
        self.assertEqual(self.drive(*self.argv(out_dir))[0], 0)
        runner = json.loads((out_dir / "build-identity.json").read_text(encoding="utf-8"))["runner"]
        self.assertEqual(runner["mode"], "runner-cmd")
        self.assertEqual(runner["runnerCommit"], self.head(self.dev))
        self.assertEqual(runner["files"]["fake_runner.py"], nb.sha256_file(self.fake))
        self.assertNotIn(str(self.root), json.dumps(runner))

    # --- разбор --runner-cmd

    def test_split_command_handles_windows_and_posix(self) -> None:
        self.assertEqual(nb.split_command(r'C:\sim\Runner.exe --x "a b"', posix=False), [r"C:\sim\Runner.exe", "--x", "a b"])
        self.assertEqual(nb.split_command(r'"C:\Program Files\dotnet\dotnet.exe" r.dll', posix=False),
                         [r"C:\Program Files\dotnet\dotnet.exe", "r.dll"])
        self.assertEqual(nb.split_command("python -B 'my runner.py'", posix=True), ["python", "-B", "my runner.py"])
        self.assertEqual(nb.split_command("a b"), ["a", "b"])

    # --- ошибки

    def test_failed_shard_returns_2_keeps_other_shards_and_is_not_marked_done(self) -> None:
        os.environ["NB_FAKE_FAIL_FIRST"] = "20"
        out_dir = self.root / "run"
        code, _, err = self.drive(*self.argv(out_dir, "--workers", "1"))
        self.assertEqual(code, nb.EXIT_SHARD)
        self.assertIn("shard-0002", err)
        self.assertFalse((out_dir / "shards" / "shard-0002.done.json").exists())
        self.assertTrue((out_dir / "shards" / "shard-0000.done.json").exists())
        self.assertFalse((out_dir / "report.json").exists())
        # После починки раннера прогон возобновляется и не трогает готовое.
        os.environ.pop("NB_FAKE_FAIL_FIRST")
        before = len(self.invocations())
        self.assertEqual(self.drive(*self.argv(out_dir, "--workers", "1"))[0], 0)
        rerun = [r["first"] for r in self.invocations()[before:]]
        self.assertIn(20, rerun)
        self.assertNotIn(0, rerun)
        self.assertNotIn(10, rerun)  # шард 30 мог стартовать до остановки очереди, поэтому его не фиксируем

    def test_technical_failure_shard_is_kept_and_reported(self) -> None:
        os.environ["NB_FAKE_TECH_FAIL_SEED"] = "13"
        out_dir = self.root / "run"
        code, _, _ = self.drive(*self.argv(out_dir))
        self.assertEqual(code, nb.EXIT_TECH_FAIL)
        report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["results"]["failed"], 1)
        self.assertEqual(report["verdict"]["status"], "FAIL")
        self.assertIn("13", (out_dir / "failed-seeds.csv").read_text(encoding="utf-8"))
        count = len(self.invocations())
        self.drive(*self.argv(out_dir))
        self.assertEqual(len(self.invocations()), count, "сид-отказ не переигрывается")

    def test_dirty_tree_is_rejected_unless_allowed(self) -> None:
        (self.dev / "scratch.txt").write_text("x", encoding="utf-8")
        out_dir = self.root / "run"
        code, _, err = self.drive(*self.argv(out_dir))
        self.assertEqual(code, nb.EXIT_ENV)
        self.assertIn("грязное дерево", err)
        self.assertEqual(self.invocations(), [])
        code, _, _ = self.drive(*self.argv(out_dir, "--allow-dirty"))
        self.assertEqual(code, 0)
        report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
        self.assertTrue(report["reproducibility"]["repoDevelopment"]["treeDirty"])

    # --- пути macOS

    def test_symlinked_out_dir_is_resolved_for_runner(self) -> None:
        real = self.root / "real"
        real.mkdir()
        link = self.root / "link"
        try:
            link.symlink_to(real, target_is_directory=True)
        except OSError:
            self.skipTest("симлинки недоступны")
        code, out, err = self.drive(*self.argv(link / "run"))
        self.assertEqual(code, 0, out + err)
        expected = (real / "run" / "manifest.json").resolve()
        for call in self.invocations():
            self.assertEqual(Path(call["manifest"]), expected)
            self.assertEqual(os.path.realpath(call["manifest"]), call["manifest"])

    def test_tempdir_through_var_symlink_gives_same_paths(self) -> None:
        # На macOS tempfile отдаёт /var/folders/..., а realpath — /private/var/...; драйвер работает с realpath.
        self.assertEqual(nb._resolve(self.root), Path(os.path.realpath(self.root)))
        self.assertEqual(nb.rel_to(Path(self.root) / "a" / "b", self.root), "a/b")
        self.assertEqual(nb.rel_to(Path("/definitely/elsewhere/file.txt"), self.root), "file.txt")

    def test_estimate_and_format(self) -> None:
        self.assertAlmostEqual(nb.estimate_wall_seconds(5000, 4, 2, 0.4), 250.0)
        self.assertEqual(nb.format_duration(3725), "1 ч 02 мин 05 с")
        self.assertEqual(nb.format_duration(61), "1 мин 01 с")


if __name__ == "__main__":
    unittest.main()
