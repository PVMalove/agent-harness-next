# prototype — A verification prototype

## 1. Name and localization

- **English name:** `prototype`
- **Translation:** A verification prototype.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/prototype/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Creates a temporary prototype that answers one question. The kind of prototype depends on the question:

- **Logic or a state model.** One HTML file with buttons and guided walkthroughs that a non-developer can open too.
- **Appearance.** Several clearly different variants of the interface on one route with a switch.

The prototype has no tests and no polish. The validated decision goes into the real code, and the
prototype itself is kept in a separate branch outside the main one, with a pointer to it in the issue.

## 3. Application

The model can choose the skill itself, and you can call it with `/prototype`. The source `SKILL.md`
defines the order of steps, the entry conditions and the limits. This page only describes the pinned
upstream version briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [codebase-design](codebase-design.md): the deep-module vocabulary (interface, seam, adapter).
- [/wayfinder](../wayfinder.md): the project version of the decision map with an execution mode on each ticket.
- [/architect](../architect.md): comparing architectural options before the implementation.
- [handoff](handoff.md): passing the work to a new session or another agent.
- [Workflow](../../guides/workflow.md): the order of the skills from an idea to the merge.
