# wayfinder — Map of a large body of work

## 1. Name and localization

- **English name:** `wayfinder`
- **Translation:** Map of a large body of work.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/wayfinder/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Plans work that does not fit into one agent session: it builds a map of decision tickets in the tracker
and closes them one by one until the way to the goal is clear. The map keeps the goal, the decisions made,
the questions that are still unclear, and what was ruled out of scope.

The skill produces decisions, not code. When the map is finished, the work moves on to
[`/to-spec`](to-spec.md).

## 3. Application

Run the skill with `/wayfinder`: the model never chooses it by itself. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party override](../wayfinder.md)
    works instead. Its tickets carry an [execution mode and a status](../../agents/triage-labels.md), and a
    claimed ticket moves to `status::in-progress`. `mattpocock-suite` ships the unchanged upstream version.

## See also {#see-also}

- [/wayfinder](../wayfinder.md): the project version of the decision map with an execution mode on each ticket.
- [Issue tracker](../../agents/issue-tracker.md): the GitHub, GitLab and local tracker commands.
- [/to-spec](../to-spec.md): the project version that writes a specification from approved Discovery Context.
- [research](research.md): gathering facts from primary sources into a repository file.
- [prototype](prototype.md): throwaway code that answers a question about logic or the interface.
