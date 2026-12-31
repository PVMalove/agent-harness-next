# to-spec — Publishing the specification

## 1. Name and localization

- **English name:** `to-spec`
- **Translation:** Publishing the specification.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/to-spec/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Turns the already discussed solution into a specification without a new interview: the problem, the
solution, the user stories, the implementation and testing decisions, and what is out of scope. Before
writing, the skill agrees the test seams with you; then it publishes the specification in the tracker with
the `ready-for-agent` label.

## 3. Application

Run the skill with `/to-spec`: the model never chooses it by itself. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party override](../to-spec.md)
    works instead. It saves the specification locally in `docs/tasks/`, reads only the approved Discovery
    Context files, and publishes nothing: [`/publish-epic`](../publish-epic.md) creates the epic.
    `mattpocock-suite` ships the unchanged upstream version.

## See also {#see-also}

- [/to-spec](../to-spec.md): the project version that writes a specification from approved Discovery Context.
- [/grill-me](../grill-me.md): the project version of the interview that collects Discovery Context.
- [/to-tickets](../to-tickets.md): the project version with the epic, the estimate and the route label.
- [Artifacts and scratchpads](../../agents/artifacts.md): where drafts, PR bodies and runtime data live.
- [Workflow](../../guides/workflow.md): the order of the skills from an idea to the merge.
