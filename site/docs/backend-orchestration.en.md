# Backend orchestration {#backend-orchestration-guide}

Use `backend-orchestration` for tasks that need independent roles or separate verification. It extends `engineering-suite`. A coordinator session plans the work and advances it under the configured approval policy. Roles do not choose their own model or merge PRs.

## Choose a task {#choose-a-task}

- <span id="1-enabling"></span><span id="2-configuring-harnessorchestrationjson"></span><span id="configuration-normalization-and-validation"></span><span id="context-budget-and-preflight"></span><span id="tool-policy-and-context-budget-in-the-brief"></span><span id="operating-loop-policy-attention-approval-ttl-and-extensions"></span>[Enable and configure](guides/orchestration/setup.md).
- <span id="role-access-access_policy-and-runtime_access"></span><span id="built-in-docker-container-executor"></span><span id="container-worker-status-and-cleanup"></span><span id="qa-git-and-publish-access"></span>[Prepare access and containers](guides/orchestration/access.md).
- <span id="discovery-context-and-context-package"></span>[Prepare role context](guides/orchestration/context.md).
- <span id="observing-a-launch-and-a-ready-unsubmitted-report"></span><span id="3-choosing-roles-and-planning-a-batch"></span><span id="4-coordinator-cli-and-lifecycle"></span><span id="5-optional-external-adapter"></span><span id="6-first-pilot-and-the-source-of-rules"></span>[Run a batch and accept a report](guides/orchestration/run.md).
- <span id="retry-routing-and-the-abandon-decision"></span><span id="automatic-path-approval_policy-auto"></span><span id="approval-bound-to-the-transition-digest"></span><span id="idempotency-of-a-read-only-retry"></span><span id="context-pressure"></span><span id="attention-state"></span>[Choose a decision or retry](guides/orchestration/decisions.md).
- <span id="compatibility-and-migration"></span><span id="inventory-and-closing-a-dead-end-batch"></span><span id="model-self-report-and-dispatch-watchdog"></span><span id="busy-ledger-report-complete-and-ledger-release-lock"></span><span id="lifecycle-writes-in-the-runtime-store-epoch"></span><span id="reporting-and-token-monitoring-dispatch-telemetry"></span><span id="checkpoint-and-a-new-worker-session"></span>[Inspect state and diagnostics](guides/orchestration/operations.md).
- <span id="clean-room-qa-lane"></span>[Run clean-room QA](guides/orchestration/qa.md).
- <span id="integration-accounting-after-publish"></span><span id="advisory-tool-call"></span>[Publish the candidate and prepare a PR](guides/orchestration/publish.md).
- <span id="manual-recovery-and-stage-repeat"></span><span id="batch-hold-and-the-recovery-commands"></span>[Recover stopped work](guides/orchestration/recovery.md).
- [Check which skills a worker sees](runtime-discovery.md).

## Set the rules {#settings}

The `.harness/orchestration.json` file sets who works and under which rules:

- [File overview](getting-started/settings/orchestration/index.md): the required fields and the order of setup;
- [Roles and transport](getting-started/settings/orchestration/roles.md): which model runs each role;
- [Policies](getting-started/settings/orchestration/policies.md): who approves steps and how many retries are allowed;
- [Access policy](getting-started/settings/orchestration/access.md): the commands, network and caches of a worker;
- [Verification](getting-started/settings/orchestration/verification.md): which checks QA runs.

## Who owns the rules {#rule-ownership}

The coordinator applies rules from the installed `.harness/orchestration/playbook.md`.
Manifests in `roles/` define role boundaries. The project's `orchestration.json` chooses assignments,
checks and policies within those boundaries. A runtime adapter delivers approved work.

[`/implement`](skills/implement.md) follows `architect → developer → code-review → qa → publish`.
If `.harness/project.json` turns on the [mutation check](guides/mutation-qa.md)
(`quality_metrics.mutation.mode` is `advisory` or `blocking`), the `mutation-qa` phase runs between
`qa` and `publish`. Another order of stages is set in [your own pipeline](guides/custom-flows.md).

A bugfix batch (`batch create --kind bugfix`) starts not with the architect but with the
`diagnostician` role: it commits a reproducing test, the coordinator checks with `batch red-test`
that the test fails on the base, and only an accepted `confirm-cause` decision opens the developer
dispatch. Without a human, only `batch auto-decide --ticket-rca-file` under an automatic policy
confirms the cause, if it is not a hotfix and the cause in the report matches the RCA of the ticket.

`approval_policy` determines report acceptance. Normally, opening a PR requires separate
confirmation, and a person performs the merge. Under `auto_pilot`, Autopilot itself opens PRs and
merges ticket PRs into `integration/*`, but the merge into the base branch stays with a person.

## Automation and observation {#automation}

- [Autopilot](guides/orchestration/decisions.md#autopilot) takes the ticket queue of an epic to the
  final PR without an approval of each step.
- [Saga](guides/orchestration/recovery.md#saga) keeps the steps of a long operation: where it stopped
  and what can still be undone.
- [The logs tab](guides/orchestration/operations.md#logs) shows runtime events in real time, and
  [the log and telemetry](guides/orchestration/operations.md#telemetry) keep them on disk.
- [Commands on session events](guides/orchestration/operations.md#runtime-events) run your scripts
  when an agent starts or finishes work.
- [A resource profile in a worktree](runtime-discovery.md#worktree-profiles) narrows the set of
  skills, rules and agents for one branch, and [resource snapshots](runtime-discovery.md#resource-snapshots)
  pin their content.

## What gets installed {#what-gets-installed}

- `.harness/orchestration/roles/`: role manifests and the shared contract.
- `.harness/orchestration/playbook.md`: workflow and handoff rules.
- `.harness/orchestration/pilot.md`: observation of early batches.
- `.harness/orchestration/coordinator.py`: CLI for batches, dispatch, approval and reports.
- `.harness/orchestration.json`: project settings.

After migration, Rust owns operational records in `.harness/orchestration/state/runtime.db`.
Python reads and changes them through the runtime protocol. Paths such as `reports/<id>.json`
identify logical records, not JSON files to edit manually. Use the CLI for reads and changes.
Local state stays out of Git; cleanup requires a separate coordinator decision.

## Language and evidence

The language rules [Technical English](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/rules/technical-english.md) and
[Technical Russian](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/rules/technical-russian.md) live in `.claude/rules/`: Claude Code loads them by
itself, and every worker prompt names them together with the role contract.
Role handoffs, checkpoints and state evidence use English; completion reports to the coordinator
use Russian with `"report_language": "ru"`. Commands, paths and SHA values are not translated.

Token accounting uses only observed provider or runtime telemetry with its source stated.
A role's estimate cannot replace missing telemetry. Secret values do not belong in configuration,
briefs or reports.

## Start here

For a first run, follow the first four items of ["Choose a task"](#choose-a-task) in order.
To choose settings with an agent, use the [initial setup prompt](getting-started/settings/orchestration/index.md#agent-setup).

## See also {#see-also}

- [/implement](guides/implement.md): how to start the whole path with one command.
- [Flows: overview and structure](guides/custom-flows.md): how to add a role or change the order of stages.
- [Mutation QA](guides/mutation-qa.md): how to check that the tests catch errors.
- [Context Package and context management](concepts/context.md): what goes into an agent session and why it matters.
- [Web console](demo/index.md): the pipeline, the decisions and the logs on one screen.
- [Glossary](reference/glossary.md): the meaning of batch, dispatch, brief and candidate.
