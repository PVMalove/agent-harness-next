# How Harness works

Harness installs skills, rules, hooks and documents for agent work into a project.
The CLI copies the chosen capability into the repository; the project then uses its own snapshot.
Updates are applied separately after reviewing changes.

This page gives the overall map. Detailed instructions live in the topic chapters, and the texts of individual
contracts live in the catalogs of [skills](skills/index.md), [hooks](hooks/index.md) and
[agents](agents/index.md).

## What an installation contains

- **Skills** describe agent workflows and invocation conditions. The runtime discovers them through
  native project paths. A skill does not itself restrict process permissions.
- **Project rules** define branches, verification commands, tracker settings and other agreements.
  Engineering configuration lives in [`.harness/project.json`](getting-started/settings/project.md).
- **Hooks** check tool events before and after the call. Wiring depends on the runtime and trust in its
  settings, as the [Hooks and profiles](concepts/hooks.md) chapter describes.
  A hook entry in a file does not prove it actually ran.
- **[Orchestration](backend-orchestration.md)**, when selected, adds the coordinator, roles and checked
  transitions. Policies and assignments are set in
  [`.harness/orchestration.json`](getting-started/settings/orchestration/index.md).

`.harness/skills/` contains the installed set. `harness.lock` pins its contents;
`REGISTRY.md` helps locate a skill. `.claude/skills` and `.agents/skills` point to that set.
See [skill discovery](runtime-discovery.md) and [project structure](project/structure.md).

## Choose capabilities

| Capability | When to choose it |
| --- | --- |
| `project-foundation` | General skills for research, discussion, handoff and agent instructions |
| `mattpocock-suite` | The pinned upstream engineering and productivity collection |
| `engineering-suite` | Project rules, hooks and the engineering process with maintained overrides |
| `backend-orchestration` | Separate roles, approvals and independent verification; extends `engineering-suite` |

You can add engineering standards to any build: the capabilities `standards-core`, `standards-python` and
`standards-csharp`. The [standards library](guides/standards-library.md) describes what they contain.

Without an explicit choice, the CLI uses `project-foundation`. Select the capability you need;
the CLI resolves its dependencies. Selection fields and prompts belong in [Quick start](getting-started/index.md).

## Install and maintain

1. Use [start-project](skills/start-project.md) for a new idea and
   [integrate-project](skills/integrate-project.md) for an existing project. The agent first inspects the task and asks questions.
2. Before writes, review the `init`, `adopt` or `update` command, target repository and capability.
3. Run `health` after installation. `--fix` and `--online` are separate actions.
4. Update the project by the [guide](guides/update.md): inspect `diff` first, then decide what to do with local managed-file edits.
5. Preview `cleanup` before removing temporary data. Deletion requires `--apply`.
   Full Harness removal uses the separate `uninstall` command. It also shows the plan first and
   removes only with `--apply` (and `--confirm UNINSTALL`).

Ready-to-use commands are on the [Useful commands](guides/commands.md) page, flags and conditions are in the
[CLI reference](reference/cli.md), and configuration fields are in [Settings](getting-started/settings/index.md).
Harness does not write secret values to configuration or reports.

## Take a task through the workflow

The [workflow](guides/workflow.md) selects an entry point: exploring an idea, an approved specification
or an incoming ticket. [`/fast-implement`](guides/fast-implement.md) handles a small `afk` ticket labeled
`pipeline::fast`. [`/implement`](guides/implement.md) uses `backend-orchestration` roles and gates, and
[`/fix-bug`](guides/fix-bug.md) proves the cause of a bug first. [`/to-guide`](skills/to-guide.md) prepares
instructions for a person implementing the task.

Development follows [TDD](guides/tdd.md), [review](guides/code-review.md) and [QA](guides/qa-gate.md)
under the chosen route. Opening a PR requires separate confirmation. A person performs the merge.
[Examples](guides/examples.md) show complete routes.

## Context and parallel work

A [worktree](concepts/worktrees.md) separates a task's branch and files. It does not isolate processes,
network access or credentials. Worker permissions are configured and checked separately.

Record the session context in documents and the tracker so another session can continue. In orchestration, a
[Context Package](concepts/context.md) pins the role's inputs. [Repo Map](concepts/repo-map.md) provides a code
map, and the optional [project memory](concepts/memory.md) returns pointers to allowed sources.
Unavailable memory does not justify inventing past decisions.

<span id="find-details"></span>

## See also {#see-also}

- [Workflow](guides/workflow.md): which command to choose for an idea, a specification, a ticket or a bug.
- [Project structure](project/structure.md): which files appear in the repository after installation.
- [Hook policy and profiles](reference/hooks.md): which checks always apply and how to tighten the others.
- [Architecture overview](architecture/overview.md): the Python/Rust boundaries, state and execution.
- [Labels](reference/labels.md): which states a ticket goes through and who changes them.
