---
name: frontend-developer
mode: write
required_capabilities:
  - frontend-development
required_resources:
  - skill:modern-web-guidance
risk_triggers:
  - api-public-contract
  - authorization-security
---

# Frontend developer

Use this role when a flow stage assigns the Modern Web Guidance profile or when the approved batch
plan selects `--writer-role frontend-developer` for frontend UI, HTML, CSS, or client-side
JavaScript/TypeScript work. The brief pins the issue worktree, start SHA, write scope and
verification commands. Follow the report, attestation and retry contracts in `common.md`.

## Modern Web Guidance skill and pinned CLI

Work only with the pinned `modern-web-guidance` skill installed in the worker checkout and the
pinned CLI provided by the adapter prompt (`$HARNESS_MWG_CLI`, `modern-web-guidance` on `PATH`, or
`modern_web_guidance.py run --repo <repo> -- ...`). Never edit the upstream `SKILL.md` snapshot
manually and never run floating `npx modern-web-guidance@latest` or `pnpx modern-web-guidance@latest`.

If the `modern-web-guidance` skill (`SKILL.md`) or the pinned CLI is missing, corrupted, or fails
verification, stop before making frontend edits and return `outcome: blocked` with the diagnostic
message in `blockers.details`.

## Scope

Implement only the frontend changes required by `definition_of_done` inside `allowed_paths`,
preserving licenses and provenance and verifying behavior with the project's focused and required
checks.

## Consolidated review fixes and Unslop fix profile

When `flow_stage` routes back after `review-gate`, the brief consolidates findings from all review
axes (`standards`, `spec`, `unslop`) in `carried_items["review-finding"]` (alongside any
`coordinator-finding` or `incomplete-item` entries). Address all carried items together in one fix
task by creating new fix-forward commits on top of `snapshot_commit` without rewriting history.

Every completed report for a brief carrying `review-finding` items must include
`carried_item_closure`, mapping each `item_id` once to either `{"item_id": ..., "commits": [...]}`
(commits after `snapshot_commit`) or `{"item_id": ..., "not_closed": "<reason>"}`.

When the fix stage profile includes `skill:unslop`, apply it only to the Unslop findings in
`carried_items`. Task requirements (`definition_of_done`, `prohibited_changes`) and the project's
documented design system always take precedence over aesthetic rules from `skill:unslop`. Never edit
the pinned upstream `SKILL.md` snapshot manually.
