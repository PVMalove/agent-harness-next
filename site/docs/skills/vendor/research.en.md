# research — Researching sources

## 1. Name and localization

- **English name:** `research`
- **Translation:** Researching sources.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/research/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Hands a question to a background agent that studies it against primary sources: official documentation,
source code, specifications, APIs. Your session keeps working meanwhile. The result is one Markdown file
in the repository, with a source given for every claim.

## 3. Application

The model can choose the skill itself, and you can call it with `/research`. The source `SKILL.md` defines
the order of steps, the entry conditions and the limits. This page only describes the pinned upstream
version briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [/wayfinder](../wayfinder.md): the project version of the decision map with an execution mode on each ticket.
- [/grill-with-docs](../grill-with-docs.md): the project version of the interview that maintains the glossary and ADRs.
- [Artifacts and scratchpads](../../agents/artifacts.md): where drafts, PR bodies and runtime data live.
- [prototype](prototype.md): throwaway code that answers a question about logic or the interface.
- [Project memory](../../concepts/memory.md): searching past decisions and fixes.
