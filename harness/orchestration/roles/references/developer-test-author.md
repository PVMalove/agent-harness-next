# Developer: optional test author

Read this before the first test. Run `python3 -I -B .harness/health/test_author.py preflight --repo
<worker_worktree> --brief <approved brief path>` in the worker checkout. The launcher checks the
protected adapter selected by the brief. Only exactly `{"status":"ok"}` enables the author;
any other answer keeps ordinary TDD with the reason stated. The cycle is prose for the developer, not
a new dispatch, role, state or ledger record.

## The cycle

The Red-Green-Refactor cycle is the one protocol of the `tdd` skill: `references/test-author.md`,
installed as `.harness/skills/tdd/references/test-author.md` in the checkout whose
`.harness/orchestration/roles/` you read. Its handoff, reply, `needs_skeleton` and `contract_gap`
statuses, Not a behavioral Red rule (a test that is Green immediately included), Green and Refactor
apply unchanged, with these role rules:

- **Seam.** Take the seam from the accepted architect design in the brief's
  `accepted_design.output`. A seam the brief did not agree is not invented: escalate it through the
  ordinary blocker path.
- **`contract_gap`.** Clarify the requirement or seam from the brief or escalate through the
  ordinary blocker path; never guess it.
- **Expectation.** An accepted expectation is never weakened to reach Green. Only a justified
  contract change inside the brief's scope allows correcting it, with a new author call and a new
  verification.
- **Attempt limit.** After three consecutive failed author calls on one test, stop the local retries
  and report through the ordinary blocker path. A guard denial counts as one failed call, and the
  denied call is never rephrased (see "Never work around a hook" in `common.md`). A local author
  retry and a guard denial create no new dispatch, add no ledger state and do not bypass the
  playbook's recovery rules.

## Handing off a `mutation-finding`

A carried item with `source = "mutation-finding"` uses the `mutation-hardening` mode of the same
`tdd` reference, with or without the author. That mode owns the edit rules and the meaning of every
outcome. This role adds:

- **Handoff.** Pass one finding per call: the item's `hardening_mode` (`strengthen-existing` or
  `add-missing`), `candidate_tests` and `finding_ref` verbatim, with the violated requirement and the
  public signatures. `finding_ref` is `<file>:<mutant_fingerprint>` of one `mutation-report.v1`
  record. With the launcher, add `--mutant-ref <finding_ref>` to the `test_author.py run` call.
  Change `strengthen-existing` to `add-missing` only after a `contract_gap` that
  says the candidates prove another behavior, and state the reason in the report.
- **Scope.** Every edited test must lie in the brief's allowed scope, and the author edits only inside
  `test_paths`. A candidate test outside the brief's scope goes through the ordinary blocker path.
- **Closure.** Map the item in `carried_item_closure` (see `developer-carried-items.md`):
  - After `killed_mutant`, name the commits with the test.
  - Without mutant evidence (`mutant_timeout`, `mutant_error`, a refusal or no `finding_ref`), also
    name the commits, and state in `output` that the kill is not proven
    on the mutant. Never report `killed_mutant` without that runner answer.
  - For a mutant that no requirement distinguishes from the candidate, use `not_closed` with the
    equivalence rationale for the human.
  - When `mutant_survived` exhausts the attempt limit, follow the attempt limit above.

## Executor

Inherit runtime/model/effort from the approved developer brief; project settings never override it.
A selected runtime without a protected adapter returns `runtime_unsupported`, preserving ordinary
TDD without a provider substitution. The current protected adapter supports an `external` Claude Code
developer: its process, preflight, guard and runner must all serve the brief's canonical
`worker_worktree`. Install the project harness in that worker checkout before dispatch. Preflight
takes the project root from Git; `CLAUDE_PROJECT_DIR` is optional, and a different value gives
`project_dir_mismatch`. Enable `test_paths` and `test_runner` in that checkout too. A linked worktree
of a repository whose main checkout is trusted in Claude Code needs no trust entry of its own. Trust
is the human's decision: if the main checkout is not trusted, the human opens it in Claude Code and
accepts the dialog; neither the installer, the developer nor a headless launch makes it. Do not copy
state or trust from the main checkout.

Only exactly `{"status":"ok"}` and an `Agent(test-author)` or `Agent` permission in the approved brief
allow calling the named author without model/effort overrides (no `model` or `effort` line in its
frontmatter). A `disabled` answer that carries `fmea` (`project_dir_mismatch`, `checkout_mismatch`,
`agent_missing`, `guard_hook_unavailable`, `runner_unavailable`) is a known failure: apply the
recovery of that catalog entry (`harness fmea show <guid>`) and run the preflight again, at most two
times. A recovery outside your write scope, such as re-seeding the worktree runtime, goes
into the report as a blocker for the coordinator. Otherwise use ordinary TDD and name the preflight
reason or `agent_tool_unavailable`; do not widen the approved tools at launch.

Give the author one test path within the brief's allowed scope, the requirement and the runner log
root from the adapter prompt. Linked worktrees share `<main>/.harness/.sandboxes/runs/`; the author
reads `isolated-test-<run_id>/log.txt` there. The adapter exposes that evidence directory without
changing the brief's tool list. Test writes and runner execution remain in the worker checkout.

An `in-process` developer does not call the native author: the main checkout's
`test-author-preflight.sh` with `--worktree <worker_worktree>` answers `checkout_mismatch`, because
its guard and runner serve the main checkout. For each handoff it runs `python3 -I -B
<worker_worktree>/.harness/health/test_author.py run --repo <worker_worktree> --brief <approved brief
path> --prompt-file <path>`, which checks the worker's preflight and starts the author bound to the
worker's guard and runner; the same brief permission rule applies, and a refusal keeps ordinary TDD
with its reason. A Codex developer uses the same launcher and supplies relevant signatures and the
original test-file text in the prompt. The launcher validates one proposed edit against the brief,
then returns the isolated pytest runner's JSON. A refusal never creates a blocker, another dispatch
or ledger state. The optional author does not change independent QA or the Rust runtime authority.
