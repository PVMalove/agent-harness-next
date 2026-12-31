# QA — Quality assurance

Source: [`harness/orchestration/roles/qa.md`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/qa.md) and the shared contract [`common.md`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/common.md).

## 1. Name and localization

- **English name:** `QA`
- **Russian translation:**

```text
Обеспечение качества
```

## 2. Full translation of the role manifest

<div class="ah-skill-text" markdown="1">

```yaml
name: qa
mode: read-only
required_capabilities:
  - independent-verification
```

### QA

Use this role when an independent verification is required. No worker session receives it: the coordinator runs QA through [`qa run`](../guides/orchestration/qa.md), and the clean-room QA runner executes the brief's `verification_commands` on the exact candidate and writes the report itself. The worker adapter refuses a QA brief, and `report submit` refuses a QA report written by hand.

For a [bugfix batch](../guides/fix-bug.md) the QA plan selects the `ticket-impact` scope: the tests of the ticket's own diff and the tests that the impact analysis links to the changed modules. The plan widens to `full` on `--qa-scope full`, when the impact of any change is unknown, or when the selection is empty.

When an acceptance criterion names a command from the project's `verification_commands`, a `ticket-diff` or `ticket-impact` plan ends with one stage per such command (`acceptance_commands`), unless another stage already runs it. A full plan needs no extra stage, because it already runs the whole gate.

The report lists every approved command in `checks_run`; a command the run never reached is `not_run`. A failed command routes a developer retry. QA never changes production code or authors the tests and fixtures that prove the change.

When the batch froze a mutation policy, the [`mutation-qa`](../guides/mutation-qa.md) phase runs on the same candidate after an accepted QA; otherwise the batch moves on to publish.

</div>

## 3. Contracts

- **Input (Input/Brief):** an immutable brief, the candidate commit/SHA, the acceptance criteria, and the independent verification commands.
- **Process (Process):** the coordinator runs `qa run`; there is no model worker.
- **Output (Output/Report):** the clean-room QA runner's report: every approved command in `checks_run` with `pass`, `fail` or `not_run`; `changed files: none`, `commit SHA: not applicable — read-only role`.

## Source

[qa.md](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/qa.md)

## See also {#see-also}

- [Clean-room QA](../guides/orchestration/qa.md): how the clean-room run, its scope, and its queue work.
- [QA gate and Release Gate](../guides/qa-gate.md): which check runs where and what it confirms.
- [Mutation QA](../guides/mutation-qa.md): how to enable the check of test strength and what to do with its result.
- [The Verification role](verification.md): repeating the checks after an infrastructure failure.
- [Verification](../getting-started/settings/orchestration/verification.md): QA commands, run scopes, and the related settings.
