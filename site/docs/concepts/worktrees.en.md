# Worktrees

You do not need several clones of the repository to run several tasks at once. A Git worktree is a
second working copy of the same repository on another branch: the files are separate, the history is
shared.

## When

- A long task is running, and you need to look at or check another branch.
- Two agents work in parallel, and each needs its own clean directory.
- You need a run that must not touch the uncommitted changes of the main work.

A worktree is created only at the explicit request of a human. An agent that creates a worktree on its
own changes the structure of its workspace, which the human did not ask for.

## Native worktrees

Runtimes can create and remove worktrees with their own tools. For the `EnterWorktree` tool of Claude
Code, the [`check-worktree-branch-name`](../hooks/check-worktree-branch-name.md) hook checks the branch
name: it must match the `branch_pattern` of the project, as in a normal branch creation. Hooks do not
check `git worktree add -b`, so watch the branch name in that command yourself.

## Coordinator and the ticket worktree

[`/implement`](../guides/implement.md) creates the worktree before it plans the batch: a batch refuses
to work with a worktree that is not in the list of working copies. The base is the integration branch
of the ticket, not the current branch. For a ticket without an epic, the base is `base_branch`. The
`harness-runtime` process creates the worktree at the coordinator's command, by default in
`.harness/.sandboxes/worktrees/`.

- The work runs in the ticket's own worktree; the main copy stays clean.
- `harness health` has a separate check for orphaned worktree directories, that is, those that are neither
  in `git worktree list` nor in an open batch. An abandoned directory therefore does not go unnoticed.
- `harness worktree-remove` removes a managed worktree and keeps the branch: removing the directory must
  not lose work.

## Prepare a worktree for work {#prepare}

| Command | Purpose |
| --- | --- |
| `harness worktree-venv` | Links the environment of the main checkout when `uv.lock` and `pyproject.toml` match |
| `harness worktree-skills` | Applies the `interactive` skill profile of the main checkout to a worktree created by the user; changes nothing when the profile is not set |
| `harness worktree-profile` | Leaves only the skills, rules and agents of the chosen [flow](../guides/custom-flows.md) profile in the worktree |

All three take the repository path and the worktree path. The
[CLI reference](../reference/cli.md#worktree-skills) describes the flags and refusals.

## What goes into a worktree

A worktree receives the project snapshot and the contracts for agents, that is, everything that
describes the project. Operational data is not copied: the [project memory](memory.md) index, the
[Repo Map](repo-map.md) cache and the orchestration records are shared by the whole repository.

From a worktree the memory index is read-only, and the commands that change it refuse to run. A copy of
the index per worktree would quickly diverge from the original, and the search needs the whole corpus
anyway. Writes to the index are protected against parallel processes, so two simultaneous builds do not
corrupt it.

<span id="next"></span>

## See also {#see-also}

- [Parallel work: git worktrees](../agents/worktrees.md): the full rules for agents and the cleanup order.
- [Workflow](../guides/workflow.md): how to get from a task to a PR.
- [Several flows in one project](../guides/flow/multiple.md): resource profiles for different tickets.
- [CLI and configuration](../reference/cli.md): all `worktree-*` commands and `branch-delete`.
- [Diagnostics and state](../guides/orchestration/operations.md): how to find and sort out unfinished work.
- [Troubleshooting](../guides/troubleshooting.md): what to do about typical failures.
