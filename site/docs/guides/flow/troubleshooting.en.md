# Flow diagnostics

[Flow](../custom-flows.md) errors show up in three places: when the file is validated, when a batch is
created and during the run. Start with the file check, because it finds most errors before the run.

## Validation: harness flows {#check}

```bash
harness flows .
harness flows . --flow <name>
harness health .
```

[`harness flows`](../../reference/cli.md#flows) validates the whole `.harness/flows.json` and prints the
selected flow. If there are errors, the command lists all of them at once and exits with a non-zero code.
The `files.flows` check of `harness health` shows the same errors. Without the file the command prints
`{"source": "builtin"}`: the standard pipeline applies.

The command does not check the resource sources and the
[`mutation-qa` stage](mutation-qa.md#batch-create): `batch create` finds these errors. If the file has an
error, `batch create` refuses. There are two exceptions: an explicit `--flow builtin-backend` and a
`bugfix` batch do not read the file.

## Errors in the file, roles and skills {#config-errors}

| Message | What to do |
| --- | --- |
| `unknown role '<name>'` | Check the `.harness/roles/<name>.md` file and its `name` field. Built-in roles need `backend-orchestration`. |
| `role stages need the role manifests of backend-orchestration` | Enable the `backend-orchestration` capability: without it the project has no built-in roles. |
| `collides with built-in role '<name>'` | Rename the project role: the name of a built-in role is not available. |
| `role '<name>' declares required_resources and requires a profile` | Give the stage a `profile` with the resources from `required_resources`. |
| `role '<name>' requires resource '…', which profile '…' does not include` | Add the resource to the profile of the stage. |
| `stage on a cycle requires max_visits` | Set `max_visits` on every stage the flow can return to. |
| `unreachable stage` | Add a transition to the stage or remove it. |
| `success outcome '…' requires a transition` | Add a `completed` transition for a role or `approved` for a gate. |
| `reserved built-in flow name 'builtin-backend'` | Choose another name for your flow. The name is forbidden in `flows` but allowed in `default_flow`. |
| `default_flow: unknown flow '…'` | Use a name from `flows`. If `builtin-backend` is rejected, update harness: version 2.5.0 does not accept this value. |
| `skips required review axis stage(s)` | Lead the fix path through every review stage. The [frontend flow rules](ready-made.md#frontend-rules) are listed separately. |
| `every path to 'end' must pass through a 'human-approval' gate` | Place a `human-approval` gate between `pr-preparation` and `end`. |
| `overlay skill has no file hashes` | Run `harness lock-project-skills .`. If `.harness/` is listed in `.gitignore`, the hash list stays empty. |

## Errors when a batch is created {#batch-errors}

| Message | What to do |
| --- | --- |
| `reaches publish stage '…' without an accepted mutation-qa` | Put a [`mutation-qa`](mutation-qa.md#stage) stage on every path to publishing and let only its `completed` transition lead there, or turn the mutation policy off. |
| `frontmatter name '…' differs from the link name '…'` | Make `name` in `SKILL.md` match the directory name. |
| `flow '…' is requested, but .harness/flows.json does not exist` | Create the file with this flow or remove `--flow`. |
| `unknown flow '…' (defined: …)` | Pass one of the listed names or `builtin-backend`. |
| `cannot pass --flow '…' with --kind bugfix` | Remove `--flow`: [`/fix-bug`](../fix-bug.md) follows its own route. |

## A running flow stopped {#halts}

The `lifecycle.flow` field in the output of this command shows the current stage, the status and the reason
for the stop:

```bash
python .harness/orchestration/coordinator.py --repo . recovery status --batch <batch-id>
```

| Message or symptom | What to do |
| --- | --- |
| The flow waits with a `blocked` reason | Remove the cause and run `batch resume-stop --batch <id> --approved-by <name> --approved-at <ISO-8601> --note "<what was fixed>"`. |
| QA failed because of the environment, and the `qa` stage has a `changes_requested` transition | Do not use `retry`: it returns the code to the developer. Repair the environment, then run `batch decide --decision block` and `batch resume-stop`. A `qa` stage without a `blocked` transition runs again on the same commit. If the batch is paused, start with `batch resume-stop`. |
| `max_visits_exhausted`, `flow.max_visits` or `visit budget exhausted` | The stage has no visits left, so neither `retry` nor `batch rewind` returns to it. Rewind to another visited stage that has visits left, or close the batch with `batch abandon` and create a new one. |
| `unmapped_outcome` or `terminal_halt` | The graph itself stopped the flow: the outcome has no transition or leads to `halt`. `batch resume-stop` refuses here. Return with `batch rewind` to a visited stage that has visits left, or close the batch. |
| `the mutation-qa retry budget is exhausted for this candidate` | Remove the cause named in the report and return with `batch rewind` to the stage that writes the code, or close the batch. [Red report and repeats](mutation-qa.md#retries) describes the limit. |
| `the batch froze no mutation policy` | The graph has a `mutation-qa` stage, but the policy is off. Remove the stage, or enable the policy and create a new batch. |
| `PR confirmation gate requires --candidate-commit <full-sha>` | Pass the full SHA to `batch gate`; [Confirming the PR](ready-made.md#pr-confirm) has the command. |
| `pinned Modern Web Guidance CLI is not prepared` | Run the preparation command from [Preparation](ready-made.md#frontend-setup). |
| The agent does not see a skill edit | A running batch uses its pinned snapshot. Create a new batch. |

`batch rewind`, `batch abandon` and `batch decide` need `--approved-by` and `--approved-at`. In addition,
`batch rewind` requires `--to` and `--note`, and `batch abandon` requires `--reason`.

## How to return to the standard pipeline {#remove}

Delete `.harness/flows.json`. Existing batches finish on their pinned graph.

## See also {#see-also}

- [Project settings](../../getting-started/settings/index.md#flows): the field rules that `harness flows` checks.
- [Decisions and retries](../orchestration/decisions.md): the `retry` routes and the list of `approval_policy: auto` stops.
- [Recovery](../orchestration/recovery.md): `batch resume-stop`, `batch rewind` and holding a batch.
- [Diagnostics and state](../orchestration/operations.md): how to inspect the state of a batch and close a stuck one.
- [Troubleshooting](../troubleshooting.md): installation, hook and environment errors that are not related to flows.
- [Error stops and RCA](../../concepts/error-stops.md): what an agent reports when it stops on an error.
