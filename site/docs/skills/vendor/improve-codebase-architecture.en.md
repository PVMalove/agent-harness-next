# improve-codebase-architecture — Deepening the architecture

## 1. Name and localization

- **English name:** `improve-codebase-architecture`
- **Translation:** Deepening the architecture.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/improve-codebase-architecture/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Looks for shallow modules in the codebase that are worth deepening and starts with the files that changed
often in recent history. It shows the candidates in an HTML report in the temporary directory of the OS:
the problem, the solution, the benefits and a before/after diagram. Then it works through the chosen
candidate with a [`/grilling`](grilling.md) interview and the vocabulary of
[`/codebase-design`](codebase-design.md).

The skill has no implementation step: its result is the start of a new task.

## 3. Application

Run the skill with `/improve-codebase-architecture`: the model never chooses it by itself. The source
`SKILL.md` defines the order of steps, the entry conditions and the limits. This page only describes the
pinned upstream version briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [codebase-design](codebase-design.md): the deep-module vocabulary (interface, seam, adapter).
- [/architect](../architect.md): comparing architectural options before the implementation.
- [/grilling](../grilling.md): the project version with rounds, the decision protocol and Discovery Context.
- [/to-spec](../to-spec.md): the project version that writes a specification from approved Discovery Context.
- [The standards library](../../guides/standards-library.md): where agents take engineering rules from and how to add your own.
