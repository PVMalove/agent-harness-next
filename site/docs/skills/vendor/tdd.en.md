# tdd — Test-driven development

## 1. Name and localization

- **English name:** `tdd`
- **Translation:** Test-driven development.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/tdd/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Helps you write a change through a test: first a failing test, then the minimal code that makes it green.
One cycle covers one seam, one test and one minimal implementation. The seams are agreed with the user
before the first test.

The skill explains which test is worth keeping: it checks behavior through a public interface and takes
the expected value from an independent source. Refactoring is not part of this cycle: the upstream version
leaves it to the [review](code-review.md).

## 3. Application

The model can choose the skill itself, and you can call it with `/tdd`. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party override](../tdd.md) works
    instead. In it, the Refactor step follows Green, and a separate [test author](../../agents/test-author.md)
    can write the tests. `mattpocock-suite` ships the unchanged upstream version.

## See also {#see-also}

- [/tdd](../tdd.md): the project version with the Refactor step and the test author.
- [The TDD guide](../../guides/tdd.md): the red → green → refactor cycle and the separate test author.
- [/diagnosing-bugs](../diagnosing-bugs.md): the project version with a memory search and the RCA phase.
- [codebase-design](codebase-design.md): the deep-module vocabulary (interface, seam, adapter).
- [QA gate and Release Gate](../../guides/qa-gate.md): which checks are needed before a PR and before the merge.
