# Several flows in one project

A project with different kinds of tasks needs different pipelines: a backend ticket needs an architect,
and a UI ticket needs a visual review. That is why `.harness/flows.json` can describe several
[flows](../custom-flows.md), and each ticket names its own.

## Backend and frontend in one project {#two-flows}

A project can run backend tickets through the standard pipeline and frontend tickets through a flow
from the file. Take the file from [The ready-made frontend flow](ready-made.md#frontend) and replace one
line:

```diff
   "version": 1,
-  "default_flow": "frontend",
+  "default_flow": "builtin-backend",
```

The project now has two flows:

| Flow | Where it is described | Which tickets use it |
| --- | --- | --- |
| [`builtin-backend`](ready-made.md#builtin-backend) | Built into the harness; do not add it to `flows` | Backend; a batch without `--flow` uses it too |
| `frontend` | `flows` in `.harness/flows.json` | UI |

Harness 2.5.0 rejects this `default_flow`, so you need a newer version. The roles of the frontend flow
need assignments in `assignment_plans`, as in [step 3](build.md#assignment) of the guide. Check both
flows:

```bash
harness flows .
harness flows . --flow frontend
```

The first command prints `"flow": "builtin-backend"` and `"selected_by": "default"`; the second prints
the stages of the frontend flow.

## How a batch selects a flow {#selection}

| The `.harness/flows.json` file | The `--flow` option | What the batch follows |
| --- | --- | --- |
| Absent | Absent | The standard pipeline |
| Absent | `builtin-backend` | The built-in flow |
| Absent | Another name | `batch create` refuses |
| Present | Absent | `default_flow` |
| Present | A name from `flows` or `builtin-backend` | The named flow |

A `bugfix` batch ([`/fix-bug`](../fix-bug.md)) follows its own route: it does not use `default_flow` and
rejects `--flow`. If a new batch replaces a batch without a flow through `--supersedes`, it also stays on
the standard pipeline, and you cannot pass `--flow` to it.

## How a ticket gets its flow {#ticket-flow}

[`/to-tickets`](../../skills/to-tickets.md) proposes a flow for every `afk` ticket and states the reason;
you approve the choice with the plan. A `hitl` ticket gets no flow. The published ticket records the flow
in its own section:

```markdown
## Flow
frontend
```

On the local tracker this is the line `**Flow:** frontend`. Add the section yourself to a ticket that
was created earlier or by hand. [`/implement`](../implement.md) reads it, shows the flow, the reason and
the stages before it creates the batch, and passes `--flow` to `batch create`.

`/implement` stops and asks you when:

- the ticket has no `## Flow` section and `default_flow` is `builtin-backend`;
- the ticket names more than one flow;
- the ticket's paths belong to different flows, for example to backend and frontend, even if the ticket
  names one of them. Split such a ticket with `/to-tickets`: one batch goes through one flow only;
- the ticket's paths do not fit the chosen flow, for example a ticket with backend files names `frontend`;
- a flow from the file has no `qa` stage or no stage with `"purpose": "publish"`: `integration prepare`
  and `/to-pull-requests` refuse the result of such a flow.

If the section is missing and `default_flow` names a flow from the file, `/implement` uses
`default_flow`.

Only `/implement` runs a flow, that is, for a ticket with the
[`pipeline::full` label](../../reference/labels.md). [`/fast-implement`](../fast-implement.md) does not
read the `## Flow` section.

## Working at the same time {#parallel}

Batches with different flows can run at the same time, each in its own worktree. This needs
[`concurrency_budget`](../../getting-started/settings/orchestration/policies.md#concurrency-lease) of at
least 2 in `.harness/orchestration.json`. The default is 1, and a new file shipped with harness sets 5. A
resource profile applies to one worktree and is not visible in another.

## See also {#see-also}

- [Project settings](../../getting-started/settings/index.md#flows): the `default_flow` field and the graph rules.
- [Built-in and ready-made flows](ready-made.md): the stages of `builtin-backend` and the frontend flow file.
- [/implement](../implement.md): the complete route of a ticket from pre-flight to publishing.
- [/to-tickets](../../skills/to-tickets.md): how a spec is split into tickets with flows and labels.
- [Policies](../../getting-started/settings/orchestration/policies.md): concurrency, retries and batch approval.
- [Flow diagnostics](troubleshooting.md): why `batch create` rejected a flow.
