# /to-guide — Manual implementation guide

Run `/to-guide` explicitly (`$to-guide` in Codex) for a `hitl` ticket a person implements by hand.
The skill prepares a step-by-step guide with ready-to-paste prompts for an AI IDE (Cursor, Copilot
Chat). Coding, review, `qa-gate`, and the PR stay with the person; the guide names the commands
for them, with `/to-pull-requests` for the PR and the ticket closure.

## Preparation

1. The skill reads the ticket and checks its blockers. If the ticket is [`status::specs`](../reference/labels.md) or lacks
   `hitl`, it asks whether to proceed.
2. The scope comes from the ticket's `## Relevant Files (Discovery Context)` and
   `## Contract touchpoints`, verified against the code. `## Out of scope` stays out of the guide. A
   file outside the scope is marked as needing the maintainer's approval.
3. The skill assigns the ticket to the maintainer and changes its label to `status::in-progress`
   with the commands of [`.harness/instructions/issue-tracker.md`](../agents/issue-tracker.md) (Wayfinding operations → Claim and Replace the
   status label).

## The guide

The guide follows `references/guide-template.md` with five sections:

1. context and constraints;
2. file map;
3. steps with prompts;
4. verification;
5. what to do after implementing: [`/code-review`](code-review.md), a commit and push, then `/to-pull-requests <ID>`
   for the PR/MR and, after the merge, for the ticket closure. The skill fills in `<ID>` and
   `<target-branch>` with real values and copies no tracker commands.

The PR/MR opened through `/to-pull-requests <ID>` gets the `pr::ticket` label and the ticket's
`type::*`; what the skill does after the merge is on the [`/to-pull-requests`](to-pull-requests.md)
page.

Each prompt is self-contained, starts with the test, and names its acceptance criterion and
`Verify` command. Verification comes from the ticket's `Action -> Verify` criteria or the spec's
`## Acceptance & Verification Criteria`. The guide is written in the language from
[`.harness/project.json`](../getting-started/settings/project.md) and saved under `docs/tasks/`, in the epic folder for a child task.

[Source SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/to-guide/SKILL.md)

## See also {#see-also}

- [/to-tickets](to-tickets.md): splitting a specification into tickets.
- [/developer and the developer role](developer.md): how a change is made and what the report contains.
- [/to-pull-requests](to-pull-requests.md): opening a PR and closing the ticket after the merge.
- [Artifacts](../agents/artifacts.md): where the drafts of specs and tickets are kept.
