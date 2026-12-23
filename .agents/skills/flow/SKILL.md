---
name: flow
description: Start, continue, checkpoint or review a development task with Flow Team. Use this skill for task selection, assignment and handoff.
---

# Development workflow

Check [AGENTS.md](../../../AGENTS.md), [Team setup](../../../docs/flow/README.md) and the current [cutover status](../../../docs/flow/cutover.md) before requesting work. Use synthetic records only until the operator authorizes production. Never copy an issue, private source, secret or full journal into a test profile.

## Session startup

1. An operations worker checks `python3 tools/whoami.py --vendor <vendor>`, `python3 tools/contributor.py check <handle>` and `tools/install-agent-guards --check`. Resolve any missing guard before editing. Check inventory under §1 and project analytics under §7.
2. Start one project session log using §7. Share the same session ID and local log path with workers. Before assigning work use `python3 tools/t3_limits.py --provider <provider> --session-threshold 10 --weekly-threshold 5 --weekly-finish-only-threshold 10 --json` and respect §9. Check Unity capacity using `python3 tools/unity_slots.py --help` when applicable.
3. Verify the release, accepted Team policy, coordinator and dedicated profile. For setup or a policy update, preview [the two decisions](../../../docs/flow/README.md#two-separate-decisions) and stop for the participant’s approval at each step. Never install a login service without permission. Run `python3 tools/flow.py doctor` and `python3 tools/flow.py list`. Stop if the project, participant, accepted revision or coordination service is unavailable. Never infer authority from issue labels or use a fallback scheduler.

For initial setup use `python3 tools/flow_setup.py --config "$SETTINGS"`. For an existing profile run `python3 tools/flow_setup.py --upgrade`. The installer verifies the archive, manifest and runtime against `.orchestration/flow-release.json`, using the authenticated HTTPS coordinator route `/v1/release` when needed. Use `--archive "<ABSOLUTE_ARCHIVE_PATH>"` for an offline package. Unchanged rulesHash, suites and valid unchanged telemetry consent permit a runtime-only upgrade. Stop at `consent_required`, including changes to flowVersion alone. Only the participant may run `python3 tools/flow_setup.py --upgrade --interactive` to review rules and telemetry separately and decide about login delivery. Never pipe answers or accept digests for the participant.

## Assignment and work

- For an existing task use `python3 tools/flow.py resume --input <request.json>`. For new work use `python3 tools/flow.py next` once. It assigns work. Reconcile uncertain results through the coordinator before retrying.
- Use the assigned ID and fence in private operation-specific requests. Check the allowed scope and establish a dedicated worktree on a task branch. Run `python3 tools/worktree_guard.py check`, then `python3 tools/flow.py start --input <request.json> --worktree <path>`. Delegate independent work through [task briefs](../../../templates/task-brief.md).
- Renew with `python3 tools/flow.py renew --input <request.json>` before the assignment expires. Stop writing if the assignment changes. For pauses see [checkpoint-handoff](../checkpoint-handoff/SKILL.md).
- Run the applicable §8 checks. Open a separately authorized PR, then submit its number and clean, tested revision using `python3 tools/flow.py submit --input <request.json> --worktree <path>`. Provide a [PR body](../../../.github/pull_request_template.md) with the tested SHA and sanitized evidence. Do not mistake submission for publication.

## Review and completion

An independent participant reviews the submitted head under §8. The appropriate actors use `python3 tools/flow.py review --input <request.json>`, `python3 tools/flow.py evidence --input <request.json>` and `python3 tools/flow.py approve --input <request.json>`. An independent human must approve. The trusted collector records evidence before approval and again after verifying the external merge. A refusal, stale head, missing evidence or human gate blocks completion. Do not approve your own work.

Only a separately authorized manager may publish a merge after every §8 gate passes. The guarded commands are `gh pr merge <PR> --repo cl4uneck/pig-game-development --merge --delete-branch --match-head-commit <SHA>` for development and `gh pr merge <PR> --repo cl4uneck/pig-game-base --squash --delete-branch --match-head-commit <SHA>` for the knowledge base. Neither operation is part of local migration verification.

Confirm the actual outcome before `python3 tools/flow.py finish --input <request.json>`. Close the shared session log under §7 and retain any unsent records when external writes are prohibited.
