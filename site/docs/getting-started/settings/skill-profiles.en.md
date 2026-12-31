# Skill profiles

`.harness/skill-profiles.json` is an optional file with named skill sets. A profile defines which
skills the runtime sees in the main checkout and in a user worktree, and which skills the external
worker of each orchestration role sees. The same file sets the startup context budget. Without the
file the runtime sees the whole `.harness/skills/`, as before.

A profile narrows the skill list the runtime shows the model, but it does not restrict access: a
skill outside the profile stays in `.harness/skills/`, and an agent can read any `SKILL.md` by path.

## Who creates and reads the file {#owners}

The installer does not create the file: the project writes it, by hand or in the "Skill profiles"
step of the [`/start-project`](../../skills/start-project.md) skill. Next to it, `harness init`,
`adopt` and `update` install the schema `.harness/skill-profiles.schema.json`; set
`"$schema": "./skill-profiles.schema.json"` in the file so the editor suggests fields.

| Who | What it does with the file |
| --- | --- |
| `harness init`, `adopt`, `update` | Validate the file and build the profiles: the `.harness/skill-profiles/<profile>/` directories, the resolved file `.harness/skill-profiles.lock.json`, and the `.claude/skills` and `.agents/skills` links to the `interactive` profile. An error in the file stops the command with code 2 before the first write. |
| `harness health` | `files.skill_profiles` checks the file against the skills, roles and built directories; `files.context_budget` compares the startup context estimate with the budget. `harness health --fix` rebuilds the profile directories. |
| `harness context-budget` | Shows the startup context estimate for the full set and for each profile; writes nothing. |
| `harness worktree-skills` | Points the links of a user worktree at the `interactive` profile of the main checkout. |
| `dispatch create` | With `backend-orchestration`, pins the role's profile snapshot from the resolved file in the brief. |
| `harness uninstall` | Removes the profile directories, the resolved file and the schema; `.harness/skill-profiles.json` is kept in the backup. |

