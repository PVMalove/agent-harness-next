# Review benchmark

The review benchmark measures the reviewer itself: how many real defects it finds and how often it
raises a false alarm. It compares two variants of [code review](code-review.md): another model, another
prompt or another set of tools. The answer is not an impression but a result on pairs of code where the
defect is known in advance.

The bench is for people who change the review in the harness itself. It lives in the `benchmarks/`
directory of the harness repository, and `harness init` does not install it into your project. The result
blocks nothing: the bench does not affect a pull request, a publication or the
[Release Gate](qa-gate.md).

## What the corpus contains {#corpus}

Each case is a pair of versions of the same code: a faulty one and a correct one. The pair comes with a
task description that the reviewer sees, and with labels and a check that the reviewer does not see. The
correct version is there to measure false alarms.

The open `calibration` set contains 12 synthetic pairs:

| Defect category | Python | C# |
| --- | --- | --- |
| `boundary-condition`: a mistake at a boundary | 2 | 1 |
| `state-invariant`: a broken state invariant | 2 | 1 |
| `empty-invalid-data`: empty or invalid data | 2 | 1 |
| `duplicate-idempotency`: a repeated action | 2 | 1 |

The `calibration` set is published together with its answers, so it suits tuning. Conclusions need the
closed `holdout` set: it has the same structure, lives outside the repository and is passed with
`--holdout-dir`.

## Prepare a run {#prepare}

First check the corpus. The command builds and runs both versions of every pair:

```bash
.harness/.venv/bin/python -m benchmarks.review_benchmark validate
```

C# pairs need the .NET SDK. Without it, add `--language python`.

Then describe the reviewer in JSON. All keys are required:

```json
{
  "label": "baseline",
  "model": "model-name",
  "runtime": "cli-name 1.2.3",
  "command": ["/usr/local/bin/review-wrapper", "--json"],
  "tools": ["read", "grep"],
  "instruction_paths": ["prompt.md"],
  "writable_paths": ["~/.cache/cli-name"],
  "masked_paths": ["~/notes"],
  "budget": {"timeout_seconds": 600}
}
```

| Field | Value |
| --- | --- |
| `label`, `model`, `runtime`, `tools` | The description of the variant for the report. |
| `command` | The program that runs the review. It must live outside the harness repository: the repository is empty inside the sandbox. |
| `instruction_paths` | The prompt files. The reviewer gets copies of them. |
| `writable_paths` | Small directories the program needs to write to. Each session gets its own copy, and what it writes is deleted. |
| `masked_paths` | Directories to hide. List other clones of the repository and the session history, otherwise the reviewer can find the answers. |
| `budget` | The bench enforces only `timeout_seconds`. It records the other limits in the report, and the program must keep to them. |

The program gets three variables: `REVIEW_CHECKOUT` with the code and the `BRIEF.md` file,
`REVIEW_INSTRUCTIONS_DIR` with the copies of the prompts, and `REVIEW_FINDINGS_PATH`, where it must write
the answer in JSON. `BRIEF.md` describes the answer format.

## Run a comparison {#run}

```bash
.harness/.venv/bin/python -m benchmarks.review_benchmark run \
  --reviewer-config reviewer.json \
  --adjudicator-config judge.json \
  --holdout-dir /path/to/private-holdout \
  --repeats 3
```

| Flag | Purpose |
| --- | --- |
| `--reviewer-config` | The reviewer variant. Required. |
| `--adjudicator-config` | An advisory model for disputed findings. It must differ from the reviewer's model. |
| `--holdout-dir` | The closed set. Without the flag, the run uses `calibration`. |
| `--repeats` | The number of repeats, at least 3. The default is 3. |
| `--language` | Only `python` or only `csharp`. |
| `--seed` | The order of the sessions. Use it to repeat a run. |

To compare two variants, call `run` twice with different `--reviewer-config` files and with the other
conditions unchanged.

