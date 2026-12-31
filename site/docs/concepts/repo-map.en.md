# Repo Map

Repo Map is a map of the repository at a pinned Git commit: file paths, function and class
signatures, and links between files. An agent uses it to choose which files to open instead of
reading all the code. A program builds the map without calling an LLM, so the same input gives the
same map.

## Where it is used

- **[Context Package](context.md).** The package takes a bounded graph around the task files and the
  signatures of direct dependencies from the map.
- **Verification plan.** The coordinator uses the import graph to find the modules and tests that a
  diff affects ([Change impact](#change-impact)).
- **[Web console](../demo/index.md).** The Repo Map screen shows files, symbols and the link graph.
- **[MCP server](mcp.md).** The `repo_map` tool returns the map to an MCP client.

## What the map contains

Repo Map reads only the Git objects of the selected commit. Uncommitted changes and untracked files
are not in the map.

A built-in filter always removes dependencies, build output, caches, media, lock files, generated
files, `.env`, keys, and paths with `secret`, `credential` or `private_key` in the name. The project
policy can only narrow this set. When more files remain than `max_files` allows, the command fails
instead of silently cutting the list.

The map has two tiers:

| Tier | Content |
| --- | --- |
| `full` | Paths, signatures and links. Needs an installed parser bundle. |
| `minimal` | Paths only, with the reason in the `degradation_reason` field. |

`full` is requested by default. When the parsers are missing or fail verification, Repo Map returns
`minimal` with the reason and does not fail.

Links differ in confidence: the lower it is, the less you can rely on the link.

| Link | Confidence | When it appears |
| --- | --- | --- |
| `import` | `high` | A Python import or a relative static TypeScript/JavaScript import points to one project file |
| `manifest` | `high` | `Cargo.toml` names a workspace member or a target file |
| `unique-name-ref` | `medium` | The name is defined in exactly one other file |
| `ambiguous-name-ref` | `low` | The name is defined in two to four files; it does not affect the file order in the map |

The map has no function bodies, default values or comments.

## Languages and parsers {#parsers}

Tree-sitter parses the files in a separate process. The supported languages are Python, TypeScript
(with TSX), JavaScript (with JSX), Go, Java and C#. A file in another language stays in the map
without signatures.

Only the explicit `parsers install` command installs parsers. Repo Map downloads nothing while roles
are running.

```bash
python3 harness/bin/harness.py parsers status /path/to/repository
python3 harness/bin/harness.py parsers install /path/to/repository --language python --language typescript
```

- `parsers status` prints the bundle directory, the Python and platform pair, the readiness and the
  languages. `--json` makes the report machine-readable.
- `parsers install` downloads pinned wheels from `files.pythonhosted.org`, checks their SHA-256 and
  builds the bundle in `.harness/.sandboxes/cache/repo_map/parser_bundle/registry/`. Installed
  languages are kept, so you can add languages one at a time. The bundle is installed through `uv`:
  without it, the `full` tier is not ready and the command exits with code 1.

Pinned wheels exist for Python 3.12–3.14 on Windows x64, Linux x64 and macOS arm64. The
`repo_map.tier` check of [`harness health`](../guides/commands.md) also shows the parser state.

## Build a map by hand {#build}

The Repo Map script is part of `engineering-suite` and lives in the project:

```bash
python .harness/repo_map/repo_map.py --repo . --commit HEAD --seed src/app.py --max-tokens 4000
```

| Flag | What it sets |
| --- | --- |
| `--repo` | The repository, the current directory by default |
| `--commit` | The commit, required |
| `--seed` | A file to build the map around; repeatable |
| `--max-tokens` | The map budget |
| `--policy` | A policy file instead of `.harness/orchestration.json` |
| `--cache-dir` | A cache directory instead of the shared one |
| `--no-cache` | Build the map again and overwrite the cache entry |

The command prints JSON with the fields `tier`, `degradation_reason`, `files`, `edges`,
`diagnostics`, `estimated_tokens` and `omitted`.

## Token budget {#budget}

The map fits a budget: the `--max-tokens` value, otherwise `repo_map_policy.max_tokens`, otherwise
4000. When the policy sets `max_tokens`, you cannot request more.

- **With `--seed` files**, the map holds those files and the files that links of high and medium
  confidence reach from them. Closer files come first.
- **Without `--seed`**, the most referenced files come first.

Repo Map skips a file that does not fit and tries the next one. `omitted` lists every skipped file:
`budget` means the budget ran out, `unreachable` means there is no path from the seeds.

## Change impact {#change-impact}

ChangeImpact answers the question "which tests does this diff affect". It builds the whole import
graph, without a token budget, and walks from the changed Python files to the files that import them
directly or through a chain. The result holds the changed paths, the affected modules, the related
tests and the reasons why the impact is unknown.

Unknown impact widens verification to the full set and does not narrow it. The reasons are:

- a non-Python file, the build configuration or the skill catalog changed;
- the policy hides the changed file, or the file was not parsed;
- another file imported a deleted module;
- an affected module uses a dynamic import;
- an import is ambiguous, or was not found but looks like an affected module;
- there are more related tests than the threshold allows;
- the parsers are unavailable.

The [verification plan](../guides/qa-gate.md) uses the result when `verification_plan_policy` is set,
and so does the QA test selection of the [`/fix-bug`](../guides/fix-bug.md) route. The
[`impact-first-touch`](../hooks/impact-first-touch.md) hook warns about an edit of a path whose
impact the graph cannot compute; it does not build the graph itself.

## Configuration {#policy}

The `repo_map_policy` object in `.harness/orchestration.json` sets the policy. Without the file or
the object, the defaults apply.

```json
{
  "repo_map_policy": {
    "deny_paths": ["src/legacy/**"],
    "redact_symbols": ["customer_*"],
    "python_source_roots": ["api_gateway", "libs/*/src"],
    "max_tokens": 8000,
    "min_tier_by_role": {"developer": "full"}
  }
}
```

- `allow_paths`, `deny_paths` and `redact_paths` select files. A match in `redact_paths` removes the
  whole path from the map.
- `redact_symbols` hides functions and classes by name.
- `python_source_roots` lists the Python import roots. Set them when code is not imported from the
  repository root: otherwise some links are not found and the verification plan becomes full.
- `min_tier` and `min_tier_by_role` forbid starting a role with a map below the given tier. Without
  them, a degraded map does not block work.

[Verification settings](../getting-started/settings/orchestration/verification.md#context) describe
all fields, limits and defaults.

## Freshness and cache {#freshness}

A map is bound to a commit SHA, so it cannot become stale for that commit. A new commit gets a new
map.

Built maps live in `.harness/.sandboxes/cache/repo_map/` of the main checkout, which all
[worktrees](worktrees.md) share. The cache key includes the commit, the seeds, the budget, the policy
and the parser bundle, so a change of any of them builds the map again. You can delete the cache
without losing anything. Repo Map does not cache a map that was degraded because the parsers were
unavailable: after you install the parsers, the same commit gives `full`.

## Limits {#limits}

- Links by name are approximate: the map does not replace a call graph.
- Go, Java and C# have signatures and links by name but no `import` links. TypeScript/JavaScript
  packages, aliases and dynamic imports are not resolved.
- Change impact is computed from Python imports only.
- A file larger than `max_file_bytes` (2,000,000 bytes by default) stays in the map without
  signatures.

## See also {#see-also}

- [Context Package](context.md): what else a role receives before a run.
- [Verification](../getting-started/settings/orchestration/verification.md): every `repo_map_policy` field and the verification plan policy.
- [Context for roles](../guides/orchestration/context.md): how a slice of the map enters the package and why a file was left out.
- [CLI and configuration](../reference/cli.md): the `parsers` command and the other harness commands.
- [impact-first-touch](../hooks/impact-first-touch.md): the warning about edits of paths with unknown impact.
- [Glossary](../reference/glossary.md): exact definitions of Repo Map and ChangeImpact.
