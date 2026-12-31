# resolving-merge-conflicts — Resolving Git conflicts

## 1. Name and localization

- **English name:** `resolving-merge-conflicts`
- **Translation:** Resolving Git conflicts.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/resolving-merge-conflicts/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Resolves a conflict of an unfinished merge or rebase. For every conflict the skill finds out why each
change was made: it reads the commit messages, the PRs and the tickets. It keeps both intents, and when
they are incompatible it picks the one that matches the goal of the merge and names the trade-off. Then it
runs the project checks and finishes the merge or rebase. It never cancels the operation: the `--abort` flag is forbidden.

## 3. Application

The model can choose the skill itself, and you can call it with `/resolving-merge-conflicts`. The source
`SKILL.md` defines the order of steps, the entry conditions and the limits. This page only describes the
pinned upstream version briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [The Conflict Resolver role](../conflict-resolver.md): how orchestration resolves a conflict with the integration branch.
- [Git workflow](../../agents/git-workflow.md): branches, commits, the PR body template and ticket closure.
- [Publication and PR](../../guides/orchestration/publish.md): what orchestration does with an accepted candidate.
- [/diagnosing-bugs](../diagnosing-bugs.md): the project version with a memory search and the RCA phase.
- [block-direct-master](../../hooks/block-direct-master.md): which commits and pushes to protected branches are blocked.
