---
id: A00-template
title: Architecture Standard Template
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: theory-only
evidence: []
---
# Architecture Standard Template

## Scope

This standard applies to service design, module boundaries, and review decisions across the target repository.
Architects and reviewers must apply this template when authoring new architecture standards under `architecture/`.
This document excludes language-specific implementation details and runtime-specific tuning.

## Normative Rules

1. The author must state one verifiable requirement in each sentence.
2. The author must use active voice and name the responsible component or role.
3. The author must use `must` for obligations, `must not` for prohibitions, and `may` for optional choices.
4. When a rule depends on a precondition, the author must place that condition before the action.
5. Each architecture standard must stay at or below 120 lines to keep context cost bounded.

## Boundary Constraints

- A standard under `architecture/` must declare `languages: [any]` and must not require a single language runtime.
- A local project overlay must not modify supplied architecture files in place; the project must add an overlay under `.harness/standards/local/`.
- When a project adds an exception in `.harness/standards/local/`, the exception must reference a project ADR.

## Trade-offs

- Strict sentence structure and a 120-line cap reduce narrative background, but they keep review criteria unambiguous and fast to verify.
- Separating architectural theory (`architecture/`) from language rules (`python/`, `csharp/`) adds cross-references via `implements`, but prevents duplicating domain invariants per language.

## Verification Signals

- The reviewer verifies that every normative statement maps to a concrete design artifact, interface boundary, or ADR.
- The standards validator passes with zero errors for the document frontmatter, references, and line count.
- Downstream implementation standards declare `implements: [<architecture-id>]` when they refine these rules.

## Anti-Patterns

- Writing vague advice such as "services should try to stay decoupled" without a verifiable boundary rule.
- Mixing language-specific library syntax into an `architecture/` document instead of placing it under `python/` or `csharp/`.
- Omitting trade-offs or verification signals, which leaves code review unable to enforce the rule objectively.
