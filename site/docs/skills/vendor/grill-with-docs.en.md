# grill-with-docs — Interview with recorded decisions

## 1. Name and localization

- **English name:** `grill-with-docs`
- **Translation:** Interview with recorded decisions.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/grill-with-docs/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Runs a [`/grilling`](grilling.md) interview together with [`/domain-modeling`](domain-modeling.md): during
the conversation it writes the terms to the `CONTEXT.md` glossary and the decisions to ADRs.

## 3. Application

Run the skill with `/grill-with-docs`: the model never chooses it by itself. The source `SKILL.md` defines
the order of steps, the entry conditions and the limits. This page only describes the pinned upstream
version briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party
    override](../grill-with-docs.md) works instead. It changes the glossary and creates an ADR only after your
    explicit consent to each write. `mattpocock-suite` ships the unchanged upstream version.

## See also {#see-also}

- [/grill-with-docs](../grill-with-docs.md): the project version of the interview that maintains the glossary and ADRs.
- [/grill-me](../grill-me.md): the project version of the interview that collects Discovery Context.
- [/to-spec](../to-spec.md): the project version that writes a specification from approved Discovery Context.
- [/publish-epic](../publish-epic.md): how to publish the specification as an epic and create the integration branch.
- [Glossary](../../reference/glossary.md): the harness terms.
