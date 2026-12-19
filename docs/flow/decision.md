# Proposed decision on development task coordination

Status (2026-12-19): Proposed for team review in [issue 1497](https://github.com/cl4uneck/pig-game-development/issues/1497). This document records a proposal. It does not amend the decision register or authorize a production switch.

## Context

The original scheduling and review rules are recorded in ADR-016 and ADR-017 in the [decision register](../../library.md). They used GitHub state for task selection and ownership. Keeping two active allocators would allow the same task to go to two people. ADR-018 separately governs project analytics.

## Proposal

Use one Flow Team coordinator to select tasks, grant assignments, record handoffs and bind review evidence to a revision. Make `tools/flow.py` the single repository entry point. Keep the release and service configuration outside the checkout. A project declaration pins the contract, restricts scope and requires independent review. Treat GitHub issues as descriptions and pull requests as the publication record.

Retire the previous dispatch tools and their operating instructions together. Preserve Git history, historical log formats, contributor attribution, standalone checks, protected branch rules, human decisions and ADR-018. No agent should import live tasks or change an existing assignment as a side effect of installing the client.

## Consequences and approval

An unavailable coordinator pauses new assignments. Operators must provision it, confirm the policy with each participant and reconcile open work before changing the source of authority. A service outage is safer than conflicting assignments. The alternative of running both allocators during migration was rejected because their ownership records cannot be updated atomically together.

Review this proposal against ADR-016, ADR-017 and ADR-018 with the maintainers. Record approval or rejection in the governing decision register before scheduling the switch. The [freeze and rollback procedure](cutover.md) describes the independent operational decision.
