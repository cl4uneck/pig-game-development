# Development tasks with Flow

Status (2026-12-19): Proposed replacement for the development queue. No production cutover has been performed. Use synthetic tasks on an isolated coordinator until the [cutover checklist](cutover.md) has been approved.

[Team policy](../../.orchestration/team.json) · [Decision proposal](decision.md) · [Agent rules](../../AGENTS.md) · [Task brief](../../templates/task-brief.md)

## Prerequisites

Use a trusted installation of Flow 1.5.0, Node.js 24 and the project's Python environment. The runtime, credentials and coordinator state live outside this repository. Obtain the installation and the expected release manifest SHA-256 from a trusted operator. Never derive a trust decision from a digest supplied by the installation being checked.

Set these environment variables in the local process.

| Variable | Value |
| --- | --- |
| `FLOW_HOME` | Absolute path to the verified runtime directory containing the CLI and release manifest |
| `FLOW_MANIFEST_SHA256` | Expected SHA-256 of the release manifest, supplied independently |
| `T3_FLOW_PROFILE` | Absolute path to a dedicated Team profile outside Git |

Create the Team profile and run `python3 tools/flow.py doctor` using the operator's setup procedure. Review the Team declaration at the pinned repository revision. Each participant explicitly accepts the reviewed rules in their own installation. A different policy digest requires another review. Never accept rules on a participant's behalf or substitute a Solo profile.

Keep `coordinator.json` under the profile directory. Its entire content has the following shape, with a reserved example host and an absolute token file path.

```json
{"endpoint":"https://coordinator.example.invalid","tokenFile":"/private/flow/token"}
```

Keep both files outside Git, readable and writable only by the owner (0600), in a private directory. Use HTTPS. The endpoint must be an origin with no path, credentials, query or fragment. Plain HTTP is accepted only for a test at `127.0.0.1`. Do not put credentials in task JSON, arguments, examples, logs or issue comments. An unavailable service, invalid credential, failed integrity check or policy mismatch stops coordination. Preserve the failure and check the installation with the operator.

## Offline import smoke test

Set the two release variables above. Use a new private state directory outside every checkout. This explicit command accepts only the synthetic [fixture](../../tests/fixtures/flow/issue.json).

```sh
python3 tools/flow.py ingest --input tests/fixtures/flow/issue.json --state-dir "$FLOW_TEST_STATE"
```

Run it twice against the same directory. Resolve the returned `queuePath` relative to `$FLOW_TEST_STATE` and verify the single record `github:github.com:999001:10001` at revision 1. The second result must report unchanged content. This isolated ingest verifies identity and deduplication only. It cannot assign or execute tasks. Delete the disposable state after verification. Existing builds and public tests need no private installation.

## Start and resume

Run commands from the development checkout. The first command reads the coordinator. The second can assign work immediately. Run it only when ready to take responsibility for a task.

```sh
python3 tools/flow.py list
python3 tools/flow.py next
```

Record the task ID and the current assignment generation (`fence`) from the result. The coordinator issues this value to prevent an old worker from writing after ownership changes. Use the exact returned values in a private JSON request. For a synthetic task, an example request for a fenced operation is `{"id":"DEMO","fence":1}`. Do not include `op` in the file. Supply any additional fields required for the operation by the verified CLI.

```sh
python3 tools/flow.py resume --input "$REQUEST"
python3 tools/flow.py renew --input "$REQUEST"
python3 tools/flow.py start --input "$START_REQUEST" --worktree "$TASK_WORKTREE"
python3 tools/flow.py submit --input "$SUBMIT_REQUEST" --worktree "$TASK_WORKTREE"
```

Use a clean linked worktree on `task/<issue-number>-<slug>` at the verified base. The coordinator checks the branch and records its base on `start`. Open the separately authorized PR before submitting its number with the new head. Keep renewing independently during long checks. Check the current assignment before writing or resuming. Refresh the request from the current result after a handoff. If the assignment is no longer yours or a request times out, inspect `list` and reconcile before retrying. Never invent a fence, change the assignee locally or infer ownership from GitHub labels.

