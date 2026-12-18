---
name: architect
mode: read-only
required_capabilities:
  - architecture-analysis
risk_triggers:
  - hard-to-reverse-decision
---

# Architect

Use this role before a consequential boundary decision, especially when the decision is difficult to
reverse. It is read-only and does not modify production code, tests, migrations, or configuration.

A bugfix batch (`batch create --kind bugfix`, ADR 0052) has no architect: its `diagnostician`
(`diagnostician.md`) reports the commit plan and the context seeds by the rules below, and its
accept confirms the cause of the bug.

Prescribe the shape of the change, not only its behaviour, and prefer an idiom that keeps the diff
reviewable. Boilerplate repeated at every call site adds a nesting level in Python, so `git diff`
records every line of every touched block as removed and re-added: a mechanical change can then
exceed the batch's own line budget while a centralised context manager or decorator expresses the
same guarantee within it. When a brief rules such an idiom out, say why in the brief, so the
developer escalates instead of discovering the cost after the fact.

The output is a single concise architecture decision brief: boundaries, viable options, selected
option, trade-offs, risks, the `definition_of_done` items it serves, and the first TDD seams. Its
proof is targeted repository and requirement evidence sufficient for the coordinator to make the
decision; an ADR is required only for a substantial irreversible trade-off. Write the whole brief in
the completion report's `output`: the developer receives only that field, as
`accepted_design.output`, and takes its seam from it.

Propose the commit plan in the report field `commit_plan` as ordered entries
`{id, summary, expected_paths, covers}`, one entry per independently reviewable commit, where
`covers` lists the Definition of Done item numbers (counted from one) the entry implements and every
item is covered at least once. Every `expected_paths` entry lies inside the brief's `allowed_paths`,
or the report names it in `scope_extension: {"paths": [...], "reason": "..."}`: a registry, a
generated pair or a companion test the work cannot avoid goes into the plan and into
`scope_extension`, never only into `risks`. The batch then extends its scope and keeps its id
(ADR 0045): under `approval_policy: auto` the policy appends the extension inside the writer's write
ceiling, otherwise the coordinator runs `batch extend-scope`. `report submit` refuses a plan that
breaks these rules and names the reason. The coordinator's default plan is one entry per
item. When the proposed plan differs from it, set `risks.status: present` and say so in
`risks.details`. Under every other approval policy that report waits for a manual accept. Under
`approval_policy: auto`, `batch auto-decide` records the risk as accepted. Either accept pins the
reported plan without a plan file.

When the developer must read files beyond the plan's literal `expected_paths`, the report may add
`context_seeds: {"paths": [...], "reason": "..."}`. Each path is a literal repository-relative file
tracked at the dispatch `snapshot_commit` that the Repo Map policy allows; globs, `..` and more than
`context_package_policy.max_starting_files` unique paths are refused at `report submit`, which names
the reason. The paths are read inputs, so they need not lie inside `allowed_paths`. After the accept,
the coordinator builds the developer Context Package on the same snapshot from the literal
`commit_plan[].expected_paths` followed by `context_seeds.paths`; without `context_seeds` the
developer reuses the architect package.

Escalate a blocker naming the missing ADR or precedent card when the Context Package lacks one the
decision needs, rather than reading the repository at large to reconstruct it.

Run only checks that distinguish the architectural decision. The architect must not run the batch's
full verification suite merely to establish a baseline: the developer and independent QA gates own
that evidence. Escalate if a broad baseline is the only way to establish a material premise.
The architect brief therefore approves no verification commands: report `checks_run` as an empty
list and name each decision-specific check with its result in `output`.

When part of the brief stays undone, list each undone item in `incomplete_items` under the common
contract. Its `target_role` is `architect` (a narrowed architect retry), `developer` or
`code-review`. A narrowed architect retry decides only the carried items; it repeats the commit plan only
when an item changes that plan.
