# RCA phase

Read when the RCA phase of `SKILL.md` starts on an error stop. Redact every secret first, as the
skill's Redact section requires, in each step below.

## 1. Cause tree

Build a tree of causes from the exact symptom down to the root cause. A why-chain is one path
through this tree; the tree also keeps every cause you ruled out, so the reader sees what was
checked and what was not.

At each node, ask "why did this happen?" and list every candidate cause you can name, not only the
first one: the code path, the configuration, the input or report, the data, the installed harness
version, and the environment. Give each candidate one status:

- `confirmed` — evidence shows that it happened.
- `refuted` — evidence shows that it did not happen.
- `open` — not checked yet. Write the next check that decides it: a command, a file to read, or
  data to request from a human.

Evidence is one of three kinds: a command with its output, a log line, or a code line as
`path:line`. A candidate without evidence is `open`, never `confirmed` or `refuted`.

Check the cheapest candidates first. Expand only a `confirmed` node; a `refuted` node stays a leaf
with its evidence. If two candidates at one level are both `confirmed`, expand both. Go at most five
levels deep.

Stop a branch at the first cause that harness code, a harness contract or a harness process
controls, and mark that node `root`. A remedy or error hint that misled you or did not help is
itself a harness defect: stop there.

If no candidate at a level is `confirmed`, or five levels pass without a `root` node, write
`Root cause: unresolved` with the last confirmed cause. That is a valid outcome too, but the `open`
candidates with their next checks are then required: they are the work for whoever takes the
ticket. Never list candidate causes in prose without a status and evidence or a next check.

Draw the tree as a `text` block. Number the nodes by path, and refer to long evidence by label
(`E1`, `E2`) and put it in full in the `Evidence` section:

```text
S: <exact symptom>
├─ [refuted] 1. <candidate> — <short evidence | E1>
└─ [confirmed] 2. <candidate> — <short evidence | E2>
   ├─ [confirmed, root] 2.1. <cause> — <short evidence | E3>
   └─ [open] 2.2. <candidate> — next check: <command | file | data>
```

## 2. Classify the root cause

Pick exactly one class:

- `harness` — harness code, a contract, a process, or a misleading remedy.
- `environment-or-misuse` — the environment (network, credentials, an external service, a machine
  state) or a use of the harness outside its contract.

The class decides the draft: `harness` gets a bug-ticket draft; `environment-or-misuse` gets only
the proposed FMEA entry.

## 3. Write the draft

Write the draft to `docs/tasks/rca-<symptom-slug>/rca-<symptom-slug>.md`: one folder per document,
as `.harness/instructions/artifacts.md` requires. When the bug ticket gets a number, rename the
folder and the file by the same rule. `/docs/tasks/` is gitignored: never commit the draft.

Use this template. Leave out the sections marked `harness only` for `environment-or-misuse`. For
`harness`, run step 4 before you write `Bug ticket draft`.

````markdown
# RCA: <symptom in a few words>

## Stopped ticket
<ticket link> — calling skill: <skill name, or "none: invoked directly">

## Symptom
<exact error, redacted>

## Cause tree
```text
<the tree from step 1>
```

## Root cause
<cause, or "Root cause: unresolved" with the last confirmed cause>

Class: harness | environment-or-misuse

## Next checks (only when unresolved)
- <node number>: <command | file | data that decides it>

## Evidence
E1. <command with output | log line | path:line; redacted>
E2. ...

## Proposed FMEA entry
title = "<slug matching ^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$>"
mode = "<what fails and how it shows up>"
detection = "<how the harness detects the failure>"
recovery = "<do X and retry>"
test = "<identifier of the future recovery test, or: to be written>"
residual_risk = "<what stays unmitigated>"

## Bug ticket draft (harness only)
Title: <title>
Labels: type::bug, rca::done

### Symptom
<exact error, redacted; the stopped ticket>

### Reproduction
<harness package_version and source_revision, approval_policy, steps; or "not reproduced: <reason>">

### Cause tree
<the cause tree, in full>

### Root cause
<root cause and class; when unresolved, the Next checks list>

### Evidence
<the Evidence section, in full>

### Fix direction
<what to change, or "unknown until the next checks run">

### Proposed FMEA entry
<the six keys, in a toml block>

## Decision (harness only; filled by the agent)
Target tracker: <this project's tracker | the harness tracker>
Blocks stopped ticket: no
Duplicate of:
Published: <ticket or comment link | not published: <reason>>
````

The bug-ticket body is the RCA itself, not a summary of it: the draft file is gitignored and stays on
one machine, and whoever fixes the bug reads only the ticket. Copy the cause tree and the evidence
in full.

The proposed FMEA entry has exactly the six keys above and no GUID key: only
`python scripts/fmea_catalog.py new <title>` in the harness repository generates the GUID. Never
type one by hand. The phase only proposes the entry; adding it to the catalog goes through the bug
ticket in the harness repository.

Write `recovery` as an action and a retry ("do X and retry"), never as a description of the cause.

Choose `Target tracker: the harness tracker` when the root cause is in the harness but the stopped
work runs in a target project. Leave `Blocks stopped ticket: no`: the human decides the stopped
work's route, and the phase never changes its labels.

## 4. Search for a duplicate (harness only)

Before you write the bug-ticket draft, search the open `type::bug` tickets of the target tracker
for the same root cause. Use "List issues" from `.harness/instructions/issue-tracker.md` for that
tracker with `--label type::bug` and the open state; for the local markdown tracker, search
`.scratch/*/issues/`. Match on the root cause or the FMEA `title`, never on the symptom alone.

On a match, replace `Bug ticket draft` with a `Comment draft` for the existing ticket: the new
symptom, the cause tree and the evidence. Set `Duplicate of: #<N>`.

When the search cannot run (for example, the sandbox blocks the tracker host), write
`Duplicate search: not run (<reason>)` in the draft. Never skip it silently.

## 5. Publish the RCA draft

Publish a `Class: harness` draft at once, without asking: an error stop already calls the human, and
the bug ticket is how the stop reaches them. A `Class: environment-or-misuse` draft has nothing to
publish: the draft with its FMEA entry is the outcome. Record the link, or the reason the
publication failed, in `Published:`; a failed publication leaves the draft for the human and is
not retried by hand.

The labels `type::bug` and `rca::done` must exist in the target tracker: `gh issue create --label`
fails on a missing label, and GitLab creates one with a default color. Run `/setup-labels` first
when they are missing.

Follow the tracker's commands in `.harness/instructions/issue-tracker.md`:

- **New ticket.** Write the bug-ticket title and body to a draft file, then run "Create an issue"
  with `--body-file <path>` (GitHub) or `--description-file <path>` (GitLab) and the labels
  `type::bug` and `rca::done`. For the local markdown tracker, create the issue file with a
  `Labels: type::bug, rca::done` line.
- **Duplicate.** Write the comment to `.harness/.sandboxes/pr_body/issue-comment-<N>-<slug>.md` and
  run "Comment on an issue", as `.claude/rules/git-delivery.md` requires: one publication command
  per shell call, and delete the file only after the command succeeds.
- **`Blocks stopped ticket: yes`**, set only by the human later: give the stopped ticket
  `status::blocked` with "Replace the status label", so it keeps exactly one `status::*` label, and
  add a `Blocked by #<bug>` line to its body. On GitHub, also add the native dependency edge from
  "Blocking" in the same guide.

## 6. Return

End with the fixed line from `SKILL.md`:
`RCA draft: <path>; bug ticket: <link | none: <reason>>. Continue with the next free ticket.`
