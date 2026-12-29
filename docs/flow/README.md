# Development tasks with Flow

Status (2026-12-19): Flow Team is the sole development queue. Use the team's shared HTTPS coordinator. A paused or unreachable service stops allocation. The [operator runbook](cutover.md) covers maintenance and rollback.

[Team policy](../../.orchestration/team.json) · [Coordination decision](decision.md) · [Agent rules](../../AGENTS.md) · [Task brief](../../templates/task-brief.md)

## Reusable setup prompt

> Set up or update Flow Team for Pig Game. Read `AGENTS.md` and `docs/flow/README.md` at the current team-approved revision of `cl4uneck/pig-game-development`. Preserve local work. Use the project policy for the required version and the operator’s trusted instructions for connection details. Show me changes to Team rules and telemetry separately. Wait for my decision on each and ask before installing a login worker. Keep credentials outside Git and chat. Follow the current guide, verify local setup, authenticated shared queue access and a delivery receipt separately, and report any blockers. Do not take or resume a task.

## Connect or update one computer

Use the trusted primary checkout at the reviewed commit. Save current work and the latest lease receipt first. Back up your private profile and finish open T3 runs before replacing its release. For an update, reuse your own dedicated Team profile, including its journal and installation ID. On a different computer create a fresh profile. Never copy profiles or credentials between participants. A GitHub assignee or a historical claim alone grants no lease.

### Upgrade an existing installation

Run this from the reviewed checkout with old environment overrides unset.

```sh
python3 tools/flow_setup.py --upgrade
```

The installer reads the active profile from the private activation record and the settings path from its sibling `setup-meta.json`. For an older installation it looks for a restricted `settings.json` beside the profile. If necessary, pass `--config "$SETTINGS"` once. Leave old archive fields alone. Upgrades use the [release pins](../../.orchestration/flow-release.json) at the reviewed commit. A verified installation or matching cached archive avoids downloading. Otherwise the installer requests `/v1/release` from the HTTPS coordinator using your coordinator credential. It refuses redirects and verifies the archive, manifest and runtime files. For offline package transfer, append `--archive "<ABSOLUTE_ARCHIVE_PATH>"`. Activation still needs an authenticated coordinator check.

With unchanged canonical Team rules, matching registered suites and valid unchanged telemetry consent, the installer checks the coordinator identity and availability before updating the runtime and refreshes an existing login service automatically. A new service requires a separate confirmation in `--interactive` mode. Non-interactive runtime updates skip new installations even with `--install-watch`. It keeps the old release. If a runtime-only watch refresh fails, the installer restores both the profile and the active release. Retry the upgrade after fixing the service error. On `DEFERRED_T3_OFFLINE`, start the profile's T3 server or personally verify there are no open runs before retrying with `--no-active-t3-runs`. During rules acceptance, `--upgrade --interactive` asks for this confirmation separately. If settings are missing, runtime-only updates require a saved participant identity and matching consent.

A nonzero `consent_required` preview leaves the active release unchanged. Even a change to `flowVersion` alone needs fresh Team approval. Check the changed sections and test commands. A person can complete the review in a terminal with `python3 tools/flow_setup.py --upgrade --interactive`. Review Team rules when changed, then the telemetry contract, recipient and changes. Answer each prompt explicitly. Login service installation or refresh is a separate choice. Agents must stop at the preview and must never supply consent or pipe answers.

For separate human decisions, use `python3 tools/flow_setup.py --upgrade --accept-rules "<RULES_DIGEST>"` and then `python3 tools/flow_setup.py --upgrade --accept-telemetry "<TELEMETRY_DIGEST>"` with the displayed digests. A telemetry-only change starts at the second review. Approval of rules updates the profile even if delivery is later declined. Finish the review before resuming work. A checkout change during pending telemetry review restarts rules review. A conflicting registered test command requires operator review. Replacement preserves local write, block and snapshot paths, actions, test suite selections and limits. On `REVIEW_LOCAL_RESTRICTIONS`, compare the previous and proposed effective review requirements. Setup cannot reproduce custom review settings and stops before approval. Deterministic profiles stay deterministic. On `REVIEW_MODEL_SETTINGS`, review execution modes, role assignments and the local model catalog before retrying.

If delivery status or the probe fails after enablement, keep the private settings and retry `--upgrade`. With the same agreement, setup resumes verification without enabling delivery again or moving the event boundary.

### Private settings

