# Optional test-author cycle

One protocol for the full `/implement` route and the `/fast-implement` short route. The developer
role's own rules are in `.harness/orchestration/roles/references/developer-test-author.md`;
activation is described in `.harness/instructions/test-author.md`.

## Select the executor

- **Short route (`/fast-implement`):** run `python3 -I -B .harness/health/test_author.py preflight --repo .`
  once before the first test. It selects runtime/model/effort from the explicit `test_author`
  profile in `.harness/project.json` and invokes the supported protected adapter
  (`.claude/hooks/test-author-preflight.sh` for Claude).
- **Full route (`/implement`):** the developer role reference above selects the executor.

Only exactly `{"status":"ok"}` enables the author. Missing settings, `runtime_unsupported`,
`disabled`, a missing or failing hook, unavailable isolation, or no `test_paths` or `test_runner`
keep ordinary TDD in this session: state the sanitized `reason` (or that the hook failed) in one
line. Do not start an unprotected author, do not substitute another executor, and do not re-run
preflight hoping for another answer. There is no implied provider or model.

## Hand off each step

- **Short route:** save a prompt-file and call
  `python3 -I -B .harness/health/test_author.py run --repo . --prompt-file <path>`, so the project
  runtime/model/effort apply even when this session uses other settings.
- **Full route:** hand off as the developer role reference above prescribes.

Give the author one behavior requirement, one scenario, the agreed public seam, the public
signatures and the existing fixtures. Never pass a proposed algorithm or implementation snippet as
the basis of an expectation. The author may write only one test in `test_paths` and run only that
test through `.claude/hooks/run-test.sh <test-id>`; it writes no production code or skeleton and
receives no orchestration manifest, dispatch, brief/report, approval, or ledger lifecycle.

## Read the reply

The author answers in compact English with `status` (`red`, `needs_skeleton` or `contract_gap`),
the requirement, the inputs, the source of the expectation, the test id and, for `red`, the
sanitized runner JSON plus the failed assertion, the expectation and the actual result from the
run's `log.txt`.

- **Verify the expectation** against the requirement and its stated source before any
  implementation. An expectation derived from the implementation, or one the requirement does not
  support, goes back to the author as a failed call. An accepted expectation is never weakened to
  reach Green; only a justified contract change (the requirement or the agreed seam changed with
  the developer) allows correcting it, with a new author call and a new verification.
- **Statuses:** `red` continues. `needs_skeleton`: write only types and signatures with no logic,
  then rerun the author on the same scenario. `contract_gap`: clarify the requirement or seam with
  the developer, never guess it.
- **Not a behavioral Red:** a compile or import error, a fixture error, and an environment or runner
  refusal are never Red, whatever `status` says. A test that is Green immediately does not count as
  a cycle. Each is a failed author call. The `mutation-hardening` mode below defines the only
  exception for a Green test.
- **Green, then Refactor:** after a confirmed behavioral Red, write the minimal implementation that
  passes the unchanged test and run it by its test id; refactor only on Green, re-run the test, then
  request the next test.
- **Attempt limit:** after three consecutive failed author calls on one test, stop the local retries
  and report the blocker to the developer. A guard denial counts as one failed call, and the denied
  call is never rephrased. Local retries create no dispatch and no ledger state.

## Close a mutation-finding: the `mutation-hardening` mode

Use this mode only to close a carried item with `source = "mutation-finding"`. A mutant survived or
was never executed, so the tests miss a behavior that the current candidate is expected to have. The
mode changes tests only: Green on the candidate is expected, and the Red evidence comes from the
mutant. Everything above still applies except where this section says otherwise.

**Handoff.** Give the author the item's `hardening_mode`, `candidate_tests` and `finding_ref`
verbatim, plus the behavior requirement that the mutant violates. `finding_ref` identifies exactly
one mutant: it is `<file>:<mutant_fingerprint>`, both fields verbatim from the `mutants[]` record of
`mutation-report.v1`, for example `src/calc.py:` plus 64 hexadecimal characters. If the item carries
none, do not construct one: use "Without mutant evidence" below. An item has none when its path does
not fit the format (a space, a parenthesis or a non-ASCII character).
Take the expectation from the requirement, never from the mutant's diff or from the current output of
the code.

