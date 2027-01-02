"""Static security and hardening checks for GitHub Actions workflows."""

from pathlib import Path
import re
import unittest

import yaml


ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = ROOT / ".github" / "workflows"

PINNED_USES_RE = re.compile(r"^[^/\s]+/[^/\s@]+(?:/[^@\s]+)*@[0-9a-f]{40}$")
UNTRUSTED_RUN_EXPR_RE = re.compile(
    r"\$\{\{\s*(?:"
    r"github\.base_ref"
    r"|github\.head_ref"
    r"|github\.ref_name"
    r"|github\.actor"
    r"|github\.event\."
    r")"
)


def _load_workflows() -> list[tuple[Path, dict]]:
    paths = sorted(
        list(WORKFLOWS_DIR.glob("*.yml")) + list(WORKFLOWS_DIR.glob("*.yaml"))
    )
    workflows: list[tuple[Path, dict]] = []
    for path in paths:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            workflows.append((path, data))
    return workflows


def _iter_steps(workflow: dict):
    jobs = workflow.get("jobs") or {}
    for job_name, job in jobs.items():
        if not isinstance(job, dict):
            continue
        for index, step in enumerate(job.get("steps") or []):
            if isinstance(step, dict):
                yield job_name, index, step


class WorkflowsSecurityTests(unittest.TestCase):
    def test_workflows_present(self) -> None:
        names = {path.name for path, _ in _load_workflows()}
        self.assertTrue(
            {"checks.yml", "main-checks.yml", "session-publication.yml"}.issubset(
                names
            ),
            f"Missing expected workflows in {sorted(names)}",
        )

    def test_external_actions_pinned_to_full_sha(self) -> None:
        unpinned: list[str] = []
        for path, workflow in _load_workflows():
            for job_name, index, step in _iter_steps(workflow):
                uses = step.get("uses")
                if not isinstance(uses, str):
                    continue
                if uses.startswith("./") or uses.startswith("docker://"):
                    continue
                if not PINNED_USES_RE.match(uses):
                    unpinned.append(f"{path.name}:{job_name}[{index}] -> {uses}")
        self.assertEqual(unpinned, [], f"Unpinned actions found: {unpinned}")

    def test_checkout_disables_persist_credentials(self) -> None:
        missing: list[str] = []
        for path, workflow in _load_workflows():
            for job_name, index, step in _iter_steps(workflow):
                uses = step.get("uses")
                if not isinstance(uses, str) or not uses.startswith(
                    "actions/checkout@"
                ):
                    continue
                step_with = step.get("with") or {}
                if step_with.get("persist-credentials") is not False:
                    missing.append(f"{path.name}:{job_name}[{index}]")
        self.assertEqual(
            missing,
            [],
            f"actions/checkout steps missing persist-credentials: false: {missing}",
        )

    def test_no_untrusted_expression_interpolation_in_run(self) -> None:
        unsafe: list[str] = []
        for path, workflow in _load_workflows():
            for job_name, index, step in _iter_steps(workflow):
                run_cmd = step.get("run")
                if not isinstance(run_cmd, str):
                    continue
                match = UNTRUSTED_RUN_EXPR_RE.search(run_cmd)
                if match:
                    unsafe.append(
                        f"{path.name}:{job_name}[{index}] -> {match.group(0)}"
                    )
        self.assertEqual(
            unsafe,
            [],
            f"Unsafe expression interpolation in run steps: {unsafe}",
        )

    def test_session_publication_evaluate_guards_empty_output(self) -> None:
        wf_path = WORKFLOWS_DIR / "session-publication.yml"
        workflow = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        evaluate = workflow["jobs"]["evaluate"]
        cond = str(evaluate.get("if") or "")
        self.assertIn(
            "needs.discover.outputs.prs != ''",
            cond,
            f"evaluate.if must guard against empty string before fromJSON: {cond!r}",
        )
        self.assertIn(
            "needs.discover.outputs.prs != '[]'",
            cond,
            f"evaluate.if must guard against empty JSON array: {cond!r}",
        )


if __name__ == "__main__":
    unittest.main()