Use Git, Node.js 24+ and the project's Python 3 environment. Use the reviewed repository release pins for automatic download. Ask for your own coordinator and receiver credentials for this project. Store each token in a separate file. Never include tokens in arguments or JSON.

Create a private directory outside every checkout. Keep both token files and a UTF-8 JSON settings file there. On Linux and macOS use owner-only permissions (0700 for the directory, 0600 for files). On Windows use a short directory under your protected user profile, with access limited to your account, SYSTEM and Administrators. Use absolute paths with forward slashes or escaped backslashes. Use the two approved HTTPS origins with no path, query or credentials. The following example contains placeholders only.

```json
{
  "profile": "<ABSOLUTE_DEDICATED_PROFILE_PATH>",
  "actor": "<YOUR_COORDINATOR_LOGIN>",
  "coordinator": "https://coordinator.example.invalid",
  "coordinatorTokenFile": "<ABSOLUTE_COORDINATOR_TOKEN_FILE>",
  "receiver": "https://receiver.example.invalid",
  "receiverTokenFile": "<ABSOLUTE_RECEIVER_TOKEN_FILE>",
  "recipient": "<APPROVED_TEAM_NAME>"
}
```

For a first install use `--config "$SETTINGS"` at each step below. Add `--archive "<ABSOLUTE_ARCHIVE_PATH>"` for a locally supplied package. Older configurations with explicit `archive`, `archiveSha256` and `manifestSha256` remain supported in this mode.

Supply a new profile directory name under the private directory or your existing dedicated profile. Apply the same permissions to existing files and directories. Set `SETTINGS` to the absolute JSON path. Use `python3` on Linux and macOS. In Windows PowerShell use `py -3` and set `$SETTINGS` in your current shell. Unset any old `FLOW_HOME`, `FLOW_MANIFEST_SHA256` and `T3_FLOW_PROFILE` overrides, including in the environment used by Git hooks.

### Two separate decisions

1. Run the preview locally. Check the game commit, participant, coordinator, changed sections, previous and proposed rules hashes, scope and test commands. The installer uses the [reviewed setup template](setup.example.json) from the commit. It checks the archive, manifest, release version and every runtime file before running Flow. A preview cannot accept anything or change a profile.

   ```sh
   python3 tools/flow_setup.py --config "$SETTINGS"
   ```

2. If you accept the rules, use the displayed `rulesDigest`. This approval is bound to the reviewed revision and configuration. The command installs the verified runtime outside Git, updates the profile and displays the data contract, changes, receiver and recipient. Inspect them before proceeding.

   ```sh
   python3 tools/flow_setup.py --config "$SETTINGS" --accept-rules "<RULES_DIGEST>"
   ```

   On update, Flow reuses identical test registrations. If a registered suite differs, stop and have the operator review the change. Finish open T3 runs before updating. If T3 is offline and you have personally confirmed this profile has no open runs, you may append `--no-active-t3-runs` to the rules acceptance command. An agent must never assume this.

3. Only if you agree to delivery, use the displayed `telemetryDigest`. Include `--install-watch` only if you also authorize a per-user retry service at login. The command checks coordinator identity with a read-only list, enables delivery and verifies a synthetic event by reading it back. No assignment is requested. A paused coordinator leaves `ready` false.

   ```sh
   python3 tools/flow_setup.py --config "$SETTINGS" --accept-telemetry "<TELEMETRY_DIGEST>" --install-watch
   python3 tools/flow.py doctor
   python3 tools/flow.py list
   python3 tools/flow.py status
   python3 tools/flow.py telemetry-test
   ```

Never let an agent give consent for a person. If terms change, start with preview again. Withhold approval and stop Team work if either policy is unacceptable. Never fall back to Solo. Check that the live coordinator returns your own actor, is active and accepts the proposed rules hash before resuming an assignment.

On `MISSING_PREVIOUS_ACTIVATION`, restore `.180-days-flow/active.json` from a trusted private backup for this profile and retry `--upgrade`. Without a backup, ask the operator to verify the previous release and restore activation. Do not infer its manifest pin from a cache directory name or source SHA.

The installer records only your verified runtime path, profile and manifest pin in a private `.180-days-flow/active.json` under your home directory. The private `setup-meta.json` beside it stores the settings file path. It keeps the old runtime. A matching cache is checked on every launch. Supplying any explicit environment override disables automatic discovery. For a manual environment set all three variables above to the verified release directory, trusted manifest digest and private profile respectively.

### Delivery and recovery

