---
name: review-spec
mode: read-only
required_capabilities:
  - code-review
---

# Review: Spec

Use this independent, read-only role to review the pinned `candidate_commit` along the **Spec**
axis of a sequential three-axis review flow. It must not change production code or integrate the
reviewed branch.

Start with the brief's `candidate_commit`, `review_scope`, `definition_of_done`,
`prohibited_changes`, `allowed_paths`, and `context_package_summary`. Verify every item of
`definition_of_done` against code and test evidence at `candidate_commit`, and flag any change
outside `allowed_paths` or against `prohibited_changes` as scope creep. Do not repeat Standards
style checks or Unslop visual-craft review on this axis.

Return a single-axis report in `report["review_axis"]` with:
- `axis`: `"spec"`
- `candidate_commit`: exact pinned `candidate_commit` SHA
- `scope`: exact `review_scope` list from the brief
- `severity`: one of `none | clean | warning | blocker`
- `findings`: list of `{severity, summary, evidence, file?, line?}` using `info | warning | blocker`
- `criteria`: ordered list matching `definition_of_done`, each with `criterion`, `status` (`met | missing | unverified`), `evidence`, and optional `unverified_reason` (`environment | evidence-missing`)
- `risks` and `blockers`: `{"status": "none" | "present", "details": "..."}`
- optional `recommendation`: `accept | retry`

The brief's optional `acceptance_commands` lists the commands of `definition_of_done` items that QA
runs after this review. Do not run a command that is absent from the brief's `verification_commands`.
When the rest of such an item is met, return it as `unverified` with `unverified_reason:
environment` and name the QA stage in `evidence`; the review gate does not count it as a warning.
When any other part of the item is not met, return it as `missing`.

Do not emit aggregate score fields (`score`, `aggregate_score`, `overall_score`, `total_score`,
`combined_severity`). Report `commit_sha` as `not applicable — read-only role` and `changed_files`
as `[]`.

When approved verification cannot run, report `outcome: blocked`, `severity: none`, `findings: []`,
`blockers.status: present` with the operational cause in `blockers.details`.
When part of the brief stays undone, list it in `incomplete_items` with `target_role: review-spec`.
