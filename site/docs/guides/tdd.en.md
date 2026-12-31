# TDD

The test is written before the code. The cycle is short: a failing test, a minimal implementation, a
refactor. Every cycle ends with a green run, so the cause of a breakage is easy to find: it is the last
change.

The [`/tdd`](../skills/tdd.md) skill runs the cycle. [`/fast-implement`](fast-implement.md) and the
developer role in [`/implement`](implement.md) use it themselves.

## The cycle

1. **Red.** New behavior is described by a test at the agreed seam. The test must fail, and it must
   fail for the reason it was written for, not because of a typo in an import.
2. **Green.** Write exactly the implementation needed for the green test. Extra generality only gets
   in the way at this step.
3. **Refactor.** Behavior does not change, and the tests stay green. Refactoring lives here, not
   inside the red → green transition.

<figure class="ah-diagram">
  <div class="ah-diagram-bar">
    <figcaption>Red, Green, Refactor, and the return to a red test when it failed for the wrong reason.</figcaption>
    <button class="ah-diagram-expand" type="button" aria-haspopup="dialog">Expand</button>
    <a class="ah-diagram-open" href="../../assets/diagrams/tdd-cycle.html" target="_blank" rel="noopener">Open separately ↗</a>
  </div>
  <iframe class="ah-diagram-frame" data-theme-sync src="../../assets/diagrams/tdd-cycle.html" title="The TDD cycle" loading="lazy"></iframe>
</figure>

## Test rules

- **One behavior per test.** The test name names the behavior, not the method.
- **An agreed seam.** The test is written at a level the parties agreed on in advance: the service,
  not a private method; the public contract, not the internal structure.
- **An independent expectation.** The expected value comes from an external source (a specification,
  an example from the task, a manual calculation), not from the current implementation.
- **Deterministic clocks and RNG.** Time and randomness are injected, not read from the environment.
- **The same DBMS.** SQL and transactions are checked on the same DBMS as in production: the locking
  and data-type behavior of another DBMS proves nothing.
- **The test does not duplicate the design.** If a test breaks on any refactoring, it checks the
  implementation, not the behavior.

## The test-author role

A separate agent, [test-author](../agents/test-author.md), can write the test. It prepares one behavioral
red test and runs it through the isolated [runner](../hooks/run-test.md), but it does not change the
implementation: the [test-author-guard](../hooks/test-author-guard.md) hook forbids it to write outside
the test zone. The role is useful where the author of the code must not fit the expectation to their own
implementation. It is off by default; the [test-author settings](../getting-started/settings/test-author.md)
explain how to enable it.

The role does not replace `/tdd`: it removes from the implementing role the choice of the expected
behavior, and the red → green → refactor cycle stays the same.

## Strengthening tests against mutants {#mutation-hardening}

The code already works and the tests are green, but [mutation QA](mutation-qa.md) found a mistake that
they do not notice. The usual cycle does not fit here: on correct code a new test is green at once. So the
`mutation-hardening` mode checks the test twice. It must pass on the current code and fail on the mutant.

What to do depends on the mutant outcome:

| Outcome in the report | Mode | Action |
| --- | --- | --- |
| `survived`, and the mutant has tests in `candidate_tests` | `strengthen-existing` | Refine the assertion in the existing test or add a boundary case to it. Do not create a copy of the test. |
| `no_coverage`, or `survived` without such tests | `add-missing` | Write one new test. |

The rules are the same as for any test: the expected value comes from the requirement, not from the change
in the mutant. Existing checks must not be removed or weakened.

A run against the mutant confirms the result:

```bash
.claude/hooks/run-test.sh <test-id> --mutant-ref <file>:<mutant_fingerprint>
```

Copy the file and `mutant_fingerprint` from the mutant record in the report. Python and C# mutants are
supported; finding the mutant needs [backend orchestration](../backend-orchestration.md) to be installed.

| Answer | What it means |
| --- | --- |
| `killed_mutant` | The test passes on the code and fails on the mutant. The strengthening is proven. |
| `mutant_survived` | The test did not notice the mutant. The check is still weak. |
| `candidate_failed` | The test fails on the correct code. Fix the test; if the test is right, you have found a defect. |
| `mutant_timeout`, `mutant_error` | There is no proof: the run against the mutant gave no answer. |
| `refused` | The run did not take place. The `reason` field names the cause, for example `mutant_not_found` or `language_not_supported`. |

If the isolated runner is unavailable, the developer strengthens the test and reports that the killed
mutant is not proven. If the mutant does not change the behavior, no test for it exists: stop and pass the
rationale to a person. Only a person can confirm the [waiver](mutation-qa.md#waivers).

<span id="next"></span>

## See also {#see-also}

- [The tdd skill](../skills/tdd.md): the full text of the rules the agent follows.
- [Test-author settings](../getting-started/settings/test-author.md): how to give the tests to a separate agent.
- [Mutation QA](mutation-qa.md): how to learn which mistakes the tests miss.
- [Code review](code-review.md): what the review checks after the tests are green.
- [QA gate and Release Gate](qa-gate.md): the full run before the publication.
