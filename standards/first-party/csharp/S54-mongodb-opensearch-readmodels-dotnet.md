---
id: S54
title: C# — MongoDB and OpenSearch Read Models
audience: [developer, code-review]
languages: [csharp]
technologies: [mongodb, opensearch]
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S54.cs.txt
    kind: code
implements: [A65, A46]
related: [C06]
---
# C# — MongoDB and OpenSearch Read Models

## Scope

A .NET projection targets MongoDB and OpenSearch.

## Implementation Rules

1. Use majority write concern for confirmed views.
2. Guard updates by source revision and reconcile E11000 with the current revision.
3. Switch search aliases only after the rebuild reaches its watermark.

## Good Example

[View C# example for S54](references/S54.cs.txt)

## Anti-Pattern

Treating every duplicate key as success or switching an alias before the new index catches up.

## Verification

For an existing view replay revisions 8, 6 and 8. Confirm revision 8 remains. Test the separate insert race and return 503 when freshness is mandatory and unknown.
