# Mutation QA

Mutation QA checks the tests, not the code. A green run says that the tests passed, but not whether
they would notice a mistake. So the harness puts small mistakes, **mutants**, into the changed files
(for example, `<` instead of `<=`) and runs the tests against each one. If a test fails, the mutant is
killed. If every test passes, you see the exact line where a mistake would go unnoticed.

The phase works in [backend orchestration](../backend-orchestration.md) and is off by default.

## Enable it {#enable}

1. Add the policy to `.harness/project.json`. Start with `advisory`: it shows the result and does not
   stop the work because of weak tests.

    ```json
    {
      "quality_metrics": {
        "mutation": {"mode": "advisory"}
      }
    }
    ```

2. Check that the project environment (`.harness/.venv`, if there is one) has `pytest`, `pytest-cov`
   and `coverage`.
3. Check the fields with [`harness health`](../reference/cli.md#health): it reports an unknown field or an
   out-of-range value as an error.
4. Start a ticket with [`/implement`](implement.md). The policy takes effect in the new batch.

`batch create` freezes the policy together with its default values. A later edit of `project.json`
therefore does not change an existing batch.

## Modes {#modes}

| `mode` | What happens |
| --- | --- |
| `off` | There is no phase. This is the default. |
| `advisory` | The phase runs; a low score goes to the report risks and does not hold the publication. A phase that could not work still holds it: the tests fail without a mutant, the tool broke, or the environment was not prepared. |
| `blocking` | The publication is closed while the score is below the threshold or could not be obtained. |

## Policy fields {#fields}

Every field except `mode` is optional. The full table with value ranges is on the
[project.json](../getting-started/settings/project.md) page.

| Field | Default | When to change it |
| --- | --- | --- |
| `min_score` | `0.7` | The score threshold from 0 to 1. Look at the `advisory` scores first. |
| `max_mutants` | `60` | How many mutants one phase runs. More mutants give a more accurate score and a longer run. |
| `stage_timeout_seconds` | `300` | The limit of the whole phase. Raise it when the report comes with the reason `partial`. |
| `per_mutant_timeout_min_seconds`, `per_mutant_timeout_multiplier`, `per_mutant_timeout_cap_seconds` | `5`, `3.0`, `30` | The limit of one mutant: the duration of the run without a mutant times `multiplier`, but not less than `min` and not more than `cap`. |
| `baseline_runs` | `1` | How many times to run the tests without mutants. A value above 1 helps to notice unstable tests. |
| `categories` | all four | Which [kinds of mistakes](#categories) to make. |
| `tools` | `python-ast` for Python | Which [tool](#adapters) creates the mutants. |
| `exclude_paths` | empty | Which files to skip, for example generated code. |
| `local_cache_enabled` | `true` | Allows the [cache](#cache) in `advisory` mode. |
| `waivers_path` | `.harness/mutation-waivers.json` | The [waivers](#waivers) file. |

The lease, the number of retries after an environment failure and other parameters of the operation
itself are set in `operations.mutation_qa` on the
[Access policy](../getting-started/settings/orchestration/access.md#mutation-qa) page.

## When the phase runs {#order}

The order is: accepted [QA](orchestration/qa.md) → `mutation-qa` → publication. All three steps refer to
one candidate, that is, one commit. When the developer fixes the tests, a new candidate appears, and it
goes through QA and the mutation phase again.

The coordinator starts the phase; you do not start it by hand. It creates a dispatch with the
`mutation-qa` role and calls `qa run`. No model takes part in this phase: a program computes the result,
and nobody can submit a report in its place. A publication without the accepted phase of the same
candidate is refused.

In your own flow you add the `mutation-qa` stage yourself; see
[Mutation QA in a flow](flow/mutation-qa.md).

## What happens inside {#run}

1. The harness creates a disposable clean checkout of the candidate and prepares the environment there
   with the `qa_preparation` commands.
2. It finds the changed files. A file is checked as a whole, not only its changed lines. Deleted files,
   configuration, tests, fixtures, paths from `exclude_paths` and files in an unsupported language are
   not checked, and the report names the reason for each one.
3. It selects the tests linked to the change through imports, and the changed tests. If the link cannot
   be determined, the whole suite runs.
4. The tests run without mutants. This tells the harness their duration and which lines each test
   executes.
5. Mutants are applied one at a time. Only the tests that execute the changed line run against each one,
   and then the file is restored.

Mutants exist only in the disposable checkout. They never reach the working tree, a commit or a pull
request.

## Tools by language {#adapters}

The tool is chosen from the `tools` field by the language of the changed files.

| Language | Value | Notes |
| --- | --- | --- |
| Python | `python-ast` | Built in; needs no separate installation. |
| Python | `cosmic-ray` | Needs version `>=8.8,<9` in the project environment. |
| Python | `mutmut` | Needs version `>=3.8,<4` in the project environment. Creates no `error-handling` mutants. Not available on Windows. |
| C# | `stryker-net` | The value is accepted, but the phase does not create C# mutants yet. `.cs` files appear in the report as unsupported and do not affect the score. |

`cosmic-ray` and `mutmut` only propose the list of mutants. The harness itself does the sampling, the
test runs, the time limits and the scoring, so the report has the same structure for every tool. The
harness downloads nothing: when a tool is missing or its version does not fit, the phase ends with the
reason `tool-failure`.

## Mutant categories and sampling {#categories}

| Category | Example change |
| --- | --- |
| `comparison-boundary` | `<` becomes `<=`, `>` becomes `>=` |
| `boolean-guard` | a condition is negated, `and` becomes `or` |
| `return-value` | `return True` becomes `return False`, a value is replaced with `None` |
| `error-handling` | a `raise` disappears, an `except` handler re-raises the error |

When there are more mutants than `max_mutants`, the harness takes them from each category in turn, so
that one frequent category does not push out the others. The choice is not random: it is the same for the
same code and policy. The report shows how many mutants were found, selected and executed.

## Score and threshold {#score}

`score = killed / (killed + survived + no_coverage)`

| Mutant outcome | Meaning | In the score |
| --- | --- | --- |
| `killed` | A test failed, the mistake was noticed. | Yes, in favor |
| `survived` | The tests passed, the mistake was not noticed. | Yes, against |
| `no_coverage` | No test executes this line. | Yes, against |
| `timeout` | The tests exceeded the limit. | No |
| `error` | The run broke, the mutant could not be checked. | No |
| `equivalent` | A person confirmed that the behavior does not change. | No |

A score equal to `min_score` passes. When there was nothing to check, there is no score: the harness does
not record such a run as 100%.

## How the phase ends {#outcomes}

| Reason in the report | What happened | `blocking` | `advisory` |
| --- | --- | --- | --- |
| none, the score reaches the threshold | The tests catch enough mistakes. | accepted | accepted |
| none, the score is below the threshold | The tests are weak. | `failed`, the work returns to the developer | accepted with risks |
| `no-mutants-in-scope` | Nothing to mutate, for example only documentation changed. | accepted | accepted |
| `partial` | The phase limit ran out before every mutant was checked. | `blocked` | accepted with risks |
| `no-decided-mutants` | Every mutant ended with `timeout` or `error`. | `blocked` | accepted with risks |
| `baseline-flaky` | The tests fail without a mutant too. | `blocked` | `blocked` |
| `tool-failure` | The tool did not work, or the waivers file cannot be read. | `blocked` | `blocked` |
| `preparation-failed` | The `qa_preparation` commands failed. | `blocked` | `blocked` |

These outcomes are retried differently:

- `failed` means weak tests, so the tests must change. Under `approval_policy: auto` the coordinator
  returns the work to the developer itself. How to strengthen a test is described in
  [Strengthening tests against mutants](tdd.md#mutation-hardening).
- `blocked` means there is no score. The phase is repeated on the same candidate and spends no developer
  attempt. `operations.mutation_qa.max_infrastructure_retries` (2 by default) limits these repeats.

## Report {#report}

This command shows the progress of the phase:

```bash
python .harness/orchestration/coordinator.py --repo . \
  qa log --dispatch <dispatch-id> --tail 100
```

The `mutation-report.v1` report is stored in `.harness/orchestration/state/qa-artifacts/`; the
`mutation.report` field of the dispatch report holds the exact path. Three parts matter for the analysis:

- `score`, `min_score`, `result` and `reason` explain the outcome;
- `mutants[]` holds the file, line, `diff`, outcome and checking tests (`candidate_tests`) of every
  mutant;
- `scope` and `not_executed` show what the check left out.

Compare the scores of two reports only when they have the same `comparison_fingerprint`. It covers the
production code, the tool, the categories, the sample and the environment, but not the tests. Reports
from before and after strengthening the tests are therefore comparable.

## Cache {#cache}

In `advisory` mode a repeated run without changes takes the result from
`.harness/.sandboxes/cache/mutation/`. Any change of the code, tests, policy, waivers or environment
causes a new run. The `blocking` mode does not use the cache, and partial reports are not cached.

## Waivers for equivalent mutants {#waivers}

Sometimes a mutant does not change the behavior, and no test for it can exist. A person confirms such a
waiver in `.harness/mutation-waivers.json`:

```json
{
  "schema": "mutation-waivers.v1",
  "waivers": [
    {
      "mutant_fingerprint": "<64 characters from the report>",
      "symbol_body_sha256": "<sha256 of the function text>",
      "rationale": "Both branches return the same value when the operands are equal.",
      "approved_by": "login",
      "approved_at": "2026-12-28"
    }
  ]
}
```

All five fields are required, and no others are allowed. Copy `mutant_fingerprint` from the report.
`symbol_body_sha256` binds the waiver to the text of the function or method named in `symbol`. For
Python, this script computes it:

```python
import ast, hashlib, pathlib, sys

path, symbol = sys.argv[1:]
source = pathlib.Path(path).read_bytes()

def symbols(parent, prefix=""):
    for child in ast.iter_child_nodes(parent):
        name = prefix
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = f"{prefix}.{child.name}".lstrip(".")
            yield name, child
        yield from symbols(child, name)

if symbol == "<module>":
    body = source
else:
    text = source.decode()
    nodes = [node for name, node in symbols(ast.parse(text)) if name == symbol]
    if not nodes:
        sys.exit(f"symbol not found: {symbol}")
    nodes.sort(key=lambda node: (node.lineno, node.col_offset))
    body = "\0".join(ast.get_source_segment(text, node) for node in nodes).encode()
print(hashlib.sha256(body).hexdigest())
```

The first argument is the file path, the second is `symbol` from the report, for example `Cart.size`.
For code outside functions and classes the report names the symbol `<module>`, and the hash covers the
whole file.

Rules for waivers:

- The file is read from the candidate, so commit it to the ticket branch. The new commit goes through QA
  and the mutation phase again.
- Only a mutant with the outcome `survived` can be waived. `no_coverage` needs a test.
- When the function text changes, the waiver stops working, and the report shows it as stale.
- An agent can change neither this file nor the `quality_metrics.mutation` policy: the
  [protect-hook-policy](../hooks/protect-hook-policy.md) hook stops the edit. It protects only the default
  path, so do not change `waivers_path` without a need.

## Limits {#limits}

- The phase runs only on the host, not in a container. With `worker_image` or `resources` in
  `operations.mutation_qa`, or with `access_policy.operations.qa.container`, a batch with an active policy
  cannot be created.
- The score describes the selected mutants, not all the code. A high score does not prove that the tests
  are complete.
- In the `hardening` group only `diff_guard` works now: it forbids the
  [test-author](../agents/test-author.md) helper to remove tests and assertions. The other fields of the
  group are validated but do not change the behavior.

## Typical refusals {#refusals}

| Message or reason | What to do |
| --- | --- |
| `publish requires an accepted mutation-qa of the candidate commit` | Run and accept the phase for this same candidate. |
| `the batch froze no mutation policy, so it has no mutation-qa gate` | The batch was created with `mode: off`. The policy takes effect in a new batch. |
| `reaches publish stage '…' without an accepted mutation-qa` | Your flow has a path to the publication that bypasses the phase. Add the `mutation-qa` stage to every path. |
| `… needs a container, and mutation-qa runs on the host only` | Remove `worker_image` and `resources` from `operations.mutation_qa`. |
| `tool-failure` | Read `qa log`: usually the environment has no `pytest-cov` or no tool of the required version, or the waivers file has an error. |
| `partial` | Raise `stage_timeout_seconds` or lower `max_mutants`, and create a new batch. |
| `retry budget is exhausted for this candidate` | No repeats are left. Remove the cause of the failure first: one more run does not fix it. |

## See also {#see-also}

- [Mutation QA in a flow](flow/mutation-qa.md): how to add the stage to your own flow.
- [Access policy](../getting-started/settings/orchestration/access.md): the limits of the `mutation_qa` operation.
- [TDD](tdd.md): how to strengthen a test that missed a mutant.
- [Clean-room QA](orchestration/qa.md): the check after which the phase runs.
- [protect-hook-policy](../hooks/protect-hook-policy.md): why an agent cannot change the threshold and the waivers.
- [Glossary](../reference/glossary.md): exact definitions of Mutation QA and the related terms.
