# Delivery Stats — Delivery statistics

## 1. Name and localization

- **English name:** `Delivery Stats`
- **Russian translation:**

```text
Статистика поставки
```

## 2. Full translation of the skill text

<div class="ah-skill-text" markdown="1">

```yaml
name: delivery-stats
description: "Reports what a finished epic and every ticket under it cost: tokens by model, cache efficiency, estimated cost, subscription window and code volume, as a local HTML dashboard. Use explicitly after the epic's release PR is merged and the epic is closed, as /to-pull-requests --release offers; not to estimate future work."
disable-model-invocation: true
```

### Delivery statistics

**Objective:** after an epic and its child tickets are done, report what the delivery actually cost — as a standalone HTML dashboard and a short summary in this session.

Read-only. The skill reads local session transcripts, the git history of this repository, and the [issue tracker](../agents/issue-tracker.md), writes one HTML file, and sends nothing anywhere.

#### Route

The tool ships with the harness at `.harness/reporting/delivery_stats.py`. If it is absent, this project did not install the capability that provides it — say so instead of reimplementing it here.

```bash
python .harness/reporting/delivery_stats.py --repo . --epic <number> \
  --html .harness/.sandboxes/reports/delivery-stats/epic-<number>.html
```

Add `--json` when the developer wants the raw numbers rather than the summary. `--rates <file>` overrides the rate card; `--base <ref>` overrides the diff base.

Save a versioned baseline after a completed, comparable epic, then pass it when reporting the next one. The comparison appears in both the terminal/JSON output and the HTML dashboard:

```bash
python .harness/reporting/delivery_stats.py --repo . --epic <baseline-epic> \
  --save-baseline .harness/.sandboxes/reports/delivery-stats/epic-<baseline-epic>.baseline.json
python .harness/reporting/delivery_stats.py --repo . --epic <current-epic> \
  --baseline .harness/.sandboxes/reports/delivery-stats/epic-<baseline-epic>.baseline.json \
  --html .harness/.sandboxes/reports/delivery-stats/epic-<current-epic>.html
```

#### Procedure

1. **Resolve the epic.** The developer names it. If they name a child ticket, run the tool on that ticket anyway — the tool treats a ticket with no sub-issues as a scope of one item — and say that you did so.
2. **Check the rate card before promising money.** Cost appears only when `.harness/reporting/rates.json` exists and it prices the models that were used. There is no built-in price list, by design: prices depend on the plan and change over time. If the file is missing, copy `.harness/reporting/rates.example.json`, tell the developer to fill in their own rates, and report everything else in the meantime — do not invent a number, and do not quote a price that you did not read from that file.
3. **Save or compare a baseline when it is appropriate.** Save only a completed epic that is comparable to the one being assessed. The comparison preserves `exact` or `estimated` attribution for each provider on both sides; a delta appears only when telemetry exists on both sides.
4. **Run the tool** and write the dashboard under `.harness/.sandboxes/reports/delivery-stats/`.
5. **Report the summary** in this session: tickets closed, code volume, tokens by model, cache split, the cost when rates are available, and the path to the HTML.
6. **Carry the caveats through, do not smooth them over.** They are the point of the report:
    - Claude Code work is attributed **exactly** — every transcript record carries its branch.
    - Codex and Gemini CLI work is attributed **approximately** — their logs carry no branch, only a working directory and a timestamp (for Gemini you can also pass `--gemini-sessions`), so their totals cover this repository inside the epic's activity window and can include unrelated work from the same period. Always say `оценка` when quoting it.
    - Anything the tool could not source reads `нет данных`. Repeat it as missing data; never round it to zero and never fill it from memory.
    - An ADR counts as added only when the commit that first added the file belongs to one of the epic's pull requests, so a squash-merged pull request undercounts. Mention it only if the developer asks why a number looks low.
7. **Offer to attach the report.** The dashboard is a local file; posting it to the epic is the developer's decision, not an automatic step.

#### Boundaries

Do not edit the transcripts, the rate card, or the git history to make a number look better. Do not add prices, models, or tickets the tool did not report. If the tool exits with a non-zero code, show its stderr and stop — a partial statistic presented as complete is worse than no statistics.

</div>

## 3. Contracts

- **Input (Input/Brief):** the number of a completed epic or of a child ticket; the optional `--json`, `--rates`, `--base`, `--save-baseline`, and `--baseline` parameters.
- **Output (Output/Report):** an HTML dashboard under `.harness/.sandboxes/reports/delivery-stats/` and a short report with the closed tickets, the code volume, tokens, cache, the cost (when it is calculated), and the reliability caveats.

## Source

[SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/delivery-stats/SKILL.md)

## See also {#see-also}

- [/to-pull-requests](to-pull-requests.md): opening a PR and closing the ticket after the merge.
- [/publish-epic](publish-epic.md): publishing the epic and the integration branch.
- [The count-skill-usage hook](../hooks/count-skill-usage.md): how skill runs are counted.
- [/pilot and the baseline](pilot.md): the epic autopilot and the measurements of the first batches.
- [Releasing a version](../guides/release.md): how to run a release step by step and what to check.
