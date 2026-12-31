# /fix-bug

`/fix-bug` fixes a bug through its own orchestration route. The `diagnostician` role first proves the
cause with a failing test, and only then does the developer change the code. The route ends with a
published issue branch that carries a changelog fragment. You open the PR with a separate command.

## When to choose it {#when}

| Situation | Command |
| --- | --- |
| A bug whose cause must be proven by a test before the code changes | `/fix-bug` |
| An urgent fix of a released version | `/fix-bug` on a ticket labeled `type::hotfix` |
| A small bug with a known cause, and the ticket is labeled `afk` and `pipeline::fast` | [`/fast-implement`](fast-implement.md) |
| A new feature, a refactoring or other work that fixes no bug | [`/implement`](implement.md) |
| A symptom without a ticket yet, or a bug you cannot reproduce | [`/diagnosing-bugs`](../skills/diagnosing-bugs.md), then a ticket |

The route differs from `/implement` at the start: `diagnostician` works instead of the architect, and the
developer gets no task until the cause is confirmed.

## What to prepare {#requirements}

- **Orchestration.** The project has `backend-orchestration` installed and `harness-runtime` running
  ([setup](orchestration/setup.md)). Without it, the command writes nothing and offers
  `/fast-implement`.
- **A ticket with one type label.** It needs exactly one [label](../reference/labels.md) of `type::bug` and
  `type::hotfix` and no other `type::*`.
- **A way to run one test.** [`.harness/project.json`](../getting-started/settings/project.md) sets
  `test_paths` and `test_runner`. `diagnostician` writes only inside `test_paths`, and the coordinator runs
  its test through `test_runner`.
- **An unambiguous project version.** The route adds a changelog fragment, so the version file must be
  known without a choice. [Releasing a version](release.md#settings) describes how to set it.
- **An epic for a bug, a tag for a hotfix.** A bug goes into the integration branch of its epic. A hotfix
  goes into a line that has a `vX.Y.Z` tag.

Describe the symptom, the expected behavior and the reproduction steps in the ticket. If the cause is
already known, add a "Root cause" section and the `rca::done` label: `diagnostician` then carries over the
finished analysis (RCA) instead of repeating it.

## Run {#run}

Open a clean session and call the command with the ticket number. In Codex, the same command is `$fix-bug`.

```text
/fix-bug 142
/fix-bug 142 --target integration=integration/payments
/fix-bug 142 --target hotfix=2.3
/fix-bug 142 --qa full
```

The ticket label sets the target branch. Use `--target` when the label is not enough or must change:

| Ticket and flag | Where the fix goes |
| --- | --- |
| `type::bug`, the ticket has an epic | The integration branch of the epic |
| `type::bug` without an epic, `--target integration=<branch>` | The named branch; the bug becomes a child ticket of its epic |
| `type::hotfix` or `--target hotfix` | `release/X.Y` of the latest released line |
| `--target hotfix=X.Y` | `release/X.Y` of the named line |

If the branch is ambiguous, the command stops and names the reason: the bug has neither an epic nor
`--target`, two open epics name the same branch, the line has no tag, or `--target` contradicts the epic of
the ticket. Until you decide, it changes nothing in the tracker or in Git.

## What you confirm {#confirm}

Before it creates the batch, the command asks one question if it is about to do any of these:

- replace the type label because `--target` contradicts it;
- attach the bug to an epic;
- create the `release/X.Y` branch on the remote from the latest tag of the line.

If you refuse, nothing is written and no batch is created. If there is nothing to confirm, there is no
question.

Later decisions depend on [`approval_policy`](../getting-started/settings/orchestration/policies.md). The
`auto` policy confirms the cause itself only when all the conditions hold:

- the test of `diagnostician` fails on the original code;
- the ticket has `rca::done`, and the reported cause repeats the "Root cause" section of the ticket word for
  word, apart from letter case and whitespace;
- the fix does not go into a release branch.

In every other case you confirm the cause. A human always confirms the cause of a hotfix.

## Stages {#stages}

| Stage | What happens | What the next stage needs |
| --- | --- | --- |
| `diagnose` | `diagnostician` finds the cause and commits a test that reproduces the bug | The coordinator runs the test in a clean checkout, and the test fails |
| `confirm-cause` | The cause and its evidence wait for a decision | Your decision or the `auto` policy |
| `developer` | The developer fixes the code on top of that test | An accepted developer report |
| `code-review` | [Review](code-review.md) of the fix; it cannot be skipped | An accepted review report |
| `changelog` | The coordinator commits a `patch` fragment in the `Fixed` category | The fragment commit |
| `qa` | [Clean-room QA](orchestration/qa.md) checks the candidate together with the fragment | An accepted QA report |
| `publish` | The coordinator pushes the accepted commit to the issue branch | An accepted publication |

By default, QA runs the tests of the ticket diff and the tests that the change affects. If the impact is
unknown, the selection widens to the full set. The `--qa full` flag requires the full set from the start.
If the project enables [mutation QA](mutation-qa.md), it runs before the publication.

The Orchestration section of the [web console](../demo/index.md) shows where the batch is and what it waits
for.

## When the route stops {#stops}

| What happened | What comes next |
| --- | --- |
| The test passed or did not run | The test does not prove the bug, so the diagnosis repeats. The attempt spends the developer retry limit (`retry_policy.max_developer_retries`; `1` applies when the field is not set) |
| No test inside `test_paths` reproduces the bug | `diagnostician` reports a blocker. Add details to the ticket or widen `test_paths` |
| You disagree with the cause | Send the report back for a retry: the batch returns to the `diagnose` stage |
| Review or QA found a defect | After a retry decision, the batch returns to the `developer` stage and then passes review, changelog and QA again |
| The developer changed `CHANGELOG.md` or the version | The `changelog` stage stops. Return the work to the developer: only a release changes these files |
| The version file is ambiguous | Set `release.version_files` and repeat the step |

[Decisions and retries](orchestration/decisions.md) describes how to choose a decision and how many retries
are available. If a failure stopped the batch, open [Recovery](orchestration/recovery.md).

## How it ends {#finish}

`/fix-bug` ends with a published issue branch and offers
[`/to-pull-requests <number>`](../skills/to-pull-requests.md). That command opens the PR into the target
branch after a separate confirmation, and you merge it.

After the merge, a hotfix waits in `release/X.Y` until you
[release the next patch version](release.md#hotfix). A bug from an integration branch ships with its epic.

## See also {#see-also}

- [The fix-bug skill](../skills/fix-bug.md): the exact steps and commands the agent runs.
- [Releasing a version](release.md): changelog fragments, release branches and the Sync-PR after a hotfix.
- [Decisions and retries](orchestration/decisions.md): how to accept a report, return work and extend the scope.
- [project.json settings](../getting-started/settings/project.md): the `test_paths`, `test_runner` and `release` fields.
- [Error stops and RCA](../concepts/error-stops.md): how the agent finds the root cause of a harness failure.
- [Labels](../reference/labels.md): what `type::bug`, `type::hotfix` and `rca::done` mean.
