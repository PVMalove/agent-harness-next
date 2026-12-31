# /fast-implement

`/fast-implement` is a single-pass route without a coordinator, an architect, independent QA, or
approval gates. The current session writes the implementation. The route is for a small task whose
direction is not under discussion.

## When to use

- The ticket is labeled `afk` and `pipeline::fast`. This is a small scope, by default up to three story
  points.
- The task fits within one verifiable boundary and does not need independent verification by a
  separate role.
- A `hitl` ticket never goes through this route: for it there is [`/to-guide`](../skills/to-guide.md), where a human does the
  implementation.

If the command receives an epic instead of a ticket, it takes the first suitable ticket on the
frontier, that is, the list of the epic's child tickets that are ready for work. A suitable ticket is
open, not blocked, not taken by anyone, and labeled `pipeline::fast` together with `afk`. If a ticket
named explicitly has no `pipeline::fast` label, the command stops and suggests `/implement`. If neither a ticket nor
an epic is named, the agent asks for an existing ticket.

## Pre-flight

1. **Resolve the ticket.** An explicit `hitl` ticket stops the work and points to `/to-guide`; an
   explicit `afk` ticket without `pipeline::fast` stops it and points to `/implement`.
2. **Check blockers.** An open blocker stops the work, and the ticket must be marked
   `status::blocked`.
3. **Mark it in progress, before the branch and any edits.** Replace the current `status::*` with
   `status::in-progress`:

   ```bash
   gh issue edit 102 --remove-label status::ready --remove-label status::blocked \
     --add-label status::in-progress
   ```

   Then check that `status::in-progress` is the only state label. A failed write is a stop, not a
   reason to continue without the label.
4. **Branch.** Create an issue branch from the ticket's integration branch; the name must match the
   project's `branch_pattern` and must not match the protected branches.

## Steps

1. **Agree on the seam and start with a test.** The agent names the public seam through which it will check the
   behavior and waits for your confirmation. Then it writes a failing test per [`/tdd`](tdd.md).
2. **Implementation.** The agent writes the minimum code to make the test green, then refactors without changing
   behavior. Along the way it runs single tests and the checks from the ticket criteria.
3. **Review by consent.** The agent offers [`/code-review`](code-review.md). If you decline, it records the
   refusal explicitly.
4. **Commit and push.** After separate consent, the agent makes a semantic commit, pushes the issue branch and
   reports the hash and the push result.
5. **Offer publication.** The agent names [`/to-pull-requests`](../skills/to-pull-requests.md) and stops: a human
   invokes that command. [`/qa-gate`](qa-gate.md) runs the full set of checks before the PR is opened.

<figure class="ah-diagram">
  <div class="ah-diagram-bar">
    <figcaption>Route selection by ticket labels and the five steps of the single-pass path.</figcaption>
    <button class="ah-diagram-expand" type="button" aria-haspopup="dialog">Expand</button>
    <a class="ah-diagram-open" href="../../assets/diagrams/fast-implement-route.html" target="_blank" rel="noopener">Open separately ↗</a>
  </div>
  <iframe class="ah-diagram-frame" data-theme-sync src="../../assets/diagrams/fast-implement-route.html" title="/fast-implement: route and steps" loading="lazy"></iframe>
</figure>

## How it differs from /implement

| Aspect | `/fast-implement` | `/implement` |
| --- | --- | --- |
| Who writes the code | the current session | dispatched roles managed by the coordinator |
| Gates | none | architect → developer → code-review → qa → publish |
| Approval | human consent for review, commit, and push | approval at every gate by policy |
| Independent QA | no, `/qa-gate` does the full run before the PR | yes, clean-room on the pinned candidate |
| Artifacts | a commit in the issue branch | candidate commit, brief, reports, ledger |
| Requires capability | no | `backend-orchestration` |

<span id="next"></span>

## See also {#see-also}

- [/implement](implement.md): the full route with independent roles and QA.
- [/fix-bug](fix-bug.md): the route for a bug whose cause has to be proved.
- [Test-author settings](../getting-started/settings/test-author.md): how to give the tests to a separate protected subagent.
- [The fast-implement skill](../skills/fast-implement.md): the exact order of the steps the agent performs.
- [Error stops and RCA](../concepts/error-stops.md): what the agent does when an error does not clear by itself.
