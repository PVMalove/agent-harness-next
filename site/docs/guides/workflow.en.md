# Workflow {#workflow-guide}

Choose a route from the current state of the task. After implementation, the agent checks the result
and publishes the issue branch. Opening a PR needs separate confirmation; a person performs the merge.

## Where to start {#entries}

- **You have a bug or a small ticket.** Run [`/triage`](../skills/triage.md) to clarify requirements, blockers and execution mode.
  For an `afk` ticket labeled `pipeline::fast`, use [/fast-implement](fast-implement.md).
  If the cause of the bug has to be proved first, take the [`/fix-bug` route](#bug).
- **You have an idea or unclear requirements.** Start with [/grilling](../skills/grilling.md).
  In an existing repository, [/grill-with-docs](../skills/grill-with-docs.md) also records decisions.
- **The work is large and the route is uncertain.** [/wayfinder](../skills/wayfinder.md) helps work through
  decisions across sessions. After agreement, hand the result to [`/to-spec`](../skills/to-spec.md).
- **You have an approved specification.** [`/to-tickets`](../skills/to-tickets.md) splits it into independently verifiable tasks.

If you are unsure about the route, [/ask-matt](../skills/ask-matt.md) helps choose an entry point.

## Stages and results {#steps}

1. **Explore the idea.** Agree on the goal, scope and open questions.
2. **Write the specification.** `/to-spec` saves the agreed specification locally;
   [`/publish-epic`](../skills/publish-epic.md) publishes it as an epic and creates the integration branch.
3. **Prepare tickets.** `/to-tickets` proposes slices, dependencies and estimates before publishing.
4. **Implement and check.** [`/implement`](implement.md) takes roles through orchestration gates;
   `/fast-implement` handles a small task in the current session; [`/to-guide`](../skills/to-guide.md) prepares
   instructions for a person.
5. **Prepare the PR.** After publishing the branch, invoke
   [`/to-pull-requests`](../skills/to-pull-requests.md) separately.
   The agent checks the branch and QA evidence and asks to open the PR. A person performs the merge.

A ready ticket does not need to repeat design and specification.

When the epic is closed, invoke [`/delivery-stats`](../skills/delivery-stats.md): the skill counts tokens, the
estimated cost and the amount of code for each ticket of the epic.

<figure class="ah-diagram">
  <div class="ah-diagram-bar">
    <figcaption>Which commands lead from each entry point to the merge, and what is skipped.</figcaption>
    <button class="ah-diagram-expand" type="button" aria-haspopup="dialog">Expand</button>
    <a class="ah-diagram-open" href="../../assets/diagrams/workflow-entries.html" target="_blank" rel="noopener">Open separately ↗</a>
  </div>
  <iframe class="ah-diagram-frame" data-theme-sync src="../../assets/diagrams/workflow-entries.html" title="Entry points and the five workflow steps" loading="lazy"></iframe>
</figure>

## Exploring the idea {#idea}

[`/grill-me`](../skills/grill-me.md) supports discussion without a repository. `/grill-with-docs` works in an existing project
and records terminology and decisions. `/domain-modeling` clarifies the domain in `CONTEXT.md`;
an ADR records an agreed architectural choice that is hard to reverse.

The result is an agreed goal, scope and decisions that `/to-spec` can use.
Detailed questions and rules belong in the [skills catalog](../skills/index.md).

## Specification {#spec}

`/to-spec` carries over grilling decisions and uses approved Discovery Context. Approve the
specification path and verification. Choose a displayed option for each new decision. If blockers
remain, you can explicitly request a draft. Then run `/publish-epic`
to publish the epic and [set up its integration branch](../agents/git-workflow.md) before decomposing it into child tickets.

## Tickets {#tickets}

Each ticket must deliver a verifiable result. A dependency is needed when work requires another
ticket's result; overlapping files alone do not establish a blocker.

`/to-tickets` agrees on slices and estimates, then publishes tasks. Labels `hitl` and `afk`
choose the implementer. An `afk` ticket also gets `pipeline::fast` or `pipeline::full`: that label
chooses the route. A ready task receives
`status::ready`; a task with an open blocker receives `status::blocked`. The [Labels](../reference/labels.md)
page lists all values.

<figure class="ah-diagram">
  <div class="ah-diagram-bar">
    <figcaption>How a ticket moves through the labels <code>status::ready</code>, <code>status::in-progress</code>, and <code>status::blocked</code>.</figcaption>
    <button class="ah-diagram-expand" type="button" aria-haspopup="dialog">Expand</button>
    <a class="ah-diagram-open" href="../../assets/diagrams/ticket-status.html" target="_blank" rel="noopener">Open separately ↗</a>
  </div>
  <iframe class="ah-diagram-frame" data-theme-sync src="../../assets/diagrams/ticket-status.html" title="The state label of a ticket" loading="lazy"></iframe>
</figure>

## Fixing a bug {#bug}

[/fix-bug](fix-bug.md) takes a bug through a separate bugfix batch, because its cause has to
be proved first. The command works only in a project with `backend-orchestration`; without it, use
`/fast-implement`. If the cause is still unclear, start with
[/diagnosing-bugs](../skills/diagnosing-bugs.md): it builds a red feedback loop and finds the cause
before any code change.

1. **Red test.** The `diagnostician` role writes a test that reproduces the bug. The test must fail on
   base: a test that is green on base is rejected.
2. **Cause.** The developer starts only after the `confirm-cause` decision. The `auto` policy takes it
   itself when the cause matches the ticket's RCA; a hotfix always waits for a human.
3. **Fix.** The developer fixes the code, the fix goes through review, the `changelog` stage adds a
   `patch`/`Fixed` fragment, then QA and publish follow.

## Context for roles {#discovery}

With `backend-orchestration` enabled, the coordinator prepares a [Context Package](../concepts/context.md):
a pinned set of sources, tests and decisions for a role. It checks package freshness before dispatching the role.
See the [orchestration guide](../backend-orchestration.md) for setup and execution.

<span id="next"></span>

## See also {#see-also}

- [/implement](implement.md): how the coordinator takes a ticket through roles and gates.
- [/fast-implement](fast-implement.md): how a small ticket is done in one session.
- [Full examples](examples.md): the same routes on concrete tasks.
- [QA gate and Release Gate](qa-gate.md): what is checked before the PR and before the merge.
- [Git workflow](../agents/git-workflow.md): the branch, commit and PR rules the agent follows.
- [Troubleshooting](troubleshooting.md): what to do when a hook or a command refuses.
