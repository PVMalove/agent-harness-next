# Custom skills and pipelines

Since version 2.5.0 a project can describe its own pipeline: which roles work on a task, in what
order, with which skills, and where a human decides. Such a pipeline is called a **flow** and lives in
`.harness/flows.json`. Without that file the standard pipeline runs.

This guide goes from a single skill to running a complete flow. If you only need a skill,
[step 1](#skill) is enough.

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

## Prerequisites {#requirements}

- Harness 2.5.0 or later. `harness update <repo>` updates an installation.
- The `backend-orchestration` capability: it installs the roles and the coordinator that executes a
  flow. [Enable and configure](orchestration/setup.md) explains how to turn it on. A skill alone does
  not need it.

Run the commands below from the project root. If the `harness` CLI is not installed, replace `harness`
with `python3 <harness directory>/harness/bin/harness.py`.

## Step 1. Add a skill {#skill}

Create a directory named after the skill with a `SKILL.md` file in it:

```markdown title=".harness/skills/api-guidelines/SKILL.md"
---
name: api-guidelines
description: HTTP API rules of this project. Use when changing or reviewing endpoints.
---

# Project HTTP API

- Return errors in the RFC 9457 format (`application/problem+json`).
- Paginate lists with the `limit` and `cursor` parameters.
- Ship a breaking response change under a new path version: `/v2/...`.
```

- `name` must match the directory name. Lowercase Latin letters, digits, `-` and `_` are allowed.
- The agent uses `description` to decide when to apply the skill, so name both the topic and the
  occasion.
- If the skill refers to another skill with a path such as `../tdd/`, both must be in the same profile.

Then refresh the registry, lock the hashes and check the installation:

```bash
harness registry .
harness lock-project-skills .
harness health .
```

`lock-project-skills` writes the hashes to `.harness/overlays/project-local.lock`. Run it again after
every skill edit. It covers only files that Git does not ignore: if `.harness/` is listed in
`.gitignore`, the hash list is empty and `harness health` reports
`overlay skill has no file hashes`.

The agent can use the skill right away: `.claude/skills` and `.agents/skills` point to
`.harness/skills`. `harness update` does not delete project skills. If the project has
`.harness/skill-profiles.json`, add the skill to the right
[skill profile](../getting-started/settings/skill-profiles.md) and run `harness update .`.

## Step 2. Describe a role {#role}

You need this step when a new role should perform a stage. Skip it for the built-in `developer`,
`code-review`, `qa` and other roles from `.harness/orchestration/roles/`.

```markdown title=".harness/roles/api-reviewer.md"
---
name: api-reviewer
mode: read-only
tools:
  - Read
  - Grep
  - Glob
  - Bash
required_capabilities:
  - code-review
required_resources:
  - skill:api-guidelines
---

# API reviewer

Review the pinned `candidate_commit` against the `api-guidelines` skill. Do not modify files.
Report every violation with its file, line and the rule it breaks.
```

| Field | Rule |
| --- | --- |
| `name` | Required and equal to the file name. The name of a built-in role is not available. |
| `mode` | Required: `read-only` or `write`. |
| `tools` | A required non-empty list of tools. A `read-only` role cannot declare `Edit`, `Write` or other write tools. |
| `required_capabilities` | An optional list. The provider profile assigned to the role must have these capabilities. |
| `required_resources` | An optional list of `skill:<id>`, `rule:<id>` or `agent:<id>`. A stage with this role needs a profile that contains these resources. |
| `risk_triggers` | An optional list of risk triggers. |

The agent reads the role text, so write it in English like the other agent instructions.

!!! warning "Role limits depend on the runtime"
    Not every runtime can block tools or writes. For example, with `transport: in-process` the role
    inherits the permissions of the coordinator session, and Codex receives `tools` only as an
    instruction. The coordinator shows the limits it cannot enforce before the launch and records them
    in the batch history.

## Step 3. Assign an executor {#assignment}

Add the role to `assignment_plans` in `.harness/orchestration.json`, next to the built-in roles:

```json
"api-reviewer": {
  "transport": "in-process",
  "default_runtime": "claude",
  "runtimes": {
    "claude": {
      "profiles": ["claude-profile"],
      "model": "<model>",
      "effort": "high"
    }
  }
}
```

The easiest choice is the model of the neighbouring `code-review` assignment. The fields are described
in [Roles and transport](../getting-started/settings/orchestration/roles.md). Check the file:

```bash
python .harness/orchestration/coordinator.py --repo . config validate --json
```

## Step 4. Build the pipeline {#flow}

Create `.harness/flows.json`:

```json title=".harness/flows.json"
{
  "$schema": "./flows.schema.json",
  "version": 1,
  "default_flow": "api",
  "resources": {
    "developer": {"kind": "skill", "source": {"type": "installed", "name": "developer"}},
    "tdd": {"kind": "skill", "source": {"type": "installed", "name": "tdd"}},
    "api-guidelines": {"kind": "skill", "source": {"type": "installed", "name": "api-guidelines"}}
  },
  "profiles": {
    "api-dev": {"resources": ["developer", "tdd", "api-guidelines"]},
    "api-review": {"resources": ["api-guidelines"]}
  },
  "flows": {
    "api": {
      "start": "developer",
      "stages": {
        "developer": {
          "kind": "role", "role": "developer", "profile": "api-dev", "max_visits": 4,
          "on": {"completed": "api-review", "changes_requested": "developer"}
        },
        "api-review": {
          "kind": "role", "role": "api-reviewer", "profile": "api-review", "max_visits": 4,
          "on": {"completed": "code-review", "changes_requested": "developer"}
        },
        "code-review": {
          "kind": "role", "role": "code-review", "max_visits": 4,
          "on": {"completed": "qa", "changes_requested": "developer"}
        },
        "qa": {
          "kind": "role", "role": "qa", "max_visits": 4,
          "on": {"completed": "approve", "changes_requested": "developer"}
        },
        "approve": {
          "kind": "gate", "gate": "human-approval", "max_visits": 4,
          "on": {"approved": "publish", "rejected": "developer"}
        },
        "publish": {
          "kind": "role", "role": "developer", "purpose": "publish",
          "on": {"completed": "end"}
        }
      }
    }
  }
}
```

**Resources.** Refer to a project skill as `installed` by its name. The `local` type takes a path inside
the project, and `git` takes an external repository pinned by a full commit ID:

```json
"unslop": {
  "kind": "skill",
  "source": {
    "type": "git",
    "url": "https://github.com/heydamir/unslop",
    "commit": "7b01aa91a3f0074dadc00d6d4b3d098ab12dcbfd",
    "path": "skills/unslop"
  }
}
```

**Profiles.** At a stage with a profile only the resources of that profile are linked into the
worktree. Include everything the role needs: `developer`, for example, works with the `developer` and
`tdd` skills. The same applies to rules and agents: if the role needs a rule from `.claude/rules`, add
it as a `rule` resource. A stage without a profile sees the full set.

A profile controls what the agent discovers on its own; it does not restrict file access. Profile
isolation is not confirmed for Claude Code yet; see
[Resource profile in a worktree](../agents/worktrees.md#worktree-resource-profile).

**Transitions.** The `on` field maps a stage outcome to the next stage, to `end` (the flow is complete)
or to `halt` (the flow stops):

| Stage kind | Outcomes |
| --- | --- |
| `role` | `completed` (required), `changes_requested`, `blocked`, `failed` |
| `gate` with `human-approval` | `approved` (required), `rejected` |
| `gate` with `review-gate` | `approved` (required), `changes_requested`, `changes_requested_unslop`, `blocked` |

- If `blocked` has no transition, the flow keeps the reason and waits for a human decision. Any other
  outcome without a transition stops the flow.
- Every stage on a cycle needs `max_visits` from 1 to 100. The flow stops when the limit is used up.
- A stage outside a cycle needs `max_visits` only if you want to return to it with `batch rewind`: every
  rewind spends a visit, and without `max_visits` a stage has one. The flow goes through the stages after
  the rewind target again. The evidence of the stages before it stays valid.
- Every stage must be reachable from `start`.

!!! warning "You choose the checks of your own flow"
    Harness does not add `code-review` and `qa` stages to your graph: if `stages` lacks them, the change
    reaches `end` without them. A stage with `"purpose": "publish"` publishes the branch;
    `/to-pull-requests` finds the verified commit through its accepted report.

### Flows and mutation QA {#mutation-qa}

If the project enables [mutation QA](../getting-started/settings/project.md#mutation-qa-quality_metricsmutation),
publishing waits for an accepted `mutation-qa` report in a flow too. Harness does not add this stage to
your graph, so place it yourself between `qa` and the stage with `"purpose": "publish"`:

```json
"mutation-qa": {
  "kind": "role",
  "role": "mutation-qa",
  "max_visits": 3,
  "on": {"completed": "publish", "changes_requested": "developer"}
}
```

The stage must be on every path that brings new code to publishing, including the path after a later
fix. Only its `completed` transition may lead to publishing: a red report does not open it, even if a
human approved the report at a `human-approval` gate. If at least one path breaks this rule, `batch create`
refuses and names the publish stage. It does not check the order of `qa` and `mutation-qa`, and the phase
starts only after an accepted `qa` of the same code.

A flow without a publish stage and a project with `mode: off` do not need it. In `builtin-backend` the
stage appears by itself when the policy is enabled.

## Step 5. Validate before a run {#validate}

```bash
harness flows .
harness flows . --flow api
harness health .
```

`harness flows` validates the whole file and prints the selected flow. The command changes nothing and
lists every error at once. It does not require the [`mutation-qa` stage](#mutation-qa) in your graph:
`batch create` checks that. It does not open the resource sources; preparing a profile checks them. To
see what the agent will get, apply the profile to a separate worktree that nobody is working in:

```bash
harness worktree-profile . <worktree> --profile api-review
harness worktree-profile . <worktree> --reset
```

## Step 6. Run it {#run}

Select the flow with `--flow` when you create a batch. The other parameters are those of an ordinary
batch (see [Run and report](orchestration/run.md)):

```bash
python .harness/orchestration/coordinator.py --repo . batch create \
  --flow api \
  --ticket "#123" --branch "feature/issue-123-orders-api" --worktree "<absolute path>" \
  --goal "Add cursor pagination to the orders endpoint" \
  --definition-of-done "GET /orders returns a next cursor" \
  --prohibited-change "Do not change other endpoints" \
  --allowed-path "src/orders/**" --allowed-path "tests/orders/**" \
  --expected-file "src/orders/api.py" --expected-service "orders" --expected-changed-lines 120
```

!!! note "The file changes the default behaviour"
    Without `--flow` a new batch uses `default_flow` if `.harness/flows.json` exists. To go through the
    standard `architect → developer → code-review → qa → publish` stages, pass
    `--flow builtin-backend` or set this name in `default_flow`. With mutation QA enabled, `mutation-qa`
    also runs between `qa` and `publish`. `/implement` passes `--flow` itself:
    [Backend and frontend in one project](#two-flows) describes how it selects the flow. A `bugfix`
    batch (`/fix-bug`) follows its own route and does not use `default_flow`.

When a batch is created, it pins the graph, the roles and the resource snapshots. Edits to
`flows.json`, roles and skills affect only new batches.

The coordinator then runs the stages one at a time, each with a new worker. The decision on the report
determines the transition:

| Coordinator decision | Stage outcome |
| --- | --- |
| `accept`, `override-warning`, `accept-conditional` | `completed` |
| `retry` | `changes_requested`; if the report itself is `blocked` or `failed`, the same stage is repeated |
| `block` | `blocked` |
| `fail` | `failed` |

The exception is a red QA, that is, a report of the `qa` role with the `failed` outcome. If the stage
has a `changes_requested` transition, `retry` follows it, and in `builtin-backend` the work returns to
the developer.

A `retry` returns a `mutation-qa` report with the `failed` outcome in the same way: the tests did not
catch enough mutants, and a repeat on the same code would give the same result. The number of
`mutation-qa` repeats on the same code is limited by
[`operations.mutation_qa.max_infrastructure_retries`](../getting-started/settings/orchestration/access.md#mutation-qa).

If QA worked around a hook or tool block, pass `--reason-category block-bypass` and name the violation
in `--note`. Such a report is no evidence, so `retry` repeats QA whatever the report's outcome is.

Under `approval_policy: auto` the coordinator returns a red `qa` or `mutation-qa` report itself. It
stops and waits for a human if:

- `max_visits` of the target stage is exhausted;
- the log of the failed `qa` check points to an environment failure;
- QA found a defect in the project files during preparation, before the code checks;
- the `qa` report is marked `block-bypass`;
- the `mutation-qa` report is `blocked`, that is, the phase gave no verdict.

[Troubleshooting](#troubleshooting) describes what to do after a stop. A batch created before a harness
update runs on its pinned version. It gets the new rules for a red QA after `batch resume-stop` or
`batch rewind`.

At a `human-approval` stage the flow waits for a human under every `approval_policy`:

```bash
python .harness/orchestration/coordinator.py --repo . batch gate \
  --batch <batch-id> --outcome approved \
  --approved-by <name> --approved-at <ISO-8601>
```

## The ready-made frontend flow {#frontend}

Harness ships roles for UI tasks: `frontend-developer`, three independent reviews (`review-standards`,
`review-spec`, `review-unslop`) and `pr-preparation`. A `review-gate` connects them: it merges the
findings of the three reviews into one fix task, after which all reviews run again. `qa` checks the
approved code, then you confirm the PR, and the `publish` stage publishes the branch.

Prepare the pinned Modern Web Guidance CLI before the first run. It needs Node.js 22 or later and
access to `registry.npmjs.org`:

```bash
python .harness/adapters/modern_web_guidance.py prepare --repo .
```

??? example "The complete `.harness/flows.json` for frontend"

    ```json
    {
      "$schema": "./flows.schema.json",
      "version": 1,
      "default_flow": "frontend",
      "resources": {
        "modern-web-guidance": {
          "kind": "skill",
          "source": {
            "type": "git",
            "url": "https://github.com/GoogleChrome/modern-web-guidance",
            "commit": "f86bda736bdb4cf7391e097b74adb0c2c8b700d0",
            "path": "skills/modern-web-guidance"
          }
        },
        "unslop": {
          "kind": "skill",
          "source": {
            "type": "git",
            "url": "https://github.com/heydamir/unslop",
            "commit": "7b01aa91a3f0074dadc00d6d4b3d098ab12dcbfd",
            "path": "skills/unslop"
          }
        }
      },
      "profiles": {
        "frontend-dev": {"resources": ["modern-web-guidance"]},
        "unslop-review": {"resources": ["unslop"]},
        "unslop-fix": {"resources": ["modern-web-guidance", "unslop"]}
      },
      "flows": {
        "frontend": {
          "start": "dev",
          "stages": {
            "dev": {
              "kind": "role", "role": "frontend-developer", "profile": "frontend-dev",
              "max_visits": 3, "on": {"completed": "review-standards", "changes_requested": "dev"}
            },
            "review-standards": {
              "kind": "role", "role": "review-standards",
              "max_visits": 4, "on": {"completed": "review-spec"}
            },
            "review-spec": {
              "kind": "role", "role": "review-spec",
              "max_visits": 4, "on": {"completed": "review-unslop"}
            },
            "review-unslop": {
              "kind": "role", "role": "review-unslop", "profile": "unslop-review",
              "max_visits": 4, "on": {"completed": "review-gate"}
            },
            "review-gate": {
              "kind": "gate", "gate": "review-gate", "max_visits": 4,
              "on": {
                "approved": "qa",
                "changes_requested": "fix",
                "changes_requested_unslop": "fix-unslop"
              }
            },
            "fix": {
              "kind": "role", "role": "frontend-developer", "profile": "frontend-dev",
              "max_visits": 3, "on": {"completed": "review-standards"}
            },
            "fix-unslop": {
              "kind": "role", "role": "frontend-developer", "profile": "unslop-fix",
              "max_visits": 3, "on": {"completed": "review-standards"}
            },
            "qa": {
              "kind": "role", "role": "qa", "max_visits": 4,
              "on": {"completed": "pr-preparation", "changes_requested": "fix", "failed": "fix"}
            },
            "pr-preparation": {
              "kind": "role", "role": "pr-preparation",
              "max_visits": 3, "on": {"completed": "pr-confirm"}
            },
            "pr-confirm": {
              "kind": "gate", "gate": "human-approval",
              "max_visits": 3, "on": {"approved": "publish", "rejected": "halt"}
            },
            "publish": {
              "kind": "role", "role": "frontend-developer", "profile": "frontend-dev",
              "purpose": "publish", "on": {"completed": "end"}
            }
          }
        }
      }
    }
    ```

Additional rules apply to the roles of this flow:

- `review-gate` requires at least one of the three review stages, and the fix path must pass again
  through every review present in the flow.
- A separate stage with the `unslop` skill in its profile fixes the `review-unslop` findings. The
  profile of regular development must not contain this skill.
- There must be no path from `pr-preparation` to `end` that bypasses `human-approval`. A human opens the
  PR; see [Publish and PR](orchestration/publish.md#pr-preparation-role).
- The `qa` and `publish` stages are required if you open the PR with `/to-pull-requests`: the
  `integration prepare` command looks for a green QA and an accepted publish of the same commit.
- A red QA returns the code to `fix` both on the `retry` decision (the `changes_requested` transition)
  and on the `fail` decision (the `failed` transition).
- If mutation QA is enabled in the project, put a [`mutation-qa`](#mutation-qa) stage between `qa` and
  `pr-preparation`: the `completed` transition of `qa` leads to `mutation-qa`, and in the new stage
  `completed` leads to `pr-preparation` and `changes_requested` to `fix`. Without this stage
  `batch create` refuses.

!!! note "If you created the file from the 2.5.0 guide"
    In that example the flow ended at `pr-confirm`, so the branch stayed unpublished. Add the `qa` and
    `publish` stages and change two transitions: `approved` of `review-gate` to `qa`, and `approved` of
    `pr-confirm` to `publish`. The new graph applies to new batches.

## Backend and frontend in one project {#two-flows}

A project can run backend tickets through the standard pipeline and frontend tickets through a flow
from the file. Take the file from [The ready-made frontend flow](#frontend) and replace one line:

```diff
   "version": 1,
-  "default_flow": "frontend",
+  "default_flow": "builtin-backend",
```

The project now has two flows:

| Flow | Where it is described | Which tickets use it |
| --- | --- | --- |
| `builtin-backend` | Built into the harness; do not add it to `flows` | Backend; a batch without `--flow` uses it too |
| `frontend` | `flows` in `.harness/flows.json` | UI |

Harness 2.5.0 rejects this `default_flow`, so you need a newer version. The roles of the frontend flow
need assignments in `assignment_plans`, as in [step 3](#assignment). Check both flows:

```bash
harness flows .
harness flows . --flow frontend
```

The first command prints `"flow": "builtin-backend"` and `"selected_by": "default"`; the second prints
the stages of the frontend flow.

### How a ticket gets its flow

`/to-tickets` proposes a flow for every `afk` ticket and states the reason; you approve the choice with
the plan. The published ticket records the flow in its own section:

```markdown
## Flow
frontend
```

On the local tracker this is the line `**Flow:** frontend`. Add the section yourself to a ticket that
was created earlier or by hand. `/implement` reads it, shows the flow, the reason and the stages before
it creates the batch, and passes `--flow` to `batch create`.

`/implement` stops and asks you when:

- the ticket has no `## Flow` section and `default_flow` is `builtin-backend`;
- the ticket names more than one flow;
- the ticket's paths belong to different flows, for example to backend and frontend, even if the ticket
  names one of them. Split such a ticket with `/to-tickets`: one batch goes through one flow only;
- the ticket's paths do not fit the chosen flow, for example a ticket with backend files names `frontend`.

If the section is missing and `default_flow` names a flow from the file, `/implement` uses
`default_flow`.

Only `/implement` runs a flow, that is, for a ticket labeled `pipeline::full`. `/fast-implement` does
not read the `## Flow` section.

Batches with different flows can run at the same time, each in its own worktree. Set
`concurrency_budget` to at least 2 in `.harness/orchestration.json`: the default is 1. A resource
profile applies to one worktree and is not visible in another.

## Troubleshooting {#troubleshooting}

| Message or symptom | What to do |
| --- | --- |
| `unknown role '<name>'` | Check the `.harness/roles/<name>.md` file and its `name` field. Built-in roles need `backend-orchestration`. |
| `role '<name>' declares required_resources and requires a profile` | Give the stage a `profile` with the resources from `required_resources`. |
| `stage on a cycle requires max_visits` | Set `max_visits` on every stage the flow can return to. |
| `unreachable stage` | Add a transition to the stage or remove it. |
| `success outcome '…' requires a transition` | Add a `completed` transition for a role or `approved` for a gate. |
| `reserved built-in flow name 'builtin-backend'` | Choose another name for your flow. The name is forbidden in `flows` but allowed in `default_flow`. |
| `reaches publish stage '…' without an accepted mutation-qa` | Put a [`mutation-qa`](#mutation-qa) stage on every path to publishing and let only its `completed` transition lead there, or turn the mutation policy off. |
| `frontmatter name '…' differs from the link name '…'` | Make `name` in `SKILL.md` match the directory name. |
| The agent does not see a skill edit | A running batch uses its pinned snapshot. Create a new batch. |
| The flow waits with a `blocked` reason | Remove the cause and run `batch resume-stop --batch <id> --approved-by <name> --approved-at <ISO-8601> --note "<what was fixed>"`. |
| QA failed because of the environment, and the `qa` stage has a `changes_requested` transition | Do not use `retry`: it returns the code to the developer. Repair the environment, then run `batch decide --decision block` and `batch resume-stop`. A `qa` stage without a `blocked` transition runs again on the same commit. If the batch is paused, start with `batch resume-stop`. |
| `max_visits_exhausted`, `flow.max_visits` or `visit budget exhausted` | The stage has no visits left, so neither `retry` nor `batch rewind` returns to it. Close the batch with `batch abandon` and create a new one. |

To return to the standard pipeline, delete `.harness/flows.json`. Existing batches finish on their
pinned graph.

## Read next {#next}

- [All `.harness/flows.json` fields](../getting-started/settings/index.md#flows)
- [Resource profile and snapshots in a worktree](../agents/worktrees.md#worktree-resource-profile)
- [The `harness flows` command](../reference/cli.md#flows)
- [Decisions and retries](orchestration/decisions.md)
