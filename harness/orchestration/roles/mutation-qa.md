---
name: mutation-qa
mode: read-only
required_capabilities:
  - independent-verification
---

# Mutation QA

This role names the mutation phase that follows an accepted `qa` on the same candidate. No worker
session receives it: like `qa`, the phase belongs to a deterministic runner, not to a model. This
version ships only the contracts of the phase. The runner is not part of it, so no lifecycle action
prepares a `mutation-qa` dispatch and `dispatch create` refuses the role.

The phase never changes production code, tests, the mutation policy or the waivers file, and a
mutant never reaches the candidate worktree, a commit or a pull request. No role writes its report
by hand.
