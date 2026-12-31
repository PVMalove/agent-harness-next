# Code Review — Code review

## 1. Name and localization

- **English:** Code Review
- **Russian (1:1):**

```text
Ревью кода
```

## 2. Full description

Code Review is an independent read-only role, mandatory for every risk trigger in its manifest: API/public contracts, schema/data migrations, outbox/queues, message schema routing, transactions, authorization/security, concurrency/retry, and retry/DLQ. Other changes may use it after an explicit risk assessment. The role does not change production code and does not integrate the branch under review.

It reviews the diff and the [Context Package](../guides/orchestration/context.md), not the whole tree; an insufficient package is a blocker to escalate, not a reason to walk the repository at large. Its report records the fixed diff and the originating requirement as evidence, then returns two independent axes: Standards and Spec. They must not be reduced to a single score or replaced by one of them. The coordinator does not complete a high-risk batch until both axis reports are present: a missing report blocks the batch. The Spec axis judges the candidate against the brief's `definition_of_done` and `prohibited_changes`: a change outside `allowed_paths` or against a prohibited change is scope creep. The Standards axis applies the repository's documented standards and the smell baseline of the [`code-review`](code-review.md) skill (`smell-baseline.md`). The role takes the standards from the Context Package `standards` slot first and applies the [standards library](../guides/standards-library.md) checklists `C06` (review) and `C09` (observability) with cited sources.

A full review returns one row in `review.spec.criteria` for each `definition_of_done` item: the criterion text, the status `met`, `missing`, or `unverified`, and the evidence. For `unverified` the role may name the cause in `unverified_reason`:

- `evidence-missing`: the candidate or its tests hold no evidence. The role cites such a criterion, like a `missing` one, in a `warning` or `blocker` finding;
- `environment`: the proof appears only in CI or in an environment the batch does not have. The role records an `info` finding with the place and time of the proof and recommends `accept` when no code defect remains. Under [`approval_policy: auto`](../getting-started/settings/orchestration/policies.md) the coordinator stops with `review-deferred-evidence` and waits for a human `override-warning` instead of spending a developer-retry.

QA runs the criterion commands from `acceptance_commands` after the review. When the rest of such a criterion is met, the role marks it `unverified` with the cause `environment`, and the coordinator continues to QA without a stop.

A deviation from the letter of the brief is a finding, not automatically a retry. When the implemented form is functionally equivalent to the one the brief named or safer, the role reports a `warning` with that assessment. A human approver can then record `override-warning` and keep the candidate; under `approval_policy: auto` the policy never chooses `override-warning`, and a `warning` axis routes a retry. The delta-review rules are in `.harness/orchestration/roles/references/code-review-delta.md`, read when the brief carries `delta_review_of` or `delta_review_scope`. The role sets `review.recommendation` to `accept` or `retry`; the configured `auto_retry_min_severity` decides which severities cause an automatic retry.

## 3. Contracts

- **Input (Input/Brief):** the immutable brief, the fixed diff/commit range, the originating specification, the project standards, and the list of applicable risk triggers.
- **Output (Output/Report):** separate Standards and Spec findings with severity; the pinned diff and requirement evidence; the residual risks, the blockers, and the absence of production changes.

## Source

[code-review.md](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/code-review.md)

## See also {#see-also}

- [/code-review](code-review.md): a two-axis review of a branch or a PR.
- [The QA role](qa.md): an independent run of the checks on the exact candidate.
- [/developer and the developer role](developer.md): how a change is made and what the report contains.
- [Decisions and retries](../guides/orchestration/decisions.md): when to accept a report, assign a retry, or extend the scope.
- [Review benchmark](../guides/review-benchmark.md): how to measure review quality on a set of cases.
