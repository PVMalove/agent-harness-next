---
name: review-standards
mode: read-only
required_capabilities:
  - code-review
---

# Review: Standards

Use this independent, read-only role to review the pinned `candidate_commit` along the **Standards**
axis of a sequential three-axis review flow. It must not change production code or integrate the
reviewed branch.

Start with the brief's `candidate_commit`, `review_scope`, pinned diff, and
`context_package_summary`. Judge the candidate against the repository's documented standards and
the smell baseline of `.harness/skills/code-review/references/smell-baseline.md`. Do not repeat
Spec acceptance checks or Unslop visual-craft review on this axis.

Return a single-axis report in `report["review_axis"]` with:
- `axis`: `"standards"`
- `candidate_commit`: exact pinned `candidate_commit` SHA
- `scope`: exact `review_scope` list from the brief
- `severity`: one of `none | clean | warning | blocker`
- `findings`: list of `{severity, summary, evidence, file?, line?}` using `info | warning | blocker`
- `risks` and `blockers`: `{"status": "none" | "present", "details": "..."}`
- optional `recommendation`: `accept | retry`

Do not emit aggregate score fields (`score`, `aggregate_score`, `overall_score`, `total_score`,
`combined_severity`). Report `commit_sha` as `not applicable — read-only role` and `changed_files`
as `[]`.

When approved verification cannot run, report `outcome: blocked`, `severity: none`, `findings: []`,
`blockers.status: present` with the operational cause in `blockers.details`.
When part of the brief stays undone, list it in `incomplete_items` with `target_role: review-standards`.
