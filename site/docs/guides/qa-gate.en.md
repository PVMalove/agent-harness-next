# QA gate and Release Gate

The QA gate runs the project's full set of checks. In backend orchestration, an independent QA role
checks a pinned candidate in a clean environment. The Release Gate checks the candidate/target pair
and the resulting tree. A local `/qa-gate` run alone does not prove clean-room isolation.

## QA gate

[`/qa-gate`](../skills/qa-gate.md) reads `qa_gate_commands` and `shell` from `.harness/project.json` and
runs commands in order in the current checkout. If the configuration is absent in a linked worktree, it
reads configuration and the summary wrapper from the main worktree, while checks still run against the
current checkout. The first failure stops the run. An absent file or command list requires configuration
first.

The wrapper returns PASS or a bounded failure summary with failed tests, diagnostics and a sanitized
log path. Passing targeted checks is not a full gate pass. A successful run writes a marker. The
[require-qa-gate](../hooks/require-qa-gate.md) hook does not let you create a pull request when there is
neither a marker nor accepted orchestration QA evidence for the same commit.

In [backend orchestration](../backend-orchestration.md), `qa run` uses `verification_commands`, prepares
a clean checkout of the exact candidate and isolates the QA environment from developer work. Preparation
failures and code failures have different retry routes; see [clean-room QA](orchestration/qa.md).
Command fields and fallback rules are described in
[verification settings](../getting-started/settings/orchestration/verification.md). The gate answers
whether the tests passed. Whether they would notice a mistake is checked by a separate phase after QA:
[mutation QA](mutation-qa.md).

## Incremental verification

A full run at every step is too expensive. So when `orchestration.json` sets
`verification_plan_policy`, the coordinator computes the verification plan instead of choosing it by
eye.

- **ChangeImpact** builds the set of affected items from the project graph. Unknown impact widens the
  check and does not narrow it.
- **VerificationPlan** is pinned by a digest in the approval, so the set of checks cannot be replaced
  after the agreement.
- The developer and review get targeted checks by the plan. By default QA gets a full run on the final
  SHA. A narrower set is possible only in the two cases described [below](#qa-scope).
- The developer can rerun **only the failed nodes** by their exact identifiers. This helps debugging and is
  not evidence: such a run replaces neither QA nor the gate. An empty selection does not count as success:
  it is `not_run`.

## Which set QA gets {#qa-scope}

| Set | When it applies | What runs |
| --- | --- | --- |
| `full` | By default. | All checks of the project. |
| `ticket-diff` | `ticket_diff_selection` is on in `verification_plan_policy`, and the ticket targets an `integration/*` branch. | The tests from the change itself. |
| `ticket-impact` | The ticket was started with [`/fix-bug`](fix-bug.md). | The tests from the change itself and the tests that ChangeImpact linked to the affected modules. |

`ticket-impact` speeds up the fix of one bug but does not narrow the check blindly. When the impact of at
least one file is unknown or the selection is empty, QA runs the full set. For such a ticket you can also
request the full run at once: `batch create --kind bugfix --qa-scope full`.

A narrow set confirms the ticket, not a release. A release needs a full run.

## Acceptance commands {#acceptance-commands}

Sometimes an acceptance criterion names a project command itself, for example "`make verify` passes". A
narrow set could skip that command. So the coordinator finds the commands from `verification_commands` in
the criteria and freezes them in the batch as `acceptance_commands`: pairs of a criterion and a command.

- QA runs the command on the exact candidate. The developer and code-review do not run it, so a heavy check
  does not run three times.
- When the QA plan does not contain it yet, it is added as a separate stage at the end. A publication
  without its successful run is impossible.
- The command is recognized only when the criterion names it in full. A narrower variant, for example with
  a test filter, is not an acceptance command.
- A light CI check does not replace such a command.

`batch preflight` shows the commands it found in the `acceptance_commands` field before the batch is
created. An empty list means that the criteria name no project commands.

## Release Gate

The gate confirms the pair `{candidate_sha, target_sha}` and compares the tree after the merge. "Roughly
the same commit" is not accepted: if the tree in the target branch differs from the checked
candidate, the gate fails even when the ancestor commit matches. This way a manual edit during
conflict resolution, or someone else's change that reached the target branch, does not pass unnoticed. The
merge method does not matter: a squash merge with the same tree passes the gate.

<figure class="ah-diagram">
  <div class="ah-diagram-bar">
    <figcaption>The verification plan, the full run on the final SHA, and the tree comparison in the Release Gate.</figcaption>
    <button class="ah-diagram-expand" type="button" aria-haspopup="dialog">Expand</button>
    <a class="ah-diagram-open" href="../../assets/diagrams/qa-release-gate.html" target="_blank" rel="noopener">Open separately ↗</a>
  </div>
  <iframe class="ah-diagram-frame" data-theme-sync src="../../assets/diagrams/qa-release-gate.html" title="QA gate and Release Gate" loading="lazy"></iframe>
</figure>

## CI evidence instead of a local run

If the tracker provides a full CI run, CI evidence for the combined result of the pull request is
accepted instead of local QA. Only completed evidence is accepted: passed or failed. When the set of
checks is incomplete, the command records nothing and reports that a local run is needed.

The commands and the configuration field are described in the [CLI reference](../reference/cli.md#ci-evidence).

<span id="next"></span>

## See also {#see-also}

- [Glossary](../reference/glossary.md): how a QA gate differs from the Release Gate.
- [Clean-room QA](orchestration/qa.md): how QA prepares the environment and what to do with a failure.
- [Mutation QA](mutation-qa.md): the check of the tests themselves after QA.
- [The qa-gate skill](../skills/qa-gate.md): the rules of a local run.
- [require-qa-gate](../hooks/require-qa-gate.md): why a pull request is not created without the gate.
- [Release](release.md): where a full run is needed.
