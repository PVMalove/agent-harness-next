# Custom skills and pipelines

This guide goes from a single skill to running your own [flow](../custom-flows.md): you add a skill with
HTTP API rules, a role that reviews code against these rules, and a pipeline with that review. If you
only need a skill, step 1 is enough.

A flow needs harness 2.5.0 or later and the `backend-orchestration` capability;
[Prerequisites](../custom-flows.md#requirements) describes them and how to run the commands without the
installed CLI.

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
[skill profile](../../getting-started/settings/skill-profiles.md) and run `harness update .`.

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
in [Roles and transport](../../getting-started/settings/orchestration/roles.md). Check the file:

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
[Resource profile in a worktree](../../agents/worktrees.md#worktree-resource-profile).

**Stages and transitions.** [Stages, gates and transitions](../custom-flows.md#flow) lists the outcomes
of every stage kind, and [Repeats and max_visits](../custom-flows.md#retries) explains when `max_visits`
is required. In the example all findings return the work to the `developer` stage, so almost every stage
is on a cycle and has a limit. If mutation QA is enabled in the project, add a
[`mutation-qa` stage](mutation-qa.md#stage) to the graph.

## Step 5. Validate before a run {#validate}

```bash
harness flows .
harness flows . --flow api
harness health .
```

[`harness flows`](../../reference/cli.md#flows) validates the whole file and prints the selected flow. The
command changes nothing and lists every error at once. It does not require the `mutation-qa` stage in your
graph: `batch create` checks that. It does not open the resource sources; preparing a profile checks them.
To see what the agent will get, apply the profile to a separate worktree that nobody is working in:

```bash
harness worktree-profile . <worktree> --profile api-review
harness worktree-profile . <worktree> --reset
```

## Step 6. Run it {#run}

Select the flow with `--flow` when you create a batch. The other parameters are those of an ordinary
batch (see [Run and report](../orchestration/run.md)):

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
    `--flow builtin-backend` or set this name in `default_flow`: the
    [built-in flow](ready-made.md#builtin-backend) repeats the standard pipeline.
    [`/implement`](../implement.md) passes `--flow` itself;
    [How a ticket gets its flow](multiple.md#ticket-flow) describes how it selects the flow. A `bugfix`
    batch ([`/fix-bug`](../fix-bug.md)) follows its own route and does not use `default_flow`.

When a batch is created, it [pins the graph, the roles and the resource
snapshots](../custom-flows.md#pinned), so later edits do not affect it. Approve the new batch with
`batch approve`. The coordinator then runs the stages one at a time and selects each transition by the
[decision on the report](../custom-flows.md#outcomes).

At a `human-approval` stage the flow waits for a human under every `approval_policy`:

```bash
python .harness/orchestration/coordinator.py --repo . batch gate \
  --batch <batch-id> --outcome approved \
  --approved-by <name> --approved-at <ISO-8601>
```

To return the work, pass `--outcome rejected`: in the example this outcome leads to `developer`. If the
batch stopped, find the cause in [Flow diagnostics](troubleshooting.md#halts).

## See also {#see-also}

- [Project settings](../../getting-started/settings/index.md#flows): the rules of all `.harness/flows.json` fields and resource sources.
- [Run and report](../orchestration/run.md): the other batch parameters, approval and stage reports.
- [Built-in and ready-made flows](ready-made.md): the `builtin-backend` graph and the file for UI tasks.
- [Map of skills and roles](../../skills/index.md): the shipped skills you can put into a profile.
- [Parallel work: git worktrees](../../agents/worktrees.md#worktree-resource-profile): the links and snapshots a resource profile creates.
- [Hooks](../../reference/hooks.md): what hooks check and block in agent actions.