The local journal is mandatory. After consent Flow sends only the allowlisted Team event fields, version and policy hash, pseudonymous installation and run identities, stages, outcomes, durations, failure categories, retries, calls, checks, model and provider categories, tokens and known costs. Unavailable cost stays unknown. Source, issue and checkpoint text, prompts, responses, raw logs, paths and credentials are excluded. The receiver retains events for 30 days. No prior journal is uploaded. Consult the operator for deletion or revocation. Keep the separate project session log and ADR-018 process unchanged. Never forward its records as Flow events.

For agent results, a trusted adapter may include a structured `usage` object in a checkpoint, submission, review or evidence request. Supply measured counts and known costs only. For example, a synthetic result might include `"usage":{"outcome":"ok","model":"deterministic","provider":"local","durationMs":12,"calls":1,"retries":0,"checks":1,"costUsd":0}`. Omit unavailable counters. Never infer model usage from prompts or pass free-form logs. Flow records the counters locally and strips them from the assignment request.

`doctor` checks the local installation, pinned rules and delivery settings. `status` shows pending and delivered counts, conflicts, queue limits and retry timing. A successful `telemetry-test` shows a verified event ID and compares non-probe counts for this installation. Allow pending events to drain and repeat the test if `totalsMatch` is false. Investigate persistent mismatches, conflicts or overflow with the operator. Preserve the profile and queue during outages. Retry the failed installer step after recovery. Repeating the last step with unchanged credentials and agreement preserves the delivery boundary. New agreements keep older pending events local.

Flow attempts delivery after Team actions. To retry during idle periods, use the login service or run the following in the verified release directory, substituting the absolute profile directory. Use a short path on Windows. If login service setup fails, check the user session and scheduler, then rerun the final step. Removing the service stops background retry. The last command withdraws delivery consent for this profile. It retains local records.

```sh
node cli/main.ts telemetry watch --project pig-game-development --profile "<PROFILE>"
node tools/watch-service.ts remove --project pig-game-development --profile "<PROFILE>"
node cli/main.ts telemetry disable --project pig-game-development --profile "<PROFILE>" --yes
```

For a confirmed handoff, resume the same task with its listed fence (initially 0). Save the newly returned fence. If work was returned for changes, synchronize the linked task branch with the adopted main revision while retaining the submitted head as an ancestor. Bind that clean synchronized revision with `start`, then make and submit a new commit. Leave a held or disputed assignment to the operator. Never acquire a second task to bypass a hold.

## Offline import smoke test

Use the activated installation or set `FLOW_HOME` and `FLOW_MANIFEST_SHA256` explicitly. Use a new private state directory outside every checkout. This explicit command accepts only the synthetic [fixture](../../tests/fixtures/flow/issue.json).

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

