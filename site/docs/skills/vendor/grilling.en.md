# grilling — Stress-testing an idea

## 1. Name and localization

- **English name:** `grilling`
- **Translation:** Stress-testing an idea.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/productivity/grilling/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Interviews you about an idea, a plan or a decision until you and the agent share one understanding. The
questions come in rounds: a round holds only the questions whose prerequisites are settled, and the agent
gives a recommended answer to each. The agent looks up the facts itself, and the decisions stay with you.
It does not act on the result of the interview until you confirm.

## 3. Application

The model can choose the skill itself, and you can call it with `/grilling`. The source `SKILL.md` defines
the order of steps, the entry conditions and the limits. This page only describes the pinned upstream
version briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party override](../grilling.md)
    works instead. With [project memory](../../concepts/memory.md) enabled, the interactive session looks for
    past decisions and checks the status and hash of the pointer. It adds paths to the Live Artifact only with
    the user's consent. `project-foundation` and `mattpocock-suite` ship the unchanged upstream version.

## See also {#see-also}

- [/grilling](../grilling.md): the project version with rounds, the decision protocol and Discovery Context.
- [/grill-me](../grill-me.md): the project version of the interview that collects Discovery Context.
- [/grill-with-docs](../grill-with-docs.md): the project version of the interview that maintains the glossary and ADRs.
- [to-questionnaire](to-questionnaire.md): a questionnaire for the person who has the missing answers.
- [/to-spec](../to-spec.md): the project version that writes a specification from approved Discovery Context.
