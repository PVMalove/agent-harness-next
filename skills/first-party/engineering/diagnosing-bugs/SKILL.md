---
name: diagnosing-bugs
description: Diagnoses hard bugs and performance regressions through a red feedback loop. Use when something is broken, flaky or slow; use /tdd once the cause is known.
---

# Diagnosing Bugs

A discipline for hard bugs. Skip phases only when explicitly justified.

When exploring the codebase, read `CONTEXT.md` (if it exists) to get a clear mental model of the relevant modules, and check ADRs in the area you're touching.

## Project memory (interactive sessions)

After capturing the symptom and before ranking hypotheses, if project memory is enabled, run
`harness memory search . "<symptom, error and affected module>"` once for relevant past fixes.
Use the installed equivalent from `.harness/instructions/project-memory.md` when the packager CLI is
absent. Follow that guide for configuration, search-result and pointer statuses, source validation
and graceful fallback. Use pointers to propose hypotheses; the reproduction
loop must still prove the cause. In an orchestration dispatch, use the supplied Context Package
and escalate missing evidence instead of invoking memory search.

## Redact

This skill has you show commands, outputs and captured artifacts. **Redact every secret first** — write `<REDACTED>` in its place. Build loops against env vars, so the credential stays in the environment rather than in what you show. Captured artifacts carry auth headers: quote only the lines that carry the signal.

If the redacted output is not enough to diagnose the bug, say so and ask the user.

## RCA phase — on an error stop

Enter this phase only on an **error stop**: any call to a human caused by an error — a hook block,
an unexpected failure, or a dead end with no analysed way forward. Ordinary questions do not enter
it: an unclear requirement, a choice of solution, or a planned confirmation gate (opening a PR,
creating a ticket, a merge). An error that carries a `FMEA: <guid> (<title>)` line first gets at
most two attempts of that entry's recovery; enter the phase only if the failure remains. An error
without that line enters the phase at once.

The phase is a separate entry, not a step after Phases 1–6, and this is the explicit justification
for skipping them: it fixes nothing. The fix comes later, through a bug ticket and `/tdd`.

