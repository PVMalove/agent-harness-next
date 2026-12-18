---
id: S32
title: C# — Strongly Typed IDs
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S32.cs.txt
    kind: code
implements:
  - A04
related:
  - C06
---
# C# — Strongly Typed IDs

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A04 · Domain Model](../architecture/A04-domain-model.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S02 · Domain Entities](S02-domain-entities.md)
- [S03 · Result Type](S03-result-type.md)

Different aggregate identifiers share a primitive
representation.

## Implementation Rules

1. Give each identity its own type.
2. Reject empty GUIDs at the creation boundary.
3. Configure provider conversion in infrastructure
   and preserve the same canonical value on round
   trip.

## Good Example

A customer ID and order ID may have identical bytes.
Their types keep a caller from passing the customer
key to an order lookup by accident.

[View C# example for S32](references/S32.cs.txt)

### Materializing an order key

#### Arrange

Choose a nonempty GUID and construct an OrderId through its factory.
Create a CustomerId with the same underlying value.
The order lookup takes OrderId as its only key parameter.

Register the converter in the infrastructure model configuration.
Create the database using the same provider as the service.
Inspect the column type and primary key constraint before inserting data.

#### Write and reload

1. Construct an order and attach the typed identifier.
2. Save the order and dispose the writing context.
3. Read the raw column through a parameterized provider command.
4. Load the order through a fresh context using the typed key.
5. Compare the reloaded key with the factory result by value.

A fresh context forces EF Core to execute the conversion from storage.
A tracked entity could return its original ID and hide a broken converter.

#### Inspect the outcome

The raw column contains the original GUID.
The reloaded OrderId compares equal to the factory result.
Use a second identifier when checking the generated SQL predicate.
The database should receive one parameter in the provider's native type.

### A04 · Distinguish input errors from corrupt state

Reject Guid.Empty before constructing the command.
Map the factory failure to a field error at the request boundary.
Skip the repository call when the identifier is invalid.

An empty GUID already stored in the database is a different failure.
The mapping in the example checks the factory result on materialization.
A failed conversion stops the read and identifies invalid persisted data.
Do not generate a replacement ID during a read.
Changing an identity would break references to the stored aggregate.

### Null and default values

The example uses a sealed record class with a private constructor.
Its default reference is null.
A required route or body field must reject a missing value before dispatch.
Enable nullable analysis and declare the key property as required in the model.

If a project uses a record struct, default construction can bypass a factory.
Check that path explicitly before accepting the primitive at a boundary.
Test both the missing field and the all-zero value on the wire.

## Anti-Pattern

Accepting order and customer keys as two positional Guid arguments.
A caller can swap the keys and still compile.
An implicit conversion back to Guid also weakens the type check.

## Verification

Run a provider integration test against the saved row and inspect the query.
Confirm that loading an unknown valid key gives a missing result.
Check that an invalid request fails before SQL execution.
Use a mapping test to reject a corrupt stored key.
Keep a compile-time fixture for the swapped-argument case if the project
already tests its public API signatures.
