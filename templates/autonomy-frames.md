# Decision authority

Use [AGENTS.md](../AGENTS.md) and the accepted [Team declaration](../.orchestration/team.json) for the current rules. This table summarizes responsibilities within the authorized scope.

| Action | Who decides | Required evidence |
| --- | --- | --- |
| Select or resume work | Flow coordinator | Current task ID, holder, fence and accepted policy |
| Make a reversible implementation choice | Assigned worker, within the brief | Rationale, tests and rollback in the PR |
| Change policy, tools, guards or a shared rule | Maintainers through a reviewed PR | Impact, independent review, decision record and renewed policy acceptance where applicable |
| Change a registered design decision | Team through the decision register | [Proposal](decision-proposal.md), alternatives and rollback |
| Review the submission | Independent participant | [Review report](pr-review.md) for the exact head and applicable checks |
| Approve visual style, playtests or their resulting changes | Human owner | Recorded verdict and human gate |
| Handle credentials, licensing, money, legal decisions or irreversible actions | Authorized human | Explicit authorization without exposing secrets |
| Publish, merge or operate production | Separately authorized operator | Applicable §8 gates, matching SHA and explicit authority |

When authority or state is uncertain, checkpoint the task and resolve the discrepancy. Do not infer consent from an issue, model output or a successful local check.