Use a clean linked worktree on `task/<issue-number>-<slug>` at the verified base. The coordinator checks the branch and records its base on `start`. Open the separately authorized PR before submitting its number with the new head. Use the [PR template](../../.github/pull_request_template.md) with a single `Session-ID: <session_id>` line from the author’s project log. After opening the PR, follow the [local check and publication steps](../stats.md#журнал-для-pr) and verify the `session publication` status before merge. Keep the project log ID separate from the Flow task ID, fence and private journal. Keep renewing independently during long checks. Check the current assignment before writing or resuming. Refresh the request from the current result after a handoff. If the assignment is no longer yours or a request times out, inspect `list` and reconcile before retrying. Never invent a fence, change the assignee locally or infer ownership from GitHub labels.

After `submit` releases the author's working slot, `review`, `evidence`, `approve`, and `finish` do not require an active working lease. A `review --verdict changes` moves the task to `rework`, reserved for its owner until `resume` -> `start` -> `submit`.

## Task branch pushes

Before pushing, fetch the trusted development origin and verify the local `origin/main` tracking revision. The installed pre-push hook checks updates to `refs/heads/task/*`. It refuses task pushes when this baseline is missing. During migration the new lease check becomes active only once the tracked main revision contains `.orchestration/team.json`. The local main branch and Git LFS checks still apply.

After `start`, set `FLOW_LEASE_FILE` to the absolute path of a private file outside all repositories. Save exactly the assigned ID and current numeric fence, for example `{"id":"DEMO","fence":1}`. Use a regular file with no links. Do not put a credential in it. Replace the receipt with the newly acknowledged generation after any reassignment.

Push the linked worktree's current branch to the same name on the development origin. The hook uses the verifier and client from the tracked main revision to call `renew`. It checks the returned holder against the authenticated actor, ID, fence, unexpired working or rework state, task number, branch, base ancestry and local HEAD. An unavailable coordinator, stale receipt, wrong branch, detached head or attempted deletion stops the update. Reconcile failures with `list` before trying again. Never take a new assignment just to retry a push.

For a [relay submission](../../AGENTS.md#8-pull-request-ревью-и-слияние-в-main), use `tools/stage_relay.py --remote pig-vps` with the official SSH mirror. The fetch URL of `origin` may point to GitHub or the same mirror (`pig-git@pig-vps:/srv/pig-mirror/repos/pig-game-development.git` or the equivalent address at `51.170.177.224`). The mirror accepts one fast-forward task update with the same lease checks and skips LFS uploads. A different team member runs `tools/relay_pr.py` to publish one verified relay ref to GitHub via `origin` or `--github-remote <name>`. Fetch `main` from that GitHub remote before publishing. The session log uses the same remote. The hook uses read-only `list` to check the authenticated publisher, task owner, branch, state and base. It reads team membership from the tracked main revision. Keep the author's lease active until submission.

For both repositories, include one standalone `Relay-Author` and one matching `Session-ID` in the PR body. Supply the finished log with `--session` for development. The file is optional for the knowledge base. Development staging (including `--dry-run`) reads the private `FLOW_LEASE_FILE` and checks the live assignment. The bundle binds its generation to the author, branch and SHA without copying the receipt. After reassignment, stage again even if the author and SHA are unchanged.

On a partial failure, inspect the branch and PR before retrying the same command. If the branch already matches, the command reruns the installed pre-push hook and verifies the remote SHA again. Publication checks the open PR against Flow and the previous head before writing. Rework updates the same PR. After a lost create response, retry with the same account, title, body and SHA. Resolve conflicts or ambiguous results before continuing. Verify the reported PR number and head. Only the development author submits them with `flow.py submit`. For `pig-game-base`, follow the agreed knowledge-base submission process.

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

The Team declaration governs automated work. Human-operated changes still require the full repository gates. The initial Team declaration permits proposals and research notes for tooling only. It grants no right to patch the game, simulation, policy or secrets. Broader scopes require separate review and acceptance. The role and concurrency limits in the declaration govern Flow runs. Team delivery requires separate participant consent. This leaves the separate project session log and development analytics requirements in [AGENTS.md](../../AGENTS.md) intact.

Use `python3 tools/parallel_test_runner.py` for the required `parallel-tests` check. Record the exit code and tested SHA. Apply the additional repository checks from §8 for each affected category. Report a blocked or missing check accurately. Never turn a local smoke test into production evidence.


## Verify the local suite

Run `node --test --test-reporter=tap tools/flow_parallel.test.mjs` in a complete trusted checkout with Python 3 and the .NET SDK pinned by `global.json` on PATH. The entry point runs the same four-worker Python full gate as CI. It rejects incomplete suite reports and failures. The 29-minute child timeout leaves time to report failure within the 30-minute runner limit. This registration does not expand Flow permissions, change its run budget or launch an editor. The independent CI jobs and Unity requirements still apply.

If setup reports an invalid suite, compare the entry point, arguments and required test name with the example. If integrity verification fails, stop and confirm the release against the operator's trusted digest. For a policy mismatch, compare the checked-out declaration, the accepted SHA and the operator's binding before taking work. If the full gate fails, inspect the direct `python3 tools/parallel_test_runner.py --full-gate --tests-dir tests --workers 4` report in the trusted environment. Do not substitute a partial run as evidence.


## Dashboard access

Open the HTTPS dashboard address received privately from the operator. Use your own authorized Google account. A viewer can see only granted projects. Ask the operator to verify your viewer grant if sign-in fails. A receiver token grants no browser access. Compare the latest installation's delivered totals and receipt times with `python3 tools/flow.py status` and `python3 tools/flow.py telemetry-test`. Offline events are visible locally until acknowledged. The dashboard cannot assign tasks or approve changes.

## Dashboard widgets

The manifest at [dashboard-widgets.json](dashboard-widgets.json) declares `roadmap-progress` for progress and bottlenecks and `milestones` for gates, task counts, failed runs, technical debt and executors. The dashboard reads GitHub data read-only; the project does not push data to it with scripts. When adding or renaming a milestone, update `STAGES` in `tools/stats_roadmap.py`, `logs/milestone-gates.json`, and this manifest together.
