# triage — Triage of incoming tasks

## 1. Name and localization

- **English name:** `triage`
- **Translation:** Triage of incoming tasks.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/triage/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Moves issues and external PRs through the triage states: it classifies them, verifies the claim, runs an
interview when something is unclear, and writes a brief that is ready for an agent. The upstream version
uses two categories (`bug`, `enhancement`) and five states: `needs-triage`, `needs-info`,
`ready-for-agent`, `ready-for-human`, `wontfix`.

## 3. Application

Run the skill with `/triage`: the model never chooses it by itself. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party override](../triage.md)
    works instead. It works with the [project labels](../../agents/triage-labels.md) `type::*`, `status::*`
    and `hitl`/`afk` and proposes a `pipeline::*` route. `mattpocock-suite` ships the unchanged upstream
    version.

## See also {#see-also}

- [/triage](../triage.md): the project version with the `type::*` and `status::*` labels.
- [Labels](../../reference/labels.md): a short table of ticket and PR labels.
- [/setup-labels](../setup-labels.md): how to create the project labels in the tracker.
- [/fix-bug](../../guides/fix-bug.md): how to fix a bug or prepare a hotfix.
- [Complete examples](../../guides/examples.md): end-to-end walkthroughs from a request to a PR.
