# codebase-design — Designing modules

## 1. Name and localization

- **English name:** `codebase-design`
- **Translation:** Designing modules.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/codebase-design/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Provides a shared vocabulary for designing deep modules: module, interface, depth, seam, adapter. A deep
module hides a lot of behavior behind a small interface, so it is easier to call, change and test. The
skill explains how to choose the place of a seam and how to compare several designs of an interface.

Other skills use the same vocabulary: [`/tdd`](tdd.md) when it chooses the seam for a test, and
[`/improve-codebase-architecture`](improve-codebase-architecture.md) when it looks for modules worth
deepening.

## 3. Application

The model can choose the skill itself, and you can call it with `/codebase-design`. The source `SKILL.md`
defines the order of steps, the entry conditions and the limits. This page only describes the pinned
upstream version briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [improve-codebase-architecture](improve-codebase-architecture.md): finding the modules worth deepening.
- [/architect](../architect.md): comparing architectural options before the implementation.
- [/tdd](../tdd.md): the project version with the Refactor step and the test author.
- [The standards library](../../guides/standards-library.md): where agents take engineering rules from and how to add your own.
- [Glossary](../../reference/glossary.md): the harness terms.
