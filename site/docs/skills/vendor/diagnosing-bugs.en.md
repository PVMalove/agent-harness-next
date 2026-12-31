# diagnosing-bugs — Diagnosing errors

## 1. Name and localization

- **English name:** `diagnosing-bugs`
- **Translation:** Diagnosing errors.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/diagnosing-bugs/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Runs the diagnosis of a hard failure or a performance regression in six phases:

1. Build a feedback loop: one fast command that goes red on this very bug.
2. Reproduce the failure and cut the scenario down to a minimal one.
3. State 3–5 falsifiable hypotheses and rank them by likelihood.
4. Check the hypotheses with observations, changing one variable at a time.
5. Fix the cause and add a regression test.
6. Remove the debug code and work out what would have prevented this bug.

Until the command of the first phase exists, the skill does not move on to hypotheses.

## 3. Application

The model can choose the skill itself, and you can call it with `/diagnosing-bugs`. The source `SKILL.md`
defines the order of steps, the entry conditions and the limits. This page only describes the pinned
upstream version briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party
    override](../diagnosing-bugs.md) works instead. With [project memory](../../concepts/memory.md) enabled,
    it searches for past fixes through `harness memory search`. It also runs the RCA phase on an [error
    stop](../../concepts/error-stops.md). `mattpocock-suite` ships the unchanged upstream version.

## See also {#see-also}

- [/diagnosing-bugs](../diagnosing-bugs.md): the project version with a memory search and the RCA phase.
- [/fix-bug](../../guides/fix-bug.md): how to fix a bug or prepare a hotfix.
- [/tdd](../tdd.md): the project version with the Refactor step and the test author.
- [improve-codebase-architecture](improve-codebase-architecture.md): finding the modules worth deepening.
- [Troubleshooting](../../guides/troubleshooting.md): common failures and how to fix them.
