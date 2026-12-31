# to-tickets — Decomposition into tickets

## 1. Name and localization

- **English name:** `to-tickets`
- **Translation:** Decomposition into tickets.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/to-tickets/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Splits a plan, a specification or the current conversation into small end-to-end tickets. Each ticket can
be verified on its own, fits into one fresh session, and names the tickets that block it. The skill lays
out a wide mechanical refactoring differently: add the new form, move the callers in batches, delete the
old form.

You approve the breakdown before it is published. Then the tickets appear in the tracker or in `.scratch/`
files.

## 3. Application

Run the skill with `/to-tickets`: the model never chooses it by itself. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party override](../to-tickets.md)
    works instead. It takes an approved specification and a published epic, sets a story point estimate and a
    [route label](../../agents/triage-labels.md), and with the `--review <epic>` flag rechecks the tickets
    that already exist. `mattpocock-suite` ships the unchanged upstream version.

## See also {#see-also}

- [/to-tickets](../to-tickets.md): the project version with the epic, the estimate and the route label.
- [/publish-epic](../publish-epic.md): how to publish the specification as an epic and create the integration branch.
- [Issue tracker](../../agents/issue-tracker.md): the GitHub, GitLab and local tracker commands.
- [The /implement guide](../../guides/implement.md): how to take a ticket through roles and gates.
- [/fast-implement](../fast-implement.md): the short route for a small ticket.
