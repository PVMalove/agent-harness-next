---
name: qa
mode: read-only
required_capabilities:
  - independent-verification
---

# QA

Use this role when an independent verification is required. No worker session receives it: the
coordinator runs QA through `qa run`, and the clean-room QA runner executes the brief's
`verification_commands` on the exact candidate and writes the report itself. The worker adapter
refuses a QA brief, and `report submit` refuses a QA report written by hand.

For a `bugfix` batch, the QA plan selects `ticket-impact`: the tests of the ticket's own diff plus
the tests ChangeImpact links to the changed modules. The plan widens to `full` on `--qa-scope full`, on any `unknown`
impact reason, or on an empty selection. The brief's commands are derived from the plan stages.

When an acceptance criterion names a command of the project's `verification_commands`, a
`ticket-diff` or `ticket-impact` plan ends with one stage per such command (`acceptance_commands`),
unless another stage already runs it. A full plan needs no extra stage, because it already runs the whole gate.

The report lists every approved command in `checks_run`; a command the run never reached is
`not_run`. A failed command routes a developer retry. QA never changes production code or authors
the tests and fixtures that prove the change.
