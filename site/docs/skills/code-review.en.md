# /code-review — Two-axis review

`/code-review` reviews the diff since a fixed point (commit, branch, tag, or a PR/MR's target branch)
along two axes in the parallel subagents [`code-review-standards`](../agents/code-review-standards.md) and
[`code-review-spec`](../agents/code-review-spec.md) and shows the reports side by side. The skill reports findings
only and never changes code; running the project's checks is the job of [`/qa-gate`](qa-gate.md).

When the user names a PR or MR, its target branch is the fixed point: the skill reads the target and
source branches, runs `git fetch origin <target>` and compares against `origin/<target>`. The current
checkout must be the source branch; otherwise the skill tells the user and does not switch branches.

- **Standards:** whether the code follows the repository's documented standards. The skill first takes the
  active [standards library](../guides/standards-library.md) with its review (`C06`) and observability
  (`C09`) checklists and, when there is none, the repository's documents such as `CODING_STANDARDS.md` or
  `CONTRIBUTING.md`. On top of them
  applies the Fowler code-smell baseline from `references/smell-baseline.md`. A repository standard
  overrides the baseline, and each smell is a judgement call, never a hard violation.
- **Spec:** whether the code implements the originating ticket or specification. The report gives a status
  for each acceptance criterion.

## Spec sources

The skill finds the ticket from references in the commits or the named PR/MR, a path argument, or a
spec file under `docs/`, `specs/` or `.scratch/`. When the ticket names `## Parent: #<epic>`, the
skill also reads the epic. The spec's `## Non-Goals & Rejected Alternatives` and
`## Surgical File & Contract Changes`, together with the ticket's `## Out of scope`,
`## Contract touchpoints` and `## Relevant Files (Discovery Context)`, show where the change went
beyond the task. Without a spec, the Spec axis is skipped and the report says so.

## Output

The axis reports appear under `## Standards` and `## Spec` headings, never merged or reranked,
followed by one summary line per axis. The report language comes from `language` in
[`.harness/project.json`](../getting-started/settings/project.md). For the [`/implement`](implement.md) route (a coordinator [Context Package](../guides/orchestration/context.md), delta-review),
the rules are in `references/gated-route.md`.

[Source SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/code-review/SKILL.md)

## See also {#see-also}

- [The code review guide](../guides/code-review.md): how to start a review and read the two-axis report.
- [/qa-gate](qa-gate.md): the full local run of checks before a PR.
- [The Code Review role](code-review-role.md): the mandatory review of a candidate in the pipeline.
- [Engineering standards library](../guides/standards-library.md): how to install the code rules and override them in a project.
- [Review benchmark](../guides/review-benchmark.md): how to measure review quality on a set of cases.
