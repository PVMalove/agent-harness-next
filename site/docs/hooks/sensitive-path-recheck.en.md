# sensitive-path-recheck — recheck of a sensitive path

## 1. Name and localization

- **Source hook:** [`sensitive-path-recheck`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py)
- **Translation:** a warning about every new edit of a sensitive path with an evidence record.

## 2. Full description

The hook `PreToolUse(Write|Edit|MultiEdit|NotebookEdit)` works in the `strict` [profile](../reference/hooks.md)
and warns about an edit of a sensitive path. The set of paths is fixed; it has no configuration key. The set
contains:

- manifests and lock files by name at any depth: `pyproject.toml`, `uv.lock`, `poetry.lock`,
  `Pipfile`, `Pipfile.lock`, `setup.py`, `setup.cfg`, `requirements*.txt`, `constraints*.txt`,
  `package.json`, `package-lock.json`, `npm-shrinkwrap.json`, `yarn.lock`, `pnpm-lock.yaml`,
  `Cargo.toml`, `Cargo.lock`, `rust-toolchain`, `rust-toolchain.toml`, `go.mod`, `go.sum`, `Gemfile`,
  `Gemfile.lock`, `composer.json`, `composer.lock`;
- CI: `.github/*`;
- migrations, auth, and access rights: a path segment or a file stem, split by `.`, `_`, and `-`, contains
  a token from `migration`, `migrations`, `migrate`, `alembic`, `auth`, `authn`, `authz`, `oauth`,
  `oauth2`, `authentication`, `authorization`, `permission`, `permissions`, `acl`, `rbac`, and also the
  file `CODEOWNERS`. Tokens are compared, not substrings: `author.py` does not match `auth`;
- the settings and hooks of every AI, for example `.claude/settings*.json`, `.claude/hooks/*`, `.codex/hooks.json`,
  `.gemini/settings.json`, `.agents/hooks.json`, and the descriptions of subagents: `.claude/agents/*`,
  `.gemini/agents/*`;
- the project config `.harness/project.json`.

The coordinator checks the same set at the `strict` boundaries. The path is compared in the same way as in
[impact-first-touch](impact-first-touch.md): after `realpath` from the nearest directory with `.git`.

The model receives the text in `hookSpecificOutput.additionalContext` without `permissionDecision`; the hook
never blocks. An edit of `.claude/settings*.json`, `.claude/hooks/`, and `.harness/project.json` is
still blocked by the critical [protect-hook-policy](protect-hook-policy.md); this hook does not change the decision of the guard.

- **Profiles.** `minimal` and `standard` — the hook does not work (the body does not run). `strict` — `warn` with
  the code `sensitive-path-touched` and a mandatory `evidence_ref`.
- **Deduplication.** The subject of the notification is the path, `tool_name`, and `tool_input`: every new edit
  is checked again, and a repeat of the same edit in the same operation stays silent. A new operation (`session_id`
  or `agent_id`) gives a new notification.
- **Evidence.** The file `.harness/.sandboxes/hook-events/<operation_id>/n-<key>.json` contains `hook_id`,
  `event`, `path`, `subject_digest`, `operation_id`, `session_id`, `agent_id`, and
  `recorded_at`; `evidence_ref` of the verdict is the path of this file from the project root.
- **Authoritative check.** The hook only warns. Under `strict`, the coordinator boundaries give the refusal:
  `dispatch propose` and `dispatch create` for code-review and QA, `qa run` and `dispatch publish` answer
  `strict_impact_unknown` until VerificationPlan proves the ImpactSet of the sensitive change
  (the item "Strict boundary" on the page [hook-response](hook-response.md)).
- **Remaining limitation.** A hardlink to a sensitive file bypasses only this warning:
  `realpath` does not resolve a hardlink. The critical `protect-hook-policy` and the diff check of
  the strict boundary, which sees the path from git, are authoritative.
- **Codex.** The hook receives native `apply_patch` events and checks the paths in the patch body.
- **Codex limitation.** The hook does not see a shell `apply_patch <<'EOF'` call through the `Bash` tool: the ChangeImpact hooks are not wired to `Bash`, and only the critical `protect-hook-policy` parses such a patch. The strict boundary checks a sensitive path from such a patch.

## 3. Contract

- **Input:** The JSON of the `PreToolUse` event in stdin, as in `impact-first-touch`; the profile is only
  `hook_policy` in `.harness/project.json`.
- **Output:** Code `0` always. A new edit of a sensitive path under `strict` — `additionalContext` in
  stdout, the first stderr line `[sensitive-path-touched] <text>`, and the verdict `warn` with the path of the
  record in the field `evidence_ref`. An internal error — `warn` `internal-error` with empty stdout.

## Source

[change_impact_hooks.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py),
[hook_policy.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/hook_policy.py)

## See also {#see-also}

- [Hook policy and profiles](../reference/hooks.md): the `strict` profile and the escalations for paths and roles.
- [hook-response](hook-response.md): the conditions under which the coordinator refuses.
- [Verification](../getting-started/settings/orchestration/verification.md): how to turn on the verification plan that proves the impact.
- [protect-hook-policy](protect-hook-policy.md): which of these files the agent does not change at all.
- [Code review](../guides/code-review.md): who checks a sensitive change next.
