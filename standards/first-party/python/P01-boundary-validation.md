---
id: P01-boundary-validation
title: Python Boundary Validation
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
implements:
  - A01-service-boundaries
---
# Python Boundary Validation

## Scope

This standard applies to Python modules that parse external JSON, YAML, CLI, or HTTP inputs.
Developers must validate untrusted data at the module boundary before building domain objects.
This document excludes web framework routing and serialization benchmarks.

## Implementation Rules

1. A parser must validate raw input types and allowed keys before constructing frozen dataclasses.
2. A validator must reject unknown fields and report all schema errors in one pass.
3. A boundary loader must not coerce booleans as integers or silently ignore malformed values.
4. When an optional configuration file is absent, the loader may return an explicit default dataclass.

## Good Example

```python
@dataclass(frozen=True)
class LimitConfig:
    max_items: int = 100


def parse_limit(raw: dict[str, object]) -> LimitConfig:
    value = raw.get("max_items", 100)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError("max_items must be an integer >= 1")
    return LimitConfig(max_items=value)
```

## Anti-Pattern

```python
def parse_limit(raw: dict[str, object]) -> int:
    return int(str(raw.get("max_items", 100)))
```

## Verification

- Unit tests cover valid payloads, missing defaults, unknown keys, and boolean-as-int rejection.
- Static checks (`mypy` and `ruff`) pass with zero errors.
