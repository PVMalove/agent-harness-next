# Flows: overview and structure

A **flow** is a pipeline that the project describes itself: which roles work on a task, in what order,
with which skills, and where a human decides. The project keeps it in `.harness/flows.json`, and the
coordinator of [backend orchestration](../backend-orchestration.md) executes it. Without that file the
standard pipeline runs. Flows are supported since version 2.5.0.

This page explains how a flow works. The step-by-step guide
[Custom skills and pipelines](flow/build.md) shows how to build your own. If you only need a skill, its
first step is enough.

## What a flow consists of {#parts}

| Part | Where it lives | What it defines |
| --- | --- | --- |
| Skill | `.harness/skills/<name>/SKILL.md` | Knowledge and a procedure for the agent. |
| Role | `.harness/roles/<name>.md` | Who performs a stage: mode, tools, required resources. |
| Assignment | `assignment_plans` in `.harness/orchestration.json` | Which runtime and model perform the role. |
| Resource | `resources` in `.harness/flows.json` | Where a skill, rule or agent comes from. |
| Profile | `profiles` in `.harness/flows.json` | Which resources the agent sees at a stage. |
| Flow | `flows` in `.harness/flows.json` | Stages and the transitions between them. |

In the example the project adds a skill with its HTTP API rules and a separate review against them:

```text
developer → api-review → code-review → qa → approve → publish
    ↑           │             │         │       │
    └───────────┴── findings ─┴─────────┴───────┘
```

Here `approve` is a gate where a human decides, and roles perform the other stages.

## Prerequisites {#requirements}

- Harness 2.5.0 or later. [`harness update <repo>`](update.md) updates an installation.
- The `backend-orchestration` capability: it installs the roles and the coordinator that executes a
  flow. [Enable and configure](orchestration/setup.md) explains how to turn it on. A skill alone does
  not need it.

Run the commands on the pages of this section from the project root. If the `harness` CLI is not
installed, replace `harness` with `python3 <harness directory>/harness/bin/harness.py`.

## Stages, gates and transitions {#flow}

A flow is a graph. The `start` stage comes first, and the `on` field of each stage maps its outcome to
the next stage, to `end` (the flow is complete) or to `halt` (the flow stops). A flow has at most 64
stages.

| Stage kind | Who decides | Outcomes |
| --- | --- | --- |
| `role` | The role does the work, the coordinator decides on its report | `completed` (required), `changes_requested`, `blocked`, `failed` |
| `gate` with `human-approval` | A human; `approval_policy: auto` does not pass this gate | `approved` (required), `rejected` |
| `gate` with `review-gate` | The coordinator combines the reports of the review roles by fixed rules | `approved` (required), `changes_requested`, `changes_requested_unslop`, `blocked` |

- The required outcome must have a transition in `on`.
- If `blocked` has no transition, the flow keeps the reason and waits for a human decision. Any other
  outcome without a transition stops the flow.
- Every stage must be reachable from `start`.

