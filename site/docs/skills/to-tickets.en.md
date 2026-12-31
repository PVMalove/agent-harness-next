# /to-tickets — Decomposition into tickets

Run `/to-tickets` explicitly (`$to-tickets` in Codex) after [`/publish-epic`](publish-epic.md). The skill splits an
approved specification into the minimum set of verifiable tickets with dependencies and execution
waves. It never changes code, tests, `CONTEXT.md`, ADRs, or the specification's decisions, never
creates branches, and never starts [`/implement`](implement.md).

## Input

- A specification whose status is exactly `Approved`. For a draft or open blockers in
  `## Open Questions & Risks`, the skill lists the blockers and offers to return to [`/to-spec`](to-spec.md).
- A published epic with an `## Integration Branch` section. If it is missing, the skill offers
  `/publish-epic`.
- Without a specification, the skill first agrees on the missing requirements and the path list.
  Such tickets have no parent epic and start from `base_branch`.

## Decomposition rules

- Tickets name only paths from the spec's `## Relevant Files (Discovery Context)` and
  `## Surgical File & Contract Changes`. A new path appears in the plan with its reason and enters
  a ticket only after your approval.
- Applicable non-goals from `## Non-Goals & Rejected Alternatives` go into the affected tickets'
  `Out of scope`. The rationale for rejected alternatives stays in the spec.
- Each ticket is a vertical slice that carries its change and its checks; the build and tests stay
  green after every ticket. There are no tickets for drive-by cleanup or "all tests at the end".
- If the spec names the first scenario to demonstrate, the skill schedules its tickets in the
  earliest wave their dependencies allow, marks them in the wave plan, and shows the check that
  proves the scenario's result.
- A blocking edge requires a result dependency or a requirement incompatibility. Tickets without
  blockers form Wave 1.
- `afk` tickets get a story-point score and a [`pipeline::fast`](../reference/labels.md) or `pipeline::full` label.
- If the project has [`.harness/flows.json`](../guides/custom-flows.md), every `afk` ticket gets exactly one flow: `builtin-backend`
  or a flow from that file. The skill proposes it from the ticket's paths, states the reason, and
  records it in the `## Flow` section after your approval. If the paths belong to more than one flow,
  the skill proposes to split the ticket or asks you. Only `/implement` runs a flow, so for a ticket
  with a flow from the file the skill proposes `pipeline::full` instead of `pipeline::fast`. The guide
  [Several flows in one project](../guides/flow/multiple.md) describes such a setup.

## Approval and publication

Before showing the plan, the skill checks that the `Action -> Verify` lines prove every outcome
promised by the specification and that the dependency graph has no cycles. If a repeated import
must leave no duplicates, the check must examine the records after the retry. The skill saves
the complete plan under `docs/tasks/<task-folder>/artifacts/ticket-plan-v<N>.md`: the cards,
waves, traceability matrix, new paths, and drafted epic sections. It shows the whole plan on the
first pass and, after an edit, the changes with a link to the complete revision, then waits for
explicit approval. Before publishing, it verifies the SHA-256 of the approved draft. Criteria
with IDs from the spec keep those IDs in published lines such as `[R3] Action -> Verify`.

After approval, the skill publishes the tickets to GitHub, GitLab, or
`.scratch/<feature-slug>/issues/`, links them to the epic, and shows a summary table: link, title, wave, short summary, story
points, estimated hours from `story_points.hours` in [`.harness/project.json`](../getting-started/settings/project.md), and labels. If a write
fails, the complete cards stay in chat. Finally, the skill offers to start a Wave 1 ticket
manually with `/implement` or [`/fast-implement`](fast-implement.md), matching its `pipeline::*` label.

## Repeat review (`--review <epic>`)

After tracker edits, run `/to-tickets --review <epic>`. The skill reads the current cards of all
child tickets, open and closed, from the tracker and compares their criteria with the epic's
approved specification. In chat, it lists every missing or weakened check with a proposed
correction. If a ticket or the child list cannot be read, it reports incomplete coverage. The mode
changes nothing: tickets, the epic, and branches stay as they were.

[Source SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/to-tickets/SKILL.md)

## See also {#see-also}

- [/to-spec](to-spec.md): writing the agreed decision as a specification.
- [/publish-epic](publish-epic.md): publishing the epic and the integration branch.
- [Several flows in one project](../guides/flow/multiple.md): how to set up two flows and assign them to tickets.
- [Label reference](../reference/labels.md): the meaning of every label and who sets it.
- [/implement](implement.md): the full pipeline of a ticket with roles and checks.
- [/fast-implement](fast-implement.md): implementing a small ticket in one session.
