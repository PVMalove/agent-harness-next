# Map of agents and guides

This section holds the instructions that agents work by and the descriptions of the project subagents.

The artifacts, git-workflow, issue-tracker, test-author, triage-labels and worktrees pages match the templates in
`harness/project/instructions/`. The [`engineering-suite`](../harness-guide.md) capability deploys these templates
to `.harness/instructions/` of your project, and agents read them there. The same directory holds three more
instructions that have no page of their own in this section:

- `project-memory.md` — searching the [project memory](../concepts/memory.md);
- `container-executor.md` — [running checks in a container](../getting-started/settings/container.md); the
  `backend-orchestration` capability installs this file;
- `agent-prompt.md` — the project defaults for the architecture invariants and the implementation discipline. The
  task board of the [web console](../demo/index.md) adds them to a ticket's "Agent prompt" when the epic has no such
  sections.

The `releases.md` and `console-web-home-checklist.md` pages belong only to the repository of the harness itself.
They, this map and the subagent descriptions are not copied to a project.

## Subagents

Project subagents from `harness/project/agents/`. The code-review-standards, code-review-spec,
and pr-composer descriptions contain the name and localization, the full manifest, and the
contracts. The test-author subagent is described by a guide: configuration, protection, and the call contract.
In the menu its page is in the "QA and tests" tab, next to the [TDD guide](../guides/tdd.md).

| Agent | Purpose |
| --- | --- |
| [code-review-standards](code-review-standards.md) | The Standards axis of the `code-review` skill: compliance with repository standards and Fowler smells. |
| [code-review-spec](code-review-spec.md) | The Spec axis of the `code-review` skill: completeness of the implementation and scope creep. |
| [pr-composer](pr-composer.md) | Fills in the PR body from the project template and returns the file path. |
| [test-author](test-author.md) | Writes one behavior Red test in the protected test zone and runs it through the isolated runner. |

## Process and Git

| Document | Contents |
| --- | --- |
| [git-workflow](git-workflow.md) | Branches, commits, PRs, and ticket closure. |
| [issue-tracker](issue-tracker.md) | Working with the issue tracker. |
| [triage-labels](triage-labels.md) | Triage labels and their colors. |
| [worktrees](worktrees.md) | Parallel work in Git worktrees. |

## Artifacts and releases

| Document | Contents |
| --- | --- |
| [artifacts](artifacts.md) | Temporary artifacts and where to put them. |
| [releases](releases.md) | Version release and GitHub Release. |

## Acceptance

| Document | Contents |
| --- | --- |
| [console-web-home-checklist](console-web-home-checklist.md) | Manual acceptance of the Home page of the web console SPA. |

<span id="related-documents"></span>

## See also {#see-also}

- [Map of skills and roles](../skills/index.md): the project skills and orchestration roles by stage of work.
- [Hooks map](../hooks/index.md): which agent actions the hooks check.
- [Workflow](../guides/workflow.md): the order of the skills from an idea to the merge.
- [Project memory](../concepts/memory.md): searching past decisions and fixes.
- [project.json settings](../getting-started/settings/project.md): the tracker, branch and check fields.
