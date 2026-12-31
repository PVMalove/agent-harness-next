# implement — Implementing a task

## 1. Name and localization

- **English name:** `implement`
- **Translation:** Implementing a task.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/implement/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Implements the work from a specification or tickets in the current session: where possible through
[`/tdd`](tdd.md) at seams agreed in advance. It runs type checks and single tests along the way and the
full test suite once at the end. Then it reviews the result through [`/code-review`](code-review.md) and
commits to the current branch.

## 3. Application

Run the skill with `/implement`: the model never chooses it by itself. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party override](../implement.md)
    works instead. It works differently: it takes one ticket through the separate roles architect, developer,
    code-review, qa and publish and does not write the code itself. It needs the
    [`backend-orchestration`](../../backend-orchestration.md) capability. The short route
    [`/fast-implement`](../fast-implement.md) is closer to the upstream version. `mattpocock-suite` ships the
    unchanged upstream version.

## See also {#see-also}

- [/implement](../implement.md): the project version with roles, gates and publication of the candidate.
- [The /implement guide](../../guides/implement.md): how to take a ticket through roles and gates.
- [The Coordinator role](../coordinator.md): who runs the batch and accepts the role reports.
- [/to-tickets](../to-tickets.md): the project version with the epic, the estimate and the route label.
- [/to-pull-requests](../to-pull-requests.md): checking the branch, opening the PR and closing the ticket.
