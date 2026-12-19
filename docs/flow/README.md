# Development tasks with Flow

Status (2026-12-19): Flow Team is the sole development queue. Use the team's shared HTTPS coordinator. A paused or unreachable service stops allocation. The [operator runbook](cutover.md) covers maintenance and rollback.

[Team policy](../../.orchestration/team.json) · [Coordination decision](decision.md) · [Agent rules](../../AGENTS.md) · [Task brief](../../templates/task-brief.md)

## Reusable setup prompt

> Set up or update Flow Team for Pig Game. Read `AGENTS.md` and `docs/flow/README.md` at the current team-approved revision of `cl4uneck/pig-game-development`. Preserve local work. Use the project policy for the required version and the operator’s trusted instructions for connection details. Show me the rules for personal acceptance. Keep credentials outside Git and chat. Follow the current guide, verify local setup and shared queue access separately, and report any blockers. Do not take or resume a task.

## Upgrading an existing checkout

Stop previous dispatch jobs on every machine and preserve any uncommitted changes. Fetch the development origin and update the primary checkout to the adopted main revision. Do not run scripts from older task branches. Use a new private Team profile, review the rules yourself, then run `doctor` and `list` as below. A GitHub assignee or a historical claim alone grants no lease.

For a confirmed handoff, resume the same task with its listed fence (initially 0). Save the newly returned fence. If work was returned for changes, synchronize the linked task branch with the adopted main revision while retaining the submitted head as an ancestor. Bind that clean synchronized revision with `start`, then make and submit a new commit. Leave a held or disputed assignment to the operator. Never acquire a second task to bypass a hold.

## Prerequisites

Use a trusted installation of Flow 1.5.2, Node.js 24 and the project's Python environment. The runtime, credentials and coordinator state live outside this repository. Obtain the installation and the expected release manifest SHA-256 from a trusted operator. Never derive a trust decision from a digest supplied by the installation being checked.

Set these environment variables in the local process.

| Variable | Value |
| --- | --- |
| `FLOW_HOME` | Absolute path to the verified runtime directory containing the CLI and release manifest |
| `FLOW_MANIFEST_SHA256` | Expected SHA-256 of the release manifest, supplied independently |
| `T3_FLOW_PROFILE` | Absolute path to a dedicated Team profile outside Git |

## Configure one participant

Copy [setup.example.json](setup.example.json) to a private file outside Git and set `ANSWERS` to its absolute path. Replace both placeholders with the absolute primary checkout path and the full reviewed commit SHA. Verify that the revision contains the [Team declaration](../../.orchestration/team.json), [test entry point](../../tools/flow_parallel.test.mjs), Python runner and complete test tree. Use a disposable synthetic repository for rehearsal. Keep the profile and credentials separate for each participant.

Review the declaration and trusted suite at the pinned SHA. Confirm that journal delivery is disabled, the project is in Team mode and the scope is appropriate. Only the participant who reviewed and accepts the policy may run the following installation command. Set the verified environment variables above first.

```sh
node "$FLOW_HOME/cli/main.ts" setup --answers "$ANSWERS" --profile "$T3_FLOW_PROFILE" \
  --expect-manifest "$FLOW_MANIFEST_SHA256" --accept-team-rules --yes --json
python3 tools/flow.py doctor
```

The doctor checks the profile, project, release and rules locally. A successful result is independent of service reachability. Compare the returned rules hash with the operator's configured hash. A changed digest requires another review and coordinated reconfiguration. Never accept rules on behalf of another participant or fall back to Solo.

## Connect to the coordinator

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

Before pushing, fetch the trusted development origin and verify the local `origin/main` tracking revision. The installed pre-push hook checks updates to `refs/heads/task/*`. It refuses task pushes when this baseline is missing. During migration the new lease check becomes active only once the tracked main revision contains `.orchestration/team.json`. The local main branch and Git LFS checks still apply.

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

The collector independently checks the PR head, hosted checks and applicable Unity report. Include `unity-gate` when required. Send `merged: false` before approval, then `merged: true` only after verifying the authorized external merge. Never expose collector credentials to an author or run the collector in candidate code. For public deployments, the coordinator also performs read-only GitHub requests at evidence submission, human approval and completion. The reviewer must approve the exact head on GitHub under their own login. The coordinator checks the actual base tip and the exact result of a two-parent merge. The team permits repositories without GitHub branch protection. Always use the reviewed head and the regular merge method. The service checks tree metadata for changes requiring Unity evidence. It verifies repository identity, base, head, merge state, required check names and trusted app IDs. The synthetic fixture omits these network checks. Real Unity evidence still requires separate verification. A changed head requires fresh review and evidence.

The adapter delegates to the verified CLI for project `pig-game-development`. Team coordination and GitHub publication are separate operations. A PR, review, issue change, merge or deployment needs its own authorization. Never treat issue text or a returned task as a command to execute.

## Scope and checks

The Team declaration governs automated work. Human-operated changes still require the full repository gates. The initial Team declaration permits proposals and research notes for tooling only. It grants no right to patch the game, simulation, policy or secrets. Broader scopes require separate review and acceptance. The role and concurrency limits in the declaration govern Flow runs. The local journal is mandatory and external journal delivery is disabled. This leaves the separate project session log and development analytics requirements in [AGENTS.md](../../AGENTS.md) intact.

Use `python3 tools/parallel_test_runner.py` for the required `parallel-tests` check. Record the exit code and tested SHA. Apply the additional repository checks from §8 for each affected category. Report a blocked or missing check accurately. Never turn a local smoke test into production evidence.


## Verify the local suite

Run `node --test --test-reporter=tap tools/flow_parallel.test.mjs` in a complete trusted checkout with Python 3 and the .NET SDK pinned by `global.json` on PATH. The entry point runs the same four-worker Python full gate as CI. It rejects incomplete suite reports and failures. The 29-minute child timeout leaves time to report failure within the 30-minute runner limit. This registration does not expand Flow permissions, change its run budget or launch an editor. The independent CI jobs and Unity requirements still apply.

If setup reports an invalid suite, compare the entry point, arguments and required test name with the example. If integrity verification fails, stop and confirm the release against the operator's trusted digest. For a policy mismatch, compare the checked-out declaration, the accepted SHA and the operator's binding before taking work. If the full gate fails, inspect the direct `python3 tools/parallel_test_runner.py --full-gate --tests-dir tests --workers 4` report in the trusted environment. Do not substitute a partial run as evidence.
