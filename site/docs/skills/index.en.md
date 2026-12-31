# Map of skills and roles

This section describes the skills and roles of the harness. You start a skill yourself or the model picks it;
the `/implement` coordinator assigns the roles. Each page has the localized name, the triggers, the
responsibility, and the Input/Output contract. The [quick index](../reference/skills.md) lists every skill in
one table, and the [Workflow](../guides/workflow.md) page shows the order in which they run.
The [diagram gallery](../diagrams/index.md) holds the diagrams of single processes such as `/implement`,
`/wayfinder`, and `/triage`.

The sources are in `skills/first-party/engineering/`, `global-skills/`, `harness/orchestration/roles/`,
`harness/orchestration/playbook.md`, and `harness/orchestration/pilot.md`.

<span id="command-skills"></span>

## Idea and research

- [ask-matt](ask-matt.md): suggests the skill or flow that fits the situation
- [wayfinder](wayfinder.md): keeps a decision map for work that does not fit into one session
- [grilling](grilling.md): runs an interview that stress-tests a plan
- [grill-me](grill-me.md): the same interview that also collects the paths that matter for the task
- [grill-with-docs](grill-with-docs.md): an interview that maintains the glossary and architectural decisions
- [diagnosing-bugs](diagnosing-bugs.md): finds the cause of a hard bug and documents an error stop
- [triage](triage.md): checks incoming tickets and prepares them for work

## Specs and tickets

- [to-spec](to-spec.md): writes the agreed decision as a specification
- [publish-epic](publish-epic.md): publishes the epic and creates the integration branch
- [to-tickets](to-tickets.md): splits the specification into tickets with dependencies
- [to-guide](to-guide.md): writes a guide for a ticket that a human codes

## Implementation

- [architect](architect.md#architect_1): compares architectural options
- [implement](implement.md): takes a ticket through roles and checks
- [fast-implement](fast-implement.md): completes a small ticket in one session
- [developer](developer.md#developer_1): makes an agreed change and reports on it
- [tdd](tdd.md): runs the red-green-refactor cycle

## Quality and publishing

- [code-review](code-review.md): reviews the changes along two axes
- [qa-gate](qa-gate.md): runs the project's full set of checks
- [delivery-stats](delivery-stats.md): reports what an epic cost
- [to-pull-requests](to-pull-requests.md): opens a PR and completes the ticket after the merge
- [release](release.md): releases a version from changelog fragments
- [fix-bug](fix-bug.md): fixes a bug or a hotfix through a separate batch

## Setup

- [start-project](start-project.md): creates a new project with the harness
- [integrate-project](integrate-project.md): connects the harness to an existing project
- [setup-labels](setup-labels.md): creates the labels in the tracker

<span id="pipeline-roles"></span>

## Orchestration roles

- [Coordinator](coordinator.md): runs the batch and accepts reports
- [Architect](architect.md): prepares the decision and the commit plan
- [Developer](developer.md): makes the change in the issue branch
- [Database Migrations](database-migrations.md): replaces the developer for schema and data migrations
- [Messaging Integration](messaging-integration.md): replaces the developer for work on queues and messages
- [Verification](verification.md): repeats the checks of a finished candidate
- [Code Review](code-review-role.md): reviews the candidate independently
- [QA](qa.md): runs the checks in a clean checkout
- [Conflict Resolver](conflict-resolver.md): resolves a conflict with the integration branch
- [Playbook](playbook.md): the rules the coordinator follows
- [Pilot](pilot.md): the epic autopilot and the measurements of the first batches

<span id="pinned-upstream-skills"></span>

## Upstream { #upstream }

The [Upstream](vendor/index.md) section describes all 25 skills of the pinned set
`skills/vendor/mattpocock/`. Their original `SKILL.md` files are not edited by hand. When a skill has a
project version with the same name, the page in this section describes that version.

<span id="related-documents"></span>

## See also {#see-also}

- [Quick index of skills](../reference/skills.md): every skill in one table.
- [Useful commands](../guides/commands.md): checking, starting, and cleaning up from the terminal.
- [Workflow](../guides/workflow.md): the order of the skills and the points where you decide.
- [Agents](../agents/index.md): the project subagents and the shared instructions.
- [Skill discovery](../runtime-discovery.md): the directories agents load skills from.
- [Skill profiles](../getting-started/settings/skill-profiles.md): how to set the skill set of the project and of a role.
