# grill-me — Checking a design with questions

## 1. Name and localization

- **English name:** `grill-me`
- **Translation:** Checking a design with questions.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/productivity/grill-me/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Runs a [`/grilling`](grilling.md) interview about a plan or a decision to expose hidden assumptions and
unclear boundaries. The skill itself writes nothing: neither a glossary nor decisions. When the decisions
have to stay in the repository, use [`/grill-with-docs`](grill-with-docs.md).

## 3. Application

Run the skill with `/grill-me`: the model never chooses it by itself. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party override](../grill-me.md)
    works instead. It also collects the approved Discovery Context, that is, the list of files for the future
    specification. It only reads `CONTEXT.md` and the ADRs. `mattpocock-suite` ships the unchanged upstream
    version.

## See also {#see-also}

- [/grill-me](../grill-me.md): the project version of the interview that collects Discovery Context.
- [/grill-with-docs](../grill-with-docs.md): the project version of the interview that maintains the glossary and ADRs.
- [/to-spec](../to-spec.md): the project version that writes a specification from approved Discovery Context.
- [Artifacts and scratchpads](../../agents/artifacts.md): where drafts, PR bodies and runtime data live.
- [Workflow](../../guides/workflow.md): the order of the skills from an idea to the merge.
