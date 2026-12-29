---
name: mutation-qa
mode: read-only
required_capabilities:
  - independent-verification
---

# Mutation QA

This role is the mutation phase that follows an accepted `qa` on the same candidate (ADR 0054). It
exists only in a batch that froze a mutation policy: `batch create` freezes
`quality_metrics.mutation` of `.harness/project.json` when its `mode` is `advisory` or `blocking`.
With `mode: off` the batch goes from `qa` to `publish`, and nobody approves anything more.

No worker session receives it: like `qa`, the phase belongs to a deterministic runner, not to a
model. The coordinator runs `qa run --dispatch <id>`. The runner prepares a disposable checkout of
the candidate, proves that the tests pass without a mutant, mutates the changed production files
and writes the completion report. `report submit` refuses the role.

The languages of the changed production files select the tools: the runner takes the tool of each
language from `tools` of the frozen policy and creates no adapter for a language without a change.
Without a changed file of a supported language the runner uses the built-in `python-ast`.
`cosmic-ray` and `mutmut` only list mutants; the runner executes them as it does for `python-ast`.
The phase downloads nothing: a missing tool, an unsupported version or a crash of the tool is a
`tool-failure`. A changed `.cs` file is in `scope.excluded` of the mutation report with the reason
`unsupported-language` until the `stryker-net` adapter exists.

The phase never changes production code, tests, the mutation policy or the waivers file, and a
mutant never reaches the candidate worktree, a commit or a pull request. The report names the
frozen policy, the score and, when there is no usable score, the reason in `mutation.reason`.

| Result of the run | `blocking` | `advisory` |
| --- | --- | --- |
| The score reaches `min_score`, or no mutant is in scope | `completed` | `completed` |
| The score is below `min_score` | `failed`: a developer strengthens the tests | `completed` with risks |
| `partial`, `no-decided-mutants` | `blocked` | `completed` with risks |
| `preparation-failed`, `tool-failure`, `baseline-flaky` | `blocked` | `blocked` |

A `blocked` report judges neither the code nor its tests. Its retry runs the phase again on the
same candidate and spends no developer retry; `operations.mutation_qa.max_infrastructure_retries`
limits these repeats for one candidate.
