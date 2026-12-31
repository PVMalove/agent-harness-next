# tdd — Test-driven development

Source: [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/tdd/SKILL.md).
In `engineering-suite` this first-party override replaces the vendor skill of the same name and sets the
shared test rules for the developer and the optional test author.

The skill runs the red → green → refactor cycle at an agreed public seam. One test proves one observable
behavior, so several steps and several assertions are allowed in it when they describe that behavior.
The expected value comes from a source independent of the production code: a literal, a reference fixture
with a recorded origin, or an independent oracle. Input variants are expressed through parameterization,
not through a conditional choice of the expectation in the test body.

Internal components and value objects stay real in the test. At an external boundary the skill
distinguishes a command from a query: for a command the test checks the contract it sends, for a query it
substitutes a stub with a ready response. The test replaces the clock and the source of randomness
deterministically at the boundary, and it checks SQL and transactions on the same DBMS as in production,
in an isolated environment. Refactor follows Green. Coverage is a signal, not a goal. The skill adds
flaky-test and seed policies only when the project already requires them.

When the developer closes a finding of [mutation QA](../guides/mutation-qa.md) (`mutation-finding`), the
skill switches to the `mutation-hardening` mode, whether or not the test author is enabled. The mode
changes tests only: Green is expected on the current candidate, and the mutant provides the Red evidence.
With `strengthen-existing` an existing test becomes stricter; with `add-missing` a test for the uncovered
behavior is added. Existing tests and assertions must not be removed or weakened.

The model invokes the skill when asked for TDD or test-first work. When the cause of a failure is still
unexplained, the skill description points to [`/diagnosing-bugs`](diagnosing-bugs.md).

The vendor version kept the examples and the substitution rules in separate `tests.md` and `mocking.md`.
In the first-party version the substitution rules are in `SKILL.md`, and the examples are in
[`examples.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/tdd/examples.md).

## Optional test author

The protocol has one source shared by `/tdd`, [`/fast-implement`](fast-implement.md) and `developer`:
`tdd/references/test-author.md`. Its main points:

In full [`/implement`](implement.md), the executor inherits runtime, model, and effort from the approved developer brief.
The short route selects the explicit [`test_author`](../getting-started/settings/test-author.md) profile from [`.harness/project.json`](../getting-started/settings/project.md). The shared check is
`python3 -I -B .harness/health/test_author.py preflight --repo <checkout>`; the full route adds
`--brief <brief path>` and runs the check in the worker's checkout. Only exactly `{"status":"ok"}` enables
the author. Missing or invalid settings, `runtime_unsupported`, and other refusals keep ordinary TDD with
the sanitized reason; no executor is substituted.

Protected adapters exist for `claude`, `codex`, `gemini`, and `antigravity`. For Claude Code the
[`.claude/hooks/test-author-preflight.sh`](../hooks/test-author-preflight.md) hook runs the preflight, and
the author works as a subagent under the guard. Codex, Gemini, and Antigravity propose one edit of a test
file: the launcher applies it in the allowed zone and runs the test in the isolated runner. Any other
runtime gets `runtime_unsupported` and keeps ordinary TDD.

The developer role alone defines the executor and the handoff of the full route:
`.harness/orchestration/roles/references/developer-test-author.md`; `tdd/references/test-author.md`
points to it instead of restating the route. The short route passes each prompt file to
`.harness/health/test_author.py run --repo . --prompt-file <path>`, so the project model and effort apply
even when the current session uses other settings. Details:
[test author guide](../agents/test-author.md).

When the preflight succeeds, call the subagent before every implementation step. Give it one behavior
requirement, one scenario, the agreed public seam, the public signatures, and the existing fixtures, but
not a proposed algorithm or an implementation snippet. The subagent writes exactly one test only in
`test_paths`, runs it through [`.claude/hooks/run-test.sh <test-id>`](../hooks/run-test.md), and briefly returns in English the
`status` (`red`, `needs_skeleton`, or `contract_gap`), the requirement, the inputs, the independent source
of the expectation, the test id, and, for `red`, the Red evidence: the runner JSON plus the failed
assertion, the expectation, and the actual result from the run's `log.txt`. The production code, the
skeleton, and the orchestration stay with the developer; the test author does not receive a manifest, a
dispatch, a brief/report, an approval, or the ledger lifecycle.

Check the expectation against the requirement before you implement, and do not weaken an accepted
expectation for the sake of Green; a justified contract change needs a new call and a new check. For `needs_skeleton`, write only types and signatures without logic
and repeat the call. A compile, import, fixture, or environment error does not count as Red, and a test
that is green at once does not count as a cycle. After three consecutive failed calls on one test, stop
and return a blocker. The full protocol is in `tdd/references/test-author.md`, and for the orchestration
developer role in `harness/orchestration/roles/references/developer-test-author.md`. The
`/fast-implement` short route runs the same protocol in one session: the seam there is the one the
developer agreed before the first test, not one taken from the architect brief, and an unavailable author
keeps the ordinary route with the reason stated.

`mattpocock-suite` continues to ship the unchanged
[vendor snapshot](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/tdd/SKILL.md).

## See also {#see-also}

- [The TDD guide](../guides/tdd.md): how to enable a separate test author and how the cycle runs.
- [Mutation QA](../guides/mutation-qa.md): how to enable the check of test strength and what to do with its result.
- [The run-test hook](../hooks/run-test.md): how to run one test and get a short result.
- [The test-author-guard hook](../hooks/test-author-guard.md): which edits of the test author are forbidden.
- [Test author settings](../getting-started/settings/test-author.md): the fields of the `test_author` profile and its check.
- [/diagnosing-bugs](diagnosing-bugs.md): finding the cause of a bug and the RCA phase.
