# ask-matt — Choosing a working route

## 1. Name and localization

- **English name:** `ask-matt`
- **Translation:** Choosing a working route.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/ask-matt/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Suggests which skill or sequence of skills fits the current situation. It is a router over the skills: it
only advises and does not run the chosen skill.

The main flow of the upstream version leads from an interview to code:
[`/grill-with-docs`](grill-with-docs.md) → [`/to-spec`](to-spec.md) → [`/to-tickets`](to-tickets.md) →
[`/implement`](implement.md). It has separate entry points: [`/triage`](triage.md) for incoming requests,
[`/diagnosing-bugs`](diagnosing-bugs.md) for failures, and [`/wayfinder`](wayfinder.md) for work that does
not fit into one session.

## 3. Application

Run the skill with `/ask-matt`: the model never chooses it by itself. The source `SKILL.md` defines the
order of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party override](../ask-matt.md)
    works instead. It follows the route of the project: it adds `/publish-epic` between the specification and
    the tickets, a choice between `/implement` and `/fast-implement` by the `pipeline::*` label, and
    `/to-pull-requests` at the end. `mattpocock-suite` ships the unchanged upstream version.

## See also {#see-also}

- [/ask-matt](../ask-matt.md): the project version of the router with `/publish-epic` and `/fast-implement`.
- [Workflow](../../guides/workflow.md): the order of the skills from an idea to the merge.
- [Complete examples](../../guides/examples.md): end-to-end walkthroughs from a request to a PR.
- [Map of skills and roles](../index.md): the project skills and orchestration roles by stage of work.
- [Upstream skills](index.md): the whole pinned set and which skills are replaced.
