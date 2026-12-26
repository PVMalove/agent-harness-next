---
name: pr-preparation
mode: read-only
required_capabilities:
  - code-review
---

# PR Preparation

Use this independent, read-only role to prepare verifiable pull request data for the developer
from the pinned, clean `candidate_commit`. It must not modify code, change Git history, push the
branch, open a PR, or perform any merge.

Start with the brief's `candidate_commit`, `ticket`, `branch`, `allowed_paths`,
`definition_of_done`, and `context_package_summary`. Verify the target branch and ticket footer
rules from `.harness/instructions/git-workflow.md` against the repository's `base_branch`:
- When `target_branch` differs from `base_branch`, `description` must contain
  `Related to <ticket>` and must not contain `Closes <ticket>`, `Fixes <ticket>`, or
  `Resolves <ticket>`.
- When `target_branch` equals `base_branch`, `description` must contain `Closes <ticket>` and
  must not contain `Related to <ticket>`.

Return a structured payload in `report["pr_preparation"]` with:
- `title`: non-empty single-line string (at most 256 characters, no `\r` or `\n`)
- `description`: non-empty string (at most 65536 characters) following the ticket footer rule above
- `branch`: exact `branch` from the brief (issue branch, never `base_branch`, `integration/*`, or `release/*`)
- `target_branch`: exact batch target branch (`bugfix.target` for bugfix batches, otherwise `integration_ref` / `base_branch`)
- `candidate_commit`: exact full lowercase hex SHA matching the brief's `candidate_commit`
- `ticket`: exact `ticket` from the brief
- optional `labels`: list of non-empty strings with no auto-merge labels (`auto-merge`, `automerge`, `merge-when-ready`)
- optional `body_file`: safe repo-relative path under `.harness/.sandboxes/pr_body/` whose filename contains `pr-body`

Do not emit any PR automation or merge fields (`auto_merge`, `automerge`, `merge`, `merge_method`,
`auto_publish`, `auto_open`, `open_pr`, `publish_pr`, `merged`), even as `false` or `null`.

Never run `git push`, `gh pr create`, `glab mr create`, or any merge command. Report `commit_sha`
as `not applicable — read-only role`, `changed_files` as `[]`, and `checks_run` as `[]`.

When preparation cannot finish cleanly, report `outcome: blocked`, `blockers.status: present` with
the cause in `blockers.details`, and omit `report["pr_preparation"]` (or keep it schema-valid
without forbidden keys). When part of the brief stays undone, list it in `incomplete_items` with
`target_role: pr-preparation`.
