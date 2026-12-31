# domain-modeling — Domain modeling

## 1. Name and localization

- **English name:** `domain-modeling`
- **Translation:** Domain modeling.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/domain-modeling/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Builds and sharpens the domain model of the project. The skill compares terms with the `CONTEXT.md`
glossary and with the code, checks them on edge cases, and writes a sharpened term down at once. It offers
to record an architectural decision (ADR) only when the decision is hard to reverse, is surprising without
context, and was chosen among real alternatives.

## 3. Application

The model can choose the skill itself, and you can call it with `/domain-modeling`. The source `SKILL.md`
defines the order of steps, the entry conditions and the limits. This page only describes the pinned
upstream version briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [/grill-with-docs](../grill-with-docs.md): the project version of the interview that maintains the glossary and ADRs.
- [/grilling](../grilling.md): the project version with rounds, the decision protocol and Discovery Context.
- [codebase-design](codebase-design.md): the deep-module vocabulary (interface, seam, adapter).
- [Glossary](../../reference/glossary.md): the harness terms.
- [Project memory](../../concepts/memory.md): searching past decisions and fixes.
