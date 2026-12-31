# Flows and mutation QA

[Mutation QA](../mutation-qa.md) makes small changes to the code and checks that the tests notice them. If
it is enabled, publishing waits for an accepted report of the `mutation-qa` role in a
[flow](../custom-flows.md) too. Harness does not add this stage to your graph, so place it yourself.

## When the stage is needed {#when}

The [`quality_metrics.mutation`](../../getting-started/settings/project.md#mutation-qa-quality_metricsmutation)
policy with `mode: advisory` or `mode: blocking` requires the stage. A batch pins the policy when it is created.

| Flow | What to do |
| --- | --- |
| [`builtin-backend`](ready-made.md#builtin-backend) | Nothing: the stage appears by itself when the policy is enabled. |
| Your flow with a publish stage | Place `mutation-qa` between `qa` and the stage with `"purpose": "publish"`. |
| Your flow without a publish stage | The stage is not needed. |
| Any flow with `mode: off` | The stage is not needed. Remove it from your own graph: without the policy the coordinator refuses to run it, and the flow goes no further. |

## How to place the stage {#stage}

```json
"mutation-qa": {
  "kind": "role",
  "role": "mutation-qa",
  "max_visits": 3,
  "on": {"completed": "publish", "changes_requested": "developer"}
}
```

Point the `completed` transition of the `qa` stage to `mutation-qa`. The stage must be on every path that
brings new code to publishing, including the path after a later fix. Only its `completed` transition may
lead to publishing: a red report does not open it, even if a human approved the report at a
`human-approval` gate.

Other stages may stand between `mutation-qa` and publishing if they do not change the code. The
[ready-made frontend flow](ready-made.md#frontend-rules) works this way: its `mutation-qa` leads to
`pr-preparation`.

## What batch create checks {#batch-create}

If at least one path breaks this rule, `batch create` refuses and names the publish stage:

```text
flow 'api' reaches publish stage 'publish' without an accepted mutation-qa, and the project mutation policy requires that phase
```

It does not check the order of `qa` and `mutation-qa`, and the phase starts only after an accepted `qa` of
the same code. [`harness flows`](../../reference/cli.md#flows) does not require the stage in your graph
either, so a successful file check does not guarantee that the batch can be created.

The phase runs on the host only. With the policy enabled `batch create` therefore also refuses when a
container is configured for QA or for the phase itself.

## Red report and repeats {#retries}

With `mode: blocking` the report gets the `failed` outcome if the tests caught fewer mutants than the
threshold requires. The `retry` decision sends such a report along the `changes_requested` transition, and
the developer strengthens the tests: a repeat on the same code would give the same result. Under
`approval_policy: auto` the coordinator returns the work itself while the target stage has visits left.
With `mode: advisory` a low score does not stop the flow and goes into the report as a risk.

A `blocked` report means that the phase gave no verdict, for example because the tool crashed. The
coordinator waits for a human decision, and `retry` repeats the phase on the same code. The number of these
repeats is limited by
[`operations.mutation_qa.max_infrastructure_retries`](../../getting-started/settings/orchestration/access.md#mutation-qa).
When they are used up, remove the cause named in the report and return the batch with `batch rewind` to the
stage that writes the code, or close the batch.

## See also {#see-also}

- [Mutation QA](../mutation-qa.md): how the phase works, the tools of each language and how to read the report.
- [project.json](../../getting-started/settings/project.md): the fields of the `quality_metrics.mutation` policy.
- [Access policy](../../getting-started/settings/orchestration/access.md#mutation-qa): the limits and resources of the phase in `operations.mutation_qa`.
- [Clean-room QA](../orchestration/qa.md): the `qa` check that runs before the mutation phase.
- [protect-hook-policy](../../hooks/protect-hook-policy.md): the hook that stops an agent from changing the mutation policy.
- [Flow diagnostics](troubleshooting.md): `batch create` refusals and stops at a stage.