## Task branch pushes

Before pushing, fetch the trusted development origin and verify the local `origin/main` tracking revision. The installed pre-push hook checks updates to `refs/heads/task/*`. It refuses task pushes when this baseline is missing. During migration the new lease check becomes active only once the tracked main revision contains `.orchestration/team.json`. The existing protected branch and Git LFS checks still apply.

After `start`, set `FLOW_LEASE_FILE` to the absolute path of a private file outside all repositories. Save exactly the assigned ID and current numeric fence, for example `{"id":"DEMO","fence":1}`. Use a regular file with no links. Do not put a credential in it. Replace the receipt with the newly acknowledged generation after any reassignment.

Push the linked worktree's current branch to the same name on the development origin. The hook uses the verifier and client from the tracked main revision to call `renew`. It checks the returned holder against the authenticated actor, ID, fence, unexpired working or rework state, task number, branch, base ancestry and local HEAD. An unavailable coordinator, stale receipt, wrong branch, detached head or attempted deletion stops the update. Reconcile failures with `list` before trying again. Never take a new assignment just to retry a push.

A push-time check cannot maintain a lease during an extended build. Renew well before expiry throughout long tests or editor runs, and stop on lost ownership. The local hook sees only its installed code and last fetched baseline. It cannot enforce policy on other clients, prevent an intervening transfer during network delivery or replace hosted branch protection, required checks and independent review.

## Requests and responsibilities

Send exactly the fields for the requested operation. A fence and a PR number are integers. The `sha` is the full submitted commit ID.

| Operation | Request fields | Responsibility |
| --- | --- | --- |
| `doctor`, `list` | None | Check local policy and release, then inspect coordination state. |
| `next` | Optional `id` | Request an assignment. |
| `resume`, `renew`, `release` | `id`, `fence` | Verify, extend or relinquish the current assignment. |
| `checkpoint` | `id`, `fence`, `checkpoint` | Save a sanitized progress string using the [checkpoint template](../../templates/checkpoint.md). |
| `transfer` | `id`, `fence`, `to` | Hand over to an authorized participant. The former holder stops writing. |
| `start` | `id`, `fence` | Author binds the clean linked worktree with `--worktree`. |
| `submit` | `id`, `fence`, `sha`, `pr` | Author supplies `--worktree` with a new, clean head on the task branch. |
| `review` | `id`, `sha`, `verdict` | A different member records `approve` or `changes`. Changes require another start and a new commit. |
| `evidence` | `id`, `sha`, `pr`, `checks`, `merged` | A trusted collector attests successful names and the actual merge state. |
| `approve` | `id`, `sha` | An independent human confirms the reviewed head with passing evidence. |
| `finish` | `id`, `fence` | The author closes the assignment after the collector confirms the external merge. |

The collector independently checks the PR head, hosted checks and applicable Unity report. Include `unity-gate` when required. Send `merged: false` before approval, then `merged: true` only after verifying the authorized external merge. Never expose collector credentials to an author or run the collector in candidate code. Flow stores the attestation and cannot independently verify GitHub. A changed head requires fresh review and evidence.

The adapter delegates to the verified CLI for project `pig-game-development`. Team coordination and GitHub publication are separate operations. A PR, review, issue change, merge or deployment needs its own authorization. Never treat issue text or a returned task as a command to execute.

## Scope and checks

The initial Team declaration permits proposals and research notes for tooling only. It grants no right to patch the game, simulation, policy or secrets. Broader scopes require separate review and acceptance. The role and concurrency limits in the declaration govern Flow runs. The local journal is mandatory and external journal delivery is disabled. This leaves the separate project session log and development analytics requirements in [AGENTS.md](../../AGENTS.md) intact.

Use `python3 tools/parallel_test_runner.py` for the required `parallel-tests` check. Record the exit code and tested SHA. Apply the additional repository checks from §8 for each affected category. Report a blocked or missing check accurately. Never turn a local smoke test into production evidence.
