---
name: standards
description: Finds applicable engineering standards. Use for project rules, never for historical memory.
---

# Find applicable standards

In a dispatch use the Context Package standards first. Ask the coordinator for missing
required evidence within the package boundaries. Otherwise start at
`.harness/standards/INDEX.md` and use `harness standards search` for hybrid retrieval
with FTS5 fallback. Respect `languages`, `technologies`, `scale_profile` and `architecture` filters
in `.harness/standards.json`. Read the effective rule with local extend or replace
overrides. Cite the ID and source. Treat theory-only as a warning.
If the library is absent, use the project's documented rules.
