# Pilot: epic autopilot and baseline

Two things share the name `pilot`. The `/pilot` skill runs the child tickets of an epic in `auto_pilot`
mode. The "Pilot baseline" document describes how to observe the first batches and collect measurements
from them. The [`backend-orchestration`](../backend-orchestration.md) capability ships both.

## Interactive skill /pilot { #pilot-skill }

Source: [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/pilot/SKILL.md).
The skill is started only by hand. [`/implement`](implement.md) takes a single ticket; use `/pilot` when the
runtime must go through the epic's ticket queue itself: run the tickets, merge the ticket PRs into the
integration branch, and open the final PR.

| Call | What it does |
| --- | --- |
| `/pilot <epic_id>` | Checks readiness, builds the queue of open child tickets, and starts the run |
| `/pilot status` | Shows the current or last run and the unfinished sagas |
| `/pilot stop` | Requests an orderly stop of the run |
| `/pilot saga <saga_id>` | Shows the steps of one saga and its rollback plan |

A saga is the step journal of a run; the runtime uses it to continue after a failure or to roll back.

### Before the start

- [`.harness/orchestration.json`](../getting-started/settings/orchestration/index.md) sets `approval_policy: "auto_pilot"` and
  `worker_attestation_required: true`, and `human_approval_gate` is not `"tty"`. The mode and the limits of
  the autopilot are described in [Policies](../getting-started/settings/orchestration/policies.md);
- `harness-runtime serve` is running, and the `features` of the `coordinator.py runtime status` answer contain
  `autopilot.start`, `autopilot.status`, `autopilot.stop`, and `saga.status`;
- the epic has a `## Integration Branch` section. The branch starts with `integration/` and differs from
  `base_branch`.

When a condition is not met, the skill stops and names it.

### Commands

The skill saves the ticket queue to a JSON file and starts the run through `coordinator.py`:

```bash
python .harness/orchestration/coordinator.py --repo . pilot start \
  --epic <epic_id> --integration-branch <integration-branch> \
  --base-branch <base-branch> --tickets-file <tickets.json>
python .harness/orchestration/coordinator.py --repo . pilot status
python .harness/orchestration/coordinator.py --repo . saga status --saga-id <saga_id>
python .harness/orchestration/coordinator.py --repo . pilot stop
```

Tickets without an open PR need a worker command: `--worker-command '<command>'`. The runtime accepts only
the programs `claude`, `codex`, and `harness` in it, without a path and without a shell. The progress of the
run is on the Logs tab of the [web console](../demo/index.md).

### Limits

The runtime merges ticket PRs only into `integration/*`. It refuses a merge into `base_branch`: the final PR
of the epic opens without auto-merge, and a human merges it.

## Pilot baseline { #baseline }

Source: [`harness/orchestration/pilot.md`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/pilot.md).

### 1. Name and localization

- **English name:** `Pilot`
- **Russian translation:**

```text
Пилотная базовая линия
```

### 2. Full translation of the source document

<div class="ah-skill-text" markdown="1">

#### Backend orchestration pilot baseline

This guide records the first observable baseline for the optional `backend-orchestration` capability. It is an observation protocol for the coordinator, not a dispatch mechanism or a performance policy.

#### Purpose

Collect comparable evidence from batches that actually completed, before deciding whether future targets or process changes are needed. Use the same worksheet and the same counting rules for the whole observation period.

#### Before the first run

1. Choose the observation period and record its start and end timestamps.
2. Decide where the evidence comes from: batch records, completion reports, quality gate logs, and the issue tracker. Record the unavailable sources before the period starts.
3. Record the batch ID, ticket ID, issue branch, role sequence, and completion state for every batch in the observation scope.
4. Declare the post-integration observation window and the project's defect severity rule.
5. Prepare one worksheet row per batch and one summary row per closed ticket. Do not fill missing measurements with estimates.

#### Observation period

For every closed ticket in the period, apply the same rules:

- count every role start as a start, and count a retry as the start of a new dispatch;
- attribute the observed provider or runtime input and output tokens to the dispatch that produced them; a role's self-report is not token telemetry, and mark unavailable data as missing;
- record the elapsed quality gate run time separately from queue or wait time;
- link every post-integration defect to its batch, and apply the declared observation window and severity rule consistently;
- keep with the worksheet the measurement period, the batch/ticket IDs, the source, the notes on missing data, and the single set of counting rules.

#### Recording each batch

Record the following before closing the batch record:

- the batch and ticket IDs, the roles that ran, the dispatch IDs, and whether a repeat dispatch happened;
- the token count of each dispatch only when provider or runtime telemetry exists, with its source and a note on missing data;
- the start and result timestamps of the quality gate, and the queue time when it is available;
- the integration timestamp and all linked defect IDs observed in the declared window.

#### Measuring the quality gate

Use the timestamps issued by the serialized quality gate lane. Calculate wall time from the gate start to its result, and keep queue time as a separate observation. If any timestamp is unavailable, record the gap instead of reconstructing it from unrelated events.

#### Recording post-integration defects

During the declared observation window, record every defect that can be linked to a batch. Include the batch ID, defect ID, detection timestamp, severity under the project rule, and the source of evidence. Do not count an unrelated defect, or a defect outside the window, without documenting the reason for including it.

#### Baseline worksheet

| Measurement | Required observation | Source / note on missing data |
| --- | --- | --- |
| Agent starts per closed ticket | Starts and retries for each closed ticket | Batch records and dispatch IDs |
| Tokens per batch | Observed provider or runtime input and output tokens for each dispatch | Telemetry or execution records; otherwise a note on missing data |
| Quality gate wall time | From the gate start to the result, with the queue separate | Quality gate timestamps |
| Post-integration defects | Linked defects in the declared window under the severity rule | Issue tracker and defect records |

The resulting baseline is evidence for future decisions. This guide prescribes no named provider, model, runtime, or platform, and no hard numeric target.

</div>

### 3. Contracts

- **Input (Input/Brief):** the observation period, the closed batches/tickets, the completion reports, the quality gate logs, the tracker, and the defect severity rule.
- **Process (Process):** the coordinator collects the same observations without estimates for missing data, and separate queue time from execution time.
- **Output (Output/Report):** a baseline worksheet with four measurements and the data gaps marked.

## Source

[pilot.md](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/pilot.md)

## See also {#see-also}

- [Policies](../getting-started/settings/orchestration/policies.md): the `approval_policy` modes, the retry limits, and the autopilot.
- [/implement](implement.md): the full pipeline of a ticket with roles and checks.
- [/delivery-stats](delivery-stats.md): what a closed epic cost.
- [Web console](../demo/index.md): how the progress of a batch looks in the console.
- [Diagnostics and state](../guides/orchestration/operations.md): how to watch batches, leases, and the QA queue.