Follow [references/rca.md](references/rca.md). [Redact](#redact) applies to every evidence line,
to the draft and to everything you show.

The phase files its bug ticket, or comments on the duplicate, without asking, and ends with exactly
this line to the calling skill:
`RCA draft: <path>; bug ticket: <link | none: <reason>>. Continue with the next free ticket.` The
phase never selects or takes the next ticket itself. When a human invoked this skill directly, with no calling skill, report the draft
path and stop.

## As the diagnostician of a bugfix batch

In an orchestration dispatch with the role `diagnostician` (the first role of a bugfix batch, which
has no architect), follow the role contract `.harness/orchestration/roles/diagnostician.md`:

- **The ticket has the label `rca::done`.** Carry over its cause tree and "Root cause" section
  instead of repeating the diagnosis, and report the root cause with `source: ticket-rca` as a
  verbatim copy of that section.
- **The ticket has no label `rca::done`.** Run Phases 1–4. From Phase 5 write only the failing
  regression test and watch it fail; never apply the fix. Report the root cause with
  `source: diagnosed`.

Commit the test only inside the project's `test_paths` and report it as `red_test`; the coordinator
runs it on the batch base and accepts the report only when it fails. Phase 6 and the fix belong to
the developer after the confirm-cause decision. The RCA phase on an error stop does not change.

## Phase 1 — Build a feedback loop

**This is the skill.** Everything else is mechanical. If you have a **tight** pass/fail signal for the bug — one that goes red on _this_ bug — you will find the cause; bisection, hypothesis-testing, and instrumentation all just consume it. If you don't have one, no amount of staring at code will save you.

Spend disproportionate effort here.

### Construct one

Start with a **failing test** at whatever seam reaches the bug — unit, integration, e2e. If it gives no red loop — the bug sits outside any test seam, it's flaky, or it's a performance regression — read [references/feedback-loops.md](references/feedback-loops.md) for the other ways to build one, in order, and for the flaky and perf branches.

Build the right feedback loop, and the bug is 90% fixed.

### Tighten the loop

Treat the loop as a product. Once you have _a_ loop, **tighten** it:

- Can I make it faster? (Cache setup, skip unrelated init, narrow the test scope.)
- Can I make the signal sharper? (Assert on the specific symptom, not "didn't crash".)
- Can I make it more deterministic? (Pin time, seed RNG, isolate filesystem, freeze network.)

A 30-second flaky loop is barely better than no loop; a 2-second deterministic one is tight — a debugging superpower.

### When you genuinely cannot build a loop

Stop and say so explicitly. List what you tried. Ask the user for: (a) access to whatever environment reproduces it, (b) a redacted captured artifact (HAR file, log dump, core dump, screen recording with timestamps), or (c) permission to add temporary production instrumentation. Do **not** proceed to hypothesise without a loop.

### Completion criterion — a tight loop that goes red

Phase 1 is done when the loop is **tight** and **red-capable**: you can name **one command** — a script path, a test invocation, a curl — that you have **already run at least once** (show the invocation and its output, redacted), and that is:

- [ ] **Red-capable** — it drives the actual bug code path and asserts the **user's exact symptom**, so it can go red on this bug and green once fixed. Not "runs without erroring" — it must be able to _catch this specific bug_.
- [ ] **Deterministic** — same verdict every run (flaky bugs: a pinned, high reproduction rate, per [references/feedback-loops.md](references/feedback-loops.md)).
- [ ] **Fast** — seconds, not minutes.
- [ ] **Agent-runnable** — you can run it unattended; a human in the loop only via `scripts/hitl-loop.template.sh`.

If you catch yourself reading code to build a theory before this command exists, **stop — jumping straight to a hypothesis is the exact failure this skill prevents.** No red-capable command, no Phase 2.

## Phase 2 — Reproduce + minimise

Run the loop. Watch it go red — the bug appears.

Confirm:

- [ ] The loop produces the failure mode the **user** described — not a different failure that happens to be nearby. Wrong bug = wrong fix.
- [ ] The failure is reproducible across multiple runs (or, for non-deterministic bugs, reproducible at a high enough rate to debug against).
- [ ] You have captured the exact symptom (error message, wrong output, slow timing) so later phases can verify the fix actually addresses it.

### Minimise

Once it's red, shrink the repro to the **smallest scenario that still goes red**. Cut inputs, callers, config, data, and steps **one at a time**, re-running the loop after each cut — keep only what's load-bearing for the failure.

Why bother: a minimal repro shrinks the hypothesis space in Phase 3 (fewer moving parts left to suspect) and becomes the clean regression test in Phase 5.

Done when **every remaining element is load-bearing** — removing any one of them makes the loop go green.

Do not proceed until you have reproduced **and** minimised.

## Phase 3 — Hypothesise

Generate **3–5 ranked hypotheses** before testing any of them. Single-hypothesis generation anchors on the first plausible idea.

Each hypothesis must be **falsifiable**: state the prediction it makes.

> Format: "If <X> is the cause, then <changing Y> will make the bug disappear / <changing Z> will make it worse."

If you cannot state the prediction, the hypothesis is a vibe — discard or sharpen it.

**Show the ranked list to the user before testing.** They often have domain knowledge that re-ranks instantly ("we just deployed a change to #3"), or know hypotheses they've already ruled out. Cheap checkpoint, big time saver. Don't block on it — proceed with your ranking if the user is AFK.

## Phase 4 — Instrument

Each probe must map to a specific prediction from Phase 3. **Change one variable at a time.**

Tool preference:

1. **Debugger / REPL inspection** if the env supports it. One breakpoint beats ten logs.
2. **Targeted logs** at the boundaries that distinguish hypotheses.
3. Never "log everything and grep".

**Tag every debug log** with a unique prefix, e.g. `[DEBUG-a4f2]`. Cleanup at the end becomes a single grep. Untagged logs survive; tagged logs die.

**Perf branch.** For a performance regression, follow the perf branch in [references/feedback-loops.md](references/feedback-loops.md): measure first, fix second.

## Phase 5 — Fix + regression test

Write the regression test **before the fix** — but only if there is a **correct seam** for it.

A correct seam is one where the test exercises the **real bug pattern** as it occurs at the call site. If the only available seam is too shallow (single-caller test when the bug needs multiple callers, unit test that can't replicate the chain that triggered the bug), a regression test there gives false confidence.

**If no correct seam exists, that itself is the finding.** Note it. The codebase architecture is preventing the bug from being locked down. Flag this for the next phase.

If a correct seam exists:

1. Turn the minimised repro into a failing test at that seam.
2. Watch it fail.
3. Apply the fix on the ticket's issue branch (`.claude/rules/git-delivery.md`, Issue First).
4. Watch it pass.
5. Re-run the Phase 1 feedback loop against the original (un-minimised) scenario.

## Phase 6 — Cleanup + post-mortem

Required before declaring done:

- [ ] Original repro no longer reproduces (re-run the Phase 1 loop)
- [ ] Regression test passes (or absence of seam is documented)
- [ ] All `[DEBUG-...]` instrumentation removed (`grep` the prefix)
- [ ] Throwaway prototypes deleted (or moved to a clearly-marked debug location)
- [ ] The hypothesis that turned out correct is stated in the commit / PR message — so the next debugger learns

**Then ask: what would have prevented this bug?** If the answer involves architectural change (no good test seam, tangled callers, hidden coupling) hand off to the `/improve-codebase-architecture` skill with the specifics. Make the recommendation **after** the fix is in, not before — you have more information now than when you started.
