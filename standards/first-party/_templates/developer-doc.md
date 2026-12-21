---
id: P00-template
title: Python Developer Standard Template
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: agent-harness-next
    path: harness/standards/config.py
    kind: code
---
# Python Developer Standard Template

## Scope

This standard applies to Python modules maintained in the target repository.
Developers and reviewers must use this template when authoring concrete Python implementation standards under `python/`.
This document covers explicit input validation at module boundaries and excludes framework-specific routing.

## Implementation Rules

1. The module must validate untrusted configuration data at the boundary before constructing domain objects.
2. The validator must collect all schema problems in one pass and return immutable domain models on success.
3. The module must not use bare `dict` mutations or silent fallback values when a configuration file is malformed.
4. When a configuration file is absent, the loader may return a documented safe default object.
5. Every standard with `maturity: example` or `maturity: reference` must list at least one valid `evidence` entry.

## Good Example

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class BudgetConfig:
    max_tokens: int = 4000


def parse_budget(raw: dict[str, object]) -> BudgetConfig:
    value = raw.get("max_tokens", 4000)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError("max_tokens must be an integer >= 1")
    return BudgetConfig(max_tokens=value)
```

## Anti-Pattern

```python
def parse_budget(raw: dict[str, object]) -> int:
    # Rejects nothing: booleans, negatives, and typos silently pass through.
    return int(str(raw.get("max_tokens", 4000)))
```

## Verification

- Run focused unit tests covering valid inputs, missing-file defaults, and malformed boundary values.
- Run strict static type checking (`mypy`) and linting (`ruff`) with zero errors.
- Confirm that the document passes `validate_document_file` with zero errors and stays at or below 120 lines.
