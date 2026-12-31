# code-review — Reviewing changes

## 1. Name and localization

- **English name:** `code-review`
- **Translation:** Reviewing changes.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/code-review/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Reviews the changes since a fixed point (a commit, a branch, a tag or the merge-base) along two axes:

- **Standards:** whether the code follows the documented standards of the repository. A baseline of Fowler
  smells is always added to them.
- **Spec:** whether the code matches the originating issue or specification.

Both checks run in parallel sub-agents. Their reports stand side by side and are not merged, so a good
result on one axis does not hide a failure on the other.

## 3. Application

The model can choose the skill itself, and you can call it with `/code-review`. The source `SKILL.md`
defines the order of steps, the entry conditions and the limits. This page only describes the pinned
upstream version briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party
    override](../code-review.md) works instead. It writes the report in the project language, takes the scope
    of the ticket and the epic for the Spec axis, and gives a status for each acceptance criterion.
    `mattpocock-suite` ships the unchanged upstream version.

## See also {#see-also}

- [/code-review](../code-review.md): the project version with the ticket scope and a status for each acceptance criterion.
- [The code review guide](../../guides/code-review.md): when to run a review and how to handle its findings.
- [code-review-standards](../../agents/code-review-standards.md): the subagent that compares the changes with the repository standards.
- [code-review-spec](../../agents/code-review-spec.md): the subagent that compares the changes with the ticket.
- [Review benchmark](../../guides/review-benchmark.md): how to measure review quality on a test bench.