How profiles reach the runtime is described on the
[Runtime discovery](../../runtime-discovery.md) page; the commands are in the [CLI reference](../../reference/cli.md#context-budget).

## Fields {#fields}

The top level is an object. Profile, skill and role names match the pattern
`^[a-z0-9][a-z0-9_-]*$`. Keys outside the table are rejected at every level.

| Field | Validation rule |
| --- | --- |
| `$schema` | Optional string: the path to the schema. |
| `profiles` | Object "profile name → profile". |
| `profiles.<profile>.skills` | Required non-empty array of unique skill names. Every skill must be installed in `.harness/skills/`. |
| `profiles.<profile>.ignore_mentions` | Optional array of unique skill names: `/<skill>` mentions that should not raise a warning (see [Skill dependencies](#dependencies)). |
| `interactive` | A profile name from `profiles`: the set of the main checkout and user worktrees. Without the field the links point at the whole `.harness/skills/`. |
| `worker.default` | A profile name from `profiles` for a role without its own entry in `worker.roles`. |
| `worker.roles` | Object "role → profile name from `profiles`". The role must be installed in `.harness/orchestration/roles/`. |
| `budget.total_tokens` | Integer ≥ 1: the threshold for the full skill set and for every profile without its own threshold. |
| `budget.profiles` | Object "profile name from `profiles` → integer ≥ 1": the threshold of a single profile. |
| `context_window_tokens` | Integer ≥ 1: the model window size; `harness context-budget` shows the share of the window. |

The `worker` section applies only with the `backend-orchestration` capability. Without it the
section is not applied, and the check warns `worker section does not apply`.

## Skill dependencies {#dependencies}

The resolver reads every file of each profile skill and looks for references to other installed
skills:

- **A hard reference** `../<skill>/`: the skill reads files of another skill. If that skill is not
  in the profile, the file is invalid: `harness update` exits with code 2, and
  `files.skill_profiles` gives `fail`.
- **A soft mention** `/<skill>`: the skill suggests calling another skill. If that skill is not in
  the profile, the check gives `warn`. Add the skill to the profile, or list it in
  `ignore_mentions` when the suggestion is not needed in this profile.

## Role profile {#role-profile}

The external worker of a role gets the profile `worker.roles[<role>]`, or `worker.default` when
there is no entry. Without both fields the brief carries no profile snapshot, and the worker starts
without a profile, as before.

`dispatch create` pins the profile snapshot with the SHA-256 of every `SKILL.md` in the brief, and
the approval is bound to its digest. Changing the profiles file after approval does not change an
already created dispatch; if a skill changed, the worker adapter refuses to start. A stale resolved
file stops `dispatch create` until `harness health --fix`.

A role profile applies only to an external worker (`transport: external`). A role with
`transport: in-process` and Claude Code subagents see the parent session's set, that is the
`interactive` profile. A worker with the rebase goal and the container executor run without a
profile. See the "Subagents and in-process roles" and "External worker" sections of
[Runtime discovery](../../runtime-discovery.md) for details.

## Startup context budget {#budget}

`harness context-budget` estimates the Claude Code and Codex startup context from project sources:
the instruction file, rules, skill metadata and agent descriptions. The estimate covers the full
skill set and each profile of `interactive`, `worker.default` and `worker.roles`.

The threshold of the full set is `budget.total_tokens`. The threshold of a profile is
`budget.profiles.<profile>`, or `budget.total_tokens` when it is absent. The
`files.context_budget` check never gives `fail`:

- no budget set: `ok` with the totals;
- every total within its threshold: `ok`;
- a threshold exceeded: `warn` with the total, the threshold and the three largest sources;
- an invalid profiles file: `warn` without the comparison; `files.skill_profiles` shows the reason.

The estimate is an upper bound from the calibrated estimator, not provider billing. MCP is not
measured, and the user's global profile (`~/.claude/CLAUDE.md`, `~/.claude/skills`,
`~/.agents/skills`) is not part of the total.

## Example {#example}

```json
{
  "$schema": "./skill-profiles.schema.json",
  "profiles": {
    "core": {
      "skills": ["qa-gate", "code-review", "tdd"],
      "ignore_mentions": ["implement", "fast-implement", "diagnosing-bugs"]
    },
    "developer": {
      "skills": ["tdd", "qa-gate", "diagnosing-bugs"],
      "ignore_mentions": ["implement", "fast-implement", "improve-codebase-architecture", "setup-labels"]
    }
  },
  "interactive": "core",
  "worker": {
    "default": "core",
    "roles": {
      "developer": "developer"
    }
  },
  "budget": {
    "total_tokens": 40000,
    "profiles": {
      "core": 15000
    }
  },
  "context_window_tokens": 200000
}
```

The main checkout sees the three skills of the `core` profile. The external worker of the
`developer` role gets the `developer` profile, other roles get `core`. The full set and the
`developer` profile are compared with the 40000 threshold, the `core` profile with 15000. The
`ignore_mentions` list depends on the installed skills: check it with your own `harness health`.

## Checks and fixing errors {#check}

After editing the file, run from the project directory:

```bash {.ah-code-wrap}
harness update .
harness health .
harness context-budget .
```

| Diagnostic | What to do |
| --- | --- |
| `invalid .harness/skill-profiles.json` (code 2 from `update`) or `fail` in `files.skill_profiles` | Fix the listed fields using the [field table](#fields) and repeat the command. |
| `skill '<skill>' is not installed in .harness/skills` | Remove the skill from the profile or install the capability that provides it. |
| `references ../<skill>/ but '<skill>' is not in the profile` | Add the skill to the profile: the referring skill does not work without it. |
| `mentions /<skill> outside the profile` (`warn`) | Add the skill to the profile or to `ignore_mentions`. |
| `worker.roles: unknown role '<role>'` | Use a role from `.harness/orchestration/roles/`. |
| `warn` about profile directory drift | Run `harness health --fix` or `harness update`. |
| `изоляция не гарантирована для runtime claude` (`warn`, "isolation not guaranteed") | Expected with any profile: in a linked worktree without a `.claude/skills` link, Claude Code finds the full skill set of the main checkout through Git. Run `harness worktree-skills` for your worktree; the adapter sets the link for an external worker. |
| `стартовый контекст превышает бюджет` (`warn`, "startup context exceeds the budget") | Shrink the largest sources, remove skills from the profile or raise the threshold. |

Harness builds the profile directories and the resolved file: do not edit them by hand, edit
`.harness/skill-profiles.json`.

## Setting up with an agent {#agent-setup}

??? quote ah-skill-text "Agent prompt: skill profiles and context budget"

    ```text
    Help me configure skill profiles and the startup context budget.

    Follow repository instructions. Keep questions, choices and user-facing summaries in Russian.
    Read .harness/skill-profiles.json if present, .harness/skill-profiles.schema.json, the installed
    skill list in .harness/skills, installed roles in .harness/orchestration/roles when present,
    and the skill profile settings and runtime discovery documentation.
    Never read auth files or request, print, copy or store token/key values.
    Ask only for unresolved facts, one question at a time. Offer 2-4 concrete choices
    plus «Другое», with one consequence each. Put an evidence-based recommendation
    first and mark it «Рекомендуется»; otherwise ask for the missing fact.

    Run harness context-budget . and show the current totals before proposing profiles.
    Ask which skills the interactive session needs and which roles need their own profile.
    Keep hard ../<skill>/ dependencies inside each profile; for /<skill> mentions ask whether
    to add the skill or list it in ignore_mentions. Explain that a profile is not a security
    boundary and that in-process roles and Claude Code subagents see the interactive set.
    Propose budget thresholds only from measured totals and say they only warn.
    Preserve unrelated configuration. Show the exact proposed diff and assumptions.
    Wait for approval, then apply only that diff with Edit/Write. Run harness update . and
    harness health ., then report files.skill_profiles and files.context_budget.
    A skipped check is not a pass. Do not edit generated profile directories or the resolved
    file, install skills, change Git, commit or open a PR.
    ```

<span id="related"></span>

## See also {#see-also}

- [Skill discovery and profiles](../../runtime-discovery.md): how a profile reaches the main checkout, worktrees and the external worker.
- [Roles and transport](orchestration/roles.md): orchestration roles and their transport.
- [CLI and configuration](../../reference/cli.md): the `context-budget` and `worktree-skills` commands.
- [Custom skills and pipelines](../../guides/flow/build.md): resource profiles for the stages of your own flow.
- [Start Project](../../skills/start-project.md): initial setup of profiles and the budget.
