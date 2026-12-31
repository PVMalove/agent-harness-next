# Grill With Docs — Grill with documents

## 1. Name and localization

- **English name:** `grill-with-docs`
- **Russian translation:**

```text
Прожарь с документами
```

## 2. Full translation of the skill text

<div class="ah-skill-text" markdown="1">

```yaml
name: grill-with-docs
description: "Runs /grilling with /domain-modeling: updates explicitly approved CONTEXT.md terms and considers ADRs for significant decisions. Use explicitly to also maintain domain docs; use /grill-me for Discovery Context only."
disable-model-invocation: true
```

Run [`/grilling`](grilling.md) with [`/domain-modeling`](vendor/domain-modeling.md) for context selection, vocabulary, and document formats.
Before any glossary or ADR edit, read `/grilling`'s `references/domain-doc-writes.md`
(`../grilling/references/domain-doc-writes.md` from this skill) and follow it.

</div>

The write rules of `domain-doc-writes.md` override the immediate writes of `/domain-modeling`:

- Find the owning context through `CONTEXT-MAP.md`. Agree on the term, its definition, and its context with the user. When no glossary exists, create it for the first agreed term if the directory is writable.
- Before an edit, check the permissions and the Git status. When the file is read-only or holds uncommitted changes from outside the session, keep the agreed term in the chat.
- Propose an ADR when the decision is hard to reverse, its reasons are not obvious, and there was a choice between real alternatives. Create it after the user's separate consent: in the `docs/adr/` of the owning context, or in the root `docs/adr/` when the decision spans several contexts.
- In the final message, name the changed terms and files, the proposed and created ADRs, and the terms that could not be written.

## 3. Contracts

- **Input (Input/Brief):** an idea, plan or decision in the working directory.
- **Output (Output/Report):** the refined plan and the updated ADRs/glossary when needed.

## Source

[SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/grill-with-docs/SKILL.md)

## See also {#see-also}

- [/grilling](grilling.md): the interview rounds and the rules for decisions.
- [/grill-me](grill-me.md): an interview that does not edit domain documents.
- [/to-spec](to-spec.md): writing the agreed decision as a specification.
- [Glossary](../reference/glossary.md): short definitions of the harness terms.
