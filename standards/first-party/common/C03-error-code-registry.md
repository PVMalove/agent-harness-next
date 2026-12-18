---
id: C03
title: Error Code Registry
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A06
  - A07
---
# Error Code Registry

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A06 · Result and Errors](../architecture/A06-result-and-errors.md)
- [A07 · HTTP Contract](../architecture/A07-http-contract.md)

A domain or application rejection crosses a service boundary.

## Implementation Rules

1. Define each code once with the owning feature.
2. Use stable snake_case, a category, safe description, optional field,
   public mapping and recovery action.
3. A localized message must never drive branching.
4. Preserve codes until all supported clients migrate.

## Good Example

Inventory owns stock_exhausted.
A 409 response tells the client to refresh available stock before
resubmitting.

```yaml
stock_exhausted:
  owner: inventory
  status: 409
  recovery: refresh_stock
```

### Renaming an error description

#### Arrange

Register a stable code for a quantity rejection and
record its owning operation, public field and expected
transport status.
Save a representative response before editing the
catalog.

#### Exercise the boundary

Translate the message and repeat the request through
each exposed transport.
Try adding a second entry with the same code but a
different meaning.

#### Inspect the outcome

The existing client still selects the quantity field
and the correct recovery action.
Reject the duplicate entry during review.
If the recovery action changes, assign a separate code
and document compatibility for existing consumers.

### A06 · Result and Errors

A repeat that the contract defines as idempotent can return the original
ID or a successful unchanged flag.
A conflicting reuse of a key returns a typed rejection.
A lost response leaves the outcome unknown.

Pass a successful false value through the adapter.
Verify it is not classified as a failure.
Change the display language and verify the machine code stays stable.

### A07 · HTTP Contract

The .NET domain mapper maps Validation and Problem to 400.
A FastAPI DTO validation response uses 422.
Do not change a public status to match another language profile.
Use 401 for missing authentication, 403 for forbidden access, 404 for
absence and 409 for conflicting state.

Exercise accepted, rejected and empty responses.
Check a continuation cursor only appears on a paginated result.
A queued operation returns 202 and a status location.

## Anti-Pattern

The client compares a translated exception message with an English
string.

## Verification

Enumerate exported errors and fail on duplicate meanings or unregistered
codes.
Confirm a translated description and a log redaction leave the code
unchanged.
