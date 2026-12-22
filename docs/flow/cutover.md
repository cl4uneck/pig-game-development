# Freeze, cutover and rollback

Status (2026-12-19): Runbook for an operator-approved maintenance window. The code change alone performs none of these actions.

## Before the window

1. Obtain the team decision, identify the operator and independent verifier, and record the rollback authority and maintenance window. Confirm the [Team declaration](../../.orchestration/team.json) covers the intended work. The initial tooling scope excludes gameplay and simulation.
2. Pin the last known working repository revision, release digest and policy hash. Store recoverable backups of both systems' state in restricted storage. Test restoration in isolation. Preserve original issue and PR identities, current holders, revisions, dependencies and outstanding human decisions.
3. Test a synthetic task with two separate identities. Verify that a second writer is rejected, stale generations cannot mutate state, review follows the submitted SHA, rejected requests preserve state and blocked gates prevent completion. Exercise restart and recovery. Keep the test service separate from live work.
4. Verify participant access, explicit Team acceptance, independent review, local journal retention, project checks and rollback access. Stop if any required participant or evidence is missing.

## Updating Team policy

In an approved window, pause assignments and back up the database, service configuration and current rules hash. Keep the existing tasks, owners, fences, checkpoints and review evidence. Test the candidate against a restored copy first. Provision separate revocable credentials per participant for the coordinator and receiver. Distribute the verified package pins privately. Use the Flow operator procedure to replace the bound policy hash with the exact value from the reviewed declaration while the writer is stopped. Never reset the database or disable policy binding.

Restart paused. Check that stale clients are refused. Have each participant follow the [upgrade procedure](README.md#connect-or-update-one-computer), confirm both agreements, verify the delivery probe and compare their assignments with the backup. Reconcile the roster and active leases before activation. If any check fails, keep writes stopped, preserve new diagnostics and restore the matching policy, database and release under the rollback procedure. Do not mix a new policy with a restored old profile.

## Operator controls

The coordinator starts paused. Only the administrator may use `pause`, `migrate`, `defer-handoff` or `activate` through the wrapper. Use the separate admin profile. Commands are deliberately excluded from normal startup.

- `pause` takes no fields and blocks member updates. Before a backup, stop the process and preserve the database including WAL, or take a consistent SQLite online backup.
- `migrate` takes one reconciled array under `issues` or `tasks`. Include terminal dependencies. For issues, match a unique task marker to the title and reconcile each state, holder, PR, SHA, checkpoint and history. The [issue form](../../.github/ISSUE_TEMPLATE/task.yml) documents the metadata. The title must start with the marker ID in brackets. Reconcile new issue state in the exported record, for example `"flowState":{"status":"ready"}` for eligible, unassigned work. A new form alone does not determine scheduling status. Identical imports preserve progress. Resolve conflicting identities before trying again.
- Imported active work remains held. Only after the original holder agrees, an administrator can `transfer` a held task with `id`, `fence` 0 and `to`. For ordinary blocked work the administrator uses `resolve` with `id` and verifiable `proof` to allow assignment. Only a human principal can resolve a human step, recording completion directly. Never assign such a step to an agent. A cancelled closure cannot satisfy a dependency. Check every incoming dependency separately from the informational `blocks` list.
- For a confirmed return to the same owner while paused, use `defer-handoff` with `id`, `fence` 0, `to` and a sanitized confirmation reference as `proof`. The owner keeps the PR and stage without consuming a worker slot. After activation, that participant resumes with the current fence when capacity and dependencies permit. This operation cannot resolve unknown or disputed holders.
- `activate` requires `legacyStopped` set to true. Verify the old writer has actually stopped before attesting to it. A changed policy requires explicit acceptance and a coordinated database rebind while stopped.

## Freeze and reconcile

1. Announce the freeze. Stop new allocations and automated mutations at the existing authority. Ask each current holder to checkpoint or finish. No forced release or reassignment is implied. Freeze both sides until operators agree on the inventory.
2. Compare the frozen inventory with open issues, PR heads and holder confirmations. Record a one-to-one mapping in private operator storage. Identify duplicates, missing work and unknown owners. Leave unresolved work frozen. Never copy credentials, raw issue bodies, personal paths or journal contents into a test profile.
3. Obtain explicit permission for any real data transfer. Use the approved operator process to stage only the agreed records. Verify counts, identities, revisions, assignments and human gates with a second person. If the deployment lacks a safe transfer path, postpone cutover.
4. After sign-off, enable only Flow for the approved scope. Keep the previous writer disabled. Verify `python3 tools/flow.py list` against the inventory, then observe one authorized assignment before resuming wider work. Record the time, releases, decision and discrepancies.

## Rollback

Freeze Flow immediately on conflicting assignments, missing work, lost evidence or an integrity failure. Preserve both state snapshots and the last acknowledged operation. Reconcile post-switch changes with each holder so an old backup cannot overwrite newer work. Restore the previously verified release and state in isolation and compare the full inventory again. Revert the migration through a reviewed PR if required. Never rewrite shared history.

Only the designated operator may reopen the previous writer, once Flow is inactive and the verifier confirms a single owner per task. Notify participants which system is authoritative, invalidate stale requests, record unresolved discrepancies and keep both backups for the agreed retention period.
