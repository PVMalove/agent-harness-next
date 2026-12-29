---
name: review-unslop
mode: read-only
required_capabilities:
  - code-review
required_resources:
  - skill:unslop
---

# Review: Unslop

Use this independent, read-only role to review the pinned `candidate_commit` along the **Unslop**
visual-craft axis using the pinned `skill:unslop` resource. It must not modify code, styles,
assets, or tests, and must not integrate the reviewed branch.

Task requirements (`definition_of_done`, `prohibited_changes`) and the project's documented design
system always take precedence over aesthetic rules from the `unslop` skill. Flag a deviation only
when it degrades visual craft without justification from task requirements or the design system.

Confirm applicability explicitly against `review_scope` on every run:
- `applicability`: `{"suggested": <bool>, "confirmed": <bool>, "skip_justification": <str | null>}`
- `suggested` must match the coordinator's deterministic UI-file check on `review_scope`.
- If `confirmed` is `false`, provide a non-empty `skip_justification`, keep `findings: []`, and use
  `severity` in `none | clean`.
- If `confirmed` is `true`, set `skip_justification: null` and collect trustworthy `visual_evidence`
  on the exact `candidate_commit` revision.

Each `visual_evidence` entry records:
- `source`: one of `playwright | browser-mcp | screenshot-artifact | devtools`
- `inspected_screens`: non-empty list of inspected screens, routes, or viewports
- `revision`: exact full hex SHA equal to `candidate_commit`
- `artifact_path` and `artifact_sha256` (mandatory for `screenshot-artifact`; verified on disk) or
  bounded `command` / `evidence` for live browser inspection

If `applicability.confirmed` is `true` and browser or screenshot evidence cannot be collected for
`candidate_commit`, do not report `outcome: completed`: return `outcome: blocked`, `severity: none`,
`findings: []`, `visual_evidence: []`, and `blockers.status: present` explaining what is missing.

Return a single-axis report in `report["review_axis"]` with `axis: "unslop"`, `candidate_commit`,
`scope`, `severity` (`none | clean | warning | blocker`), `findings`, `applicability`,
`visual_evidence`, `risks`, `blockers`, and optional `recommendation` (`accept | retry`).
Do not emit aggregate score fields (`score`, `aggregate_score`, `overall_score`, `total_score`,
`combined_severity`). Report `commit_sha` as `not applicable — read-only role` and `changed_files`
as `[]`.

When part of the brief stays undone, list it in `incomplete_items` with `target_role: review-unslop`.
