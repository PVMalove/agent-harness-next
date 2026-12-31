# to-questionnaire — Handing a question to an expert

## 1. Name and localization

- **English name:** `to-questionnaire`
- **Translation:** Handing a question to an expert.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/productivity/to-questionnaire/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Turns a decision that lacks information into a questionnaire for the person who knows the answers. The
skill asks you only about the questionnaire itself: who it is for and what you need to find out. The
result is the file `to-questionnaire-<slug>.md` in the current directory, with the most important
questions first.

## 3. Application

Run the skill with `/to-questionnaire`: the model never chooses it by itself. The source `SKILL.md`
defines the order of steps, the entry conditions and the limits. This page only describes the pinned
upstream version briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [/grill-me](../grill-me.md): the project version of the interview that collects Discovery Context.
- [/to-spec](../to-spec.md): the project version that writes a specification from approved Discovery Context.
- [/wayfinder](../wayfinder.md): the project version of the decision map with an execution mode on each ticket.
- [research](research.md): gathering facts from primary sources into a repository file.
