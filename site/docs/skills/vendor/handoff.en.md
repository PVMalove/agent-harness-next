# handoff — Handing over context

## 1. Name and localization

- **English name:** `handoff`
- **Translation:** Handing over context.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/productivity/handoff/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Condenses the current conversation into a document from which a new agent continues the work. The document
goes to the temporary directory of the OS, not to the repository. It names the skills worth running next,
and it points to the specifications, ADRs, issues and commits that already exist instead of repeating
them. The skill removes secrets and personal data.

After the command you can say what the next session is about: the document is then tailored to that goal.

## 3. Application

Run the skill with `/handoff`: the model never chooses it by itself. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [Context management](../../concepts/context.md): how the harness limits and assembles the agent context.
- [Context for roles](../../guides/orchestration/context.md): which data a role gets and where it comes from.
- [block-scratch-outside-docs-tasks](../../hooks/block-scratch-outside-docs-tasks.md): why writing a draft was refused and where to put it.
- [prototype](prototype.md): throwaway code that answers a question about logic or the interface.
- [/ask-matt](../ask-matt.md): the project version of the router with `/publish-epic` and `/fast-implement`.