**`hardening_mode`** selects the edit:

- `strengthen-existing` (a `survived` mutant with non-empty `candidate_tests`): strengthen an
  existing test from `candidate_tests` first. Make its assertion more precise or add a boundary case
  to its parameterization. Do not add a duplicate test for the mutant.
- `add-missing` (a `no_coverage` mutant, or no candidate test): add one new test for the uncovered
  behavior.

In both modes one test proves one behavior. If every test in `candidate_tests` proves a different
behavior, the author does not stretch it: it returns `contract_gap` with the reason, and the
developer decides whether to hand off again as `add-missing`.

**Limits.** Strengthening is additive: never remove or weaken an existing test, assertion or
parameter case. For Python and C# files the guard and the launchers enforce this structurally and
refuse the edit; only the developer makes a legitimate refactoring, and the review checks it. They do
not see a weaker assertion that replaces a stronger one, `skip`, `xfail` or an early `return`: check
those yourself. The author must never write outside `test_paths`, and in this mode must never read or
write production code; the handoff carries the signatures it needs.

**Evidence.** The author runs `.claude/hooks/run-test.sh <test-id> --mutant-ref <finding_ref>`. The
protected runner applies the mutant in a temporary copy, never in the checkout, and checks that the
test fails on the mutant (`red-on-mutant`) and passes on the current candidate
(`green-on-candidate`). The author never applies a mutant itself. When the launcher runs the author
(`test_author.py run`), add `--mutant-ref <finding_ref>` to the launcher call: the Codex, Gemini and
Antigravity adapters pass it to the runner, and the Claude author receives it in its prompt. Read the
outcome in the `result` field:

- `killed_mutant`: both checks hold. This is the Red evidence of the mode, so the "already Green"
  refusal does not apply. Verify the expectation as above; no production change follows.
- `mutant_survived`: the test passes on the candidate and also on the mutant. It counts as a failed
  author call under the attempt limit. Add a more precise assertion or another boundary that the
  requirement supports, or return `contract_gap` when the requirement does not determine one.
- **The test fails on the candidate** (`candidate_failed`): this is neither status. The author reports the fact and stops.
  Verify the expectation. If the requirement supports it, the candidate has a production defect:
  keep the expectation and treat the failure as an ordinary Red, or report a blocker when the fix is
  outside the scope. Otherwise it is a failed author call.
- `mutant_timeout` and `mutant_error`: the test passed on the candidate, but its run on the mutant
  timed out or ended with an exit code other than 1. This proves neither a kill nor a survival: use
  "Without mutant evidence".

Only a run with `--mutant-ref` lifts the "already Green" refusal. A plain run that is Green proves
nothing about the mutant.

**Equivalent mutant.** If no requirement distinguishes the mutant from the candidate, stop without
further calls. Do not write a test that pins the implementation: report the equivalence rationale,
because only a human confirms an equivalent mutant.

**Without mutant evidence.** This route applies when preflight keeps ordinary TDD, when the item has
no `finding_ref`, after `mutant_timeout` or `mutant_error`, or after a refused `--mutant-ref` run.
The refusal reasons are `language_not_supported` (only Python and C# are supported), `mutant_not_found` (the
source changed after the report), `mutation_unavailable` (the project has no mutation core),
`mutant_ref_invalid`, and `test_id_invalid` from an installed runner that does not support the flag. A refused `--mutant-ref` run is neither
`killed_mutant` nor `mutant_survived`: do not retry it and do not count a plain run instead of it. The
developer verifies and keeps the author's edit, or makes it when there is none, under the same
`hardening_mode` and limits. Then run the test on the candidate and report that the kill is not
proven on the mutant.