[Step 4](flow/build.md#flow) of the guide shows a complete graph with resources and profiles, and
`review-gate` is described together with the [ready-made frontend flow](flow/ready-made.md#review-gate).

!!! warning "You choose the checks of your own flow"
    Harness does not add `code-review` and `qa` stages to your graph: if `stages` lacks them, the change
    reaches `end` without them. A stage with `"purpose": "publish"` publishes the branch;
    [`/to-pull-requests`](../skills/to-pull-requests.md) finds the verified commit through its accepted
    report.

## Stage report and outcome {#outcomes}

The coordinator runs the stages one at a time, each with a new worker. Three stages need no agent: the
`qa run` command executes `qa` and `mutation-qa`, and the coordinator itself pushes the branch at the
publish stage with `dispatch publish`. Every role stage ends with a structured report, and the decision
on that report determines the transition:

| Coordinator decision | Stage outcome |
| --- | --- |
| `accept`, `override-warning`, `accept-conditional` | `completed` |
| `retry` | `changes_requested`; if the report itself is `blocked` or `failed`, the same stage is repeated |
| `block` | `blocked` |
| `fail` | `failed` |

A special case is a red [QA](orchestration/qa.md), that is, a report of the `qa` role with the `failed`
outcome. If the stage has a `changes_requested` transition, `retry` follows it, and in
`builtin-backend` the work returns to the developer. By the same rule `retry` returns a red
`mutation-qa` report: the [repeats of that stage](flow/mutation-qa.md#retries) have their own limit.

If QA worked around a hook or tool block, pass `--reason-category block-bypass` and name the violation
in `--note`. Such a report is no evidence, so `retry` repeats QA whatever the report's outcome is.

Under [`approval_policy: auto`](../getting-started/settings/orchestration/policies.md#approval) the
coordinator returns a red `qa` or `mutation-qa` report itself. It stops and waits for a human if:

- `max_visits` of the target stage is exhausted;
- the log of the failed `qa` check points to an environment failure;
- QA found a defect in the project files during preparation, before the code checks;
- the `qa` report is marked `block-bypass`;
- the `mutation-qa` report is `blocked`, that is, the phase gave no verdict.

[Flow diagnostics](flow/troubleshooting.md#halts) describes what to do after a stop.

## Repeats and max_visits {#retries}

- Every stage on a cycle needs `max_visits` from 1 to 100. The flow stops when the limit is used up.
- A stage outside a cycle needs `max_visits` only if you want to return to it with `batch rewind`: every
  rewind spends a visit, and without `max_visits` a stage has one.
- The flow goes through the stages after the rewind target again. The evidence of the stages before it
  stays valid.

## What a batch pins {#pinned}

When a batch is created, it pins the graph, the roles and the resource snapshots. Edits to
`flows.json`, roles and skills therefore affect only new batches, and existing batches finish on their
pinned graph.

A batch created before a harness update runs on its pinned version. It gets the new rules for a red QA
after `batch resume-stop` or `batch rewind`.

## Where to go next {#next}

### Project skill {#skill}

A skill is a directory with a `SKILL.md` file in `.harness/skills/`.
[Step 1](flow/build.md#skill) describes how to create it and lock its hashes.

### Project role {#role}

You need a new role when no built-in role can perform the stage. [Step 2](flow/build.md#role) lists the
manifest fields and limits.

### Assigning an executor {#assignment}

`assignment_plans` sets the runtime and model of a role. [Step 3](flow/build.md#assignment) has an
example.

### Validation before a run {#validate}

`harness flows` validates the whole file and changes nothing. [Step 5](flow/build.md#validate) shows the
validation commands and how to try a profile.

### Running {#run}

The `--flow` option of `batch create` selects the flow; without it `default_flow` applies.
[Step 6](flow/build.md#run) shows the complete command and the decision at a `human-approval` gate.

### Flows and mutation QA {#mutation-qa}

If mutation QA is enabled in the project, a flow must pass a `mutation-qa` stage before publishing.
[Flows and mutation QA](flow/mutation-qa.md#stage) explains where to place it.

### The ready-made frontend flow {#frontend}

Harness ships roles for UI tasks: development, three independent reviews and PR preparation. The
complete file is in [The ready-made frontend flow](flow/ready-made.md#frontend).

<span id="how-a-ticket-gets-its-flow"></span>

### Backend and frontend in one project {#two-flows}

A project can run backend tickets through the standard pipeline and frontend tickets through a flow from
the file. [Several flows in one project](flow/multiple.md#two-flows) describes the setup and how a
ticket gets its flow.

### Troubleshooting {#troubleshooting}

The [diagnostics tables](flow/troubleshooting.md#config-errors) list the error messages and what to do
about each.

## See also {#see-also}

- [Project settings](../getting-started/settings/index.md#flows): the rules of all `.harness/flows.json` fields.
- [Roles and transport](../getting-started/settings/orchestration/roles.md): how to assign a runtime and a model to a role.
- [/implement](implement.md): the ticket route that executes a flow.
- [Decisions and retries](orchestration/decisions.md): how the coordinator decides on a report and when it stops.
- [Parallel work: git worktrees](../agents/worktrees.md#worktree-resource-profile): how a resource profile is applied to a worktree.
- [Glossary](../reference/glossary.md): orchestration role, batch lifecycle and dispatch approval.
