# wait-what — Repeated explanation

## 1. Name and localization

- **English name:** `wait-what`
- **Translation:** Repeated explanation.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/productivity/wait-what/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Explains the last unclear message again: with a short context, in ASD-STE100 Simplified Technical English
and in the terms of `CONTEXT.md`. You can give the command in the middle of any other skill.

## 3. Application

Run the skill with `/wait-what`: the model never chooses it by itself. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [domain-modeling](domain-modeling.md): how terms are sharpened and architectural decisions are recorded.
- [Glossary](../../reference/glossary.md): the harness terms.
- [teach](teach.md): learning a new topic over several sessions.
- [/grill-with-docs](../grill-with-docs.md): the project version of the interview that maintains the glossary and ADRs.