`run` works on Linux with bubblewrap and unprivileged user namespaces, and does not work inside another
sandbox. Exit codes: 0 is success, 1 is a defective corpus, 2 is a refused request, 3 is an environment
that is not ready.

## How an answer is checked {#layers}

Every session is blind: the reviewer gets one version of the code in a new checkout, without the Git
history, the labels or any hint whether it has a defect. Versions and repeats go in a shuffled order. The
answer then passes three layers:

1. **Structure.** The bench removes duplicates and compares the finding with the labels: the file, the
   broken invariant, and the symbol or the lines.
2. **Reproduction.** The code that the reviewer attached to the finding runs in a sandbox without network
   on both versions. The finding is confirmed only when the check fails on the faulty version and passes
   on the correct one.
3. **A person's decision.** Everything the machine did not confirm stays disputed. The advisory model can
   give an opinion, but it does not affect the metrics. Only a person declares a finding false.

## Resolve disputed findings {#adjudication}

After the run, `adjudications.json` lies next to the report. Add a decision for each record in the
report's `adjudication.open`:

```json
{
  "finding_id": "0123456789abcdef",
  "verdict": "confirmed-FP",
  "adjudicated_by": "login",
  "adjudicated_at": "2026-12-28",
  "rationale": "The invariant holds: the boundary is included."
}
```

| `verdict` | When to choose it |
| --- | --- |
| `confirmed-TP` | The reviewer found the labelled defect. Not available for the correct version. |
| `confirmed-FP` | The alarm is false. |
| `other-valid-finding` | The remark is right but is not about the labelled defect. It does not affect `precision`. |

Then recompute the report:

```bash
.harness/.venv/bin/python -m benchmarks.review_benchmark score --run-dir <run directory>
```

You can do the same on the "Adjudication" tab of the [web console](#console).

## Metrics {#metrics}

| Metric | What it shows |
| --- | --- |
| `recall` | In which share of the sessions with a defect the reviewer found it. |
| `precision` | Which share of the confirmed and false findings is real. |
| `fp_rate` | In which share of the sessions with correct code there was a false alarm. |

For each metric the report gives the numerator and the denominator per repeat, the median, the lowest and
the highest value, and a breakdown by category. When there is nothing to divide by, the metric is empty,
not zero. Token usage and cost appear only when the program reported them in every session.

While `adjudication.status` is `pending`, the metrics are provisional. Compare only reports with the same
`comparison_fingerprint`: it means the same corpus, set, number of repeats and budget.

The report is stored in `.harness/.sandboxes/reports/review-benchmark/<run_id>/`: `run.json` describes the
run, `adjudications.json` holds the decisions, and `report.json` holds the metrics.

## Results in the web console {#console}

Open the "Review benchmark" section of the [web console](../demo/index.md):

- **Runs and metrics** shows the latest 50 runs and marks the stale and damaged ones.
- **Comparison** puts a baseline next to a new variant and shows the difference. When the conditions of the
  runs differ, the console refuses and names the reason.
- **Adjudication** shows the disputed findings and saves your decisions.

The console does not start a run. The section works when the console is opened from the harness
repository. In another project it reports that the package is missing.

## Limits {#limits}

- The corpus is small and synthetic. It helps to compare variants but does not predict the review quality
  on your code.
- The network is available during the review, and `calibration` is published. Draw the conclusion "this
  variant is better" from `holdout`.
- A confirmed finding proves that the reproduction tells the two versions apart. It does not prove that
  the reproduction honestly calls the code. Read it yourself.
- One run proves nothing. Look at the spread between the repeats.

## See also {#see-also}

- [Code review](code-review.md): how the review that the bench measures works.
- [The code-review role](../skills/code-review-role.md): how the reviewer works in backend orchestration.
- [Mutation QA](mutation-qa.md): a similar check for the tests of your project.
- [Web console](../demo/index.md): the demo and an overview of the sections.
- [Delivery metrics](../skills/delivery-stats.md): what the finished work cost, including the review.
