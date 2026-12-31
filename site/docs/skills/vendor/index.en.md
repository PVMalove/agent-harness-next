# Upstream skills

This section describes the 25 skills from the [`mattpocock/skills`](https://github.com/mattpocock/skills)
repository. The harness ships them byte for byte: the snapshot is pinned to one commit and is never edited by
hand. [`UPSTREAM.lock`](https://github.com/PVMalove/agent-harness-next/blob/master/third_party/mattpocock-skills/UPSTREAM.lock) records the version, the commit and the
date of the snapshot.

Which of them reach a project depends on the selected [capabilities](../../harness-guide.md):

- `mattpocock-suite` installs the whole set unchanged;
- `project-foundation` installs five skills unchanged: `domain-modeling`, `grilling`, `handoff`, `research` and
  `writing-for-agents`;
- `engineering-suite` replaces 13 skills with project versions and installs the other 12 unchanged.

A project version (first-party override) has the same name and the same command, but it follows the harness
process: labels, integration branches and gates. In a project with `engineering-suite`, read the page from the
last column; the page in the first column describes the original version.

| Skill | Description | In `engineering-suite` |
| --- | --- | --- |
| [ask-matt](./ask-matt.md) | Choosing a working route | replaced: [`/ask-matt`](../ask-matt.md) |
| [code-review](./code-review.md) | Reviewing changes | replaced: [`/code-review`](../code-review.md) |
| [codebase-design](./codebase-design.md) | Designing modules | unchanged |
| [diagnosing-bugs](./diagnosing-bugs.md) | Diagnosing errors | replaced: [`/diagnosing-bugs`](../diagnosing-bugs.md) |
| [domain-modeling](./domain-modeling.md) | Domain modeling | unchanged |
| [grill-me](./grill-me.md) | Checking an idea with questions | replaced: [`/grill-me`](../grill-me.md) |
| [grill-with-docs](./grill-with-docs.md) | An interview that records decisions | replaced: [`/grill-with-docs`](../grill-with-docs.md) |
| [grilling](./grilling.md) | Stress-testing an idea | replaced: [`/grilling`](../grilling.md) |
| [handoff](./handoff.md) | Handing over context | unchanged |
| [implement](./implement.md) | Implementation from a ticket | replaced: [`/implement`](../implement.md) |
| [improve-codebase-architecture](./improve-codebase-architecture.md) | Deepening the architecture | unchanged |
| [prototype](./prototype.md) | A throwaway prototype | unchanged |
| [research](./research.md) | Researching sources | unchanged |
| [resolving-merge-conflicts](./resolving-merge-conflicts.md) | Resolving Git conflicts | unchanged |
| [setup-matt-pocock-skills](./setup-matt-pocock-skills.md) | Setting up the engineering skills | replaced: [source `SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/setup-matt-pocock-skills/SKILL.md) |
| [tdd](./tdd.md) | Test-driven development | replaced: [`/tdd`](../tdd.md) |
| [teach](./teach.md) | Learning in the working environment | unchanged |
| [to-questionnaire](./to-questionnaire.md) | Handing a question to an expert | unchanged |
| [to-spec](./to-spec.md) | Publishing a specification | replaced: [`/to-spec`](../to-spec.md) |
| [to-tickets](./to-tickets.md) | Splitting work into tickets | replaced: [`/to-tickets`](../to-tickets.md) |
| [triage](./triage.md) | Triaging incoming issues | replaced: [`/triage`](../triage.md) |
| [wait-what](./wait-what.md) | Explaining again | unchanged |
| [wayfinder](./wayfinder.md) | A map for large work | replaced: [`/wayfinder`](../wayfinder.md) |
| [wizard](./wizard.md) | An interactive step wizard | unchanged |
| [writing-for-agents](./writing-for-agents.md) | Documents for agents | unchanged |

## See also {#see-also}

- [Map of skills and roles](../index.md): the project skills and orchestration roles by stage of work.
- [Skills index](../../reference/skills.md): what the project versions change compared with upstream.
- [Skill discovery](../../runtime-discovery.md): the directories agents load skills from.
- [Skill profiles](../../getting-started/settings/skill-profiles.md): how to set the skill set of the project and of a role.
- [Updating](../../guides/update.md): how to get a new harness version into a project.
